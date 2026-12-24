"""Generic configured agent runtime and pluggable structured-output backends."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from typing import Protocol

from dag_codegen.agents.context import ProjectContext
from dag_codegen.agents.registry import RegisteredTool
from dag_codegen.agents.workspace_tools import WorkspaceToolExecutor
from dag_codegen.models import AgentConfiguration, AgentExecutionResult, DAGNode, TaskStatus, ToolDef


class AgentBackend(Protocol):
    """Backend contract shared by local test doubles and LLM-backed implementations."""
    async def execute(self, configuration: AgentConfiguration, task: DAGNode,
                      project_context: ProjectContext,
                      dependency_outputs: Mapping[str, AgentExecutionResult],
                      tools: Sequence[ToolDef]) -> AgentExecutionResult:
        """Execute one task and return a validated structured result."""


class ConfiguredAgent:
    """One generic runtime agent instance configured for exactly one DAG task."""
    def __init__(self, configuration: AgentConfiguration, task: DAGNode,
                 project_context: ProjectContext,
                 dependency_outputs: Mapping[str, AgentExecutionResult],
                 tools: Sequence[ToolDef], backend: AgentBackend,
                 registered_tools: Sequence[RegisteredTool] = (),
                 workspace_tool_executor: WorkspaceToolExecutor | None = None) -> None:
        self.configuration = configuration
        self.task = task
        self.project_context = project_context
        self.dependency_outputs = dict(dependency_outputs)
        self.tools = list(tools)
        self.registered_tools = list(registered_tools)
        self.tool_handlers = {item.definition.tool_name: item.handler for item in registered_tools}
        self.workspace_tool_executor = workspace_tool_executor
        self._backend = backend

    async def run(self) -> AgentExecutionResult:
        """Execute with timeout and validate identity, paths, and task policy."""
        policy = self.configuration.execution_policy
        try:
            execute_with_tools = getattr(self._backend, "execute_with_tools", None)
            if execute_with_tools is not None:
                result = await asyncio.wait_for(
                    execute_with_tools(
                        self.configuration, self.task, self.project_context,
                        self.dependency_outputs, self.registered_tools,
                    ),
                    timeout=policy.timeout_seconds,
                )
            else:
                result = await asyncio.wait_for(
                    self._backend.execute(
                        self.configuration, self.task, self.project_context,
                        self.dependency_outputs, self.tools,
                    ),
                    timeout=policy.timeout_seconds,
                )
        except TimeoutError as exc:
            raise TimeoutError(
                f"Agent {self.configuration.agent_id} exceeded "
                f"{policy.timeout_seconds} seconds for task {self.task.task_id}"
            ) from exc

        if self.workspace_tool_executor is not None and result.status == TaskStatus.COMPLETED:
            staged = self.workspace_tool_executor.collect_expected_artifacts()
            staged_by_path = {artifact.path: artifact for artifact in staged}
            merged = [
                staged_by_path.pop(artifact.path, artifact)
                for artifact in result.produced_artifacts
            ]
            merged.extend(staged_by_path.values())
            if merged != result.produced_artifacts:
                result = result.model_copy(update={"produced_artifacts": merged})

        if result.task_id != self.task.task_id:
            raise ValueError("Agent result task_id does not match the configured DAG task.")
        if result.agent_id != self.configuration.agent_id:
            raise ValueError("Agent result agent_id does not match the configured agent.")
        if result.metrics.tool_calls > policy.max_tool_calls:
            raise ValueError("Agent result exceeds the configured maximum tool-call count.")
        if result.task_change_proposals and not policy.allow_dag_proposals:
            raise ValueError("This agent is not permitted to propose DAG changes.")
        allowed_paths = set(self.configuration.allowed_write_paths)
        produced_paths = {artifact.path for artifact in result.produced_artifacts}
        unauthorized = sorted(produced_paths - allowed_paths)
        if unauthorized:
            raise ValueError(f"Agent produced unauthorized paths: {unauthorized}")
        if result.status == TaskStatus.COMPLETED:
            missing = sorted(set(self.task.expected_outputs) - produced_paths)
            if missing:
                raise ValueError(f"Completed task omitted expected output artifacts: {missing}")
        return result


class OpenAIAgentBackend:
    """OpenAI backend with bounded function calling and structured final output."""
    def __init__(self, api_key: str, model: str = "gpt-4o-mini") -> None:
        if not api_key.strip():
            raise ValueError("An OpenAI API key is required.")
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:
            raise RuntimeError(
                "Install the optional LLM extra with pip install -e '.[llm]'."
            ) from exc
        self._client = AsyncOpenAI(api_key=api_key)
        self._model = model

    async def execute(self, configuration: AgentConfiguration, task: DAGNode,
                      project_context: ProjectContext,
                      dependency_outputs: Mapping[str, AgentExecutionResult],
                      tools: Sequence[ToolDef]) -> AgentExecutionResult:
        """Fallback structured execution when callable handlers are not supplied."""
        del project_context, dependency_outputs
        tool_notes = [
            f"- {tool.tool_name}: {tool.description}; schema={tool.parameters_schema}"
            for tool in tools
        ]
        prompt = configuration.synthesized_prompt
        if tool_notes:
            prompt += "\n\nAvailable tool descriptions (not executable in this mode):\n"
            prompt += "\n".join(tool_notes)
        response = await self._client.beta.chat.completions.parse(
            model=self._model, temperature=configuration.execution_policy.temperature,
            max_tokens=configuration.execution_policy.max_tokens,
            response_format=AgentExecutionResult,
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": (
                    "Execute the task and return a structured AgentExecutionResult. "
                    f"task_id={task.task_id}; agent_id={configuration.agent_id}. "
                    "Include complete contents of every expected output artifact. "
                    "Do not claim a tool was executed unless it actually was."
                )},
            ],
        )
        message = response.choices[0].message
        if message.refusal:
            raise ValueError(f"Agent execution was refused: {message.refusal}")
        if message.parsed is None:
            raise ValueError("The model returned no parsed agent execution result.")
        return message.parsed

    async def execute_with_tools(
        self, configuration: AgentConfiguration, task: DAGNode,
        project_context: ProjectContext,
        dependency_outputs: Mapping[str, AgentExecutionResult],
        registered_tools: Sequence[RegisteredTool],
    ) -> AgentExecutionResult:
        """Run a bounded OpenAI function-call loop and dispatch only allow-listed handlers."""
        del project_context, dependency_outputs
        policy = configuration.execution_policy
        callable_tools = [item for item in registered_tools if item.handler is not None]
        tool_schemas = [
            {"type": "function", "function": {
                "name": item.definition.tool_name,
                "description": item.definition.description,
                "parameters": item.definition.parameters_schema,
            }}
            for item in callable_tools
        ]
        handlers = {item.definition.tool_name: item.handler for item in callable_tools}
        messages: list[dict[str, object]] = [
            {"role": "system", "content": configuration.synthesized_prompt},
            {"role": "user", "content": (
                f"Execute task {task.task_id} for agent {configuration.agent_id}. "
                "Use the provided tools to read inputs and stage every expected output. "
                "Return the final result using the required structured schema."
            )},
        ]
        calls_used = 0
        while tool_schemas:
            response = await self._client.chat.completions.create(
                model=self._model, temperature=policy.temperature,
                max_tokens=policy.max_tokens, messages=messages,
                tools=tool_schemas, tool_choice="auto",
            )
            message = response.choices[0].message
            if not message.tool_calls:
                messages.append(message.model_dump(exclude_none=True))
                break
            messages.append(message.model_dump(exclude_none=True))
            for call in message.tool_calls:
                calls_used += 1
                if calls_used > policy.max_tool_calls:
                    raise ValueError("Agent exceeded the configured maximum tool-call count.")
                handler = handlers.get(call.function.name)
                if handler is None:
                    output: dict[str, object] = {"error": "Tool is not allow-listed."}
                else:
                    try:
                        arguments = json.loads(call.function.arguments)
                        if not isinstance(arguments, dict):
                            raise ValueError("Tool arguments must be a JSON object.")
                        value = await asyncio.to_thread(handler, **arguments)
                        output = {"result": value}
                    except Exception as exc:  # noqa: BLE001 - bounded tool errors are model-visible
                        output = {"error": f"{type(exc).__name__}: {exc}"}
                messages.append({
                    "role": "tool", "tool_call_id": call.id,
                    "content": json.dumps(output, ensure_ascii=False),
                })
        final_response = await self._client.beta.chat.completions.parse(
            model=self._model, temperature=policy.temperature,
            max_tokens=policy.max_tokens, response_format=AgentExecutionResult,
            messages=messages,
        )
        final_message = final_response.choices[0].message
        if final_message.refusal:
            raise ValueError(f"Agent execution was refused: {final_message.refusal}")
        if final_message.parsed is None:
            raise ValueError("The model returned no parsed structured execution result.")
        result = final_message.parsed
        return result.model_copy(update={
            "metrics": result.metrics.model_copy(update={"tool_calls": calls_used})
        })
