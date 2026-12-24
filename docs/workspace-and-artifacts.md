# Workspace and Artifact Store (Phase 6)

Each project receives an isolated directory under a configured workspace root. The dynamic agent factory can attach task-scoped workspace tools when a `WorkspaceManager` is supplied. Agents never receive arbitrary filesystem or shell access.

## Enable workspace tools

```python
from dag_codegen.agents import DynamicAgentFactory, OpenAIAgentBackend
from dag_codegen.workspace import WorkspaceManager

workspace_manager = WorkspaceManager("./generated_workspaces")
agent_factory = DynamicAgentFactory(
    backend=OpenAIAgentBackend(api_key="..."),
    workspace_manager=workspace_manager,
)
```

When enabled, each task agent receives three allow-listed functions:

- `read_workspace_file(path)`: reads declared task inputs, successful dependency artifacts, or the task's own staged files.
- `write_workspace_file(path, content)`: stages a complete text file only if the task owns that path.
- `list_workspace_files()`: lists only declared inputs, dependency artifacts, and staged files.

The OpenAI backend executes actual function calls through the registered handlers. Calls are bounded by the agent's `max_tool_calls` and overall timeout. Tool exceptions are returned to the model as tool results so it can recover within the same bounded call budget.

## Commit behavior

Writes are staged under the reserved `.dag_codegen/staging/<task_id>/` directory. They are not visible as committed project files while the agent is still running. After the agent returns a successful structured result, staged expected outputs are collected into its artifact payload. The execution engine then commits those outputs through the configured artifact sink.

```python
from dag_codegen.execution import ExecutionEngine
from dag_codegen.workspace import ArtifactStore, WorkspaceManager

manager = WorkspaceManager("./generated_workspaces")
store = ArtifactStore(manager, project_id="nti_demo")
run = await ExecutionEngine(
    agent_factory,
    artifact_sink=store,
).run(dag, project_context)

if run.successful:
    print(store.read_text("src/app/page.tsx"))
```

## Safety and conflict rules

- Project IDs are validated before creating a workspace.
- Artifact paths are normalized as POSIX relative paths; absolute paths, Windows drive paths, null bytes, and parent traversal are rejected.
- Resolved paths must remain inside the project workspace, including after parent directory creation.
- The internal `.dag_codegen/` directory is reserved for metadata, staging, and immutable content snapshots.
- Task agents can read only declared input files and successful dependency outputs.
- Task agents can stage writes only to `owned_paths` (or `expected_outputs` when ownership is omitted).
- Staged writes are collected only after a successful task result; failed task staging is never committed.
- Each committed artifact path has one owning task. A different task cannot overwrite it.
- Content snapshots and version metadata are persisted using SHA-256 hashes.
- File leases provide explicit exclusive reservations for conflicting writers.

## Artifact metadata

The store persists `ArtifactRecord` entries in `.dag_codegen/artifacts.json`. Each record includes owner, current version, content hash, byte size, MIME type, status, and version history.

## Current boundary

This phase now supports actual OpenAI function-call dispatch for the three workspace tools when `workspace_manager` is configured. It still does not execute arbitrary shell commands, install dependencies, assemble a full Next.js scaffold automatically, run package-manager builds, or perform browser/visual validation. Those remain the next integration and validation tasks. The store is synchronous and intended for bounded local writes; callers should not share one store instance across separate processes.
