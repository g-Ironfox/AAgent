import hmac
import logging
from typing import Annotated, Any, Callable

from fastapi import APIRouter, Header, Path, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from checkpoint_store import (
    CheckpointConflictError,
    CheckpointMissingError,
    CheckpointStore,
    FileConflictError,
    FileMissingError,
    FileNameConflictError,
    WorkspaceMissingError,
)
from permissions import (
    can_access, can_access_checkpoint, normalize_checkpoint_permissions,
    normalize_permissions, process_levels,
)

logger = logging.getLogger(__name__)

MAX_FILE_NAME_CHARS = 200
MAX_FILE_CONTENT_CHARS = 1_000_000

TERMINAL_STATUSES = frozenset({"completed", "failed", "terminated", "killed", "lost"})


class FileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_FILE_NAME_CHARS)
    content: str = Field(default="", max_length=MAX_FILE_CONTENT_CHARS)
    revision: int | None = Field(default=None, ge=1)
    permissions: "FilePermissions | None" = None


class PermissionLevels(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    read: int = Field(ge=0)
    write: int = Field(ge=0)


class CheckpointPermissions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    read: bool = False
    create: bool = False
    restore: bool = False


class FilePermissions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    runtime: PermissionLevels
    required: PermissionLevels
    checkpoints: CheckpointPermissions = Field(default_factory=CheckpointPermissions)


class FilePinRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pinned: bool
    revision: int = Field(ge=1)


class CheckpointRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    parent_seq: int | None = Field(default=None, ge=1)


class CheckpointRenameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)


class FinalizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str = Field(default="completed", max_length=40)
    name: str | None = Field(default=None, min_length=1, max_length=200)


def checkpoint_error(error: Exception) -> JSONResponse:
    if isinstance(error, WorkspaceMissingError):
        return JSONResponse(status_code=404, content={"error": "workspace not found"})
    if isinstance(error, CheckpointMissingError):
        return JSONResponse(status_code=404, content={"error": "checkpoint not found"})
    if isinstance(error, CheckpointConflictError):
        return JSONResponse(status_code=409, content={"error": str(error)})
    if isinstance(error, FileNameConflictError):
        return JSONResponse(status_code=409, content={"error": "同名文件已存在"})
    if isinstance(error, FileConflictError):
        return JSONResponse(status_code=409, content={"error": "文件已被其他操作修改，请刷新后重试"})
    if isinstance(error, FileMissingError):
        return JSONResponse(status_code=404, content={"error": "文件不存在或已被删除"})
    raise error


def validated_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValueError("文件名不能为空")
    return name


def permissions_from_payload(payload: FileRequest | None) -> dict[str, Any] | None:
    if payload is None or payload.permissions is None:
        return None
    return normalize_permissions(payload.permissions.model_dump())


def enrich_workspace_status(
    workspace: dict[str, Any],
    process_lookup: Callable[[str], dict[str, Any] | None] | None,
) -> dict[str, Any]:
    if process_lookup is not None:
        try:
            process = process_lookup(workspace["process_id"])
            if isinstance(process, dict) and isinstance(process.get("status"), str):
                workspace["process_status"] = process["status"]
        except Exception:
            logger.exception("failed to look up workspace process status")
    return workspace


