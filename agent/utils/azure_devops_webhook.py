"""Azure DevOps Service Hook webhook validation and event filtering."""

from __future__ import annotations

import logging
import secrets
from typing import Any

from fastapi import Request

from .github_comments import OPEN_SWE_TAGS

logger = logging.getLogger(__name__)

# Configure the same header name in the Service Hook's optional HTTP headers.
DEFAULT_SECRET_HEADER = "X-Azure-DevOps-Webhook-Secret"

SUPPORTED_EVENT_TYPES = frozenset({"workitem.commented"})


def verify_azure_devops_webhook_secret(
    request: Request,
    secret: str,
    *,
    header_name: str = DEFAULT_SECRET_HEADER,
) -> bool:
    """Constant-time compare of configured secret to incoming header value."""
    if not secret:
        logger.warning("AZURE_DEVOPS_WEBHOOK_SECRET is not configured — rejecting webhook")
        return False
    received = request.headers.get(header_name, "")
    if not received:
        logger.warning("Azure DevOps webhook missing header %s", header_name)
        return False
    try:
        return secrets.compare_digest(received.strip(), secret.strip())
    except (TypeError, ValueError):
        return False


def azure_devops_service_hook_should_process(payload: dict[str, Any]) -> bool:
    """Return True if event type is supported and body mentions @openswe (case-insensitive).

    The @openswe check on raw payload text is a cheap filter before any REST calls;
    ``azure_devops_latest_user_comment_triggers_agent`` remains authoritative
    using the comments API after work item load.
    """
    event_type = (payload.get("eventType") or "").strip()
    if event_type not in SUPPORTED_EVENT_TYPES:
        logger.debug("Ignoring Azure DevOps webhook event type: %s", event_type)
        return False
    from .azure_devops_boards import extract_trigger_comment_text

    text = extract_trigger_comment_text(payload).lower()
    if not any(tag in text for tag in OPEN_SWE_TAGS):
        logger.debug("Ignoring Azure DevOps webhook: no @openswe tag in payload text")
        return False
    return True


def azure_devops_latest_user_comment_triggers_agent(comments: list[dict[str, Any]]) -> bool:
    """True if the latest non-bot comment contains @openswe."""
    from .azure_devops_boards import OPEN_SWE_WORK_ITEM_COMMENT_PREFIX

    for c in reversed(comments):
        body = (c.get("text") or c.get("content") or "").strip()
        if not body:
            continue
        if body.startswith(OPEN_SWE_WORK_ITEM_COMMENT_PREFIX):
            continue
        lower = body.lower()
        return any(tag in lower for tag in OPEN_SWE_TAGS)
    return False
