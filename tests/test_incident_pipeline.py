"""
OpsVanguard — End-to-End Incident Pipeline Test
==================================================
Comprehensive automated test that feeds a simulated
"CRITICAL: Database connection timeout 504" alert through
the full multi-agent pipeline, verifying:

1. Orchestrator state machine transitions
2. Log Analytics agent parsing & findings
3. SQL Inspector infrastructure inspection
4. Remediation agent patch generation
5. Observability hook logging to MongoDB
6. HITL approval gateway blocking & resolution
7. Final incident status correctness
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

# Ensure the project root is in the path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Settings
from database.mongo_client import MongoDBClient, InMemoryDocumentStore
from database.sql_client import SQLClient
from database.seed_data import seed_all
from models.alerts import AlertPayload, AlertSeverity
from models.incident import IncidentStatus, Incident
from models.agent_state import AgentTurn, ToolCallRecord, ToolCallStatus
from observability.inspect_hooks import InspectHook
from observability.hitl_gateway import HITLGateway
from agents.log_analytics import LogAnalyticsAgent
from agents.sql_inspector import SQLInspectorAgent
from agents.remediation import RemediationAgent
from agents.orchestrator import OrchestratorAgent


# ── Test Configuration ────────────────────────────────────────────────

def get_test_settings() -> Settings:
    """Create settings for testing (uses dummy API key)."""
    return Settings(
        NVIDIA_API_KEY="nvapi-test-key-for-unit-testing",
        NVIDIA_BASE_URL="https://integrate.api.nvidia.com/v1",
        NVIDIA_MODEL="meta/llama-3.1-70b-instruct",
        MONGODB_URI="mongodb://localhost:27017",
        MONGODB_FALLBACK_MEMORY=True,  # Always use in-memory for tests
        SQL_DATABASE_PATH=":memory:",
        HITL_AUTO_APPROVE=True,
        LOG_LEVEL="DEBUG",
    )


def create_test_alert() -> AlertPayload:
    """Create the standard test alert: Database connection timeout 504."""
    return AlertPayload(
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


# ── Mock LLM Responses ───────────────────────────────────────────────

def _make_mock_completion(content: str, tool_calls: Optional[List] = None):
    """Create a mock OpenAI chat completion response."""
    message = MagicMock()
    message.content = content
    message.tool_calls = tool_calls or []

    choice = MagicMock()
    choice.message = message

    completion = MagicMock()
    completion.choices = [choice]
    return completion


def _make_mock_tool_call(call_id: str, name: str, arguments: Dict[str, Any]):
    """Create a mock tool call object."""
    tc = MagicMock()
    tc.id = call_id
    tc.function = MagicMock()
    tc.function.name = name
    tc.function.arguments = json.dumps(arguments)
    return tc


# Pre-defined mock responses for each agent phase
MOCK_INVESTIGATION_PLAN = (
    "## Investigation Plan\n\n"
    "### Step 1: Assess Impact\n"
    "- The alert indicates a CRITICAL database connection timeout (504) on prod-db-01\n"
    "- The order-service is affected, pool shows 187/200 active connections\n\n"
    "### Step 2: Hypotheses\n"
    "1. Connection pool exhaustion due to long-running queries\n"
    "2. Deadlock causing connection pile-up\n"
    "3. Missing indexes causing sequential scans\n\n"
    "### Step 3: Investigation Priority\n"
    "- Search error logs for ConnectionTimeout and pool exhaustion patterns\n"
    "- Check infrastructure: connection pools, long-running queries, deadlocks\n"
    "- Verify index coverage on frequently queried tables"
)

MOCK_LOG_ANALYSIS_TOOL_CALLS = [
    _make_mock_tool_call(
        "call_001", "search_error_logs",
        {"pattern": "timeout|connection refused|504", "limit": 20},
    ),
]

MOCK_LOG_ANALYSIS_AFTER_SEARCH = [
    _make_mock_tool_call(
        "call_002", "parse_stack_traces",
        {"log_messages": [
            "CRITICAL: Database connection timeout after 30000ms — pool exhausted. "
            "java.sql.SQLTransientConnectionException: HikariPool-1 - Connection is not available"
        ]},
    ),
]

MOCK_LOG_ANALYSIS_FINAL = (
    "## Log Analysis Summary\n\n"
    "### Findings\n"
    "- Found 4 ConnectionTimeout errors in the last 15 minutes\n"
    "- Primary exception: `SQLTransientConnectionException: HikariPool-1 - Connection is not available`\n"
    "- Connection pool at 187/200 (93.5% utilization)\n"
    "- Deadlock detected in payment-gateway service\n"
    "- Affected services: order-service, payment-gateway, notification-worker\n"
    "- First occurrence: 15 minutes ago, most recent: 3 minutes ago\n\n"
    "### Root Cause Indicators\n"
    "- Connection pool exhaustion is the primary symptom\n"
    "- Long-running queries likely holding connections open"
)

MOCK_SQL_TOOL_CALLS_1 = [
    _make_mock_tool_call("call_010", "get_server_overview", {}),
]

MOCK_SQL_TOOL_CALLS_2 = [
    _make_mock_tool_call("call_011", "get_connection_pool_status", {}),
]

MOCK_SQL_TOOL_CALLS_3 = [
    _make_mock_tool_call("call_012", "find_long_running_queries", {"threshold_ms": 5000}),
]

MOCK_SQL_TOOL_CALLS_4 = [
    _make_mock_tool_call("call_013", "detect_deadlocks", {}),
]

MOCK_SQL_TOOL_CALLS_5 = [
    _make_mock_tool_call("call_014", "analyze_missing_indexes", {}),
]

MOCK_SQL_ANALYSIS_FINAL = (
    "## Infrastructure Inspection Summary\n\n"
    "### Server Health\n"
    "- 5 servers total, 1 degraded (prod-db-03)\n"
    "- prod-db-01 is the primary database server under stress\n\n"
    "### Connection Pool Status\n"
    "- orders_db: 187/200 connections (93.5% — CRITICAL)\n"
    "- sessions_db: 278/300 connections (92.7% — CRITICAL)\n"
    "- notifications_db: 76/80 connections (95.0% — CRITICAL)\n\n"
    "### Long-Running Queries\n"
    "- 5 queries exceeding 5s threshold\n"
    "- Worst: 67.8s DELETE on payments table (Seq Scan)\n"
    "- 45.2s SELECT on orders table (missing index on user_id, created_at)\n\n"
    "### Deadlocks\n"
    "- 2 waiting locks detected on orders and inventory tables\n"
    "- RowExclusiveLock contention between order-service queries\n\n"
    "### Missing Indexes\n"
    "- orders(user_id, created_at) — estimated 85.3% improvement\n"
    "- inventory(warehouse_id, quantity) — estimated 72.1% improvement\n"
    "- sessions(user_id, expires_at) — estimated 65.8% improvement"
)

MOCK_ROOT_CAUSE = (
    "## Root Cause Analysis\n\n"
    "### PRIMARY ROOT CAUSE\n"
    "Connection pool exhaustion on prod-db-01 caused by a combination of "
    "long-running queries and missing database indexes.\n\n"
    "### CONTRIBUTING FACTORS\n"
    "- Missing indexes on orders(user_id, created_at) forcing sequential scans\n"
    "- Deadlock between order-service transactions\n"
    "- Long-running DELETE on payments table blocking connections\n\n"
    "### EVIDENCE\n"
    "- Connection pool at 93.5% capacity (187/200)\n"
    "- 5 queries exceeding 5s threshold, worst at 67.8s\n"
    "- 4 ConnectionTimeout errors in 15 minutes\n\n"
    "### IMPACT\n"
    "- order-service returning 504 errors\n"
    "- payment-gateway experiencing deadlocks\n"
    "- Cascading failures to notification-worker"
)

MOCK_REMEDIATION_TOOL_CALLS_1 = [
    _make_mock_tool_call(
        "call_020", "search_knowledge_base",
        {"keywords": ["timeout", "connection pool", "index"]},
    ),
]

MOCK_REMEDIATION_TOOL_CALLS_2 = [
    _make_mock_tool_call(
        "call_021", "generate_mitigation_script",
        {
            "remediation_type": "sql_index",
            "target_details": "orders(user_id, created_at)",
            "findings_summary": "Missing index causing sequential scans on orders table",
        },
    ),
]

MOCK_REMEDIATION_TOOL_CALLS_3 = [
    _make_mock_tool_call(
        "call_022", "validate_patch_safety",
        {"script": "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_orders_user_created ON orders (user_id, created_at);"},
    ),
]

MOCK_REMEDIATION_FINAL = (
    "## Remediation Plan\n\n"
    "### Title: Connection Pool Recovery & Index Optimization\n\n"
    "### Description\n"
    "Multi-step remediation addressing connection pool exhaustion and missing indexes.\n\n"
    "### Risk Level: HIGH\n\n"
    "### Script\n"
    "```sql\n"
    "-- Step 1: Kill long-running queries (> 30s)\n"
    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity\n"
    "WHERE state = 'active' AND query_start < NOW() - interval '30 seconds';\n\n"
    "-- Step 2: Create missing index\n"
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_orders_user_created\n"
    "ON orders (user_id, created_at DESC);\n\n"
    "-- Step 3: Increase connection pool\n"
    "ALTER SYSTEM SET max_connections = 300;\n"
    "SELECT pg_reload_conf();\n"
    "```\n\n"
    "### Rollback\n"
    "```sql\n"
    "DROP INDEX CONCURRENTLY IF EXISTS idx_orders_user_created;\n"
    "ALTER SYSTEM SET max_connections = 200;\n"
    "SELECT pg_reload_conf();\n"
    "```\n\n"
    "### Knowledge Base References\n"
    "- db_timeout_runbook.md\n"
    "- index_optimization.md"
)


# ── Fixtures ──────────────────────────────────────────────────────────

@pytest_asyncio.fixture
async def test_settings():
    return get_test_settings()


@pytest_asyncio.fixture
async def mongo_client(test_settings):
    client = MongoDBClient(
        uri=test_settings.MONGODB_URI,
        db_name=test_settings.MONGODB_DB_NAME,
        fallback=True,
    )
    await client.connect()
    yield client
    await client.disconnect()


@pytest_asyncio.fixture
async def sql_client(test_settings):
    client = SQLClient(db_path=":memory:")
    await client.initialize()
    yield client
    await client.close()


@pytest_asyncio.fixture
async def seeded_clients(mongo_client, sql_client):
    await seed_all(sql_client, mongo_client)
    return mongo_client, sql_client


@pytest_asyncio.fixture
async def inspect_hook(mongo_client):
    return InspectHook(mongo_client=mongo_client)


@pytest_asyncio.fixture
async def hitl_gateway(mongo_client, test_settings):
    return HITLGateway(
        mongo_client=mongo_client,
        auto_approve=True,
        timeout_seconds=10,
    )


# ── Unit Tests: Data Models ──────────────────────────────────────────

class TestAlertModels:
    """Test alert payload models."""

    def test_alert_creation(self):
        alert = create_test_alert()
        assert alert.severity == AlertSeverity.CRITICAL
        assert alert.source == "prod-db-01"
        assert "504" in alert.message
        assert alert.error_code == "504"

    def test_alert_context_string(self):
        alert = create_test_alert()
        context = alert.to_context_string()
        assert "CRITICAL" in context
        assert "prod-db-01" in context
        assert "504" in context

    def test_alert_severity_enum(self):
        for sev in AlertSeverity:
            assert sev.value in ("INFO", "WARNING", "CRITICAL", "FATAL")


class TestIncidentModels:
    """Test incident lifecycle models."""

    def test_incident_creation(self):
        alert = create_test_alert()
        incident = Incident(alert=alert)
        assert incident.id.startswith("INC-")
        assert incident.status == IncidentStatus.RECEIVED
        assert incident.alert == alert
        assert len(incident.timeline) == 0

    def test_incident_timeline(self):
        alert = create_test_alert()
        incident = Incident(alert=alert)
        incident.add_timeline_entry(
            status=IncidentStatus.ANALYZING,
            message="Starting analysis",
            agent="TestAgent",
        )
        assert incident.status == IncidentStatus.ANALYZING
        assert len(incident.timeline) == 1
        assert incident.timeline[0].agent == "TestAgent"

    def test_incident_status_transitions(self):
        alert = create_test_alert()
        incident = Incident(alert=alert)

        statuses = [
            IncidentStatus.RECEIVED,
            IncidentStatus.ANALYZING,
            IncidentStatus.AWAITING_APPROVAL,
            IncidentStatus.APPROVED,
            IncidentStatus.REMEDIATED,
        ]
        for status in statuses:
            incident.add_timeline_entry(
                status=status, message=f"Transitioned to {status.value}"
            )
        assert incident.status == IncidentStatus.REMEDIATED
        assert incident.resolved_at is not None
        assert len(incident.timeline) == len(statuses)


class TestAgentStateModels:
    """Test agent state and tool call models."""

    def test_tool_call_record(self):
        record = ToolCallRecord(
            tool_name="search_error_logs",
            arguments={"pattern": "timeout"},
            result={"total_found": 5},
            duration_ms=123.4,
            status=ToolCallStatus.SUCCESS,
        )
        assert record.tool_name == "search_error_logs"
        assert record.status == ToolCallStatus.SUCCESS

    def test_agent_turn(self):
        turn = AgentTurn(
            agent_name="LogAnalyticsAgent",
            role="assistant",
            content="Analysis complete",
        )
        assert turn.agent_name == "LogAnalyticsAgent"
        assert turn.role == "assistant"


# ── Unit Tests: Database Layer ────────────────────────────────────────

class TestMongoDBClient:
    """Test MongoDB client with in-memory fallback."""

    @pytest.mark.asyncio
    async def test_fallback_to_memory(self, mongo_client):
        assert mongo_client.is_fallback is True

    @pytest.mark.asyncio
    async def test_insert_and_find(self, mongo_client):
        doc_id = await mongo_client.insert_document(
            "test_collection", {"key": "value", "num": 42}
        )
        assert doc_id is not None

        results = await mongo_client.find_documents("test_collection", {"key": "value"})
        assert len(results) == 1
        assert results[0]["num"] == 42

    @pytest.mark.asyncio
    async def test_log_agent_turn(self, mongo_client):
        turn = AgentTurn(
            agent_name="TestAgent",
            role="assistant",
            content="Hello world",
        )
        doc_id = await mongo_client.log_agent_turn("INC-TEST", turn)
        assert doc_id is not None

        logs = await mongo_client.get_incident_logs("INC-TEST")
        assert len(logs) >= 1

    @pytest.mark.asyncio
    async def test_log_tool_call(self, mongo_client):
        record = ToolCallRecord(
            tool_name="test_tool",
            arguments={"x": 1},
            result="ok",
            duration_ms=50.0,
            status=ToolCallStatus.SUCCESS,
        )
        doc_id = await mongo_client.log_tool_call("INC-TEST2", record)
        assert doc_id is not None

    @pytest.mark.asyncio
    async def test_incident_storage(self, mongo_client):
        incident = Incident(alert=create_test_alert())
        await mongo_client.store_incident(incident.model_dump(mode="json"))
        result = await mongo_client.get_incident(incident.id)
        assert result is not None
        assert result["id"] == incident.id

    @pytest.mark.asyncio
    async def test_search_logs(self, seeded_clients):
        mongo, _ = seeded_clients
        results = await mongo.search_logs("timeout", "application_logs")
        assert len(results) > 0


class TestSQLClient:
    """Test SQLite infrastructure client."""

    @pytest.mark.asyncio
    async def test_read_only_enforcement(self, sql_client):
        with pytest.raises(PermissionError):
            await sql_client.execute_query("DROP TABLE servers")

        with pytest.raises(PermissionError):
            await sql_client.execute_query("DELETE FROM servers")

    @pytest.mark.asyncio
    async def test_server_overview(self, seeded_clients):
        _, sql = seeded_clients
        servers = await sql.get_server_overview()
        assert len(servers) == 5
        hostnames = [s["hostname"] for s in servers]
        assert "prod-db-01" in hostnames

    @pytest.mark.asyncio
    async def test_connection_pool_status(self, seeded_clients):
        _, sql = seeded_clients
        pools = await sql.get_connection_pool_status()
        assert len(pools) > 0
        # Verify high-utilization pools exist
        high_util = [p for p in pools if (p.get("utilization_pct") or 0) > 80]
        assert len(high_util) > 0

    @pytest.mark.asyncio
    async def test_long_running_queries(self, seeded_clients):
        _, sql = seeded_clients
        queries = await sql.get_long_running_queries(5000.0)
        assert len(queries) > 0
        # Verify we have queries exceeding threshold
        for q in queries:
            assert q["duration_ms"] > 5000.0

    @pytest.mark.asyncio
    async def test_lock_detection(self, seeded_clients):
        _, sql = seeded_clients
        locks = await sql.get_lock_info()
        assert len(locks) > 0
        # Verify waiting locks exist
        waiting = [l for l in locks if not l.get("granted")]
        assert len(waiting) > 0

    @pytest.mark.asyncio
    async def test_missing_indexes(self, seeded_clients):
        _, sql = seeded_clients
        missing = await sql.get_missing_indexes()
        assert len(missing) > 0
        # Verify expected missing indexes
        tables = [m["table_name"] for m in missing]
        assert "orders" in tables


# ── Unit Tests: Observability ─────────────────────────────────────────

class TestInspectHook:
    """Test non-blocking observability hooks."""

    @pytest.mark.asyncio
    async def test_tool_call_logging(self, inspect_hook, mongo_client):
        await inspect_hook.on_tool_call_start(
            agent_name="TestAgent",
            tool_name="test_tool",
            arguments={"key": "value"},
            incident_id="INC-TEST-HOOK",
        )
        await inspect_hook.on_tool_call_end(
            agent_name="TestAgent",
            tool_name="test_tool",
            result={"data": "test"},
            duration_ms=42.5,
            incident_id="INC-TEST-HOOK",
        )
        # Flush pending writes
        await inspect_hook.flush()

        # Verify logs were written
        events = await mongo_client.find_documents(
            "observability_events", {"incident_id": "INC-TEST-HOOK"}
        )
        assert len(events) >= 2  # start + end

    @pytest.mark.asyncio
    async def test_llm_call_logging(self, inspect_hook, mongo_client):
        await inspect_hook.on_llm_call(
            agent_name="TestAgent",
            messages_count=3,
            response_preview="Test response",
            incident_id="INC-LLM-TEST",
            model="test-model",
            duration_ms=100.0,
        )
        await inspect_hook.flush()

        events = await mongo_client.find_documents(
            "observability_events", {"incident_id": "INC-LLM-TEST"}
        )
        assert len(events) >= 1
        assert events[0]["event_type"] == "llm_call"

    @pytest.mark.asyncio
    async def test_state_transition_logging(self, inspect_hook, mongo_client):
        await inspect_hook.on_state_transition(
            incident_id="INC-STATE-TEST",
            from_status="RECEIVED",
            to_status="ANALYZING",
            agent_name="TestOrchestrator",
            message="Starting analysis",
        )
        await inspect_hook.flush()

        events = await mongo_client.find_documents(
            "observability_events", {"incident_id": "INC-STATE-TEST"}
        )
        assert len(events) >= 1
        assert events[0]["event_type"] == "state_transition"


class TestHITLGateway:
    """Test Human-in-the-Loop approval gateway."""

    @pytest.mark.asyncio
    async def test_auto_approve(self, hitl_gateway):
        result = await hitl_gateway.request_approval(
            incident_id="INC-AUTO-TEST",
            remediation_plan={
                "title": "Test Remediation",
                "risk_level": "LOW",
            },
        )
        assert result["approved"] is True
        assert result["reviewer"] == "auto-approve-system"

    @pytest.mark.asyncio
    async def test_manual_approval(self, mongo_client):
        gateway = HITLGateway(
            mongo_client=mongo_client,
            auto_approve=False,
            timeout_seconds=5,
        )

        async def submit_after_delay():
            await asyncio.sleep(0.5)
            await gateway.submit_approval(
                "INC-MANUAL-TEST", approved=True, reviewer="test-human"
            )

        # Start approval in background, then submit
        asyncio.create_task(submit_after_delay())
        result = await gateway.request_approval(
            incident_id="INC-MANUAL-TEST",
            remediation_plan={"title": "Test", "risk_level": "LOW"},
        )
        assert result["approved"] is True
        assert result["reviewer"] == "test-human"

    @pytest.mark.asyncio
    async def test_approval_timeout(self, mongo_client):
        gateway = HITLGateway(
            mongo_client=mongo_client,
            auto_approve=False,
            timeout_seconds=1,  # Very short timeout
        )
        result = await gateway.request_approval(
            incident_id="INC-TIMEOUT-TEST",
            remediation_plan={"title": "Test", "risk_level": "HIGH"},
        )
        assert result["approved"] is False
        assert result["reviewer"] == "timeout"


# ── Unit Tests: Agent Tools (Direct) ─────────────────────────────────

class TestLogAnalyticsTools:
    """Test LogAnalyticsAgent tool functions directly."""

    @pytest_asyncio.fixture
    async def log_agent(self, test_settings, inspect_hook, seeded_clients):
        mongo, _ = seeded_clients
        return LogAnalyticsAgent(
            settings=test_settings,
            inspect_hook=inspect_hook,
            mongo_client=mongo,
        )

    @pytest.mark.asyncio
    async def test_search_error_logs(self, log_agent):
        result = await log_agent._search_error_logs("timeout")
        assert result["total_found"] > 0
        assert len(result["entries"]) > 0

    @pytest.mark.asyncio
    async def test_search_with_service_filter(self, log_agent):
        result = await log_agent._search_error_logs(
            "timeout", service_filter="order-service"
        )
        for entry in result["entries"]:
            assert entry["service"] == "order-service"

    @pytest.mark.asyncio
    async def test_parse_stack_traces(self, log_agent):
        messages = [
            "java.sql.SQLTransientConnectionException: HikariPool-1 - Connection is not available\n"
            "  at com.zaxxer.hikari.pool.HikariPool.createTimeoutException(HikariPool.java:696)\n"
            "  at com.orderservice.repository.OrderRepository.findByUserId(OrderRepository.java:45)"
        ]
        result = await log_agent._parse_stack_traces(messages)
        assert result["total_parsed"] == 1
        assert result["total_exceptions_found"] > 0
        assert result["total_stack_traces_found"] > 0

    @pytest.mark.asyncio
    async def test_get_error_frequency(self, log_agent):
        result = await log_agent._get_error_frequency()
        assert result["total_error_types"] >= 0


class TestSQLInspectorTools:
    """Test SQLInspectorAgent tool functions directly."""

    @pytest_asyncio.fixture
    async def sql_agent(self, test_settings, inspect_hook, seeded_clients):
        _, sql = seeded_clients
        return SQLInspectorAgent(
            settings=test_settings,
            inspect_hook=inspect_hook,
            sql_client=sql,
        )

    @pytest.mark.asyncio
    async def test_check_active_connections(self, sql_agent):
        result = await sql_agent._check_active_connections()
        assert result["total_active"] > 0

    @pytest.mark.asyncio
    async def test_find_long_running_queries(self, sql_agent):
        result = await sql_agent._find_long_running_queries(5000.0)
        assert result["total_found"] > 0

    @pytest.mark.asyncio
    async def test_detect_deadlocks(self, sql_agent):
        result = await sql_agent._detect_deadlocks()
        assert result["has_potential_deadlock"] is True

    @pytest.mark.asyncio
    async def test_analyze_missing_indexes(self, sql_agent):
        result = await sql_agent._analyze_missing_indexes()
        assert result["total_missing"] > 0

    @pytest.mark.asyncio
    async def test_get_connection_pool_status(self, sql_agent):
        result = await sql_agent._get_connection_pool_status()
        assert result["total_databases"] > 0
        assert result["critical_pools"] > 0

    @pytest.mark.asyncio
    async def test_get_server_overview(self, sql_agent):
        result = await sql_agent._get_server_overview()
        assert result["total_servers"] == 5
        assert result["degraded_servers"] == 1


class TestRemediationTools:
    """Test RemediationAgent tool functions directly."""

    @pytest_asyncio.fixture
    async def rem_agent(self, test_settings, inspect_hook):
        return RemediationAgent(
            settings=test_settings,
            inspect_hook=inspect_hook,
            knowledge_base_path="./knowledge_base",
        )

    @pytest.mark.asyncio
    async def test_search_knowledge_base(self, rem_agent):
        result = await rem_agent._search_knowledge_base(
            ["timeout", "connection pool"]
        )
        assert result["total_found"] > 0
        # Should match the db_timeout_runbook
        files = [r["file"] for r in result["results"]]
        assert "db_timeout_runbook.md" in files

    @pytest.mark.asyncio
    async def test_generate_index_script(self, rem_agent):
        result = await rem_agent._generate_mitigation_script(
            remediation_type="sql_index",
            target_details="orders(user_id, created_at)",
            findings_summary="Missing index causing sequential scans",
        )
        assert "script" in result
        assert "CREATE INDEX CONCURRENTLY" in result["script"]

    @pytest.mark.asyncio
    async def test_generate_pool_script(self, rem_agent):
        result = await rem_agent._generate_mitigation_script(
            remediation_type="connection_pool",
            target_details="orders_db",
            findings_summary="Pool at 93.5% capacity",
        )
        assert "script" in result
        assert "max_connections" in result["script"]

    @pytest.mark.asyncio
    async def test_validate_safe_script(self, rem_agent):
        result = await rem_agent._validate_patch_safety(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_test ON orders (user_id);"
        )
        assert result["is_safe"] is True
        assert result["total_violations"] == 0

    @pytest.mark.asyncio
    async def test_validate_unsafe_script(self, rem_agent):
        result = await rem_agent._validate_patch_safety(
            "DROP TABLE orders;"
        )
        assert result["is_safe"] is False
        assert result["total_violations"] > 0


# ── Integration Test: Full Pipeline ───────────────────────────────────

class TestFullPipeline:
    """
    End-to-end pipeline test.
    Mocks the NVIDIA NIM API with predetermined LLM responses
    for deterministic testing of the full incident lifecycle.
    """

    @pytest.mark.asyncio
    async def test_full_incident_pipeline(self, test_settings, seeded_clients, inspect_hook, hitl_gateway):
        """
        Feed a "CRITICAL: Database connection timeout 504" alert through
        the complete pipeline and verify everything works end-to-end.
        """
        mongo, sql = seeded_clients

        # Create agents
        log_agent = LogAnalyticsAgent(
            settings=test_settings, inspect_hook=inspect_hook, mongo_client=mongo
        )
        sql_agent = SQLInspectorAgent(
            settings=test_settings, inspect_hook=inspect_hook, sql_client=sql
        )
        rem_agent = RemediationAgent(
            settings=test_settings, inspect_hook=inspect_hook,
            knowledge_base_path="./knowledge_base",
        )
        orchestrator = OrchestratorAgent(
            settings=test_settings, inspect_hook=inspect_hook,
            mongo_client=mongo, log_agent=log_agent,
            sql_agent=sql_agent, remediation_agent=rem_agent,
            hitl_gateway=hitl_gateway,
        )

        # Set up LLM mock — returns different responses based on call order
        call_counter = {"count": 0}

        def mock_llm_side_effect(**kwargs):
            call_counter["count"] += 1
            messages = kwargs.get("messages", [])
            tools = kwargs.get("tools", None)
            last_msg = messages[-1]["content"] if messages else ""

            # Orchestrator: investigation plan
            if "investigation plan" in (last_msg or "").lower():
                return _make_mock_completion(MOCK_INVESTIGATION_PLAN)

            # Log Analytics Agent: tool-calling flow
            if tools and any(t.get("function", {}).get("name") == "search_error_logs" for t in tools):
                # First call: search logs
                if "Search" in (last_msg or "") or "search" in (last_msg or "").lower() or "Analyze" in (last_msg or ""):
                    return _make_mock_completion(None, MOCK_LOG_ANALYSIS_TOOL_CALLS)

                # After search results: parse traces
                if any(m.get("role") == "tool" for m in messages):
                    tool_msgs = [m for m in messages if m.get("role") == "tool"]
                    if len(tool_msgs) == 1:
                        return _make_mock_completion(None, MOCK_LOG_ANALYSIS_AFTER_SEARCH)
                    # After parse: final analysis
                    return _make_mock_completion(MOCK_LOG_ANALYSIS_FINAL)

            # SQL Inspector Agent: sequential tool calls
            if tools and any(t.get("function", {}).get("name") == "get_server_overview" for t in tools):
                tool_msgs = [m for m in messages if m.get("role") == "tool"]
                n_tools = len(tool_msgs)
                if n_tools == 0:
                    return _make_mock_completion(None, MOCK_SQL_TOOL_CALLS_1)
                elif n_tools == 1:
                    return _make_mock_completion(None, MOCK_SQL_TOOL_CALLS_2)
                elif n_tools == 2:
                    return _make_mock_completion(None, MOCK_SQL_TOOL_CALLS_3)
                elif n_tools == 3:
                    return _make_mock_completion(None, MOCK_SQL_TOOL_CALLS_4)
                elif n_tools == 4:
                    return _make_mock_completion(None, MOCK_SQL_TOOL_CALLS_5)
                else:
                    return _make_mock_completion(MOCK_SQL_ANALYSIS_FINAL)

            # Orchestrator: root cause synthesis
            if "synthesize" in (last_msg or "").lower() or "root cause" in (last_msg or "").lower():
                return _make_mock_completion(MOCK_ROOT_CAUSE)

            # Remediation Agent: tool-calling flow
            if tools and any(t.get("function", {}).get("name") == "search_knowledge_base" for t in tools):
                tool_msgs = [m for m in messages if m.get("role") == "tool"]
                n_tools = len(tool_msgs)
                if n_tools == 0:
                    return _make_mock_completion(None, MOCK_REMEDIATION_TOOL_CALLS_1)
                elif n_tools == 1:
                    return _make_mock_completion(None, MOCK_REMEDIATION_TOOL_CALLS_2)
                elif n_tools == 2:
                    return _make_mock_completion(None, MOCK_REMEDIATION_TOOL_CALLS_3)
                else:
                    return _make_mock_completion(MOCK_REMEDIATION_FINAL)

            # Fallback: return a generic final response
            return _make_mock_completion(
                "Analysis complete. Please refer to the detailed findings above."
            )

        # Patch ALL agents' LLM clients
        mock_create = AsyncMock(side_effect=mock_llm_side_effect)
        with patch.object(orchestrator._llm_client.chat.completions, "create", mock_create), \
             patch.object(log_agent._llm_client.chat.completions, "create", mock_create), \
             patch.object(sql_agent._llm_client.chat.completions, "create", mock_create), \
             patch.object(rem_agent._llm_client.chat.completions, "create", mock_create):

            # Fire the test alert
            alert = create_test_alert()
            incident = await orchestrator.process_alert(alert)

        # ── Assertions ─────────────────────────────────────────────

        # 1. Incident was created with correct ID format
        assert incident.id.startswith("INC-")

        # 2. State machine reached REMEDIATED (auto-approved)
        assert incident.status in (
            IncidentStatus.REMEDIATED, IncidentStatus.APPROVED
        ), f"Expected REMEDIATED/APPROVED, got {incident.status}"

        # 3. Investigation plan was generated
        assert incident.investigation_plan is not None
        assert len(incident.investigation_plan) > 0

        # 4. Analysis results from both specialists
        assert len(incident.analysis_results) >= 2
        agent_names = [r.agent_name for r in incident.analysis_results]
        assert "LogAnalyticsAgent" in agent_names
        assert "SQLInspectorAgent" in agent_names

        # 5. Root cause summary was synthesized
        assert incident.root_cause_summary is not None
        assert len(incident.root_cause_summary) > 0

        # 6. Remediation plan was generated
        assert incident.remediation_plan is not None
        assert len(incident.remediation_plan.title) > 0
        assert incident.remediation_plan.risk_level in ("LOW", "MEDIUM", "HIGH", "CRITICAL")

        # 7. HITL approval was obtained (auto-approve)
        assert incident.approval_status == "APPROVED"
        assert incident.approved_by is not None

        # 8. Timeline has multiple entries covering the lifecycle
        assert len(incident.timeline) >= 5  # At minimum: RECEIVED, ANALYZING(x3), AWAITING_APPROVAL, APPROVED, REMEDIATED

        # 9. Timeline covers the expected status transitions
        timeline_statuses = [e.status for e in incident.timeline]
        assert IncidentStatus.RECEIVED in timeline_statuses
        assert IncidentStatus.ANALYZING in timeline_statuses
        assert IncidentStatus.AWAITING_APPROVAL in timeline_statuses

        # 10. Verify observability logs were written to MongoDB
        await inspect_hook.flush()
        obs_events = await mongo.find_documents(
            "observability_events", {"incident_id": incident.id}
        )
        assert len(obs_events) > 0, "No observability events were logged"

        # Check for different event types
        event_types = set(e.get("event_type") for e in obs_events)
        assert "state_transition" in event_types, "No state transitions logged"

        # 11. Verify tool calls were logged
        tool_logs = await mongo.find_documents(
            "tool_calls", {"incident_id": incident.id}
        )
        assert len(tool_logs) > 0, "No tool call logs found"

        # 12. Verify incident was stored in MongoDB
        stored = await mongo.get_incident(incident.id)
        assert stored is not None

        print(f"\n✅ Full pipeline test PASSED")
        print(f"   Incident: {incident.id}")
        print(f"   Status: {incident.status.value}")
        print(f"   Timeline entries: {len(incident.timeline)}")
        print(f"   Observability events: {len(obs_events)}")
        print(f"   Tool call logs: {len(tool_logs)}")
        print(f"   LLM calls: {call_counter['count']}")


# ── Integration Test: Seed Data Integrity ─────────────────────────────

class TestSeedDataIntegrity:
    """Verify that seeded data creates a realistic testing environment."""

    @pytest.mark.asyncio
    async def test_sql_seed_completeness(self, seeded_clients):
        _, sql = seeded_clients

        servers = await sql.get_server_overview()
        assert len(servers) == 5, f"Expected 5 servers, got {len(servers)}"

        pools = await sql.get_connection_pool_status()
        assert len(pools) == 10, f"Expected 10 databases, got {len(pools)}"

        queries = await sql.get_long_running_queries(1000.0)
        assert len(queries) >= 3, f"Expected ≥3 long queries, got {len(queries)}"

        locks = await sql.get_lock_info()
        assert len(locks) >= 4, f"Expected ≥4 locks, got {len(locks)}"

        missing = await sql.get_missing_indexes()
        assert len(missing) >= 4, f"Expected ≥4 missing indexes, got {len(missing)}"

    @pytest.mark.asyncio
    async def test_mongo_seed_completeness(self, seeded_clients):
        mongo, _ = seeded_clients

        logs = await mongo.find_documents("application_logs")
        assert len(logs) >= 7, f"Expected ≥7 log entries, got {len(logs)}"

        # Verify error types
        error_types = set(l.get("error_type") for l in logs)
        assert "ConnectionTimeout" in error_types
        assert "DeadlockDetected" in error_types
        assert "SlowQuery" in error_types


# ── Run directly ──────────────────────────────────────────────────────

if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short", "-x"])
