"""Generic configured agent runtime and pluggable structured-output backends."""
from __future__ import annotations
import asyncio
from collections.abc import Mapping, Sequence
from typing import Protocol
from dag_codegen.agents.context import ProjectContext
from dag_codegen.models import AgentConfiguration, AgentExecutionResult, DAGNode, TaskStatus, ToolDef
from dag_codegen.agents.registry import RegisteredTool
from dag_codegen.agents.registry import RegisteredTool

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
                 registered_tools: Sequence[RegisteredTool] = ()) -> None:
        self.configuration = configuration
        self.task = task
        self.project_context = project_context
        self.dependency_outputs = dict(dependency_outputs)
        self.tools = list(tools)
        self.registered_tools = list(registered_tools)
        self.tool_handlers = {item.definition.tool_name: item.handler for item in registered_tools}
        self._backend = backend

    async def run(self) -> AgentExecutionResult:
        """Execute with timeout and validate identity, output paths, and policy limits."""
        policy = self.configuration.execution_policy
        try:
            result = await asyncio.wait_for(
                self._backend.execute(self.configuration, self.task, self.project_context,
                                      self.dependency_outputs, self.tools),
                timeout=policy.timeout_seconds,
            )
        except TimeoutError as exc:
            raise TimeoutError(
                f"Agent {self.configuration.agent_id} exceeded {policy.timeout_seconds} seconds "
                f"for task {self.task.task_id}"
            ) from exc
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
    """Optional OpenAI structured-output backend for the generic agent runtime."""
    def __init__(self, api_key: str, model: str = "gpt-4o-mini") -> None:
        if not api_key.strip():
            raise ValueError("An OpenAI API key is required.")
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:
            raise RuntimeError("Install the optional LLM extra with pip install -e '.[llm]'.") from exc
        self._client = AsyncOpenAI(api_key=api_key)
        self._model = model

    async def execute(self, configuration: AgentConfiguration, task: DAGNode,
                      project_context: ProjectContext,
                      dependency_outputs: Mapping[str, AgentExecutionResult],
                      tools: Sequence[ToolDef]) -> AgentExecutionResult:
        del project_context, dependency_outputs
        tool_notes = [f"- {t.tool_name}: {t.description}; schema={t.parameters_schema}" for t in tools]
        system_prompt = configuration.synthesized_prompt
        if tool_notes:
            system_prompt += "

Permitted tool catalog (metadata only):
" + "
".join(tool_notes)
        response = await self._client.beta.chat.completions.parse(
            model=self._model, temperature=configuration.execution_policy.temperature,
            max_tokens=configuration.execution_policy.max_tokens,
            response_format=AgentExecutionResult,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": (
                    "Execute the task and return a structured AgentExecutionResult. "
                    f"task_id={task.task_id}; agent_id={configuration.agent_id}. "
                    "Include the complete contents of every expected output artifact. "
                    "Do not claim tools were executed; the listed tool catalog is metadata "
                    "until a tool-execution adapter is connected."
                )},
            ],
        )
        message = response.choices[0].message
        if message.refusal:
            raise ValueError(f"Agent execution was refused: {message.refusal}")
        if message.parsed is None:
            raise ValueError("The model returned no parsed agent execution result.")
        return message.parsed
