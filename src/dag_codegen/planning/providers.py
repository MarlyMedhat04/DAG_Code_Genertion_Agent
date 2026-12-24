"""Specification providers: deterministic offline mode and optional OpenAI mode."""
from __future__ import annotations
import re
from typing import Protocol
from uuid import uuid4
from dag_codegen.models import ComponentSpec, DesignSystem, FeatureSpec, PageSpec, ProjectRequest, ProjectSpecification
from dag_codegen.planning.analysis import RequirementAnalysis

class SpecificationProvider(Protocol):
    """Contract for a component that turns analyzed requirements into a specification."""
    async def generate(self, request: ProjectRequest, analysis: RequirementAnalysis) -> ProjectSpecification:
        """Generate a structured project specification."""

class RuleBasedSpecificationProvider:
    """Offline provider for demos and deterministic tests; never generates source code."""
    async def generate(self, request: ProjectRequest, analysis: RequirementAnalysis) -> ProjectSpecification:
        prompt = request.user_prompt.strip()
        pages = [PageSpec(name="Home", route="/", purpose="Introduce the project and guide visitors to its primary actions.", sections=["Hero", "Key information", "Primary call to action"], uses_shared_layout=True)]
        for name, route, _reason in analysis.route_hints:
            pages.append(PageSpec(
                name=name, route=route,
                purpose=f"Provide the {name.lower()} experience requested by the user.",
                sections=[name, "Supporting information"],
                interactive_elements=["Form submission"] if route in {"/login", "/signup"} else [],
                uses_shared_layout=True,
                simulated_behavior_notes="Submissions are simulated; no real authentication or account storage." if route in {"/login", "/signup"} else None,
            ))
        components = []
        if len(pages) > 1:
            page_names = [page.name for page in pages]
            components = [
                ComponentSpec(name="SiteNavigation", purpose="Provide consistent navigation between requested pages.", props_summary=["active route", "navigation links"], reused_by=page_names, suggested_path="src/components/SiteNavigation.tsx"),
                ComponentSpec(name="SiteFooter", purpose="Provide consistent institutional or product footer information.", reused_by=page_names, suggested_path="src/components/SiteFooter.tsx"),
            ]
        features = []
        if analysis.mentions_authentication:
            features.append(FeatureSpec(
                feature_id="simulated_auth_forms", name="Simulated authentication forms",
                description="Collect form input and show a local confirmation without creating accounts.",
                is_simulated=True,
                disclaimer="This demo does not implement secure authentication or persist credentials.",
            ))
        reference_supplied = bool(request.reference_url or request.reference_screenshots)
        return ProjectSpecification(
            spec_id=f"spec_{uuid4().hex[:12]}",
            project_name=_humanize_project_name(analysis.project_name_hint),
            description=prompt,
            functional_requirements=[prompt, *request.technical_constraints],
            non_functional_requirements=["Responsive layout for mobile, tablet, and desktop viewports."] if analysis.mentions_responsive_design or re.search(r"\b(website|site)\b", prompt, re.I) else [],
            pages=pages, components=components, features=features,
            design_requirements=DesignSystem(
                theme_name="Original responsive product theme",
                visual_direction="Clear hierarchy, accessible contrast, restrained color, and reusable spacing.",
                primary_color="#174A7E", secondary_color="#2C6E8F", accent_color="#E6A23C",
                background_color="#F7F9FC", text_color="#17212B",
                reference_notes=["Use supplied references as guidance; do not claim pixel-perfect parity."] if reference_supplied else ["Create an original visual direction; no external reference was supplied."],
                is_original_design=not reference_supplied,
            ),
            technical_constraints=request.technical_constraints,
            acceptance_criteria=[
                "Every specified route has a corresponding page in the generated project plan.",
                "All planned tasks have explicit outputs and acceptance criteria.",
                "The task graph is acyclic and every task contributes to the final project objective.",
            ],
            assumptions=[
                "The offline provider infers common route hints from the request and is not a substitute for an LLM planner.",
                "Any authentication behavior is simulated unless a secure backend is separately implemented.",
            ],
        )

class OpenAISpecificationProvider:
    """Optional structured-output provider backed by the OpenAI Python SDK."""
    def __init__(self, api_key: str, model: str = "gpt-4o-mini") -> None:
        if not api_key.strip():
            raise ValueError("An OpenAI API key is required.")
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:
            raise RuntimeError("Install the optional LLM extra with pip install -e .[llm].") from exc
        self._client = AsyncOpenAI(api_key=api_key)
        self._model = model

    async def generate(self, request: ProjectRequest, analysis: RequirementAnalysis) -> ProjectSpecification:
        response = await self._client.beta.chat.completions.parse(
            model=self._model, temperature=0, response_format=ProjectSpecification,
            messages=[
                {"role": "system", "content": (
                    "You are a software requirements analyst. Return only a validated project "
                    "specification. Do not generate code or a task sequence. Infer only what the "
                    "request supports, record assumptions and missing information, and never claim "
                    "simulated authentication is real. Keep scope to a small, buildable application."
                )},
                {"role": "user", "content": (
                    f"Request: {request.model_dump_json()}\nExtracted hints: {analysis!r}\n"
                    "Create a complete ProjectSpecification with a unique spec_id beginning with spec_."
                )},
            ],
        )
        message = response.choices[0].message
        if message.refusal:
            raise ValueError(f"Specification generation was refused: {message.refusal}")
        if message.parsed is None:
            raise ValueError("The model returned no parsed project specification.")
        return message.parsed

def _humanize_project_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9 ]+", " ", value)
    return " ".join(cleaned.split())[:72] or "Generated Project"
