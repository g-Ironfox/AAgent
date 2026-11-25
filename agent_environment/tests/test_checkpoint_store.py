import copy
import unittest
from unittest.mock import patch

from pymongo.errors import DuplicateKeyError, ServerSelectionTimeoutError

from checkpoint_store import (
    CheckpointConflictError,
    CheckpointMissingError,
    CheckpointStore,
    CheckpointStoreUnavailableError,
    FileConflictError,
    FileMissingError,
    FileNameConflictError,
    WorkspaceMissingError,
)
from permissions import normalize_permissions

_MISSING = object()


class FakeCursor(list):
    def sort(self, key, direction=1):
        return FakeCursor(sorted(self, key=lambda item: item.get(key, 0), reverse=direction < 0))

    def limit(self, count):
        return FakeCursor(self[:count])


def _get(document, dotted):
    value = document
    for part in dotted.split("."):
        if not isinstance(value, dict) or part not in value:
            return _MISSING
        value = value[part]
    return value


def _matches(document, query):
    for key, expected in query.items():
        actual = _get(document, key)
        if isinstance(expected, dict):
            if "$lt" in expected and not (actual is not _MISSING and actual < expected["$lt"]):
                return False
            if "$ne" in expected and actual == expected["$ne"]:
                return False
            if "$exists" in expected and (actual is not _MISSING) != expected["$exists"]:
                return False
            if "$in" in expected and actual not in expected["$in"]:
                return False
        elif actual != expected:
            return False
    return True


def _project(document, projection):
    if not projection:
        return dict(document)
    if all(value == 0 for value in projection.values()):
        return {key: value for key, value in document.items() if key not in projection}
    return {
        key: value for key, value in document.items()
        if projection.get(key) or any(
            field.split(".", 1)[0] == key for field, include in projection.items()
            if include and "." in field
        )
    }


class FakeCollection:
    def __init__(self, fail=False):
        self.documents = []
        self.fail = fail
        self.indexes = []

    def _check(self):
        if self.fail:
            raise ServerSelectionTimeoutError("MongoDB unavailable")

    def create_index(self, keys, **options):
        self._check()
        self.indexes.append((keys, options))

    def find(self, query=None, projection=None):
        self._check()
        return FakeCursor([
            _project(document, projection)
            for document in self.documents if _matches(document, query or {})
        ])

    def find_one(self, query, projection=None):
        self._check()
        for document in self.documents:
            if _matches(document, query):
                return _project(document, projection)
        return None

    def find_one_and_update(self, query, update, upsert=False, return_document=None):
        self._check()
        document = next((item for item in self.documents if _matches(item, query)), None)
        if document is None:
            if not upsert:
                return None
            document = {"_id": query["_id"], **update.get("$setOnInsert", {})}
            self.documents.append(document)
        if "$inc" in update:
            for key, amount in update["$inc"].items():
                document[key] = document.get(key, 0) + amount
        return dict(document)

    def insert_one(self, document):
        self._check()
        if any(item.get("_id") == document["_id"] for item in self.documents):
            raise DuplicateKeyError("duplicate _id", details={"keyPattern": {"_id": 1}})
        if (
            document.get("workspace_id")
            and document.get("name")
            and any(
                item.get("workspace_id") == document["workspace_id"]
                and item.get("name") == document["name"]
                for item in self.documents
            )
        ):
            raise DuplicateKeyError(
                "duplicate filename",
                details={"keyPattern": {"workspace_id": 1, "name": 1}},
            )
        self.documents.append(dict(document))

    def replace_one(self, query, document, upsert=False):
        self._check()
        for index, current in enumerate(self.documents):
            if _matches(current, query):
                self.documents[index] = dict(document)
                return
        if upsert:
            self.documents.append(dict(document))

    def delete_one(self, query):
        self._check()
        for index, current in enumerate(self.documents):
            if _matches(current, query):
                del self.documents[index]
                return

    def delete_many(self, query):
        self._check()
        self.documents = [item for item in self.documents if not _matches(item, query)]


