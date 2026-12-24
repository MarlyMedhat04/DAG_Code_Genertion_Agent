"""Task-scoped filesystem tools backed by isolated project workspaces."""

from __future__ import annotations

from pathlib import Path
import shutil
from typing import Any

from dag_codegen.agents.registry import RegisteredTool
from dag_codegen.models import DAGNode, ProducedArtifact, ToolDef, normalize_safe_relative_path
from dag_codegen.workspace.manager import WorkspaceManager
from dag_codegen.workspace.store import ArtifactStore


class WorkspaceToolExecutor:
    """Expose bounded read/write/list tools for one task, never arbitrary filesystem access.

    Writes are staged under the reserved internal directory and become visible in the
    project tree only after the execution engine commits the successful task result.
    """

    def __init__(
        self,
        manager: WorkspaceManager,
        store: ArtifactStore,
        task: DAGNode,
        dependency_artifacts: dict[str, str],
    ) -> None:
        self._manager = manager
        self._store = store
        self._task = task
        self._workspace = manager.create_workspace(store.project_id)
        self._allowed_writes = set(task.owned_paths or task.expected_outputs)
        self._dependency_artifacts = {
            normalize_safe_relative_path(path): content
            for path, content in dependency_artifacts.items()
        }
        self._staging = (
            self._workspace / WorkspaceManager.INTERNAL_DIRECTORY / "staging" / task.task_id
        ).resolve()
        if not self._staging.is_relative_to(self._workspace):
            raise ValueError("Task staging directory escaped the project workspace.")
        # A retry gets a fresh staging area; never let a failed attempt leak stale output.
        if self._staging.exists():
            shutil.rmtree(self._staging)
        self._staging.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def definitions() -> list[ToolDef]:
        """Return the three generic workspace tools available to a task."""
        return [
            ToolDef(
                tool_name="read_workspace_file",
                description="Read a declared input/dependency file or a file staged by this task.",
                parameters_schema={
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                    "additionalProperties": False,
                },
            ),
            ToolDef(
                tool_name="write_workspace_file",
                description="Stage a complete text file at a path owned by this task.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                    "additionalProperties": False,
                },
                mutates_workspace=True,
                requires_file_lease=True,
            ),
            ToolDef(
                tool_name="list_workspace_files",
                description="List the input/dependency files and files staged by this task.",
                parameters_schema={
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            ),
        ]

    def registered_tools(self) -> list[RegisteredTool]:
        """Return metadata paired with the scoped handlers for this task."""
        definitions = {item.tool_name: item for item in self.definitions()}
        return [
            RegisteredTool(definitions["read_workspace_file"], self.read_file),
            RegisteredTool(definitions["write_workspace_file"], self.write_file),
            RegisteredTool(definitions["list_workspace_files"], self.list_files),
        ]

    def _staged_path(self, relative_path: str) -> Path:
        normalized = normalize_safe_relative_path(relative_path)
        destination = self._staging.joinpath(*normalized.split("/"))
        resolved = destination.resolve()
        if not resolved.is_relative_to(self._staging):
            raise ValueError("Staged file path escapes the task staging directory.")
        return resolved

    def read_file(self, path: str) -> str:
        """Read only task inputs, successful dependency artifacts, or this task's staging."""
        normalized = normalize_safe_relative_path(path)
        staged = self._staged_path(normalized)
        if staged.is_file():
            return staged.read_text(encoding="utf-8")
        if normalized in self._dependency_artifacts:
            return self._dependency_artifacts[normalized]
        if normalized in self._task.input_artifacts:
            return self._store.read_text(normalized)
        raise PermissionError(f"Task {self._task.task_id!r} cannot read undeclared file {normalized!r}.")

    def write_file(self, path: str, content: str) -> dict[str, Any]:
        """Stage a text artifact only when its path is owned by the current task."""
        normalized = normalize_safe_relative_path(path)
        if normalized not in self._allowed_writes:
            raise PermissionError(
                f"Task {self._task.task_id!r} does not own write path {normalized!r}."
            )
        # Resolve against the real workspace too, so existing symlinks cannot be bypassed.
        self._manager.resolve_path(self._store.project_id, normalized, create_parent=True)
        destination = self._staged_path(normalized)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content, encoding="utf-8")
        return {"path": normalized, "bytes_written": len(content.encode("utf-8")), "staged": True}

    def list_files(self) -> list[str]:
        """List only declared inputs, dependency artifacts, and this task's staged outputs."""
        accessible = set(self._dependency_artifacts) | set(self._task.input_artifacts)
        if self._staging.exists():
            accessible.update(
                path.relative_to(self._staging).as_posix()
                for path in self._staging.rglob("*")
                if path.is_file()
            )
        return sorted(accessible)

    def collect_expected_artifacts(self) -> list[ProducedArtifact]:
        """Convert staged expected outputs into normal structured artifact payloads."""
        artifacts: list[ProducedArtifact] = []
        for relative_path in self._task.expected_outputs:
            staged = self._staged_path(relative_path)
            if staged.is_file():
                artifacts.append(
                    ProducedArtifact(
                        path=relative_path,
                        content=staged.read_text(encoding="utf-8"),
                        mime_type="text/plain",
                    )
                )
        return artifacts
