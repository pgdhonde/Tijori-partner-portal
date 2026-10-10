# Dead-letter queue not empty

**Alert:** `DeadLetterQueueNotEmpty` (ticket), labelled with the queue (`<consumer>.dlq`).

A message failed every delivery attempt (`MAX_DELIVERIES`) and was dead-lettered.

## Steps

1. Find the failing consumer in the worker logs: `consumer_failed`, with the consumer's name and
   the event type. The exception says why.
   Typical causes:
   - a schema mismatch after a deploy,
   - an event for a resource that no longer exists,
   - a downstream outage that outlasted the retries.
2. Fix the cause first. Then move the messages from `<queue>.dlq` back to `<queue>` with a RabbitMQ
   shovel. Consumers are idempotent (inbox table), so a replay never applies an event twice.
3. If a message can never succeed (for example, retention purged its resource), record its event ID
   in the ticket, then purge it from the DLQ.
4. Message bodies carry IDs only, but they are internal data. Do not paste them into chat.
