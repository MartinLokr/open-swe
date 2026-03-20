"""Azure DevOps Git REST API: default branch and pull request creation."""

from __future__ import annotations

import base64
import logging
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

API_VERSION = "7.1"


def _basic_headers(pat: str) -> dict[str, str]:
    encoded = base64.b64encode(f":{pat}".encode()).decode()
    return {
        "Authorization": f"Basic {encoded}",
        "Content-Type": "application/json",
    }


def _org_base_url(organization: str) -> str:
    org = organization.strip().rstrip("/")
    if org.startswith("http"):
        return org.rstrip("/")
    return f"https://dev.azure.com/{org}"


def _refs_heads(branch: str) -> str:
    b = branch.strip()
    return b if b.startswith("refs/heads/") else f"refs/heads/{b}"


def _branch_from_ref(ref: str) -> str:
    if ref.startswith("refs/heads/"):
        return ref[len("refs/heads/") :]
    return ref


async def get_azure_devops_repository(
    organization: str,
    project: str,
    repository_name_or_id: str,
    pat: str,
) -> dict[str, Any] | None:
    """Fetch repository metadata including id and defaultBranch."""
    base = _org_base_url(organization)
    proj = quote(project, safe="")
    repo = quote(repository_name_or_id, safe="")
    url = f"{base}/{proj}/_apis/git/repositories/{repo}"
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.get(
                url,
                headers=_basic_headers(pat),
                params={"api-version": API_VERSION},
            )
            if r.status_code != 200:  # noqa: PLR2004
                logger.error("Azure DevOps get repository failed %s: %s", r.status_code, r.text[:500])
                return None
            return r.json()
    except httpx.HTTPError:
        logger.exception("Azure DevOps get repository HTTP error")
        return None


async def get_azure_devops_default_branch(
    organization: str,
    project: str,
    repository_name: str,
    pat: str,
) -> str:
    """Return short branch name (e.g. main) for the repo default branch."""
    data = await get_azure_devops_repository(organization, project, repository_name, pat)
    if not data:
        return "main"
    ref = data.get("defaultBranch") or "refs/heads/main"
    return _branch_from_ref(ref)


async def _find_active_pr_for_source(
    client: httpx.AsyncClient,
    base: str,
    project: str,
    repository_id: str,
    pat: str,
    source_ref: str,
) -> tuple[str | None, int | None]:
    proj = quote(project, safe="")
    url = f"{base}/{proj}/_apis/git/repositories/{repository_id}/pullrequests"
    r = await client.get(
        url,
        headers=_basic_headers(pat),
        params={
            "api-version": API_VERSION,
            "searchCriteria.status": "active",
            "$top": 50,
        },
    )
    if r.status_code != 200:  # noqa: PLR2004
        return None, None
    for pr in r.json().get("value", []):
        if (pr.get("sourceRefName") or "") == source_ref:
            pr_id = pr.get("pullRequestId")
            web = (pr.get("_links") or {}).get("web", {}) or {}
            href = web.get("href") or ""
            if not href and pr_id:
                # Build fallback URL
                href = f"{base}/{proj}/_git/{repository_id}/pullrequest/{pr_id}"
            return href or None, int(pr_id) if pr_id else None
    return None, None


async def create_azure_devops_pull_request(
    organization: str,
    project: str,
    repository_name: str,
    pat: str,
    title: str,
    head_branch: str,
    base_branch: str,
    body: str,
    *,
    draft: bool = True,
) -> tuple[str | None, int | None, bool]:
    """Create a draft pull request in Azure DevOps Git.

    Returns (pr_web_url, pull_request_id, already_existed).
    """
    base = _org_base_url(organization)
    repo_data = await get_azure_devops_repository(organization, project, repository_name, pat)
    if not repo_data:
        return None, None, False
    repo_id = repo_data.get("id")
    if not repo_id:
        return None, None, False

    proj = quote(project, safe="")
    api_url = f"{base}/{proj}/_apis/git/repositories/{repo_id}/pullrequests"
    source_ref = _refs_heads(head_branch)
    target_ref = _refs_heads(base_branch)
    payload = {
        "sourceRefName": source_ref,
        "targetRefName": target_ref,
        "title": title,
        "description": body,
        "isDraft": draft,
    }

    async with httpx.AsyncClient(timeout=60.0) as client:
        r = await client.post(
            api_url,
            headers=_basic_headers(pat),
            params={"api-version": API_VERSION},
            json=payload,
        )
        if r.status_code in (200, 201):  # noqa: PLR2004
            pr = r.json()
            pr_id = pr.get("pullRequestId")
            web = (pr.get("_links") or {}).get("web", {}) or {}
            href = web.get("href") or ""
            if not href and pr_id:
                repo_web = (repo_data.get("_links") or {}).get("web", {}) or {}
                # Prefer human-readable repo path in URL
                href = f"{base}/{proj}/_git/{quote(repository_name, safe='')}/pullrequest/{pr_id}"
            logger.info("Azure DevOps PR created: %s", href)
            return href, int(pr_id) if pr_id else None, False

        logger.warning("Azure DevOps create PR failed %s: %s", r.status_code, r.text[:800])
        existing = await _find_active_pr_for_source(
            client, base, project, str(repo_id), pat, source_ref
        )
        if existing[0]:
            return existing[0], existing[1], True
        return None, None, False

