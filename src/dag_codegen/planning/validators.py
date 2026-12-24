"""Semantic specification checks and NetworkX-backed DAG validation."""
from __future__ import annotations
from collections import defaultdict
import networkx as nx
from dag_codegen.models import DAGValidationReport, ProjectSpecification, TaskDAG

class SpecificationValidator:
    """Checks specification invariants beyond Pydantic field-level validation."""
    def validate(self, specification: ProjectSpecification) -> ProjectSpecification:
        if not specification.pages:
            raise ValueError("A project specification must include at least one page.")
        if not specification.functional_requirements:
            raise ValueError("A project specification must include functional requirements.")
        if not specification.acceptance_criteria:
            raise ValueError("A project specification must include acceptance criteria.")
        routes = [page.route for page in specification.pages]
        if len(routes) != len(set(routes)):
            raise ValueError("Project specification contains duplicate page routes.")
        return specification

class DAGValidator:
    """Validates graph structure, reachability, topological order, and file ownership."""
    def validate(self, dag: TaskDAG) -> DAGValidationReport:
        graph = nx.DiGraph()
        graph.add_nodes_from(node.task_id for node in dag.nodes)
        for node in dag.nodes:
            for dependency_id in node.dependencies:
                graph.add_edge(dependency_id, node.task_id)
        errors, warnings = [], []
        terminal_nodes = sorted(node.task_id for node in dag.nodes if node.is_terminal)
        orphan_nodes = []
        if not terminal_nodes:
            errors.append("Task graph has no explicitly designated terminal objective node.")
        else:
            for task_id in graph.nodes:
                if not any(nx.has_path(graph, task_id, terminal) for terminal in terminal_nodes):
                    orphan_nodes.append(task_id)
            if orphan_nodes:
                errors.append(f"Tasks do not contribute to a terminal objective: {orphan_nodes}")
        owners: dict[str, list[str]] = defaultdict(list)
        for node in dag.nodes:
            for path in node.owned_paths:
                owners[path].append(node.task_id)
        conflicts = {path: sorted(ids) for path, ids in owners.items() if len(ids) > 1}
        if conflicts:
            errors.append(f"Multiple tasks claim exclusive ownership of the same paths: {conflicts}")
        is_dag = nx.is_directed_acyclic_graph(graph)
        if not is_dag:
            errors.append("Task graph contains a dependency cycle.")
        topological_order, execution_waves = [], []
        if is_dag:
            topological_order = list(nx.lexicographical_topological_sort(graph))
            execution_waves = [sorted(generation) for generation in nx.topological_generations(graph)]
        if len(graph.nodes) > 1 and not any(graph.in_degree(node) == 0 for node in graph.nodes):
            warnings.append("No independent starting tasks were found.")
        return DAGValidationReport(
            dag_id=dag.dag_id, valid=not errors, errors=errors, warnings=warnings,
            topological_order=topological_order, execution_waves=execution_waves,
            terminal_nodes=terminal_nodes, orphan_nodes=orphan_nodes, ownership_conflicts=conflicts,
        )
