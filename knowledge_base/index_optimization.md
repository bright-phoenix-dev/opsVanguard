# Index Optimization Runbook

## Symptoms
- Slow query performance with sequential scans on large tables
- High disk I/O and CPU usage during query execution
- Query planner showing `Seq Scan` instead of `Index Scan`
- Increasing query duration over time as table sizes grow

## Common Root Causes

### 1. Missing Indexes
- Queries filtering on columns without indexes
- JOIN operations on unindexed foreign keys
- ORDER BY on non-indexed columns

### 2. Bloated or Unused Indexes
- Indexes that are never used by the query planner
- Indexes with high dead tuple ratios
- Duplicate or overlapping indexes

### 3. Suboptimal Index Types
- B-tree indexes on low-cardinality columns
- Missing partial indexes for filtered queries
- No covering indexes for frequently accessed column sets

## Diagnostic Steps

1. **Find missing indexes**:
   ```sql
   SELECT relname AS table_name,
          seq_scan - idx_scan AS too_much_seq,
          CASE WHEN seq_scan - idx_scan > 0
               THEN 'Missing Index'
               ELSE 'OK'
          END AS status,
          pg_size_pretty(pg_relation_size(relid)) AS table_size
   FROM pg_stat_user_tables
   WHERE seq_scan - idx_scan > 0
   ORDER BY too_much_seq DESC
   LIMIT 20;
   ```

2. **Identify unused indexes**:
   ```sql
   SELECT indexrelid::regclass AS index_name,
          relid::regclass AS table_name,
          idx_scan AS times_used,
          pg_size_pretty(pg_relation_size(indexrelid)) AS index_size
   FROM pg_stat_user_indexes
   WHERE idx_scan = 0
   ORDER BY pg_relation_size(indexrelid) DESC;
   ```

3. **Analyze query plans**:
   ```sql
   EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
   SELECT * FROM orders WHERE user_id = 123 AND created_at > '2025-01-01';
   ```

## Remediation Scripts

### Create Missing Indexes
```sql
-- Composite index for the most common query pattern
CREATE INDEX CONCURRENTLY idx_orders_user_created
ON orders (user_id, created_at DESC);

-- Partial index for active records only
CREATE INDEX CONCURRENTLY idx_inventory_low_stock
ON inventory (warehouse_id, quantity)
WHERE quantity < reorder_point;

-- Covering index to avoid heap lookups
CREATE INDEX CONCURRENTLY idx_sessions_user_expiry
ON sessions (user_id, expires_at)
INCLUDE (session_token, last_activity);
```

### Remove Unused Indexes
```sql
-- Verify the index is truly unused, then drop
DROP INDEX CONCURRENTLY IF EXISTS idx_old_unused_index;
```

### Rebuild Bloated Indexes
```sql
-- Rebuild without blocking concurrent operations
REINDEX INDEX CONCURRENTLY idx_orders_user_created;
```

## Index Sizing Guidelines

| Table Rows | Recommended Max Indexes | Notes |
|-----------|------------------------|-------|
| < 10K | 3-5 | Seq scans may be faster |
| 10K - 1M | 5-8 | Focus on WHERE clause columns |
| 1M - 100M | 8-12 | Consider partial and covering indexes |
| > 100M | 10-15 | Minimize write overhead |

## Prevention
- Review slow query logs weekly
- Run `ANALYZE` after bulk data loads
- Monitor index usage with pg_stat_user_indexes
- Use `CREATE INDEX CONCURRENTLY` to avoid table locks
- Set up automated missing index detection alerts
