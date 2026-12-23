"""Capability, tool, policy, and runtime dynamic agent contracts (Component C)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import Field, field_validator

from dag_codegen.models._validators import (
    ensure_unique_strings,
    normalize_safe_relative_path,
    validate_identifier,
)
from dag_codegen.models.spec import StrictModel


class CapabilityDef(StrictModel):
    """Reusable atomic capability fragment (never a hardcoded agent role)."""

    capability_id: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    prompt_fragment: str = Field(..., min_length=1)
    verification_hints: list[str] = Field(default_factory=list)
    default_tools: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)

    @field_validator("capability_id")
    @classmethod
    def _validate_id(cls, v: str) -> str:
        return validate_identifier(v, "capability_id")


class ToolDef(StrictModel):
    """Metadata describing an atomic sandboxed tool exposed to dynamic agents."""

    tool_name: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    parameters_schema: dict[str, Any] = Field(default_factory=dict)
    mutates_workspace: bool = Field(default=False)
    requires_file_lease: bool = Field(default=False)

    @field_validator("tool_name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        return validate_identifier(v, "tool_name")


class ExecutionPolicy(StrictModel):
    """Bounded runtime execution limits for a dynamically constructed agent."""

    max_tool_calls: int = Field(default=12, ge=1, le=50)
    max_tokens: int = Field(default=8000, ge=256, le=64000)
    timeout_seconds: float = Field(default=120.0, gt=0.0, le=600.0)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    allow_dag_proposals: bool = Field(default=True)


class AgentConfiguration(StrictModel):
    """Runtime configuration synthesized by DynamicAgentFactory for a single DAG node.

    Replaces predefined agent role classes with inspectable, task-specific configuration.
    """

    agent_id: str = Field(..., min_length=1)
    task_id: str = Field(..., min_length=1)
    synthesized_prompt: str = Field(..., min_length=20)
    selected_capabilities: list[str] = Field(..., min_length=1)
    selected_tools: list[str] = Field(default_factory=list)
    context_summary: dict[str, Any] = Field(default_factory=dict)
    dependency_artifact_refs: list[str] = Field(default_factory=list)
    allowed_write_paths: list[str] = Field(default_factory=list)
    output_schema_name: str = Field(default="AgentExecutionResult", min_length=1)
    constraints: list[str] = Field(default_factory=list)
    execution_policy: ExecutionPolicy = Field(default_factory=ExecutionPolicy)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("agent_id", "task_id")
    @classmethod
    def _validate_ids(cls, v: str) -> str:
        return validate_identifier(v, "id")

    @field_validator("selected_capabilities")
    @classmethod
    def _validate_caps(cls, v: list[str]) -> list[str]:
        return ensure_unique_strings(v, "selected_capabilities")

    @field_validator("selected_tools")
    @classmethod
    def _validate_tools(cls, v: list[str]) -> list[str]:
        return ensure_unique_strings(v, "selected_tools")

    @field_validator("allowed_write_paths", "dependency_artifact_refs")
    @classmethod
    def _validate_paths(cls, v: list[str]) -> list[str]:
        normalized = [normalize_safe_relative_path(p) for p in v]
        return ensure_unique_strings(normalized, "paths")
