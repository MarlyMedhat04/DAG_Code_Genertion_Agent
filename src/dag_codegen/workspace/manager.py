"""Filesystem workspace management with path traversal and symlink protection."""

from __future__ import annotations

from pathlib import Path

from dag_codegen.models import normalize_safe_relative_path
from dag_codegen.models._validators import validate_identifier


class WorkspaceManager:
    """Create and resolve isolated project directories under one trusted root."""

    INTERNAL_DIRECTORY = ".dag_codegen"

    def __init__(self, root_directory: str | Path) -> None:
        self.root_directory = Path(root_directory).expanduser().resolve()
        self.root_directory.mkdir(parents=True, exist_ok=True)

    def create_workspace(self, project_id: str) -> Path:
        """Create (or reuse) a project workspace using a validated project identifier."""
        safe_id = validate_identifier(project_id, "project_id")
        workspace = self.root_directory / safe_id
        workspace.mkdir(parents=True, exist_ok=True)
        resolved = workspace.resolve()
        if not resolved.is_relative_to(self.root_directory):
            raise ValueError("Project workspace resolves outside the configured root.")
        (resolved / self.INTERNAL_DIRECTORY).mkdir(exist_ok=True)
        return resolved

    def resolve_path(
        self,
        project_id: str,
        relative_path: str,
        *,
        create_parent: bool = False,
    ) -> Path:
        """Resolve a logical artifact path and reject traversal or symlink escapes."""
        workspace = self.create_workspace(project_id)
        normalized = normalize_safe_relative_path(relative_path)
        if normalized == self.INTERNAL_DIRECTORY or normalized.startswith(
            self.INTERNAL_DIRECTORY + "/"
        ):
            raise ValueError("Artifact paths may not target the reserved internal directory.")
        candidate = workspace.joinpath(*normalized.split("/"))
        resolved = candidate.resolve()
        if not resolved.is_relative_to(workspace):
            raise ValueError("Artifact path resolves outside the project workspace.")
        if create_parent:
            resolved.parent.mkdir(parents=True, exist_ok=True)
            # Re-resolve after mkdir to catch a symlink introduced in a parent.
            resolved = candidate.resolve()
            if not resolved.is_relative_to(workspace):
                raise ValueError("Artifact parent resolves outside the project workspace.")
        return resolved
