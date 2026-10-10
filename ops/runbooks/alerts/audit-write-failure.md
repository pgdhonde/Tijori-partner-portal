# Audit write or seal failure

**Alerts:** `AuditWriteFailure`, `AuditSealFailure` (security, page).

## What it means

- **Write failure:** an audit row could not be inserted.
  - Actions that record their audit in the same transaction (key release, grants, offboarding) roll
    back, so they fail closed. The user sees an error.
  - Denial records are written in a separate transaction. If those fail, the denial still happens,
    but its record is lost. That leaves a gap in the evidence.
- **Seal failure:** the daily verifier (`audit.verify_seals`) recomputed a seal from the rows and
  it did not match. Sealed rows, or a seal, changed (design §17.1).

## Steps

1. Check database health: storage, connections, and whether `partner_audit_events` has a partition
   for the current month.
   - A missing partition is the most common cause. The `partitions.ensure` job creates them every
     6 hours. If it is failing, the scheduler logs `scheduler_tick_failed`.
   - Create the partition by hand only through the reviewed migration path (`ops/runbooks/db-bootstrap.md`).
2. Logs: search `audit_write_failed`. The `event_type` label on the metric says which actions lost
   their records.
3. For a seal failure, search `audit_seal_mismatch` for the seal sequence numbers, and attach the
   verifier's recorded result to the incident ticket.
   - If the chain does not verify, rows changed after sealing. Escalate to Security immediately.
   - The WORM copies in the `audit-worm` bucket are the reference. Do not touch them.
4. After recovery, record the time window with missing denial records in the ticket, so that
   Compliance can account for it.
