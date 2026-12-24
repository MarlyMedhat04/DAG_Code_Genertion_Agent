"""DAG, node, task status, and task-change proposal contracts (Component B)."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator, model_validator

from dag_codegen.models._validators import (
    ensure_unique_strings,
    normalize_safe_relative_path,
    validate_identifier,
)
from dag_codegen.models.spec import StrictModel


class TaskStatus(StrEnum):
    """Explicit lifecycle states for a DAG task node."""

    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    RETRYING = "retrying"
    BLOCKED = "blocked"


ALLOWED_STATUS_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.PENDING: frozenset({TaskStatus.READY, TaskStatus.BLOCKED}),
    TaskStatus.READY: frozenset({TaskStatus.RUNNING, TaskStatus.BLOCKED}),
    TaskStatus.RUNNING: frozenset(
        {TaskStatus.COMPLETED, TaskStatus.RETRYING, TaskStatus.FAILED}
    ),
    TaskStatus.RETRYING: frozenset({TaskStatus.READY, TaskStatus.FAILED}),
    TaskStatus.COMPLETED: frozenset(),
    TaskStatus.FAILED: frozenset(),
    TaskStatus.BLOCKED: frozenset(),
}

TERMINAL_TASK_STATUSES: frozenset[TaskStatus] = frozenset(
    {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.BLOCKED}
)


class TaskOrigin(StrEnum):
    """Records how a DAG node entered the graph."""

    PLANNER = "planner"
    REPAIR = "repair"
    APPROVED_PROPOSAL = "approved_proposal"


class DAGNode(StrictModel):
    """Single executable task node in a dynamically generated TaskDAG."""

    task_id: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    objective: str = Field(..., min_length=1)
    dependencies: list[str] = Field(default_factory=list)
    required_capabilities: list[str] = Field(..., min_length=1)
    required_tools: list[str] = Field(default_factory=list)
    input_artifacts: list[str] = Field(default_factory=list)
    expected_outputs: list[str] = Field(..., min_length=1)
    acceptance_criteria: list[str] = Field(..., min_length=1)
    status: TaskStatus = Field(default=TaskStatus.PENDING)
    priority: int = Field(default=1, ge=1, le=100)

    # Governance metadata for safe parallel execution & dynamic repairs
    owned_paths: list[str] = Field(
        default_factory=list,
        description="Relative workspace file paths this task is exclusively authorized to write",
    )
    max_retries: int = Field(default=2, ge=0, le=5)
    origin: TaskOrigin = Field(default=TaskOrigin.PLANNER)
    repair_target_issue_ids: list[str] = Field(default_factory=list)
    is_terminal: bool = Field(
        default=False,
        description="True for sink nodes representing final objective integration/output",
    )

    @field_validator("task_id")
    @classmethod
    def _validate_task_id(cls, v: str) -> str:
        return validate_identifier(v, "task_id")

    @field_validator("dependencies")
    @classmethod
    def _validate_deps(cls, v: list[str]) -> list[str]:
        cleaned = ensure_unique_strings(v, "dependencies")
        return [validate_identifier(dep, "dependency") for dep in cleaned]

    @field_validator("required_capabilities")
    @classmethod
    def _validate_caps(cls, v: list[str]) -> list[str]:
        return ensure_unique_strings(v, "required_capabilities")

    @field_validator("required_tools")
    @classmethod
    def _validate_tools(cls, v: list[str]) -> list[str]:
        return ensure_unique_strings(v, "required_tools")

    @field_validator("input_artifacts", "expected_outputs", "owned_paths")
    @classmethod
    def _validate_paths(cls, v: list[str]) -> list[str]:
        normalized = [normalize_safe_relative_path(p) for p in v]
        return ensure_unique_strings(normalized, "paths")

    @model_validator(mode="after")
    def _check_self_dependency(self) -> DAGNode:
        if self.task_id in self.dependencies:
            raise ValueError(f"Task {self.task_id!r} cannot depend on itself")
        return self


class TaskDAG(StrictModel):
    """Executable Directed Acyclic Graph generated from a ProjectSpecification."""

    dag_id: str = Field(..., min_length=1)
    spec_id: str = Field(..., min_length=1)
    nodes: list[DAGNode] = Field(..., min_length=1)
    revision: int = Field(default=1, ge=1)
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("dag_id", "spec_id")
    @classmethod
    def _validate_ids(cls, v: str) -> str:
        return validate_identifier(v, "id")

    @model_validator(mode="after")
    def _check_graph_integrity(self) -> TaskDAG:
        """Reject duplicate IDs, dangling dependencies, and cycles at the contract boundary."""
        task_ids = [node.task_id for node in self.nodes]
        ensure_unique_strings(task_ids, "nodes.task_id")
        known_ids = set(task_ids)

        for node in self.nodes:
            missing = sorted(set(node.dependencies) - known_ids)
            if missing:
                raise ValueError(
                    f"Task {node.task_id!r} references unknown dependencies: {missing}"
                )

        # Dependencies point from prerequisite -> dependent for cycle detection.
        dependency_map = {node.task_id: node.dependencies for node in self.nodes}
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(task_id: str) -> None:
            if task_id in visiting:
                raise ValueError(f"TaskDAG contains a dependency cycle involving {task_id!r}")
            if task_id in visited:
                return
            visiting.add(task_id)
            for dependency_id in dependency_map[task_id]:
                visit(dependency_id)
            visiting.remove(task_id)
            visited.add(task_id)

        for task_id in task_ids:
            visit(task_id)
        return self

    def get_node(self, task_id: str) -> DAGNode:
        """Return a node by task_id or raise KeyError."""
        for node in self.nodes:
            if node.task_id == task_id:
                return node
        raise KeyError(f"Task {task_id!r} not found in DAG {self.dag_id!r}")

    def node_map(self) -> dict[str, DAGNode]:
        return {node.task_id: node for node in self.nodes}


class TaskChangeProposal(StrictModel):
    """Structured proposal emitted by an executing agent when new work is discovered.

    Agents never mutate the DAG directly; proposals must pass the Planning DAG Mutation Gate.
    """

    proposal_id: str = Field(..., min_length=1)
    source_task_id: str = Field(..., min_length=1)
    reason: str = Field(..., min_length=5)
    proposed_nodes: list[DAGNode] = Field(..., min_length=1)
    additional_edges: list[tuple[str, str]] = Field(
        default_factory=list,
        description="Optional (prerequisite_task_id, dependent_task_id) edges to add",
    )
    affected_paths: list[str] = Field(default_factory=list)
    approved: bool | None = Field(default=None)
    rejection_reason: str | None = Field(default=None)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("proposal_id", "source_task_id")
    @classmethod
    def _validate_ids(cls, v: str) -> str:
        return validate_identifier(v, "id")

    @field_validator("affected_paths")
    @classmethod
    def _validate_affected_paths(cls, v: list[str]) -> list[str]:
        normalized = [normalize_safe_relative_path(p) for p in v]
        return ensure_unique_strings(normalized, "affected_paths")
