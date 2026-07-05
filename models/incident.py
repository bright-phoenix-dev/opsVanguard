"""
OpsVanguard — Incident Lifecycle Model
========================================
Tracks an incident from alert reception through remediation and closure.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from models.alerts import AlertPayload


class IncidentStatus(str, Enum):
    """Status transitions for an incident lifecycle."""
    RECEIVED = "RECEIVED"
    ANALYZING = "ANALYZING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    REMEDIATED = "REMEDIATED"
    CLOSED = "CLOSED"
    FAILED = "FAILED"


class TimelineEntry(BaseModel):
    """A timestamped entry in the incident timeline."""

    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
    )
    status: IncidentStatus
    agent: Optional[str] = Field(
        default=None, description="Agent responsible for this transition"
    )
    message: str = Field(..., description="Description of what happened")
    details: Optional[Dict[str, Any]] = Field(default=None)


class AnalysisResult(BaseModel):
    """Structured output from a specialist agent's analysis."""

    agent_name: str
    summary: str
    findings: List[str] = Field(default_factory=list)
    raw_data: Optional[Dict[str, Any]] = Field(default=None)
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
    )


class RemediationPlan(BaseModel):
    """A proposed remediation action."""

    title: str
    description: str
    script: Optional[str] = Field(
        default=None, description="Generated remediation script or SQL patch"
    )
    risk_level: str = Field(
        default="MEDIUM", description="LOW, MEDIUM, HIGH, CRITICAL"
    )
    knowledge_base_refs: List[str] = Field(
        default_factory=list,
        description="Runbook files consulted during generation",
    )
    safety_validated: bool = Field(default=False)


class Incident(BaseModel):
    """Full incident entity tracking the lifecycle from alert to closure."""

    id: str = Field(
        default_factory=lambda: f"INC-{uuid.uuid4().hex[:12].upper()}",
        description="Unique incident identifier",
    )
    alert: AlertPayload
    status: IncidentStatus = Field(default=IncidentStatus.RECEIVED)
    investigation_plan: Optional[str] = Field(
        default=None,
        description="Chain-of-Thought investigation plan from the orchestrator",
    )
    analysis_results: List[AnalysisResult] = Field(default_factory=list)
    remediation_plan: Optional[RemediationPlan] = Field(default=None)
    root_cause_summary: Optional[str] = Field(default=None)
    approval_status: Optional[str] = Field(default=None)
    approved_by: Optional[str] = Field(default=None)
    timeline: List[TimelineEntry] = Field(default_factory=list)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
    )
    resolved_at: Optional[datetime] = Field(default=None)

    def add_timeline_entry(
        self,
        status: IncidentStatus,
        message: str,
        agent: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Add a new timeline entry and update the incident status."""
        self.status = status
        self.timeline.append(
            TimelineEntry(
                status=status,
                agent=agent,
                message=message,
                details=details,
            )
        )
        if status in (IncidentStatus.REMEDIATED, IncidentStatus.CLOSED):
            self.resolved_at = datetime.now(timezone.utc)

    def to_summary_dict(self) -> Dict[str, Any]:
        """Return a concise summary for API responses."""
        return {
            "id": self.id,
            "status": self.status.value,
            "severity": self.alert.severity.value,
            "source": self.alert.source,
            "message": self.alert.message,
            "root_cause": self.root_cause_summary,
            "created_at": self.created_at.isoformat(),
            "resolved_at": self.resolved_at.isoformat() if self.resolved_at else None,
            "timeline_length": len(self.timeline),
        }
