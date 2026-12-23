"""Project request and validated specification contracts (Component A)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from dag_codegen.models._validators import ensure_unique_strings, validate_identifier


class StrictModel(BaseModel):
    """Base contract rejecting unexpected fields."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProjectRequest(StrictModel):
    """Input to the Planning and Specification Engine."""

    user_prompt: str = Field(..., min_length=10, description="Natural-language development request")
    reference_url: str | None = Field(default=None, description="Optional visual reference URL")
    reference_screenshots: list[str] = Field(
        default_factory=list, description="Optional paths or URIs to visual reference screenshots"
    )
    technical_constraints: list[str] = Field(default_factory=list)
    user_preferences: dict[str, Any] = Field(default_factory=dict)

    @field_validator("reference_url")
    @classmethod
    def _validate_url(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("reference_url must start with http:// or https://")
        return v


class PageSpec(StrictModel):
    """Specification for a single application route/page."""

    name: str = Field(..., min_length=1)
    route: str = Field(..., min_length=1, description="Next.js route path starting with '/'")
    purpose: str = Field(..., min_length=1)
    sections: list[str] = Field(default_factory=list)
    interactive_elements: list[str] = Field(default_factory=list)
    uses_shared_layout: bool = Field(default=True)
    simulated_behavior_notes: str | None = Field(default=None)

    @field_validator("route")
    @classmethod
    def _validate_route(cls, v: str) -> str:
        if not v.startswith("/"):
            raise ValueError(f"Page route must start with '/': got {v!r}")
        if " " in v or ".." in v:
            raise ValueError(f"Page route contains invalid characters: {v!r}")
        return v if v == "/" else v.rstrip("/")


class ComponentSpec(StrictModel):
    """Specification for a reusable UI component."""

    name: str = Field(..., min_length=1)
    purpose: str = Field(..., min_length=1)
    props_summary: list[str] = Field(default_factory=list)
    reused_by: list[str] = Field(default_factory=list)
    suggested_path: str | None = Field(default=None)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        return validate_identifier(v, "component.name")


class FeatureSpec(StrictModel):
    """Specification for a functional feature."""

    feature_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    is_simulated: bool = Field(
        default=False,
        description="True when behavior is client-side simulated (e.g. auth without real backend)",
    )
    disclaimer: str | None = Field(default=None)

    @field_validator("feature_id")
    @classmethod
    def _validate_feature_id(cls, v: str) -> str:
        return validate_identifier(v, "feature.feature_id")


class DesignSystem(StrictModel):
    """Shared visual and responsive design system definition."""

    theme_name: str = Field(..., min_length=1)
    visual_direction: str = Field(..., min_length=1)
    primary_color: str = Field(..., pattern=r"^#[0-9a-fA-F]{6}$")
    secondary_color: str = Field(..., pattern=r"^#[0-9a-fA-F]{6}$")
    accent_color: str = Field(..., pattern=r"^#[0-9a-fA-F]{6}$")
    background_color: str = Field(..., pattern=r"^#[0-9a-fA-F]{6}$")
    text_color: str = Field(..., pattern=r"^#[0-9a-fA-F]{6}$")
    font_heading: str = Field(default="Inter")
    font_body: str = Field(default="Inter")
    responsive_breakpoints: dict[str, str] = Field(
        default_factory=lambda: {"mobile": "375px", "tablet": "768px", "desktop": "1280px"}
    )
    reference_notes: list[str] = Field(default_factory=list)
    is_original_design: bool = Field(
        default=True,
        description="True when not claiming pixel-perfect reproduction of an external site",
    )


class ProjectSpecification(StrictModel):
    """Validated structured output produced by Component A before DAG generation."""

    spec_id: str = Field(..., min_length=1)
    project_name: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    tech_stack: dict[str, str] = Field(
        default_factory=lambda: {
            "framework": "Next.js (App Router)",
            "language": "TypeScript",
            "styling": "Tailwind CSS",
            "linting": "ESLint",
        }
    )
    functional_requirements: list[str] = Field(..., min_length=1)
    non_functional_requirements: list[str] = Field(default_factory=list)
    pages: list[PageSpec] = Field(..., min_length=1)
    components: list[ComponentSpec] = Field(default_factory=list)
    features: list[FeatureSpec] = Field(default_factory=list)
    design_requirements: DesignSystem
    technical_constraints: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(
        default_factory=list, description="External packages or project-level dependencies"
    )
    acceptance_criteria: list[str] = Field(..., min_length=1)
    missing_information: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("spec_id")
    @classmethod
    def _validate_spec_id(cls, v: str) -> str:
        return validate_identifier(v, "spec_id")

    @field_validator("pages")
    @classmethod
    def _unique_routes(cls, pages: list[PageSpec]) -> list[PageSpec]:
        routes = [p.route for p in pages]
        ensure_unique_strings(routes, "pages.route")
        return pages

    @field_validator("components")
    @classmethod
    def _unique_components(cls, components: list[ComponentSpec]) -> list[ComponentSpec]:
        names = [c.name for c in components]
        ensure_unique_strings(names, "components.name")
        return components

    @field_validator("features")
    @classmethod
    def _unique_features(cls, features: list[FeatureSpec]) -> list[FeatureSpec]:
        ids = [f.feature_id for f in features]
        ensure_unique_strings(ids, "features.feature_id")
        return features
