"""Run with the isolated stack documented in README.md."""
import json
import os
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4
from pathlib import Path

ENVIRONMENT = os.getenv("ENVIRONMENT_URL", "http://agent_environment:8080")
WEBUI = os.getenv("WEBUI_URL", "http://webui:8081")


def request(base, path, method="GET", payload=None, headers=None):
    data = None if payload is None else json.dumps(payload).encode()
    options = {"Content-Type": "application/json", **(headers or {})}
    try:
        response = urlopen(Request(base + path, data=data, method=method, headers=options), timeout=20)
    except HTTPError as error:
        response = error
    with response:
        raw = response.read()
        value = json.loads(raw) if response.headers.get_content_type() == "application/json" else raw
        return response.status, value, response.headers


def wait_for(check, seconds=20):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("timed out waiting for runtime state")


@unittest.skipUnless(os.getenv("ENVIRONMENT_INTEGRATION") == "1", "requires isolated acceptance stack")
class EnvironmentIntegrationTest(unittest.TestCase):
    def test_checkpoint_editing_forking_and_file_revisions(self):
        name = "acceptance-" + uuid4().hex
        status, checkpoint, _ = request(ENVIRONMENT, "/api/checkpoints", "POST", {"name": name})
        self.assertEqual(status, 201)
        seq = checkpoint["seq"]
        status, file, _ = request(
            ENVIRONMENT, f"/api/checkpoints/{seq}/files", "POST",
            {"name": name, "content": "before"},
        )
        self.assertEqual(status, 201)
        path = f"/api/checkpoints/{seq}/files/{file['file_id']}"
        status, updated, _ = request(
            ENVIRONMENT, path, "PUT", {"name": name, "content": "after", "revision": file["revision"]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(request(
            ENVIRONMENT, path, "PUT", {"name": name, "content": "stale", "revision": file["revision"]}
        )[0], 409)
        status, fork, _ = request(
            ENVIRONMENT, "/api/checkpoints", "POST", {"name": name + "-fork", "parent_seq": seq}
        )
        self.assertEqual(status, 201)
        self.assertEqual(fork["parent_seq"], seq)
        self.assertEqual(len(fork["files"]), 1)
        status, diff, _ = request(ENVIRONMENT, f"/api/checkpoints/{fork['seq']}/diff")
        self.assertEqual(status, 200)
        self.assertEqual(diff["parent_seq"], seq)
        self.assertEqual(request(ENVIRONMENT, "/api/checkpoints/tree")[0], 200)
        self.assertEqual(request(
            ENVIRONMENT, f"/api/checkpoints/{seq}", "DELETE"
        )[0], 409)
        self.assertEqual(request(
            ENVIRONMENT, f"/api/checkpoints/{fork['seq']}", "DELETE"
        )[0], 200)

    def test_runtime_loads_workspace_and_exchanges_terminal_messages(self):
        suffix = uuid4().hex
        examples = Path(os.getenv("EXAMPLES_DIR", "/examples"))
        child_name = "child-" + suffix + ".flow"
        child = json.loads((examples / "workflow-subprocess-child.flow").read_text(encoding="utf-8"))
        parent = (examples / "workflow-subprocess-terminal.flow").read_text(encoding="utf-8").replace("workflow-subprocess-child.flow", child_name)
        status, checkpoint, _ = request(ENVIRONMENT, "/api/checkpoints", "POST", {"name": "runtime-" + suffix})
        self.assertEqual(status, 201)
        seq = checkpoint["seq"]
        status, _, _ = request(
            ENVIRONMENT, f"/api/checkpoints/{seq}/files", "POST",
            {"name": child_name, "content": json.dumps(child)},
        )
        self.assertEqual(status, 201)
        status, root, _ = request(
            ENVIRONMENT, f"/api/checkpoints/{seq}/files", "POST",
            {"name": "parent-" + suffix + ".flow", "content": parent},
        )
        self.assertEqual(status, 201)
        terminal = "terminal-" + suffix
        status, created, _ = request(ENVIRONMENT, "/api/processes", "POST", {
            "checkpoint_seq": seq,
            "workflow_file_id": root["file_id"],
            "terminal_id": terminal,
        })
        self.assertEqual(status, 202)
        self.assertTrue(created["workspace_id"])
        wait_for(lambda: any(item.get("terminal_id") == terminal for item in request(ENVIRONMENT, "/api/terminal/sessions")[1]["sessions"]))
        self.assertEqual(request(ENVIRONMENT, "/api/terminal", "POST", {"terminal_id": terminal, "content": json.dumps({"name": "hello-" + suffix})})[0], 201)
        output = wait_for(lambda: any("hello-" + suffix in item.get("content", "") for item in request(ENVIRONMENT, "/api/terminal/output?terminal_id=" + terminal)[1].get("items", [])))
        self.assertTrue(output)
        self.assertEqual(request(ENVIRONMENT, "/api/scheduler")[0], 200)
        # The root process finalizes its ephemeral workspace into a child checkpoint.
        wait_for(lambda: any(
            item["parent_seq"] == seq
            for item in request(ENVIRONMENT, "/api/checkpoints/tree")[1]["items"]
        ))
        self.assertEqual(request(ENVIRONMENT, "/api/workspaces")[0], 200)

    @unittest.skipIf(os.getenv("WEBUI_OFFLINE") == "1", "frontend intentionally stopped")
    def test_webui_pages_proxy_and_business_errors(self):
        self.assertEqual(request(WEBUI, "/healthz")[0], 200)
        self.assertEqual(request(WEBUI, "/api/health")[0], 200)
        self.assertEqual(request(WEBUI, "/api/checkpoints/")[0], 200)
        for path in ["/workspace", "/workspace/replay", "/logs", "/scheduler", "/terminal.html"]:
            status, body, headers = request(WEBUI, path)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(request(WEBUI, "/api/checkpoints/999999")[0], 404)
        self.assertEqual(request(
            WEBUI, "/api/workspaces/missing/files",
            headers={"X-AAgent-Process-ID": "unknown:invalid"},
        )[0], 403)
        self.assertEqual(request(WEBUI, "/api/checkpoints")[1], request(ENVIRONMENT, "/api/checkpoints")[1])


if __name__ == "__main__":
    unittest.main()
