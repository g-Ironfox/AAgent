import json
import unittest
from types import SimpleNamespace

from checkpoint_store import CheckpointStore, WorkspaceMissingError
from files import (
    CheckpointRequest,
    FilePinRequest,
    FileRequest,
    create_checkpoint_admin_router,
    create_workspace_router,
)
from processes import CreateProcessRequest, create_processes_router
from permissions import normalize_permissions
from tests.test_checkpoint_store import FakeCollection


def endpoint(router, path, method):
    return next(
        route.endpoint for route in router.routes
        if route.path == path and method in route.methods
    )


class FakeRedis:
    def __init__(self, fail=False):
        self.events = []
        self.fail = fail

    def lpush(self, key, value):
        if self.fail:
            from redis.exceptions import RedisError
            raise RedisError("offline")
        self.events.append((key, value))


def workflow_document(name):
    return {
        "schema_version": "2.0",
        "metadata": {"name": name},
        "nodes": [],
        "connections": [],
        "input_ports": [{"name": "task", "type": "content"}],
        "output_ports": [],
    }


class WorkspaceApiTest(unittest.TestCase):
    def setUp(self):
        self.store = CheckpointStore(
            FakeCollection(), FakeCollection(), FakeCollection()
        )
        self.checkpoint = self.store.create_checkpoint("base")
        self.file = self.store.create_checkpoint_file(
            self.checkpoint["seq"], "main.flow", json.dumps(workflow_document("main")),
        )
        self.process = {
            "process_id": "root-1",
            "process_type": "workflow",
            "root_process_id": "root-1",
            "workspace_id": None,
            "_workspace_token": "secret",
            "status": "running",
            "permissions": {
                "runtime": {"read": 2, "write": 2},
                "checkpoints": {"read": True, "create": True, "restore": True},
            },
        }
        self.workspace = self.store.create_workspace(
            self.checkpoint["seq"], process_id="root-1", workflow_name="main.flow"
        )
        self.process["workspace_id"] = self.workspace["workspace_id"]
        self.child = {
            **self.process,
            "process_id": "child-1",
            "parent_process_id": "root-1",
            "_workspace_token": "child-secret",
        }
        self.router = create_workspace_router(
            self.store, lambda process_id: {
                "root-1": self.process, "child-1": self.child
            }.get(process_id)
        )

    def identity(self, process="root-1"):
        token = "secret" if process == "root-1" else "child-secret"
        return f"{process}:{token}"

    def test_workspace_file_api_is_scoped_and_requires_identity(self):
        list_files = endpoint(self.router, "/api/workspaces/{workspace_id}/files", "GET")
        self.assertEqual(list_files(self.workspace["workspace_id"]).status_code, 403)
        forged = list_files(self.workspace["workspace_id"], "root-1:wrong")
        self.assertEqual(forged.status_code, 403)

        listing = list_files(self.workspace["workspace_id"], self.identity())
        self.assertEqual([item["name"] for item in listing["items"]], ["main.flow"])
        child_listing = list_files(self.workspace["workspace_id"], self.identity("child-1"))
        self.assertEqual(len(child_listing["items"]), 1)

        other = self.store.create_workspace(
            self.checkpoint["seq"], process_id="root-2", workflow_name="main.flow"
        )
        denied = list_files(other["workspace_id"], self.identity())
        self.assertEqual(denied.status_code, 403)

    def test_workspace_file_permissions_are_enforced(self):
        hidden = self.store.create_workspace_file(
            self.workspace["workspace_id"], "hidden.txt", "secret",
            {"runtime": {"read": 0, "write": 0}, "required": {"read": 5, "write": 0}},
        )
        get_file = endpoint(
            self.router, "/api/workspaces/{workspace_id}/files/{file_id}", "GET"
        )
        denied = get_file(self.workspace["workspace_id"], hidden["file_id"], self.identity())
        self.assertEqual(denied.status_code, 403)
        allowed = get_file(self.workspace["workspace_id"], self.file["file_id"], self.identity())
        self.assertEqual(allowed["name"], "main.flow")

        create = endpoint(self.router, "/api/workspaces/{workspace_id}/files", "POST")
        created = create(
            FileRequest(name="child.txt", content="x"),
            self.workspace["workspace_id"], self.identity(),
        )
        self.assertEqual(
            created["permissions"], normalize_permissions({
                "runtime": {"read": 2, "write": 2},
                "required": {"read": 2, "write": 2},
                "checkpoints": {"read": True, "create": True, "restore": True},
            })
        )
        forged = create(
            FileRequest(name="forged.txt", permissions={
                "runtime": {"read": 0, "write": 0},
                "required": {"read": 0, "write": 0},
            }),
            self.workspace["workspace_id"], self.identity(),
        )
        self.assertEqual(forged.status_code, 403)

    def test_workspace_checkpoint_permissions_are_independent(self):
        tree = endpoint(
            self.router, "/api/workspaces/{workspace_id}/checkpoints/tree", "GET"
        )
        create = endpoint(
            self.router, "/api/workspaces/{workspace_id}/checkpoints", "POST"
        )
        self.process["permissions"]["checkpoints"] = {
            "read": False, "create": False, "restore": False
        }
        self.assertEqual(
            tree(self.workspace["workspace_id"], self.identity()).status_code, 403
        )
        self.process["permissions"]["checkpoints"] = {
            "read": True, "create": False, "restore": False
        }
        result = tree(self.workspace["workspace_id"], self.identity())
        self.assertEqual([item["seq"] for item in result["items"]], [self.checkpoint["seq"]])
        self.process["permissions"]["checkpoints"] = {
            "read": False, "create": True, "restore": False
        }
        created = create(
            CheckpointRequest(name="manual"),
            self.workspace["workspace_id"], self.identity(),
        )
        self.assertNotIn("files", created)
        self.assertEqual(created["parent_seq"], self.checkpoint["seq"])
        self.process["permissions"]["checkpoints"] = {
            "read": False, "create": False, "restore": True
        }
        restore = endpoint(
            self.router, "/api/workspaces/{workspace_id}/checkpoints/{seq}/restore", "POST"
        )
        restored = restore(
            self.checkpoint["seq"], self.workspace["workspace_id"], self.identity()
        )
        self.assertEqual(restored["seq"], self.checkpoint["seq"])

    def test_child_process_cannot_finalize_root_workspace(self):
        finalize = endpoint(
            self.router, "/api/workspaces/{workspace_id}/finalize", "POST"
        )
        denied = finalize(self.workspace["workspace_id"], None, self.identity("child-1"))
        self.assertEqual(denied.status_code, 403)

        self.process["status"] = "completed"
        result = finalize(self.workspace["workspace_id"], None, self.identity())
        self.assertEqual(result["checkpoint"]["parent_seq"], self.checkpoint["seq"])
        with self.assertRaises(WorkspaceMissingError):
            self.store.get_workspace(self.workspace["workspace_id"])

    def test_workspace_checkpoint_tree_only_contains_branch(self):
        sibling = self.store.fork_checkpoint(self.checkpoint["seq"], "sibling")
        tree = endpoint(
            self.router, "/api/workspaces/{workspace_id}/checkpoints/tree", "GET"
        )(self.workspace["workspace_id"], self.identity())
        self.assertEqual([item["seq"] for item in tree["items"]], [self.checkpoint["seq"]])
        self.assertEqual(tree["head_seq"], self.checkpoint["seq"])
        self.assertNotIn(sibling["seq"], [item["seq"] for item in tree["items"]])

    def test_admin_checkpoint_api_creates_edits_forks_and_diffs(self):
        router = create_checkpoint_admin_router(self.store)
        create = endpoint(router, "/api/checkpoints", "POST")
        created = create(CheckpointRequest(name="empty"))
        self.assertEqual(created["files"], [])

        create_file = endpoint(router, "/api/checkpoints/{seq}/files", "POST")
        file = create_file(FileRequest(name="a.flow", content="a"), created["seq"])
        update = endpoint(router, "/api/checkpoints/{seq}/files/{file_id}", "PUT")
        updated = update(
            FileRequest(name="a.flow", content="b", revision=file["revision"]),
            created["seq"], file["file_id"],
        )
        self.assertEqual(updated["content"], "b")
        pin = endpoint(router, "/api/checkpoints/{seq}/files/{file_id}/pin", "PATCH")
        self.assertTrue(pin(FilePinRequest(pinned=True, revision=updated["revision"]),
                            created["seq"], file["file_id"])["pinned"])

        fork = create(CheckpointRequest(name="forked", parent_seq=created["seq"]))
        self.assertEqual(fork["parent_seq"], created["seq"])
        self.assertEqual(len(fork["files"]), 1)
        fork_file = fork["files"][0]
        update(
            FileRequest(name="a.flow", content="c", revision=fork_file["revision"]),
            fork["seq"], fork_file["file_id"],
        )
        diff = endpoint(router, "/api/checkpoints/{seq}/diff", "GET")(fork["seq"])
        self.assertEqual(diff["parent_seq"], created["seq"])
        self.assertEqual(len(diff["changes"]), 1)
        self.assertEqual(diff["changes"][0]["status"], "modified")

        delete = endpoint(router, "/api/checkpoints/{seq}", "DELETE")
        self.assertEqual(delete(created["seq"]).status_code, 409)
        self.assertTrue(delete(fork["seq"])["deleted"])

    def test_admin_tree_separates_workspaces_and_only_enriches_process_status(self):
        second = self.store.create_workspace(
            self.checkpoint["seq"], process_id="root-2", workflow_name="other.flow"
        )
        def lookup(process_id):
            if process_id == "root-1":
                return {**self.process, "status": "paused"}
            return None
        router = create_checkpoint_admin_router(self.store, lookup)
        tree = endpoint(router, "/api/checkpoints/tree", "GET")()
        self.assertEqual([item["seq"] for item in tree["items"]], [self.checkpoint["seq"]])
        workspaces = {item["workspace_id"]: item for item in tree["workspaces"]}
        first = workspaces[self.workspace["workspace_id"]]
        self.assertEqual(first["process_status"], "paused")
        self.assertEqual(first["status"], "running")
        self.assertTrue(first["read_only"])
        self.assertTrue(first["protected"])
        self.assertNotIn("_workspace_token", first)
        self.assertNotIn("permissions", first)
        self.assertNotIn("process_status", workspaces[second["workspace_id"]])
        plain = endpoint(create_checkpoint_admin_router(self.store), "/api/checkpoints/tree", "GET")()
        self.assertEqual(len(plain["workspaces"]), 2)
        self.assertTrue(all("process_status" not in item for item in plain["workspaces"]))

        def offline(_):
            raise RuntimeError("process lookup offline")
        with self.assertLogs("files", level="ERROR"):
            degraded = endpoint(create_checkpoint_admin_router(self.store, offline), "/api/checkpoints/tree", "GET")()
        self.assertEqual(degraded, plain)

    def test_admin_inspect_includes_metadata_and_diff_and_denies_any_identity(self):
        workspace_id = self.workspace["workspace_id"]
        self.store.create_workspace_file(
            workspace_id, "hidden.txt", "secret\n",
            {"runtime": {"read": 0, "write": 0}, "required": {"read": 5, "write": 5}},
        )
        inspect = endpoint(self.router, "/api/workspaces/{workspace_id}/inspect", "GET")
        before = self.store.get_workspace(workspace_id)
        result = inspect(workspace_id, None)
        self.assertEqual(result["workspace"]["process_status"], "running")
        self.assertNotIn("_workspace_token", result["workspace"])
        self.assertEqual({item["name"] for item in result["items"]}, {"main.flow", "hidden.txt"})
        self.assertTrue(all("content" not in item for item in result["items"]))
        self.assertEqual(result["parent_seq"], self.checkpoint["seq"])
        self.assertEqual(result["changes"][0]["after_content"], "secret\n")
        self.assertEqual(self.store.get_workspace(workspace_id), before)
        self.assertEqual(len(self.store.list_checkpoints()), 1)
        for identity in (self.identity(), self.identity("child-1"), "root-1:forged", ""):
            with self.subTest(identity=identity):
                self.assertEqual(inspect(workspace_id, identity).status_code, 403)
        self.assertEqual(inspect("missing", None).status_code, 404)

        plain_inspect = endpoint(create_workspace_router(self.store), "/api/workspaces/{workspace_id}/inspect", "GET")
        self.assertNotIn("process_status", plain_inspect(workspace_id, None)["workspace"])
        def offline(_):
            raise RuntimeError("process lookup offline")
        failed_inspect = endpoint(create_workspace_router(self.store, offline), "/api/workspaces/{workspace_id}/inspect", "GET")
        with self.assertLogs("files", level="ERROR"):
            degraded = failed_inspect(workspace_id, None)
        self.assertEqual(degraded, plain_inspect(workspace_id, None))

    def test_admin_inspect_http_accepts_no_header_and_rejects_present_identity(self):
        import asyncio
        from fastapi import FastAPI

        app = FastAPI()
        app.include_router(self.router)
        path = f"/api/workspaces/{self.workspace['workspace_id']}/inspect"

        async def request(headers):
            messages = []

            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(message):
                messages.append(message)

            await app({
                "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                "method": "GET", "scheme": "http", "path": path,
                "raw_path": path.encode(), "root_path": "", "query_string": b"",
                "headers": headers, "server": ("testserver", 80), "client": ("testclient", 1),
            }, receive, send)
            status = next(message["status"] for message in messages if message["type"] == "http.response.start")
            body = b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")
            return status, json.loads(body)

        status, result = asyncio.run(request([]))
        self.assertEqual(status, 200)
        self.assertTrue(result["workspace"]["protected"])
        self.assertTrue(all("content" not in item for item in result["items"]))
        for identity in (b"", b"root-1:secret", b"root-1:forged"):
            with self.subTest(identity=identity):
                status, _ = asyncio.run(request([(b"x-aagent-process-id", identity)]))
                self.assertEqual(status, 403)

    def test_admin_cannot_discard_protected_workspace_and_runtime_can_still_write(self):
        workspace_id = self.workspace["workspace_id"]
        discard = endpoint(self.router, "/api/workspaces/{workspace_id}", "DELETE")
        rejected = discard(workspace_id)
        self.assertEqual(rejected.status_code, 403)
        self.assertIn("protected", json.loads(rejected.body)["error"])
        self.assertEqual(discard("missing").status_code, 404)
        current = self.store.get_workspace_file(workspace_id, self.file["file_id"])
        update = endpoint(self.router, "/api/workspaces/{workspace_id}/files/{file_id}", "PUT")
        for identity in (self.identity(), self.identity("child-1")):
            current = update(
                FileRequest(name="main.flow", content="updated", revision=current["revision"]),
                workspace_id, self.file["file_id"], identity,
            )
            self.assertEqual(current["content"], "updated")
        inspect = endpoint(self.router, "/api/workspaces/{workspace_id}/inspect", "GET")
        self.assertEqual(inspect(workspace_id, None)["changes"][0]["after_content"], "updated")

    def test_process_creation_creates_workspace_and_queues_event(self):
        redis = FakeRedis()
        router = create_processes_router(redis, self.store)
        options = endpoint(router, "/api/processes/workflow-options", "GET")(
            self.checkpoint["seq"]
        )
        self.assertEqual(len(options["items"]), 1)
        self.assertEqual(options["items"][0]["input_ports"][0]["name"], "task")

        create = endpoint(router, "/api/processes", "POST")
        result = create(CreateProcessRequest(
            checkpoint_seq=self.checkpoint["seq"],
            workflow_file_id=self.file["file_id"],
            terminal_id="terminal-1",
            inputs={"task": "hello"},
        ))
        self.assertEqual(result["checkpoint_seq"], self.checkpoint["seq"])
        workspace = self.store.get_workspace(result["workspace_id"])
        self.assertEqual(workspace["process_id"], result["process_id"])
        event = json.loads(redis.events[0][1])
        self.assertEqual(event["workspace_id"], result["workspace_id"])
        self.assertEqual(event["process_id"], result["process_id"])
        self.assertEqual(event["workflow_content"], self.file["content"])

        missing = create(CreateProcessRequest(
            checkpoint_seq=self.checkpoint["seq"],
            workflow_file_id="missing",
            terminal_id="terminal-2",
        ))
        self.assertEqual(missing.status_code, 404)

    def test_process_creation_removes_workspace_when_queue_is_down(self):
        router = create_processes_router(FakeRedis(fail=True), self.store)
        create = endpoint(router, "/api/processes", "POST")
        response = create(CreateProcessRequest(
            checkpoint_seq=self.checkpoint["seq"],
            workflow_file_id=self.file["file_id"],
            terminal_id="terminal-1",
        ))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            [workspace["workspace_id"] for workspace in self.store.list_workspaces()],
            [self.workspace["workspace_id"]],
        )


if __name__ == "__main__":
    unittest.main()
