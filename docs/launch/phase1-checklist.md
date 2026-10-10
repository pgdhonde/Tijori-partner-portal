# Phase 1 launch checklist: Tijori Partner Portal

**Task:** T-137 (REQ-SEC-014, REQ-AVAIL-001).
**Go-live rule:** every item is ticked, or waived in writing by the owner named in the item, and
the four sign-offs at the end are complete.

Status words:

- **Done:** built and verified in this repository.
- **Staging:** needs the staging environment to verify.
- **Open:** not done yet.
- **Decision:** needs a product or compliance decision.

Owners are roles. The people in each role, and their deputies, are in the on-call roster
(PagerDuty, "Tijori Partner" schedules), not in this file.

## 1. Verification tasks (M6b)

| Item | Status | Evidence |
|---|---|---|
| T-131 security suite: mass assignment, headers on every route, CSRF/CORS, IDOR fuzz across organisations | Done | `backend/tests/security/` (17 tests). Fixes: strict review-question body, 404 for other organisations' key lists |
| T-131 DAST: ZAP baseline plus authenticated API scan, weekly | Staging | `.github/workflows/dast.yml`, triage in `ops/runbooks/dast-triage.md`. First run needs the staging URL and the scan account |
| T-132 fail-closed fault tests: PG, Redis, core, KMS, S3, audit, PDP, broker, bad tokens | Done | `backend/tests/faults/` (nightly). Deviation: faults are injected at each adapter, not with Toxiproxy |
| T-133 load and soak at the design §22.1 profile | Staging | `tests/load/` (k6 ramp, soak, spike) and `ops/runbooks/perf-baseline.md`. The p95 targets (150/250/400 ms) and < 1% errors must be shown in staging |
| T-134 browser journeys: sign-in, onboarding to activation, invite family, access and revoke, referral to commission, offboarding | Done | `e2e/` (7 Playwright journeys against the real API stack) |
| T-135 dashboards, alerts and runbooks as code | Done | `ops/grafana`, `ops/prometheus` (promtool tests), `ops/alertmanager` (amtool route tests), `ops/runbooks/alerts/` |
| T-135 alerts reach the on-call channel in staging | Staging | Fire the test alert (`amtool alert add TestAlert severity=page team=platform`) and confirm the page and the Slack message |
| T-136 DR: replica, backup copy, PITR replication, S3 and ECR replication, multi-region KMS | Done (code) | `infra/terraform/modules/dr`, `envs/dr`, `ops/runbooks/dr.md`, `backend/scripts/dr_verify.py` |
| T-136 first DR drill with RPO ≤ 5 min and RTO ≤ 4 h demonstrated | Open | Run the drill in `ops/runbooks/dr.md` once prod and DR are applied. Record it in `docs/dr-drills/` |

## 2. External assurance (REQ-SEC-014)

Owner: Security lead.

- [ ] **Penetration test** by an independent firm (CREST or CERT-In empanelled). Scope:
  - the partner, customer and admin APIs,
  - the SPA,
  - the Cloudflare edge,
  - the referral Worker,
  - the authorisation model across organisations.

  Provide the test accounts in two organisations, and the threat model (design §20).
- [ ] **Independent cryptography review** of the zero-knowledge design and code:
  - design §8 and `web/js/tj-keys.js`,
  - the HPKE `info` and AAD bindings,
  - key registration and proof of possession,
  - re-wrap,
  - the reference customer client.

  The reviewer gets the RFC 9180 test vectors and the tamper-matrix tests.
- [ ] Every critical and high finding is fixed, and **re-tested by the same firm**. Mediums are fixed
      or accepted with a dated plan. Findings and re-test results are kept in the security tracker.
- [ ] Fixes have a regression test in `backend/tests/security/` or `e2e/`.

## 3. Production environment

Owner: Platform lead. Every apply is reviewed by a second engineer.

