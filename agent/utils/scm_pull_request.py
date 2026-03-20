"""SCM-agnostic pull request creation.

Supports GitHub and Azure DevOps Git (pull requests via REST).
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

# Lazy imports inside GitHubPullRequestClient so tests can load this module without deepagents.


@runtime_checkable
class PullRequestClient(Protocol):
    """Creates a pull request and resolves the default base branch."""

    async def get_default_branch(self) -> str:
        """Return the repository default branch name (e.g. main)."""
        ...

    async def create_pull_request(
        self,
        title: str,
        body: str,
        head_branch: str,
        base_branch: str,
    ) -> tuple[str | None, int | None, bool]:
        """Return (pr_url, pr_number, pr_already_existed)."""
        ...


class GitHubPullRequestClient:
    """GitHub REST API implementation of :class:`PullRequestClient`."""

    def __init__(self, owner: str, name: str, token: str) -> None:
        self._owner = owner
        self._name = name
        self._token = token

    async def get_default_branch(self) -> str:
        from .github import get_github_default_branch

        return await get_github_default_branch(self._owner, self._name, self._token)

    async def create_pull_request(
        self,
        title: str,
        body: str,
        head_branch: str,
        base_branch: str,
    ) -> tuple[str | None, int | None, bool]:
        from .github import create_github_pr

        return await create_github_pr(
            repo_owner=self._owner,
            repo_name=self._name,
            github_token=self._token,
            title=title,
            head_branch=head_branch,
            base_branch=base_branch,
            body=body,
        )


class AzureDevOpsPullRequestClient:
    """Azure DevOps Git REST API implementation of :class:`PullRequestClient`."""

    def __init__(
        self,
        organization: str,
        project: str,
        repository_name: str,
        pat: str,
    ) -> None:
        self._organization = organization
        self._project = project
        self._repository_name = repository_name
        self._pat = pat

    async def get_default_branch(self) -> str:
        from .azure_devops import get_azure_devops_default_branch

        return await get_azure_devops_default_branch(
            self._organization,
            self._project,
            self._repository_name,
            self._pat,
        )

    async def create_pull_request(
        self,
        title: str,
        body: str,
        head_branch: str,
        base_branch: str,
    ) -> tuple[str | None, int | None, bool]:
        from .azure_devops import create_azure_devops_pull_request

        return await create_azure_devops_pull_request(
            organization=self._organization,
            project=self._project,
            repository_name=self._repository_name,
            pat=self._pat,
            title=title,
            head_branch=head_branch,
            base_branch=base_branch,
            body=body,
        )


def azure_devops_organization(repo_config: dict) -> str | None:
    """Azure DevOps org from repo config."""
    v = repo_config.get("organization") or repo_config.get("owner")
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def pull_request_client_from_repo_config(
    repo_config: dict,
    token: str,
) -> PullRequestClient:
    """Build a PR client. ``token`` is GitHub token or Azure DevOps PAT."""
    provider = (repo_config.get("scm_provider") or "github").lower()
    if provider == "github":
        owner = repo_config.get("owner")
        name = repo_config.get("name")
        if not owner or not name:
            raise ValueError("GitHub repo config requires 'owner' and 'name'")
        return GitHubPullRequestClient(str(owner), str(name), token)
    if provider == "azure_devops":
        org = azure_devops_organization(repo_config)
        project = repo_config.get("project")
        name = repo_config.get("name")
        if not org or not project or not name:
            raise ValueError(
                "Azure DevOps repo config requires 'owner' (or 'organization'), "
                "'project', and 'name'",
            )
        return AzureDevOpsPullRequestClient(str(org), str(project), str(name), token)
    raise NotImplementedError(f"Unsupported scm_provider: {provider!r}")
