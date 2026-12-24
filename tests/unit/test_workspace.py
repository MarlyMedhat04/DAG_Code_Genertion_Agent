"""Tests for isolated workspaces and ownership-aware artifact storage."""

from __future__ import annotations

import json

import pytest

from dag_codegen.models import AgentExecutionResult, DAGNode, ProducedArtifact, TaskStatus
from dag_codegen.workspace import ArtifactConflictError, ArtifactStore, WorkspaceManager


def _task(task_id: str, path: str = "src/app/page.tsx") -> DAGNode:
    return DAGNode(
        task_id=task_id,
        description="Generate one file",
        objective="Write the requested source file",
        required_capabilities=["generic_task_execution"],
        expected_outputs=[path],
        owned_paths=[path],
        acceptance_criteria=["File exists"],
    )


def _result(task: DAGNode, content: str) -> AgentExecutionResult:
    return AgentExecutionResult(
        task_id=task.task_id,
        agent_id="agent_test",
        status=TaskStatus.COMPLETED,
        summary="Generated source",
        produced_artifacts=[
            ProducedArtifact(path=path, content=content, mime_type="text/typescript")
            for path in task.expected_outputs
        ],
    )


def test_workspace_is_isolated_per_project(tmp_path) -> None:
    manager = WorkspaceManager(tmp_path)
    first = manager.create_workspace("project_one")
    second = manager.create_workspace("project_two")
    assert first != second
    assert first.is_dir() and second.is_dir()


@pytest.mark.parametrize("path", ["../outside.txt", "/etc/passwd", "C:\\Windows\\x"])
def test_workspace_rejects_unsafe_paths(tmp_path, path: str) -> None:
    manager = WorkspaceManager(tmp_path)
    with pytest.raises(ValueError):
        manager.resolve_path("project_one", path)


def test_workspace_rejects_symlink_escape(tmp_path) -> None:
    manager = WorkspaceManager(tmp_path / "workspaces")
    workspace = manager.create_workspace("project_one")
    outside = tmp_path / "outside"
    outside.mkdir()
    (workspace / "escape").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="outside"):
        manager.resolve_path("project_one", "escape/secret.txt", create_parent=True)


def test_artifact_commit_records_versions_and_persists_metadata(tmp_path) -> None:
    manager = WorkspaceManager(tmp_path)
    store = ArtifactStore(manager, "project_one")
    task = _task("task_page")
    first = store.commit_task_result(task, _result(task, "export default 1;"))
    assert first[0].current_version == 1
    assert store.read_text(task.expected_outputs[0]) == "export default 1;"
    second = store.commit_task_result(task, _result(task, "export default 2;"))
    assert second[0].current_version == 2
    assert len(second[0].versions) == 2
    assert len(list((store.workspace / ".dag_codegen" / "versions").iterdir())) == 2

    reloaded = ArtifactStore(manager, "project_one")
    assert reloaded.get(task.expected_outputs[0]).current_version == 2
    assert json.loads((store.workspace / ".dag_codegen" / "artifacts.json").read_text())


def test_artifact_store_rejects_cross_task_overwrite(tmp_path) -> None:
    store = ArtifactStore(WorkspaceManager(tmp_path), "project_one")
    first_task = _task("task_first")
    store.commit_task_result(first_task, _result(first_task, "owned"))
    second_task = _task("task_second")
    with pytest.raises(ArtifactConflictError, match="owned by task"):
        store.commit_task_result(second_task, _result(second_task, "overwrite"))


def test_artifact_store_rejects_undeclared_and_missing_outputs(tmp_path) -> None:
    store = ArtifactStore(WorkspaceManager(tmp_path), "project_one")
    task = _task("task_page")
    unauthorized = AgentExecutionResult(
        task_id=task.task_id, agent_id="agent_test", status=TaskStatus.COMPLETED,
        summary="bad", produced_artifacts=[
            ProducedArtifact(path="src/other.tsx", content="bad")
        ],
    )
    with pytest.raises(ArtifactConflictError, match="does not own"):
        store.commit_task_result(task, unauthorized)
    missing = AgentExecutionResult(
        task_id=task.task_id, agent_id="agent_test", status=TaskStatus.COMPLETED,
        summary="missing",
    )
    with pytest.raises(ValueError, match="omitted expected"):
        store.commit_task_result(task, missing)


def test_leases_prevent_concurrent_conflicting_writes(tmp_path) -> None:
    store = ArtifactStore(WorkspaceManager(tmp_path), "project_one")
    lease = store.acquire_lease("task_first", ["src/app/page.tsx"])
    with pytest.raises(ArtifactConflictError, match="already leased"):
        store.acquire_lease("task_second", ["src/app/page.tsx"])
    store.release_lease(lease.lease_id)
    second = store.acquire_lease("task_second", ["src/app/page.tsx"])
    assert second.active


def test_committed_artifact_cannot_be_written_while_other_task_holds_lease(tmp_path) -> None:
    store = ArtifactStore(WorkspaceManager(tmp_path), "project_one")
    task = _task("task_page")
    lease = store.acquire_lease("task_other", task.expected_outputs)
    with pytest.raises(ArtifactConflictError, match="leased by another task"):
        store.commit_task_result(task, _result(task, "no"))
    store.release_lease(lease.lease_id)
