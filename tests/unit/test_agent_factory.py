"""Tests for runtime task-specific agent construction and safety checks."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence

import pytest

from dag_codegen.agents import DynamicAgentFactory, ProjectContext
from dag_codegen.agents.registry import CapabilityRegistry, RegisteredTool, RegistryError, ToolRegistry
from dag_codegen.models import (
    AgentConfiguration,
    AgentExecutionResult,
    CapabilityDef,
    DAGNode,
    ExecutionMetrics,
    ExecutionPolicy,
    ProducedArtifact,
    ProjectSpecification,
    TaskStatus,
    ToolDef,
)


class RecordingBackend:
    def __init__(self, status: TaskStatus = TaskStatus.COMPLETED, path: str | None = None) -> None:
        self.status = status
        self.path = path
        self.last_configuration: AgentConfiguration | None = None
        self.last_dependencies: Mapping[str, AgentExecutionResult] = {}

    async def execute(self, configuration: AgentConfiguration, task: DAGNode,
                      project_context: ProjectContext,
                      dependency_outputs: Mapping[str, AgentExecutionResult],
                      tools: Sequence[ToolDef]) -> AgentExecutionResult:
        self.last_configuration = configuration
        self.last_dependencies = dependency_outputs
        path = self.path or task.expected_outputs[0]
        artifacts = (
            [ProducedArtifact(path=path, content="generated", summary="test output")]
            if self.status == TaskStatus.COMPLETED else []
        )
        return AgentExecutionResult(
            task_id=task.task_id,
            agent_id=configuration.agent_id,
            status=self.status,
            summary="Task handled by a generic configured runtime.",
            produced_artifacts=artifacts,
            metrics=ExecutionMetrics(tool_calls=0),
        )


def _task(task_id: str = "task_page", dependencies: list[str] | None = None,
          required_tools: list[str] | None = None) -> DAGNode:
    return DAGNode(
        task_id=task_id,
        description="Implement the requested page.",
        objective="Create a page artifact from the supplied project specification.",
        dependencies=dependencies or [],
        required_capabilities=["route_page_authoring"],
        required_tools=required_tools or [],
        input_artifacts=["src/app/globals.css"] if dependencies else [],
        expected_outputs=["src/app/page.tsx"],
        owned_paths=["src/app/page.tsx"],
        acceptance_criteria=["The page artifact is produced."],
    )


@pytest.fixture
def project_context(sample_spec: ProjectSpecification) -> ProjectContext:
    return ProjectContext(project_id="project_demo", specification=sample_spec)


@pytest.mark.asyncio
async def test_factory_creates_unique_task_specific_agents(project_context: ProjectContext) -> None:
    backend = RecordingBackend()
    factory = DynamicAgentFactory(backend)
    task = _task()

    first = await factory.create_agent(task, project_context, {})
    second = await factory.create_agent(task, project_context, {})

    assert first.configuration.agent_id != second.configuration.agent_id
    assert first.configuration.task_id == task.task_id
    assert first.configuration.selected_capabilities == ["route_page_authoring"]
    assert "Implement only the requested route" in first.configuration.synthesized_prompt
    assert first.configuration.allowed_write_paths == ["src/app/page.tsx"]
    assert "NTI-Inspired Educational Portal" in first.configuration.synthesized_prompt


@pytest.mark.asyncio
async def test_factory_requires_every_dependency_to_be_successful(
    project_context: ProjectContext,
) -> None:
    factory = DynamicAgentFactory(RecordingBackend())
    task = _task(dependencies=["task_tokens"])

    with pytest.raises(ValueError, match="before dependencies complete"):
        await factory.create_agent(task, project_context, {})

    failed = AgentExecutionResult(
        task_id="task_tokens",
        agent_id="agent_tokens",
        status=TaskStatus.FAILED,
        summary="Prerequisite failed",
    )
    with pytest.raises(ValueError, match="not successful"):
        await factory.create_agent(task, project_context, {"task_tokens": failed})


@pytest.mark.asyncio
async def test_factory_injects_only_declared_dependency_outputs(
    project_context: ProjectContext,
) -> None:
    backend = RecordingBackend()
    factory = DynamicAgentFactory(backend)
    task = _task(dependencies=["task_tokens"])
    successful = AgentExecutionResult(
        task_id="task_tokens",
        agent_id="agent_tokens",
        status=TaskStatus.COMPLETED,
        summary="Global style tokens created",
        produced_artifacts=[
            ProducedArtifact(path="src/app/globals.css", content=":root {}", summary="tokens")
        ],
    )
    unrelated = AgentExecutionResult(
        task_id="task_unrelated",
        agent_id="agent_unrelated",
        status=TaskStatus.COMPLETED,
        summary="Not a prerequisite",
    )

    agent = await factory.create_agent(
        task, project_context, {"task_tokens": successful, "task_unrelated": unrelated}
    )
    assert agent.configuration.dependency_artifact_refs == ["src/app/globals.css"]
    assert set(agent.dependency_outputs) == {"task_tokens"}
    assert "Global style tokens created" in agent.configuration.synthesized_prompt


@pytest.mark.asyncio
async def test_factory_selects_only_allowlisted_required_tools(
    project_context: ProjectContext,
) -> None:
    definition = ToolDef(
        tool_name="inspect_project",
        description="Inspect read-only project metadata.",
        parameters_schema={"type": "object", "properties": {}},
    )
    tools = ToolRegistry([RegisteredTool(definition=definition)])
    factory = DynamicAgentFactory(RecordingBackend(), tool_registry=tools)
    agent = await factory.create_agent(
        _task(required_tools=["inspect_project"]), project_context, {}
    )
    assert agent.configuration.selected_tools == ["inspect_project"]
    assert [item.tool_name for item in agent.tools] == ["inspect_project"]

    with pytest.raises(RegistryError, match="Unknown required tools"):
        await factory.create_agent(
            _task(required_tools=["unregistered_tool"]), project_context, {}
        )


@pytest.mark.asyncio
async def test_factory_rejects_unknown_capability(project_context: ProjectContext) -> None:
    task = _task().model_copy(update={"required_capabilities": ["unknown_capability"]})
    with pytest.raises(RegistryError, match="Unknown required capabilities"):
        await DynamicAgentFactory(RecordingBackend()).create_agent(task, project_context, {})


@pytest.mark.asyncio
async def test_runtime_validates_expected_artifacts_and_path_ownership(
    project_context: ProjectContext,
) -> None:
    agent = await DynamicAgentFactory(RecordingBackend()).create_agent(
        _task(), project_context, {}
    )
    result = await agent.run()
    assert result.status == TaskStatus.COMPLETED
    assert result.produced_artifacts[0].path == "src/app/page.tsx"

    unauthorized = await DynamicAgentFactory(
        RecordingBackend(path="src/secret.txt")
    ).create_agent(_task(), project_context, {})
    with pytest.raises(ValueError, match="unauthorized paths"):
        await unauthorized.run()


@pytest.mark.asyncio
async def test_runtime_rejects_completed_result_missing_expected_output(
    project_context: ProjectContext,
) -> None:
    class EmptyBackend(RecordingBackend):
        async def execute(self, configuration: AgentConfiguration, task: DAGNode,
                          project_context: ProjectContext,
                          dependency_outputs: Mapping[str, AgentExecutionResult],
                          tools: Sequence[ToolDef]) -> AgentExecutionResult:
            return AgentExecutionResult(
                task_id=task.task_id, agent_id=configuration.agent_id,
                status=TaskStatus.COMPLETED, summary="Claimed completion with no artifact",
            )

    agent = await DynamicAgentFactory(EmptyBackend()).create_agent(
        _task(), project_context, {}
    )
    with pytest.raises(ValueError, match="omitted expected output"):
        await agent.run()


@pytest.mark.asyncio
async def test_runtime_enforces_tool_call_limit(project_context: ProjectContext) -> None:
    class ExcessiveToolBackend(RecordingBackend):
        async def execute(self, configuration: AgentConfiguration, task: DAGNode,
                          project_context: ProjectContext,
                          dependency_outputs: Mapping[str, AgentExecutionResult],
                          tools: Sequence[ToolDef]) -> AgentExecutionResult:
            return AgentExecutionResult(
                task_id=task.task_id, agent_id=configuration.agent_id,
                status=TaskStatus.FAILED, summary="Tool budget exceeded",
                errors=["Too many tool calls"],
                metrics=ExecutionMetrics(tool_calls=3),
            )

    policy = ExecutionPolicy(max_tool_calls=2)
    agent = await DynamicAgentFactory(ExcessiveToolBackend(), default_policy=policy).create_agent(
        _task(), project_context, {}
    )
    with pytest.raises(ValueError, match="maximum tool-call"):
        await agent.run()


@pytest.mark.asyncio
async def test_runtime_timeout_is_bounded(project_context: ProjectContext) -> None:
    class SlowBackend(RecordingBackend):
        async def execute(self, configuration: AgentConfiguration, task: DAGNode,
                          project_context: ProjectContext,
                          dependency_outputs: Mapping[str, AgentExecutionResult],
                          tools: Sequence[ToolDef]) -> AgentExecutionResult:
            await asyncio.sleep(0.05)
            return await super().execute(
                configuration, task, project_context, dependency_outputs, tools
            )

    policy = ExecutionPolicy(timeout_seconds=0.01)
    agent = await DynamicAgentFactory(SlowBackend(), default_policy=policy).create_agent(
        _task(), project_context, {}
    )
    with pytest.raises(TimeoutError, match="exceeded"):
        await agent.run()
