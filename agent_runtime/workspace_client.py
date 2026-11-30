"""Runtime client for finalizing a root process workspace into a checkpoint."""

import logging
import os

import requests

logger = logging.getLogger(__name__)
FINALIZE_TIMEOUT = (3, 15)


def finalize_process_workspace(process) -> bool:
    """Ask the environment to save and destroy the root process workspace.

    Finalization is idempotent. Failures are logged, never propagated: the
    environment reconciles orphaned workspaces later.
    """
    if not getattr(process, "is_root", False):
        return False
    workspace_id = getattr(process, "workspace_id", None)
    token = getattr(process, "_workspace_token", None)
    if not workspace_id or not token:
        return False
    base_url = os.getenv(
        "WORKSPACE_API_URL", "http://agent_environment:8080"
    ).rstrip("/")
    try:
        response = requests.post(
            f"{base_url}/api/workspaces/{workspace_id}/finalize",
            json={"status": process.status},
            headers={
                "X-AAgent-Process-ID": f"{process.process_id}:{token}",
            },
            timeout=FINALIZE_TIMEOUT,
        )
        if not response.ok:
            logger.warning(
                "workspace finalize failed for %s: HTTP %s %s",
                workspace_id, response.status_code, response.text[:500],
            )
            return False
        return True
    except requests.RequestException:
        logger.exception("workspace finalize request failed for %s", workspace_id)
        return False
