# DAG Execution Engine (Phase 5)

Phase 5 adds a bounded asynchronous scheduler for any validated `TaskDAG`. It consumes the generic `AgentFactory` interface from Phase 4; it does not define fixed agent roles or hardcode a project-specific task sequence.

## Basic usage

```python
from dag_codegen.agents import DynamicAgentFactory, OpenAIAgentBackend, ProjectContext
from dag_codegen.execution import ExecutionEngine

factory = DynamicAgentFactory(backend=OpenAIAgentBackend(api_key="..."))
engine = ExecutionEngine(factory, max_concurrency=3)

run = await engine.run(
    dag=validated_dag,
    project_context=project_context,
)

if run.successful:
    print(run.trace.results)
else:
    print(run.task_states)
```

For tests and local development, inject a deterministic mock factory/backend. Phase 5 does not require LLM calls.

## Scheduling behavior

1. The engine checks that the DAG and project context refer to the same specification.
2. All tasks begin in `PENDING`.
3. A task becomes `READY` only when all declared dependencies are `COMPLETED`.
4. All currently ready tasks are submitted concurrently, subject to `max_concurrency`.
5. The engine dynamically creates a task-scoped agent for each attempt and passes only that task's completed dependency results.
6. Successful results are stored in the execution trace and become available to dependent tasks in later scheduling rounds.
7. A failed attempt is retried up to `DAGNode.max_retries`. Each retry creates a fresh agent configuration.
8. A task that exhausts retries becomes `FAILED`; its pending descendants become `BLOCKED`. Independent branches continue.
9. If unfinished tasks remain but none can become ready, the engine raises a deadlock error rather than silently exiting.

## State transitions

The engine uses the existing `ALLOWED_STATUS_TRANSITIONS` contract from Phase 2. The normal path is:

```text
PENDING -> READY -> RUNNING -> COMPLETED
                         |
                         +-> RETRYING -> READY -> RUNNING
                         |
                         +-> FAILED

PENDING / READY -> BLOCKED
```

Retries are finite and task-specific. A task configured with `max_retries=2` receives at most three attempts in total.

## Concurrency and dependency isolation

- `asyncio.Semaphore` enforces the configured maximum number of concurrently running tasks.
- A task cannot be scheduled until every prerequisite has a successful result.
- The factory receives only the dependency outputs listed on that DAG node.
- Independent tasks continue if a separate branch fails.
- The scheduler records ready waves; actual simultaneous execution remains bounded by the semaphore.

## ExecutionRun and trace

`ExecutionEngine.run()` returns `ExecutionRun`:

- `successful`: whether every DAG node completed successfully.
- `task_states`: final status for every task ID.
- `trace`: run ID, specification/DAG IDs, run status, execution waves, dynamically generated agent configurations, attempt history, structured results, and chronological events.

Failures are recorded with their error messages. The engine does not print prompts, API keys, or credentials.

## Scope boundary

This phase orchestrates task attempts and structured results. It does not yet persist artifacts to a shared workspace, dispatch actual tool handlers, merge files, or validate a generated application. Those responsibilities belong to Phase 6 (Code Generation and Integration). It also does not approve agent-proposed DAG changes; proposals remain data for a later planning approval gate.
