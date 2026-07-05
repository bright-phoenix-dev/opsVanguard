"""
OpsVanguard — Agent State & Memory Models
==========================================
Turn-by-turn state logs, memory traces, and tool call records.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ToolCallStatus(str, Enum):
    """Execution status of a tool call."""
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    ERROR = "ERROR"


class ToolCallRecord(BaseModel):
    """Record of a single tool invocation by an agent."""

    tool_name: str = Field(..., description="Name of the tool function called")
    arguments: Dict[str, Any] = Field(
        default_factory=dict, description="Arguments passed to the tool"
    )
    result: Optional[Any] = Field(
        default=None, description="Return value from the tool"
    )
    error: Optional[str] = Field(
        default=None, description="Error message if the tool call failed"
    )
    duration_ms: Optional[float] = Field(
        default=None, description="Execution duration in milliseconds"
    )
    status: ToolCallStatus = Field(
        default=ToolCallStatus.PENDING, description="Execution status"
    )
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
    )


class AgentTurn(BaseModel):
    """A single turn in the agent conversation loop."""

    agent_name: str = Field(..., description="Name of the acting agent")
    role: str = Field(
        ..., description="Message role: 'system', 'user', 'assistant', 'tool'"
    )
    content: Optional[str] = Field(
        default=None, description="Text content of the turn"
    )
    tool_calls: List[ToolCallRecord] = Field(
        default_factory=list,
        description="Tool calls made during this turn",
    )
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
    )


class AgentMemoryTrace(BaseModel):
    """Complete memory trace for an agent across an incident lifecycle."""

    incident_id: str = Field(
        ..., description="Unique identifier of the parent incident"
    )
    agent_name: str = Field(..., description="Agent that owns this trace")
    turns: List[AgentTurn] = Field(
        default_factory=list, description="Ordered list of conversation turns"
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
    )

    def add_turn(self, turn: AgentTurn) -> None:
        """Append a turn and update the timestamp."""
        self.turns.append(turn)
        self.updated_at = datetime.now(timezone.utc)
