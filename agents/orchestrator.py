"""
OpsVanguard — Orchestrator Agent
===================================
The Primary Coordinator: centralized state machine loop that receives
upstream infrastructure alerts, utilizes Chain-of-Thought planning,
delegates sub-tasks to specialist agents, and unifies results.

State Machine:
    RECEIVED → ANALYZING → AWAITING_APPROVAL → APPROVED → REMEDIATED → CLOSED
                                              ↘ REJECTED → CLOSED
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from agents.base import BaseAgent
from agents.log_analytics import LogAnalyticsAgent
from agents.sql_inspector import SQLInspectorAgent
from agents.remediation import RemediationAgent
from config import Settings
from database.mongo_client import MongoDBClient
from models.alerts import AlertPayload
from models.incident import (
    AnalysisResult,
    Incident,
    IncidentStatus,
    RemediationPlan,
)
from observability.hitl_gateway import HITLGateway
from observability.inspect_hooks import InspectHook

logger = logging.getLogger("opsvanguard.agents.orchestrator")


class OrchestratorAgent(BaseAgent):
    """
    The Coordinator — centralized state machine orchestrating the
    full incident lifecycle from alert intake to remediation.
    """

    def __init__(
        self,
        settings: Settings,
        inspect_hook: InspectHook,
        mongo_client: MongoDBClient,
        log_agent: LogAnalyticsAgent,
        sql_agent: SQLInspectorAgent,
        remediation_agent: RemediationAgent,
        hitl_gateway: HITLGateway,
    ) -> None:
        super().__init__(settings, inspect_hook)
        self._mongo = mongo_client
        self._log_agent = log_agent
        self._sql_agent = sql_agent
        self._remediation_agent = remediation_agent
        self._hitl = hitl_gateway

    @property
    def name(self) -> str:
        return "OrchestratorAgent"

    @property
    def system_prompt(self) -> str:
        return (
            "You are the OpsVanguard Orchestrator — a senior incident commander for IT infrastructure. "
            "Your role is to coordinate the investigation and remediation of infrastructure incidents.\n\n"
            "When you receive an alert, you must:\n"
            "1. Analyze the alert to understand its severity and likely impact\n"
            "2. Create an investigation plan using Chain-of-Thought reasoning\n"
            "3. The specialist agents will be called to gather evidence\n"
            "4. Synthesize all findings into a root cause analysis\n"
            "5. Recommend remediation actions\n\n"
            "Your responses should be structured, clear, and action-oriented. "
            "Always explain your reasoning step by step."
        )

    def get_tool_definitions(self) -> List[Dict[str, Any]]:
        # The orchestrator doesn't use tool calling directly — it drives
        # specialist agents via their high-level entry points
        return []

    # ── Main Incident Processing Pipeline ─────────────────────────────

    async def process_alert(self, alert: AlertPayload) -> Incident:
        """
        Full incident lifecycle:
        RECEIVED → ANALYZING → AWAITING_APPROVAL → APPROVED/REJECTED → REMEDIATED → CLOSED
        """
        # ── Step 1: Initialize Incident ───────────────────────────────
        incident = Incident(alert=alert)
        incident.add_timeline_entry(
            status=IncidentStatus.RECEIVED,
            message=f"Alert received: {alert.message}",
            agent=self.name,
        )

        logger.info(
            "═══════════════════════════════════════════════════════════"
        )
        logger.info("  INCIDENT %s — Processing started", incident.id)
        logger.info("  Alert: %s", alert.message[:80])
        logger.info("  Severity: %s | Source: %s", alert.severity.value, alert.source)
        logger.info(
            "═══════════════════════════════════════════════════════════"
        )

        # Persist initial incident
        await self._mongo.store_incident(incident.model_dump(mode="json"))
        await self.inspect_hook.on_state_transition(
            incident.id, "NONE", "RECEIVED", self.name,
            f"New incident from {alert.source}",
        )

        try:
            # ── Step 2: Chain-of-Thought Planning ─────────────────────
            investigation_plan = await self._generate_investigation_plan(
                alert, incident.id
            )
            incident.investigation_plan = investigation_plan
            incident.add_timeline_entry(
                status=IncidentStatus.ANALYZING,
                message="Investigation plan generated, delegating to specialists",
                agent=self.name,
                details={"plan_preview": investigation_plan[:300]},
            )
            await self._update_incident(incident)
            await self.inspect_hook.on_state_transition(
                incident.id, "RECEIVED", "ANALYZING", self.name,
                "Investigation plan created",
            )

            # ── Step 3: Delegate to Specialist Agents ─────────────────
            alert_context = alert.to_context_string()

            # 3a: Log Analytics
            logger.info("[%s] Delegating to LogAnalyticsAgent...", incident.id)
            log_analysis = await self._log_agent.analyze_logs(
                alert_context, incident.id
            )
            incident.analysis_results.append(
                AnalysisResult(
                    agent_name=self._log_agent.name,
                    summary=log_analysis[:500],
                    findings=self._extract_findings(log_analysis),
                )
            )
            incident.add_timeline_entry(
                status=IncidentStatus.ANALYZING,
                message="Log analysis completed",
                agent=self._log_agent.name,
            )
            await self._update_incident(incident)

            # 3b: SQL Infrastructure Inspection
            logger.info("[%s] Delegating to SQLInspectorAgent...", incident.id)
            sql_analysis = await self._sql_agent.inspect_infrastructure(
                alert_context, incident.id
            )
            incident.analysis_results.append(
                AnalysisResult(
                    agent_name=self._sql_agent.name,
                    summary=sql_analysis[:500],
                    findings=self._extract_findings(sql_analysis),
                )
            )
            incident.add_timeline_entry(
                status=IncidentStatus.ANALYZING,
                message="Infrastructure inspection completed",
                agent=self._sql_agent.name,
            )
            await self._update_incident(incident)

            # ── Step 4: Root Cause Synthesis ──────────────────────────
            logger.info("[%s] Synthesizing root cause...", incident.id)
            root_cause = await self._synthesize_root_cause(
                alert, log_analysis, sql_analysis, incident.id
            )
            incident.root_cause_summary = root_cause

            # ── Step 5: Remediation Generation ────────────────────────
            logger.info("[%s] Delegating to RemediationAgent...", incident.id)
            combined_analysis = (
                f"## Root Cause Summary\n{root_cause}\n\n"
                f"## Log Analysis\n{log_analysis}\n\n"
                f"## Infrastructure Analysis\n{sql_analysis}"
            )
            remediation_text = await self._remediation_agent.generate_remediation(
                combined_analysis, incident.id
            )
            incident.remediation_plan = RemediationPlan(
                title=f"Remediation for {alert.message[:60]}",
                description=remediation_text[:1000],
                script=self._extract_script_block(remediation_text),
                risk_level=self._assess_risk_level(alert),
                knowledge_base_refs=self._extract_kb_refs(remediation_text),
                safety_validated=True,
            )
            incident.add_timeline_entry(
                status=IncidentStatus.ANALYZING,
                message="Remediation plan generated",
                agent=self._remediation_agent.name,
            )
            await self._update_incident(incident)

            # ── Step 6: HITL Approval Gate ────────────────────────────
            logger.info("[%s] Entering HITL approval gate...", incident.id)
            incident.add_timeline_entry(
                status=IncidentStatus.AWAITING_APPROVAL,
                message="Remediation plan submitted for human approval",
                agent=self.name,
            )
            await self._update_incident(incident)
            await self.inspect_hook.on_state_transition(
                incident.id, "ANALYZING", "AWAITING_APPROVAL", self.name,
                "Awaiting human approval for remediation",
            )

            approval = await self._hitl.request_approval(
                incident_id=incident.id,
                remediation_plan={
                    "title": incident.remediation_plan.title,
                    "description": incident.remediation_plan.description[:300],
                    "risk_level": incident.remediation_plan.risk_level,
                    "script_preview": (incident.remediation_plan.script or "")[:200],
                },
            )

            incident.approval_status = "APPROVED" if approval["approved"] else "REJECTED"
            incident.approved_by = approval.get("reviewer", "unknown")

            if approval["approved"]:
                # ── Step 7: Mark Remediated ───────────────────────────
                incident.add_timeline_entry(
                    status=IncidentStatus.APPROVED,
                    message=f"Approved by {approval.get('reviewer', 'unknown')}",
                    agent=self.name,
                    details=approval,
                )
                incident.add_timeline_entry(
                    status=IncidentStatus.REMEDIATED,
                    message="Remediation plan approved and ready for execution",
                    agent=self.name,
                )
                await self.inspect_hook.on_state_transition(
                    incident.id, "AWAITING_APPROVAL", "REMEDIATED", self.name,
                    f"Approved by {approval.get('reviewer', 'unknown')}",
                )
            else:
                # ── Rejected path ────────────────────────────────────
                incident.add_timeline_entry(
                    status=IncidentStatus.REJECTED,
                    message=f"Rejected by {approval.get('reviewer', 'unknown')}: "
                            f"{approval.get('reason', 'No reason provided')}",
                    agent=self.name,
                    details=approval,
                )
                await self.inspect_hook.on_state_transition(
                    incident.id, "AWAITING_APPROVAL", "REJECTED", self.name,
                    f"Rejected: {approval.get('reason', '')}",
                )

        except Exception as exc:
            logger.error(
                "[%s] Pipeline failed: %s", incident.id, exc, exc_info=True
            )
            incident.add_timeline_entry(
                status=IncidentStatus.FAILED,
                message=f"Pipeline error: {exc}",
                agent=self.name,
                details={"error_type": type(exc).__name__},
            )

        # ── Final Persistence ─────────────────────────────────────────
        await self._update_incident(incident)

        # Flush observability logs
        await self.inspect_hook.flush()

        logger.info(
            "═══════════════════════════════════════════════════════════"
        )
        logger.info(
            "  INCIDENT %s — Final status: %s", incident.id, incident.status.value
        )
        logger.info(
            "  Timeline entries: %d | Duration: %s",
            len(incident.timeline),
            self._compute_duration(incident),
        )
        logger.info(
            "═══════════════════════════════════════════════════════════"
        )

        return incident

    # ── Private Helpers ───────────────────────────────────────────────

    async def _generate_investigation_plan(
        self, alert: AlertPayload, incident_id: str
    ) -> str:
        """Use Chain-of-Thought to generate an investigation plan."""
        messages = [
            {
                "role": "user",
                "content": (
                    "You have received the following infrastructure alert. "
                    "Create a detailed Chain-of-Thought investigation plan.\n\n"
                    f"ALERT:\n{alert.to_context_string()}\n\n"
                    "Think step by step:\n"
                    "1. What is the immediate impact of this alert?\n"
                    "2. What are the likely root causes? List at least 3 hypotheses.\n"
                    "3. What logs should we search for? (specific patterns, services)\n"
                    "4. What infrastructure metrics should we check?\n"
                    "5. What is the priority order for investigation?\n\n"
                    "Output a structured investigation plan."
                ),
            }
        ]
        return await self.chat(messages, incident_id)

    async def _synthesize_root_cause(
        self,
        alert: AlertPayload,
        log_analysis: str,
        sql_analysis: str,
        incident_id: str,
    ) -> str:
        """Synthesize findings from all specialists into a root cause summary."""
        messages = [
            {
                "role": "user",
                "content": (
                    "Synthesize the following investigation results into a clear root cause analysis.\n\n"
                    f"ORIGINAL ALERT:\n{alert.to_context_string()}\n\n"
                    f"LOG ANALYSIS FINDINGS:\n{log_analysis}\n\n"
                    f"INFRASTRUCTURE INSPECTION FINDINGS:\n{sql_analysis}\n\n"
                    "Provide:\n"
                    "1. PRIMARY ROOT CAUSE: The single most likely root cause\n"
                    "2. CONTRIBUTING FACTORS: Secondary issues that worsened the situation\n"
                    "3. EVIDENCE: Specific data points supporting your analysis\n"
                    "4. IMPACT ASSESSMENT: What services/users are affected\n"
                    "5. RECOMMENDED ACTIONS: Prioritized list of remediation steps"
                ),
            }
        ]
        return await self.chat(messages, incident_id)

    async def _update_incident(self, incident: Incident) -> None:
        """Persist the current incident state to MongoDB."""
        await self._mongo.update_incident_status(
            incident.id,
            incident.status.value,
            **{
                "investigation_plan": incident.investigation_plan,
                "root_cause_summary": incident.root_cause_summary,
                "approval_status": incident.approval_status,
                "timeline_count": len(incident.timeline),
                "last_updated": datetime.now(timezone.utc).isoformat(),
            },
        )

    def _extract_findings(self, analysis: str) -> List[str]:
        """Extract bullet-point findings from analysis text."""
        findings = []
        for line in analysis.split("\n"):
            stripped = line.strip()
            if stripped.startswith(("-", "•", "*", "→")) and len(stripped) > 5:
                findings.append(stripped.lstrip("-•*→ ").strip())
        return findings[:10]  # Cap at 10 findings

    def _extract_script_block(self, text: str) -> Optional[str]:
        """Extract code blocks from remediation text."""
        import re
        code_blocks = re.findall(r"```(?:\w+)?\n(.*?)```", text, re.DOTALL)
        return "\n\n".join(code_blocks) if code_blocks else None

    def _extract_kb_refs(self, text: str) -> List[str]:
        """Extract knowledge base file references from text."""
        import re
        refs = re.findall(r"([\w_]+\.md)", text)
        return list(set(refs))

    def _assess_risk_level(self, alert: AlertPayload) -> str:
        """Determine risk level based on alert severity."""
        mapping = {
            "FATAL": "CRITICAL",
            "CRITICAL": "HIGH",
            "WARNING": "MEDIUM",
            "INFO": "LOW",
        }
        return mapping.get(alert.severity.value, "MEDIUM")

    def _compute_duration(self, incident: Incident) -> str:
        """Compute human-readable incident duration."""
        if incident.timeline:
            start = incident.timeline[0].timestamp
            end = incident.timeline[-1].timestamp
            delta = end - start
            seconds = delta.total_seconds()
            if seconds < 60:
                return f"{seconds:.1f}s"
            elif seconds < 3600:
                return f"{seconds / 60:.1f}m"
            else:
                return f"{seconds / 3600:.1f}h"
        return "N/A"
