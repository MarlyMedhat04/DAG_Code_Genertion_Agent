"""Ownership-aware artifact storage with version snapshots and write leases."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from uuid import uuid4

from dag_codegen.models import (
    AgentExecutionResult,
    ArtifactRecord,
    ArtifactStatus,
    ArtifactVersion,
    DAGNode,
    FileLease,
    TaskStatus,
)
from dag_codegen.workspace.manager import WorkspaceManager


class ArtifactConflictError(RuntimeError):
    """Raised when a task attempts an unauthorized or conflicting artifact write."""


class ArtifactStore:
    """Persist task outputs while enforcing exclusive path ownership.

    Metadata and immutable content snapshots are kept under the reserved
    `.dag_codegen/` directory. The visible project tree contains only generated files.
    """

    def __init__(self, workspace_manager: WorkspaceManager, project_id: str) -> None:
        self._manager = workspace_manager
        self.project_id = project_id
        self.workspace = workspace_manager.create_workspace(project_id)
        self._metadata_path = self.workspace / WorkspaceManager.INTERNAL_DIRECTORY / "artifacts.json"
        self._snapshot_dir = self.workspace / WorkspaceManager.INTERNAL_DIRECTORY / "versions"
        self._snapshot_dir.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self._leases: dict[str, FileLease] = {}
        self._records = self._load_records()

    def _load_records(self) -> dict[str, ArtifactRecord]:
        if not self._metadata_path.exists():
            return {}
        raw = json.loads(self._metadata_path.read_text(encoding="utf-8"))
        records = [ArtifactRecord.model_validate(item) for item in raw]
        return {record.path: record for record in records}

    def _persist_metadata(self) -> None:
        payload = [record.model_dump(mode="json") for record in sorted(
            self._records.values(), key=lambda item: item.path
        )]
        self._atomic_write(
            self._metadata_path,
            json.dumps(payload, indent=2, sort_keys=True).encode("utf-8"),
        )

    @staticmethod
    def _atomic_write(destination: Path, content: bytes) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(
            prefix=".dag_codegen-", suffix=".tmp", dir=destination.parent
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, destination)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise

    def acquire_lease(self, task_id: str, paths: list[str]) -> FileLease:
        """Acquire an exclusive lease for a set of normalized paths."""
        normalized = sorted({self._manager.resolve_path(self.project_id, p).relative_to(
            self.workspace
        ).as_posix() for p in paths})
        if not normalized:
            raise ValueError("At least one path is required for a file lease.")
        with self._lock:
            conflicts = [
                path for lease in self._leases.values() if lease.active
                for path in normalized if path in lease.paths
            ]
            if conflicts:
                raise ArtifactConflictError(
                    f"Artifact paths are already leased: {sorted(set(conflicts))}"
                )
            lease = FileLease(
                lease_id=f"lease_{uuid4().hex[:12]}",
                task_id=task_id,
                paths=normalized,
            )
            self._leases[lease.lease_id] = lease
            return lease

    def release_lease(self, lease_id: str) -> None:
        """Release a lease; unknown or already released leases are rejected."""
        with self._lock:
            lease = self._leases.get(lease_id)
            if lease is None or not lease.active:
                raise KeyError(f"Active file lease {lease_id!r} was not found.")
            self._leases[lease_id] = lease.model_copy(update={"active": False})

    def commit_task_result(
        self,
        task: DAGNode,
        result: AgentExecutionResult,
    ) -> list[ArtifactRecord]:
        """Validate and persist a successful task result under its declared ownership."""
        if result.task_id != task.task_id:
            raise ValueError("Agent result task_id does not match the DAG task.")
        if result.status != TaskStatus.COMPLETED:
            raise ValueError("Only successfully completed task results can be committed.")
        allowed = set(task.owned_paths or task.expected_outputs)
        supplied = [artifact.path for artifact in result.produced_artifacts]
        if len(supplied) != len(set(supplied)):
            raise ArtifactConflictError("A task returned duplicate artifact paths.")
        unauthorized = sorted(set(supplied) - allowed)
        if unauthorized:
            raise ArtifactConflictError(
                f"Task {task.task_id!r} does not own artifact paths: {unauthorized}"
            )
        missing = sorted(set(task.expected_outputs) - set(supplied))
        if missing:
            raise ValueError(f"Task result omitted expected artifacts: {missing}")

        with self._lock:
            for path in supplied:
                existing = self._records.get(path)
                if existing and existing.owner_task_id != task.task_id:
                    raise ArtifactConflictError(
                        f"Path {path!r} is owned by task {existing.owner_task_id!r}, "
                        f"not {task.task_id!r}."
                    )
                active_other = [
                    lease.task_id for lease in self._leases.values()
                    if lease.active and path in lease.paths and lease.task_id != task.task_id
                ]
                if active_other:
                    raise ArtifactConflictError(
                        f"Path {path!r} is leased by another task: {active_other}."
                    )

            new_records: list[ArtifactRecord] = []
            for artifact in result.produced_artifacts:
                destination = self._manager.resolve_path(
                    self.project_id, artifact.path, create_parent=True
                )
                content = artifact.content.encode("utf-8")
                digest = hashlib.sha256(content).hexdigest()
                previous = self._records.get(artifact.path)
                version_number = previous.current_version + 1 if previous else 1
                version = ArtifactVersion(
                    version=version_number,
                    author_task_id=task.task_id,
                    sha256=digest,
                    size_bytes=len(content),
                )
                snapshot = self._snapshot_dir / digest
                if not snapshot.exists():
                    self._atomic_write(snapshot, content)
                self._atomic_write(destination, content)
                record = ArtifactRecord(
                    artifact_id=f"artifact_{hashlib.sha256(artifact.path.encode()).hexdigest()[:12]}",
                    path=artifact.path,
                    owner_task_id=task.task_id,
                    current_version=version_number,
                    sha256=digest,
                    size_bytes=len(content),
                    mime_type=artifact.mime_type,
                    status=ArtifactStatus.COMMITTED,
                    versions=[*(previous.versions if previous else []), version],
                    updated_at=datetime.now(timezone.utc),
                )
                self._records[artifact.path] = record
                new_records.append(record)
            self._persist_metadata()
            return new_records

    def get(self, relative_path: str) -> ArtifactRecord:
        """Return metadata for one known artifact."""
        normalized = self._manager.resolve_path(self.project_id, relative_path).relative_to(
            self.workspace
        ).as_posix()
        with self._lock:
            try:
                return self._records[normalized]
            except KeyError as exc:
                raise KeyError(f"Artifact {normalized!r} is not registered.") from exc

    def read_text(self, relative_path: str) -> str:
        """Read a committed artifact after resolving it inside the workspace."""
        path = self._manager.resolve_path(self.project_id, relative_path)
        if not path.is_file():
            raise FileNotFoundError(relative_path)
        return path.read_text(encoding="utf-8")

    def list_artifacts(self) -> list[ArtifactRecord]:
        """Return a stable path-sorted snapshot of artifact metadata."""
        with self._lock:
            return sorted(self._records.values(), key=lambda item: item.path)
