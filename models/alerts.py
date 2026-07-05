"""
OpsVanguard — Alert Payload Models
===================================
Pydantic schemas for incoming infrastructure alert signals.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


class AlertSeverity(str, Enum):
    """Severity levels for infrastructure alerts."""
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"
    FATAL = "FATAL"


class AlertPayload(BaseModel):
    """Upstream JSON infrastructure alert signal."""

    severity: AlertSeverity = Field(
        ..., description="Alert severity level"
    )
    source: str = Field(
        ..., description="Originating system or service (e.g., 'prod-db-01')"
    )
    message: str = Field(
        ..., description="Human-readable alert message"
    )
    error_code: Optional[str] = Field(
        default=None, description="Machine-readable error code (e.g., '504')"
    )
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="When the alert was generated (UTC)",
    )
    metadata: Dict[str, Any] = Field(
        default_factory=dict,
        description="Arbitrary key-value metadata from the alerting system",
    )

    def to_context_string(self) -> str:
        """Format the alert as a concise context string for LLM prompts."""
        lines = [
            f"[{self.severity.value}] {self.message}",
            f"Source: {self.source}",
            f"Timestamp: {self.timestamp.isoformat()}",
        ]
        if self.error_code:
            lines.append(f"Error Code: {self.error_code}")
        if self.metadata:
            meta_str = ", ".join(f"{k}={v}" for k, v in self.metadata.items())
            lines.append(f"Metadata: {meta_str}")
        return "\n".join(lines)
