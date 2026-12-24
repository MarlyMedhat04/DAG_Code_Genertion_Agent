"""Unit tests verifying Pydantic data contracts and invariants (Phase 2)."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from dag_codegen.config import Settings
from dag_codegen.models import (
    ALLOWED_STATUS_TRANSITIONS,
    TERMINAL_TASK_STATUSES,
    AgentConfiguration,
    AgentExecutionResult,
    ArtifactRecord,
    ArtifactStatus,
    ArtifactVersion,
    CapabilityDef,
    DAGNode,
    DAGValidationReport,
    ExecutionMetrics,
    ExecutionPolicy,
    ExecutionTrace,
    FileLease,
    PageSpec,
    ProducedArtifact,
    ProjectRequest,
    ProjectSpecification,
    RepairProposal,
    RunStatus,
    TaskAttempt,
    TaskChangeProposal,
    TaskDAG,
    TaskOrigin,
    TaskStatus,
    ToolDef,
    ValidationIssue,
    ValidationLevel,
    ValidationLevelResult,
    ValidationReport,
    ValidationSeverity,
    normalize_safe_relative_path,
)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Path & Settings Validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("src/app/page.tsx", "src/app/page.tsx"),
        ("src\\components\\Navbar.tsx", "src/components/Navbar.tsx"),
        ("./src/lib/utils.ts", "src/lib/utils.ts"),
        ("package.json", "package.json"),
    ],
)
def test_normalize_safe_relative_path_valid(raw: str, expected: str) -> None:
    assert normalize_safe_relative_path(raw) == expected


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "   ",
        ".",
        "/etc/passwd",
        "\\windows\\system32",
        "C:/Users/secret.txt",
        "C:\\Users\\secret.txt",
        "\\\\server\\share\\file.ts",
        "../outside.ts",
        "src/../../secret.ts",
        "src/app\x00/page.tsx",
    ],
)
def test_normalize_safe_relative_path_rejects_unsafe(bad_path: str) -> None:
    with pytest.raises(ValueError):
        normalize_safe_relative_path(bad_path)


def test_settings_defaults_no_hardcoded_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    settings = Settings(_env_file=None)
    assert settings.has_openai_key is False
    assert settings.max_concurrency >= 1
    assert settings.max_repair_rounds >= 0


# ---------------------------------------------------------------------------
# ProjectRequest & ProjectSpecification
# ---------------------------------------------------------------------------


def test_project_request_valid_and_invalid_url() -> None:
    req = ProjectRequest(
        user_prompt="Build an educational portal inspired by NTI with login and sign-up.",
        reference_url="https://example.edu/nti",
    )
    assert req.reference_url == "https://example.edu/nti"

    with pytest.raises(ValidationError):
        ProjectRequest(
            user_prompt="Build a simple site.",
            reference_url="ftp://example.edu",
        )

    with pytest.raises(ValidationError):
        ProjectRequest(user_prompt="Too short")


def test_project_spec_round_trip(sample_spec: ProjectSpecification) -> None:
    payload = sample_spec.model_dump_json()
    restored = ProjectSpecification.model_validate_json(payload)
    assert restored.spec_id == sample_spec.spec_id
    assert len(restored.pages) == 3
    assert restored.features[0].is_simulated is True


def test_project_spec_rejects_duplicate_routes_and_extra_fields(
    sample_spec: ProjectSpecification,
) -> None:
    data = sample_spec.model_dump()
    data["pages"].append(
        PageSpec(name="DuplicateHome", route="/", purpose="Duplicate route").model_dump()
    )
    with pytest.raises(ValidationError, match="duplicate"):
        ProjectSpecification.model_validate(data)

    data_extra = sample_spec.model_dump()
    data_extra["unexpected_field"] = "boom"
    with pytest.raises(ValidationError):
        ProjectSpecification.model_validate(data_extra)


def test_page_route_normalization_and_validation() -> None:
    assert PageSpec(name="About", route="/about/", purpose="About page").route == "/about"
    assert PageSpec(name="Home", route="/", purpose="Home page").route == "/"

    with pytest.raises(ValidationError):
        PageSpec(name="Bad", route="about", purpose="Missing leading slash")
    with pytest.raises(ValidationError):
        PageSpec(name="Bad", route="/../secret", purpose="Traversal in route")


# ---------------------------------------------------------------------------
# DAG, DAGNode, TaskStatus, TaskChangeProposal
# ---------------------------------------------------------------------------


def test_dag_node_matches_required_json_contract() -> None:
    raw = {
        "task_id": "unique_id",
        "description": "Task objective",
        "objective": "Expected result",
        "dependencies": [],
        "required_capabilities": ["ui_layout_authoring"],
        "required_tools": ["write_owned_artifact"],
        "input_artifacts": [],
        "expected_outputs": ["src/app/page.tsx"],
        "acceptance_criteria": ["Landing page renders cleanly"],
        "status": "pending",
        "priority": 1,
    }
    node = DAGNode.model_validate(raw)
    assert node.status == TaskStatus.PENDING
    assert node.origin == TaskOrigin.PLANNER
    assert node.priority == 1


def test_dag_node_rejects_self_dependency_and_bad_paths() -> None:
    with pytest.raises(ValidationError, match="cannot depend on itself"):
        DAGNode(
            task_id="task_self",
            description="Self dependent",
            objective="Should fail",
            dependencies=["task_self"],
            required_capabilities=["cap_a"],
            expected_outputs=["src/a.ts"],
            acceptance_criteria=["Never passes"],
        )

    with pytest.raises(ValidationError):
        DAGNode(
            task_id="task_escape",
            description="Path escape attempt",
            objective="Should fail",
            required_capabilities=["cap_a"],
            expected_outputs=["../../etc/passwd"],
            acceptance_criteria=["Never passes"],
        )


def test_task_dag_rejects_duplicate_task_ids(sample_dag: TaskDAG) -> None:
    dup = sample_dag.nodes[0].model_copy(deep=True)
    with pytest.raises(ValidationError, match="duplicate"):
        TaskDAG(dag_id="dag_dup", spec_id="spec_1", nodes=[sample_dag.nodes[0], dup])


def test_status_transition_table_completeness() -> None:
    for status in TaskStatus:
        assert status in ALLOWED_STATUS_TRANSITIONS
    for terminal in TERMINAL_TASK_STATUSES:
        assert ALLOWED_STATUS_TRANSITIONS[terminal] == frozenset()
    assert TaskStatus.READY in ALLOWED_STATUS_TRANSITIONS[TaskStatus.PENDING]
    assert TaskStatus.COMPLETED in ALLOWED_STATUS_TRANSITIONS[TaskStatus.RUNNING]
    assert TaskStatus.COMPLETED not in ALLOWED_STATUS_TRANSITIONS[TaskStatus.PENDING]


def test_task_change_proposal_validation(sample_dag: TaskDAG) -> None:
    proposal = TaskChangeProposal(
        proposal_id="prop_1",
        source_task_id="task_navbar",
        reason="Need shared route constants module before adding more links",
        proposed_nodes=[sample_dag.nodes[0]],
        additional_edges=[("task_tokens", "task_navbar")],
        affected_paths=["src/app/globals.css"],
    )
    assert proposal.approved is None
    assert proposal.affected_paths == ["src/app/globals.css"]


# ---------------------------------------------------------------------------
# Agent Configuration, Capability, Tool
# ---------------------------------------------------------------------------


def test_agent_configuration_and_policy_validation() -> None:
    cap = CapabilityDef(
        capability_id="ui_layout_authoring",
        description="Build semantic responsive layouts",
        prompt_fragment="Use semantic HTML landmarks and Tailwind responsive classes.",
    )
    tool = ToolDef(
        tool_name="write_owned_artifact",
        description="Write content to an exclusively leased file path",
        mutates_workspace=True,
        requires_file_lease=True,
    )
    cfg = AgentConfiguration(
        agent_id="agent_task_navbar_a1b2",
        task_id="task_navbar",
        synthesized_prompt="You are executing task_navbar. Build Navbar.tsx using design tokens.",
        selected_capabilities=[cap.capability_id],
        selected_tools=[tool.tool_name],
        allowed_write_paths=["src/components/Navbar.tsx"],
        execution_policy=ExecutionPolicy(max_tool_calls=6, max_tokens=4000, timeout_seconds=60),
    )
    restored = AgentConfiguration.model_validate_json(cfg.model_dump_json())
    assert restored.execution_policy.max_tool_calls == 6

    with pytest.raises(ValidationError):
        AgentConfiguration(
            agent_id="agent_dup_cap",
            task_id="task_1",
            synthesized_prompt="Long enough prompt for validation check.",
            selected_capabilities=["cap_a", "cap_a"],
        )


# ---------------------------------------------------------------------------
# Artifact & Lease Contracts
# ---------------------------------------------------------------------------


def test_artifact_record_and_file_lease_validation() -> None:
    digest = _sha("export const x = 1;\n")
    record = ArtifactRecord(
        artifact_id="art_1",
        path="src\\lib\\constants.ts",
        owner_task_id="task_tokens",
        current_version=1,
        sha256=digest,
        size_bytes=20,
        status=ArtifactStatus.COMMITTED,
        versions=[
            ArtifactVersion(version=1, author_task_id="task_tokens", sha256=digest, size_bytes=20)
        ],
    )
    assert record.path == "src/lib/constants.ts"

    lease = FileLease(
        lease_id="lease_1",
        task_id="task_tokens",
        paths=["src/app/globals.css"],
    )
    assert lease.active is True

    with pytest.raises(ValidationError):
        ArtifactRecord(
            artifact_id="art_bad_sha",
            path="src/a.ts",
            owner_task_id="task_1",
            current_version=1,
            sha256="not-a-sha256",
            size_bytes=10,
        )

    with pytest.raises(ValidationError):
        FileLease(lease_id="lease_bad", task_id="task_1", paths=["../escape.ts"])


# ---------------------------------------------------------------------------
# Execution Contracts
# ---------------------------------------------------------------------------


def test_execution_result_and_trace_round_trip(sample_dag: TaskDAG) -> None:
    now = datetime.now(timezone.utc)
    result = AgentExecutionResult(
        task_id="task_tokens",
        agent_id="agent_task_tokens_01",
        status=TaskStatus.COMPLETED,
        summary="Generated Tailwind design tokens CSS",
        produced_artifacts=[
            ProducedArtifact(path="src/app/globals.css", content=":root { --primary: #0B3D91; }")
        ],
        metrics=ExecutionMetrics(duration_seconds=0.42, prompt_tokens=120, completion_tokens=80),
    )
    trace = ExecutionTrace(
        run_id="run_001",
        dag_id=sample_dag.dag_id,
        spec_id=sample_dag.spec_id,
        run_status=RunStatus.COMPLETED,
        execution_waves=[["task_tokens"], ["task_navbar"]],
        attempts=[
            TaskAttempt(
                task_id="task_tokens",
                agent_id="agent_task_tokens_01",
                attempt_number=1,
                status=TaskStatus.COMPLETED,
                started_at=now,
                ended_at=now,
                produced_paths=["src/app/globals.css"],
            )
        ],
        results={"task_tokens": result},
    )
    restored = ExecutionTrace.model_validate_json(trace.model_dump_json())
    assert restored.results["task_tokens"].produced_artifacts[0].path == "src/app/globals.css"


# ---------------------------------------------------------------------------
# Validation Report Anti-Fabrication Guards & Repair Proposal
# ---------------------------------------------------------------------------


def test_validation_level_prevents_fabricated_pass() -> None:
    with pytest.raises(ValidationError, match="executed=False"):
        ValidationLevelResult(
            level=ValidationLevel.VISUAL,
            executed=False,
            passed=True,
            summary="Fake pass without executing Playwright",
        )

    issue = ValidationIssue(
        issue_id="iss_ts_01",
        level=ValidationLevel.STATIC,
        severity=ValidationSeverity.ERROR,
        rule_id="TS2322",
        message="Type 'number' is not assignable to type 'string'",
        artifact_path="src/components/Navbar.tsx",
        line=14,
    )
    with pytest.raises(ValidationError, match="error/critical"):
        ValidationLevelResult(
            level=ValidationLevel.STATIC,
            executed=True,
            passed=True,
            summary="Claimed pass despite TS error",
            issues=[issue],
        )


def test_validation_report_overall_consistency() -> None:
    static_ok = ValidationLevelResult(
        level=ValidationLevel.STATIC, executed=True, passed=True, summary="tsc and eslint clean"
    )
    func_missing = ValidationLevelResult(
        level=ValidationLevel.FUNCTIONAL,
        executed=False,
        passed=False,
        required=True,
        summary="Browser not available",
        skip_reason="Playwright missing",
    )
    with pytest.raises(ValidationError, match="overall_passed cannot be True"):
        ValidationReport(run_id="run_001", overall_passed=True, levels=[static_ok, func_missing])

    report = ValidationReport(
        run_id="run_001", overall_passed=False, levels=[static_ok, func_missing]
    )
    assert report.overall_passed is False


def test_dag_validation_report_and_repair_proposal(sample_dag: TaskDAG) -> None:
    with pytest.raises(ValidationError, match="valid=True"):
        DAGValidationReport(dag_id="dag_bad", valid=True, errors=["Cycle detected"])

    repair_node = sample_dag.nodes[1].model_copy(
        update={"task_id": "repair_navbar_01", "origin": TaskOrigin.REPAIR}
    )
    proposal = RepairProposal(
        proposal_id="rep_01",
        target_issue_ids=["iss_ts_01"],
        affected_paths=["src/components/Navbar.tsx"],
        diagnosis="Type mismatch in activeRoute prop declaration",
        proposed_nodes=[repair_node],
        repair_round=1,
    )
    assert proposal.repair_round == 1
    assert proposal.proposed_nodes[0].origin == TaskOrigin.REPAIR


# ---------------------------------------------------------------------------
# Cross-record integrity and lifecycle edge cases (Phase 2 hardening)
# ---------------------------------------------------------------------------


def test_task_dag_rejects_unknown_dependency() -> None:
    with pytest.raises(ValidationError, match="unknown dependencies"):
        TaskDAG(
            dag_id="dag_missing_dep",
            spec_id="spec_1",
            nodes=[
                DAGNode(
                    task_id="task_a",
                    description="A task",
                    objective="Build A",
                    dependencies=["task_not_present"],
                    required_capabilities=["cap_a"],
                    expected_outputs=["src/a.ts"],
                    acceptance_criteria=["A exists"],
                )
            ],
        )


def test_task_dag_rejects_dependency_cycle() -> None:
    common = {
        "description": "A task",
        "objective": "Build a component",
        "required_capabilities": ["cap_a"],
        "expected_outputs": ["src/a.ts"],
        "acceptance_criteria": ["The component exists"],
    }
    with pytest.raises(ValidationError, match="dependency cycle"):
        TaskDAG(
            dag_id="dag_cycle",
            spec_id="spec_1",
            nodes=[
                DAGNode(task_id="task_a", dependencies=["task_b"], **common),
                DAGNode(task_id="task_b", dependencies=["task_a"], **common),
            ],
        )


def test_task_dag_accepts_valid_multi_level_dependencies() -> None:
    common = {
        "description": "A task",
        "objective": "Build a component",
        "required_capabilities": ["cap_a"],
        "expected_outputs": ["src/a.ts"],
        "acceptance_criteria": ["The component exists"],
    }
    dag = TaskDAG(
        dag_id="dag_chain",
        spec_id="spec_1",
        nodes=[
            DAGNode(task_id="task_a", dependencies=[], **common),
            DAGNode(task_id="task_b", dependencies=["task_a"], **common),
            DAGNode(task_id="task_c", dependencies=["task_b"], **common),
        ],
    )
    assert len(dag.nodes) == 3


def test_artifact_record_rejects_inconsistent_version_history() -> None:
    digest = _sha("current")
    with pytest.raises(ValidationError, match="newest version"):
        ArtifactRecord(
            artifact_id="art_history",
            path="src/a.txt",
            owner_task_id="task_a",
            current_version=1,
            sha256=digest,
            size_bytes=7,
            versions=[
                ArtifactVersion(version=1, author_task_id="task_a", sha256=digest, size_bytes=7),
                ArtifactVersion(
                    version=2,
                    author_task_id="task_b",
                    sha256=_sha("newer"),
                    size_bytes=5,
                ),
            ],
        )


def test_validation_level_requires_skip_reason_when_not_executed() -> None:
    with pytest.raises(ValidationError, match="skip_reason"):
        ValidationLevelResult(
            level=ValidationLevel.VISUAL,
            executed=False,
            passed=False,
            summary="Browser validation was not run",
        )


def test_validation_report_rejects_duplicate_levels() -> None:
    result = ValidationLevelResult(
        level=ValidationLevel.STATIC,
        executed=True,
        passed=True,
        summary="Static checks passed",
    )
    with pytest.raises(ValidationError, match="at most one result"):
        ValidationReport(run_id="run_dupe", overall_passed=True, levels=[result, result])


def test_task_attempt_rejects_negative_duration() -> None:
    now = datetime.now(timezone.utc)
    earlier = now.replace(year=now.year - 1)
    with pytest.raises(ValidationError, match="ended_at"):
        TaskAttempt(
            task_id="task_time",
            agent_id="agent_time",
            attempt_number=1,
            status=TaskStatus.FAILED,
            started_at=now,
            ended_at=earlier,
        )


def test_execution_trace_rejects_mismatched_result_key() -> None:
    result = AgentExecutionResult(
        task_id="task_actual",
        agent_id="agent_actual",
        status=TaskStatus.COMPLETED,
        summary="Completed",
    )
    with pytest.raises(ValidationError, match="does not match"):
        ExecutionTrace(
            run_id="run_mismatch",
            dag_id="dag_1",
            spec_id="spec_1",
            results={"task_other": result},
        )
