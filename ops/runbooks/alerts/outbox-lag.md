# Outbox lag or stalled relay

**Alerts:**

- `OutboxLagHigh`: the oldest unpublished event is more than 5 minutes old.
- `OutboxRelayStalled`: no relay heartbeat for 2 minutes.

## Why it matters

Domain events drive the following, and a lag delays all of them:

- notifications,
- the push of revocations to open partner screens,
- commissions,
- read models.

Revocation itself is enforced by the API at once. Only the push to open screens is delayed.

## Steps

1. Check that a relay is running and holds leadership: the PostgreSQL advisory lock `0x74510001`.

   ```sql
   SELECT pid, granted FROM pg_locks WHERE locktype = 'advisory' AND objid = 1951465473;
   ```

   If no row is granted, restart the relay service with a forced new deployment.
2. Read the relay logs:
   - `outbox_publish_failed` means RabbitMQ is unavailable. Check the broker (see [dlq.md](dlq.md)).
   - `relay_batch_failed` means the database. Check it.
3. If the lag grows while the heartbeat is fresh, publishing is slower than event creation. Check
   the broker's publish-confirm latency and the relay batch size.
4. Once fixed, the backlog drains in order. Consumers deduplicate by event ID, so replays are safe.
