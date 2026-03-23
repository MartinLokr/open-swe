"""Azure DevOps Boards (work items) REST helpers for Service Hook triggers."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from .azure_devops import basic_auth_headers, org_base_url

logger = logging.getLogger(__name__)

WIT_API_VERSION = "7.1"
COMMENTS_API_VERSION = "7.1-preview.3"

# Max comments to load for trigger checks and prompt context (pagination cap).
_MAX_COMMENTS_TO_FETCH = 500
_COMMENTS_PAGE_SIZE = 200

# Prefix for agent-posted comments; webhooks should ignore these to avoid loops.
OPEN_SWE_WORK_ITEM_COMMENT_PREFIX = "[Open SWE]"


def parse_org_project_from_service_hook(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    """Extract organization and project name from a Service Hook JSON body.

    Uses ``resourceContainers.project.baseUrl`` (e.g. https://dev.azure.com/org/project/...).
    """
    containers = payload.get("resourceContainers") or {}
    if not isinstance(containers, dict):
        return None, None
    proj_url = (containers.get("project") or {}).get("baseUrl") or ""
    if not isinstance(proj_url, str) or not proj_url.strip():
        return None, None
    parsed = urlparse(proj_url.strip().rstrip("/"))
    segments = [s for s in parsed.path.split("/") if s]
    trimmed: list[str] = []
    for seg in segments:
        if seg == "_apis":
            break
        trimmed.append(seg)
    if len(trimmed) >= 2:
        return trimmed[0], trimmed[1]
    return None, None


def extract_work_item_id_from_payload(payload: dict[str, Any]) -> int | None:
    """Best-effort work item id from Service Hook resource."""
    resource = payload.get("resource")
    if not isinstance(resource, dict):
        return None
    for key in ("id", "workItemId"):
        val = resource.get(key)
        if isinstance(val, int):
            return val
        if isinstance(val, str) and val.isdigit():
            return int(val)
    return None


def extract_trigger_comment_text(payload: dict[str, Any]) -> str:
    """Collect plaintext/markdown from webhook for @openswe detection."""
    chunks: list[str] = []
    dm = payload.get("detailedMessage")
    if isinstance(dm, dict):
        chunks.append(str(dm.get("text") or dm.get("markdown") or dm.get("html") or ""))
    msg = payload.get("message")
    if isinstance(msg, dict):
        chunks.append(str(msg.get("text") or msg.get("html") or ""))
    resource = payload.get("resource")
    if isinstance(resource, dict):
        fields = resource.get("fields")
        if isinstance(fields, dict):
            chunks.append(str(fields.get("System.History") or ""))
    return "\n".join(chunks)


async def get_work_item(
    organization: str,
    project: str,
    work_item_id: int,
    pat: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any] | None:
    """Fetch a work item (fields) via WIT REST."""
    base = org_base_url(organization)
    proj = quote(project, safe="")
    url = f"{base}/{proj}/_apis/wit/workitems/{work_item_id}"
    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(timeout=30.0)
    assert client is not None
    try:
        r = await client.get(
            url,
            headers=basic_auth_headers(pat),
            params={"api-version": WIT_API_VERSION},
        )
        if r.status_code != 200:  # noqa: PLR2004
            logger.error(
                "Azure DevOps get work item failed org=%s project=%s id=%s status=%s: %s",
                organization,
                project,
                work_item_id,
                r.status_code,
                r.text[:500],
            )
            return None
        return r.json()
    except httpx.HTTPError:
        logger.exception(
            "Azure DevOps get work item HTTP error org=%s project=%s id=%s",
            organization,
            project,
            work_item_id,
        )
        return None
    finally:
        if own_client:
            await client.aclose()


async def get_work_item_comments(
    organization: str,
    project: str,
    work_item_id: int,
    pat: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    """List comments (API returns oldest first; newest last). Paginates up to cap."""
    base = org_base_url(organization)
    proj = quote(project, safe="")
    url = f"{base}/{proj}/_apis/wit/workItems/{work_item_id}/comments"
    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(timeout=30.0)
    assert client is not None
    aggregated: list[dict[str, Any]] = []
    continuation: str | None = None
    try:
        while len(aggregated) < _MAX_COMMENTS_TO_FETCH:
            params: dict[str, Any] = {
                "api-version": COMMENTS_API_VERSION,
                "$top": _COMMENTS_PAGE_SIZE,
            }
            if continuation:
                params["continuationToken"] = continuation
            r = await client.get(url, headers=basic_auth_headers(pat), params=params)
            if r.status_code != 200:  # noqa: PLR2004
                logger.warning(
                    "Azure DevOps list comments failed org=%s project=%s id=%s status=%s: %s",
                    organization,
                    project,
                    work_item_id,
                    r.status_code,
                    r.text[:400],
                )
                return aggregated
            data = r.json()
            batch = list(data.get("comments", data.get("value", [])))
            aggregated.extend(batch)
            continuation = data.get("continuationToken") if isinstance(data, dict) else None
            if continuation:
                logger.debug(
                    "Azure DevOps work item %s comments: fetched %s more (total so far %s)",
                    work_item_id,
                    len(batch),
                    len(aggregated),
                )
            if not continuation or not batch:
                break
        logger.debug(
            "Azure DevOps work item %s: loaded %s comment(s)",
            work_item_id,
            len(aggregated),
        )
        return aggregated
    except httpx.HTTPError:
        logger.exception(
            "Azure DevOps list comments HTTP error org=%s project=%s id=%s",
            organization,
            project,
            work_item_id,
        )
        return aggregated
    finally:
        if own_client:
            await client.aclose()


async def add_work_item_comment(
    organization: str,
    project: str,
    work_item_id: int,
    pat: str,
    text: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Add a markdown comment to the work item."""
    base = org_base_url(organization)
    proj = quote(project, safe="")
    url = f"{base}/{proj}/_apis/wit/workItems/{work_item_id}/comments"
    prefixed = f"{OPEN_SWE_WORK_ITEM_COMMENT_PREFIX} {text}".strip()
    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(timeout=30.0)
    assert client is not None
    try:
        r = await client.post(
            url,
            headers=basic_auth_headers(pat),
            params={"api-version": COMMENTS_API_VERSION},
            json={"text": prefixed},
        )
        if r.status_code in (200, 201):  # noqa: PLR2004
            logger.debug(
                "Azure DevOps work item comment added org=%s project=%s id=%s",
                organization,
                project,
                work_item_id,
            )
            return True
        logger.warning(
            "Azure DevOps add comment failed org=%s project=%s id=%s status=%s: %s",
            organization,
            project,
            work_item_id,
            r.status_code,
            r.text[:500],
        )
    except httpx.HTTPError:
        logger.exception(
            "Azure DevOps add comment HTTP error org=%s project=%s id=%s",
            organization,
            project,
            work_item_id,
        )
    finally:
        if own_client:
            await client.aclose()
    return False


def add_work_item_comment_sync(
    organization: str,
    project: str,
    work_item_id: int,
    pat: str,
    text: str,
) -> bool:
    """Sync POST for work item comment (for sync LangGraph tools; avoids asyncio.run)."""
    base = org_base_url(organization)
    proj = quote(project, safe="")
    url = f"{base}/{proj}/_apis/wit/workItems/{work_item_id}/comments"
    prefixed = f"{OPEN_SWE_WORK_ITEM_COMMENT_PREFIX} {text}".strip()
    try:
        with httpx.Client(timeout=30.0) as client:
            r = client.post(
                url,
                headers=basic_auth_headers(pat),
                params={"api-version": COMMENTS_API_VERSION},
                json={"text": prefixed},
            )
            if r.status_code in (200, 201):  # noqa: PLR2004
                logger.debug(
                    "Azure DevOps work item comment added (sync) org=%s project=%s id=%s",
                    organization,
                    project,
                    work_item_id,
                )
                return True
            logger.warning(
                "Azure DevOps add comment failed org=%s project=%s id=%s status=%s: %s",
                organization,
                project,
                work_item_id,
                r.status_code,
                r.text[:500],
            )
    except httpx.HTTPError:
        logger.exception(
            "Azure DevOps add comment HTTP error (sync) org=%s project=%s id=%s",
            organization,
            project,
            work_item_id,
        )
    return False


def work_item_web_url(
    organization: str,
    project: str,
    work_item_id: int,
) -> str:
    """Human-readable work item URL."""
    base = org_base_url(organization).rstrip("/")
    proj = quote(project, safe="")
    return f"{base}/{proj}/_workitems/edit/{work_item_id}"


def format_comments_for_prompt(comments: list[dict[str, Any]]) -> str:
    """Build markdown of recent discussion comments for the agent prompt."""
    if not comments:
        return ""
    lines = ["\n\n## Discussion:\n"]
    for c in comments[-30:]:
        author = "User"
        modified_by = c.get("modifiedBy") or c.get("createdBy")
        if isinstance(modified_by, dict):
            author = str(modified_by.get("displayName") or modified_by.get("uniqueName") or author)
        body = c.get("text") or c.get("content") or ""
        if isinstance(body, str) and body.strip().startswith(OPEN_SWE_WORK_ITEM_COMMENT_PREFIX):
            author = f"{author} (bot)"
        lines.append(f"\n**{author}:** {body}\n")
    return "".join(lines)


def field_email_hint(fields: dict[str, Any]) -> str | None:
    """Best-effort email for auth messaging from work item fields."""
    for key in ("System.AssignedTo", "System.CreatedBy", "System.ChangedBy"):
        ref = fields.get(key)
        if isinstance(ref, dict):
            u = ref.get("uniqueName")
            if isinstance(u, str) and "@" in u:
                return u
    return None
