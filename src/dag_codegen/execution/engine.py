"""Bounded asynchronous DAG scheduler with explicit state and retry handling."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Protocol
from uuid import uuid4

from dag_codegen.agents.context import ProjectContext
from dag_codegen.models import (
    ALLOWED_STATUS_TRANSITIONS,
    AgentConfiguration,
    AgentExecutionResult,
    DAGNode,
    ExecutionEvent,
    ExecutionMetrics,
    ExecutionTrace,
    RunStatus,
    StrictModel,
    TaskAttempt,
    TaskDAG,
    TaskStatus,
)


class RunnableAgent(Protocol):
    """Minimum interface required from a task-scoped runtime agent."""

    configuration: AgentConfiguration

    async def run(self) -> AgentExecutionResult:
        """Run one task attempt and return its structured result."""


class AgentFactory(Protocol):
    """Factory interface consumed by the scheduler; no role-specific agent types."""

    async def create_agent(
        self,
        task: DAGNode,
        project_context: ProjectContext,
        dependency_outputs: Mapping[str, AgentExecutionResult],
    ) -> RunnableAgent:
        """Construct a runtime agent for the supplied task and completed dependencies."""


class ArtifactSink(Protocol):
    """Persistence interface for completed task artifacts."""

    def commit_task_result(
        self, task: DAGNode, result: AgentExecutionResult
    ) -> object:
        """Persist the task's validated outputs or raise on conflict/failure."""


class ExecutionRun(StrictModel):
    """Execution trace plus final state of every node in one DAG run."""

    trace: ExecutionTrace
    task_states: dict[str, TaskStatus]
    successful: bool


