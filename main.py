"""
OpsVanguard — Main Entry Point
=================================
FastAPI application with REST endpoints for alert ingestion,
incident management, and HITL approval. Also supports CLI mode
for local testing.

Usage:
    # FastAPI server
    uvicorn main:app --reload

    # CLI test mode
    python main.py --cli
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

# ── Logging Setup ─────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s │ %(levelname)-8s │ %(name)-35s │ %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("opsvanguard.main")

# ── Imports ───────────────────────────────────────────────────────────

from config import get_settings, Settings
from database.mongo_client import MongoDBClient
from database.sql_client import SQLClient
from database.seed_data import seed_all
from models.alerts import AlertPayload, AlertSeverity
from models.incident import Incident, IncidentStatus
from agents.log_analytics import LogAnalyticsAgent
from agents.sql_inspector import SQLInspectorAgent
from agents.remediation import RemediationAgent
from agents.orchestrator import OrchestratorAgent
from observability.inspect_hooks import InspectHook
from observability.hitl_gateway import HITLGateway


# ── Application State ────────────────────────────────────────────────

class AppState:
    """Runtime container holding all initialized components."""

    def __init__(self) -> None:
        self.settings: Optional[Settings] = None
        self.mongo_client: Optional[MongoDBClient] = None
        self.sql_client: Optional[SQLClient] = None
        self.inspect_hook: Optional[InspectHook] = None
        self.hitl_gateway: Optional[HITLGateway] = None
        self.orchestrator: Optional[OrchestratorAgent] = None
        self.incidents: Dict[str, Incident] = {}  # In-memory incident cache


app_state = AppState()


# ── Lifecycle ─────────────────────────────────────────────────────────

async def initialize_runtime(settings: Optional[Settings] = None) -> AppState:
    """Initialize all runtime components."""
    if settings is None:
        settings = get_settings()

    app_state.settings = settings
    logging.getLogger().setLevel(settings.LOG_LEVEL)

    logger.info("╔══════════════════════════════════════════════════════╗")
    logger.info("║         OpsVanguard — Initializing Runtime          ║")
    logger.info("╚══════════════════════════════════════════════════════╝")

    # 1. MongoDB
    logger.info("Connecting to MongoDB...")
    app_state.mongo_client = MongoDBClient(
        uri=settings.MONGODB_URI,
        db_name=settings.MONGODB_DB_NAME,
        fallback=settings.MONGODB_FALLBACK_MEMORY,
    )
    await app_state.mongo_client.connect()

    # 2. SQLite
    logger.info("Initializing SQLite infrastructure ledger...")
    app_state.sql_client = SQLClient(db_path=settings.SQL_DATABASE_PATH)
    await app_state.sql_client.initialize()

    # 3. Seed data
    logger.info("Seeding mock data...")
    await seed_all(app_state.sql_client, app_state.mongo_client)

    # 4. Observability
    app_state.inspect_hook = InspectHook(mongo_client=app_state.mongo_client)

    # 5. HITL Gateway
    app_state.hitl_gateway = HITLGateway(
        mongo_client=app_state.mongo_client,
        auto_approve=settings.HITL_AUTO_APPROVE,
        timeout_seconds=settings.HITL_TIMEOUT_SECONDS,
    )

    # 6. Specialist Agents
    log_agent = LogAnalyticsAgent(
        settings=settings,
        inspect_hook=app_state.inspect_hook,
        mongo_client=app_state.mongo_client,
    )
    sql_agent = SQLInspectorAgent(
        settings=settings,
        inspect_hook=app_state.inspect_hook,
        sql_client=app_state.sql_client,
    )
    remediation_agent = RemediationAgent(
        settings=settings,
        inspect_hook=app_state.inspect_hook,
        knowledge_base_path="./knowledge_base",
    )

    # 7. Orchestrator
    app_state.orchestrator = OrchestratorAgent(
        settings=settings,
        inspect_hook=app_state.inspect_hook,
        mongo_client=app_state.mongo_client,
        log_agent=log_agent,
        sql_agent=sql_agent,
        remediation_agent=remediation_agent,
        hitl_gateway=app_state.hitl_gateway,
    )

    logger.info("╔══════════════════════════════════════════════════════╗")
    logger.info("║         OpsVanguard — Runtime Ready                 ║")
    logger.info("║  MongoDB: %-40s ║",
                "in-memory fallback" if app_state.mongo_client.is_fallback else settings.MONGODB_URI[:40])
    logger.info("║  SQLite: %-41s ║", settings.SQL_DATABASE_PATH[:41])
    logger.info("║  Model: %-42s ║", settings.NVIDIA_MODEL[:42])
    logger.info("║  HITL Auto-Approve: %-30s ║", str(settings.HITL_AUTO_APPROVE))
    logger.info("╚══════════════════════════════════════════════════════╝")

    return app_state


async def shutdown_runtime() -> None:
    """Gracefully shut down all runtime components."""
    logger.info("Shutting down OpsVanguard runtime...")
    if app_state.sql_client:
        await app_state.sql_client.close()
    if app_state.mongo_client:
        await app_state.mongo_client.disconnect()
    if app_state.inspect_hook:
        await app_state.inspect_hook.flush()
    logger.info("Runtime shutdown complete")


# ── FastAPI Application ──────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    """FastAPI lifespan handler for startup/shutdown."""
    await initialize_runtime()
    yield
    await shutdown_runtime()


app = FastAPI(
    title="OpsVanguard",
    description="Autonomous IT Infrastructure & Incident Response Engine",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Request/Response Models ──────────────────────────────────────────

class ApprovalRequest(BaseModel):
    approved: bool
    reviewer: str = "human-operator"
    reason: Optional[str] = None


class AlertResponse(BaseModel):
    incident_id: str
    status: str
    message: str


# ── API Routes ────────────────────────────────────────────────────────

@app.get("/api/v1/health")
async def health_check():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "service": "OpsVanguard",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "mongodb": "fallback" if (app_state.mongo_client and app_state.mongo_client.is_fallback) else "connected",
    }


@app.post("/api/v1/alerts", response_model=AlertResponse)
async def receive_alert(alert: AlertPayload, background_tasks: BackgroundTasks):
    """
    Receive an infrastructure alert and start async incident processing.
    Returns immediately with the incident ID; processing runs in background.
    """
    if not app_state.orchestrator:
        raise HTTPException(status_code=503, detail="Runtime not initialized")

    # Start processing in background
    async def process():
        incident = await app_state.orchestrator.process_alert(alert)
        app_state.incidents[incident.id] = incident

    background_tasks.add_task(process)

    # We need a temp incident to get the ID — the actual one is created in background
    # Instead, return a tracking message
    return AlertResponse(
        incident_id="processing",
        status="ACCEPTED",
        message=f"Alert accepted for processing: {alert.message[:80]}",
    )


@app.post("/api/v1/alerts/sync")
async def receive_alert_sync(alert: AlertPayload):
    """
    Receive an alert and process it synchronously (blocking).
    Returns the full incident result.
    """
    if not app_state.orchestrator:
        raise HTTPException(status_code=503, detail="Runtime not initialized")

    incident = await app_state.orchestrator.process_alert(alert)
    app_state.incidents[incident.id] = incident

    return incident.to_summary_dict()


@app.get("/api/v1/incidents/{incident_id}")
async def get_incident(incident_id: str):
    """Retrieve incident status and summary."""
    # Check in-memory cache first
    if incident_id in app_state.incidents:
        return app_state.incidents[incident_id].to_summary_dict()

    # Check MongoDB
    if app_state.mongo_client:
        doc = await app_state.mongo_client.get_incident(incident_id)
        if doc:
            # Clean MongoDB internal fields
            doc.pop("_id", None)
            return doc

    raise HTTPException(status_code=404, detail=f"Incident {incident_id} not found")


@app.get("/api/v1/incidents/{incident_id}/logs")
async def get_incident_logs(incident_id: str):
    """Retrieve full observability log stream for an incident."""
    if not app_state.mongo_client:
        raise HTTPException(status_code=503, detail="MongoDB not available")

    logs = await app_state.mongo_client.get_incident_logs(incident_id)
    # Clean MongoDB internal fields
    for log in logs:
        log.pop("_id", None)
    return {"incident_id": incident_id, "total_logs": len(logs), "logs": logs}


@app.post("/api/v1/approve/{incident_id}")
async def approve_incident(incident_id: str, request: ApprovalRequest):
    """Submit HITL approval for a pending incident."""
    if not app_state.hitl_gateway:
        raise HTTPException(status_code=503, detail="HITL gateway not available")

    success = await app_state.hitl_gateway.submit_approval(
        incident_id=incident_id,
        approved=request.approved,
        reviewer=request.reviewer,
        reason=request.reason,
    )

    if not success:
        raise HTTPException(
            status_code=404,
            detail=f"No pending approval found for incident {incident_id}",
        )

    return {
        "incident_id": incident_id,
        "approved": request.approved,
        "reviewer": request.reviewer,
        "message": "Approval submitted successfully",
    }


@app.get("/api/v1/approvals/pending")
async def get_pending_approvals():
    """List all pending HITL approvals."""
    if not app_state.hitl_gateway:
        raise HTTPException(status_code=503, detail="HITL gateway not available")

    return {
        "pending": list(app_state.hitl_gateway.pending_approvals.values()),
    }


# ── CLI Mode ──────────────────────────────────────────────────────────

async def run_cli_test() -> None:
    """Run a simulated alert through the pipeline in CLI mode."""
    logger.info("")
    logger.info("╔══════════════════════════════════════════════════════╗")
    logger.info("║      OpsVanguard — CLI Test Mode                    ║")
    logger.info("╚══════════════════════════════════════════════════════╝")
    logger.info("")

    # Force auto-approve for CLI testing
    os.environ.setdefault("HITL_AUTO_APPROVE", "true")

    from config import Settings
    settings = Settings()

    await initialize_runtime(settings)

    # Create test alert
    alert = AlertPayload(
        severity=AlertSeverity.CRITICAL,
        source="prod-db-01",
        message="CRITICAL: Database connection timeout 504",
        error_code="504",
        metadata={
            "service": "order-service",
            "pool_active": 187,
            "pool_max": 200,
            "response_time_ms": 30000,
        },
    )

    logger.info("Firing test alert: %s", alert.message)
    logger.info("")

    # Process
    incident = await app_state.orchestrator.process_alert(alert)

    # Print results
    logger.info("")
    logger.info("╔══════════════════════════════════════════════════════╗")
    logger.info("║      OpsVanguard — Test Results                     ║")
    logger.info("╠══════════════════════════════════════════════════════╣")
    logger.info("║  Incident ID: %-37s ║", incident.id)
    logger.info("║  Final Status: %-36s ║", incident.status.value)
    logger.info("║  Root Cause: %-38s ║",
                (incident.root_cause_summary or "N/A")[:38])
    logger.info("║  Approval: %-40s ║",
                incident.approval_status or "N/A")
    logger.info("║  Timeline Events: %-33s ║", str(len(incident.timeline)))
    logger.info("╚══════════════════════════════════════════════════════╝")

    if incident.remediation_plan:
        logger.info("")
        logger.info("Remediation Plan:")
        logger.info("  Title: %s", incident.remediation_plan.title)
        logger.info("  Risk: %s", incident.remediation_plan.risk_level)
        logger.info("  Safety Validated: %s", incident.remediation_plan.safety_validated)

    # Print timeline
    logger.info("")
    logger.info("Timeline:")
    for i, entry in enumerate(incident.timeline):
        logger.info(
            "  %d. [%s] %s — %s",
            i + 1,
            entry.timestamp.strftime("%H:%M:%S"),
            entry.status.value,
            entry.message[:60],
        )

    await shutdown_runtime()


# ── Main ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="OpsVanguard — IT Incident Response Engine")
    parser.add_argument(
        "--cli", action="store_true",
        help="Run in CLI test mode with a simulated alert",
    )
    parser.add_argument(
        "--host", default="0.0.0.0",
        help="FastAPI server host (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--port", type=int, default=8000,
        help="FastAPI server port (default: 8000)",
    )

    args = parser.parse_args()

    if args.cli:
        asyncio.run(run_cli_test())
    else:
        import uvicorn
        uvicorn.run("main:app", host=args.host, port=args.port, reload=True)