- [ ] AWS accounts, the state bucket (versioned, replicated to ap-south-2) and lock in place.
- [ ] `envs/prod` applied. Fill every `REPLACE_` value in `prod.tfvars`.
- [ ] `envs/dr` applied, with prod's database and key ARNs. Then apply `envs/prod` again with
      `dr = { … }`, so the DR module adds the copies and replication.
- [ ] Cloudflare zone applied: WAF, rate limits, Access for admin, Authenticated Origin Pulls.
- [ ] **Blocker:** write and run the database role bootstrap tool (`ops/runbooks/db-bootstrap.md`
      step 2). It is still to be written.
- [ ] **Key ceremony**, run by Security and Platform together. It creates the JWT signing keys, the
      blind-index key, the cursor HMAC key, the referral token key and the edge secret. Values are
      written to the prod and DR secrets. Nobody sees them in plain text, and the checksums are
      compared.
- [ ] Turnstile configured (site and secret key). Until then, public applications answer 503 by
      design.
- [ ] SES: production access, DKIM/SPF/DMARC for the sending domain, and the `tijori-partner`
      configuration set with bounce handling.
- [ ] Tijori core integration in production: the event feed (`core.*`), the customer token issuer,
      and the readiness API. Contract tests pass against core staging.
- [ ] Monitoring stack:
  - Prometheus with `external_labels.runbook_base` set,
  - the OTel collector, the RabbitMQ plugin (detailed metrics), the blackbox exporter and YACE
    (AWS/RDS, AWS/Backup),
  - Grafana provisioned from `ops/grafana/provisioning`,
  - the `grafana_reporting` role on the replica, granted `admin_read`,
  - Alertmanager with the secrets mounted.
- [ ] Staging Object Lock check (T-127). Try to delete a sealed WORM object as an administrator.
      The delete must fail.
- [ ] A Cloudflare maintenance rule exists in `infra/cloudflare`, switched off by a variable. It
      is not written yet, and go-live step 4 depends on it.
- [ ] The DR synthetic test partner and test document exist (they are used by the smoke tests in
      `dr.md` and on go-live day).

## 4. Known gaps

Each gap needs its owner's decision before launch: fix it, or launch with it.

| Gap | Owner | Recommendation |
|---|---|---|
| `AmqpBroker` adapter not yet run against a real RabbitMQ | Platform | **Must fix:** run the worker suite against staging RabbitMQ before launch |
| AWS KMS envelope path untested (only the local cipher is) | Platform | **Must fix:** staging integration check, including decrypting through the ap-south-2 replica key |
| Breached-password check (needs the egress proxy) | Security | Decision. The rate limits and MFA mitigate it |
| WebAuthn (T-037) not started; TOTP is the only MFA factor | Product + Security | Decision. TOTP meets the P1 requirement, so WebAuthn could follow |
| Manifest signature check in the viewer (T-102) | Security | Blocked on core publishing customers' signing keys. Binding checks on the server remain |
| Sentry not wired | Platform | Fix, or accept: errors are already logged and traced |
| Agreement texts are placeholders (Q-05) | Compliance | **Must fix:** legal-approved texts published as new template versions |
| Audit retention of 8 years (Q-05) | Compliance | Confirm before the WORM bucket's Object Lock period is set: it cannot be shortened later |
| Golden UI tests deferred (font rendering differs across OSes) | Engineering | Accept. Widget and e2e tests cover the screens |
| Remaining T-019 items: CSP boot smoke test, custom lints, Noto fallback fonts | Engineering | Fix the CSP smoke test. Others can follow |
| Worker autoscaling on queue depth, automated secret rotation | Platform | Accept for launch, with a fixed size and the rotation runbook |

## 5. Data migration

None. Phase 1 is a new product: partner organisations apply and onboard fresh, and families connect
through invitations. Tijori core data is read through its APIs and events, never copied in bulk. If
design partners from the pilot are carried over, they re-apply through the normal flow, so their
verification and agreements are recorded properly.

## 6. Incident response

