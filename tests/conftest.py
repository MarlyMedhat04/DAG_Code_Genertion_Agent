"""Shared pytest fixtures."""

from __future__ import annotations

import pytest

from dag_codegen.models import (
    ComponentSpec,
    DAGNode,
    DesignSystem,
    FeatureSpec,
    PageSpec,
    ProjectSpecification,
    TaskDAG,
)


@pytest.fixture
def sample_design_system() -> DesignSystem:
    return DesignSystem(
        theme_name="Academic Trust",
        visual_direction="Clean institutional layout with structured grids",
        primary_color="#0B3D91",
        secondary_color="#1D5B79",
        accent_color="#D97706",
        background_color="#F8FAFC",
        text_color="#0F172A",
        is_original_design=True,
    )


@pytest.fixture
def sample_spec(sample_design_system: DesignSystem) -> ProjectSpecification:
    return ProjectSpecification(
        spec_id="spec_nti_demo",
        project_name="NTI-Inspired Educational Portal",
        description="A responsive multi-page educational website with landing, login, and sign-up.",
        functional_requirements=[
            "Render landing page with hero, programs overview, and announcements",
            "Render login page with simulated client-side submission",
            "Render sign-up page with simulated client-side submission",
        ],
        non_functional_requirements=[
            "Responsive across mobile, tablet, and desktop viewports",
            "Accessible form labels and semantic HTML landmarks",
        ],
        pages=[
            PageSpec(
                name="Landing",
                route="/",
                purpose="Showcase institute overview and learning tracks",
                sections=["Hero", "Programs", "Highlights", "CTA"],
                interactive_elements=["CTA buttons", "Navigation links"],
            ),
            PageSpec(
                name="Login",
                route="/login",
                purpose="Allow learners to test simulated sign-in",
                sections=["AuthCard", "SimulatedNotice"],
                interactive_elements=["Email input", "Password input", "Submit button"],
                simulated_behavior_notes="Client-side simulation only; no backend authentication.",
            ),
            PageSpec(
                name="SignUp",
                route="/signup",
                purpose="Allow prospective learners to test simulated registration",
                sections=["AuthCard", "SimulatedNotice"],
                interactive_elements=["Name input", "Email input", "Password input", "Submit"],
                simulated_behavior_notes="Client-side simulation only; no backend authentication.",
            ),
        ],
        components=[
            ComponentSpec(
                name="Navbar",
                purpose="Shared top navigation bar",
                props_summary=["activeRoute: string"],
                reused_by=["/", "/login", "/signup"],
                suggested_path="src/components/Navbar.tsx",
            ),
            ComponentSpec(
                name="Footer",
                purpose="Shared institutional footer",
                props_summary=[],
                reused_by=["/", "/login", "/signup"],
                suggested_path="src/components/Footer.tsx",
            ),
        ],
        features=[
            FeatureSpec(
                feature_id="sim_auth_forms",
                name="Simulated Authentication Forms",
                description="Form validation and simulated success feedback for login/sign-up",
                is_simulated=True,
                disclaimer="Simulated client-side flow; real authentication is not implemented.",
            )
        ],
        design_requirements=sample_design_system,
        technical_constraints=["Next.js App Router", "TypeScript", "Tailwind CSS"],
        dependencies=["next", "react", "react-dom", "tailwindcss"],
        acceptance_criteria=[
            "All three routes render without runtime errors",
            "Shared navbar links navigate between /, /login, and /signup",
        ],
        missing_information=["No official NTI screenshots or brand assets supplied"],
        assumptions=["Original professional educational theme will be generated"],
    )


@pytest.fixture
def sample_dag(sample_spec: ProjectSpecification) -> TaskDAG:
    return TaskDAG(
        dag_id="dag_001",
        spec_id=sample_spec.spec_id,
        nodes=[
            DAGNode(
                task_id="task_tokens",
                description="Define design tokens and shared layout config",
                objective="Create Tailwind theme tokens and root CSS",
                dependencies=[],
                required_capabilities=["css_responsive_styling"],
                required_tools=["write_owned_artifact"],
                expected_outputs=["src/app/globals.css"],
                owned_paths=["src/app/globals.css"],
                acceptance_criteria=["Theme CSS variables are defined"],
                priority=1,
            ),
            DAGNode(
                task_id="task_navbar",
                description="Create shared navigation bar component",
                objective="Implement reusable Navbar component",
                dependencies=["task_tokens"],
                required_capabilities=["ui_layout_authoring", "typescript_component_design"],
                required_tools=["read_artifact", "write_owned_artifact"],
                input_artifacts=["src/app/globals.css"],
                expected_outputs=["src/components/Navbar.tsx"],
                owned_paths=["src/components/Navbar.tsx"],
                acceptance_criteria=["Contains links to /, /login, /signup"],
                priority=2,
            ),
        ],
    )
