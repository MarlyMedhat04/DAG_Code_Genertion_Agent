"""Validation report, DAG validation, and repair proposal contracts (Component F)."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum

from pydantic import Field, field_validator, model_validator

from dag_codegen.models._validators import (
    ensure_unique_strings,
    normalize_safe_relative_path,
    validate_identifier,
)
from dag_codegen.models.dag import DAGNode
from dag_codegen.models.spec import StrictModel


class ValidationSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class ValidationLevel(StrEnum):
    STATIC = "static"
    FUNCTIONAL = "functional"
    VISUAL = "visual"


class DAGValidationReport(StrictModel):
    """Output of NetworkX-backed DAG validation checks."""

    dag_id: str = Field(..., min_length=1)
    valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    topological_order: list[str] = Field(default_factory=list)
    execution_waves: list[list[str]] = Field(default_factory=list)
    terminal_nodes: list[str] = Field(default_factory=list)
    orphan_nodes: list[str] = Field(default_factory=list)
    ownership_conflicts: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Map of normalized file path -> conflicting task_ids",
    )

    @field_validator("dag_id")
    @classmethod
    def _validate_dag_id(cls, v: str) -> str:
        return validate_identifier(v, "dag_id")

    @model_validator(mode="after")
    def _check_consistency(self) -> DAGValidationReport:
        if self.valid and (self.errors or self.ownership_conflicts):
            raise ValueError("DAGValidationReport cannot be valid=True when errors exist")
        return self


class ValidationIssue(StrictModel):
    """Individual issue detected during L1/L2/L3 application validation."""

    issue_id: str = Field(..., min_length=1)
    level: ValidationLevel
    severity: ValidationSeverity
    rule_id: str = Field(..., min_length=1)
    message: str = Field(..., min_length=1)
    artifact_path: str | None = Field(default=None)
    line: int | None = Field(default=None, ge=1)
    column: int | None = Field(default=None, ge=1)
    route: str | None = Field(default=None)
    evidence: str | None = Field(default=None)

    @field_validator("issue_id")
    @classmethod
    def _validate_issue_id(cls, v: str) -> str:
        return validate_identifier(v, "issue_id")

    @field_validator("artifact_path")
    @classmethod
    def _validate_artifact_path(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return normalize_safe_relative_path(v)


class ValidationLevelResult(StrictModel):
    """Result for one validation tier (static, functional, or visual).

    Prevents fabricated results: `passed=True` is forbidden when `executed=False`
    or when ERROR/CRITICAL issues are present.
    """

    level: ValidationLevel
    executed: bool
    passed: bool
    required: bool = Field(default=True)
    summary: str = Field(..., min_length=1)
    issues: list[ValidationIssue] = Field(default_factory=list)
    screenshot_paths: list[str] = Field(default_factory=list)
    duration_seconds: float = Field(default=0.0, ge=0.0)
    skip_reason: str | None = Field(default=None)

    @field_validator("screenshot_paths")
    @classmethod
    def _validate_screenshot_paths(cls, values: list[str]) -> list[str]:
        return [normalize_safe_relative_path(path) for path in values]

    @model_validator(mode="after")
    def _prevent_fabricated_pass(self) -> ValidationLevelResult:
        if not self.executed and self.passed:
            raise ValueError(
                f"Validation level {self.level.value!r} cannot report passed=True when executed=False"
            )
        if not self.executed and not (self.skip_reason and self.skip_reason.strip()):
            raise ValueError("A non-executed validation level must provide a skip_reason")
        if self.executed and self.skip_reason is not None:
            raise ValueError("An executed validation level must not provide a skip_reason")
        blocking = [
            i
            for i in self.issues
            if i.severity in (ValidationSeverity.ERROR, ValidationSeverity.CRITICAL)
        ]
        if self.passed and blocking:
            raise ValueError(
                f"Validation level {self.level.value!r} cannot report passed=True with "
                f"{len(blocking)} error/critical issue(s)"
            )
        return self


class ValidationReport(StrictModel):
    """Aggregated validation report across static, functional, and visual levels."""

    run_id: str = Field(..., min_length=1)
    overall_passed: bool
    levels: list[ValidationLevelResult] = Field(..., min_length=1)
    repair_round: int = Field(default=0, ge=0)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("run_id")
    @classmethod
    def _validate_run_id(cls, v: str) -> str:
        return validate_identifier(v, "run_id")

    @model_validator(mode="after")
    def _check_overall_passed(self) -> ValidationReport:
        level_names = [lvl.level for lvl in self.levels]
        if len(level_names) != len(set(level_names)):
            raise ValueError("ValidationReport must contain at most one result per validation level")
        required_levels = [lvl for lvl in self.levels if lvl.required]
        if self.overall_passed:
            if not any(lvl.executed for lvl in self.levels):
                raise ValueError("overall_passed cannot be True when no validation level executed")
            for lvl in required_levels:
                if not lvl.executed or not lvl.passed:
                    raise ValueError(
                        f"overall_passed cannot be True while required level "
                        f"{lvl.level.value!r} has executed={lvl.executed}, passed={lvl.passed}"
                    )
        return self

    def blocking_issues(self) -> list[ValidationIssue]:
        out: list[ValidationIssue] = []
        for lvl in self.levels:
            for issue in lvl.issues:
                if issue.severity in (ValidationSeverity.ERROR, ValidationSeverity.CRITICAL):
                    out.append(issue)
        return out


class RepairProposal(StrictModel):
    """Targeted repair proposal derived from ValidationReport failures."""

    proposal_id: str = Field(..., min_length=1)
    target_issue_ids: list[str] = Field(..., min_length=1)
    affected_paths: list[str] = Field(..., min_length=1)
    diagnosis: str = Field(..., min_length=5)
    proposed_nodes: list[DAGNode] = Field(..., min_length=1)
    repair_round: int = Field(..., ge=1)
    approved: bool | None = Field(default=None)
    rejection_reason: str | None = Field(default=None)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("proposal_id")
    @classmethod
    def _validate_proposal_id(cls, v: str) -> str:
        return validate_identifier(v, "proposal_id")

    @field_validator("target_issue_ids")
    @classmethod
    def _validate_issue_ids(cls, v: list[str]) -> list[str]:
        cleaned = ensure_unique_strings(v, "target_issue_ids")
        return [validate_identifier(i, "issue_id") for i in cleaned]

    @field_validator("affected_paths")
    @classmethod
    def _validate_paths(cls, v: list[str]) -> list[str]:
        normalized = [normalize_safe_relative_path(p) for p in v]
        return ensure_unique_strings(normalized, "affected_paths")
