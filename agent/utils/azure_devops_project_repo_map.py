"""Map Azure DevOps organization + project to Open SWE ``repo`` configuration.

Keys are ``"organization/project"`` compared case-insensitively (e.g. ``contoso/engineering``).
Values must include Azure DevOps Git settings, for example:

    {
        "scm_provider": "azure_devops",
        "owner": "contoso",
        "project": "Engineering",
        "name": "my-repo",
    }

``owner`` is the DevOps organization name (same key as GitHub for parity).
"""

from __future__ import annotations

from typing import Any

# Customize for your org. If empty, set AZURE_DEVOPS_WEBHOOK_DEFAULT_REPO_* env vars (see webapp).
AZURE_DEVOPS_PROJECT_TO_REPO: dict[str, dict[str, Any]] = {
    # Example (uncomment and edit):
    # "contoso/engineering": {
    #     "scm_provider": "azure_devops",
    #     "owner": "contoso",
    #     "project": "Engineering",
    #     "name": "api-service",
    # },
}


def _norm_key(organization: str, project: str) -> str:
    return f"{organization.strip().lower()}/{project.strip().lower()}"


def get_azure_devops_repo_config_for_project(
    organization: str, project: str
) -> dict[str, Any] | None:
    """Resolve repo config for an Azure DevOps org/project pair."""
    target = _norm_key(organization, project)
    for raw_key, cfg in AZURE_DEVOPS_PROJECT_TO_REPO.items():
        parts = str(raw_key).strip().split("/", 1)
        if len(parts) != 2:
            continue
        if _norm_key(parts[0], parts[1]) == target:
            return dict(cfg)
    return None
