# Customization Guide

Open SWE is designed to be forked and customized for your org. The core agent is assembled in a single function — `get_agent()` in `agent/server.py` — where you can swap out the sandbox, model, tools, and triggers.

```python
# agent/server.py — the key lines
return create_deep_agent(
    model=make_model("anthropic:claude-opus-4-6", temperature=0, max_tokens=20_000),
    system_prompt=construct_system_prompt(repo_dir, ...),
    tools=[http_request, fetch_url, commit_and_open_pr, linear_comment, slack_thread_reply],
    backend=sandbox_backend,
    middleware=[
        ToolErrorMiddleware(),
        check_message_queue_before_model,
        ensure_no_empty_msg,
        open_pr_if_needed,
    ],
)
```

---

## 1. Sandbox

By default, Open SWE runs each task in a [LangSmith cloud sandbox](https://docs.smith.langchain.com/) — an isolated Linux environment where the agent clones the repo and executes commands. Sandbox creation and connection is handled in `agent/integrations/langsmith.py`.

### Using a custom sandbox template

Set environment variables to use a custom Docker image:

```bash
DEFAULT_SANDBOX_TEMPLATE_NAME="my-template"    # Template registered in LangSmith
DEFAULT_SANDBOX_TEMPLATE_IMAGE="my-org/my-image:latest"  # Docker image
```

This is useful for pre-installing languages, frameworks, or internal tools that your repos depend on — reducing setup time per agent run.

### Using a different sandbox provider

Set the `SANDBOX_TYPE` environment variable to switch providers. Each provider has a corresponding integration file in `agent/integrations/` and a factory function registered in `agent/utils/sandbox.py`:

| `SANDBOX_TYPE` | Integration file | Required env vars |
|---|---|---|
| `langsmith` (default) | `agent/integrations/langsmith.py` | `LANGSMITH_API_KEY_PROD`, `SANDBOX_TYPE="langsmith"` |
| `daytona` | `agent/integrations/daytona.py` | `DAYTONA_API_KEY`, `SANDBOX_TYPE="daytona"` |
| `runloop` | `agent/integrations/runloop.py` | `RUNLOOP_API_KEY`, `SANDBOX_TYPE="runloop"` |
| `modal` | `agent/integrations/modal.py` | Modal credentials, `SANDBOX_TYPE="modal"` |
| `local` | `agent/integrations/local.py` | None (no isolation — development only), `SANDBOX_TYPE="local"` |

> **Warning**: `local` runs commands directly on your host with no sandboxing. Only use for local development with human-in-the-loop enabled.

### Adding a new sandbox provider

1. **Create an integration file** at `agent/integrations/my_provider.py` with a factory function matching this signature:

```python
def create_my_provider_sandbox(sandbox_id: str | None = None):
    """Create or reconnect to a sandbox.

    Args:
        sandbox_id: Optional existing sandbox ID to reconnect to.
            If None, creates a new sandbox.

    Returns:
        An object implementing SandboxBackendProtocol.
    """
    ...
```

2. **Register it** in `agent/utils/sandbox.py` by importing your factory and adding it to `SANDBOX_FACTORIES`:

```python
from agent.integrations.my_provider import create_my_provider_sandbox

SANDBOX_FACTORIES = {
    ...
    "my_provider": create_my_provider_sandbox,
}
```

The factory must return an object implementing `SandboxBackendProtocol` from `deepagents`. See the existing integration files for reference.

### Building a custom sandbox provider

If none of the built-in providers fit, you can build your own. The agent accepts any backend that implements `SandboxBackendProtocol` from `deepagents`. The protocol requires:

- **File operations**: `ls_info()`, `read()`, `write()`, `edit()`, `glob_info()`, `grep_raw()`
- **Shell execution**: `execute(command, timeout=None) -> ExecuteResponse`
- **Identity**: `id` property returning a unique sandbox identifier

The easiest approach is to extend `BaseSandbox` from `deepagents.backends.sandbox` — it implements all file operations by delegating to `execute()`, so you only need to implement the shell execution layer:

```python
from deepagents.backends.sandbox import BaseSandbox
from deepagents.backends.protocol import ExecuteResponse

class MySandbox(BaseSandbox):
    def __init__(self, connection):
        self._conn = connection

    @property
    def id(self) -> str:
        return self._conn.id

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        result = self._conn.run(command, timeout=timeout or 300)
        return ExecuteResponse(
            output=result.stdout + result.stderr,
            exit_code=result.exit_code,
            truncated=False,
        )
```

See `agent/integrations/langsmith.py` (`LangSmithBackend` class) for a full reference implementation.

---

## 2. Model

The model is configured in the `get_agent()` function in `agent/server.py`:

```python
model=make_model("anthropic:claude-opus-4-6", temperature=0, max_tokens=20_000)
```

### Switching models

Use the `provider:model` format:

```python
# Anthropic
model=make_model("anthropic:claude-sonnet-4-6", temperature=0, max_tokens=16_000)

# OpenAI (uses Responses API by default)
model=make_model("openai:gpt-4o", temperature=0, max_tokens=16_000)

# Google
model=make_model("google_genai:gemini-2.5-pro", temperature=0, max_tokens=16_000)
```

The `make_model()` helper in `agent/utils/model.py` wraps `langchain.chat_models.init_chat_model`. For OpenAI models, it automatically enables the Responses API. For full control, pass a pre-configured model instance directly:

```python
from langchain_anthropic import ChatAnthropic

model = ChatAnthropic(model_name="claude-sonnet-4-6", temperature=0, max_tokens=16_000)

return create_deep_agent(
    model=model,
    ...
)
```

### Using different models per context

You can route to different models based on task complexity, repo, or trigger source:

```python
async def get_agent(config: RunnableConfig) -> Pregel:
    source = config["configurable"].get("source")
    
    if source == "slack":
        # Faster model for Slack Q&A
        model = make_model("anthropic:claude-sonnet-4-6", temperature=0, max_tokens=16_000)
    else:
        # Full model for code changes from Linear
        model = make_model("anthropic:claude-opus-4-6", temperature=0, max_tokens=20_000)
    
    return create_deep_agent(model=model, ...)
```

---

## 3. Tools

Open SWE ships with five custom tools on top of the built-in Deep Agents tools (file operations, shell execution, subagents, todos):

| Tool | File | Purpose |
|---|---|---|
| `commit_and_open_pr` | `agent/tools/commit_and_open_pr.py` | Git commit + draft PR (GitHub or Azure DevOps Git) |
| `fetch_url` | `agent/tools/fetch_url.py` | Fetch web pages as markdown |
| `http_request` | `agent/tools/http_request.py` | HTTP API calls |
| `linear_comment` | `agent/tools/linear_comment.py` | Post comments on Linear tickets |
| `slack_thread_reply` | `agent/tools/slack_thread_reply.py` | Reply in Slack threads |

### Adding a tool

Create a new file in `agent/tools/`, define a function, and add it to the tools list.

**Example — adding a Datadog search tool:**

```python
# agent/tools/datadog_search.py
import requests
from typing import Any

def datadog_search(query: str, time_range: str = "1h") -> dict[str, Any]:
    """Search Datadog logs for debugging context.

    Args:
        query: Datadog log query string
        time_range: Time range to search (e.g. "1h", "24h", "7d")

    Returns:
        Dictionary with matching log entries
    """
    # Your Datadog API integration here
    ...
```

Then register it in `agent/server.py`:

```python
from .tools import commit_and_open_pr, fetch_url, http_request, linear_comment, slack_thread_reply
from .tools.datadog_search import datadog_search

return create_deep_agent(
    ...
    tools=[
        http_request, fetch_url, commit_and_open_pr,
        linear_comment, slack_thread_reply,
        datadog_search,  # new tool
    ],
    ...
)
```

The agent will automatically see the tool's name, docstring, and parameter types — the docstring serves as the tool description, so write it clearly.

### Removing tools

If you only use Linear (not Slack), remove `slack_thread_reply` from the tools list and vice versa. If you don't need web fetching, remove `fetch_url`. The only tool that's essential to the core workflow is `commit_and_open_pr`.

### Conditional tools

You can vary the toolset based on the trigger source:

```python
base_tools = [http_request, fetch_url, commit_and_open_pr]
source = config["configurable"].get("source")

if source == "linear":
    tools = [*base_tools, linear_comment]
elif source == "slack":
    tools = [*base_tools, slack_thread_reply]
else:
    tools = [*base_tools, linear_comment, slack_thread_reply]

return create_deep_agent(tools=tools, ...)
```

---

## 4. Triggers

Open SWE supports **Linear**, **Slack**, **GitHub**, and optional **Azure DevOps Boards** (Service Hooks). Each is implemented as a webhook endpoint in `agent/webapp.py` (or dedicated `azure_devops_*` helper modules). You can add, remove, or modify triggers independently.

### Removing a trigger

If you don't use Linear, simply don't configure the Linear webhook and remove the env vars. Same for Slack. The webhook endpoints still exist but won't receive events.

To fully remove a trigger's code, delete the corresponding endpoint from `agent/webapp.py`:

- **Linear**: `linear_webhook()` and `process_linear_issue()`
- **Slack**: `slack_webhook()` and `process_slack_mention()`
- **Azure DevOps**: `azure_devops_webhook()` and `process_azure_devops_work_item()` (and related helpers under `agent/utils/azure_devops_*.py`, `azure_devops_boards.py`)

### Customizing Linear routing

The `LINEAR_TEAM_TO_REPO` dict in `agent/utils/linear_team_repo_map.py` maps Linear teams and projects to GitHub repos:

```python
LINEAR_TEAM_TO_REPO = {
    "Engineering": {
        "projects": {
            "backend": {"owner": "my-org", "name": "backend"},
            "frontend": {"owner": "my-org", "name": "frontend"},
        },
        "default": {"owner": "my-org", "name": "monorepo"},
    },
}
```

### Customizing Azure DevOps Boards routing

Map each **DevOps organization + project** to an Azure DevOps Git `repo` dict in `agent/utils/azure_devops_project_repo_map.py` (keys like `"myorg/my-project"`). Alternatively, set `AZURE_DEVOPS_WEBHOOK_DEFAULT_REPO_OWNER`, `AZURE_DEVOPS_WEBHOOK_DEFAULT_REPO_PROJECT`, and `AZURE_DEVOPS_WEBHOOK_DEFAULT_REPO_NAME` for a single default. See §7 for PAT scopes and Service Hook setup.

### Customizing Slack routing

Slack uses env vars for default routing:

```bash
SLACK_REPO_OWNER="my-org"
SLACK_REPO_NAME="my-repo"
```

Users can override per-message with `repo:owner/name` syntax in their Slack message.

### Adding a new trigger

To add a new invocation surface (e.g. Jira, Discord, a custom API):

1. **Add a webhook endpoint** in `agent/webapp.py`:

```python
@app.post("/webhooks/my-trigger")
async def my_trigger_webhook(request: Request, background_tasks: BackgroundTasks):
    # Parse the incoming event
    payload = await request.json()
    
    # Extract task description and repo info
    task_description = payload["description"]
    repo_config = {"owner": "my-org", "name": "my-repo"}
    
    # Create a LangGraph run
    background_tasks.add_task(process_my_trigger, task_description, repo_config)
    return {"status": "accepted"}
```

2. **Create a processing function** that builds the prompt and starts an agent run:

```python
async def process_my_trigger(task_description: str, repo_config: dict):
    thread_id = generate_deterministic_id(task_description)
    langgraph_client = get_client(url=LANGGRAPH_URL)
    
    await langgraph_client.runs.create(
        thread_id,
        "agent",
        input={"messages": [{"role": "user", "content": task_description}]},
        config={"configurable": {
            "repo": repo_config,
            "source": "my-trigger",
            "user_email": "user@example.com",
        }},
        if_not_exists="create",
    )
```

3. **Add a communication tool** (optional) so the agent can report back:

```python
# agent/tools/my_trigger_reply.py
def my_trigger_reply(message: str) -> dict:
    """Post a reply to the triggering service."""
    # Your API call here
    ...
```

The key fields in `config.configurable` are:
- `repo`: GitHub shape `{"owner": "...", "name": "..."}`, or Azure DevOps Git shape below — which repo to work on
- `source`: string identifying the trigger (used for auth routing and communication)
- `user_email`: the triggering user's email (for GitHub OAuth resolution)

For **Azure DevOps Git**, use the same `owner` and `name` keys as GitHub (`owner` = Azure DevOps organization), plus **`project`** (Azure DevOps’s extra segment in the REST path):

```python
repo_config = {
    "scm_provider": "azure_devops",
    "owner": "my-org",
    "project": "MyProject",
    "name": "my-repo",
}
```

(`organization` is still accepted as an alias for `owner` if you prefer that name.)

Set `AZURE_DEVOPS_PAT` in the environment (see [Installation Guide](INSTALLATION.md#6-environment-variables)). The sandbox must clone the repo over **HTTPS** from `dev.azure.com` so `git push` can use the same PAT.

---

## 5. System prompt

The system prompt is assembled in `agent/prompt.py` from modular sections. You can customize behavior by editing individual sections:

| Section | What it controls |
|---|---|
| `WORKING_ENV_SECTION` | Sandbox paths and execution constraints |
| `TASK_EXECUTION_SECTION` | Workflow steps (understand → implement → verify → submit) |
| `CODING_STANDARDS_SECTION` | Code style, testing, and quality rules |
| `COMMIT_PR_SECTION` | PR title/body format and commit conventions |
| `CODE_REVIEW_GUIDELINES_SECTION` | How the agent reviews code changes |
| `COMMUNICATION_SECTION` | Formatting and messaging guidelines |

### Using AGENTS.md

Drop an `AGENTS.md` file in the root of any repository to add repo-specific instructions. The agent reads it from the sandbox at startup and appends it to the system prompt. This is the easiest way to encode conventions per-repo without modifying Open SWE's code.

---

## 6. Middleware

Middleware hooks run around the agent loop. Open SWE includes four:

| Middleware | Type | Purpose |
|---|---|---|
| `ToolErrorMiddleware` | Tool error handler | Catches and formats tool errors |
| `check_message_queue_before_model` | Before model | Injects follow-up messages that arrived mid-run |
| `ensure_no_empty_msg` | Before model | Prevents empty messages from reaching the model |
| `open_pr_if_needed` | After agent | Safety net — opens a PR if the agent didn't |

Add custom middleware by appending to the middleware list in `get_agent()`. See the [LangChain middleware docs](https://python.langchain.com/docs/concepts/agents/#middleware) for the `@before_model` and `@after_agent` decorators.

**Example — adding a CI check after agent completion:**

```python
from langchain.agents.middleware import AgentState, after_agent
from langgraph.runtime import Runtime

@after_agent
async def run_ci_check(state: AgentState, runtime: Runtime):
    """Run CI checks after the agent finishes."""
    # Trigger your CI pipeline here
    ...
```

Then add it to the middleware list:

```python
middleware=[
    ToolErrorMiddleware(),
    check_message_queue_before_model,
    ensure_no_empty_msg,
    open_pr_if_needed,
    run_ci_check,  # new middleware
],
```

---

## 7. Azure DevOps Git

Open SWE can open **draft pull requests** in Azure DevOps Git (same `commit_and_open_pr` tool and `open_pr_if_needed` middleware as GitHub). GitHub App + OAuth still apply to GitHub-hosted repos; Azure DevOps uses a **personal access token (PAT)**.

### Environment

| Variable | Required when | Purpose |
|---|---|---|
| `AZURE_DEVOPS_PAT` | `repo.scm_provider == "azure_devops"` | PAT for REST (create PR) and HTTPS `git push` to `dev.azure.com` |

Optionally pass `azure_devops_pat` in `configurable` for the same value if you cannot use env vars.

### PAT scopes

Create a PAT in Azure DevOps with at least:

- **Code**: Read & write  
- **Pull requests**: Read & write  

### Repository configuration

Same shape as GitHub for org + repo (`owner`, `name`), plus `project`. Example:

```python
"repo": {
    "scm_provider": "azure_devops",
    "owner": "contoso",
    "project": "Engineering",
    "name": "api-service",
}
```

### Sandbox clone URL

For **`scm_provider: "azure_devops"`**, the agent clones `https://dev.azure.com/{owner}/{project}/_git/{name}.git` in the sandbox using `AZURE_DEVOPS_PAT`. For other ways to run against Azure DevOps (e.g. custom templates), the remote must still be HTTPS under `dev.azure.com` so push credentials work.

### `repo` config per run

- **GitHub** (default): omit `scm_provider` or set `"github"`; use `owner` + `name`. Auth: GitHub App installation token and optional per-user OAuth.
- **Azure DevOps Git**: `scm_provider: "azure_devops"` plus `owner`, `project`, `name`; auth: `AZURE_DEVOPS_PAT` for push + REST.

### What works with GitHub vs Azure DevOps Git

Stock Open SWE is **GitHub-first** for GitHub webhooks. Azure DevOps supports **clone + push + draft PR**, optional **Boards Service Hooks**, and PAT-based auth.

| Capability | GitHub-hosted repo | Azure DevOps Git repo |
|---|---|---|
| **Clone into sandbox** | GitHub App (standard agent setup) | Automatic when `scm_provider` is `azure_devops` (HTTPS clone URL built from `owner` / `project` / `name`) |
| **Git push** | App token or user OAuth | `AZURE_DEVOPS_PAT` (credential helper for `dev.azure.com`) |
| **Draft pull request** | `commit_and_open_pr`, `open_pr_if_needed` | Same tools — REST create PR in Azure DevOps |
| **Trigger: Linear** | Yes — `LINEAR_TEAM_TO_REPO` → `owner` / `name` | Only if routing supplies Azure DevOps `repo` config |
| **Trigger: Slack** | Yes — `repo:owner/name` or defaults | Only if routing supplies Azure DevOps `repo` config |
| **Trigger: GitHub** (e.g. `@openswe` on PR/issue) | Yes | **No** — no Azure Repos PR-comment webhook in stock code |
| **Trigger: Azure Boards** (work item commented + `@openswe`) | — | **Yes** — `POST /webhooks/azure-devops`; map project → repo via `agent/utils/azure_devops_project_repo_map.py` or `AZURE_DEVOPS_WEBHOOK_DEFAULT_REPO_*` env vars (see [Installation](INSTALLATION.md)) |
| **Follow-up on existing PR** (review thread) | GitHub webhook flow | **Not** supported out of the box for Azure DevOps PRs |

### Azure DevOps Boards (Service Hooks)

1. In Azure DevOps: **Project settings → Service hooks → New subscription** → event **Work item commented** (or equivalent) → Webhook URL `https://<host>/webhooks/azure-devops`.
2. Under **Additional settings**, add an HTTP header, e.g. `X-Azure-DevOps-Webhook-Secret: <random secret>`, and set the same value in `AZURE_DEVOPS_WEBHOOK_SECRET`.
3. Map **organization + project** to a Git repo: edit `AZURE_DEVOPS_PROJECT_TO_REPO` in `agent/utils/azure_devops_project_repo_map.py` (keys like `org/project`), **or** set `AZURE_DEVOPS_WEBHOOK_DEFAULT_REPO_OWNER`, `AZURE_DEVOPS_WEBHOOK_DEFAULT_REPO_PROJECT`, and `AZURE_DEVOPS_WEBHOOK_DEFAULT_REPO_NAME` for a single default repo.
4. PAT must include **Work items (Read & write)** for comments, plus **Code** and **Pull requests** for git/PR. Use `@openswe` in the work item comment to trigger; agent replies with `azure_devops_work_item_comment` (prefixed with `[Open SWE]` to avoid webhook loops).
5. Optional: `ALLOWED_AZURE_DEVOPS_ORGS` (comma-separated) to restrict which DevOps organizations are accepted.
