"""Tests for scoped workspace tools and runtime artifact hydration."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import pytest

from dag_codegen.agents import DynamicAgentFactory, ProjectContext
from dag_codegen.models import (
    AgentConfiguration, AgentExecutionResult, DAGNode, ProducedArtifact,
    ProjectSpecification, TaskStatus, ToolDef,
)
from dag_codegen.workspace import ArtifactStore, WorkspaceManager
from dag_codegen.agents.workspace_tools import WorkspaceToolExecutor


def _task() -> DAGNode:
    return DAGNode(
        task_id="task_page",
        description="Create the requested page",
        objective="Write a page using the shared CSS dependency",
        dependencies=["task_styles"],
        required_capabilities=["route_page_authoring"],
        required_tools=["write_workspace_file"],
        input_artifacts=["src/app/globals.css"],
        expected_outputs=["src/app/page.tsx"],
        owned_paths=["src/app/page.tsx"],
        acceptance_criteria=["The page file is produced"],
    )


def test_workspace_tools_read_dependencies_and_stage_owned_outputs(tmp_path) -> None:
    manager = WorkspaceManager(tmp_path)
    store = ArtifactStore(manager, "project_demo")
    task = _task()
    executor = WorkspaceToolExecutor(
        manager, store, task, {"src/app/globals.css": ":root { --brand: blue; }"}
    )

    assert executor.read_file("src/app/globals.css") == ":root { --brand: blue; }"
    result = executor.write_file("src/app/page.tsx", "export default function Page() {}")
    assert result["staged"] is True
    assert executor.read_file("src/app/page.tsx") == "export default function Page() {}"
    assert executor.list_files() == ["src/app/globals.css", "src/app/page.tsx"]
    assert [item.path for item in executor.collect_expected_artifacts()] == [
        "src/app/page.tsx"
    ]
    # Staging is deliberately not yet visible as a committed project artifact.
    with pytest.raises(FileNotFoundError):
        store.read_text("src/app/page.tsx")


def test_workspace_tools_reject_undeclared_reads_and_writes(tmp_path) -> None:
    manager = WorkspaceManager(tmp_path)
    executor = WorkspaceToolExecutor(
        manager,
        ArtifactStore(manager, "project_demo"),
        _task(),
        {"src/app/globals.css": ":root {}"},
    )
    with pytest.raises(PermissionError, match="cannot read undeclared"):
        executor.read_file("src/secrets.env")
    with pytest.raises(PermissionError, match="does not own write"):
        executor.write_file("src/app/layout.tsx", "unauthorized")


@pytest.mark.asyncio
async def test_dynamic_agent_factory_attaches_workspace_tools_and_hydrates_staged_file(
    sample_spec: ProjectSpecification, tmp_path
) -> None:
    task = _task()
    dependency = AgentExecutionResult(
        task_id="task_styles",
        agent_id="agent_styles",
        status=TaskStatus.COMPLETED,
        summary="Shared styles generated",
        produced_artifacts=[
            ProducedArtifact(path="src/app/globals.css", content=":root {}")
        ],
    )
    context = ProjectContext(project_id="project_demo", specification=sample_spec)

    class Backend:
        async def execute(
            self, configuration: AgentConfiguration, task: DAGNode,
            project_context: ProjectContext,
            dependency_outputs: Mapping[str, AgentExecutionResult],
            tools: Sequence[ToolDef],
        ) -> AgentExecutionResult:
            return AgentExecutionResult(
                task_id=task.task_id,
                agent_id=configuration.agent_id,
                status=TaskStatus.COMPLETED,
                summary="Task completed",
            )

    factory = DynamicAgentFactory(
        Backend(), workspace_manager=WorkspaceManager(tmp_path)
    )
    agent = await factory.create_agent(task, context, {"task_styles": dependency})
    assert set(agent.configuration.selected_tools) == {
        "read_workspace_file", "write_workspace_file", "list_workspace_files"
    }
    assert agent.workspace_tool_executor is not None
    agent.workspace_tool_executor.write_file(
        "src/app/page.tsx", "export default function Page() {}"
    )
    result = await agent.run()
    assert result.produced_artifacts[0].content == "export default function Page() {}"


def test_new_task_attempt_clears_previous_staging(tmp_path) -> None:
    manager = WorkspaceManager(tmp_path)
    store = ArtifactStore(manager, "project_demo")
    task = _task()
    first_attempt = WorkspaceToolExecutor(manager, store, task, {})
    first_attempt.write_file("src/app/page.tsx", "failed attempt content")

    retry = WorkspaceToolExecutor(manager, store, task, {})
    assert retry.collect_expected_artifacts() == []
