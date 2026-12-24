"""Unit tests for Phase 3 planning and dynamic DAG generation."""
from __future__ import annotations
import pytest
from pydantic import ValidationError
from dag_codegen.models import DAGNode, ProjectRequest, ProjectSpecification, TaskDAG
from dag_codegen.planning import DAGValidator, DynamicDAGGenerator, PlanningEngine, RuleBasedSpecificationProvider
from dag_codegen.planning.analysis import RequirementAnalyzer
from dag_codegen.planning.validators import SpecificationValidator

@pytest.mark.asyncio
async def test_planning_engine_builds_spec_before_dynamic_dag() -> None:
    request = ProjectRequest(user_prompt="Build an educational website with landing, login and sign-up pages.")
    result = await PlanningEngine().plan(request)
    assert result.specification.pages
    assert result.dag.spec_id == result.specification.spec_id
    assert result.dag_report.valid
    assert result.dag_report.terminal_nodes == ["task_integrate_project"]
    assert result.dag_report.topological_order[-1] == "task_integrate_project"

@pytest.mark.asyncio
async def test_simple_request_produces_smaller_graph_than_multi_page_request() -> None:
    provider = RuleBasedSpecificationProvider()
    analyzer = RequirementAnalyzer()
    simple = ProjectRequest(user_prompt="Build a simple landing website.")
    multi = ProjectRequest(user_prompt="Build a website with login, sign-up, about and contact pages.")
    simple_spec = await provider.generate(simple, analyzer.analyze(simple))
    multi_spec = await provider.generate(multi, analyzer.analyze(multi))
    simple_dag = DynamicDAGGenerator().generate(simple_spec)
    multi_dag = DynamicDAGGenerator().generate(multi_spec)
    assert len(simple_spec.pages) == 1
    assert len(multi_spec.pages) > len(simple_spec.pages)
    assert len(multi_dag.nodes) > len(simple_dag.nodes)

def test_dag_page_tasks_depend_on_components_used_by_that_page() -> None:
    request = ProjectRequest(user_prompt="Build a website with login and sign-up.")
    import asyncio
    spec = asyncio.run(RuleBasedSpecificationProvider().generate(request, RequirementAnalyzer().analyze(request)))
    dag = DynamicDAGGenerator().generate(spec)
    nav_task = next(node for node in dag.nodes if node.task_id.startswith("task_component_sitenavigation"))
    login_task = next(node for node in dag.nodes if node.task_id.startswith("task_page_login"))
    assert nav_task.task_id in login_task.dependencies\n    assert "src/components/SiteNavigation.tsx" in login_task.input_artifacts

def test_dag_validator_rejects_orphaned_nodes() -> None:
    shared = dict(description="Task", objective="Do work", required_capabilities=["capability"], expected_outputs=["src/a.txt"], acceptance_criteria=["Output exists"])
    dag = TaskDAG(
        dag_id="dag_orphan", spec_id="spec_orphan",
        nodes=[
            DAGNode(task_id="task_connected", **shared),
            DAGNode(task_id="task_terminal", dependencies=["task_connected"], is_terminal=True, **shared),
            DAGNode(task_id="task_orphan", **{**shared, "expected_outputs": ["src/orphan.txt"]}),
        ],
    )
    report = DAGValidator().validate(dag)
    assert report.valid is False
    assert "task_orphan" in report.orphan_nodes

def test_dag_validator_detects_exclusive_path_conflict() -> None:
    shared = dict(description="Task", objective="Do work", required_capabilities=["capability"], expected_outputs=["src/a.txt"], acceptance_criteria=["Output exists"])
    dag = TaskDAG(
        dag_id="dag_conflict", spec_id="spec_conflict",
        nodes=[
            DAGNode(task_id="task_one", owned_paths=["src/shared.txt"], **shared),
            DAGNode(task_id="task_two", owned_paths=["src/shared.txt"], **shared),
        ],
    )
    report = DAGValidator().validate(dag)
    assert report.valid is False
    assert "src/shared.txt" in report.ownership_conflicts

def test_dag_validator_reports_parallel_execution_waves() -> None:
    request = ProjectRequest(user_prompt="Build an educational website with login and sign-up.")
    import asyncio
    spec = asyncio.run(RuleBasedSpecificationProvider().generate(request, RequirementAnalyzer().analyze(request)))
    dag = DynamicDAGGenerator().generate(spec)
    report = DAGValidator().validate(dag)
    assert report.valid
    assert any(len(wave) > 1 for wave in report.execution_waves)

def test_specification_validator_rejects_duplicate_routes() -> None:
    request = ProjectRequest(user_prompt="Build a website with login.")
    import asyncio
    spec = asyncio.run(RuleBasedSpecificationProvider().generate(request, RequirementAnalyzer().analyze(request)))
    data = spec.model_dump()
    data["pages"].append(data["pages"][0])
    with pytest.raises(ValidationError):
        duplicate = ProjectSpecification.model_validate(data)
        SpecificationValidator().validate(duplicate)
