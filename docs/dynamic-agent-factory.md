# Dynamic Agent Factory (Phase 4)

Phase 4 turns one validated DAG node into one uniquely identified, task-scoped runtime agent. The implementation uses one generic runtime class and does not define frontend/backend/testing/authentication agent subclasses or route tasks by role names.

## Runtime flow

1. The execution layer supplies a `DAGNode`, a validated `ProjectContext`, and successful dependency `AgentExecutionResult` values.
2. `DynamicAgentFactory` verifies every declared dependency exists, its result key matches its task ID, and its status is `completed`.
3. `CapabilityRegistry` resolves the node's required atomic capabilities. The built-in catalog includes only reusable skill fragments referenced by the current planner.
4. `ToolRegistry` resolves the task's explicit tools plus tools declared as defaults by its capabilities. Unknown tools fail closed.
5. `DynamicPromptBuilder` composes the task objective, project summary, dependency summaries/artifact references, capability guidance, tool metadata, and DAG constraints into a task-specific prompt.
6. The factory creates a unique `AgentConfiguration` and a generic `ConfiguredAgent` instance.
7. `ConfiguredAgent.run()` invokes an injected backend with a timeout and validates result identity, tool-call budget, DAG proposal policy, and output path ownership.

## Main interfaces

```python
agent = await factory.create_agent(
    task=dag.get_node("task_page_home"),
    project_context=project_context,
    dependency_outputs=completed_dependency_results,
)
result = await agent.run()
```

- `ProjectContext`: global specification, technology stack, design system, architecture decisions, shared definitions, and constraints.
- `CapabilityRegistry`: reusable task capabilities, not agent identities.
- `ToolRegistry`: allow-listed `ToolDef` metadata and optional handlers.
- `AgentBackend`: pluggable async execution protocol.
- `ConfiguredAgent`: generic runtime instance created per task.
- `OpenAIAgentBackend`: optional OpenAI structured-output backend.

## Safety and boundaries

- Missing, failed, or mismatched dependency results prevent agent construction.
- Only dependency outputs declared on the task are injected.
- Unknown capabilities and tools are rejected instead of silently ignored.
- The runtime only accepts artifacts whose paths are in the task's exclusive write allow-list.
- A completed result must include every declared expected output.
- Agent IDs are generated at runtime and are not derived from fixed role names.
- Runtime timeouts, tool-call limits, and DAG proposal permissions come from `ExecutionPolicy`.
- Tool handlers are retained on the runtime instance for the later execution/tool-dispatch phase. The current OpenAI backend receives tool metadata only and does not claim to execute tools; actual sandbox/workspace tool dispatch is intentionally part of the execution-engine integration phase.
- This phase does not write files into the generated project workspace. It returns validated artifact payloads for the later Artifact Store and DAG Execution Engine.

## Providers and testing

The default backend is injected, so unit tests use a deterministic in-memory backend without API keys or network access. To enable LLM-backed structured output, install the optional dependency with `pip install -e ".[llm]"` and construct `OpenAIAgentBackend(api_key=...)`.

Run tests with:

```bash
pytest
ruff check --select E,F src tests
```
