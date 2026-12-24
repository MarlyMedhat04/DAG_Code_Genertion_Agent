"""Dynamic agent factory: synthesize one runtime configuration per DAG task."""
from __future__ import annotations

from collections.abc import Mapping
from uuid import uuid4

from dag_codegen.agents.context import ProjectContext
from dag_codegen.agents.prompt_builder import DynamicPromptBuilder
from dag_codegen.agents.registry import CapabilityRegistry, RegisteredTool, ToolRegistry
from dag_codegen.agents.runtime import AgentBackend, ConfiguredAgent
from dag_codegen.agents.workspace_tools import WorkspaceToolExecutor
from dag_codegen.models import (
    AgentConfiguration, AgentExecutionResult, DAGNode, ExecutionPolicy, ToolDef,
)
from dag_codegen.workspace.manager import WorkspaceManager
from dag_codegen.workspace.store import ArtifactStore


class DynamicAgentFactory:
    """Resolve capabilities/tools and instantiate a generic task-scoped agent."""

    def __init__(
        self,
        backend: AgentBackend,
        capability_registry: CapabilityRegistry | None = None,
        tool_registry: ToolRegistry | None = None,
        prompt_builder: DynamicPromptBuilder | None = None,
        default_policy: ExecutionPolicy | None = None,
        workspace_manager: WorkspaceManager | None = None,
    ) -> None:
        self._backend = backend
        self._capabilities = capability_registry or CapabilityRegistry.with_project_defaults()
        self._tools = tool_registry or ToolRegistry()
        self._prompt_builder = prompt_builder or DynamicPromptBuilder()
        self._default_policy = default_policy or ExecutionPolicy()
        self._workspace_manager = workspace_manager

    async def create_agent(
        self,
        task: DAGNode,
        project_context: ProjectContext,
        dependency_outputs: Mapping[str, AgentExecutionResult],
    ) -> ConfiguredAgent:
        """Create a unique generic agent after verifying prerequisite results."""
        missing = sorted(set(task.dependencies) - dependency_outputs.keys())
        if missing:
            raise ValueError(f"Cannot create agent before dependencies complete: {missing}")
        mismatched = sorted(
            task_id for task_id in task.dependencies
            if dependency_outputs[task_id].task_id != task_id
        )
        if mismatched:
            raise ValueError(f"Dependency result keys do not match task IDs: {mismatched}")
        invalid = sorted(
            task_id for task_id in task.dependencies
            if dependency_outputs[task_id].status.value != "completed"
        )
        if invalid:
            raise ValueError(f"Dependency outputs are not successful for tasks: {invalid}")

        resolved_dependencies = {
            task_id: dependency_outputs[task_id] for task_id in task.dependencies
        }
        capabilities = self._capabilities.resolve(task.required_capabilities)
        tool_names = list(task.required_tools)
        for capability in capabilities:
            tool_names.extend(capability.default_tools)

        workspace_executor = None
        workspace_tool_names = {
            "read_workspace_file", "write_workspace_file", "list_workspace_files"
        }
        registry_names = [
            name for name in tool_names
            if self._workspace_manager is None or name not in workspace_tool_names
        ]
        registered_tools = self._tools.resolve(registry_names)
        if self._workspace_manager is not None:
            store = ArtifactStore(self._workspace_manager, project_context.project_id)
            dependency_artifacts = {
                artifact.path: artifact.content
                for result in resolved_dependencies.values()
                for artifact in result.produced_artifacts
            }
            workspace_executor = WorkspaceToolExecutor(
                self._workspace_manager, store, task, dependency_artifacts
            )
            workspace_registered = workspace_executor.registered_tools()
            existing_names = {item.definition.tool_name for item in registered_tools}
            collisions = existing_names & {
                item.definition.tool_name for item in workspace_registered
            }
            if collisions:
                raise ValueError(f"Workspace tool names conflict with registered tools: {sorted(collisions)}")
            registered_tools.extend(workspace_registered)

        tool_definitions: list[ToolDef] = [item.definition for item in registered_tools]
        allowed_paths = task.owned_paths or task.expected_outputs
        dependency_refs = [
            artifact.path
            for result in resolved_dependencies.values()
            for artifact in result.produced_artifacts
        ]
        configuration = AgentConfiguration(
            agent_id=f"agent_{uuid4().hex[:12]}",
            task_id=task.task_id,
            synthesized_prompt=self._prompt_builder.build(
                task, project_context, resolved_dependencies, capabilities, tool_definitions
            ),
            selected_capabilities=[item.capability_id for item in capabilities],
            selected_tools=[item.tool_name for item in tool_definitions],
            context_summary=project_context.prompt_summary(),
            dependency_artifact_refs=list(dict.fromkeys(dependency_refs)),
            allowed_write_paths=allowed_paths,
            constraints=[
                "Execute only the configured task objective.",
                "Do not modify paths outside allowed_write_paths.",
                "Use dependency outputs only after successful completion.",
                "Return every expected output as a structured artifact.",
                "Workspace writes are staged and committed only after task success.",
            ],
            execution_policy=self._default_policy,
        )
        return ConfiguredAgent(
            configuration,
            task,
            project_context,
            resolved_dependencies,
            tool_definitions,
            self._backend,
            registered_tools=registered_tools,
            workspace_tool_executor=workspace_executor,
        )
