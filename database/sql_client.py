"""
OpsVanguard — SQL Client
==========================
Async SQLite client representing the mock enterprise infrastructure ledger.
Provides read-only query execution with safety guards.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiosqlite

logger = logging.getLogger("opsvanguard.database.sql")

# SQL keywords that are forbidden in agent-generated queries
_DESTRUCTIVE_KEYWORDS = {
    "DROP", "DELETE", "TRUNCATE", "ALTER", "INSERT", "UPDATE",
    "CREATE", "REPLACE", "ATTACH", "DETACH",
}


class SQLClient:
    """
    Async SQLite wrapper for the infrastructure ledger.
    Enforces read-only access to prevent destructive agent operations.
    """

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        self._connection: Optional[aiosqlite.Connection] = None

    async def initialize(self) -> None:
        """Create the database and bootstrap the schema."""
        self._connection = await aiosqlite.connect(self._db_path)
        self._connection.row_factory = aiosqlite.Row
        await self._create_schema()
        logger.info("SQLite infrastructure ledger initialized at %s", self._db_path)

    async def close(self) -> None:
        """Close the SQLite connection."""
        if self._connection:
            await self._connection.close()
            logger.info("SQLite connection closed")

    async def _create_schema(self) -> None:
        """Bootstrap the infrastructure ledger tables."""
        assert self._connection is not None
        await self._connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS servers (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                hostname    TEXT NOT NULL UNIQUE,
                ip_address  TEXT NOT NULL,
                role        TEXT NOT NULL DEFAULT 'database',
                cpu_cores   INTEGER DEFAULT 8,
                memory_gb   INTEGER DEFAULT 32,
                status      TEXT NOT NULL DEFAULT 'healthy',
                region      TEXT DEFAULT 'us-east-1',
                created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS databases (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                server_id       INTEGER NOT NULL REFERENCES servers(id),
                name            TEXT NOT NULL,
                engine          TEXT NOT NULL DEFAULT 'PostgreSQL',
                version         TEXT DEFAULT '15.4',
                size_gb         REAL DEFAULT 0.0,
                max_connections INTEGER DEFAULT 200,
                current_connections INTEGER DEFAULT 0,
                status          TEXT NOT NULL DEFAULT 'online',
                created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS connections (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                database_id     INTEGER NOT NULL REFERENCES databases(id),
                client_ip       TEXT,
                client_app      TEXT,
                state           TEXT NOT NULL DEFAULT 'idle',
                connected_since TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_activity   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                wait_event      TEXT
            );

            CREATE TABLE IF NOT EXISTS query_log (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                database_id     INTEGER NOT NULL REFERENCES databases(id),
                query_text      TEXT NOT NULL,
                state           TEXT NOT NULL DEFAULT 'running',
                duration_ms     REAL DEFAULT 0.0,
                rows_affected   INTEGER DEFAULT 0,
                user_name       TEXT DEFAULT 'app_service',
                started_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                plan_info       TEXT
            );

            CREATE TABLE IF NOT EXISTS locks (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                database_id     INTEGER NOT NULL REFERENCES databases(id),
                lock_type       TEXT NOT NULL,
                table_name      TEXT NOT NULL,
                granted         BOOLEAN DEFAULT 1,
                holder_query_id INTEGER REFERENCES query_log(id),
                waiter_query_id INTEGER REFERENCES query_log(id),
                wait_duration_ms REAL DEFAULT 0.0,
                detected_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS indexes (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                database_id     INTEGER NOT NULL REFERENCES databases(id),
                table_name      TEXT NOT NULL,
                index_name      TEXT,
                columns         TEXT NOT NULL,
                is_unique       BOOLEAN DEFAULT 0,
                is_primary      BOOLEAN DEFAULT 0,
                size_mb         REAL DEFAULT 0.0,
                usage_count     INTEGER DEFAULT 0,
                last_used       TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS missing_indexes (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                database_id     INTEGER NOT NULL REFERENCES databases(id),
                table_name      TEXT NOT NULL,
                suggested_columns TEXT NOT NULL,
                avg_query_cost  REAL DEFAULT 0.0,
                estimated_improvement REAL DEFAULT 0.0,
                query_pattern   TEXT,
                detected_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        await self._connection.commit()

    # ── Query Execution ───────────────────────────────────────────────

    def _validate_query(self, sql: str) -> None:
        """Reject destructive SQL queries."""
        upper = sql.strip().upper()
        first_word = upper.split()[0] if upper.split() else ""
        if first_word in _DESTRUCTIVE_KEYWORDS:
            raise PermissionError(
                f"Destructive SQL operation '{first_word}' is not permitted. "
                "Only SELECT queries are allowed for agent inspection."
            )

    async def execute_query(self, sql: str) -> List[Dict[str, Any]]:
        """Execute a read-only SQL query and return results as dicts."""
        self._validate_query(sql)
        assert self._connection is not None
        try:
            cursor = await self._connection.execute(sql)
            rows = await cursor.fetchall()
            if not rows:
                return []
            columns = [desc[0] for desc in cursor.description]
            return [dict(zip(columns, row)) for row in rows]
        except Exception as e:
            logger.error("SQL execution error: %s | Query: %s", e, sql)
            raise

    # ── Pre-built Inspection Queries ──────────────────────────────────

    async def get_active_connections(self) -> List[Dict[str, Any]]:
        """Get all active database connections with server info."""
        return await self.execute_query(
            """
            SELECT c.id, c.client_ip, c.client_app, c.state,
                   c.connected_since, c.wait_event,
                   d.name AS database_name,
                   s.hostname AS server
            FROM connections c
            JOIN databases d ON c.database_id = d.id
            JOIN servers s ON d.server_id = s.id
            WHERE c.state != 'idle'
            ORDER BY c.connected_since ASC
            """
        )

    async def get_long_running_queries(
        self, threshold_ms: float = 5000.0
    ) -> List[Dict[str, Any]]:
        """Identify queries exceeding the given duration threshold."""
        return await self.execute_query(
            f"""
            SELECT q.id, q.query_text, q.state, q.duration_ms,
                   q.user_name, q.started_at, q.plan_info,
                   d.name AS database_name,
                   s.hostname AS server
            FROM query_log q
            JOIN databases d ON q.database_id = d.id
            JOIN servers s ON d.server_id = s.id
            WHERE q.duration_ms > {threshold_ms}
              AND q.state = 'running'
            ORDER BY q.duration_ms DESC
            """
        )

    async def get_lock_info(self) -> List[Dict[str, Any]]:
        """Retrieve active locks and potential deadlocks."""
        return await self.execute_query(
            """
            SELECT l.id, l.lock_type, l.table_name, l.granted,
                   l.wait_duration_ms, l.detected_at,
                   d.name AS database_name,
                   s.hostname AS server,
                   hq.query_text AS holder_query,
                   wq.query_text AS waiter_query
            FROM locks l
            JOIN databases d ON l.database_id = d.id
            JOIN servers s ON d.server_id = s.id
            LEFT JOIN query_log hq ON l.holder_query_id = hq.id
            LEFT JOIN query_log wq ON l.waiter_query_id = wq.id
            ORDER BY l.wait_duration_ms DESC
            """
        )

    async def get_missing_indexes(self) -> List[Dict[str, Any]]:
        """Identify tables with missing index recommendations."""
        return await self.execute_query(
            """
            SELECT mi.id, mi.table_name, mi.suggested_columns,
                   mi.avg_query_cost, mi.estimated_improvement,
                   mi.query_pattern,
                   d.name AS database_name,
                   s.hostname AS server
            FROM missing_indexes mi
            JOIN databases d ON mi.database_id = d.id
            JOIN servers s ON d.server_id = s.id
            ORDER BY mi.estimated_improvement DESC
            """
        )

    async def get_connection_pool_status(self) -> List[Dict[str, Any]]:
        """Get connection pool utilization per database."""
        return await self.execute_query(
            """
            SELECT d.name AS database_name,
                   s.hostname AS server,
                   d.max_connections,
                   d.current_connections,
                   ROUND(CAST(d.current_connections AS REAL) / d.max_connections * 100, 1)
                       AS utilization_pct,
                   d.status
            FROM databases d
            JOIN servers s ON d.server_id = s.id
            ORDER BY utilization_pct DESC
            """
        )

    async def get_server_overview(self) -> List[Dict[str, Any]]:
        """Get a high-level overview of all servers."""
        return await self.execute_query(
            """
            SELECT s.hostname, s.ip_address, s.role, s.cpu_cores,
                   s.memory_gb, s.status, s.region,
                   COUNT(d.id) AS database_count
            FROM servers s
            LEFT JOIN databases d ON d.server_id = s.id
            GROUP BY s.id
            ORDER BY s.hostname
            """
        )

    # ── Internal Write (for seeding only) ─────────────────────────────

    async def _execute_write(self, sql: str, params: tuple = ()) -> int:
        """Internal write method used only for seeding data."""
        assert self._connection is not None
        cursor = await self._connection.execute(sql, params)
        await self._connection.commit()
        return cursor.rowcount
