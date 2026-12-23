"""Artifact, version, and exclusive file-lease contracts (Component E)."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum

from pydantic import Field, field_validator

from dag_codegen.models._validators import (
    ensure_unique_strings,
    normalize_safe_relative_path,
    validate_identifier,
)
from dag_codegen.models.spec import StrictModel


class ArtifactStatus(StrEnum):
    DRAFT = "draft"
    COMMITTED = "committed"
    SUPERSEDED = "superseded"


class ArtifactVersion(StrictModel):
    """Immutable snapshot metadata for one version of a stored artifact."""

    version: int = Field(..., ge=1)
    author_task_id: str = Field(..., min_length=1)
    sha256: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(..., ge=0)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("author_task_id")
    @classmethod
    def _validate_author(cls, v: str) -> str:
        return validate_identifier(v, "author_task_id")


class ArtifactRecord(StrictModel):
    """Controlled artifact metadata tracked by the ArtifactStore."""

    artifact_id: str = Field(..., min_length=1)
    path: str = Field(..., min_length=1, description="Normalized POSIX relative workspace path")
    owner_task_id: str = Field(..., min_length=1)
    current_version: int = Field(..., ge=1)
    sha256: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(..., ge=0)
    mime_type: str = Field(default="text/plain")
    status: ArtifactStatus = Field(default=ArtifactStatus.COMMITTED)
    versions: list[ArtifactVersion] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("artifact_id", "owner_task_id")
    @classmethod
    def _validate_ids(cls, v: str) -> str:
        return validate_identifier(v, "id")

    @field_validator("path")
    @classmethod
    def _validate_path(cls, v: str) -> str:
        return normalize_safe_relative_path(v)


class FileLease(StrictModel):
    """Exclusive write lease preventing concurrent tasks from modifying the same files."""

    lease_id: str = Field(..., min_length=1)
    task_id: str = Field(..., min_length=1)
    paths: list[str] = Field(..., min_length=1)
    acquired_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    active: bool = Field(default=True)

    @field_validator("lease_id", "task_id")
    @classmethod
    def _validate_ids(cls, v: str) -> str:
        return validate_identifier(v, "id")

    @field_validator("paths")
    @classmethod
    def _validate_paths(cls, v: list[str]) -> list[str]:
        normalized = [normalize_safe_relative_path(p) for p in v]
        return ensure_unique_strings(normalized, "paths")
