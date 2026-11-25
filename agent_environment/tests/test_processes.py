import json
import unittest
from unittest.mock import MagicMock

from fastapi.responses import JSONResponse
from checkpoint_store import CheckpointMissingError, FileMissingError
from processes import CreateProcessRequest, create_processes_router
from redis.exceptions import ConnectionError as RedisConnectionError


class ProcessCreationApiTest(unittest.TestCase):
    def setUp(self):
        self.redis = MagicMock()
        self.store = MagicMock()
        router = create_processes_router(self.redis, self.store)
        self.create = next(route.endpoint for route in router.routes if route.path == "/api/processes")
        self.kill = next(route.endpoint for route in router.routes
                         if route.path == "/api/processes/{process_id}/kill")
        self.workflow_options = next(
            route.endpoint for route in router.routes
            if route.path == "/api/processes/workflow-options"
        )
        self.store.get_checkpoint.return_value = {
            "seq": 1, "name": "base", "files": [],
        }

    def test_workflow_options_are_listed_from_valid_files(self):
        self.store.get_checkpoint.return_value = {
            "seq": 1,
            "name": "base",
            "files": [{
                "file_id": "file-1",
                "name": "demo.json",
                "content": json.dumps({
                    "schema_version": "2.0",
                    "input_ports": [],
                    "output_ports": [],
                    "nodes": [],
                    "connections": [],
                }),
            }],
        }

        result = self.workflow_options(checkpoint_seq=1)

        self.assertEqual(result["items"][0]["file_id"], "file-1")
        self.assertEqual(result["items"][0]["checkpoint_seq"], 1)

    def test_creation_creates_workspace_and_queues_public_identity(self):
        content = '{"schema_version":"2.0","nodes":[]}'
        self.store.get_checkpoint_file.return_value = {
            "file_id": "file-1", "name": "demo.flow", "content": content,
        }
        self.store.create_workspace.return_value = {"workspace_id": "workspace-1"}

        result = self.create(CreateProcessRequest(
            checkpoint_seq=1,
            workflow_file_id="file-1",
            terminal_id="frontend-terminal",
            inputs={"text": "hello"},
        ))

        self.store.create_workspace.assert_called_once()
        self.redis.lpush.assert_called_once()
        queue_name, raw_event = self.redis.lpush.call_args.args
        self.assertEqual(queue_name, "external_events")
        event = json.loads(raw_event)
        self.assertEqual(event["type"], "create_process")
        self.assertEqual(event["workspace_id"], "workspace-1")
        self.assertEqual(event["process_id"], result["process_id"])
        self.assertEqual(event["checkpoint_seq"], 1)
        self.assertEqual(event["workflow_content"], content)
        self.assertEqual(event["workflow_file_id"], "file-1")
        self.assertEqual(event["workflow_name"], "demo.flow")
        self.assertEqual(event["inputs"], {"text": "hello"})
        self.assertEqual(event["terminal_id"], "frontend-terminal")
        self.assertEqual(result["workspace_id"], "workspace-1")
        self.assertEqual(result["checkpoint_seq"], 1)

    def test_invalid_workflow_payload_does_not_create_workspace_or_queue(self):
        self.store.get_checkpoint_file.return_value = {
            "file_id": "file-1", "name": "demo.flow", "content": "[]",
        }

        result = self.create(CreateProcessRequest(
            checkpoint_seq=1, workflow_file_id="file-1", terminal_id="frontend-terminal"
        ))

        self.assertIsInstance(result, JSONResponse)
        self.assertEqual(result.status_code, 400)
        self.redis.lpush.assert_not_called()
        self.store.create_workspace.assert_not_called()

    def test_missing_workflow_returns_not_found(self):
        self.store.get_checkpoint_file.side_effect = FileMissingError("missing")

        result = self.create(CreateProcessRequest(
            checkpoint_seq=1, workflow_file_id="file-1", terminal_id="frontend-terminal"
        ))

        self.assertEqual(result.status_code, 404)
        self.redis.lpush.assert_not_called()

    def test_missing_checkpoint_returns_not_found(self):
        self.store.get_checkpoint.side_effect = CheckpointMissingError(9)

        result = self.create(CreateProcessRequest(
            checkpoint_seq=9, workflow_file_id="file-1", terminal_id="frontend-terminal"
        ))

        self.assertEqual(result.status_code, 404)
        self.redis.lpush.assert_not_called()

    def test_queue_failure_removes_workspace_and_returns_service_unavailable(self):
        self.store.get_checkpoint_file.return_value = {
            "file_id": "file-1", "name": "demo.flow", "content": "{}",
        }
        self.store.create_workspace.return_value = {"workspace_id": "workspace-1"}
        self.redis.lpush.side_effect = RedisConnectionError("offline")

        result = self.create(CreateProcessRequest(
            checkpoint_seq=1, workflow_file_id="file-1", terminal_id="frontend-terminal"
        ))

        self.assertEqual(result.status_code, 503)
        self.store.delete_workspace.assert_called_once_with("workspace-1")

    def test_kill_queues_runtime_command(self):
        result = self.kill("process-1")

        self.assertEqual(result, {"status": "queued", "process_id": "process-1"})
        self.redis.lpush.assert_called_once_with(
            "external_events", json.dumps({"type": "kill_process", "process_id": "process-1"}),
        )

    def test_kill_rejects_invalid_process_id(self):
        result = self.kill(" ")

        self.assertEqual(result.status_code, 400)
        self.redis.lpush.assert_not_called()


if __name__ == "__main__":
    unittest.main()
