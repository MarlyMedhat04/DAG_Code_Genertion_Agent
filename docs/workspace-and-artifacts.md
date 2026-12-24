# Workspace and Artifact Store (Phase 6)

Phase 6 begins connecting structured agent outputs to real project files. Each project receives an isolated directory under a configured workspace root. Agents do not receive unrestricted filesystem access: the store accepts only artifacts listed in the producing DAG task's `owned_paths` (or `expected_outputs` when no explicit ownership list exists).

## Basic usage

```python
from dag_codegen.workspace import ArtifactStore, WorkspaceManager

manager = WorkspaceManager("./generated_workspaces")
store = ArtifactStore(manager, project_id="nti_demo")

# After the execution engine returns a successful task result:
task = dag.get_node("task_page")
result = execution_run.trace.results[task.task_id]
records = store.commit_task_result(task, result)

print(store.read_text("src/app/page.tsx"))
print(records[0].current_version)
```

## Safety and conflict rules

- Project IDs are validated before creating a workspace.
- Artifact paths are normalized as POSIX relative paths; absolute paths, Windows drive paths, null bytes, and parent traversal are rejected.
- Resolved paths must remain inside the project workspace, including after parent directory creation.
- The internal `.dag_codegen/` directory is reserved for metadata and immutable content snapshots.
- Each artifact path has one owning task. A different task cannot overwrite it.
- A task may create later versions of its own artifact; every content version is retained by SHA-256 under `.dag_codegen/versions/`.
- File leases provide explicit exclusive reservations for concurrent writers.
- A task result must be successful, match the task ID, include every expected output, and contain no undeclared paths.

## Artifact metadata

The store persists `ArtifactRecord` entries in `.dag_codegen/artifacts.json`. Each record includes owner, current version, content hash, byte size, MIME type, status, and version history. Metadata is reloaded when a store is constructed again for the same project workspace.

## Integration boundary

This initial Phase 6 slice persists completed task outputs. It does not yet make agent tool calls execute against a live workspace, automatically commit from inside the scheduler, run a package-manager build, or validate browser routes. The next integration step will connect the store to task execution through an explicit artifact sink and add application assembly/build checks. The store is synchronous and intended for bounded local writes; callers should not share one store instance across separate processes.
