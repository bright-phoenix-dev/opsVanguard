"""
OpsVanguard — SQL Inspector Agent
====================================
Specialist agent for database infrastructure inspection.
Executes read-only relational metadata queries against the SQL
environment to identify deadlocks, connection issues, missing
indexes, and long-running query bottlenecks.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from agents.base import BaseAgent
from config import Settings
from database.sql_client import SQLClient
from observability.inspect_hooks import InspectHook

logger = logging.getLogger("opsvanguard.agents.sql_inspector")


class SQLInspectorAgent(BaseAgent):
    """
    Specialist DBA-level agent for infrastructure inspection.
    All tool functions delegate to the SQLClient with read-only enforcement.
    """

    def __init__(
        self,
        settings: Settings,
        inspect_hook: InspectHook,
        sql_client: SQLClient,
    ) -> None:
        super().__init__(settings, inspect_hook)
        self._sql = sql_client

        # Register tool functions
        self.register_tool("check_active_connections", self._check_active_connections)
        self.register_tool("find_long_running_queries", self._find_long_running_queries)
        self.register_tool("detect_deadlocks", self._detect_deadlocks)
        self.register_tool("analyze_missing_indexes", self._analyze_missing_indexes)
        self.register_tool("get_connection_pool_status", self._get_connection_pool_status)
        self.register_tool("get_server_overview", self._get_server_overview)

    @property
    def name(self) -> str:
        return "SQLInspectorAgent"

    @property
    def system_prompt(self) -> str:
        return (
            "You are an expert Database Administrator (DBA) specializing in PostgreSQL "
            "and relational database performance analysis. Your role is to inspect the "
            "database infrastructure, identify performance bottlenecks, detect deadlocks, "
            "and assess connection pool health.\n\n"
            "You have access to the following tools:\n"
            "1. check_active_connections — View currently active database connections\n"
            "2. find_long_running_queries — Identify queries exceeding duration thresholds\n"
            "3. detect_deadlocks — Check for lock contention and potential deadlocks\n"
            "4. analyze_missing_indexes — Find tables lacking optimal index coverage\n"
            "5. get_connection_pool_status — View connection pool utilization per database\n"
            "6. get_server_overview — High-level overview of all database servers\n\n"
            "When investigating an incident:\n"
            "- Start with a server overview to understand the infrastructure state\n"
            "- Check connection pool status for saturation indicators\n"
            "- Look for long-running queries that may be holding resources\n"
            "- Check for deadlocks or lock contention\n"
            "- Identify missing indexes that could be causing slow queries\n\n"
            "Provide specific, actionable findings with exact data from the queries. "
            "Cite server hostnames, database names, query texts, and durations."
        )

    def get_tool_definitions(self) -> List[Dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "check_active_connections",
                    "description": (
                        "Query active database connections with server info. "
                        "Shows client IPs, applications, connection states, and wait events."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "required": [],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "find_long_running_queries",
                    "description": (
                        "Identify currently running queries that exceed a duration threshold. "
                        "Shows query text, duration, user, and execution plan info."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "threshold_ms": {
                                "type": "number",
                                "description": "Duration threshold in milliseconds (default: 5000)",
                            },
                        },
                        "required": [],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "detect_deadlocks",
                    "description": (
                        "Check for active locks and potential deadlock situations. "
                        "Shows lock types, tables involved, and blocking/waiting queries."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "required": [],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "analyze_missing_indexes",
                    "description": (
                        "Identify tables with missing index recommendations. "
                        "Shows suggested columns, estimated improvement, and query patterns."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "required": [],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_connection_pool_status",
                    "description": (
                        "View connection pool utilization per database, including "
                        "max connections, current usage, and utilization percentage."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "required": [],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_server_overview",
                    "description": (
                        "Get a high-level overview of all database servers, including "
                        "hostname, status, resources, and database count."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "required": [],
                    },
                },
            },
        ]

    # ── Tool Implementations ──────────────────────────────────────────

    async def _check_active_connections(self) -> Dict[str, Any]:
        """Query active database connections."""
        try:
            connections = await self._sql.get_active_connections()
            return {
                "total_active": len(connections),
                "connections": connections,
            }
        except Exception as e:
            return {"error": str(e), "total_active": 0, "connections": []}

    async def _find_long_running_queries(
        self, threshold_ms: float = 5000.0
    ) -> Dict[str, Any]:
        """Find queries exceeding the duration threshold."""
        try:
            queries = await self._sql.get_long_running_queries(threshold_ms)
            return {
                "threshold_ms": threshold_ms,
                "total_found": len(queries),
                "queries": queries,
            }
        except Exception as e:
            return {"error": str(e), "total_found": 0, "queries": []}

    async def _detect_deadlocks(self) -> Dict[str, Any]:
        """Check for locks and potential deadlocks."""
        try:
            locks = await self._sql.get_lock_info()
            # Identify actual deadlocks (waiting locks)
            deadlocks = [l for l in locks if not l.get("granted", True)]
            granted_locks = [l for l in locks if l.get("granted", True)]
            return {
                "total_locks": len(locks),
                "granted_locks": len(granted_locks),
                "waiting_locks": len(deadlocks),
                "has_potential_deadlock": len(deadlocks) > 0,
                "locks": locks,
            }
        except Exception as e:
            return {"error": str(e), "total_locks": 0, "locks": []}

    async def _analyze_missing_indexes(self) -> Dict[str, Any]:
        """Find tables with missing index recommendations."""
        try:
            missing = await self._sql.get_missing_indexes()
            return {
                "total_missing": len(missing),
                "missing_indexes": missing,
            }
        except Exception as e:
            return {"error": str(e), "total_missing": 0, "missing_indexes": []}

    async def _get_connection_pool_status(self) -> Dict[str, Any]:
        """Get connection pool utilization per database."""
        try:
            pools = await self._sql.get_connection_pool_status()
            # Flag any pool above 80% utilization
            critical = [p for p in pools if (p.get("utilization_pct") or 0) > 80]
            return {
                "total_databases": len(pools),
                "critical_pools": len(critical),
                "pools": pools,
            }
        except Exception as e:
            return {"error": str(e), "total_databases": 0, "pools": []}

    async def _get_server_overview(self) -> Dict[str, Any]:
        """Get high-level server overview."""
        try:
            servers = await self._sql.get_server_overview()
            degraded = [s for s in servers if s.get("status") != "healthy"]
            return {
                "total_servers": len(servers),
                "degraded_servers": len(degraded),
                "servers": servers,
            }
        except Exception as e:
            return {"error": str(e), "total_servers": 0, "servers": []}

    # ── High-Level Inspection Entry Point ─────────────────────────────

    async def inspect_infrastructure(
        self, alert_context: str, incident_id: str
    ) -> str:
        """
        Run a full infrastructure inspection for an incident.
        The LLM drives tool usage via the chat loop.
        """
        messages = [
            {
                "role": "user",
                "content": (
                    f"Investigate the database infrastructure for the following alert:\n\n"
                    f"{alert_context}\n\n"
                    "Use your tools to perform a comprehensive infrastructure check:\n"
                    "1. Get a server overview to assess overall infrastructure health\n"
                    "2. Check connection pool status for capacity issues\n"
                    "3. Find any long-running queries that may be causing problems\n"
                    "4. Detect any deadlocks or lock contention\n"
                    "5. Analyze missing indexes that could improve performance\n\n"
                    "Provide a structured report with:\n"
                    "- Server health status across all hosts\n"
                    "- Connection pool utilization (flag any above 80%)\n"
                    "- Long-running queries with their durations and impact\n"
                    "- Lock contention details if any\n"
                    "- Missing index recommendations\n"
                    "- Your overall infrastructure assessment"
                ),
            }
        ]
        return await self.chat(messages, incident_id)
