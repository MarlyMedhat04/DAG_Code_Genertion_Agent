"""Reusable capability and tool catalogs; entries are not agent roles."""
from __future__ import annotations
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any
from dag_codegen.models import CapabilityDef, ToolDef

class RegistryError(ValueError):
    """Raised when a task requests an unknown or ambiguous capability/tool."""

@dataclass(frozen=True)
class RegisteredTool:
    """Tool metadata paired with an optional execution handler."""
    definition: ToolDef
    handler: Callable[..., Any] | None = None

class CapabilityRegistry:
    """Stores reusable atomic capability definitions."""
    def __init__(self, capabilities: Iterable[CapabilityDef] = ()) -> None:
        self._items: dict[str, CapabilityDef] = {}
        for capability in capabilities:
            self.register(capability)

    def register(self, capability: CapabilityDef) -> None:
        if capability.capability_id in self._items:
            raise RegistryError(f"Capability already registered: {capability.capability_id}")
        self._items[capability.capability_id] = capability

    def resolve(self, capability_ids: Iterable[str]) -> list[CapabilityDef]:
        requested = list(dict.fromkeys(capability_ids))
        missing = sorted(set(requested) - self._items.keys())
        if missing:
            raise RegistryError(f"Unknown required capabilities: {missing}")
        return [self._items[item] for item in requested]

    def __contains__(self, capability_id: str) -> bool:
        return capability_id in self._items

    @classmethod
    def with_project_defaults(cls) -> CapabilityRegistry:
        """Create reusable skill fragments referenced by the Phase 3 planner."""
        return cls([
            CapabilityDef(
                capability_id="design_system_authoring",
                description="Translate a supplied design system into reusable styling artifacts.",
                prompt_fragment="Apply declared design tokens consistently. Preserve accessible contrast, responsive behavior, and reusable styling.",
                verification_hints=["All declared design tokens are represented."],
            ),
            CapabilityDef(
                capability_id="reusable_component_authoring",
                description="Create a reusable, typed software component from its specification.",
                prompt_fragment="Implement only the component described by this task. Prefer clear typed interfaces, composability, accessibility, and existing project conventions.",
                verification_hints=["The component exposes a clear typed interface."],
            ),
            CapabilityDef(
                capability_id="route_page_authoring",
                description="Implement one route using its page specification and shared context.",
                prompt_fragment="Implement only the requested route. Use the shared design system and declared dependencies; do not invent server-side behavior.",
                verification_hints=["The requested route is represented by the output artifact."],
            ),
            CapabilityDef(
                capability_id="application_integration",
                description="Integrate completed project artifacts and verify their inventory.",
                prompt_fragment="Integrate only completed dependency artifacts. Preserve their contents unless the task explicitly authorizes a change.",
                verification_hints=["Every required dependency artifact is accounted for."],
            ),
        ])

class ToolRegistry:
    """Allow-listed tool catalog selected by task requirements and capability defaults."""
    def __init__(self, tools: Iterable[RegisteredTool] = ()) -> None:
        self._items: dict[str, RegisteredTool] = {}
        for item in tools:
            self.register(item)

    def register(self, tool: RegisteredTool) -> None:
        name = tool.definition.tool_name
        if name in self._items:
            raise RegistryError(f"Tool already registered: {name}")
        self._items[name] = tool

    def resolve(self, tool_names: Iterable[str]) -> list[RegisteredTool]:
        requested = list(dict.fromkeys(tool_names))
        missing = sorted(set(requested) - self._items.keys())
        if missing:
            raise RegistryError(f"Unknown required tools: {missing}")
        return [self._items[name] for name in requested]

    def definitions(self, tool_names: Iterable[str]) -> list[ToolDef]:
        return [item.definition for item in self.resolve(tool_names)]

    def __contains__(self, tool_name: str) -> bool:
        return tool_name in self._items
