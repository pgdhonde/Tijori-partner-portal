# SLO burn: partner API errors or latency

**Alerts:** `PartnerApiErrorBudgetBurnFast`, `PartnerApiErrorBudgetBurnSlow`,
`PartnerApiLatencyBudgetBurnFast`, `PartnerApiLatencyBudgetBurnSlow`.

**SLOs:**

- 99.9% of requests succeed each month (REQ-AVAIL-001).
- 95% of requests finish within 250 ms (REQ-PERF-002).

## What it means

- **Fast burn:** at the current rate, 2% of the month's budget is used every hour. Something broke
  recently.
- **Slow burn:** at the current rate, 5% of the budget is used every 6 hours. A degradation has
  persisted.

## First five minutes

1. Open the **API golden signals** dashboard and filter to `tijori-partner-api`.
   - Is it one route, or all of them?
   - Is it one status code, or many?
2. Check for a deploy in the last hour. If the alert started with a deploy, roll back first and
   investigate afterwards.
3. Look at the **Database** and **Workers & queues** dashboards. The most common causes are
   database connections or locks, Redis, and Tijori core timeouts.

## Reading the signals

- **Mostly 503s:** a dependency is down and the API is failing closed, as designed (REQ-SEC-012).
  Restore the dependency. Never bypass the check.
- **Mostly 500s:** a code fault. Find the `request_id` in the logs (`status>=500`), then the trace.
- **Latency on every route:** check database CPU, the pgbouncer pool wait time, and lock waits
  (`pg_stat_activity` where `wait_event_type = 'Lock'`).
- **Latency on one route:** look for a recent query change. Run `EXPLAIN (ANALYZE, BUFFERS)` on the
  replica.

## Resolve

- The fast alerts resolve within minutes of recovery because of their 5-minute confirmation window.
  The slow alerts take up to 30 minutes.
- If more than 25% of the monthly budget was used, file a post-incident review.
