# Alert runbooks

Every rule in `ops/prometheus/rules/` links here through `runbook_url`. Prometheus sets the base URL
from its external label `runbook_base`.

| Severity | Route (see `ops/alertmanager/alertmanager.yml`) | Expectation |
|---|---|---|
| `page` | On-call pager, plus the `#tj-incidents` channel | Acknowledge within 15 minutes, at any hour |
| `ticket` | `#tj-alerts` channel | Handle the next working day |
| `team: security` | Also sent to the security on-call | Treat as a possible incident until ruled out |

General rules for every alert:

- Dashboards and logs carry IDs, never names, emails or document contents. Do not paste customer
  data into tickets or chat. Use the org or user UUID.
- Never "fix" an alert by opening a control. Fail-closed behaviour (503, 404 on a bad binding) is
  the system working. Find the cause.
- Record what you did in the incident timeline. Security alerts need a closing note in the ticket,
  even when they turn out to be a false positive.

| Runbook | Alerts |
|---|---|
| [slo-burn.md](slo-burn.md) | PartnerApiErrorBudgetBurnFast/Slow, PartnerApiLatencyBudgetBurnFast/Slow |
| [share-integrity-failure.md](share-integrity-failure.md) | ShareIntegrityFailure |
| [audit-write-failure.md](audit-write-failure.md) | AuditWriteFailure, AuditSealFailure |
| [auth-failure-spike.md](auth-failure-spike.md) | AuthFailureSpike |
| [authz-denial-spike.md](authz-denial-spike.md) | AuthzDenialSpikeForOrg |
| [pdp-errors.md](pdp-errors.md) | PolicyDecisionErrors |
| [outbox-lag.md](outbox-lag.md) | OutboxLagHigh, OutboxRelayStalled |
| [dlq.md](dlq.md) | DeadLetterQueueNotEmpty |
| [notification-failures.md](notification-failures.md) | NotificationDeliveryFailures |
| [commission-failures.md](commission-failures.md) | CommissionProcessingFailure |
| [certificate-expiry.md](certificate-expiry.md) | CertificateExpiresSoon |
| [backup-failure.md](backup-failure.md) | BackupJobFailed |
