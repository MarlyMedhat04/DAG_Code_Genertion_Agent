"""Planning orchestration: request analysis, spec generation, and DAG validation."""
from __future__ import annotations
from dataclasses import dataclass
from dag_codegen.models import DAGValidationReport, ProjectRequest, ProjectSpecification, TaskDAG
from dag_codegen.planning.analysis import RequirementAnalysis, RequirementAnalyzer
from dag_codegen.planning.dag_generator import DynamicDAGGenerator
from dag_codegen.planning.providers import RuleBasedSpecificationProvider, SpecificationProvider
from dag_codegen.planning.validators import DAGValidator, SpecificationValidator

@dataclass(frozen=True)
class PlanningResult:
    """Complete validated planning output before code-generation execution."""
    analysis: RequirementAnalysis
    specification: ProjectSpecification
    dag: TaskDAG
    dag_report: DAGValidationReport

class PlanningEngine:
    """Coordinates planning only; it never executes agents or writes project source code."""
    def __init__(
        self,
        provider: SpecificationProvider | None = None,
        analyzer: RequirementAnalyzer | None = None,
        specification_validator: SpecificationValidator | None = None,
        dag_generator: DynamicDAGGenerator | None = None,
        dag_validator: DAGValidator | None = None,
    ) -> None:
        self._provider = provider or RuleBasedSpecificationProvider()
        self._analyzer = analyzer or RequirementAnalyzer()
        self._spec_validator = specification_validator or SpecificationValidator()
        self._dag_validator = dag_validator or DAGValidator()
        self._dag_generator = dag_generator or DynamicDAGGenerator(self._dag_validator)

    async def plan(self, request: ProjectRequest) -> PlanningResult:
        """Create and validate a specification and its dynamic task DAG."""
        analysis = self._analyzer.analyze(request)
        specification = await self._provider.generate(request, analysis)
        self._spec_validator.validate(specification)
        dag = self._dag_generator.generate(specification)
        report = self._dag_validator.validate(dag)
        if not report.valid:
            raise ValueError("Planning produced an invalid DAG: " + "; ".join(report.errors))
        return PlanningResult(analysis=analysis, specification=specification, dag=dag, dag_report=report)