class CheckpointStoreTest(unittest.TestCase):
    def setUp(self):
        self.checkpoints = FakeCollection()
        self.workspaces = FakeCollection()
        self.files = FakeCollection()
        self.store = CheckpointStore(self.checkpoints, self.workspaces, self.files)

    # -- checkpoint tree ---------------------------------------------------
    def test_user_creates_empty_root_and_forks_copy(self):
        root = self.store.create_checkpoint("initial")
        self.assertEqual(root["parent_seq"], None)
        self.assertEqual(root["files"], [])

        created = self.store.create_checkpoint_file(root["seq"], "main.flow", "{}")
        fork = self.store.fork_checkpoint(root["seq"], "fork")
        self.assertEqual(fork["parent_seq"], root["seq"])
        self.assertEqual([file["name"] for file in fork["files"]], ["main.flow"])
        self.assertNotEqual(fork["files"][0]["file_id"], "missing")
        self.assertEqual(created["file_id"], fork["files"][0]["file_id"])

        tree = self.store.checkpoint_tree()
        self.assertEqual([item["seq"] for item in tree["items"]], [root["seq"], fork["seq"]])
        self.assertEqual(tree["items"][1]["parent_seq"], root["seq"])
        self.assertNotIn("files", tree["items"][0])

    def test_checkpoint_can_be_renamed_and_only_leaf_can_be_deleted(self):
        root = self.store.create_checkpoint("root")
        child = self.store.fork_checkpoint(root["seq"], "child")
        renamed = self.store.rename_checkpoint(child["seq"], "renamed")
        self.assertEqual(renamed["name"], "renamed")

        with self.assertRaises(CheckpointConflictError):
            self.store.delete_checkpoint(root["seq"])
        self.store.delete_checkpoint(child["seq"])
        with self.assertRaises(CheckpointMissingError):
            self.store.get_checkpoint(child["seq"])

    def test_checkpoint_file_edits_are_isolated_and_diffed(self):
        checkpoint = self.store.create_checkpoint("base")
        file = self.store.create_checkpoint_file(
            checkpoint["seq"], "main.flow", "one\n",
            {"runtime": {"read": 1, "write": 1}, "required": {"read": 0, "write": 0}},
        )
        child = self.store.fork_checkpoint(checkpoint["seq"], "child")
        added = self.store.create_checkpoint_file(child["seq"], "added.flow", "new\n")
        diff = self.store.checkpoint_diff(child["seq"])
        self.assertEqual(diff["parent_seq"], checkpoint["seq"])
        self.assertEqual([change["status"] for change in diff["changes"]], ["added"])
        self.assertEqual(diff["changes"][0]["after_content"], "new\n")

        updated = self.store.update_checkpoint_file(
            checkpoint["seq"], file["file_id"], "main.flow", "two\n", file["revision"],
        )
        self.assertGreater(updated["revision"], file["revision"])
        self.assertEqual(
            self.store.get_checkpoint_file(child["seq"], file["file_id"])["content"], "one\n"
        )

        with self.assertRaises(FileConflictError):
            self.store.update_checkpoint_file(
                checkpoint["seq"], file["file_id"], "main.flow", "stale", file["revision"]
            )
        with self.assertRaises(FileNameConflictError):
            self.store.create_checkpoint_file(checkpoint["seq"], "main.flow")
        self.assertEqual(added["content"], "new\n")

    def test_checkpoint_reopen_and_permission_roundtrip(self):
        checkpoint = self.store.create_checkpoint("base")
        permissions = {
            "runtime": {"read": 3, "write": 2},
            "required": {"read": 1, "write": 1},
            "checkpoints": {"read": True, "create": False, "restore": True},
        }
        created = self.store.create_checkpoint_file(
            checkpoint["seq"], "task.flow", "{}", permissions
        )
        self.assertEqual(created["permissions"], normalize_permissions(permissions))

        reopened = CheckpointStore(self.checkpoints, self.workspaces, self.files)
        self.assertEqual(
            reopened.get_checkpoint_file(checkpoint["seq"], created["file_id"])["permissions"],
            normalize_permissions(permissions),
        )

    # -- workspaces --------------------------------------------------------
    def test_workspace_forks_checkpoint_and_isolates_files_and_revisions(self):
        checkpoint = self.store.create_checkpoint("base")
        file = self.store.create_checkpoint_file(checkpoint["seq"], "main.flow", "base")
        first = self.store.create_workspace(
            checkpoint["seq"], process_id="process-1", workflow_name="main.flow"
        )
        second = self.store.create_workspace(
            checkpoint["seq"], process_id="process-2", workflow_name="main.flow"
        )
        self.assertEqual(self.store.get_workspace(first["workspace_id"])["head_seq"], checkpoint["seq"])

        workspace_file = self.store.get_workspace_file(first["workspace_id"], file["file_id"])
        updated = self.store.update_workspace_file(
            first["workspace_id"], file["file_id"], "main.flow", "changed", workspace_file["revision"]
        )
        self.assertGreater(updated["revision"], workspace_file["revision"])
        self.assertEqual(
            self.store.get_workspace_file(second["workspace_id"], file["file_id"])["content"], "base"
        )
        self.assertEqual(
            self.store.get_checkpoint_file(checkpoint["seq"], file["file_id"])["content"], "base"
        )

    def test_tree_keeps_same_source_workspaces_separate_and_tracks_current_head(self):
        base = self.store.create_checkpoint("base")
        self.store.create_checkpoint_file(base["seq"], "main.flow", "v1")
        first = self.store.create_workspace(
            base["seq"], process_id="p1", workflow_name="main.flow"
        )
        second = self.store.create_workspace(
            base["seq"], process_id="p2", workflow_name="main.flow"
        )
        first_id = first["workspace_id"]
        self.workspaces.documents[0]["_workspace_token"] = "must-not-leak"
        manual = self.store.create_workspace_checkpoint(first_id, "manual")
        tree = self.store.checkpoint_tree()
        self.assertEqual([item["seq"] for item in tree["items"]], [base["seq"], manual["seq"]])
        workspaces = {item["workspace_id"]: item for item in tree["workspaces"]}
        self.assertEqual(set(workspaces), {first_id, second["workspace_id"]})
        self.assertEqual(workspaces[first_id]["head_seq"], manual["seq"])
        self.assertEqual(workspaces[second["workspace_id"]]["head_seq"], base["seq"])
        self.assertEqual(workspaces[first_id], {
            "workspace_id": first_id, "checkpoint_seq": base["seq"],
            "head_seq": manual["seq"], "process_id": "p1", "workflow_name": "main.flow",
            "status": "running", "created_at": first["created_at"], "file_count": 1,
            "read_only": True, "protected": True,
        })
        for seq in (base["seq"], 0):
            self.store.restore_workspace_checkpoint(first_id, seq)
            item = next(item for item in self.store.checkpoint_tree()["workspaces"]
                        if item["workspace_id"] == first_id)
            self.assertEqual(item["head_seq"], seq)
            self.assertEqual(item["checkpoint_seq"], base["seq"])

    def test_inspect_returns_metadata_and_changes_against_current_head_without_writes(self):
        base = self.store.create_checkpoint("base")
        changed = self.store.create_checkpoint_file(base["seq"], "changed.txt", "before\n")
        deleted = self.store.create_checkpoint_file(base["seq"], "deleted.txt", "gone\n")
        self.store.create_checkpoint_file(base["seq"], "unchanged.txt", "same\n")
        workspace = self.store.create_workspace(base["seq"], process_id="p", workflow_name="main.flow")
        workspace_id = workspace["workspace_id"]
        changed_file = self.store.get_workspace_file(workspace_id, changed["file_id"])
        self.store.update_workspace_file(
            workspace_id, changed["file_id"], "renamed.txt", "after\n", changed_file["revision"]
        )
        deleted_file = self.store.get_workspace_file(workspace_id, deleted["file_id"])
        self.store.delete_workspace_file(workspace_id, deleted["file_id"], deleted_file["revision"])
        added = self.store.create_workspace_file(workspace_id, "added.txt", "new\n")
        before = copy.deepcopy((self.checkpoints.documents, self.workspaces.documents, self.files.documents))
        result = self.store.inspect_workspace(workspace_id)
        self.assertEqual(result["parent_seq"], base["seq"])
        self.assertTrue(result["workspace"]["read_only"])
        self.assertTrue(result["workspace"]["protected"])
        self.assertEqual(result["workspace"]["file_count"], 3)
        self.assertEqual({item["name"] for item in result["items"]},
                         {"renamed.txt", "added.txt", "unchanged.txt"})
        self.assertTrue(all("content" not in item for item in result["items"]))
        changes = {item["file_id"]: item for item in result["changes"]}
        self.assertEqual({key: value["status"] for key, value in changes.items()}, {
            changed["file_id"]: "modified", deleted["file_id"]: "deleted", added["file_id"]: "added",
        })
        self.assertEqual(changes[changed["file_id"]]["before_content"], "before\n")
        self.assertEqual(changes[changed["file_id"]]["after_content"], "after\n")
        self.assertIn("-before\n+after\n", changes[changed["file_id"]]["diff"])
        self.assertEqual(before, (self.checkpoints.documents, self.workspaces.documents, self.files.documents))

        manual = self.store.create_workspace_checkpoint(workspace_id, "manual")
        result = self.store.inspect_workspace(workspace_id)
        self.assertEqual(result["parent_seq"], manual["seq"])
        self.assertEqual(result["changes"], [])
        self.store.restore_workspace_checkpoint(workspace_id, base["seq"])
        result = self.store.inspect_workspace(workspace_id)
        self.assertEqual(result["parent_seq"], base["seq"])
        self.assertEqual(result["changes"], [])
        self.store.restore_workspace_checkpoint(workspace_id, 0)
        self.store.create_workspace_file(workspace_id, "from-empty.txt", "new root\n")
        result = self.store.inspect_workspace(workspace_id)
        self.assertIsNone(result["parent_seq"])
        self.assertEqual(result["workspace"]["head_seq"], 0)
        self.assertEqual(result["workspace"]["checkpoint_seq"], base["seq"])
        self.assertEqual([change["status"] for change in result["changes"]], ["added"])

    def test_admin_reads_keep_checkpoint_and_workspace_reads_in_same_lock(self):
        base = self.store.create_checkpoint("base")
        workspace = self.store.create_workspace(base["seq"], process_id="p", workflow_name="main.flow")
        # Each database read must happen before the outer read operation releases
        # the lock, so finalize cannot replace a workspace between these reads.
        real_lock = self.store._lock
        with patch.object(self.store, "_lock", wraps=real_lock) as lock:
            lock.__enter__.side_effect = real_lock.__enter__
            lock.__exit__.side_effect = real_lock.__exit__
            def locked_read(operation):
                self.assertTrue(real_lock._is_owned())
                self.assertEqual(lock.__exit__.call_count, 0)
                return operation()
            with patch.object(self.store, "_read", side_effect=locked_read):
                self.store.checkpoint_tree()
            lock.reset_mock()
            with patch.object(self.store, "_read", side_effect=locked_read):
                self.store.inspect_workspace(workspace["workspace_id"])

    def test_workspace_file_name_must_be_unique_inside_workspace(self):
        checkpoint = self.store.create_checkpoint("base")
        self.store.create_checkpoint_file(checkpoint["seq"], "main.flow", "{}")
        workspace = self.store.create_workspace(
            checkpoint["seq"], process_id="p", workflow_name="main.flow"
        )
        with self.assertRaises(FileNameConflictError):
            self.store.create_workspace_file(workspace["workspace_id"], "main.flow")
        other = self.store.create_workspace_file(workspace["workspace_id"], "note.txt", "x")
        with self.assertRaises(FileNameConflictError):
            self.store.update_workspace_file(
                workspace["workspace_id"], other["file_id"], "main.flow", "x", other["revision"]
            )
        with self.assertRaises(FileConflictError):
            self.store.delete_workspace_file(
                workspace["workspace_id"], other["file_id"], other["revision"] + 1
            )

    def test_manual_checkpoint_and_restore_move_the_workspace_head(self):
        base = self.store.create_checkpoint("base")
        self.store.create_checkpoint_file(base["seq"], "main.flow", "v1")
        workspace = self.store.create_workspace(
            base["seq"], process_id="p", workflow_name="main.flow"
        )
        workspace_id = workspace["workspace_id"]
        file = next(file for file in self.store.list_workspace_files(workspace_id) if file["name"] == "main.flow")
        changed = self.store.update_workspace_file(
            workspace_id, file["file_id"], "main.flow", "v2", file["revision"]
        )
        manual = self.store.create_workspace_checkpoint(workspace_id, "manual")
        self.assertEqual(manual["parent_seq"], base["seq"])
        self.assertEqual(self.store.get_workspace(workspace_id)["head_seq"], manual["seq"])

        tree = self.store.workspace_checkpoint_tree(workspace_id)
        self.assertEqual([item["seq"] for item in tree["items"]], [base["seq"], manual["seq"]])
        self.assertEqual(tree["head_seq"], manual["seq"])

        restored = self.store.restore_workspace_checkpoint(workspace_id, base["seq"])
        self.assertEqual(restored["seq"], base["seq"])
        restored_file = self.store.get_workspace_file(workspace_id, file["file_id"])
        self.assertEqual(restored_file["content"], "v1")
        self.assertGreater(restored_file["revision"], changed["revision"])
        self.assertEqual(self.store.get_workspace(workspace_id)["head_seq"], base["seq"])

        with self.assertRaises(CheckpointMissingError):
            self.store.restore_workspace_checkpoint(workspace_id, 999)

    def test_restore_rejects_checkpoint_outside_workspace_branch(self):
        base = self.store.create_checkpoint("base")
        sibling = self.store.fork_checkpoint(base["seq"], "sibling")
        workspace = self.store.create_workspace(
            base["seq"], process_id="p", workflow_name="main.flow"
        )
        with self.assertRaises(CheckpointMissingError):
            self.store.restore_workspace_checkpoint(workspace["workspace_id"], sibling["seq"])

    def test_finalize_saves_child_of_head_and_destroys_workspace(self):
        base = self.store.create_checkpoint("base")
        self.store.create_checkpoint_file(base["seq"], "main.flow", "v1")
        workspace = self.store.create_workspace(
            base["seq"], process_id="p", workflow_name="main.flow"
        )
        workspace_id = workspace["workspace_id"]
        file = next(file for file in self.store.list_workspace_files(workspace_id) if file["name"] == "main.flow")
        self.store.update_workspace_file(
            workspace_id, file["file_id"], "main.flow", "v2", file["revision"]
        )
        result = self.store.finalize_workspace(workspace_id, status="completed")
        checkpoint = result["checkpoint"]
        self.assertEqual(checkpoint["parent_seq"], base["seq"])
        self.assertTrue(checkpoint["auto"])
        self.assertEqual(checkpoint["files"][0]["content"], "v2")

        with self.assertRaises(WorkspaceMissingError):
            self.store.get_workspace(workspace_id)
        self.assertEqual(self.store.list_workspaces(), [])
        tree = self.store.checkpoint_tree()
        self.assertEqual([item["seq"] for item in tree["items"]], [base["seq"], checkpoint["seq"]])
        self.assertEqual(tree["workspaces"], [])
        self.assertEqual(tree["items"][-1]["source_workspace_id"], workspace_id)
        with self.assertRaises(WorkspaceMissingError):
            self.store.inspect_workspace(workspace_id)
        self.assertIsNone(self.store.finalize_workspace(workspace_id, status="completed"))

    def test_editing_source_checkpoint_does_not_change_running_workspace(self):
        checkpoint = self.store.create_checkpoint("base")
        file = self.store.create_checkpoint_file(checkpoint["seq"], "main.flow", "v1")
        workspace = self.store.create_workspace(
            checkpoint["seq"], process_id="p", workflow_name="main.flow"
        )
        self.store.update_checkpoint_file(
            checkpoint["seq"], file["file_id"], "main.flow", "edited", file["revision"]
        )
        self.assertEqual(
            self.store.get_workspace_file(workspace["workspace_id"], file["file_id"])["content"], "v1"
        )

    def test_restore_empty_workspace_and_finalize_creates_root(self):
        checkpoint = self.store.create_checkpoint("base")
        self.store.create_checkpoint_file(checkpoint["seq"], "main.flow", "{}")
        workspace = self.store.create_workspace(
            checkpoint["seq"], process_id="p", workflow_name="main.flow"
        )
        restored = self.store.restore_workspace_checkpoint(workspace["workspace_id"], 0)
        self.assertEqual(restored["seq"], 0)
        self.assertEqual(self.store.list_workspace_files(workspace["workspace_id"]), [])
        self.assertEqual(
            self.store.workspace_checkpoint_tree(workspace["workspace_id"]),
            {"items": [], "head_seq": 0},
        )
        result = self.store.finalize_workspace(
            workspace["workspace_id"], status="completed"
        )
        self.assertIsNone(result["checkpoint"]["parent_seq"])
        self.assertEqual(result["checkpoint"]["files"], [])

    def test_discard_workspace_removes_files_without_checkpoint(self):
        checkpoint = self.store.create_checkpoint("base")
        workspace = self.store.create_workspace(
            checkpoint["seq"], process_id="p", workflow_name="main.flow"
        )
        self.store.delete_workspace(workspace["workspace_id"])
        self.assertEqual(self.store.list_workspaces(), [])
        self.assertEqual(self.store.list_checkpoint_files(checkpoint["seq"]), [])
        self.assertEqual([item["seq"] for item in self.store.checkpoint_tree()["items"]], [checkpoint["seq"]])

    # -- errors ------------------------------------------------------------
    def test_missing_store_is_reported_without_blocking_construction(self):
        store = CheckpointStore(
            FakeCollection(fail=True), FakeCollection(fail=True), FakeCollection(fail=True)
        )
        with self.assertRaises(CheckpointStoreUnavailableError):
            store.list_checkpoints()

    def test_missing_entities_raise_typed_errors(self):
        with self.assertRaises(CheckpointMissingError):
            self.store.get_checkpoint(999)
        with self.assertRaises(WorkspaceMissingError):
            self.store.get_workspace("missing")
        checkpoint = self.store.create_checkpoint("base")
        with self.assertRaises(FileMissingError):
            self.store.get_checkpoint_file(checkpoint["seq"], "missing")
        with self.assertRaises(FileMissingError):
            self.store.get_workspace_file("missing", "missing")


if __name__ == "__main__":
    unittest.main()
