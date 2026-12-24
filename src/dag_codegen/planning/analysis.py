"""Lightweight requirement analysis before specification generation."""
from __future__ import annotations
import re
from dataclasses import dataclass
from dag_codegen.models import ProjectRequest

@dataclass(frozen=True)
class RequirementAnalysis:
    """Normalized signals extracted from a natural-language project request."""
    project_name_hint: str
    route_hints: tuple[tuple[str, str, str], ...]
    mentions_authentication: bool
    mentions_responsive_design: bool
    mentions_reference: bool

class RequirementAnalyzer:
    """Extract planning hints without generating code or imposing a fixed workflow."""
    _ROUTE_RULES = (
        (r"\b(login|log in|sign in)\b", "Login", "/login"),
        (r"\b(sign.?up|register|registration)\b", "Sign Up", "/signup"),
        (r"\b(about|our story)\b", "About", "/about"),
        (r"\b(contact|get in touch)\b", "Contact", "/contact"),
        (r"\b(pricing|plans)\b", "Pricing", "/pricing"),
        (r"\b(dashboard|admin panel)\b", "Dashboard", "/dashboard"),
        (r"\b(courses|course catalog)\b", "Courses", "/courses"),
    )

    def analyze(self, request: ProjectRequest) -> RequirementAnalysis:
        prompt = request.user_prompt.strip()
        lowered = prompt.lower()
        route_hints = []
        seen_routes = set()
        for pattern, name, route in self._ROUTE_RULES:
            if re.search(pattern, lowered) and route not in seen_routes:
                route_hints.append((name, route, f"Requested by prompt match: {name}"))
                seen_routes.add(route)
        words = re.findall(r"[A-Za-z0-9]+", prompt)
        return RequirementAnalysis(
            project_name_hint=" ".join(words[:5]) or "Generated Project",
            route_hints=tuple(route_hints),
            mentions_authentication=bool(re.search(r"\b(auth|authentication|login|log in|sign.?up|register)\b", lowered)),
            mentions_responsive_design=bool(re.search(r"\b(responsive|mobile)\b", lowered)),
            mentions_reference=bool(request.reference_url or request.reference_screenshots),
        )
