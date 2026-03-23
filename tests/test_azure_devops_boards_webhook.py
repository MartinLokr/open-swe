"""Unit tests for Azure DevOps Boards webhook helpers (no network)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from agent.utils.azure_devops import (
    azure_devops_git_credential_host,
    azure_devops_https_clone_url,
    resolve_azure_devops_pat,
)
from agent.utils.azure_devops_project_repo_map import get_azure_devops_repo_config_for_project
from agent.utils.azure_devops_webhook import (
    azure_devops_latest_user_comment_triggers_agent,
    azure_devops_service_hook_should_process,
    verify_azure_devops_webhook_secret,
)
from agent.utils.azure_devops_boards import (
    extract_work_item_id_from_payload,
    parse_org_project_from_service_hook,
)


def test_parse_org_project_from_service_hook() -> None:
    payload = {
        "resourceContainers": {
            "project": {
                "baseUrl": "https://dev.azure.com/contoso/MyProject/_apis/projects/x",
            }
        }
    }
    assert parse_org_project_from_service_hook(payload) == ("contoso", "MyProject")


def test_extract_work_item_id() -> None:
    assert extract_work_item_id_from_payload({"resource": {"id": 42}}) == 42
    assert extract_work_item_id_from_payload({"resource": {"workItemId": 7}}) == 7
    assert extract_work_item_id_from_payload({"resource": {}}) is None


def test_azure_devops_service_hook_should_process() -> None:
    assert not azure_devops_service_hook_should_process({"eventType": "build.complete"})
    assert azure_devops_service_hook_should_process(
        {
            "eventType": "workitem.commented",
            "detailedMessage": {"text": "Please @openswe fix this"},
        }
    )


def test_azure_devops_latest_user_comment_triggers_agent() -> None:
    assert azure_devops_latest_user_comment_triggers_agent(
        [{"text": "hello"}, {"text": "ping @openswe please"}]
    )
    assert not azure_devops_latest_user_comment_triggers_agent([{"text": "no tag here"}])
    assert not azure_devops_latest_user_comment_triggers_agent(
        [{"text": "@openswe old request"}, {"text": "any update?"}]
    )


def test_verify_azure_devops_webhook_secret() -> None:
    req = MagicMock()
    req.headers.get = MagicMock(return_value="my-secret-value")
    assert verify_azure_devops_webhook_secret(req, "my-secret-value", header_name="X-Test")
    assert not verify_azure_devops_webhook_secret(req, "other", header_name="X-Test")
    assert not verify_azure_devops_webhook_secret(req, "", header_name="X-Test")


def test_azure_devops_https_clone_url_matches_org_base() -> None:
    u = azure_devops_https_clone_url("contoso", "MyProject", "my-repo")
    assert "dev.azure.com/contoso/" in u.replace("https://", "")
    assert u.endswith("/MyProject/_git/my-repo.git")
    onprem = "https://tfs.example.com/DefaultCollection"
    u2 = azure_devops_https_clone_url(onprem, "Proj", "r")
    assert u2 == "https://tfs.example.com/DefaultCollection/Proj/_git/r.git"


def test_azure_devops_git_credential_host() -> None:
    assert azure_devops_git_credential_host("fabrikam") == "dev.azure.com"
    assert azure_devops_git_credential_host("https://ado.contoso.com/tfs/X") == "ado.contoso.com"


def test_resolve_azure_devops_pat(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AZURE_DEVOPS_PAT", raising=False)
    assert resolve_azure_devops_pat({"azure_devops_pat": "  secret  "}) == "secret"
    monkeypatch.setenv("AZURE_DEVOPS_PAT", "from-env")
    assert resolve_azure_devops_pat({"azure_devops_pat": "ignored"}) == "from-env"


def test_get_azure_devops_repo_config_for_project(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "agent.utils.azure_devops_project_repo_map.AZURE_DEVOPS_PROJECT_TO_REPO",
        {
            "acme/backend": {
                "scm_provider": "azure_devops",
                "owner": "acme",
                "project": "Backend",
                "name": "api",
            }
        },
    )
    cfg = get_azure_devops_repo_config_for_project("Acme", "Backend")
    assert cfg is not None
    assert cfg["name"] == "api"
