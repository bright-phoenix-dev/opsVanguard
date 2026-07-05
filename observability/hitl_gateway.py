"""
OpsVanguard — Human-in-the-Loop (HITL) Approval Gateway
=========================================================
Blocking validation handler that pauses the incident pipeline
before remediation execution. Supports both interactive REST
approval and auto-approve for testing.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional

logger = logging.getLogger("opsvanguard.observability.hitl")


class HITLGateway:
    """
    Human-in-the-Loop approval gateway.

    Before the system proposes a patch execution, the pipeline blocks
    here, logs a pending status, and waits for an approval input flag.

    Approval can come from:
    - REST endpoint: POST /api/v1/approve/{incident_id}
    - Auto-approve mode: HITL_AUTO_APPROVE=true (testing only)
    """

    def __init__(
        self,
        mongo_client: Any,
        auto_approve: bool = False,
        timeout_seconds: int = 300,
    ) -> None:
        self._mongo = mongo_client
        self._auto_approve = auto_approve
        self._timeout = timeout_seconds
        # Maps incident_id → (asyncio.Event, approval_result)
        self._pending: Dict[str, Dict[str, Any]] = {}

    @property
    def pending_approvals(self) -> Dict[str, Dict[str, Any]]:
        """Return a snapshot of all pending approval requests."""
        return {
            k: {
                "incident_id": k,
                "status": v.get("status", "PENDING"),
                "requested_at": v.get("requested_at"),
                "remediation_title": v.get("remediation_title", ""),
            }
            for k, v in self._pending.items()
        }

    async def request_approval(
        self,
        incident_id: str,
        remediation_plan: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Block the pipeline until human approval is received.

        Args:
            incident_id: The incident requiring approval.
            remediation_plan: The proposed remediation details.

        Returns:
            Dict with keys: approved (bool), reviewer (str), timestamp (str)
        """
        requested_at = datetime.now(timezone.utc).isoformat()

        # Log pending status to MongoDB
        approval_request = {
            "incident_id": incident_id,
            "status": "PENDING",
            "remediation_plan": remediation_plan,
            "requested_at": requested_at,
            "resolved_at": None,
            "reviewer": None,
            "approved": None,
        }
        await self._mongo.insert_document("approval_requests", approval_request)

        logger.warning(
            "╔══════════════════════════════════════════════════════════════╗"
        )
        logger.warning(
            "║  HITL APPROVAL REQUIRED — Incident: %-23s ║", incident_id
        )
        logger.warning(
            "║  Remediation: %-45s ║",
            remediation_plan.get("title", "N/A")[:45],
        )
        logger.warning(
            "║  Risk Level: %-46s ║",
            remediation_plan.get("risk_level", "UNKNOWN")[:46],
        )
        logger.warning(
            "║  Awaiting human approval...                                ║"
        )
        logger.warning(
            "╚══════════════════════════════════════════════════════════════╝"
        )

        # Auto-approve mode for testing
        if self._auto_approve:
            logger.info(
                "HITL auto-approve enabled — automatically approving incident %s",
                incident_id,
            )
            result = {
                "approved": True,
                "reviewer": "auto-approve-system",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "reason": "Auto-approved (HITL_AUTO_APPROVE=true)",
            }
            await self._resolve_approval(incident_id, result)
            return result

        # Create blocking event
        event = asyncio.Event()
        self._pending[incident_id] = {
            "event": event,
            "status": "PENDING",
            "requested_at": requested_at,
            "remediation_title": remediation_plan.get("title", ""),
            "result": None,
        }

        # Block until approval or timeout
        try:
            await asyncio.wait_for(event.wait(), timeout=self._timeout)
            result = self._pending[incident_id].get("result", {})
            if result is None:
                result = {"approved": False, "reviewer": "timeout", "timestamp": datetime.now(timezone.utc).isoformat()}
            return result
        except asyncio.TimeoutError:
            logger.warning(
                "HITL approval timed out after %ds for incident %s",
                self._timeout,
                incident_id,
            )
            result = {
                "approved": False,
                "reviewer": "timeout",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "reason": f"Approval timed out after {self._timeout}s",
            }
            await self._resolve_approval(incident_id, result)
            return result
        finally:
            self._pending.pop(incident_id, None)

    async def submit_approval(
        self,
        incident_id: str,
        approved: bool,
        reviewer: str = "human-operator",
        reason: Optional[str] = None,
    ) -> bool:
        """
        Submit an approval decision for a pending incident.

        Args:
            incident_id: The incident to approve/reject.
            approved: True to approve, False to reject.
            reviewer: Identifier of the human reviewer.
            reason: Optional reason for the decision.

        Returns:
            True if the approval was accepted, False if no pending request found.
        """
        if incident_id not in self._pending:
            logger.warning(
                "No pending approval found for incident %s", incident_id
            )
            return False

        result = {
            "approved": approved,
            "reviewer": reviewer,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "reason": reason or ("Approved by operator" if approved else "Rejected by operator"),
        }

        self._pending[incident_id]["result"] = result
        self._pending[incident_id]["status"] = "APPROVED" if approved else "REJECTED"

        # Unblock the waiting pipeline
        event = self._pending[incident_id]["event"]
        event.set()

        await self._resolve_approval(incident_id, result)

        logger.info(
            "HITL approval %s for incident %s by %s",
            "GRANTED" if approved else "DENIED",
            incident_id,
            reviewer,
        )
        return True

    async def _resolve_approval(
        self, incident_id: str, result: Dict[str, Any]
    ) -> None:
        """Persist the approval resolution to MongoDB."""
        await self._mongo.update_document(
            "approval_requests",
            {"incident_id": incident_id},
            {
                "$set": {
                    "status": "APPROVED" if result["approved"] else "REJECTED",
                    "approved": result["approved"],
                    "reviewer": result["reviewer"],
                    "resolved_at": result["timestamp"],
                    "reason": result.get("reason"),
                }
            },
        )
