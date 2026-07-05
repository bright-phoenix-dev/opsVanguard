"""
OpsVanguard — Base Agent
=========================
Abstract base class for all specialist agents.
Provides the shared LLM client (AsyncOpenAI → NVIDIA NIM),
tool registration/dispatch, observability hook integration,
and structured error handling with retry.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from abc import ABC, abstractmethod
from typing import Any, Callable, Coroutine, Dict, List, Optional

from openai import AsyncOpenAI

from config import Settings
from models.agent_state import AgentTurn, ToolCallRecord, ToolCallStatus
from observability.inspect_hooks import InspectHook

logger = logging.getLogger("opsvanguard.agents.base")

# Type alias for async tool functions
ToolFunction = Callable[..., Coroutine[Any, Any, Any]]


class BaseAgent(ABC):
    """
    Abstract base for all OpsVanguard agents.

    Subclasses must:
    - Set `name` and `system_prompt`
    - Register tool functions via `register_tool()`
    - Implement `get_tool_definitions()` returning OpenAI-format tool specs
    """

    def __init__(
        self,
        settings: Settings,
        inspect_hook: InspectHook,
    ) -> None:
        self.settings = settings
        self.inspect_hook = inspect_hook
        self._llm_client = AsyncOpenAI(
            api_key=settings.NVIDIA_API_KEY,
            base_url=settings.NVIDIA_BASE_URL,
        )
        self._tool_registry: Dict[str, ToolFunction] = {}
        self._max_retries = 3
        self._retry_base_delay = 1.0

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique agent identifier."""
        ...

    @property
    @abstractmethod
    def system_prompt(self) -> str:
        """System prompt defining the agent's role and capabilities."""
        ...

    @abstractmethod
    def get_tool_definitions(self) -> List[Dict[str, Any]]:
        """Return OpenAI-format tool/function definitions for this agent."""
        ...

    def register_tool(self, name: str, func: ToolFunction) -> None:
        """Register a tool function by name."""
        self._tool_registry[name] = func
        logger.debug("Agent '%s' registered tool: %s", self.name, name)

    # ── LLM Chat with Tool Calling ────────────────────────────────────

    async def chat(
        self,
        messages: List[Dict[str, Any]],
        incident_id: str,
        max_tool_rounds: int = 5,
    ) -> str:
        """
        Run a multi-turn chat with the LLM, automatically dispatching
        tool calls and feeding results back until the LLM produces
        a final text response.

        Args:
            messages: Conversation messages (excluding system prompt).
            incident_id: Incident ID for observability logging.
            max_tool_rounds: Maximum rounds of tool calling before forcing stop.

        Returns:
            The final text response from the LLM.
        """
        full_messages = [{"role": "system", "content": self.system_prompt}] + messages
        tool_defs = self.get_tool_definitions()

        for round_num in range(max_tool_rounds):
            start_time = time.monotonic()

            completion = await self._call_llm_with_retry(
                full_messages,
                tools=tool_defs if tool_defs else None,
            )
            duration_ms = (time.monotonic() - start_time) * 1000

            choice = completion.choices[0]
            assistant_message = choice.message

            # Log the LLM call
            response_text = assistant_message.content or ""
            await self.inspect_hook.on_llm_call(
                agent_name=self.name,
                messages_count=len(full_messages),
                response_preview=response_text[:300],
                incident_id=incident_id,
                model=self.settings.NVIDIA_MODEL,
                duration_ms=duration_ms,
            )

            # If no tool calls, we have a final response
            if not assistant_message.tool_calls:
                # Log the agent turn
                turn = AgentTurn(
                    agent_name=self.name,
                    role="assistant",
                    content=response_text,
                )
                await self.inspect_hook._mongo.log_agent_turn(incident_id, turn)
                return response_text

            # Process tool calls
            # Append assistant message with tool calls to conversation
            full_messages.append(
                {
                    "role": "assistant",
                    "content": assistant_message.content,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.function.name,
                                "arguments": tc.function.arguments,
                            },
                        }
                        for tc in assistant_message.tool_calls
                    ],
                }
            )

            for tool_call in assistant_message.tool_calls:
                tool_name = tool_call.function.name
                try:
                    arguments = json.loads(tool_call.function.arguments)
                except json.JSONDecodeError:
                    arguments = {}

                # Execute the tool with observability
                result = await self.execute_tool(
                    tool_name, arguments, incident_id
                )

                # Append tool result to conversation
                full_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": json.dumps(result) if not isinstance(result, str) else result,
                    }
                )

        # Exhausted tool rounds — ask for final summary
        full_messages.append(
            {
                "role": "user",
                "content": "Please provide your final analysis summary based on all the tool results gathered so far.",
            }
        )
        completion = await self._call_llm_with_retry(full_messages, tools=None)
        return completion.choices[0].message.content or ""

    # ── Tool Execution ────────────────────────────────────────────────

    async def execute_tool(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        incident_id: str,
    ) -> Any:
        """
        Dispatch a tool call to the registered function with full
        observability logging.
        """
        if tool_name not in self._tool_registry:
            error_msg = f"Tool '{tool_name}' not registered on agent '{self.name}'"
            logger.error(error_msg)
            return {"error": error_msg}

        # Log tool call start
        await self.inspect_hook.on_tool_call_start(
            agent_name=self.name,
            tool_name=tool_name,
            arguments=arguments,
            incident_id=incident_id,
        )

        start_time = time.monotonic()
        try:
            func = self._tool_registry[tool_name]
            result = await func(**arguments)
            duration_ms = (time.monotonic() - start_time) * 1000

            # Log tool call success
            await self.inspect_hook.on_tool_call_end(
                agent_name=self.name,
                tool_name=tool_name,
                result=result,
                duration_ms=duration_ms,
                incident_id=incident_id,
                status="SUCCESS",
            )
            return result

        except Exception as exc:
            duration_ms = (time.monotonic() - start_time) * 1000
            error_msg = f"{type(exc).__name__}: {exc}"
            logger.error(
                "Tool '%s' failed on agent '%s': %s",
                tool_name, self.name, error_msg,
            )

            # Log tool call failure
            await self.inspect_hook.on_tool_call_end(
                agent_name=self.name,
                tool_name=tool_name,
                result=None,
                duration_ms=duration_ms,
                incident_id=incident_id,
                status="ERROR",
                error=error_msg,
            )
            return {"error": error_msg}

    # ── LLM Call with Retry ───────────────────────────────────────────

    async def _call_llm_with_retry(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> Any:
        """Call the LLM with exponential backoff retry."""
        last_error: Optional[Exception] = None

        for attempt in range(self._max_retries):
            try:
                kwargs: Dict[str, Any] = {
                    "model": self.settings.NVIDIA_MODEL,
                    "messages": messages,
                    "temperature": self.settings.NVIDIA_TEMPERATURE,
                    "max_tokens": self.settings.NVIDIA_MAX_TOKENS,
                }
                if tools:
                    kwargs["tools"] = tools
                    kwargs["tool_choice"] = "auto"

                return await self._llm_client.chat.completions.create(**kwargs)

            except Exception as exc:
                last_error = exc
                if attempt < self._max_retries - 1:
                    delay = self._retry_base_delay * (2 ** attempt)
                    logger.warning(
                        "LLM call attempt %d/%d failed: %s. Retrying in %.1fs...",
                        attempt + 1, self._max_retries, exc, delay,
                    )
                    await asyncio.sleep(delay)

        raise RuntimeError(
            f"LLM call failed after {self._max_retries} attempts: {last_error}"
        ) from last_error
