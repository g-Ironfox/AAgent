"""Queue workflow process creation requests for the Agent runtime."""

import json
import logging
import os
from typing import Any
from uuid import uuid4

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from redis.exceptions import RedisError

from checkpoint_store import CheckpointMissingError, FileMissingError

logger = logging.getLogger(__name__)
EXTERNAL_EVENTS = os.getenv("ExternalEvents", "external_events")


class CreateProcessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checkpoint_seq: int | None = Field(default=None, ge=1)
    workflow_file_id: str = Field(min_length=1, max_length=200)
    terminal_id: str = Field(min_length=1, max_length=256)
    inputs: dict[str, Any] = Field(default_factory=dict)


def _workflow_option(
    checkpoint: dict[str, Any], file: dict[str, Any]
) -> dict[str, Any] | None:
    try:
        document = json.loads(file["content"])
    except (ValueError, TypeError):
        return None
    if not isinstance(document, dict) or document.get("schema_version") != "2.0":
        return None
    if any(
        not isinstance(document.get(field), list)
        for field in ("nodes", "connections", "input_ports", "output_ports")
    ):
        return None
    for field in ("input_ports", "output_ports"):
        if any(
            not isinstance(port, dict)
            or not isinstance(port.get("name"), str)
            or not isinstance(port.get("type"), str)
            for port in document[field]
        ):
            return None
    return {
        "checkpoint_seq": checkpoint["seq"],
        "checkpoint_name": checkpoint.get("name"),
        "file_id": file["file_id"],
        "name": file["name"],
        "workflow_name": file["name"],
        "input_ports": document["input_ports"],
        "output_ports": document["output_ports"],
        "permissions": file.get("permissions", {
            "runtime": {"read": 0, "write": 0},
            "required": {"read": 0, "write": 0},
        }),
    }


def create_processes_router(redis_client, store) -> APIRouter:
    router = APIRouter()

    @router.get("/api/processes/workflow-options")
    def list_workflow_options(checkpoint_seq: int | None = None):
        checkpoints = (
            [store.get_checkpoint(checkpoint_seq)]
            if checkpoint_seq is not None
            else [
                store.get_checkpoint(item["seq"])
                for item in reversed(store.checkpoint_tree()["items"])
            ]
        )
        items = []
        for checkpoint in checkpoints:
            for file in checkpoint.get("files", []):
                option = _workflow_option(checkpoint, file)
                if option is not None:
                    items.append(option)
        return {"items": sorted(
            items,
            key=lambda item: (
                item["checkpoint_seq"], item["name"], item["file_id"]
            ),
        )}

    @router.post("/api/processes", status_code=202)
    def create_process(request: CreateProcessRequest):
        try:
            if request.checkpoint_seq is not None:
                checkpoint = store.get_checkpoint(request.checkpoint_seq)
                file = store.get_checkpoint_file(
                    request.checkpoint_seq, request.workflow_file_id
                )
            else:
                # Compatibility for callers that only know the workflow file id:
                # resolve the newest checkpoint that contains it.
                matches = []
                for item in store.checkpoint_tree()["items"]:
                    try:
                        store.get_checkpoint_file(item["seq"], request.workflow_file_id)
                    except FileMissingError:
                        continue
                    matches.append(item["seq"])
                if not matches:
                    return JSONResponse(status_code=404, content={"error": "workflow file not found"})
                chosen = max(matches)
                checkpoint = store.get_checkpoint(chosen)
                file = store.get_checkpoint_file(chosen, request.workflow_file_id)
        except CheckpointMissingError:
            return JSONResponse(status_code=404, content={"error": "checkpoint not found"})
        except FileMissingError:
            return JSONResponse(status_code=404, content={"error": "workflow file not found"})

        try:
            document = json.loads(file["content"])
            if not isinstance(document, dict):
                raise ValueError("workflow file must contain a JSON object")
        except (ValueError, TypeError) as error:
            return JSONResponse(status_code=400, content={"error": str(error)})

        process_id = uuid4().hex
        try:
            workspace = store.create_workspace(
                checkpoint["seq"],
                process_id=process_id,
                workflow_name=file["name"],
            )
        except Exception:
            logger.exception("failed to create workspace for process")
            return JSONResponse(status_code=503, content={"error": "workspace creation failed"})

        encoded_event = json.dumps({
            "type": "create_process",
            "process_id": process_id,
            "workspace_id": workspace["workspace_id"],
            "checkpoint_seq": checkpoint["seq"],
            "workflow_content": file["content"],
            "workflow_file_id": request.workflow_file_id,
            "workflow_name": file["name"],
            "workflow_permissions": file.get("permissions", {
                "runtime": {"read": 0, "write": 0},
                "required": {"read": 0, "write": 0},
            }),
            "inputs": request.inputs,
            "terminal_id": request.terminal_id,
        }, ensure_ascii=False, allow_nan=False)

        try:
            redis_client.lpush(EXTERNAL_EVENTS, encoded_event)
        except RedisError:
            logger.exception("failed to queue process creation")
            store.delete_workspace(workspace["workspace_id"])
            return JSONResponse(status_code=503, content={"error": "process creation queue unavailable"})

        return {
            "status": "queued",
            "process_id": process_id,
            "workspace_id": workspace["workspace_id"],
            "checkpoint_seq": checkpoint["seq"],
            "terminal_id": request.terminal_id,
            "workflow_name": file["name"],
        }

    @router.post("/api/processes/{process_id}/kill", status_code=202)
    def kill_process(process_id: str):
        if not process_id.strip() or len(process_id) > 128:
            return JSONResponse(status_code=400, content={"error": "invalid process_id"})
        try:
            redis_client.lpush(EXTERNAL_EVENTS, json.dumps({
                "type": "kill_process", "process_id": process_id,
            }))
        except RedisError:
            logger.exception("failed to queue process kill")
            return JSONResponse(status_code=503, content={"error": "process command queue unavailable"})
        return {"status": "queued", "process_id": process_id}

    return router
