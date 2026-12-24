"""Dynamic decomposition of project specifications into executable DAGs."""
from __future__ import annotations
import re
from uuid import uuid4
from dag_codegen.models import DAGNode, ProjectSpecification, TaskDAG
from dag_codegen.planning.validators import DAGValidator

class DynamicDAGGenerator:
    """Build task nodes from the specification's actual pages and components."""
    def __init__(self, validator: DAGValidator | None = None) -> None:
        self._validator = validator or DAGValidator()

    def generate(self, specification: ProjectSpecification) -> TaskDAG:
        nodes = []
        foundation_id = "task_design_foundation"
        foundation_output = "src/app/globals.css"
        nodes.append(DAGNode(
            task_id=foundation_id,
            description="Translate approved design requirements into shared design tokens.",
            objective="Create the global style foundation used by the planned application.",
            required_capabilities=["design_system_authoring"],
            expected_outputs=[foundation_output], owned_paths=[foundation_output],
            acceptance_criteria=[
                "All design-system colors and typography tokens are represented.",
                "The stylesheet is scoped for reuse and responsive layouts.",
            ], priority=100,
        ))
        component_task_ids = {}
        component_output_paths = {}
        for index, component in enumerate(specification.components, start=1):
            task_id = f"task_component_{_slug(component.name)}_{index}"
            output_path = component.suggested_path or f"src/components/{_pascal_case(component.name)}.tsx"
            component_task_ids[component.name.casefold()] = task_id
            component_output_paths[component.name.casefold()] = output_path
            nodes.append(DAGNode(
                task_id=task_id,
                description=f"Implement reusable component: {component.name}.",
                objective=component.purpose, dependencies=[foundation_id],
                required_capabilities=["reusable_component_authoring"],
                input_artifacts=[foundation_output], expected_outputs=[output_path],
                owned_paths=[output_path],
                acceptance_criteria=[
                    f"{component.name} fulfills its stated purpose.",
                    "The component exposes clear, typed inputs where needed.",
                    "The component follows the shared design system.",
                ], priority=70,
            ))
        for index, page in enumerate(specification.pages, start=1):
            task_id = f"task_page_{_slug(page.name)}_{index}"
            route_path = _route_to_file_path(page.route)
            dependencies = [foundation_id]
            input_artifacts = [foundation_output]
            for component in specification.components:
                if _component_is_used_by_page(component.reused_by, page.name, page.route):
                    component_key = component.name.casefold()
                    dependencies.append(component_task_ids[component_key])
                    input_artifacts.append(component_output_paths[component_key])
            nodes.append(DAGNode(
                task_id=task_id,
                description=f"Implement page {page.name} at route {page.route}.",
                objective=page.purpose, dependencies=list(dict.fromkeys(dependencies)),
                required_capabilities=["route_page_authoring"],
                input_artifacts=input_artifacts, expected_outputs=[route_path],
                owned_paths=[route_path],
                acceptance_criteria=[
                    f"Route {page.route} renders the {page.name} experience.",
                    "Page content follows its specified purpose and sections.",
                    "Interactive elements match the specification without inventing backend behavior.",
                ], priority=80,
            ))
        integration_dependencies = [node.task_id for node in nodes]
        integration_output = "artifacts/project-manifest.json"
        nodes.append(DAGNode(
            task_id="task_integrate_project",
            description="Integrate completed artifacts and verify the planned route inventory.",
            objective="Produce a coherent application manifest for the complete project.",
            dependencies=integration_dependencies,
            required_capabilities=["application_integration"],
            input_artifacts=[output for node in nodes for output in node.expected_outputs],
            expected_outputs=[integration_output], owned_paths=[integration_output],
            acceptance_criteria=[
                "Every specified page and reusable component is represented.",
                "No planned artifact path has conflicting task ownership.",
                "The project manifest records all generated outputs.",
            ], priority=100, is_terminal=True,
        ))
        dag = TaskDAG(
            dag_id=f"dag_{uuid4().hex[:12]}", spec_id=specification.spec_id, nodes=nodes,
            metadata={
                "generator": "DynamicDAGGenerator",
                "page_count": len(specification.pages),
                "component_count": len(specification.components),
                "task_count": len(nodes),
            },
        )
        report = self._validator.validate(dag)
        if not report.valid:
            raise ValueError("Generated DAG failed validation: " + "; ".join(report.errors))
        return dag

def _slug(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "_", value.strip()).strip("_").lower() or "item"

def _pascal_case(value: str) -> str:
    parts = re.findall(r"[A-Za-z0-9]+", value)
    return "".join(part[:1].upper() + part[1:] for part in parts) or "Component"

def _route_to_file_path(route: str) -> str:
    if route == "/":
        return "src/app/page.tsx"
    segments = [segment for segment in route.strip("/").split("/") if segment]
    return "src/app/" + "/".join(segments) + "/page.tsx"

def _component_is_used_by_page(reused_by: list[str], page_name: str, route: str) -> bool:
    references = {item.casefold().strip() for item in reused_by}
    return page_name.casefold() in references or route.casefold() in references
