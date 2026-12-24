"""Validated project-wide context passed to every dynamically configured agent."""
from __future__ import annotations
from typing import Any
from pydantic import Field
from dag_codegen.models.spec import ProjectSpecification, StrictModel

class ProjectContext(StrictModel):
    """Global context shared by task agents; task-local details stay in the DAG node."""
    project_id: str = Field(..., min_length=1)
    specification: ProjectSpecification
    architecture_decisions: list[str] = Field(default_factory=list)
    shared_definitions: dict[str, Any] = Field(default_factory=dict)
    global_constraints: list[str] = Field(default_factory=list)

    def prompt_summary(self) -> dict[str, Any]:
        """Return a JSON-serializable summary of the project-wide context."""
        return {
            "project_id": self.project_id,
            "project_name": self.specification.project_name,
            "spec_id": self.specification.spec_id,
            "description": self.specification.description,
            "tech_stack": self.specification.tech_stack,
            "design_system": self.specification.design_requirements.model_dump(mode="json"),
            "routes": [{"name": p.name, "route": p.route, "purpose": p.purpose} for p in self.specification.pages],
            "architecture_decisions": self.architecture_decisions,
            "shared_definitions": self.shared_definitions,
            "global_constraints": [*self.specification.technical_constraints, *self.global_constraints],
        }
