"""Execution result, attempt, event, and trace contracts (Component D)."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator, model_validator

from dag_codegen.models._validators import normalize_safe_relative_path, validate_identifier
from dag_codegen.models.agent import AgentConfiguration
from dag_codegen.models.dag import TaskChangeProposal, TaskStatus
from dag_codegen.models.spec import StrictModel


class RunStatus(StrEnum):
    PENDING = "pending"
    PLANNING = "planning"
    EXECUTING = "executing"
    VALIDATING = "validating"
    REPAIRING = "repairing"
    COMPLETED = "completed"
    FAILED = "failed"


class ProducedArtifact(StrictModel):
    """Artifact payload returned by a dynamic agent during task execution."""

    path: str = Field(..., min_length=1)
    content: str = Field(...)
    summary: str = Field(default="")
    mime_type: str = Field(default="text/plain")

    @field_validator("path")
    @classmethod
    def _validate_path(cls, v: str) -> str:
        return normalize_safe_relative_path(v)


class ExecutionMetrics(StrictModel):
    """Operational telemetry for a task attempt."""

    duration_seconds: float = Field(default=0.0, ge=0.0)
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    attempt: int = Field(default=1, ge=1)


class AgentExecutionResult(StrictModel):
    """Structured output contract returned by DynamicAgent execution."""

    task_id: str = Field(..., min_length=1)
    agent_id: str = Field(..., min_length=1)
    status: TaskStatus
    summary: str = Field(..., min_length=1)
    produced_artifacts: list[ProducedArtifact] = Field(default_factory=list)
    structured_output: dict[str, Any] = Field(default_factory=dict)
    task_change_proposals: list[TaskChangeProposal] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    metrics: ExecutionMetrics = Field(default_factory=ExecutionMetrics)
    completed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("task_id", "agent_id")
    @classmethod
    def _validate_ids(cls, v: str) -> str:
        return validate_identifier(v, "id")


class TaskAttempt(StrictModel):
    """Recorded execution attempt for one DAG node."""

    task_id: str = Field(..., min_length=1)
    agent_id: str = Field(..., min_length=1)
    attempt_number: int = Field(..., ge=1)
    status: TaskStatus
    started_at: datetime
    ended_at: datetime
    error_message: str | None = Field(default=None)
    produced_paths: list[str] = Field(default_factory=list)

    @field_validator("task_id", "agent_id")
    @classmethod
    def _validate_ids(cls, v: str) -> str:
        return validate_identifier(v, "id")

    @model_validator(mode="after")
    def _validate_time_order(self) -> TaskAttempt:
        if self.ended_at < self.started_at:
            raise ValueError("ended_at must be greater than or equal to started_at")
        return self

    @field_validator("produced_paths")
    @classmethod
    def _validate_paths(cls, v: list[str]) -> list[str]:
        return [normalize_safe_relative_path(p) for p in v]


class ExecutionEvent(StrictModel):
    """Chronological audit event for the execution trace."""

    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    event_type: str = Field(..., min_length=1)
    task_id: str | None = Field(default=None)
    agent_id: str | None = Field(default=None)
    message: str = Field(..., min_length=1)
    details: dict[str, Any] = Field(default_factory=dict)


class ExecutionTrace(StrictModel):
    """Complete, secret-scrubbed audit trace for an end-to-end generation run."""

    run_id: str = Field(..., min_length=1)
    dag_id: str = Field(..., min_length=1)
    spec_id: str = Field(..., min_length=1)
    run_status: RunStatus = Field(default=RunStatus.EXECUTING)
    started_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    ended_at: datetime | None = Field(default=None)
    execution_waves: list[list[str]] = Field(
        default_factory=list, description="Parallel task waves observed/planned"
    )
    agent_configurations: list[AgentConfiguration] = Field(default_factory=list)
    attempts: list[TaskAttempt] = Field(default_factory=list)
    results: dict[str, AgentExecutionResult] = Field(default_factory=dict)
    events: list[ExecutionEvent] = Field(default_factory=list)
    repair_rounds_used: int = Field(default=0, ge=0)

    @field_validator("run_id", "dag_id", "spec_id")
    @classmethod
    def _validate_ids(cls, v: str) -> str:
        return validate_identifier(v, "id")

    @model_validator(mode="after")
    def _check_result_keys(self) -> ExecutionTrace:
        for result_key, result in self.results.items():
            if result_key != result.task_id:
                raise ValueError(
                    f"ExecutionTrace result key {result_key!r} does not match "
                    f"result.task_id {result.task_id!r}"
                )
        if self.ended_at is not None and self.ended_at < self.started_at:
            raise ValueError("ended_at must be greater than or equal to started_at")
        return self
