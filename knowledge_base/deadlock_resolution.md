# Deadlock Resolution Runbook

## Symptoms
- `PSQLException: ERROR: deadlock detected` in application logs
- Transaction rollbacks increasing
- Intermittent 500 errors on write-heavy endpoints
- Lock wait times exceeding thresholds

## Common Root Causes

### 1. Inconsistent Lock Ordering
- Multiple transactions acquiring locks on the same tables in different orders
- Example: Transaction A locks Table1 then Table2, while Transaction B locks Table2 then Table1

### 2. Long-Running Transactions
- Transactions holding locks for extended periods
- Missing index causing slow UPDATE/DELETE operations within transactions

### 3. Bulk Operations
- Large batch updates competing with OLTP transactions
- Missing row-level locking hints

## Diagnostic Steps

1. **View current locks**:
   ```sql
   SELECT l.locktype, l.relation::regclass, l.mode,
          l.granted, a.pid, a.query
   FROM pg_locks l
   JOIN pg_stat_activity a ON l.pid = a.pid
   WHERE NOT l.granted
   ORDER BY a.query_start;
   ```

2. **Detect deadlock chains**:
   ```sql
   SELECT blocked.pid AS blocked_pid,
          blocked.query AS blocked_query,
          blocking.pid AS blocking_pid,
          blocking.query AS blocking_query,
          blocked.query_start AS blocked_since
   FROM pg_stat_activity blocked
   JOIN pg_locks bl ON bl.pid = blocked.pid AND NOT bl.granted
   JOIN pg_locks kl ON kl.transactionid = bl.transactionid AND kl.granted
   JOIN pg_stat_activity blocking ON kl.pid = blocking.pid;
   ```

## Remediation Scripts

### Terminate Blocking Sessions
```sql
-- Identify and terminate the blocking process
SELECT pg_terminate_backend(blocking_pid)
FROM (
    SELECT kl.pid AS blocking_pid
    FROM pg_locks bl
    JOIN pg_locks kl ON kl.transactionid = bl.transactionid AND kl.granted
    WHERE NOT bl.granted
) blockers;
```

### Set Lock Timeout
```sql
-- Prevent indefinite lock waits
SET lock_timeout = '10s';
SET deadlock_timeout = '5s';

-- System-wide
ALTER SYSTEM SET deadlock_timeout = '5s';
ALTER SYSTEM SET lock_timeout = '10s';
SELECT pg_reload_conf();
```

### Application-Level Fix: Consistent Lock Ordering
```python
# BEFORE (deadlock-prone)
async def transfer(from_id, to_id, amount):
    await lock_account(from_id)   # Could deadlock if concurrent
    await lock_account(to_id)     # reverse transfer exists

# AFTER (deadlock-safe)
async def transfer(from_id, to_id, amount):
    first, second = sorted([from_id, to_id])
    await lock_account(first)
    await lock_account(second)
```

## Prevention
- Always acquire locks in a consistent, deterministic order
- Keep transactions as short as possible
- Use advisory locks for complex coordination
- Monitor pg_stat_activity for long-running transactions
- Set statement_timeout and lock_timeout at the application level
