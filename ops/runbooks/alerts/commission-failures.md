# Commission processing failure

**Alert:** `CommissionProcessingFailure` (ticket). A billing event from Tijori core could not be
turned into a ledger entry. The metric is labelled with `event_type`.

## Steps

1. Worker logs: search `consumer_failed` with `event_type` `partner.referral.*`. The event is
   retried, then dead-lettered. `commission_no_plan` warnings point to a missing plan.
2. Common causes:
   - the customer has no attribution (a late referral),
   - the commission plan does not cover the billing plan,
   - a currency mismatch.
3. Fix the data or the plan, then replay the dead-letter queue (see [dlq.md](dlq.md)). Ledger
   entries are keyed by the billing event, so a replay cannot pay twice.
4. Tell Finance before the monthly statement run if any event is still unprocessed.
