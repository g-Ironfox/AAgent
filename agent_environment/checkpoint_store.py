"""Persistent checkpoint images and ephemeral per-process workspaces.

A checkpoint is an immutable-by-convention snapshot in a tree. A workspace is a
temporary copy of one checkpoint that exists only while one root process runs;
when the root process ends the workspace is saved as a child checkpoint and
destroyed.
"""

from __future__ import annotations

import difflib
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from pymongo import ASCENDING, ReturnDocument
from pymongo.collation import Collation
from pymongo.collection import Collection
from pymongo.errors import DuplicateKeyError, PyMongoError

from permissions import normalize_permissions

CHECKPOINT_COLLECTION = "checkpoints"
WORKSPACE_COLLECTION = "workspaces"
WORKSPACE_FILE_COLLECTION = "workspace_files"


class FileConflictError(Exception):
    pass


class FileNameConflictError(FileConflictError):
    pass


class FileMissingError(Exception):
    pass


class CheckpointMissingError(FileMissingError):
    pass


class CheckpointConflictError(Exception):
    pass


class WorkspaceMissingError(FileMissingError):
    pass


class CheckpointStoreUnavailableError(Exception):
    pass


class CheckpointStore:
    """Checkpoint tree plus ephemeral workspaces, stored in MongoDB."""

    COUNTER_ID = "_checkpoint_counter"

    def __init__(
        self,
        checkpoints: Collection,
        workspaces: Collection,
        workspace_files: Collection,
    ):
        self.checkpoints = checkpoints
        self.workspaces = workspaces
        self.workspace_files = workspace_files
        self._lock = threading.RLock()
        self._loaded = False
        self._load_error: PyMongoError | None = None
        self._load()

    # ------------------------------------------------------------------
    # loading and infrastructure
    # ------------------------------------------------------------------
    def _load(self) -> None:
        try:
            self._ensure_indexes()
            latest = next(iter(self.checkpoints.find(
                {"seq": {"$exists": True}}, {"seq": 1}
            ).sort("seq", -1).limit(1)), None)
            revision = latest["seq"] if latest else 0
            self.checkpoints.find_one_and_update(
                {"_id": self.COUNTER_ID},
                {"$setOnInsert": {"next_seq": revision}},
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )
            self._loaded = True
            self._load_error = None
        except PyMongoError as error:
            self._loaded = False
            self._load_error = error

    def _ensure_indexes(self) -> None:
        self.checkpoints.create_index(
            [("seq", ASCENDING)], unique=True, sparse=True, name="checkpoint_seq"
        )
        self.checkpoints.create_index(
            [("parent_seq", ASCENDING)], name="checkpoint_parent"
        )
        self.workspaces.create_index(
            [("status", ASCENDING), ("created_at", ASCENDING)],
            name="workspace_status_created",
        )
        self.workspace_files.create_index(
            [("workspace_id", ASCENDING), ("file_id", ASCENDING)],
            unique=True,
            name="workspace_file_id",
        )
        self.workspace_files.create_index(
            [("workspace_id", ASCENDING), ("name", ASCENDING)],
            unique=True,
            partialFilterExpression={"file_id": {"$exists": True}},
            collation=Collation(locale="simple"),
            name="workspace_file_name",
        )

    def _ensure_loaded(self) -> None:
        if not self._loaded:
            self._load()
        if not self._loaded:
            raise CheckpointStoreUnavailableError(
                "checkpoint store is unavailable"
            ) from self._load_error

    def _read(self, operation):
        try:
            return operation()
        except PyMongoError as error:
            self._loaded = False
            self._load_error = error
            raise CheckpointStoreUnavailableError(
                "checkpoint store is unavailable"
            ) from error

    def _write(self, operation, *, duplicate_is_name: bool = False):
        try:
            return operation()
        except DuplicateKeyError as error:
            key_pattern = (error.details or {}).get("keyPattern", {})
            if duplicate_is_name and "name" in key_pattern:
                raise FileNameConflictError("file name already exists") from error
            self._loaded = False
            self._load_error = error
            raise CheckpointStoreUnavailableError(
                "checkpoint store is unavailable"
            ) from error
        except PyMongoError as error:
            self._loaded = False
            self._load_error = error
            raise CheckpointStoreUnavailableError(
                "checkpoint store is unavailable"
            ) from error

    # ------------------------------------------------------------------
    # checkpoint tree
    # ------------------------------------------------------------------
    def list_checkpoints(
        self, before_seq: int | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        with self._lock:
            self._ensure_loaded()
            query: dict[str, Any] = {"seq": {"$exists": True}}
            if before_seq is not None:
                query["seq"] = {"$lt": before_seq}
            items = [
                self._checkpoint_meta(item)
                for item in self._read(
                    lambda: list(self.checkpoints.find(
                        query, {"files": 0}
                    ).sort("seq", -1).limit(limit))
                )
            ]
            return items

    def checkpoint_tree(self) -> dict[str, Any]:
        with self._lock:
            self._ensure_loaded()
            items = [
                self._checkpoint_meta(item)
                for item in self._read(
                    lambda: list(self.checkpoints.find(
                        {"seq": {"$exists": True}}, {"files": 0}
                    ).sort("seq", ASCENDING))
                )
            ]
            workspaces = [
                self._workspace_meta(workspace)
                for workspace in self.list_workspaces()
            ]
            return {"items": items, "workspaces": workspaces}

    def get_checkpoint(self, seq: int) -> dict[str, Any]:
        with self._lock:
            result = dict(self._require_checkpoint(seq))
            result.pop("_id", None)
            return result

    def create_checkpoint(
        self,
        name: str,
        parent_seq: int | None = None,
        *,
        files: list[dict[str, Any]] | None = None,
        source_workspace_id: str | None = None,
        source_process_id: str | None = None,
        auto: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            self._ensure_loaded()
            if parent_seq == 0:
                parent_seq = None
            parent = None
            if parent_seq is not None:
                parent = self._require_checkpoint(parent_seq)
                if files is None:
                    files = parent.get("files", [])
            snapshot = [self._copy(file) for file in (files or [])]
            self._assert_unique_names(snapshot)
            seq = int(self._read(lambda: self._next_seq()))
            now = self._now()
            document = {
                "_id": seq,
                "seq": seq,
                "name": name,
                "parent_seq": parent_seq,
                "files": snapshot,
                "file_count": len(snapshot),
                "file_revision": max(
                    (int(file.get("revision", 0)) for file in snapshot), default=0
                ),
                "created_at": now,
                "updated_at": now,
                "source_workspace_id": source_workspace_id,
                "source_process_id": source_process_id,
                "auto": auto,
            }
            self._write(lambda: self.checkpoints.insert_one(document))
            result = dict(document)
            result.pop("_id", None)
            return result

    def fork_checkpoint(self, seq: int, name: str) -> dict[str, Any]:
        parent = self.get_checkpoint(seq)
        return self.create_checkpoint(name, seq, files=parent["files"])

    def rename_checkpoint(self, seq: int, name: str) -> dict[str, Any]:
        with self._lock:
            document = self._require_checkpoint(seq)
            updated = dict(document)
            updated["name"] = name
            updated["updated_at"] = self._now()
            self._write(lambda: self.checkpoints.replace_one({"_id": seq}, updated))
            return self._checkpoint_meta(updated)

    def delete_checkpoint(self, seq: int) -> None:
        with self._lock:
            self._require_checkpoint(seq)
            child = self._read(lambda: self.checkpoints.find_one({"parent_seq": seq}))
            if child is not None:
                raise CheckpointConflictError("checkpoint has children")
            in_use = self._read(lambda: self.workspaces.find_one(
                {"$or": [{"checkpoint_seq": seq}, {"head_seq": seq}]}
            ))
            if in_use is not None:
                raise CheckpointConflictError("checkpoint is used by a running workspace")
            self._write(lambda: self.checkpoints.delete_one({"_id": seq}))

    def checkpoint_diff(self, seq: int) -> dict[str, Any]:
        with self._lock:
            if seq == 0:
                return {"seq": 0, "parent_seq": None, "changes": []}
            checkpoint = self._require_checkpoint(seq)
            parent_seq = checkpoint.get("parent_seq")
            before = self._state(parent_seq)
            after = self._state(seq)
            return {
                "seq": seq,
                "parent_seq": parent_seq,
                "changes": self._display_changes(before, after),
            }

    def is_ancestor(self, ancestor_seq: int, seq: int | None) -> bool:
        with self._lock:
            if ancestor_seq == 0:
                return True
            if seq in (None, 0):
                return False
            for item in self._ancestors(seq):
                if item["seq"] == ancestor_seq:
                    return True
            return seq == ancestor_seq

    def ancestors(self, seq: int | None) -> list[dict[str, Any]]:
        with self._lock:
            return [self._checkpoint_meta(item) for item in self._ancestors(seq)]

    # ------------------------------------------------------------------
    # editing a checkpoint directly (administrator)
    # ------------------------------------------------------------------
    def list_checkpoint_files(self, seq: int) -> list[dict[str, Any]]:
        with self._lock:
            checkpoint = self._require_checkpoint(seq)
            items = []
            for file in checkpoint.get("files", []):
                item = self._copy(file)
                item.pop("content", None)
                items.append(item)
            return items

    def get_checkpoint_file(self, seq: int, file_id: str) -> dict[str, Any]:
        with self._lock:
            checkpoint = self._require_checkpoint(seq)
            return self._copy(self._find_file(checkpoint, file_id))

    def create_checkpoint_file(
        self,
        seq: int,
        name: str,
        content: str = "",
        permissions: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            checkpoint = self._require_checkpoint(seq)
            files = [self._copy(file) for file in checkpoint.get("files", [])]
            self._assert_unique_name(files, name)
            now = self._now()
            file = {
                "file_id": uuid.uuid4().hex,
                "name": name,
                "content": content,
                "pinned": False,
                "permissions": normalize_permissions(permissions),
                "created_at": now,
                "updated_at": now,
                "revision": int(checkpoint.get("file_revision", 0)) + 1,
            }
            files.append(file)
            self._save_checkpoint_files(checkpoint, files)
            return self._copy(file)

    def update_checkpoint_file(
        self,
        seq: int,
        file_id: str,
        name: str,
        content: str,
        expected_revision: int,
        permissions: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            checkpoint = self._require_checkpoint(seq)
            files = [self._copy(file) for file in checkpoint.get("files", [])]
            current = self._find_file_in(files, file_id)
            self._check_revision(current, expected_revision)
            self._assert_unique_name(files, name, exclude_file_id=file_id)
            updated = self._copy(current)
            updated.update({"name": name, "content": content, "updated_at": self._now()})
            if permissions is not None:
                updated["permissions"] = normalize_permissions(permissions)
            updated["revision"] = int(checkpoint.get("file_revision", 0)) + 1
            files = [updated if file["file_id"] == file_id else file for file in files]
            self._save_checkpoint_files(checkpoint, files)
            return self._copy(updated)

    def set_checkpoint_file_pinned(
        self, seq: int, file_id: str, pinned: bool, expected_revision: int
    ) -> dict[str, Any]:
        with self._lock:
            checkpoint = self._require_checkpoint(seq)
            files = [self._copy(file) for file in checkpoint.get("files", [])]
            updated = self._find_file_in(files, file_id)
            self._check_revision(updated, expected_revision)
            updated["pinned"] = pinned
            updated["revision"] = int(checkpoint.get("file_revision", 0)) + 1
            files = [updated if file["file_id"] == file_id else file for file in files]
            self._save_checkpoint_files(checkpoint, files)
            return self._copy(updated)

    def delete_checkpoint_file(self, seq: int, file_id: str, expected_revision: int) -> None:
        with self._lock:
            checkpoint = self._require_checkpoint(seq)
            files = [self._copy(file) for file in checkpoint.get("files", [])]
            current = self._find_file_in(files, file_id)
            self._check_revision(current, expected_revision)
            files = [file for file in files if file["file_id"] != file_id]
            self._save_checkpoint_files(checkpoint, files)

    # ------------------------------------------------------------------
    # ephemeral workspaces
    # ------------------------------------------------------------------
    def create_workspace(
        self,
        checkpoint_seq: int,
        *,
        process_id: str,
        workflow_name: str,
    ) -> dict[str, Any]:
        with self._lock:
            self._ensure_loaded()
            checkpoint = self._require_checkpoint(checkpoint_seq)
            workspace_id = uuid.uuid4().hex
            now = self._now()
            workspace = {
                "_id": workspace_id,
                "workspace_id": workspace_id,
                "checkpoint_seq": checkpoint_seq,
                "head_seq": checkpoint_seq,
                "process_id": process_id,
                "workflow_name": workflow_name,
                "status": "running",
                "created_at": now,
                "next_file_revision": 0,
                "file_count": 0,
            }
            self._write(lambda: self.workspaces.insert_one(workspace))
            files = [self._copy(file) for file in checkpoint.get("files", [])]
            for file in files:
                file["revision"] = self._next_workspace_revision(workspace)
                self._write(
                    lambda file=file: self.workspace_files.insert_one(
                        self._workspace_document(workspace_id, file)
                    ),
                    duplicate_is_name=True,
                )
            workspace["file_count"] = len(files)
            self._write(lambda: self.workspaces.replace_one(
                {"_id": workspace_id}, workspace
            ))
            result = dict(workspace)
            result.pop("_id", None)
            return result

    def get_workspace(self, workspace_id: str) -> dict[str, Any]:
        with self._lock:
            result = dict(self._require_workspace(workspace_id))
            result.pop("_id", None)
            return result

    def list_workspaces(self) -> list[dict[str, Any]]:
        with self._lock:
            self._ensure_loaded()
            items = list(self._read(lambda: self.workspaces.find(
                {"status": "running"}
            ).sort("created_at", -1)))
            result = []
            for item in items:
                workspace = dict(item)
                workspace.pop("_id", None)
                result.append(workspace)
            return result

    def inspect_workspace(self, workspace_id: str) -> dict[str, Any]:
        """Read one consistent administrator view without changing the workspace."""
        with self._lock:
            workspace = self._require_workspace(workspace_id)
            parent_seq = workspace.get("head_seq") or None
            files = self._workspace_files_raw(workspace_id)
            items = []
            for file in files:
                item = self._copy(file)
                item.pop("content", None)
                items.append(item)
            return {
                "workspace": self._workspace_meta(workspace),
                "items": sorted(
                    items,
                    key=lambda item: (item["updated_at"], item["file_id"]),
                    reverse=True,
                ),
                "parent_seq": parent_seq,
                "changes": self._display_changes(
                    self._state(parent_seq),
                    {file["file_id"]: file for file in files},
                ),
            }

    def delete_workspace(self, workspace_id: str) -> None:
        with self._lock:
            self._require_workspace(workspace_id)
            self._write(lambda: self.workspace_files.delete_many(
                {"workspace_id": workspace_id}
            ))
            self._write(lambda: self.workspaces.delete_one({"_id": workspace_id}))

    def list_workspace_files(self, workspace_id: str) -> list[dict[str, Any]]:
        with self._lock:
            self._require_workspace(workspace_id)
            documents = self._read(lambda: list(self.workspace_files.find(
                {"workspace_id": workspace_id}
            )))
            items = []
            for document in documents:
                file = self._workspace_file(document)
                file.pop("content", None)
                items.append(file)
            return sorted(
                items,
                key=lambda item: (item["updated_at"], item["file_id"]),
                reverse=True,
            )

    def get_workspace_file(self, workspace_id: str, file_id: str) -> dict[str, Any]:
        with self._lock:
            self._require_workspace(workspace_id)
            return self._copy(self._require_workspace_file(workspace_id, file_id))

    def create_workspace_file(
        self,
        workspace_id: str,
        name: str,
        content: str = "",
        permissions: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            workspace = self._require_workspace(workspace_id)
            self._assert_workspace_name(workspace_id, name)
            now = self._now()
            file = {
                "file_id": uuid.uuid4().hex,
                "name": name,
                "content": content,
                "pinned": False,
                "permissions": normalize_permissions(permissions),
                "created_at": now,
                "updated_at": now,
                "revision": self._next_workspace_revision(workspace),
            }
            self._write(
                lambda: self.workspace_files.insert_one(
                    self._workspace_document(workspace_id, file)
                ),
                duplicate_is_name=True,
            )
            workspace["file_count"] = workspace.get("file_count", 0) + 1
            self._write(lambda: self.workspaces.replace_one(
                {"_id": workspace_id}, workspace
            ))
            return self._copy(file)

    def update_workspace_file(
        self,
        workspace_id: str,
        file_id: str,
        name: str,
        content: str,
        expected_revision: int,
        permissions: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            workspace = self._require_workspace(workspace_id)
            current = self._require_workspace_file(workspace_id, file_id)
            self._check_revision(current, expected_revision)
            self._assert_workspace_name(workspace_id, name, exclude_file_id=file_id)
            updated = self._copy(current)
            updated.update({"name": name, "content": content, "updated_at": self._now()})
            if permissions is not None:
                updated["permissions"] = normalize_permissions(permissions)
            updated["revision"] = self._next_workspace_revision(workspace)
            self._write(
                lambda: self.workspace_files.replace_one(
                    {"_id": self._workspace_file_id(workspace_id, file_id)},
                    self._workspace_document(workspace_id, updated),
                ),
                duplicate_is_name=True,
            )
            return self._copy(updated)

    def set_workspace_file_pinned(
        self, workspace_id: str, file_id: str, pinned: bool, expected_revision: int
    ) -> dict[str, Any]:
        with self._lock:
            workspace = self._require_workspace(workspace_id)
            updated = self._require_workspace_file(workspace_id, file_id)
            self._check_revision(updated, expected_revision)
            updated["pinned"] = pinned
            updated["revision"] = self._next_workspace_revision(workspace)
            self._write(lambda: self.workspace_files.replace_one(
                {"_id": self._workspace_file_id(workspace_id, file_id)},
                self._workspace_document(workspace_id, updated),
            ))
            return self._copy(updated)

    def delete_workspace_file(
        self, workspace_id: str, file_id: str, expected_revision: int
    ) -> None:
        with self._lock:
            workspace = self._require_workspace(workspace_id)
            current = self._require_workspace_file(workspace_id, file_id)
            self._check_revision(current, expected_revision)
            self._write(lambda: self.workspace_files.delete_one(
                {"_id": self._workspace_file_id(workspace_id, file_id)}
            ))
            workspace["file_count"] = max(0, workspace.get("file_count", 1) - 1)
            self._write(lambda: self.workspaces.replace_one(
                {"_id": workspace_id}, workspace
            ))

    # ------------------------------------------------------------------
    # workspace-scoped checkpoint operations
    # ------------------------------------------------------------------
    def workspace_checkpoint_tree(self, workspace_id: str) -> dict[str, Any]:
        with self._lock:
            workspace = self._require_workspace(workspace_id)
            head_seq = workspace.get("head_seq")
            return {
                "items": [self._checkpoint_meta(item) for item in self._ancestors(head_seq)],
                "head_seq": head_seq,
            }

    def create_workspace_checkpoint(
        self, workspace_id: str, name: str
    ) -> dict[str, Any]:
        with self._lock:
            workspace = self._require_workspace(workspace_id)
            files = self._workspace_files_raw(workspace_id)
            checkpoint = self.create_checkpoint(
                name,
                workspace.get("head_seq"),
                files=files,
                source_workspace_id=workspace_id,
                source_process_id=workspace.get("process_id"),
            )
            workspace["head_seq"] = checkpoint["seq"]
            self._write(lambda: self.workspaces.replace_one(
                {"_id": workspace_id}, workspace
            ))
            return checkpoint

    def restore_workspace_checkpoint(
        self, workspace_id: str, seq: int
    ) -> dict[str, Any]:
        with self._lock:
            workspace = self._require_workspace(workspace_id)
            if seq != 0 and not self.is_ancestor(seq, workspace.get("head_seq")):
                raise CheckpointMissingError(seq)
            checkpoint = None if seq == 0 else self._require_checkpoint(seq)
            files = [
                self._copy(file) for file in (checkpoint.get("files", []) if checkpoint else [])
            ]
            self._assert_unique_names(files)
            self._write(lambda: self.workspace_files.delete_many(
                {"workspace_id": workspace_id}
            ))
            for file in files:
                file["revision"] = self._next_workspace_revision(workspace)
                file["updated_at"] = self._now()
                self._write(
                    lambda file=file: self.workspace_files.insert_one(
                        self._workspace_document(workspace_id, file)
                    ),
                    duplicate_is_name=True,
                )
            workspace["head_seq"] = seq if seq != 0 else 0
            workspace["file_count"] = len(files)
            self._write(lambda: self.workspaces.replace_one(
                {"_id": workspace_id}, workspace
            ))
            return {
                "seq": seq,
                "name": checkpoint.get("name") if checkpoint else "Empty workspace",
            }

    def finalize_workspace(
        self,
        workspace_id: str,
        *,
        status: str,
        checkpoint_name: str | None = None,
    ) -> dict[str, Any] | None:
        """Save the workspace as a child checkpoint, then destroy the workspace."""
        with self._lock:
            workspace = self._find_workspace(workspace_id)
            if workspace is None:
                return None
            files = self._workspace_files_raw(workspace_id)
            name = checkpoint_name or self._auto_checkpoint_name(workspace, status)
            checkpoint = self.create_checkpoint(
                name,
                workspace.get("head_seq"),
                files=files,
                source_workspace_id=workspace_id,
                source_process_id=workspace.get("process_id"),
                auto=checkpoint_name is None,
            )
            self._write(lambda: self.workspace_files.delete_many(
                {"workspace_id": workspace_id}
            ))
            self._write(lambda: self.workspaces.delete_one({"_id": workspace_id}))
            return {"workspace_id": workspace_id, "checkpoint": checkpoint}

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _auto_checkpoint_name(workspace: dict[str, Any], status: str) -> str:
        workflow = workspace.get("workflow_name") or "workspace"
        return f"auto: {workflow} ({status})"

    def _next_seq(self) -> int:
        counter = self.checkpoints.find_one_and_update(
            {"_id": self.COUNTER_ID},
            {"$inc": {"next_seq": 1}},
            return_document=ReturnDocument.AFTER,
        )
        if counter is None:
            raise RuntimeError("checkpoint counter was not initialized")
        return int(counter["next_seq"])

    def _next_workspace_revision(self, workspace: dict[str, Any]) -> int:
        revision = int(workspace.get("next_file_revision", 0)) + 1
        workspace["next_file_revision"] = revision
        self._write(lambda: self.workspaces.replace_one(
            {"_id": workspace["_id"]}, workspace
        ))
        return revision

    def _require_checkpoint(self, seq: int) -> dict[str, Any]:
        self._ensure_loaded()
        document = self._read(lambda: self.checkpoints.find_one({"_id": seq}))
        if document is None:
            raise CheckpointMissingError(seq)
        return document

    def _find_checkpoint(self, seq: int | None) -> dict[str, Any] | None:
        if seq is None:
            return None
        return self._read(lambda: self.checkpoints.find_one(
            {"_id": seq}, {"files": 0}
        ))

    def _require_workspace(self, workspace_id: str) -> dict[str, Any]:
        workspace = self._find_workspace(workspace_id)
        if workspace is None:
            raise WorkspaceMissingError(workspace_id)
        return workspace

    def _find_workspace(self, workspace_id: str) -> dict[str, Any] | None:
        self._ensure_loaded()
        return self._read(lambda: self.workspaces.find_one({"_id": workspace_id}))

    def _require_workspace_file(self, workspace_id: str, file_id: str) -> dict[str, Any]:
        document = self._read(lambda: self.workspace_files.find_one(
            {"_id": self._workspace_file_id(workspace_id, file_id)}
        ))
        if document is None:
            raise FileMissingError(file_id)
        return self._workspace_file(document)

    def _workspace_files_raw(self, workspace_id: str) -> list[dict[str, Any]]:
        documents = self._read(lambda: list(self.workspace_files.find(
            {"workspace_id": workspace_id}
        )))
        return sorted(
            (self._workspace_file(document) for document in documents),
            key=lambda item: (item["name"].casefold(), item["file_id"]),
        )

    def _ancestors(self, seq: int | None) -> list[dict[str, Any]]:
        chain: list[dict[str, Any]] = []
        seen: set[int] = set()
        current = None if seq == 0 else seq
        while current is not None:
            if current in seen:
                raise CheckpointConflictError("checkpoint tree contains a cycle")
            seen.add(current)
            document = self._find_checkpoint(current)
            if document is None:
                raise CheckpointMissingError(current)
            chain.append(document)
            current = document.get("parent_seq")
        return list(reversed(chain))

    def _state(self, seq: int | None) -> dict[str, dict[str, Any]]:
        if seq is None:
            return {}
        checkpoint = self._require_checkpoint(seq)
        return {
            file["file_id"]: self._copy(file)
            for file in checkpoint.get("files", [])
        }

    def _save_checkpoint_files(
        self, checkpoint: dict[str, Any], files: list[dict[str, Any]]
    ) -> None:
        self._assert_unique_names(files)
        updated = dict(checkpoint)
        updated["files"] = files
        updated["file_count"] = len(files)
        updated["file_revision"] = int(checkpoint.get("file_revision", 0)) + 1
        updated["updated_at"] = self._now()
        self._write(lambda: self.checkpoints.replace_one(
            {"_id": checkpoint["_id"]}, updated
        ))

    def _assert_workspace_name(
        self, workspace_id: str, name: str, exclude_file_id: str | None = None
    ) -> None:
        documents = self._read(lambda: list(self.workspace_files.find(
            {"workspace_id": workspace_id}, {"file_id": 1, "name": 1}
        )))
        if any(
            document.get("name") == name
            and document.get("file_id") != exclude_file_id
            for document in documents
        ):
            raise FileNameConflictError(f"file name already exists: {name}")

    @staticmethod
    def _assert_unique_name(
        files: list[dict[str, Any]], name: str, exclude_file_id: str | None = None
    ) -> None:
        if any(
            file["name"] == name and file["file_id"] != exclude_file_id
            for file in files
        ):
            raise FileNameConflictError(f"file name already exists: {name}")

    @staticmethod
    def _assert_unique_names(files: list[dict[str, Any]]) -> None:
        names = [file["name"] for file in files]
        if len(names) != len(set(names)):
            raise FileNameConflictError("checkpoint contains duplicate file names")

    @staticmethod
    def _find_file(checkpoint: dict[str, Any], file_id: str) -> dict[str, Any]:
        return CheckpointStore._find_file_in(checkpoint.get("files", []), file_id)

    @staticmethod
    def _find_file_in(files: list[dict[str, Any]], file_id: str) -> dict[str, Any]:
        for file in files:
            if file["file_id"] == file_id:
                return file
        raise FileMissingError(file_id)

    @staticmethod
    def _workspace_file_id(workspace_id: str, file_id: str) -> str:
        return f"{workspace_id}:{file_id}"

    def _workspace_document(
        self, workspace_id: str, file: dict[str, Any]
    ) -> dict[str, Any]:
        document = self._copy(file)
        document["_id"] = self._workspace_file_id(workspace_id, file["file_id"])
        document["workspace_id"] = workspace_id
        return document

    @staticmethod
    def _workspace_file(document: dict[str, Any]) -> dict[str, Any]:
        return {
            key: value for key, value in document.items()
            if key not in ("_id", "workspace_id")
        }

    @staticmethod
    def _workspace_meta(document: dict[str, Any]) -> dict[str, Any]:
        fields = (
            "workspace_id", "checkpoint_seq", "head_seq", "process_id",
            "workflow_name", "status", "created_at", "file_count",
        )
        return {
            **{key: document.get(key) for key in fields},
            "read_only": True,
            "protected": True,
        }

    @staticmethod
    def _checkpoint_meta(document: dict[str, Any]) -> dict[str, Any]:
        return {
            key: value for key, value in document.items()
            if key not in ("_id", "files")
        }

    @staticmethod
    def _check_revision(file: dict[str, Any], expected_revision: int) -> None:
        if file["revision"] != expected_revision:
            raise FileConflictError

    @staticmethod
    def _display_changes(
        before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]]
    ) -> list[dict[str, Any]]:
        changes = []
        for file_id in sorted(before.keys() | after.keys()):
            old, new = before.get(file_id), after.get(file_id)
            old_content = (old or {}).get("content", "")
            new_content = (new or {}).get("content", "")
            metadata_fields = ("name", "pinned", "created_at", "permissions")
            old_meta = None if old is None else {key: old.get(key) for key in metadata_fields}
            new_meta = None if new is None else {key: new.get(key) for key in metadata_fields}
            old_lines = old_content.splitlines(keepends=True)
            new_lines = new_content.splitlines(keepends=True)
            patches = [
                {"start": i1, "end": i2, "new_start": j1,
                 "old_lines": old_lines[i1:i2], "lines": new_lines[j1:j2]}
                for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
                    a=old_lines, b=new_lines, autojunk=False
                ).get_opcodes()
                if tag != "equal"
            ]
            if old_meta != new_meta or old_content != new_content:
                changes.append({
                    "file_id": file_id, "before": old_meta, "after": new_meta,
                    "content_patches": patches,
                })
        return [
            CheckpointStore._display_change(change, before.get(change["file_id"]),
                                            after.get(change["file_id"]))
            for change in changes
        ]

    @staticmethod
    def _display_change(
        change: dict[str, Any],
        before_file: dict[str, Any] | None,
        after_file: dict[str, Any] | None,
    ) -> dict[str, Any]:
        before, after = change.get("before"), change.get("after")
        status = "added" if before is None else "deleted" if after is None else "modified"
        lines = []
        before_changed_lines = []
        after_changed_lines = []
        for patch in change.get("content_patches", []):
            lines.append(
                f"@@ -{patch['start'] + 1},{patch['end'] - patch['start']} "
                f"+{patch['start'] + 1},{len(patch['lines'])} @@\n"
            )
            if before is not None:
                lines.extend("-" + line for line in patch.get("old_lines", []))
            lines.extend("+" + line for line in patch["lines"])
            before_changed_lines.extend(range(patch["start"], patch["end"]))
            after_changed_lines.extend(
                range(patch["new_start"], patch["new_start"] + len(patch["lines"]))
            )
        return {
            "file_id": change["file_id"], "status": status,
            "before_name": before and before.get("name"),
            "after_name": after and after.get("name"),
            "before_permissions": before and before.get("permissions"),
            "after_permissions": after and after.get("permissions"),
            "diff": "".join(lines),
            "before_content": before_file and before_file.get("content", ""),
            "after_content": after_file and after_file.get("content", ""),
            "before_changed_lines": before_changed_lines,
            "after_changed_lines": after_changed_lines,
        }

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _copy(file: dict[str, Any]) -> dict[str, Any]:
        result = dict(file)
        result["permissions"] = normalize_permissions(result.get("permissions"))
        return result
