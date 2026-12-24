"""Runtime construction of task-specific agents without fixed role classes."""
from dag_codegen.agents.context import ProjectContext
from dag_codegen.agents.factory import DynamicAgentFactory
from dag_codegen.agents.prompt_builder import DynamicPromptBuilder
from dag_codegen.agents.registry import CapabilityRegistry, ToolRegistry
from dag_codegen.agents.runtime import AgentBackend, ConfiguredAgent, OpenAIAgentBackend
from dag_codegen.agents.workspace_tools import WorkspaceToolExecutor

__all__ = [
    "AgentBackend",
    "CapabilityRegistry",
    "ConfiguredAgent",
    "DynamicAgentFactory",
    "DynamicPromptBuilder",
    "OpenAIAgentBackend",
    "ProjectContext",
    "ToolRegistry",
    "WorkspaceToolExecutor",
]