Owner: Engineering manager.

- [ ] On-call rotations staffed: platform (24×7 from launch), plus security (24×7, the second
      PagerDuty service). Each rotation has at least two people, and each person has done one
      shadow shift.
- [ ] Severity scheme as in `ops/runbooks/alerts/README.md`. Incident channel `#tj-incidents`. A
      named incident commander for every page.
- [ ] Security incidents (a suspected breach, tampering or key compromise) follow the security
      incident plan. Its contact list covers:
  - Tijori's DPO (DPDP Act obligations),
  - legal counsel,
  - the CERT-In reporting contact (report within 6 hours of noticing, per the CERT-In directions of
    28 April 2022),
  - the AWS and Cloudflare enterprise support numbers.
- [ ] Partner and customer communication templates prepared: outage, data incident, and service
      restored from the backup region.
- [ ] The first game day before launch: one SLO page and one `ShareIntegrityFailure`, handled end to
      end from the runbooks.

## 7. Support process

Owner: Partner success lead.

- [ ] Support channel for partners (email and in-app help link), with hours and a response target:
      P1 within 1 business hour.
- [ ] Tier 1 (partner success) handles how-to questions, onboarding status and invitations, through
      the admin API (there is no admin UI in P1). Tier 2 (engineering on-call) handles bugs and outages, through
      `#tj-incidents`.
- [ ] Support staff never ask for or receive document contents, keys, passwords or recovery codes.
      Zero knowledge means Tijori cannot open shared documents, and support scripts say so.
- [ ] Account recovery: a partner who has lost every device and their recovery codes is
      re-verified by their organisation's Owner. Tijori only re-attests a new device key after the
      admin attestation process. Shares then need the family's re-approval (design §8.8).
- [ ] Privacy requests (DSR) are logged on the admin API. The DPO tracks the 30-day SLA.

## 8. Break-glass access (dual approval)

Owner: Security lead.

- [ ] There is no standing production access for anyone. Database, KMS and ECS exec are reachable
      only through the break-glass role.
- [ ] Assuming the role needs two people:
  - a requester and an approver, from different teams,
  - recorded in the access tool with the incident or ticket number,
  - time-limited to 1 hour, with MFA,
  - every session recorded (SSM session logs to the audit bucket).
- [ ] The break-glass role's IAM policy denies `kms:Decrypt` on the `fields` key, so it cannot
      decrypt C3 fields outside the application. It cannot shorten Object Lock retention (COMPLIANCE
      mode) or delete DR backup copies (the vault lock enforces this).
- [ ] Every use is reviewed by Security within 2 business days. Unused grants are alerted on.
- [ ] Tested once in staging. Prove that one person alone cannot assume the role.

## 9. Go-live day

1. Freeze: no other deploys. The release tag is the one that passed the external re-test.
2. Deploy to prod (ECS services at their desired counts). Run the smoke tests:
   - sign in with MFA,
   - invite a test family,
   - ask for access and approve it,
   - open the document,
   - revoke access,
   - check the audit entries.
3. Open public applications (Turnstile on). Watch the SLO and security dashboards for 2 hours.
4. **Rollback:** redeploy the previous tag. Schema migrations in Phase 1 are additive, so the
   previous version runs on the new schema. If the portal must close, enable the Cloudflare
   maintenance rule, which serves a static maintenance page for the partner hostname. The admin
   hostname stays reachable.
5. The day after: review the error budget, the alerts that fired, and the support tickets.

## 10. Sign-off

| Function | Confirms | Name | Date |
|---|---|---|---|
| Security | §2 findings fixed and re-tested; §8 break-glass tested; §4 security decisions recorded | | |
| Engineering | §1 complete; §3 applied and verified; DR drill passed; §9 rollback rehearsed | | |
| Product | §4 product decisions recorded; support (§7) ready | | |
| Compliance | Agreement texts, retention period, DSR process and incident reporting (§6) approved | | |