class ExecutionEngine:
    """Execute a validated DAG with dependency-aware bounded parallelism.

    Tasks in the same ready set may run concurrently. A dependent task is not made
    ready until every prerequisite has returned a successful structured result.
    Failed tasks are retried at most DAGNode.max_retries times. Independent branches
    continue even when another branch fails; descendants of a failed task become blocked.
    """

    def __init__(
        self,
        agent_factory: AgentFactory,
        *,
        max_concurrency: int = 3,
        artifact_sink: ArtifactSink | None = None,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1.")
        self._agent_factory = agent_factory
        self._max_concurrency = max_concurrency
        self._artifact_sink = artifact_sink

    async def run(
        self,
        dag: TaskDAG,
        project_context: ProjectContext,
        *,
        run_id: str | None = None,
    ) -> ExecutionRun:
        """Execute all possible DAG tasks and return a complete, auditable trace."""
        if dag.spec_id != project_context.specification.spec_id:
            raise ValueError("DAG spec_id does not match the supplied project context.")

        started_at = datetime.now(timezone.utc)
        states = {node.task_id: TaskStatus.PENDING for node in dag.nodes}
        results: dict[str, AgentExecutionResult] = {}
        attempts: list[TaskAttempt] = []
        configurations: list[AgentConfiguration] = []
        events: list[ExecutionEvent] = []
        observed_waves: list[list[str]] = []
        semaphore = asyncio.Semaphore(self._max_concurrency)

        def event(
            event_type: str,
            message: str,
            task_id: str | None = None,
            agent_id: str | None = None,
            details: dict | None = None,
        ) -> None:
            events.append(
                ExecutionEvent(
                    event_type=event_type,
                    message=message,
                    task_id=task_id,
                    agent_id=agent_id,
                    details=details or {},
                )
            )

        def transition(task_id: str, target: TaskStatus, message: str) -> None:
            current = states[task_id]
            if target not in ALLOWED_STATUS_TRANSITIONS[current]:
                raise RuntimeError(
                    f"Illegal task state transition for {task_id}: {current.value} -> {target.value}"
                )
            states[task_id] = target
            event("task_state_changed", message, task_id, details={
                "from": current.value, "to": target.value
            })

        async def execute_one(task: DAGNode) -> AgentExecutionResult:
            async with semaphore:
                last_result: AgentExecutionResult | None = None
                for attempt_number in range(1, task.max_retries + 2):
                    transition(task.task_id, TaskStatus.RUNNING, "Task execution started.")
                    attempt_started = datetime.now(timezone.utc)
                    agent_id = "agent_factory"
                    error_message: str | None = None
                    produced_paths: list[str] = []
                    try:
                        dependencies = {
                            dependency_id: results[dependency_id]
                            for dependency_id in task.dependencies
                        }
                        agent = await self._agent_factory.create_agent(
                            task, project_context, dependencies
                        )
                        configuration = agent.configuration
                        agent_id = configuration.agent_id
                        configurations.append(configuration)
                        event(
                            "agent_created",
                            "A task-specific runtime agent was created.",
                            task.task_id,
                            agent_id,
                            {"attempt": attempt_number},
                        )
                        result = await agent.run()
                        if result.status == TaskStatus.COMPLETED:
                            last_result = result.model_copy(
                                update={"metrics": result.metrics.model_copy(
                                    update={"attempt": attempt_number}
                                )}
                            )
                            produced_paths = [item.path for item in result.produced_artifacts]
                            if self._artifact_sink is not None:
                                records = self._artifact_sink.commit_task_result(task, last_result)
                                event(
                                    "artifacts_committed",
                                    "Task outputs were persisted to the project workspace.",
                                    task.task_id,
                                    agent_id,
                                    {"paths": produced_paths, "artifact_count": len(records)},
                                )
                            ended_at = datetime.now(timezone.utc)
                            attempts.append(TaskAttempt(
                                task_id=task.task_id, agent_id=agent_id,
                                attempt_number=attempt_number, status=TaskStatus.COMPLETED,
                                started_at=attempt_started, ended_at=ended_at,
                                produced_paths=produced_paths,
                            ))
                            results[task.task_id] = last_result
                            transition(task.task_id, TaskStatus.COMPLETED, "Task completed successfully.")
                            event(
                                "task_completed",
                                "Task returned a validated successful result.",
                                task.task_id,
                                agent_id,
                                {"produced_paths": produced_paths, "attempt": attempt_number},
                            )
                            return last_result

                        error_message = "; ".join(result.errors) or (
                            f"Agent returned non-success status: {result.status.value}"
                        )
                        last_result = result.model_copy(
                            update={"metrics": result.metrics.model_copy(
                                update={"attempt": attempt_number}
                            )}
                        )
                    except Exception as exc:  # noqa: BLE001 - recorded and bounded by retry policy
                        error_message = f"{type(exc).__name__}: {exc}"
                        last_result = AgentExecutionResult(
                            task_id=task.task_id,
                            agent_id=agent_id,
                            status=TaskStatus.FAILED,
                            summary="Task attempt failed before successful completion.",
                            errors=[error_message],
                            metrics=ExecutionMetrics(attempt=attempt_number),
                        )

                    ended_at = datetime.now(timezone.utc)
                    attempts.append(TaskAttempt(
                        task_id=task.task_id, agent_id=agent_id,
                        attempt_number=attempt_number, status=TaskStatus.FAILED,
                        started_at=attempt_started, ended_at=ended_at,
                        error_message=error_message, produced_paths=produced_paths,
                    ))
                    event(
                        "task_attempt_failed",
                        error_message or "Task attempt failed.",
                        task.task_id,
                        agent_id,
                        {"attempt": attempt_number, "max_retries": task.max_retries},
                    )
                    if attempt_number <= task.max_retries:
                        transition(task.task_id, TaskStatus.RETRYING, "Retry scheduled after failure.")
                        transition(task.task_id, TaskStatus.READY, "Task is ready for another attempt.")
                    else:
                        transition(task.task_id, TaskStatus.FAILED, "Retry limit exhausted.")
                        results[task.task_id] = last_result
                        return last_result

                raise RuntimeError(f"Task {task.task_id} exited retry loop unexpectedly.")

        while True:
            # Block descendants as soon as any prerequisite has permanently failed.
            for task in dag.nodes:
                if states[task.task_id] not in {TaskStatus.PENDING, TaskStatus.READY}:
                    continue
                failed_dependencies = [
                    dependency_id for dependency_id in task.dependencies
                    if states[dependency_id] in {TaskStatus.FAILED, TaskStatus.BLOCKED}
                ]
                if failed_dependencies:
                    transition(
                        task.task_id,
                        TaskStatus.BLOCKED,
                        "Task blocked because a prerequisite did not complete.",
                    )
                    event(
                        "task_blocked",
                        "One or more dependencies failed.",
                        task.task_id,
                        details={"dependencies": failed_dependencies},
                    )

            ready = sorted(
                (
                    task for task in dag.nodes
                    if states[task.task_id] == TaskStatus.PENDING
                    and all(states[dep] == TaskStatus.COMPLETED for dep in task.dependencies)
                ),
                key=lambda item: (-item.priority, item.task_id),
            )
            if ready:
                wave = [task.task_id for task in ready]
                observed_waves.append(wave)
                for task in ready:
                    transition(task.task_id, TaskStatus.READY, "All dependencies completed; task is ready.")
                await asyncio.gather(*(execute_one(task) for task in ready))
                continue

            unfinished = [
                task_id for task_id, status in states.items()
                if status in {TaskStatus.PENDING, TaskStatus.READY, TaskStatus.RUNNING, TaskStatus.RETRYING}
            ]
            if not unfinished:
                break
            raise RuntimeError(
                "Execution deadlock: unfinished tasks have no runnable dependencies: "
                + ", ".join(sorted(unfinished))
            )

        successful = all(status == TaskStatus.COMPLETED for status in states.values())
        ended_at = datetime.now(timezone.utc)
        final_status = RunStatus.COMPLETED if successful else RunStatus.FAILED
        event(
            "run_finished",
            "DAG execution finished." if successful else "DAG execution finished with failed or blocked tasks.",
            details={"successful": successful, "task_states": {
                key: value.value for key, value in states.items()
            }},
        )
        trace = ExecutionTrace(
            run_id=run_id or f"run_{uuid4().hex[:12]}",
            dag_id=dag.dag_id,
            spec_id=dag.spec_id,
            run_status=final_status,
            started_at=started_at,
            ended_at=ended_at,
            execution_waves=observed_waves,
            agent_configurations=configurations,
            attempts=attempts,
            results=results,
            events=events,
        )
        return ExecutionRun(trace=trace, task_states=states, successful=successful)
