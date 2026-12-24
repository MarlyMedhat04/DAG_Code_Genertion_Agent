"""Deterministic tests for dependency-aware scheduling, retries, and failure isolation."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping

import pytest

from dag_codegen.agents.context import ProjectContext
from dag_codegen.execution import ExecutionEngine
from dag_codegen.models import (
    AgentConfiguration,
    AgentExecutionResult,
    DAGNode,
    ExecutionPolicy,
    ProducedArtifact,
    RunStatus,
    TaskDAG,
    TaskStatus,
)


class MockAgent:
    def __init__(self, task: DAGNode, configuration: AgentConfiguration,
                 *, fail_attempts: int = 0, delay: float = 0.0,
                 counters: dict | None = None) -> None:
        self.task = task
        self.configuration = configuration
        self.fail_attempts = fail_attempts
        self.delay = delay
        self.counters = counters if counters is not None else {}

    async def run(self) -> AgentExecutionResult:
        if self.delay:
            await asyncio.sleep(self.delay)
        attempt = self.counters.get(self.task.task_id, 0) + 1
        self.counters[self.task.task_id] = attempt
        if attempt <= self.fail_attempts:
            return AgentExecutionResult(
                task_id=self.task.task_id,
                agent_id=self.configuration.agent_id,
                status=TaskStatus.FAILED,
                summary="Intentional mock failure.",
                errors=["transient mock failure"],
            )
        artifacts = [
            ProducedArtifact(path=path, content=f"content for {path}", summary="mock output")
            for path in self.task.expected_outputs
        ]
        return AgentExecutionResult(
            task_id=self.task.task_id,
            agent_id=self.configuration.agent_id,
            status=TaskStatus.COMPLETED,
            summary="Mock task completed.",
            produced_artifacts=artifacts,
        )


class MockFactory:
    def __init__(self, *, fail_attempts: Mapping[str, int] | None = None,
                 delay: float = 0.0, counters: dict | None = None,
                 active_tracker: dict | None = None) -> None:
        self.fail_attempts = dict(fail_attempts or {})
        self.delay = delay
        self.counters = counters if counters is not None else {}
        self.active_tracker = active_tracker
        self.created: list[str] = []

    async def create_agent(self, task: DAGNode, project_context: ProjectContext,
                           dependency_outputs: Mapping[str, AgentExecutionResult]) -> MockAgent:
        assert set(dependency_outputs) == set(task.dependencies)
        self.created.append(task.task_id)
        configuration = AgentConfiguration(
            agent_id=f"agent_{len(self.created)}",
            task_id=task.task_id,
            synthesized_prompt="A dynamically configured task execution prompt.",
            selected_capabilities=task.required_capabilities,
            allowed_write_paths=task.owned_paths or task.expected_outputs,
            execution_policy=ExecutionPolicy(),
        )
        return MockAgent(
            task, configuration,
            fail_attempts=self.fail_attempts.get(task.task_id, 0),
            delay=self.delay,
            counters=self.counters,
        )


def _dag(spec_id: str, nodes: list[DAGNode]) -> TaskDAG:
    return TaskDAG(dag_id="dag_exec_test", spec_id=spec_id, nodes=nodes)


def _node(task_id: str, *, dependencies: list[str] | None = None,
          priority: int = 1, max_retries: int = 1) -> DAGNode:
    output = f"src/{task_id}.txt"
    return DAGNode(
        task_id=task_id,
        description=f"Task {task_id}",
        objective=f"Produce {output}",
        dependencies=dependencies or [],
        required_capabilities=["generic_task_execution"],
        expected_outputs=[output],
        owned_paths=[output],
        acceptance_criteria=["Expected output is produced."],
        priority=priority,
        max_retries=max_retries,
    )


@pytest.mark.asyncio
async def test_dependent_task_waits_for_successful_prerequisite(
    sample_spec, sample_dag
) -> None:
    factory = MockFactory(delay=0.01)
    run = await ExecutionEngine(factory, max_concurrency=2).run(
        sample_dag, ProjectContext(project_id="test_project", specification=sample_spec)
    )
    assert run.successful
    assert run.trace.run_status == RunStatus.COMPLETED
    assert run.task_states["task_tokens"] == TaskStatus.COMPLETED
    assert run.task_states["task_navbar"] == TaskStatus.COMPLETED
    assert factory.created.index("task_tokens") < factory.created.index("task_navbar")
    assert run.trace.results["task_navbar"].produced_artifacts[0].path == "src/components/Navbar.tsx"


@pytest.mark.asyncio
async def test_independent_tasks_run_in_parallel_with_bounded_concurrency(sample_spec) -> None:
    active = {"now": 0, "maximum": 0}
    class ParallelAgent(MockAgent):
        async def run(self):
            active["now"] += 1
            active["maximum"] = max(active["maximum"], active["now"])
            try:
                await asyncio.sleep(0.03)
                return await super().run()
            finally:
                active["now"] -= 1

    class ParallelFactory(MockFactory):
        async def create_agent(self, task, project_context, dependency_outputs):
            self.created.append(task.task_id)
            config = AgentConfiguration(
                agent_id=f"agent_{len(self.created)}", task_id=task.task_id,
                synthesized_prompt="Task prompt for parallel execution.",
                selected_capabilities=task.required_capabilities,
                allowed_write_paths=task.expected_outputs,
            )
            return ParallelAgent(task, config, counters=self.counters)

    dag = _dag(sample_spec.spec_id, [_node("task_alpha"), _node("task_beta"), _node("task_gamma")])
    run = await ExecutionEngine(ParallelFactory(), max_concurrency=2).run(
        dag, ProjectContext(project_id="parallel_project", specification=sample_spec)
    )
    assert run.successful
    assert active["maximum"] == 2
    assert run.trace.execution_waves == [["task_alpha", "task_beta", "task_gamma"]]


@pytest.mark.asyncio
async def test_transient_failure_is_retried_and_recorded(sample_spec) -> None:
    dag = _dag(sample_spec.spec_id, [_node("task_retry", max_retries=2)])
    factory = MockFactory(fail_attempts={"task_retry": 2})
    run = await ExecutionEngine(factory).run(
        dag, ProjectContext(project_id="retry_project", specification=sample_spec)
    )
    assert run.successful
    assert run.task_states["task_retry"] == TaskStatus.COMPLETED
    assert len(run.trace.attempts) == 3
    assert [attempt.status for attempt in run.trace.attempts] == [
        TaskStatus.FAILED, TaskStatus.FAILED, TaskStatus.COMPLETED
    ]
    transitions = [
        event.details.get("to") for event in run.trace.events
        if event.task_id == "task_retry" and event.event_type == "task_state_changed"
    ]
    assert transitions.count(TaskStatus.RETRYING.value) == 2


@pytest.mark.asyncio
async def test_permanent_failure_blocks_descendants_but_not_independent_branches(sample_spec) -> None:
    dag = _dag(sample_spec.spec_id, [
        _node("task_broken", max_retries=0),
        _node("task_dependent", dependencies=["task_broken"]),
        _node("task_independent", max_retries=0),
    ])
    factory = MockFactory(fail_attempts={"task_broken": 1})
    run = await ExecutionEngine(factory, max_concurrency=2).run(
        dag, ProjectContext(project_id="failure_project", specification=sample_spec)
    )
    assert not run.successful
    assert run.trace.run_status == RunStatus.FAILED
    assert run.task_states["task_broken"] == TaskStatus.FAILED
    assert run.task_states["task_dependent"] == TaskStatus.BLOCKED
    assert run.task_states["task_independent"] == TaskStatus.COMPLETED
    assert "task_dependent" not in factory.created


@pytest.mark.asyncio
async def test_scheduler_rejects_context_for_different_specification(sample_spec, sample_dag) -> None:
    context = ProjectContext(project_id="wrong_project", specification=sample_spec)
    with pytest.raises(ValueError, match="spec_id does not match"):
        await ExecutionEngine(MockFactory()).run(
            sample_dag.model_copy(update={"spec_id": "another_spec"}), context
        )


def test_scheduler_requires_positive_concurrency() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        ExecutionEngine(MockFactory(), max_concurrency=0)


@pytest.mark.asyncio
async def test_execution_engine_commits_artifacts_to_workspace(sample_spec, sample_dag, tmp_path) -> None:
    from dag_codegen.workspace import ArtifactStore, WorkspaceManager

    store = ArtifactStore(WorkspaceManager(tmp_path), "execution_project")
    run = await ExecutionEngine(MockFactory(), artifact_sink=store).run(
        sample_dag,
        ProjectContext(project_id="execution_project", specification=sample_spec),
    )
    assert run.successful
    assert store.read_text("src/app/globals.css") == (
        "content for src/app/globals.css"
    )
    assert store.read_text("src/components/Navbar.tsx") == (
        "content for src/components/Navbar.tsx"
    )
    assert len(store.list_artifacts()) == 2
    assert sum(event.event_type == "artifacts_committed" for event in run.trace.events) == 2
