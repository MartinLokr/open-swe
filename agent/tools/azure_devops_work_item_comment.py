import asyncio
import os
from typing import Any

from langgraph.config import get_config

from ..utils.azure_devops_boards import add_work_item_comment


def azure_devops_work_item_comment(comment_body: str) -> dict[str, Any]:
    """Post a comment on the Azure DevOps work item for this run.

    Use when the task was triggered from Azure DevOps Boards (Service Hook).
    After ``commit_and_open_pr``, summarize results and include the PR link.

    Args:
        comment_body: Markdown text for the work item discussion.

    Returns:
        Dict with ``success`` (bool) and optional ``error`` (str).
    """
    config = get_config()
    configurable = config.get("configurable", {}) or {}
    wi = configurable.get("azure_devops_work_item") or {}
    org = wi.get("organization")
    proj = wi.get("project")
    wid = wi.get("id")
    if not org or not proj or wid is None:
        return {
            "success": False,
            "error": (
                "Not an Azure DevOps Boards-triggered run "
                "(missing azure_devops_work_item in config)."
            ),
        }
    pat = os.environ.get("AZURE_DEVOPS_PAT") or configurable.get("azure_devops_pat")
    if not pat:
        return {"success": False, "error": "Missing AZURE_DEVOPS_PAT"}
    ok = asyncio.run(
        add_work_item_comment(str(org), str(proj), int(wid), str(pat), comment_body)
    )
    return {"success": ok}
