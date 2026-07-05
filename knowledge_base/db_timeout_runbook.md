# Database Connection Timeout Runbook

## Symptoms
- HTTP 504 Gateway Timeout responses from application services
- `SQLTransientConnectionException` or `PSQLException: Connection refused` in application logs
- Connection pool exhaustion (active connections near or at max_connections)
- Increasing request queue depth and response latency

## Common Root Causes

### 1. Connection Pool Exhaustion
- Too many concurrent requests overwhelming the connection pool
- Leaked connections not being returned to the pool
- Long-running queries holding connections open

### 2. Long-Running Queries
- Missing indexes causing full table scans
- Unoptimized JOIN operations on large tables
- Lock contention causing query queueing

### 3. Server Resource Saturation
- High CPU utilization on the database server
- Memory pressure causing swap usage
- Disk I/O bottleneck

## Diagnostic Steps

1. **Check connection pool status**:
   ```sql
   SELECT count(*) AS total_connections,
          count(*) FILTER (WHERE state = 'active') AS active,
          count(*) FILTER (WHERE state = 'idle') AS idle,
          count(*) FILTER (WHERE state = 'idle in transaction') AS idle_in_txn
   FROM pg_stat_activity
   WHERE datname = 'your_database';
   ```

2. **Identify long-running queries**:
   ```sql
   SELECT pid, now() - pg_stat_activity.query_start AS duration,
          query, state
   FROM pg_stat_activity
   WHERE (now() - pg_stat_activity.query_start) > interval '5 seconds'
   ORDER BY duration DESC;
   ```

3. **Check for lock contention**:
   ```sql
   SELECT blocked_locks.pid AS blocked_pid,
          blocking_locks.pid AS blocking_pid,
          blocked_activity.query AS blocked_query,
          blocking_activity.query AS blocking_query
   FROM pg_catalog.pg_locks blocked_locks
   JOIN pg_catalog.pg_locks blocking_locks
     ON blocking_locks.locktype = blocked_locks.locktype;
   ```

## Remediation Scripts

### Kill Long-Running Queries (> 30 seconds)
```sql
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE duration > interval '30 seconds'
  AND state = 'active'
  AND query NOT ILIKE '%pg_stat_activity%';
```

### Increase Connection Pool Size
```
# Application-level (HikariCP)
spring.datasource.hikari.maximum-pool-size=250
spring.datasource.hikari.minimum-idle=20
spring.datasource.hikari.idle-timeout=300000
spring.datasource.hikari.connection-timeout=20000

# Database-level
ALTER SYSTEM SET max_connections = 300;
SELECT pg_reload_conf();
```

### Connection Pool Tuning Parameters
| Parameter | Current | Recommended | Impact |
|-----------|---------|-------------|--------|
| max_connections | 200 | 300 | Higher capacity but more memory |
| idle_timeout | 600s | 300s | Faster connection recycling |
| connection_timeout | 30s | 20s | Faster failure detection |
| leak_detection_threshold | 0 | 60s | Detect connection leaks |

### Emergency: Restart Connection Pool
```bash
# Graceful restart of the application connection pool
curl -X POST http://localhost:8080/actuator/restart

# If application is unresponsive, restart the service
systemctl restart order-service
```

## Prevention
- Implement connection pool monitoring with alerting at 80% capacity
- Add query timeout limits (statement_timeout = '30s')
- Regular index optimization reviews
- Enable slow query logging (log_min_duration_statement = '5s')
