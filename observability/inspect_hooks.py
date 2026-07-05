"""
OpsVanguard — Inspect Hooks
==============================
Non-blocking observability hooks that intercept agent tool calls
and LLM interactions, pushing structured JSON execution updates
to the MongoDB log repository.

All writes are fire-and-forget via asyncio.create_task to avoid
blocking the agent's critical path.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from models.agent_state import ToolCallRecord, ToolCallStatus, AgentTurn

logger = logging.getLogger("opsvanguard.observability.hooks")


class InspectHook:
    """
    Read-only, non-blocking observability interceptor.
    Automatically logs structured JSON for every tool call and LLM
    interaction to the MongoDB observability collection.
    """

    def __init__(self, mongo_client: Any) -> None:
        """
        Args:
            mongo_client: MongoDBClient instance for persisting logs.
        """
        self._mongo = mongo_client
        self._pending_tasks: List[asyncio.Task] = []

    def _fire_and_forget(self, coro: Any) -> None:
        """Schedule a coroutine without blocking the caller."""
        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(self._safe_execute(coro))
            self._pending_tasks.append(task)
            # Clean up completed tasks periodically
            self._pending_tasks = [t for t in self._pending_tasks if not t.done()]
        except RuntimeError:
            logger.warning("No running event loop; skipping observability log")

    async def _safe_execute(self, coro: Any) -> None:
        """Execute a coroutine with error suppression."""
        try:
            await coro
        except Exception as exc:
            logger.warning("Observability hook failed (non-fatal): %s", exc)

    async def on_tool_call_start(
        self,
        agent_name: str,
        tool_name: str,
        arguments: Dict[str, Any],
        incident_id: str,
    ) -> None:
        """
        Called when an agent begins executing a tool.
        Non-blocking — fires and forgets the MongoDB write.
        """
        event = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "incident_id": incident_id,
            "agent": agent_name,
            "event_type": "tool_call_start",
            "payload": {
                "tool_name": tool_name,
                "arguments": _safe_serialize(arguments),
            },
        }
        logger.info(
            "[INSPECT] %s.%s started | incident=%s",
            agent_name, tool_name, incident_id,
        )
        self._fire_and_forget(
            self._mongo.insert_document("observability_events", event)
        )

    async def on_tool_call_end(
        self,
        agent_name: str,
        tool_name: str,
        result: Any,
        duration_ms: float,
        incident_id: str,
        status: str = "SUCCESS",
        error: Optional[str] = None,
    ) -> None:
        """
        Called when a tool call completes (success or failure).
        Non-blocking — fires and forgets the MongoDB write.
        """
        event = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "incident_id": incident_id,
            "agent": agent_name,
            "event_type": "tool_call_end",
            "payload": {
                "tool_name": tool_name,
                "duration_ms": round(duration_ms, 2),
                "status": status,
                "result_preview": _truncate_result(result),
                "error": error,
            },
        }
        logger.info(
            "[INSPECT] %s.%s completed in %.1fms [%s] | incident=%s",
            agent_name, tool_name, duration_ms, status, incident_id,
        )

        # Also persist as a ToolCallRecord
        record = ToolCallRecord(
            tool_name=tool_name,
            arguments={},
            result=_truncate_result(result),
            error=error,
            duration_ms=duration_ms,
            status=ToolCallStatus.SUCCESS if status == "SUCCESS" else ToolCallStatus.ERROR,
        )

        self._fire_and_forget(
            self._mongo.insert_document("observability_events", event)
        )
        self._fire_and_forget(
            self._mongo.log_tool_call(incident_id, record)
        )

    async def on_llm_call(
        self,
        agent_name: str,
        messages_count: int,
        response_preview: str,
        incident_id: str,
        model: str = "",
        duration_ms: float = 0.0,
    ) -> None:
        """
        Called after an LLM completion returns.
        Non-blocking — fires and forgets.
        """
        event = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "incident_id": incident_id,
            "agent": agent_name,
            "event_type": "llm_call",
            "payload": {
                "model": model,
                "messages_count": messages_count,
                "response_preview": response_preview[:500],
                "duration_ms": round(duration_ms, 2),
            },
        }
        logger.info(
            "[INSPECT] %s LLM call (%d msgs, %.1fms) | incident=%s",
            agent_name, messages_count, duration_ms, incident_id,
        )
        self._fire_and_forget(
            self._mongo.insert_document("observability_events", event)
        )

    async def on_state_transition(
        self,
        incident_id: str,
        from_status: str,
        to_status: str,
        agent_name: str,
        message: str,
    ) -> None:
        """Log an incident state transition."""
        event = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "incident_id": incident_id,
            "agent": agent_name,
            "event_type": "state_transition",
            "payload": {
                "from_status": from_status,
                "to_status": to_status,
                "message": message,
            },
        }
        logger.info(
            "[INSPECT] %s → %s | %s | incident=%s",
            from_status, to_status, message, incident_id,
        )
        self._fire_and_forget(
            self._mongo.insert_document("observability_events", event)
        )

    async def flush(self) -> None:
        """Wait for all pending observability writes to complete."""
        if self._pending_tasks:
            await asyncio.gather(*self._pending_tasks, return_exceptions=True)
            self._pending_tasks.clear()


def _safe_serialize(obj: Any) -> Any:
    """Ensure an object is JSON-serializable."""
    try:
        json.dumps(obj)
        return obj
    except (TypeError, ValueError):
        return str(obj)


def _truncate_result(result: Any, max_len: int = 1000) -> Any:
    """Truncate large results for storage."""
    if result is None:
        return None
    s = str(result)
    if len(s) > max_len:
        return s[:max_len] + f"... [truncated, total {len(s)} chars]"
    return result
