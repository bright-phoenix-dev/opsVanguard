"""
OpsVanguard — Seed Data
========================
Seeds both the SQLite infrastructure ledger and MongoDB application logs
with realistic mock data for demo and testing.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone, timedelta

from database.mongo_client import MongoDBClient
from database.sql_client import SQLClient

logger = logging.getLogger("opsvanguard.database.seed")


async def seed_sql_infrastructure(sql_client: SQLClient) -> None:
    """Populate the SQLite infra ledger with realistic mock servers, databases, etc."""

    # ── Servers ───────────────────────────────────────────────────────
    servers = [
        ("prod-db-01", "10.0.1.10", "primary-database", 16, 64, "healthy", "us-east-1"),
        ("prod-db-02", "10.0.1.11", "replica-database", 16, 64, "healthy", "us-east-1"),
        ("prod-db-03", "10.0.2.10", "primary-database", 8, 32, "degraded", "us-west-2"),
        ("prod-db-04", "10.0.2.11", "replica-database", 8, 32, "healthy", "us-west-2"),
        ("prod-db-05", "10.0.3.10", "analytics-database", 32, 128, "healthy", "eu-west-1"),
    ]
    for s in servers:
        await sql_client._execute_write(
            "INSERT OR IGNORE INTO servers (hostname, ip_address, role, cpu_cores, memory_gb, status, region) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            s,
        )

    # ── Databases ─────────────────────────────────────────────────────
    databases = [
        (1, "orders_db", "PostgreSQL", "15.4", 245.8, 200, 187, "online"),
        (1, "users_db", "PostgreSQL", "15.4", 89.3, 150, 42, "online"),
        (2, "orders_db_replica", "PostgreSQL", "15.4", 245.8, 200, 95, "online"),
        (3, "inventory_db", "PostgreSQL", "14.9", 178.2, 100, 98, "degraded"),
        (3, "payments_db", "PostgreSQL", "15.4", 56.7, 100, 89, "online"),
        (4, "inventory_db_replica", "PostgreSQL", "14.9", 178.2, 100, 34, "online"),
        (5, "analytics_warehouse", "PostgreSQL", "16.1", 1024.5, 50, 12, "online"),
        (5, "reporting_db", "PostgreSQL", "16.1", 89.0, 50, 8, "online"),
        (1, "sessions_db", "PostgreSQL", "15.4", 12.5, 300, 278, "online"),
        (3, "notifications_db", "PostgreSQL", "14.9", 34.1, 80, 76, "online"),
    ]
    for d in databases:
        await sql_client._execute_write(
            "INSERT OR IGNORE INTO databases (server_id, name, engine, version, size_gb, "
            "max_connections, current_connections, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            d,
        )

    # ── Active Connections (simulating pool saturation) ────────────────
    connections = [
        (1, "10.0.5.20", "order-service", "active", "Lock"),
        (1, "10.0.5.21", "order-service", "active", "IO"),
        (1, "10.0.5.22", "payment-gateway", "active", "Lock"),
        (4, "10.0.5.30", "inventory-service", "active", "IO"),
        (4, "10.0.5.31", "inventory-service", "idle in transaction", "Lock"),
        (9, "10.0.5.40", "auth-service", "active", "BufferPin"),
        (9, "10.0.5.41", "session-manager", "active", None),
        (10, "10.0.5.50", "notification-worker", "active", "IO"),
    ]
    for c in connections:
        await sql_client._execute_write(
            "INSERT INTO connections (database_id, client_ip, client_app, state, wait_event) "
            "VALUES (?, ?, ?, ?, ?)",
            c,
        )

    # ── Long-Running Queries ──────────────────────────────────────────
    now_str = datetime.now(timezone.utc).isoformat()
    queries = [
        (1, "SELECT o.*, u.email FROM orders o JOIN users u ON o.user_id = u.id WHERE o.created_at > '2025-01-01' ORDER BY o.total DESC",
         "running", 45230.5, 0, "app_service", "Seq Scan on orders; cost=0.00..982345.12"),
        (1, "UPDATE orders SET status = 'processing' WHERE id IN (SELECT id FROM order_queue WHERE priority > 5 LIMIT 1000)",
         "running", 32100.8, 0, "batch_worker", "Nested Loop; cost=1234.56..456789.00"),
        (4, "SELECT * FROM inventory WHERE warehouse_id = 3 AND quantity < reorder_point",
         "running", 28750.3, 0, "inventory-service", "Seq Scan on inventory; rows=500000"),
        (9, "SELECT s.*, u.last_login FROM sessions s JOIN users u ON s.user_id = u.id WHERE s.expires_at < NOW()",
         "running", 15200.0, 0, "session-cleanup", "Hash Join; cost=5000.00..120000.00"),
        (5, "DELETE FROM payments WHERE status = 'failed' AND created_at < '2024-06-01'",
         "running", 67800.2, 0, "db_maintenance", "Seq Scan on payments; rows=2000000"),
    ]
    for q in queries:
        await sql_client._execute_write(
            "INSERT INTO query_log (database_id, query_text, state, duration_ms, rows_affected, user_name, plan_info) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            q,
        )

    # ── Locks / Deadlocks ─────────────────────────────────────────────
    locks = [
        (1, "RowExclusiveLock", "orders", 0, 2, None, 0.0),       # granted lock
        (1, "RowExclusiveLock", "orders", 0, None, 1, 12500.0),   # waiting — deadlock potential
        (4, "AccessShareLock", "inventory", 1, 3, None, 0.0),      # granted
        (4, "ExclusiveLock", "inventory", 0, None, 3, 8900.0),     # waiting — blocked
    ]
    for l_entry in locks:
        await sql_client._execute_write(
            "INSERT INTO locks (database_id, lock_type, table_name, granted, "
            "holder_query_id, waiter_query_id, wait_duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
            l_entry,
        )

    # ── Missing Indexes ───────────────────────────────────────────────
    missing = [
        (1, "orders", "user_id, created_at", 982345.12, 85.3,
         "SELECT ... FROM orders WHERE user_id = ? AND created_at > ?"),
        (4, "inventory", "warehouse_id, quantity", 456789.0, 72.1,
         "SELECT * FROM inventory WHERE warehouse_id = ? AND quantity < ?"),
        (9, "sessions", "user_id, expires_at", 120000.0, 65.8,
         "SELECT ... FROM sessions WHERE user_id = ? AND expires_at < NOW()"),
        (5, "payments", "status, created_at", 890123.0, 78.5,
         "DELETE FROM payments WHERE status = ? AND created_at < ?"),
    ]
    for m in missing:
        await sql_client._execute_write(
            "INSERT INTO missing_indexes (database_id, table_name, suggested_columns, "
            "avg_query_cost, estimated_improvement, query_pattern) VALUES (?, ?, ?, ?, ?, ?)",
            m,
        )

    logger.info("SQLite infrastructure ledger seeded with mock data")


async def seed_mongo_application_logs(mongo_client: MongoDBClient) -> None:
    """Seed MongoDB with realistic application error logs for the demo."""

    now = datetime.now(timezone.utc)
    logs = [
        {
            "timestamp": (now - timedelta(minutes=15)).isoformat(),
            "level": "ERROR",
            "service": "order-service",
            "server": "prod-db-01",
            "error_type": "ConnectionTimeout",
            "message": "CRITICAL: Database connection timeout after 30000ms — pool exhausted. "
                       "java.sql.SQLTransientConnectionException: HikariPool-1 - Connection is not available, "
                       "request timed out after 30000ms.\n"
                       "  at com.zaxxer.hikari.pool.HikariPool.createTimeoutException(HikariPool.java:696)\n"
                       "  at com.zaxxer.hikari.pool.HikariPool.getConnection(HikariPool.java:197)\n"
                       "  at com.orderservice.repository.OrderRepository.findByUserId(OrderRepository.java:45)\n"
                       "  at com.orderservice.service.OrderService.getOrders(OrderService.java:112)\n"
                       "Caused by: org.postgresql.util.PSQLException: Connection refused: connect",
            "correlation_id": "req-a1b2c3d4-e5f6",
            "http_status": 504,
        },
        {
            "timestamp": (now - timedelta(minutes=14)).isoformat(),
            "level": "ERROR",
            "service": "order-service",
            "server": "prod-db-01",
            "error_type": "ConnectionTimeout",
            "message": "Database connection timeout 504 — unable to acquire connection from pool. "
                       "Active: 187/200, Idle: 0, Waiting: 45.\n"
                       "org.postgresql.util.PSQLException: FATAL: too many connections for role \"app_service\"\n"
                       "  at org.postgresql.core.v3.ConnectionFactoryImpl.doAuthentication(ConnectionFactoryImpl.java:615)\n"
                       "  at com.orderservice.config.DatabaseConfig.getConnection(DatabaseConfig.java:89)",
            "correlation_id": "req-b2c3d4e5-f6a7",
            "http_status": 504,
        },
        {
            "timestamp": (now - timedelta(minutes=12)).isoformat(),
            "level": "ERROR",
            "service": "payment-gateway",
            "server": "prod-db-01",
            "error_type": "DeadlockDetected",
            "message": "Deadlock detected while processing payment transaction.\n"
                       "org.postgresql.util.PSQLException: ERROR: deadlock detected\n"
                       "  Detail: Process 12345 waits for ShareLock on transaction 67890; "
                       "blocked by process 12346.\n"
                       "  Process 12346 waits for ShareLock on transaction 67891; "
                       "blocked by process 12345.\n"
                       "  at com.payments.service.PaymentProcessor.executeTransaction(PaymentProcessor.java:234)\n"
                       "  at com.payments.handler.PaymentHandler.processPayment(PaymentHandler.java:67)",
            "correlation_id": "req-c3d4e5f6-a7b8",
            "http_status": 500,
        },
        {
            "timestamp": (now - timedelta(minutes=10)).isoformat(),
            "level": "ERROR",
            "service": "inventory-service",
            "server": "prod-db-03",
            "error_type": "SlowQuery",
            "message": "Query execution exceeded threshold: 28750ms.\n"
                       "Query: SELECT * FROM inventory WHERE warehouse_id = 3 AND quantity < reorder_point\n"
                       "Plan: Seq Scan on inventory (cost=0.00..456789.00 rows=500000 width=128)\n"
                       "  Filter: ((warehouse_id = 3) AND (quantity < reorder_point))\n"
                       "  Rows Removed by Filter: 1500000\n"
                       "Warning: No index found for columns (warehouse_id, quantity)",
            "correlation_id": "req-d4e5f6a7-b8c9",
            "http_status": 200,
        },
        {
            "timestamp": (now - timedelta(minutes=8)).isoformat(),
            "level": "WARNING",
            "service": "session-manager",
            "server": "prod-db-01",
            "error_type": "PoolExhaustion",
            "message": "Connection pool nearing capacity: 278/300 active connections. "
                       "Session cleanup queries backing up. Estimated queue wait: 12.5s.",
            "correlation_id": "req-e5f6a7b8-c9d0",
            "http_status": 200,
        },
        {
            "timestamp": (now - timedelta(minutes=5)).isoformat(),
            "level": "ERROR",
            "service": "order-service",
            "server": "prod-db-01",
            "error_type": "ConnectionTimeout",
            "message": "CRITICAL: Database connection timeout 504. Service degradation detected.\n"
                       "java.sql.SQLTransientConnectionException: HikariPool-1 - Connection is not available, "
                       "request timed out after 30000ms.\n"
                       "  at com.orderservice.api.OrderController.listOrders(OrderController.java:78)\n"
                       "Upstream health check FAILED: /health/db returned 503 after 3 retries.",
            "correlation_id": "req-f6a7b8c9-d0e1",
            "http_status": 504,
        },
        {
            "timestamp": (now - timedelta(minutes=3)).isoformat(),
            "level": "ERROR",
            "service": "notification-worker",
            "server": "prod-db-03",
            "error_type": "ConnectionTimeout",
            "message": "Failed to send notification batch: database connection timeout.\n"
                       "psycopg2.OperationalError: could not connect to server: Connection timed out\n"
                       "  Is the server running on host \"prod-db-03\" (10.0.2.10) and accepting "
                       "TCP/IP connections on port 5432?\n"
                       "  at workers.notification_sender.send_batch(notification_sender.py:156)",
            "correlation_id": "req-a7b8c9d0-e1f2",
            "http_status": 500,
        },
    ]

    for log_entry in logs:
        await mongo_client.insert_document("application_logs", log_entry)

    logger.info("MongoDB seeded with %d application log entries", len(logs))


async def seed_all(
    sql_client: SQLClient, mongo_client: MongoDBClient
) -> None:
    """Seed all data stores."""
    await seed_sql_infrastructure(sql_client)
    await seed_mongo_application_logs(mongo_client)
    logger.info("All mock data seeded successfully")