def create_checkpoint_admin_router(
    store: CheckpointStore,
    process_lookup: Callable[[str], dict[str, Any] | None] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/checkpoints")

    @router.get("")
    def list_checkpoints(
        before_seq: int | None = Query(default=None, ge=1),
        limit: int = Query(default=50, ge=1, le=100),
    ):
        items = store.list_checkpoints(before_seq=before_seq, limit=limit + 1)
        has_more = len(items) > limit
        items = items[:limit]
        return {
            "items": items,
            "has_more": has_more,
            "next_before_seq": items[-1]["seq"] if has_more and items else None,
        }

    @router.get("/tree")
    def checkpoint_tree():
        tree = store.checkpoint_tree()
        for workspace in tree["workspaces"]:
            enrich_workspace_status(workspace, process_lookup)
        return tree

    @router.post("", status_code=201)
    def create_checkpoint(payload: CheckpointRequest):
        name = payload.name.strip()
        if not name:
            return JSONResponse(status_code=400, content={"error": "Checkpoint name cannot be empty"})
        try:
            return store.create_checkpoint(name, payload.parent_seq)
        except Exception as error:
            return checkpoint_error(error)

    @router.get("/{seq}")
    def get_checkpoint(seq: int = Path(ge=0)):
        try:
            return store.get_checkpoint(seq)
        except Exception as error:
            return checkpoint_error(error)

    @router.patch("/{seq}")
    def rename_checkpoint(payload: CheckpointRenameRequest, seq: int = Path(ge=0)):
        name = payload.name.strip()
        if not name:
            return JSONResponse(status_code=400, content={"error": "Checkpoint name cannot be empty"})
        try:
            return store.rename_checkpoint(seq, name)
        except Exception as error:
            return checkpoint_error(error)

    @router.delete("/{seq}")
    def delete_checkpoint(seq: int = Path(ge=0)):
        try:
            store.delete_checkpoint(seq)
            return {"deleted": True, "seq": seq}
        except Exception as error:
            return checkpoint_error(error)

    @router.get("/{seq}/diff")
    def checkpoint_diff(seq: int = Path(ge=0)):
        try:
            return store.checkpoint_diff(seq)
        except Exception as error:
            return checkpoint_error(error)

    @router.get("/{seq}/files")
    def list_checkpoint_files(seq: int = Path(ge=0)):
        try:
            return {"items": store.list_checkpoint_files(seq)}
        except Exception as error:
            return checkpoint_error(error)

    @router.post("/{seq}/files", status_code=201)
    def create_checkpoint_file(payload: FileRequest, seq: int = Path(ge=0)):
        try:
            return store.create_checkpoint_file(
                seq, validated_name(payload.name), payload.content,
                permissions_from_payload(payload),
            )
        except ValueError as error:
            return JSONResponse(status_code=422, content={"error": str(error)})
        except Exception as error:
            return checkpoint_error(error)

    @router.get("/{seq}/files/{file_id}")
    def get_checkpoint_file(seq: int = Path(ge=0), file_id: str = Path(min_length=1)):
        try:
            return store.get_checkpoint_file(seq, file_id)
        except Exception as error:
            return checkpoint_error(error)

    @router.put("/{seq}/files/{file_id}")
    def update_checkpoint_file(
        payload: FileRequest, seq: int = Path(ge=0), file_id: str = Path(min_length=1)
    ):
        if payload.revision is None:
            return JSONResponse(status_code=400, content={"error": "缺少文件 revision"})
        try:
            return store.update_checkpoint_file(
                seq, file_id, validated_name(payload.name), payload.content,
                payload.revision, permissions_from_payload(payload),
            )
        except ValueError as error:
            return JSONResponse(status_code=422, content={"error": str(error)})
        except Exception as error:
            return checkpoint_error(error)

    @router.patch("/{seq}/files/{file_id}/pin")
    def pin_checkpoint_file(
        payload: FilePinRequest, seq: int = Path(ge=0), file_id: str = Path(min_length=1)
    ):
        try:
            return store.set_checkpoint_file_pinned(
                seq, file_id, payload.pinned, payload.revision
            )
        except Exception as error:
            return checkpoint_error(error)

    @router.delete("/{seq}/files/{file_id}")
    def delete_checkpoint_file(
        revision: int = Query(ge=1), seq: int = Path(ge=0), file_id: str = Path(min_length=1)
    ):
        try:
            store.delete_checkpoint_file(seq, file_id, revision)
            return {"deleted": True, "file_id": file_id}
        except Exception as error:
            return checkpoint_error(error)

    return router


def create_workspace_router(
    store: CheckpointStore,
    process_lookup: Callable[[str], dict[str, Any] | None] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/workspaces")

    def principal(process_identity: str | None, *, allow_finished: bool = False):
        if not isinstance(process_identity, str) or not process_identity:
            return None, JSONResponse(status_code=403, content={"error": "process identity is required"})
        if process_lookup is None:
            return None, JSONResponse(status_code=403, content={"error": "process identity is not available"})
        try:
            process_id, token = process_identity.rsplit(":", 1)
        except ValueError:
            return None, JSONResponse(status_code=403, content={"error": "invalid process identity"})
        try:
            process = process_lookup(process_id)
        except Exception:
            logger.exception("failed to validate workspace process identity")
            return None, JSONResponse(status_code=503, content={"error": "process authorization unavailable"})
        if (
            not isinstance(process, dict)
            or process.get("process_id") != process_id
            or process.get("process_type") != "workflow"
            or not isinstance(process.get("_workspace_token"), str)
            or not hmac.compare_digest(process["_workspace_token"].encode(), token.encode())
            or (not allow_finished and process.get("status") in TERMINAL_STATUSES)
        ):
            return None, JSONResponse(status_code=403, content={"error": "invalid process identity"})
        return process, None

    def authorized_workspace(workspace_id: str, process: dict[str, Any]):
        try:
            workspace = store.get_workspace(workspace_id)
        except WorkspaceMissingError:
            return None, JSONResponse(status_code=404, content={"error": "workspace not found"})
        if workspace.get("process_id") != process.get("root_process_id"):
            return None, JSONResponse(status_code=403, content={"error": "workspace access denied"})
        if process.get("workspace_id") != workspace_id:
            return None, JSONResponse(status_code=403, content={"error": "workspace access denied"})
        return workspace, None

    def denied(operation: str):
        return JSONResponse(status_code=403, content={"error": f"file {operation} permission denied"})

    def checkpoint_access(process: dict[str, Any], operation: str):
        if not can_access_checkpoint(process, operation):
            return JSONResponse(status_code=403, content={"error": f"checkpoint {operation} permission denied"})
        return None

    def readable_change(process: dict[str, Any], change: dict[str, Any]) -> bool:
        for side in ("before_permissions", "after_permissions"):
            if not can_access(process, {"permissions": change.get(side)}, "read"):
                return False
        return True

    # -- administrator workspace inspection ---------------------------------
    @router.get("")
    def list_workspaces():
        return {"items": store.list_workspaces()}

    @router.get("/{workspace_id}/inspect")
    def inspect_workspace(
        workspace_id: str,
        process_id: Annotated[str | None, Header(alias="X-AAgent-Process-ID")] = None,
    ):
        # A runtime identity must keep using the per-file ACL protected API.
        if process_id is not None:
            return JSONResponse(status_code=403, content={"error": "workspace inspection is administrator only"})
        try:
            result = store.inspect_workspace(workspace_id)
        except Exception as error:
            return checkpoint_error(error)
        enrich_workspace_status(result["workspace"], process_lookup)
        return result

    @router.delete("/{workspace_id}")
    def discard_workspace(workspace_id: str):
        try:
            store.get_workspace(workspace_id)
        except Exception as error:
            return checkpoint_error(error)
        return JSONResponse(status_code=403, content={"error": "workspace is protected and cannot be discarded"})

    # -- runtime finalization ------------------------------------------------
    @router.post("/{workspace_id}/finalize")
    def finalize_workspace(
        workspace_id: str,
        payload: FinalizeRequest | None = None,
        process_id: str | None = Header(default=None, alias="X-AAgent-Process-ID"),
    ):
        process, error = principal(process_id, allow_finished=True)
        if error:
            return error
        workspace, error = authorized_workspace(workspace_id, process)
        if error:
            return error
        if process.get("process_id") != process.get("root_process_id"):
            return JSONResponse(status_code=403, content={"error": "only the root process finalizes its workspace"})
        status = payload.status if payload else "completed"
        name = payload.name if payload else None
        try:
            result = store.finalize_workspace(
                workspace_id, status=status, checkpoint_name=name
            )
        except Exception as error:
            return checkpoint_error(error)
        if result is None:
            return JSONResponse(status_code=404, content={"error": "workspace not found"})
        return result

    # -- workspace file API --------------------------------------------------
    @router.get("/{workspace_id}/files")
    def list_files(
        workspace_id: str,
        process_id: str | None = Header(default=None, alias="X-AAgent-Process-ID"),
    ):
        process, error = principal(process_id)
        if error:
            return error
        workspace, error = authorized_workspace(workspace_id, process)
        if error:
            return error
        files = [
            file for file in store.list_workspace_files(workspace_id)
            if can_access(process, file, "read")
        ]
        return {"items": files, "revision": workspace.get("next_file_revision", 0)}

    @router.post("/{workspace_id}/files", status_code=201)
    def create_file(
        payload: FileRequest,
        workspace_id: str,
        process_id: str | None = Header(default=None, alias="X-AAgent-Process-ID"),
    ):
        process, error = principal(process_id)
        if error:
            return error
        _, error = authorized_workspace(workspace_id, process)
        if error:
            return error
        if payload.permissions is not None:
            return denied("permission metadata update")
        try:
            name = validated_name(payload.name)
        except ValueError as error:
            return JSONResponse(status_code=400, content={"error": str(error)})
        levels = process_levels(process)
        permissions = {
            "runtime": dict(levels), "required": dict(levels),
            "checkpoints": normalize_checkpoint_permissions(process.get("permissions", {}).get("checkpoints")),
        }
        try:
            return store.create_workspace_file(workspace_id, name, payload.content, permissions)
        except Exception as error:
            return checkpoint_error(error)

    @router.get("/{workspace_id}/files/{file_id}")
    def get_file(
        workspace_id: str,
        file_id: str,
        process_id: str | None = Header(default=None, alias="X-AAgent-Process-ID"),
    ):
        process, error = principal(process_id)
        if error:
            return error
        _, error = authorized_workspace(workspace_id, process)
        if error:
            return error
        try:
            file = store.get_workspace_file(workspace_id, file_id)
        except Exception as error:
            return checkpoint_error(error)
        if not can_access(process, file, "read"):
            return denied("read")
        return file

    @router.put("/{workspace_id}/files/{file_id}")
    def update_file(
        payload: FileRequest,
        workspace_id: str,
        file_id: str,
        process_id: str | None = Header(default=None, alias="X-AAgent-Process-ID"),
    ):
        process, error = principal(process_id)
        if error:
            return error
        _, error = authorized_workspace(workspace_id, process)
        if error:
            return error
        try:
            name = validated_name(payload.name)
        except ValueError as error:
            return JSONResponse(status_code=400, content={"error": str(error)})
        if payload.revision is None:
            return JSONResponse(status_code=400, content={"error": "缺少文件 revision"})
        if payload.permissions is not None:
            return denied("permission metadata update")
        try:
            current = store.get_workspace_file(workspace_id, file_id)
        except Exception as error:
            return checkpoint_error(error)
        if not can_access(process, current, "write"):
            return denied("write")
        try:
            return store.update_workspace_file(
                workspace_id, file_id, name, payload.content, payload.revision
            )
        except Exception as error:
            return checkpoint_error(error)

    @router.patch("/{workspace_id}/files/{file_id}/pin")
    def update_file_pin(
        payload: FilePinRequest,
        workspace_id: str,
        file_id: str,
        process_id: str | None = Header(default=None, alias="X-AAgent-Process-ID"),
    ):
        process, error = principal(process_id)
        if error:
            return error
        _, error = authorized_workspace(workspace_id, process)
        if error:
            return error
        try:
            current = store.get_workspace_file(workspace_id, file_id)
            if not can_access(process, current, "write"):
                return denied("write")
            updated = store.set_workspace_file_pinned(
                workspace_id, file_id, payload.pinned, payload.revision
            )
            if not can_access(process, updated, "read"):
                updated.pop("content", None)
            return updated
        except Exception as error:
            return checkpoint_error(error)

    @router.delete("/{workspace_id}/files/{file_id}")
    def delete_file(
        revision: int,
        workspace_id: str,
        file_id: str,
        process_id: str | None = Header(default=None, alias="X-AAgent-Process-ID"),
    ):
        process, error = principal(process_id)
        if error:
            return error
        _, error = authorized_workspace(workspace_id, process)
        if error:
            return error
        try:
            current = store.get_workspace_file(workspace_id, file_id)
            if not can_access(process, current, "write"):
                return denied("write")
            store.delete_workspace_file(workspace_id, file_id, revision)
            return {"deleted": True, "file_id": file_id}
        except Exception as error:
            return checkpoint_error(error)

    # -- workspace-scoped checkpoint API -------------------------------------
    @router.get("/{workspace_id}/checkpoints")
    def list_workspace_checkpoints(
        workspace_id: str,
        process_id: str | None = Header(default=None, alias="X-AAgent-Process-ID"),
    ):
        process, error = principal(process_id)
        if error:
            return error
        _, error = authorized_workspace(workspace_id, process)
        if error:
            return error
        if response := checkpoint_access(process, "read"):
            return response
        return {"items": store.workspace_checkpoint_tree(workspace_id)["items"]}

    @router.get("/{workspace_id}/checkpoints/tree")
    def workspace_checkpoint_tree(
        workspace_id: str,
        process_id: str | None = Header(default=None, alias="X-AAgent-Process-ID"),
    ):
        process, error = principal(process_id)
        if error:
            return error
        _, error = authorized_workspace(workspace_id, process)
        if error:
            return error
        if response := checkpoint_access(process, "read"):
            return response
        return store.workspace_checkpoint_tree(workspace_id)

    @router.get("/{workspace_id}/checkpoints/{seq}/parent")
    def workspace_checkpoint_parent(
        seq: int = Path(ge=0),
        workspace_id: str = Path(min_length=1),
        process_id: str | None = Header(default=None, alias="X-AAgent-Process-ID"),
    ):
        process, error = principal(process_id)
        if error:
            return error
        _, error = authorized_workspace(workspace_id, process)
        if error:
            return error
        if response := checkpoint_access(process, "read"):
            return response
        try:
            chain = store.workspace_checkpoint_tree(workspace_id)["items"]
        except Exception as error:
            return checkpoint_error(error)
        if seq == 0:
            return {"seq": 0, "parent_seq": None}
        for checkpoint in chain:
            if checkpoint["seq"] == seq:
                return {"seq": seq, "parent_seq": checkpoint.get("parent_seq")}
        return JSONResponse(status_code=404, content={"error": "checkpoint not found"})

    @router.get("/{workspace_id}/checkpoints/{seq}/diff")
    def workspace_checkpoint_diff(
        seq: int = Path(ge=0),
        workspace_id: str = Path(min_length=1),
        process_id: str | None = Header(default=None, alias="X-AAgent-Process-ID"),
    ):
        process, error = principal(process_id)
        if error:
            return error
        _, error = authorized_workspace(workspace_id, process)
        if error:
            return error
        if response := checkpoint_access(process, "read"):
            return response
        try:
            if seq != 0:
                chain = store.workspace_checkpoint_tree(workspace_id)["items"]
                if seq not in {item["seq"] for item in chain}:
                    return JSONResponse(status_code=404, content={"error": "checkpoint not found"})
            result = store.checkpoint_diff(seq)
            result["changes"] = [
                change for change in result["changes"]
                if readable_change(process, change)
            ]
            return result
        except Exception as error:
            return checkpoint_error(error)

    @router.post("/{workspace_id}/checkpoints", status_code=201)
    def create_workspace_checkpoint(
        payload: CheckpointRequest,
        workspace_id: str,
        process_id: str | None = Header(default=None, alias="X-AAgent-Process-ID"),
    ):
        process, error = principal(process_id)
        if error:
            return error
        _, error = authorized_workspace(workspace_id, process)
        if error:
            return error
        if response := checkpoint_access(process, "create"):
            return response
        name = payload.name.strip()
        if not name:
            return JSONResponse(status_code=400, content={"error": "Checkpoint name cannot be empty"})
        try:
            event = store.create_workspace_checkpoint(workspace_id, name)
        except Exception as error:
            return checkpoint_error(error)
        event = dict(event)
        event.pop("files", None)
        return event

    @router.post("/{workspace_id}/checkpoints/{seq}/restore")
    def restore_workspace_checkpoint(
        seq: int = Path(ge=0),
        workspace_id: str = Path(min_length=1),
        process_id: str | None = Header(default=None, alias="X-AAgent-Process-ID"),
    ):
        process, error = principal(process_id)
        if error:
            return error
        _, error = authorized_workspace(workspace_id, process)
        if error:
            return error
        if response := checkpoint_access(process, "restore"):
            return response
        try:
            return store.restore_workspace_checkpoint(workspace_id, seq)
        except Exception as error:
            return checkpoint_error(error)

    return router
