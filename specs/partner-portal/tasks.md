# Tijori.ai Partner Portal — Implementation Tasks

| Field | Value |
|---|---|
| Document | `specs/partner-portal/tasks.md` |
| Version | 1.0 |
| Date | 2026-10-04 |
| Implements | [requirements.md](requirements.md) v1.0 · [design.md](design.md) v1.0 |

---

## 0. Conventions

### 0.1 Task template

Every task has these fields:

- **Objective**: one outcome.
- **Reqs**: the requirement IDs satisfied, fully or partly.
- **Depends on**: the tasks that must be merged first.
- **Files**: the modules or paths created or changed.
- **Steps**: the implementation steps.
- **Tests**: the tests that must exist and pass.
- **Acceptance**: verifiable criteria.
- **Security**: specific considerations beyond the global rules in §0.3.

Sizing: each task should take 0.5–3 engineer-days and land as one reviewable PR. If a task grows beyond that, split it before starting and record the split here.

### 0.2 Definition of Done (requirements §30, applies to every task)

A task is done only when all of these are true:

- the requirement is implemented;
- the UI is implemented if the task is user-facing;
- the API is in the OpenAPI spec;
- a reviewed Alembic migration exists if the schema changed;
- authorisation goes through the PDP, with authz-matrix tests;
- the privacy purpose and data class are mapped;
- audit events are emitted and pass the redaction test;
- error codes are documented;
- unit, integration and security tests pass in CI;
- the PR includes an `EXPLAIN` for any new query, and the p95 impact has been reviewed;
- docs and the changelog are updated.

### 0.3 Global security rules (apply to all tasks)

- No authorisation decision may come from client-supplied role, organisation, family or permission values (REQ-AUTHZ-005).
- Every new route is registered through `SecureRouter` with an `authorize(...)` dependency or `@public` (design §7.5).
- Every Pydantic input model uses `extra="forbid"` and strict types with length limits.
- No plaintext secrets, keys, OTPs, tokens or vault data may appear in logs, audit details, events or errors.
- Fail closed: any exception in a security path results in a deny (403/404/503), never an allow.

### 0.4 Repository layout (created by T-001)

```
backend/   frontend/   e2e/   infra/terraform/   infra/cloudflare/   ops/{grafana,prometheus,runbooks}/   tests/load/   specs/partner-portal/
```

---

## 1. Phase plan

### 1.1 Milestones

| Milestone | Scope | Tasks | Exit criteria |
|---|---|---|---|
| **M0 Foundation** | Repo, CI, local env, backend/frontend skeletons, cross-cutting libraries, IaC baseline | T-001 – T-022 | CI green with all scanners; `docker compose up` serves health and SPA shell; staging infra applies |
| **M1 Identity & AuthZ core** | Org/user/role schema, login, MFA, sessions, step-up, risk, PDP, visibility, RLS, matrix harness | T-030 – T-049, plus T-070 pulled forward (needed by T-046) | Partner user can log in with MFA; authz matrix harness runs; RLS proven |
| **M2 Organisation, onboarding, team, keys** | Application → activation, tiers, bank details, team management, device keys + client crypto | T-050 – T-067 | Org onboards end to end via the admin API; user registers a device key |
| **M3 Families & readiness** | Links, invitations, customer acceptance, projections, list/summary, readiness, checklist | T-070 – T-081 | Partner sees only linked families' safe summary and readiness |
| **M4 Requests, consent, grants, ZK sharing** | Requests, document requests, consent, grants, shares, revocation, re-wrap, viewer | T-085 – T-103 | Full document-request → approval → decrypt-in-browser → revoke journey passes E2E with zero plaintext on the server |
| **M4b Tasks, notifications, dashboard** | Partner tasks, notifications, SSE, dashboard, next-best-action | T-105 – T-111 | Dashboard p95 < 400 ms in staging |
| **M5 Growth & revenue** | Referrals, attribution, commissions | T-115 – T-123 | Referral → paid subscription → commission ledger entry → approved after hold |
| **M6 Offboarding, audit, privacy, hardening, GA** | Offboarding, audit query/export/seal, retention, DSR, DAST, fault injection, load, E2E, observability, DR, launch | T-125 – T-137 | Pen test and crypto review passed; SLOs met under k6; DR drill done |
| **Phase 2** | Cases, workflows, tasks for all owners, messaging, document push, services, quotes, payments, payouts, campaigns, training, support, custom roles | T-200 – T-228 | Per-feature DoD; Phase 2 pen test |
| **Phase 3** | Epics E-301 – E-312 | Decomposed before start | — |

### 1.2 Dependency overview

```mermaid
flowchart LR
  M0[M0 Foundation] --> M1[M1 Identity & AuthZ]
  M1 --> M2[M2 Org/Onboarding/Team/Keys]
  M2 --> M3[M3 Families & Readiness]
  M3 --> M4[M4 Requests/Consent/Grants/ZK]
  M3 --> M4b[M4b Tasks/Notifications/Dashboard]
  M4 --> M4b
  M2 --> M5[M5 Referrals & Commissions]
  M3 --> M5
  M4 --> M6[M6 Hardening & GA]
  M4b --> M6
  M5 --> M6
  M6 --> P2[Phase 2]
```

M5 can run in parallel with M4 after M3, on a separate team stream. M4 and M4b are interleaved: T-102 needs T-107, and T-107 needs T-095. The dashboard revenue widgets (T-108) are wired once T-122 merges.

### 1.3 First ten tasks (critical path)

1. T-001 Repository scaffolding
2. T-002 CI pipeline baseline
3. T-003 Local development environment
4. T-004 Backend application skeleton and security headers
5. T-007 Database foundation (async engine, Alembic, UUIDv7, RLS roles)
6. T-008 Error model and error-code registry
7. T-005 Structured logging with redaction
8. T-013 Audit writer and partitioned audit table
9. T-030 Partner organisation and user schema
10. T-031 Roles and capability catalogue with built-in matrix seed

### 1.4 Progress

Last updated 2026-10-10 (M6b). Backend: 829 tests pass (93% coverage), including the authorisation matrix over every partner route, the zero-knowledge round trip against a reference customer client, the M4b and M5 flows, the M6a offboarding, termination, audit seal tamper-detection, access-log, retention and DSR tests, and the M6b security, fail-closed fault, ops-as-code and DR verification tests. Frontend: 101 tests pass; the web build compiles; the browser opens shares sealed by the Python reference client (`test/js/share_check.cjs`). E2E: 7 Playwright journeys pass against the real API stack. Ops: promtool rule tests and amtool route tests pass. Terraform: staging, prod and dr validate; checkov reports 0 failures (76 inline-justified skips). Git: M0–M1 committed (`eee7e83`), M2 (`302e500`), M3 (`5609ec7`), M4 (`15df8e5`), M4b (`bd93b76`), M5 (`5d283a1`), M6a (`5f4699d`).

**M0: foundation**

| Task | Status | Notes |
|---|---|---|
| T-001 | Done | Repo initialised; no commits yet. |
| T-002 | Done, not yet run in CI | Hash-locked `requirements.lock` / `requirements-dev.lock` (uv, `--require-hashes`), verified by a clean install in a fresh virtualenv. CI checks the locks are current. The workflows need a GitHub remote to run. |
| T-003 | Written, not yet run | Docker is not installed on the dev machine. `backend/scripts/dev_stack.py` gives a working local stack without Docker. |
| T-004 | Done | Three entrypoints, security headers, CORS, body limits, safe errors. Dependency outages return 503. |
| T-005 | Done | Redacted JSON logging; property test over secrets. Sentry is not wired (`sentry-sdk` not installed). |
| T-006 | Done | OpenTelemetry. Latency is labelled by route template (never concrete IDs); spans are scrubbed before export; the global provider is set once. |
| T-007 | Done | Async SQLAlchemy, Alembic 0001–0009, RLS, model-vs-migration drift test. Test harness sweeps orphaned clusters. |
| T-008 | Done | Error registry; generated `docs/api/errors.md` with a staleness test. |
| T-009 | Done | Signed, filter-bound keyset cursors with key rotation; bigint-bounded sort values; property tests. |
| T-010 | Done (library) | Applied to routes as critical POSTs arrive (M2+). |
| T-011 | Done | Redis GCRA. Auth policies fail closed. |
| T-012 | Done | Transactional outbox, leader-elected relay (`SKIP LOCKED`, confirm-then-mark), inbox dedupe, retries and DLQ. The `AmqpBroker` adapter is written but untested (no RabbitMQ locally). |
| T-013 | Partly done | Writer and append-only partitioned table are done. Seal chain and export are T-127. |
| T-014 | Done | Scheduler enqueues deterministic slot IDs (no duplicate jobs); partition job runs through a narrow `SECURITY DEFINER` wrapper. |
| T-015 | Partly done | KMS (local tested; AWS envelope untested), email, antivirus ports. Core-platform port not built. |
| T-016 | Done | Presigned POST pins key, exact size and type; quarantine, scan, magic-byte check, promote; downloads only when clean. The clamd adapter is tested against a protocol-level fake. |
| T-017 | Done, validated, not yet applied | Terraform modules (network, kms, storage, database, cache, mq, ecs, edge, stack) with staging/prod roots; `validate` and checkov are clean. **Follow-ups:** S3 cross-region replication to ap-south-2 (with T-136); the `app.tools.bootstrap_roles` task (ops/runbooks/db-bootstrap.md); automated secret rotation; worker autoscaling on queue depth. |
| T-018 | Done, validated, not yet applied | Cloudflare: TLS 1.3, HSTS preload, managed + OWASP WAF, auth rate limits, surface-separation rule, Authenticated Origin Pulls (ALB mTLS with Cloudflare's CA), Access in front of admin. Turnstile is not configured yet. |
| T-019 | Partly done | Still to do: Playwright CSP boot smoke test, custom lints, Noto fallback fonts. |
| T-020 | Done | Tokens, components, `StatusPresenter`, WCAG AA contrast test, dev-only gallery. Golden tests deferred (Windows vs Linux font rendering). |
| T-021 | Done | Cursor-paged sortable table (keyboard and screen-reader friendly), responsive nav: sidebar ≥1280, rail ≥768, drawer below. |
| T-022 | Done (deviation) | Instead of a generated client: the OpenAPI snapshot `frontend/openapi/partner.json` (backend staleness test) plus a frontend contract test validating fake API responses against it. It already caught one drift. |

**M1: identity and authorisation**

| Task | Status | Notes |
|---|---|---|
| T-030, T-031 | Done | Schema and seeded role matrix (JSON seed, not YAML). |
| T-032 | Done | Breached-password check pending (needs the egress proxy). |
| T-033 | Done | Turnstile pending. |
| T-034, T-035, T-036, T-038, T-039, T-041 | Done | 30 integration tests against real PostgreSQL. Sessions emit `partner.session.revoked`. |
| T-037 | Not started | WebAuthn needs Playwright's virtual authenticator. |
| T-040 | Partly done | New-device and failure-velocity signals only. |
| T-042 | Done | Auth screens on the design system; QR code for enrolment not shown yet. |
| T-045, T-047, T-048 | Done | Guard check counts routes and refuses zero. |
| T-046 | Done | Cross-role scope leakage blocked and tested. |
| T-049 | Done | Grant cases 6–7 pending M4. |

**M2: organisation, onboarding, team, keys**

| Task | Status | Notes |
|---|---|---|
| T-050 | Done | `POST /public/partner-applications`. Always returns the same 202 (duplicate emails get an "account exists" email). Rate limits per IP and per email fail closed. Turnstile behind the `BotVerifier` port: a stub in dev/ci, and 503 if unconfigured when deployed. |
| T-051 | Done | Sections API with save-as-draft. PAN, GSTIN (Luhn mod 36 plus PAN match), CIN/LLPIN, E.164, IFSC and PIN validators. Requirements per partner type live in `app/modules/onboarding/requirements.v1.json` (JSON, not YAML). |
| T-052 | Done | Verifications state machine; `KycProvider` port. The fake provider runs in dev/ci; when deployed, `ManualReviewKyc` never auto-verifies. Worker with an idempotency key. An outage leaves the check PENDING. A changed value resets the verification to PENDING (REQ-ORG-006). |
| T-053 | Done | Evidence presign, scan and link; download by Owner/Admin and the admin API only; 404 across organisations. The Docker-less dev stack has no object storage, so uploads need MinIO or S3. |
| T-054 | Done | Versioned templates with a DB-checked SHA-256. Acceptance echoes the hash of the text shown and needs step-up. A re-acceptance version gates ACTIVE/SUSPENDED orgs in the PDP. Seeded texts are placeholders pending legal review (Q-05). |
| T-055 | Done | Transition table (parametrised test over every status × action × actor). A lint test stops anything else writing `status`. Partners can only submit. |
| T-056 | Done (deviation) | Admin API with admin-IdP JWT verification, three admin roles, a cross-org read policy for `admin_partner_app`, an import contract and a route inventory (PRIN-07). **Pending:** the commission plan for approval (T-119), and an admin UI (none is specified for P1). |
| T-057 | Done | Versioned tiers with a JSON Schema for entitlements. Limits are enforced for team size and branches; referral links come with T-115. |
| T-058 | Done | Account number encrypted, and its column is unreadable by the API DB roles. Only last4 is returned. Step-up, Owner email and a penny drop via the KYC port. |
| T-059 | Done | Organisation GET/PATCH with If-Match; branches and teams with ETags; archiving is blocked while families are assigned; membership bumps `authz_version`. Branch and team lists need `org.read` (deviation: readable by everyone in the org, for assignment UIs). |
| T-060 | Done | Idempotent invitation (Idempotency-Key) with a tier limit; role assignment with no escalation, the scope rule, org-wide-only Owner/Admin, and at least one Owner; step-up; disabling a user ends their sessions. |
| T-061 | Done | Onboarding wizard (sections, proof documents, agreements, review and submit; reviewer questions). Public apply, accept-invitation, forgot-password and reset-password screens. The app now uses path URLs: emailed tokens stay in the URL fragment and are cleared from the address bar. **Pending:** E2E test (T-134). |
| T-062 | Done | Team (invite, roles, enable/disable, approve device), Roles and Branches screens; empty, error and denied states. Golden tests are deferred (font rendering). |
| T-065 | Done | Key schema, challenge, registration with proof of possession (Ed25519 or ECDSA P-256 over RFC 8785 JCS with a `purpose` field), cross-sign, admin attestation, refusal of private material (fuzz cases), never deleted. |
| T-066 | Partly done | Done: hand-written `web/js/tj-keys.js` (non-extractable WebCrypto keys in IndexedDB, X25519/Ed25519 with a P-256 fallback, signing, fingerprints). Dart JCS shares vectors with the backend. A Node check confirms that browser signatures verify on the server (CI step). **Pending (M4):** the vendored `@hpke` bundle, the crypto worker, `PlaintextVault`, and RFC 9180 vectors in Playwright. |
| T-067 | Done | Revocation (step-up), first-device setup, pairing-code cross-signing with locally computed fingerprints, pending-attestation view. Settings › Device keys. |

**M3: families and readiness**

| Task | Status | Notes |
|---|---|---|
| T-070 | Done | Links: encrypted invitation contact with a blind index, consent record (scope, approver, approval ref), 30-day expiry. Snapshots, readiness history and checklist tables. Customer RLS by family; customer DB role gets column-level grants only; worker system read policy. Link state machine with a full transition-table test. |
| T-071 | Done (deviation) | Partner invitations: idempotent, rate-limited, tier-limited, no enumeration. Customer API `/app/partner-links` (list, claim, accept with scope, decline, pause, resume, end) with core-issued token verification (`aud=customer`, family from the token, approver role and sign-in within the last 5 minutes for decisions). **Deviation:** families are addressed by link ID (`lnk_…`), not core family ID. Revocation on link end is done in T-095. |
| T-072 | Done | Projection consumers for `partner.link.*`, `core.family.*` and `core.readiness.updated`. Facts are re-fetched from the core port; profile versions and readiness `computed_at` are guarded; data outside the summary scope is stored as NULL; full rebuild. Lag SLO in staging is pending (no staging yet). |
| T-073 | Done | List with visibility semi-join first, filters, search (name and contact only, trigram), signed keyset cursors, `redacted[]`. **Pending:** perf test on 100k links (T-133). |
| T-074 | Done | Allow-list summary model (`extra=forbid`); a test asserts no vault-like fields. A pending, paused or ended link returns 404. |
| T-075 | Done | Branch, team and advisor assignment. Scope-bounded assigners; the advisor must be able to see families; history kept; authz versions bumped. |
| T-076 | Done | Readiness through the core port with a 5-minute Redis cache (cleared on `core.readiness.updated`); labels come from Tijori's category schema; `NOT_SHARED` and `NOT_YET_COMPUTED` states; history endpoint. Core down returns 503. |
| T-077 | Done | Versioned templates (JSON Schema); default template with 10 items (6 family steps, 4 partner steps); instantiated on `partner.link.activated`; family steps are completed only by core events. |
| T-078 | Done | Assign, done (partner steps only), reviewed (only after done), reminders (1 per 24 h, Tijori template wording via the core port), comments. Everything audited. |
| T-079 | Done | Activity feed from the organisation's own audit rows with keyset pagination; event types allow-listed for non-auditors. **Pending:** perf test on 1M audit rows (T-133). |
| T-080 | Done | Families table: sortable columns, search, filter dialog, saved presets (filter values only, in localStorage), "Not shared" for redacted values, empty state with an invite CTA, invitations dialog. Golden and E2E tests are deferred (T-134). |
| T-081 | Done | Family detail: Overview, Readiness, Checklist and Activity tabs (later-phase tabs hidden), deep links `/families/:id/:tab`, advisor reassignment. "Request missing information" pre-selects item codes and routes to `/requests` (the request composer is T-100). |

The dev stack seeds three demo families into the fake core on every start and links them to the demo organisation once (`scripts/dev_families.py`).

**M4: requests, consent, grants and zero-knowledge sharing**

| Task | Status | Notes |
|---|---|---|
| T-085 | Done | Versioned purposes seeded from `seeds/purposes.v1.json` (8 purposes, partner-type allow-lists, maximum durations). Durations 24 h / 7 d / 30 d / 90 d / custom ≤ 365 d; `UNTIL_CASE_COMPLETION` is refused until cases exist. |
| T-086 | Done (deviation) | Requests: create/list/get, schema-code validation, future due date, open-request cap (25 per family per organisation), plain-text limits, per-organisation numbers `REQ-YYYY-NNNNNN`, Idempotency-Key. **Deviation:** the draft stores its consent options (`consent_options` column), used at send. `linked_case_id` is refused until cases exist. |
| T-087 | Done | State machine (design §15.4) with an event per transition. Send creates the consent request in the same transaction. PATCH with If-Match (428 without, 409 on mismatch). Review with per-item decisions (a comment is required to ask for clarification). Cancel withdraws a pending consent. Comments from both sides. |
| T-088 | Done | `/partner/documents/requests` forces DOCUMENT items; document type and period validated; closing needs every item accepted or waived and never revokes grants. |
| T-089 | Done | `POST /partner/permissions/request`: visible link, 5 per user per family per day (fail closed), purpose and duration caps, scope shape and schema codes, P1 permission types (DOWNLOAD implies VIEW), recipients need `grant.use` and an active device key, BROAD_SCOPE warning, 14-day unanswered expiry. List, get and cancel. |
| T-090 | Done | Customer `GET /app/partner-consent-requests[/{id}]` with organisation, purpose label, items, the `lnk_…` family reference to bind into manifests, and every recipient's active public keys with endorsements. |
| T-091 | Done (deviation) | Prepare (inline ≤ 64 KiB or presigned S3 upload) and one-transaction decision: subset-only approval and narrowing, shorten-only duration, manifest bindings, ciphertext length (S3 HEAD), HPKE `info` byte equality, a wrap for every active recipient key, grants per scope × recipient × type, share links, history, audit and events. **Deviation:** HPKE `info` binds the consent item (design §8.4). |
| T-092 | Done | Live grant evaluation with the database clock, ancestor-or-self coverage, recipient-bound; errors deny. |
| T-093 | Done | Sweep job every 10 min: display status, EXPIRED once, 72 h and 24 h warnings once (unique index), unanswered consents expire. Access never depends on the sweep (tested by expiring a grant with no sweep). |
| T-094 | Done | Share metadata and key release with `no-store`. 404 to anyone without a grant on the share; 403 with the reason to the recipient; a live database re-check before release; the key must belong to the caller and this session's device; binding mismatches return 404 and audit `share.integrity_failure`. Client events VIEWED / DOWNLOADED (DOWNLOAD grant only) / DECRYPT_FAILED. |
| T-095 | Done | Customer revoke (a grant and its siblings, or a whole consent) and partner relinquish: wrapped keys revoked in the same transaction, so the next key request fails. Link ended, organisation terminated and recipient deactivated revoke grants and cancel pending consents; a revoked key loses its wrapped keys. |
| T-096 | Done | Re-wrap queue on a newly active key: `PENDING` for cross-signed keys, `REQUIRES_REAPPROVAL` for admin-attested ones. Customer list, complete (same binding checks) and reject. A new device sees "Pending delivery" (`KEY_NOT_AUTHORISED`) until delivered. |
| T-097 | Done | Customer `GET /app/partner-requests[/{id}]` (drafts hidden), viewed, respond (the share must belong to this family and this request's consent, otherwise 404), partial and full completion, comments. |
| T-098 | Done | `GET /partner/permissions` (grant.read, scoped, history kept after a link ends), `/permissions/mine`, `/permissions/{id}`, `GET /partner/catalog` for composers. |
| T-099 | Done | Reference customer client (pyhpke + cryptography) driving the real APIs: full round trip on both suites' code paths, a plaintext and data-key canary scan of every table, tamper matrix, revocation, expiry, link end and re-wrap tests. |
| T-100 | Done | Requests list (with status filters), family Requests tab, composer (schema pickers, purpose, due date, priority, recipients with active keys, access duration capped by purpose), detail with send, review, close (If-Match, reloads on conflict), cancel and comments. Messages render as plain text. |
| T-101 | Done | "Ask for access" composer: scope level, permission types, purpose, durations capped by the purpose, recipients; broad requests warned in place and confirmed before sending. |
| T-102 | Done (deviation) | Viewer: device key check, ciphertext SHA-256, key release, HPKE unwrap and AES-GCM decrypt in `web/js/tj-keys.js` (no vendored library), magic-byte check, text and images rendered without markup, download only with a DOWNLOAD grant, plaintext dropped on close or when the grant ends. **Pending:** manifest signature check (needs the family's signing key from core). |
| T-103 | Done | Permissions: My access (time left, give up) and, with `grant.read`, the organisation register. |

Known gaps: the family-side approval UI lives in the Tijori customer app (the customer API is complete), and manifest signatures can only be verified once core publishes customers' signing keys.

**M4b: tasks, notifications and dashboard**

| Task | Status | Notes |
|---|---|---|
| T-105 | Done | Tasks with the §15.7 state machine (reopen within 7 days by owner or creator), If-Match, field-level append-only history, `partner.task.*` events. Only `PARTNER_USER` owners in P1 (others 422). Visible to owner, creator, or anyone who sees the family under `task.read`. |
| T-106 | Done (deviation) | Notifications for every REQ-NOTIF-001 event plus the three security ones (locked on). Per-event in-app and email preferences; a notification switched off in-app is stored already read. Email queued as deliveries with exponential backoff, FAILED after 6 attempts. Due (24 h) and overdue reminders once each. **Deviation:** templates are a code registry with allow-listed parameters (lint test), not MJML. |
| T-107 | Done | SSE over fetch with heartbeat, 60 s session re-check, 15-minute lifetime and 503 fallback to polling. `access.revoked` and `session.revoked` are pushed; the share viewer drops plaintext immediately, and the app signs out. Load test (2,000 streams per node) pending T-133. |
| T-108 | Done (deviation) | Dashboard counters and lists within visibility; widgets without capability omitted, empty ones explicit zeros; 60 s Redis cache keyed with authz versions; `freshness_s`. Snapshot work counters (tasks, requests, grants, permission status) are now maintained by the worker. Revenue widgets wait for M5. **Deviation:** queries run sequentially in one transaction. p95 check pending T-133. |
| T-109 | Done (deviation) | Versioned rule sets seeded from `seeds/nba-rules.v1.json`, evaluated over snapshot fields only, editable through `/admin/partners/nba-rules` (compliance role). **Deviation:** a bounded JSON condition form instead of CEL. |
| T-110 | Done | Dashboard screen: tiles only for returned counters, lists with "View all", next-best actions linking to their route, freshness. |
| T-111 | Done | Tasks list and board with optimistic moves rolled back on 409, task dialog, family Tasks tab, `/tasks/:id` deep links; notification bell with live unread count (60 s polling fallback); Settings › Notifications with security events locked. |

**M5: growth and revenue**

| Task | Status | Notes |
|---|---|---|
| T-115 | Done | `partner_referral_codes` (8-char Crockford base32 from the CSPRNG, retried on collision); DEFAULT code issued idempotently on `partner.org.activated` when the tier allows links; campaign and personal links up to `max_referral_links`; SVG and PNG QR from segno. Migration is `0015` (the repo numbers sequentially, not `0070`). |
| T-116 | Done | Worker `infra/cloudflare/workers/referral.ts`: edge visitor hash, HMAC-signed API call, 302 to the Tijori landing with a 90-day `tj_ref` cookie. API: 5-minute signature window, bot threshold, 24 h dedupe, per-visitor rate limit, monthly-partitioned events with no IP. Edge p95 check pending T-133. |
| T-117 | Done | Versioned attribution rules (`seeds/attribution.v1.json`, admin publish, never retroactive). Last valid touch within 90 days, locked per customer across organisations by a partial unique index, inputs stored per attribution. Self-referral by hashed email/phone; token-reuse and velocity flags hold commissions. Optional REFERRAL family link not created yet (the family accepts invitations through core). |
| T-118 | Done | Monotonic stages from core events; funnel per code with period filters; family name only while the link is ACTIVE and visible to the caller. |
| T-119 | Done (deviation) | Plans, assignments (campaign → org → tier by code), JSON Schema `commission-plan.v1`, admin create/publish/retire, publish immutability trigger. **Deviation:** CUSTOM lines use a sandboxed CEL subset (`cel_eval.py`), not a CEL library. |
| T-120 | Done | Engine is a pure function (PERCENTAGE, FIXED, RECURRING, TIERED, CUSTOM; windows and filters), half-even integer paise, `ON CONFLICT DO NOTHING` idempotency, `inputs_hash`, inactive orgs skipped, `commission_processing_failures_total` wired. |
| T-121 | Done | Daily approval job after `hold_until`; finance hold, release and approve on the admin API (audited); refunds reverse PENDING/APPROVED/ON_HOLD entries and add negative ADJUSTMENTs for PAID ones; `COMMISSION_APPROVED` notification to commission readers (coalesced hourly). |
| T-122 | Done | `/partner/commissions` (cursor-paged ledger, status filter) and `/summary`; dashboard counters `new_referrals_30d`, `revenue_this_month_minor`, `commission_payable_minor`. `next_payout` is null until P2. |
| T-123 | Done | Referrals (funnel bars, links with copy and SVG/PNG QR download, new link dialog, referred families), Marketing assets (static approved collateral), Earnings tiles and Commissions ledger with status filter; en-IN rupee formatting without floating point. Golden image tests not added (widget tests cover the screens). |

**M6a: offboarding, audit and privacy** (M6b, the verification and operations tasks T-131 – T-137, follows)

| Task | Status | Notes |
|---|---|---|
| T-125 | Done | `POST /team/{id}/offboard` (step-up). An incomplete plan answers BLOCKED with the unresolved families, requests and tasks, and changes nothing. A complete one moves the work, cancels the user's pending consent requests, sets OFFBOARDED (kept as a former member), ends sessions and refresh tokens, revokes device keys and every grant, and emits `partner.user.offboarded`; a consumer tells each family through core (retried by the broker). The response lists families to ask again for the replacement. Team screen: Offboard action, reassignment dialog, follow-up list. Only an Owner offboards an Owner; nobody offboards themselves. |
| T-126 | Done | `partner.org.terminated` consumer: ends links, disables everyone but Owners (kept for the audit export, the only capability the PDP allows), revokes sessions and keys, disables referral links, and stores a report with the five-item data-return attestation checklist (`GET/PATCH /admin/partners/organisations/{id}/termination…`). Accrual already stops for non-ACTIVE organisations; earned entries stay for the final settlement. |
| T-127 | Done (deviation) | `GET /audit` (filters, keyset paging, no IP/UA/details), `POST /audit/exports` (step-up, worker-built CSV watermarked with the requester, 15-minute link, requester only), 5-minute Merkle seals chained and written to WORM under Object Lock, nightly verifier with `audit_seal_failures_total`; a superuser edit is detected in tests. Share access is now audited with the grant and purpose it used. **Deviation:** the nightly WORM copy is JSON lines, not Parquet. Staging Object Lock test pending (T-137). |
| T-128 | Done | `GET /app/partner-access-log`: every partner-user action on the family across organisations, with organisation, person (where the customer may see the name), plain-language action, grant scope and purpose; no IP or device data. |
| T-129 | Done | `partner_retention_policies` (design §18.4 defaults, admin-editable), nightly job through `tj_retention_purge`, owned by the NOLOGIN `partner_retention` role (no app role can delete), refusing cutoffs inside the period; click rows rolled up daily before deletion; ended-share ciphertext deleted; audit partitions only counted as eligible when sealed, verified and in WORM. DSR log/complete/reject on the admin API (30-day SLA) correcting or deleting invitation name and contact. Migration is `0016`. |
| T-130 | Done | Compliance › Audit logs (filters, paging, export with step-up and polling). Agreements and Settings were completed in M2/M4b. |

**M6b: verification and operations**

| Task | Status | Notes |
|---|---|---|
| T-131 | Done; DAST needs staging | `tests/security/`: every body model forbids extra fields (static) plus injection probes; security headers on every route of all three surfaces; refresh/logout double-submit CSRF and cookie-only auth; IDOR fuzz (organisation A's IDs on every partner route as B's Owner). Found and fixed: the review-question body accepted extra fields; `GET /team/{id}/keys` answered for users of other organisations. `dast.yml` runs the ZAP baseline and authenticated API scan weekly; triage in `ops/runbooks/dast-triage.md`. |
| T-132 | Done (deviation) | `tests/faults/` (nightly): PG, Redis, core, KMS, S3, audit write, PDP, broker and bad tokens all fail closed. Found and fixed: a PDP exception now audits `PDP_ERROR` and answers 503 (was an unhandled 500); the SSE stream checks Redis first. **Deviation:** faults are injected at each adapter in-process, not with Toxiproxy. |
| T-133 | Written; run needs staging | `tests/load/` k6 ramp, soak and spike with per-class thresholds and token refresh; synthetic seed (`data-seed/seed.py`, integration-tested). `ops/runbooks/perf-baseline.md` snapshots and restores staging around a run. |
| T-134 | Done | Playwright (`e2e/`), 7 journeys against `scripts/e2e_stack.py` (real APIs, worker and PostgreSQL; fake core; the reference customer client approves): sign-in, onboarding to activation, invite family, ask/approve/open/revoke with live removal, referral to commission, offboarding. `e2e.yml` runs them on PRs and nightly. Found and fixed: emailed links lost their fragment token before the router read it; MFA and step-up autofocus broke typing under semantics; table rows hid their action buttons from assistive tech; the documents list did not refresh on `access.revoked`. |
| T-135 | Done; staging routing check pending | Rules in `ops/prometheus/rules` (SLO burn rates 14.4×/6× for availability 99.9% and latency 250 ms, security alerts, platform alerts) with promtool unit tests; Alertmanager routing with file-mounted secrets and amtool route tests; six generated Grafana dashboards (no PII labels, aggregate-only SQL; enforced by `tests/unit/test_ops_as_code.py`); a runbook for every alert in `ops/runbooks/alerts/`. Found and fixed: most §24 instruments were declared but never recorded (auth failures, authz denials, audit write failures, share integrity, key releases, notification failures, outbox lag); latency histograms used the SDK's millisecond buckets for seconds. `ops.yml` runs the checks. |
| T-136 | Code done; first drill pending | `envs/dr`: the prod stack as a pilot light in ap-south-2 (services at 0, the database a cross-region read replica, `fields`/`secrets` KMS replicas). `modules/dr` from `envs/prod`: automated-backup replication, AWS Backup with a locked DR vault, S3 replication with RTC and delete markers, ECR replication. `ops/runbooks/dr.md` (failover, failback, quarterly drill and record template); `scripts/dr_verify.py` checks the seal chain, the WORM copy and the RPO (integration-tested). **Deviation:** app secrets are written to both regions by the key ceremony instead of Secrets Manager replication (a replica secret cannot be owned by the DR stack after failover). |
| T-137 | Checklist written; external steps open | `docs/launch/phase1-checklist.md`: verification evidence, pen test and crypto review, production apply order, known gaps with owners, incident response, support, break-glass with dual approval, go-live and rollback, sign-offs. Blockers it names: the database role bootstrap tool, a real RabbitMQ and AWS KMS run, legal agreement texts, and a Cloudflare maintenance rule. |

---

## 2. Phase 1 tasks

### M0 — Foundation

#### T-001 · Create repository scaffolding
- **Objective**: Establish the monorepo layout and engineering conventions.
- **Reqs**: PRIN-13 (enabling)
- **Depends on**: —
- **Files**: root `README.md`, `.editorconfig`, `.gitignore`, `.gitattributes`, `CODEOWNERS`, `backend/`, `frontend/`, `e2e/`, `infra/`, `ops/`, `tests/load/`, `docs/adr/0001..0013.md` (ADRs from design §1)
- **Steps**:
  1. `git init`. Remove the zero-byte placeholder file `frontend` at the repo root (after confirming it is empty), and create the `frontend/` directory in its place.
  2. Create the directory skeleton (§0.4) and copy ADR-01…ADR-13 into `docs/adr/`.
  3. Add a pre-commit config with gitleaks, ruff, end-of-file and large-file guards.
  4. Add a PR template containing the DoD checklist (§0.2).
- **Tests**: Pre-commit runs cleanly on a fresh clone.
- **Acceptance**: The tree matches §0.4. The PR template shows the DoD. gitleaks blocks a seeded fake AWS key.
- **Security**: Secret scanning is active from the first commit (REQ-SEC-011).

#### T-002 · Implement CI pipeline baseline
- **Objective**: Run lint, typecheck, tests and security scanners on every PR, and block merges on failure.
- **Reqs**: REQ-SEC-011, REQ-SEC-013, REQ-TEST-001
- **Depends on**: T-001
- **Files**: `.github/workflows/{backend,frontend,security,infra}.yml`, `backend/pyproject.toml` (tool config), `frontend/analysis_options.yaml`, `.semgrep/` rules
- **Steps**:
  1. Backend job: `uv sync --frozen`, ruff, `mypy --strict`, import-linter, pytest with coverage ≥ 85% on changed modules.
  2. Frontend job: `fvm flutter analyze`, `flutter test`, golden tests.
  3. Security job: Semgrep (including a custom rule banning f-string SQL and `text()` with interpolation, REQ-SEC-006), Bandit, pip-audit (`--require-hashes`), osv-scanner for pub/npm, gitleaks, trivy (images), checkov (Terraform).
  4. Make the jobs required status checks, and add Renovate configuration.
- **Tests**: A seeded vulnerable dependency and a seeded raw-SQL interpolation both fail CI.
- **Acceptance**: All jobs are required. Pipeline duration is under 15 minutes.
- **Security**: Use pinned action SHAs and least-privilege `GITHUB_TOKEN` permissions.

#### T-003 · Set up local development environment
- **Objective**: Give developers a reproducible stack with one command.
- **Reqs**: (enabling)
- **Depends on**: T-001
- **Files**: `docker-compose.yml`, `backend/Dockerfile`, `infra/local/{pgbouncer.ini,rabbitmq.conf,init.sql}`, `Makefile`
- **Steps**:
  1. Add services: postgres:16, pgbouncer (transaction mode), redis:7 (with requirepass), rabbitmq:3.13-management, minio, mailpit, clamav, toxiproxy.
  2. Add `init.sql` creating the roles `partner_migrator`, `partner_app`, `customer_partner_app`, `admin_partner_app`, `partner_worker`, with no BYPASSRLS on any app role.
  3. Add Makefile targets: `up`, `migrate`, `seed`, `test`, `e2e`.
- **Tests**: `make up && make migrate && make test` passes on a clean machine.
- **Acceptance**: The documented setup takes under 10 minutes.
- **Security**: Dev credentials are local-only and never reused elsewhere. The `.env.example` contains no real values.

#### T-004 · Create backend application skeleton with security headers
- **Objective**: Provide three FastAPI entrypoints sharing core, with health checks, config and a security-header middleware.
- **Reqs**: ADR-01, REQ-SEC-003, REQ-SEC-004, REQ-SEC-017, REQ-SEC-015
- **Depends on**: T-003
- **Files**: `backend/app/entrypoints/{partner_api,customer_partner_api,admin_partner_api}.py`, `app/core/config.py` (pydantic-settings, Secrets Manager loader), `app/core/security_headers.py`, `app/core/health.py`
- **Steps**:
  1. Settings are typed per environment. Loading fails if a required secret is missing.
  2. Add middleware: HSTS, CSP (API: `default-src 'none'; frame-ancestors 'none'`), nosniff, Referrer-Policy, Permissions-Policy, COOP and CORP, `Cache-Control: no-store`.
  3. Configure CORS with an exact-origin allow-list per entrypoint.
  4. Add `/healthz` (liveness) and `/readyz` (DB, Redis and MQ checks plus a clock-skew check, design §20).
  5. Disable `/docs` in production, and cap request bodies at 1 MiB.
- **Tests**: Header assertions per entrypoint. CORS rejects a foreign origin. A production error response contains no stack trace.
- **Acceptance**: Each entrypoint starts in isolation and mounts only its own routers.
- **Security**: The admin entrypoint refuses to start if configured with the partner audience.

#### T-005 · Implement structured logging with PII redaction and Sentry
- **Objective**: Make all logs JSON and PII-safe.
- **Reqs**: PRIN-10, REQ-OBS-002, REQ-OBS-003, REQ-AUD-003
- **Depends on**: T-004
- **Files**: `app/core/logging.py`, `app/core/redaction.py`, `tests/security/test_log_redaction.py`
- **Steps**:
  1. Configure structlog with these processors: request_id, trace_id, route_template, redaction, JSON renderer.
  2. Redaction combines a key deny-list (design §17.1) with value patterns for PAN, Aadhaar, email, phone, JWTs and base64 blobs longer than 64 characters.
  3. Initialise Sentry with `send_default_pii=False`, a `before_send` scrubber, and no request bodies.
- **Tests**: A property-based test (hypothesis) asserts that seeded secrets never appear in the captured log output.
- **Acceptance**: The redaction test is part of CI security tests.
- **Security**: Redaction is the default. Logging raw request bodies is prohibited and enforced by a Semgrep rule.

#### T-006 · Bootstrap OpenTelemetry tracing and metrics
- **Objective**: Emit traces and the metric set defined in design §24.
- **Reqs**: REQ-OBS-001
- **Depends on**: T-004
- **Files**: `app/core/telemetry.py`, `infra/local/otel-collector.yaml`
- **Steps**:
  1. Add auto-instrumentation for FastAPI, SQLAlchemy, asyncpg, Redis, aio-pika and httpx.
  2. Create a metric registry module with the named metrics.
  3. Strip span attributes of query parameters and bodies.
- **Tests**: A unit test checks the exporter output for the required metric names and confirms no PII attributes.
- **Acceptance**: Traces are visible in the local collector, and the route-template label is used.
- **Security**: No PII in span attributes.

#### T-007 · Build database foundation (async engine, Alembic, UUIDv7, RLS roles)
- **Objective**: Provide a request-scoped async session with a transaction-local RLS context, and model base mixins.
- **Reqs**: REQ-AUTHZ-010, REQ-AUTHZ-011, REQ-SCAL-002
- **Depends on**: T-003, T-004
- **Files**: `app/core/db.py`, `app/core/rls.py`, `app/core/ids.py`, `app/core/models_base.py`, `backend/migrations/env.py`, `migrations/versions/0001_foundation.py`
- **Steps**:
  1. Create the async engine through PgBouncer (`statement_cache_size=0`), with pool settings from config and a 2 s acquire timeout.
  2. Mixins: `UUIDv7PK`, `Timestamps`, `Versioned` (optimistic locking via `version_id_col`), `OrgScoped` (`org_id` NOT NULL).
  3. `rls.set_context(session, org_id, surface, family_id=None)` runs `set_config(..., true)` at transaction start.
  4. Migration 0001 installs extensions (`citext`, `pg_trgm`, `pg_partman`), creates the RLS helper function, and sets role grants.
- **Tests**: Repository test: with no `app.org_id` set, a query on an RLS table returns zero rows. With org A set, org B's rows are invisible.
- **Acceptance**: Migrations upgrade and downgrade cleanly. All app roles lack BYPASSRLS (asserted by a test).
- **Security**: The migrator role is used only by the migration task.

#### T-008 · Implement error model and error-code registry
- **Objective**: Return problem+json errors with the codes in design §13.2.
- **Reqs**: REQ-SEC-017, REQ-UX-006
- **Depends on**: T-004
- **Files**: `app/core/errors.py`, `app/core/problem.py`, `docs/api/errors.md` (generated)
- **Steps**:
  1. Create a `ErrorCode` enum carrying HTTP status and title, and a `DomainError` hierarchy.
  2. Map Pydantic validation errors to `errors[]` entries of `{field, code, message}`.
  3. Add a catch-all handler: return 500 with `request_id` only.
  4. Generate the docs page from the enum.
- **Tests**: Every enum code is documented. The validation mapping is tested. An unknown exception returns a generic body.
- **Acceptance**: All later tasks use only registered codes (enforced by a Semgrep rule).
- **Security**: Never echo raw input values in error messages.

#### T-009 · Build signed keyset pagination utility
- **Objective**: Provide opaque, tamper-evident cursors and a standard page envelope.
- **Reqs**: REQ-FAM-003, REQ-PERF-005, ADR-11
- **Depends on**: T-007, T-008
- **Files**: `app/core/pagination.py`
- **Steps**:
  1. `encode_cursor(sort_values, id, filter_hash)` uses an HMAC-SHA256 key from secrets, then base64url.
  2. `apply_keyset(query, sort_spec, cursor)` uses a whitelisted sort spec. The limit defaults to 25 and is capped at 100.
- **Tests**: A tampered cursor returns `400 INVALID_CURSOR`. A cursor reused with different filters is rejected. Hypothesis tests stable ordering with duplicate sort keys.
- **Acceptance**: Reusable from any repository in about 3 lines.
- **Security**: The HMAC key rotates with a dual-key verification window.

#### T-010 · Implement idempotency middleware
- **Objective**: Enforce `Idempotency-Key` on designated POSTs and replay stored responses.
- **Reqs**: REQ-SEC-016
- **Depends on**: T-007, T-008
- **Files**: `app/core/idempotency.py`, migration `0002_idempotency.py`
- **Steps**:
  1. Add a route decorator `@idempotent`.
  2. Look up `(user_id, key)`. On hit: same body hash replays the response; a different hash returns 422; an in-progress entry returns 409 `CONFLICT_STATE`.
  3. Store the response encrypted with an app data key. TTL is 24 h.
  4. A missing header returns `428 PRECONDITION_REQUIRED`.
- **Tests**: Replay, conflict, a concurrent race (two parallel requests produce one execution) and expiry.
- **Acceptance**: The decorator is applied to all routes listed in REQ-SEC-016 as they are built.
- **Security**: Keys are scoped per user, so one user cannot replay another user's response.

#### T-011 · Implement rate limiting with fail-closed policy
- **Objective**: Provide a Redis GCRA limiter with per-IP, per-user and per-org policies.
- **Reqs**: REQ-SEC-009, REQ-AUTH-006, REQ-AUTHZ-007
- **Depends on**: T-004
- **Files**: `app/core/rate_limit.py`, `config/rate_limits.yaml`
- **Steps**:
  1. Implement a Lua-script GCRA. Policies are named (`auth_login_ip`, `auth_login_account`, `consent_request_user_family`, `general_user`).
  2. If Redis errors on an auth policy, return 503. For other policies, fall back to an in-memory per-node token bucket.
  3. Emit `RateLimit-*` headers and `Retry-After`.
- **Tests**: Limit enforcement, plus a Toxiproxy Redis-down test for both branches.
- **Acceptance**: Policies are configurable without a code change.
- **Security**: Hash account identifiers in rate-limit keys, so no raw email is stored in Redis.

#### T-012 · Implement transactional outbox, relay and inbox consumer framework
- **Objective**: Publish domain events reliably and consume them idempotently.
- **Reqs**: REQ-SCAL-004, ADR-08
- **Depends on**: T-007
- **Files**: `app/core/outbox.py`, `app/core/inbox.py`, `app/entrypoints/relay.py`, `app/entrypoints/worker.py`, `app/events/schemas/`, migration `0003_outbox_inbox.py`
- **Steps**:
  1. `outbox.emit(session, event)` validates the event against its JSON Schema and inserts it in the caller's transaction.
  2. The relay takes the advisory-lock leadership, selects with `SKIP LOCKED` in batches, waits for publisher confirms, then marks rows published.
  3. The consumer base class provides an inbox dedupe insert, retry queues with backoff, a DLQ, and an `aggregate.version` staleness check.
- **Tests**: Exactly-once effects under duplicate delivery. Outbox lag metric. Events survive a broker outage (Toxiproxy).
- **Acceptance**: A sample event flows end to end in compose.
- **Security**: An event-schema lint forbids fields named in the redaction deny-list.

#### T-013 · Build audit writer and partitioned audit table
- **Objective**: Record append-only audit events in the business transaction, with redaction.
- **Reqs**: REQ-AUD-001 – REQ-AUD-004, REQ-AUTHZ-012
- **Depends on**: T-005, T-007
- **Files**: `app/audit/{writer.py,models.py}`, migration `0004_audit.py`, `tests/security/test_audit_redaction.py`
- **Steps**:
  1. Create the table per design §17.2, with monthly partitions via pg_partman, and grant only INSERT/SELECT to app roles.
  2. `AuditWriter.record(...)` in the caller's transaction computes `row_hash`. `record_denial(...)` runs in a separate short transaction.
  3. Implement IP handling: store `ip_prefix`, and `ip_enc` via KMS (locally, the fake KMS from T-015).
- **Tests**: A redaction property test. UPDATE/DELETE as `partner_app` fail. A rolled-back business transaction still leaves its denial audit row.
- **Acceptance**: The writer API is used by all later tasks.
- **Security**: The `details` field has a size cap (4 KiB) and an allow-listed value shape.

#### T-014 · Implement scheduler with leader election
- **Objective**: Run periodic jobs (sweeps, approvals, retention) exactly once across replicas.
- **Reqs**: REQ-GRANT-004/010, REQ-PRIV-005 (enabling)
- **Depends on**: T-012
- **Files**: `app/entrypoints/scheduler.py`, `app/core/jobs.py`
- **Steps**:
  1. Take leadership via `pg_try_advisory_lock`. Hold a job registry with cron specs.
  2. The scheduler enqueues job messages and does not execute them inline.
- **Tests**: Two scheduler instances produce one enqueue per tick.
- **Acceptance**: A sample job runs every minute in compose.
- **Security**: Jobs run as `partner_worker` with an explicit `SystemContext` that is audited.

#### T-015 · Define integration ports and fake adapters
- **Objective**: Define the CorePlatform, Email, SMS, KYC, AV and KMS ports, with fakes for tests and dev.
- **Reqs**: design §3.4, A-01
- **Depends on**: T-004
- **Files**: `app/ports/*.py`, `app/adapters/fake/*.py`, `app/adapters/http_core.py` (mTLS, timeout, circuit breaker), `app/core/kms.py`
- **Steps**:
  1. Write Protocols matching design §3.4.
  2. Make `FakeCoreAdapter` seedable with families, readiness and category schemas.
  3. Implement the KMS envelope helper (`encrypt_field`/`decrypt_field`, with an AWS KMS adapter and a local AES-GCM fake).
- **Tests**: Contract tests run against the fakes. The circuit breaker opens after failures, and the caller fails closed (503).
- **Acceptance**: Every later module depends on the ports, never on concrete adapters.
- **Security**: The HTTP adapter has a TLS-pinned CA, and egress goes through the proxy configuration.

#### T-016 · Implement object storage service with quarantine and scan pipeline
- **Objective**: Provide presigned uploads and downloads with server-generated keys, and an AV scan for non-ZK files.
- **Reqs**: REQ-SEC-010, REQ-ONB-011, REQ-ZK-009
- **Depends on**: T-012, T-015
- **Files**: `app/core/storage.py`, `app/modules/files/{models,service,worker}.py`, migration `0005_files.py`
- **Steps**:
  1. `presign_put(bucket_class, size, mime)` pins content-length-range and content-type. The key is `uuid/…`. TTL is 15 minutes.
  2. `presign_get(key, ttl=60)` sets the response header override `Cache-Control: no-store`.
  3. On a quarantine upload event (S3 notification → MQ), the scanner worker runs ClamAV. A clean file is promoted; an infected one is deleted and audited.
- **Tests**: The EICAR file is rejected. A size mismatch is rejected. A file in `PENDING` status cannot be downloaded.
- **Acceptance**: Buckets per class are created in compose (minio) and in Terraform (T-017).
- **Security**: Bucket policies deny public access and non-TLS requests.

#### T-017 · Create IaC baseline for staging
- **Objective**: Provide Terraform modules for network, ECS, RDS, ElastiCache, Amazon MQ, S3, KMS, Secrets Manager and the egress proxy.
- **Reqs**: ADR-13, REQ-SEC-012, REQ-AVAIL-001
- **Depends on**: T-002
- **Files**: `infra/terraform/modules/*`, `infra/terraform/envs/{staging,prod}/`
- **Steps**:
  1. Build modules per design §4: 3-AZ VPC, isolated data subnets, VPC endpoints, KMS keys per data class, S3 with Object Lock for the audit-worm bucket.
  2. Deploy ECS services with task roles of least privilege, a read-only root filesystem and IMDSv2 only.
  3. Apply the staging environment.
- **Tests**: checkov passes. `terraform plan` is clean in CI.
- **Acceptance**: Staging is reachable via a Cloudflare hostname that serves health checks.
- **Security**: The ALB security group allows only Cloudflare IP ranges. No public database. SCPs block public S3.

#### T-018 · Configure Cloudflare as code
- **Objective**: Configure WAF, bot management, Authenticated Origin Pulls, TLS 1.3-only, HSTS and rate rules.
- **Reqs**: REQ-SEC-001, REQ-SEC-002
- **Depends on**: T-017
- **Files**: `infra/cloudflare/*.tf`
- **Steps**:
  1. Enable OWASP managed rules, custom rules for `/api/v1/partner/auth/*` and `/public/*`, and Turnstile site keys.
  2. Enable AOP with a client certificate configured at the ALB.
  3. Set the minimum TLS version to 1.3 and enable HSTS preload.
  4. Put the admin hostname behind Cloudflare Access.
- **Tests**: An external scan (testssl.sh) shows TLS 1.3 only. A direct-to-ALB request is rejected.
- **Acceptance**: Configuration is applied to staging.
- **Security**: Cloudflare API tokens are scoped per zone.

#### T-019 · Create frontend skeleton with CSP-compatible build and web container
- **Objective**: Create the Flutter Web project with strict lints, self-hosted engine assets and an nginx container that sets the headers.
- **Reqs**: ADR-02, REQ-SEC-003, REQ-UX-002, REQ-PERF-007
- **Depends on**: T-001
- **Files**: `frontend/{pubspec.yaml,.fvmrc,analysis_options.yaml,lib/main.dart,lib/app/*,web/index.html}`, `frontend/Dockerfile`, `frontend/nginx.conf`, `frontend/tool/lints/` (custom lint package)
- **Steps**:
  1. Pin Flutter with FVM. Add Riverpod, go_router and dio.
  2. In `main.dart`, call `SemanticsBinding.instance.ensureSemantics()`.
  3. Build with `--wasm --no-web-resources-cdn --pwa-strategy=none`.
  4. Remove inline scripts from `index.html`.
  5. nginx sets: CSP (`default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'` (required by the Flutter engine; to be reviewed); `img-src 'self' blob: data:`; `connect-src 'self' https://<s3-bucket-host>`; `worker-src 'self' blob:`; `frame-ancestors 'none'`; `object-src 'none'`; `base-uri 'none'`; `require-trusted-types-for 'script'`), HSTS, COOP/COEP/CORP, and caching rules (design §16).
  6. Add custom lints: ban `localStorage` outside `ui_prefs.dart`; ban `print`; ban `HtmlElementView` outside the approved viewer.
- **Tests**: The header test in CI (curl against the container). The app boots under CSP without console violations (Playwright smoke test).
- **Acceptance**: The shell renders "Tijori Partner" with a semantics tree present.
- **Security**: Any CSP relaxation needs a security-review sign-off recorded in an ADR.

#### T-020 · Build design system tokens and core components
- **Objective**: Implement the tokens and base components in design §19.4.
- **Reqs**: REQ-UX-002, REQ-UX-003, REQ-UX-004, REQ-UX-005
- **Depends on**: T-019
- **Files**: `frontend/lib/design_system/{tokens,theme,typography}.dart`, `components/{tj_button,tj_text_field,tj_select,tj_date_field,tj_card,tj_status_chip,tj_empty_state,tj_error_state,tj_denied_state,tj_skeleton,tj_dialog,tj_toast,tj_tabs,tj_stat_tile}.dart`, `lib/design_system/status_presenter.dart`, `frontend/assets/fonts/Inter*`
- **Steps**:
  1. Define the tokens with AA-verified contrast. Self-host Inter.
  2. Make every interactive component ≥ 44 px, with focus rings and semantics labels.
  3. Make `StatusPresenter` the single map from enum to label, icon and tone.
  4. Add a gallery route available in dev only.
- **Tests**: Widget tests for each component (keyboard, semantics, disabled state). Golden tests. A contrast unit test over the token pairs.
- **Acceptance**: The components are documented in the gallery and used by all screens.
- **Security**: Text components render plain text only.

#### T-021 · Build table component and application shell with navigation
- **Objective**: Provide the paged, sortable, keyboard-navigable table, plus the layout shell with the left navigation from design §19.3.
- **Reqs**: REQ-UX-001, REQ-UX-007, REQ-FAM-003
- **Depends on**: T-020
- **Files**: `components/tj_table.dart`, `components/tj_nav_rail.dart`, `lib/app/shell.dart`, `lib/app/router.dart`
- **Steps**:
  1. The table accepts a cursor-paged data source, supports sorting via whitelisted keys, has a row height setting, a sticky header, and responsive column hiding.
  2. Nav items are driven by phase flags and a capability set (UX only).
  3. Implement breakpoints: ≥ 1280, ≥ 768 and mobile.
  4. Add the static Support contact page and the compliance-query email route (REQ-SUP-003).
- **Tests**: Widget tests for keyboard navigation and paging. A golden test at three widths.
- **Acceptance**: Nav items for later phases are hidden.
- **Security**: Hiding a nav item is not a security control. The server enforces access (PRIN-06).

#### T-022 · Generate frontend API client and interceptors
- **Objective**: Generate the typed client from OpenAPI, with auth/refresh, ETag, Idempotency-Key and problem mapping.
- **Reqs**: REQ-AUTH-010, REQ-SEC-016, REQ-UX-006
- **Depends on**: T-008, T-019
- **Files**: `frontend/lib/core/api/{api_client.dart,interceptors/*.dart,generated/}`, `tool/gen_api.sh`
- **Steps**:
  1. Generate with openapi-generator (`dart-dio`) from the backend `openapi.json`. CI verifies the generated client is not stale.
  2. Interceptors: attach the bearer token; single-flight refresh with a Web Locks guard; add `Idempotency-Key` for marked operations; send `If-Match` from the cached ETag; map problem+json to `ApiError` and form field errors.
- **Tests**: Unit tests with a mocked adapter: refresh on 401 `AUTH_SESSION_EXPIRED` happens once; no infinite loops; `AUTH_STEP_UP_REQUIRED` triggers the step-up callback.
- **Acceptance**: Feature repositories call only the generated client.
- **Security**: Tokens are never logged or persisted.

### M1 — Identity and authorisation core

#### T-030 · Create partner organisation and user schema
- **Objective**: Create the tables `partner_organisations`, `partner_branches`, `partner_teams`, `partner_team_members` and `partner_users`, with models and scoped repositories.
- **Reqs**: REQ-ORG-001, REQ-ORG-002, REQ-ORG-005, REQ-AUTHZ-010
- **Depends on**: T-007, T-015
- **Files**: `app/modules/organisations/{models,repository,schemas}.py`, `app/modules/team/models.py`, migration `0010_orgs_users.py`
- **Steps**:
  1. Create the columns per design §12.5. Store PAN and GSTIN encrypted, with blind indexes. Add check constraints for statuses.
  2. Enable RLS policies on all tables. `partner_users.email` is globally unique (citext).
  3. Make partner types a config table, `partner_types`.
- **Tests**: Repository CRUD tests. RLS isolation. Uniqueness of PAN via the blind index.
- **Acceptance**: The migration is reversible and the ERD matches design §12.2.
- **Security**: PAN and GSTIN are never stored in plaintext columns.

#### T-031 · Create role and capability catalogue with built-in matrix seed
- **Objective**: Seed the capability catalogue and the built-in roles from design §7.2–7.3 as data.
- **Reqs**: REQ-RBAC-001, REQ-RBAC-002, REQ-RBAC-004, REQ-RBAC-006
- **Depends on**: T-030
- **Files**: `app/authz/capabilities.py` (enum mirrored to the DB), `app/modules/team/models.py` (`partner_roles`, `partner_role_capabilities`, `partner_user_roles`), migration `0011_roles.py`, `seeds/roles.v1.yaml`
- **Steps**:
  1. Define the capabilities enum and the DB table with the flags `compliance_allowed`, `reserved_owner` and `requires_step_up`.
  2. A YAML seed of the role matrix is loaded by the migration. Each role carries `definition_version = 1`.
  3. A consistency test compares the enum, the DB and the YAML.
- **Tests**: The matrix test verifies the YAML against an expected table snapshot taken from design §7.3. No role contains a vault-data capability, because none exists (REQ-RBAC-006).
- **Acceptance**: Roles are queryable. The version bumps on change.
- **Security**: Owner-reserved capabilities cannot be attached to any other role (DB check plus service check).

#### T-032 · Implement password hashing and policy service
- **Objective**: Provide Argon2id hashing and verification with rehash-on-login, plus the password policy.
- **Reqs**: REQ-AUTH-003, REQ-AUTH-021
- **Depends on**: T-004
- **Files**: `app/modules/identity/passwords.py`
- **Steps**:
  1. Use argon2-cffi with parameters from config, and `needs_rehash` handling.
  2. Policy: minimum 12 characters, a zxcvbn score ≥ 3, and a breached-password k-anonymity check through the egress proxy. The breach check is skipped, not failed, if the provider is down, and the user is warned.
  3. Hold a dummy hash for unknown-user timing equalisation.
- **Tests**: Hash/verify, rehash, policy cases, and timing-equalisation smoke checks.
- **Acceptance**: Hashing takes 150–400 ms on staging hardware. Parameters are tuned and recorded.
- **Security**: Use constant-time comparisons. No password ever reaches logs (redaction test).

#### T-033 · Implement partner login (password step) and MFA challenge issue
- **Objective**: Implement `POST /partner/auth/login`, which issues an MFA challenge.
- **Reqs**: REQ-AUTH-001, REQ-AUTH-004, REQ-AUTH-005, REQ-AUTH-006, REQ-AUTH-018
- **Depends on**: T-010, T-011, T-013, T-030, T-032
- **Files**: `app/modules/identity/{router_partner.py,service.py,models.py (partner_auth_challenges)}`, migration `0012_auth.py`
- **Steps**:
  1. Validate the Turnstile token at the edge, re-verified server-side.
  2. Apply the rate limits. Then load the user or take the dummy path, and verify the password.
  3. Apply lockout and progressive delay.
  4. Create the challenge (stored hashed, 5 min). Audit success and failure.
  5. Return the same 401 for an unknown user and for a wrong password.
- **Tests**: Unknown versus known email give identical body and status. Lockout at 10 attempts. Rate limit returns 429. An unverified email returns 403 `AUTH_EMAIL_UNVERIFIED`, but only after the password is correct.
- **Acceptance**: Matches the design §13.4 schema.
- **Security**: The challenge ID is high-entropy and single-use.

#### T-034 · Implement TOTP enrolment, MFA verification and recovery codes
- **Objective**: Implement TOTP enrol/confirm, `POST /auth/mfa/verify` and recovery codes.
- **Reqs**: REQ-AUTH-002, REQ-AUTH-007, REQ-AUTH-008
- **Depends on**: T-033, T-015 (KMS)
- **Files**: `app/modules/identity/mfa_totp.py`, `models.py` (`partner_mfa_factors`)
- **Steps**:
  1. Enrol: generate the secret (encrypted with KMS) and return an otpauth URI. Confirming requires a valid code.
  2. Verify: ±1 step tolerance, and store `last_used_step` for replay prevention.
  3. Recovery codes: issue 10, hashed with Argon2id, single use, shown once.
  4. Enforce enrolment gating via `mfa_enrolment_only` sessions.
- **Tests**: Code replay rejected. Skew tolerance. A recovery code works once. An enrolment-only session gets 403 `AUTH_MFA_ENROLMENT_REQUIRED` on other routes.
- **Acceptance**: A user cannot reach non-enrolment APIs without MFA.
- **Security**: Secrets are decrypted only in memory, for the duration of verification.

#### T-035 · Implement sessions, tokens, refresh rotation and logout
- **Objective**: Create sessions, issue ES256 access tokens, rotate refresh tokens with reuse detection, and implement logout with CSRF.
- **Reqs**: REQ-AUTH-010, REQ-AUTH-011, REQ-AUTH-013, REQ-AUTH-019, REQ-AUTH-022, REQ-AUTH-023, REQ-SEC-005
- **Depends on**: T-034
- **Files**: `app/modules/identity/{sessions.py,tokens.py}`, models (`partner_sessions`, `partner_refresh_tokens`, `partner_devices`), migration `0013_sessions.py`
- **Steps**:
  1. JWT signing keys come from Secrets Manager with a `kid`, and an internal JWKS supports rotation.
  2. Claims are limited to design §6.2.
  3. Refresh rotation and reuse detection revoke the whole session family.
  4. Cookies: `tj_rt`, `tj_csrf`, `tj_dev`.
  5. Logout revokes the session and clears the cookies.
- **Tests**: Reuse detection. A wrong-audience token is rejected (customer/admin tokens). The absolute expiry is enforced. A missing or incorrect CSRF token returns 403.
- **Acceptance**: Schemas match design §13.4.
- **Security**: Refresh tokens are stored as SHA-256 hashes only, and the cookie path is restricted.

#### T-036 · Implement per-request authentication context with idle and absolute timeouts
- **Objective**: Provide the `AuthContext` dependency: one PG round trip per request, plus timeout enforcement.
- **Reqs**: REQ-AUTH-012, REQ-AUTH-014, REQ-REV-004, ADR-03
- **Depends on**: T-035
- **Files**: `app/authz/context.py`, `app/modules/identity/dependencies.py`
- **Steps**:
  1. Verify the JWT, then run the session ⨝ user ⨝ org query (design §6.2).
  2. Reject on session status, idle timeout, absolute timeout or user status.
  3. Throttle `last_seen_at` updates.
  4. Call `rls.set_context`.
- **Tests**: A revoked session fails on the next request, even with an unexpired JWT. Idle and absolute timeouts are tested with clock control. DB down returns 503.
- **Acceptance**: p95 of the dependency is ≤ 5 ms in a local benchmark.
- **Security**: No caching of session state (ADR-03).

#### T-037 · Implement WebAuthn passkeys
- **Objective**: Support passkey registration, authentication as MFA, and listing/removal.
- **Reqs**: REQ-AUTH-009
- **Depends on**: T-034, T-038
- **Files**: `app/modules/identity/mfa_webauthn.py`, `frontend/lib/core/auth/webauthn_interop.dart`
- **Steps**:
  1. Use py_webauthn with RP ID `partner.tijori.ai` (configurable per environment) and `userVerification=required`.
  2. Validate the sign-count.
  3. Removing a factor requires step-up and is blocked for the last remaining factor.
- **Tests**: Registration and assertion with a virtual authenticator (Playwright WebAuthn API). Sign-count regression rejected.
- **Acceptance**: A user can log in with a passkey as the MFA step.
- **Security**: Use an attestation `none` policy, documented.

#### T-038 · Implement step-up re-authentication
- **Objective**: Implement `POST /auth/step-up` and the `@requires_step_up(300)` decorator.
- **Reqs**: REQ-AUTH-016
- **Depends on**: T-036
- **Files**: `app/modules/identity/step_up.py`, `app/authz/decorators.py`
- **Steps**:
  1. Re-verify the TOTP or passkey and set `step_up_at`.
  2. The decorator returns 401 `AUTH_STEP_UP_REQUIRED` when the step-up is stale.
  3. Capabilities flagged `requires_step_up` apply the decorator automatically via the PDP.
- **Tests**: Boundary at 300 s. Every sensitive route in REQ-AUTH-016 is covered (registry test).
- **Acceptance**: The registry test lists all sensitive routes.
- **Security**: Step-up is bound to the session, not to the user.

#### T-039 · Implement session and device list with revoke
- **Objective**: Implement `GET/DELETE /partner/auth/sessions`.
- **Reqs**: REQ-AUTH-015
- **Depends on**: T-036
- **Files**: `app/modules/identity/router_partner.py`
- **Steps**:
  1. List the user's own sessions with device label, approximate location (from Cloudflare geo), IP prefix and timestamps.
  2. Revoke a session, and emit `session.revoked` to SSE (wired later in T-107).
- **Tests**: A user cannot see or revoke another user's sessions (404). A revoked session fails immediately.
- **Acceptance**: The current session is marked in the response.
- **Security**: Show only the IP prefix.

#### T-040 · Implement login risk engine
- **Objective**: Score logins and apply the actions in design §6.4.
- **Reqs**: REQ-AUTH-017
- **Depends on**: T-033
- **Files**: `app/modules/identity/risk.py`, `config/risk.yaml`
- **Steps**:
  1. Signals: new device, country, impossible travel, ASN list, velocity.
  2. Thresholds come from config.
  3. Block with an email-approval link. Shorten idle timeout for elevated-risk sessions.
- **Tests**: Table-driven scoring tests. Cloudflare headers are ignored when the request is not from AOP.
- **Acceptance**: Every risk decision is audited, with the score.
- **Security**: Geo/IP data is minimised and retained per §18.4.

#### T-041 · Implement password reset, email verification and invitation acceptance
- **Objective**: Implement the token-based flows.
- **Reqs**: REQ-AUTH-018, REQ-AUTH-020
- **Depends on**: T-033, T-015 (Email)
- **Files**: `app/modules/identity/{reset.py,invitations.py}`
- **Steps**:
  1. Tokens are 256-bit, stored hashed, single use, with a 30 min TTL for reset and 7 days for invitations.
  2. The forgot-password endpoint always returns 202.
  3. A completed reset revokes all of the user's sessions.
  4. Invitation acceptance sets the password and starts MFA enrolment.
- **Tests**: No enumeration. Token reuse fails. All sessions are revoked after a reset.
- **Acceptance**: Emails contain no secrets beyond the link token.
- **Security**: Links use the `partner.tijori.ai` origin only.

#### T-042 · Build authentication and security screens
- **Objective**: Build the login, MFA, enrolment, recovery-code, step-up, idle-timeout, sessions and MFA-factor screens.
- **Reqs**: REQ-AUTH-001 – REQ-AUTH-016, REQ-UX-002, REQ-UX-004
- **Depends on**: T-021, T-022, T-035, T-037, T-038, T-039
- **Files**: `frontend/lib/features/auth/*`, `features/settings/security/*`, `lib/core/auth/{session_controller,idle_timer,step_up}.dart`
- **Steps**:
  1. Build the screens per design. The step-up dialog is reusable.
  2. The idle timer warns at T-60 s.
  3. The access token is held in memory.
  4. Implement Web Locks refresh coordination.
- **Tests**: Widget tests. A Playwright E2E test covers login with TOTP (seeded secret), idle logout and a revoked session redirecting to login.
- **Acceptance**: All error codes from design §13.2 for auth map to clear messages.
- **Security**: Never persist tokens. Clear memory on logout.

#### T-045 · Implement Policy Decision Point, SecureRouter and organisation-status gating
- **Objective**: Provide the PDP core with capability checks and org-status gating, and make the app refuse to boot with an unprotected route.
- **Reqs**: REQ-AUTHZ-001, REQ-AUTHZ-003, REQ-AUTHZ-005, REQ-AUTHZ-006, REQ-AUTHZ-008, REQ-AUTHZ-009, REQ-ONB-009, REQ-RBAC-008
- **Depends on**: T-031, T-036
- **Files**: `app/authz/{pdp.py,decorators.py,reasons.py,secure_router.py}`
- **Steps**:
  1. Implement `Decision` and `PolicyDecisionPoint.check` per design §7.5.
  2. Implement the org-status allow-list table from design §7.6, including agreement re-acceptance.
  3. `SecureRouter` validates at startup that every route has `authorize` or `@public`.
  4. Exceptions inside the PDP produce a 503 deny.
  5. Denials are audited with a reason code.
- **Tests**: Unit tests per status and capability. An unprotected route fails startup. An injected exception results in a 503 deny.
- **Acceptance**: All routers use `SecureRouter` (CI check).
- **Security**: Reason codes are never returned to the client.

#### T-046 · Implement partner–family relationship authorisation (visibility scopes)
- **Objective**: Provide `VisibilityScope.families(ctx)`, `ScopedRepository`, and uniform 404 responses.
- **Reqs**: REQ-AUTHZ-002, REQ-AUTHZ-004, REQ-LINK-006
- **Depends on**: T-045, T-070 (pulled forward into M1)
- **Files**: `app/authz/visibility.py`, `app/core/scoped_repository.py`
- **Steps**:
  1. Implement the SQL from design §7.4 as a SQLAlchemy selectable.
  2. `ScopedRepository.get(ctx, id)` adds org and visibility predicates and returns `None` on a miss. The router helper `get_or_404`.
  3. `SystemContext` is for workers only.
- **Tests**: Scope matrix: ORG, BRANCH, TEAM and ASSIGNED users see exactly their expected family sets. A cross-org ID returns 404, with a body identical to that for a random UUID.
- **Acceptance**: The query plan uses indexes on the 100k-link test dataset, with p95 under 20 ms.
- **Security**: A lint rule forbids direct `session.get(Model, id)` for org-scoped models outside repositories.

#### T-047 · Apply RLS policies to all tenant tables
- **Objective**: Enforce defence-in-depth tenant isolation in the database.
- **Reqs**: REQ-AUTHZ-010
- **Depends on**: T-007, T-030
- **Files**: migration `0014_rls_policies.py` (plus a pattern each later migration follows), `tests/integration/test_rls_coverage.py`
- **Steps**:
  1. Write the policy template per surface role. `FORCE ROW LEVEL SECURITY` on every table with `org_id`.
  2. Add a coverage test that introspects `pg_class` and fails if a table with `org_id` lacks RLS.
- **Tests**: The coverage test. A cross-org read through a raw SQL session as `partner_app` returns 0 rows.
- **Acceptance**: The coverage test is mandatory for all future migrations.
- **Security**: A missing context matches nothing (fail closed).

#### T-048 · Implement authorisation caching with version keys and Redis fallback
- **Objective**: Cache capability sets and visible-family sets without risking staleness.
- **Reqs**: REQ-AUTHZ-007, REQ-RBAC-008, design §7.8
- **Depends on**: T-045, T-046
- **Files**: `app/authz/cache.py`
- **Steps**:
  1. Version-keyed caches. Bump `authz_version` on role/assignment/link changes (via a service hook).
  2. On Redis errors, compute from PG.
- **Tests**: A role change is effective on the next request. With Redis down, decisions are still correct (Toxiproxy).
- **Acceptance**: Cache hit ratio is above 90% in the load test.
- **Security**: Grants and keys are never cached (an assertion test checks no grant data is in Redis).

#### T-049 · Build authorisation matrix test harness
- **Objective**: Provide a generic parametrised suite that runs the 10-case matrix (REQ-TEST-002) for every registered endpoint.
- **Reqs**: REQ-TEST-002
- **Depends on**: T-045, T-046
- **Files**: `backend/tests/authz_matrix/{conftest.py,registry.py,test_matrix.py}`, `tests/authz_matrix/fixtures/world.py`
- **Steps**:
  1. Build a fixture world: orgs A and B; users per role; families F1 (linked to A, assigned), F2 (linked to A, unassigned), F3 (linked to B); grants (active, expired, revoked); a suspended org C.
  2. Each endpoint registers a `MatrixSpec` (capability, resource builder, expected outcomes).
  3. CI fails if any SecureRouter route lacks a MatrixSpec.
- **Tests**: The harness's own self-test.
- **Acceptance**: The 10 cases from REQ-TEST-002 are generated per endpoint.
- **Security**: The tampered-ID case includes a wrong prefix, a random UUID, an ID from another org, and a malformed ID.

### M2 — Organisation, onboarding, team, keys

#### T-050 · Implement public partner application endpoint
- **Objective**: Implement `POST /public/partner-applications`, which creates a DRAFT org and an INVITED owner.
- **Reqs**: REQ-ONB-001
- **Depends on**: T-030, T-041
- **Files**: `app/modules/onboarding/{router_public.py,service.py,models.py}`, migration `0020_onboarding.py`
- **Steps**:
  1. Verify Turnstile and rate-limit per IP.
  2. Always return 202.
  3. If the email exists, send a "you already have an account" email instead.
  4. Create the org DRAFT, the owner user with the Owner role, and send the invitation.
- **Tests**: No enumeration. Duplicate applications. Bot-rejection path.
- **Acceptance**: The applicant receives the invitation and can set a password and enrol MFA.
- **Security**: Validate all fields strictly. The website URL is stored, never fetched (SSRF, REQ-SEC-008).

#### T-051 · Implement onboarding sections API with validation per partner type
- **Objective**: Implement `GET /partner/onboarding` and `PATCH /partner/onboarding/sections/{section}`.
- **Reqs**: REQ-ORG-002, REQ-ORG-003, REQ-ONB-004
- **Depends on**: T-050, T-045
- **Files**: `app/modules/onboarding/{schemas.py,validators.py}`, `config/onboarding_requirements.yaml` (mandatory sections per partner type)
- **Steps**:
  1. Sections: organisation, contacts, professional, locations, commercial.
  2. Validators: PAN regex, GSTIN checksum, CIN/LLPIN formats, E.164 phone.
  3. Track completion status per section.
- **Tests**: Validator unit tests (hypothesis for GSTIN checksum). Section access requires `org.update`, and only for the caller's own org.
- **Acceptance**: Field-level errors map onto the form.
- **Security**: Changing legal identity after approval triggers re-verification (REQ-ORG-006). This is covered in T-052.

#### T-052 · Implement partner verifications model and KYC workflow
- **Objective**: Create `partner_verifications` and async provider checks through the KYC port.
- **Reqs**: REQ-ONB-003, REQ-ORG-006
- **Depends on**: T-051, T-012
- **Files**: `app/modules/onboarding/verifications.py`, `app/adapters/fake/kyc.py`, worker handler
- **Steps**:
  1. Each verification type has a state machine (design §15.2).
  2. Section updates create PENDING verifications. The worker calls the provider idempotently.
  3. Manual-review path via the admin API (T-056).
  4. A legal-identity change resets the relevant verification to PENDING.
- **Tests**: State transitions. Provider down leaves the verification PENDING, never VERIFIED. The reset-on-change path.
- **Acceptance**: Verification status is visible in the onboarding GET.
- **Security**: Provider responses are stored minimised (reference ID + result).

#### T-053 · Implement onboarding evidence upload
- **Objective**: Provide presigned upload of evidence to quarantine, scanning, and linking to verifications.
- **Reqs**: REQ-ONB-011, REQ-SEC-010
- **Depends on**: T-016, T-051
- **Files**: `app/modules/onboarding/evidence.py`
- **Steps**:
  1. Presign with allowed MIME types (PDF, JPEG, PNG) and a 10 MiB limit.
  2. Attach the file to a verification once it is scanned clean.
  3. Download is restricted to the org Owner/Admin and the admin API.
- **Tests**: EICAR rejected. A download by another org returns 404.
- **Acceptance**: Evidence is shown with its scan status.
- **Security**: SSE-KMS on the evidence bucket.

#### T-054 · Implement agreement templates and acceptance
- **Objective**: Implement `partner_agreement_templates`, `partner_agreements`, and `GET/POST /partner/agreements…/accept` with step-up.
- **Reqs**: REQ-ONB-006, REQ-ONB-007
- **Depends on**: T-038, T-051
- **Files**: `app/modules/onboarding/agreements.py`, migration `0021_agreements.py`
- **Steps**:
  1. Templates are versioned and carry a document SHA-256 hash.
  2. Acceptance records the version, user, time, IP prefix and hash.
  3. Publishing a version that requires re-acceptance sets the org gating flag used by the PDP (T-045).
- **Tests**: Re-acceptance gating. Only the Owner/Admin may accept (capability). Step-up enforced.
- **Acceptance**: Approval is blocked without a current acceptance of the agreement and DPA.
- **Security**: The served document hash must match the stored hash.

#### T-055 · Implement onboarding submission and organisation state machine
- **Objective**: Implement `POST /partner/onboarding/submit` and an org state machine service shared with admin.
- **Reqs**: REQ-ONB-002, REQ-ONB-004
- **Depends on**: T-052, T-054
- **Files**: `app/modules/organisations/state_machine.py`
- **Steps**:
  1. A transition table per design §15.1. Illegal transitions return 409 `CONFLICT_STATE`.
  2. Validate mandatory sections on submit.
  3. Emit outbox events. Audit every transition.
- **Tests**: The full transition table, as a parametrised test.
- **Acceptance**: The state machine is the only way org status can change (no direct column writes, enforced by a lint rule).
- **Security**: The partner surface can trigger only `DRAFT→SUBMITTED` and `ADDITIONAL_INFO_REQUIRED→SUBMITTED`.

#### T-056 · Implement admin partner-management API
- **Objective**: Provide the `admin_partner_api` routes for review, request-info, approve, reject, activate, suspend, reinstate, terminate, verification updates and training attestation.
- **Reqs**: REQ-ONB-005, REQ-ONB-008, REQ-ONB-010, REQ-SEC-015, PRIN-07
- **Depends on**: T-055
- **Files**: `app/modules/organisations/router_admin.py`, `app/modules/onboarding/router_admin.py`, `app/authz/admin_context.py`
- **Steps**:
  1. Validate admin tokens with `aud=admin` and the admin JWKS. Admin roles are reviewer, finance and compliance.
  2. Approval checks that verifications are VERIFIED, the agreements are accepted, and the tier and commission plan are set.
  3. Activation requires the training attestation.
  4. Suspend and terminate emit events that the revocation orchestrator (T-095) consumes.
- **Tests**: A partner token is rejected on the admin API. The admin API has no routes touching shares or keys (route-inventory test).
- **Acceptance**: An org can be taken from DRAFT to ACTIVE via the API in an integration test.
- **Security**: Use the `admin_partner_app` DB role. Every action is audited with `actor_type=ADMIN`.

#### T-057 · Implement tier model and entitlement enforcement
- **Objective**: Implement versioned tiers and a server-side entitlement check helper.
- **Reqs**: REQ-TIER-001, REQ-TIER-002
- **Depends on**: T-030
- **Files**: `app/modules/tiers/{models,service}.py`, `config/tiers.v1.yaml`, migration `0022_tiers.py`
- **Steps**:
  1. Validate the entitlements JSON Schema.
  2. `tiers.require(ctx, "max_team_users", current+1)` raises 403 `TIER_LIMIT_REACHED`.
- **Tests**: Limits enforced in user invite (T-060) and referral issuance (T-115).
- **Acceptance**: Tiers are editable via admin CRUD, as versioned records.
- **Security**: Entitlements are never read from the client.

#### T-058 · Implement payout bank account with field encryption
- **Objective**: Implement `PUT /partner/organisation/bank-account` with step-up, KMS encryption and masking.
- **Reqs**: REQ-ORG-004
- **Depends on**: T-038, T-015, T-052
- **Files**: `app/modules/organisations/bank.py`, migration `0023_bank_accounts.py`
- **Steps**:
  1. Encrypt the account number. Validate the IFSC format. Store `last4`.
  2. Create a `BANK_ACCOUNT` verification (penny-drop via the KYC port).
  3. Notify the Owner on change.
- **Tests**: Masked output only. Step-up enforced. Restricted to `org.bank.manage`.
- **Acceptance**: The full account number is never returned by any API.
- **Security**: Decryption happens only in the payout worker (P2).

#### T-059 · Implement organisation profile, branch and team APIs
- **Objective**: Implement GET/PATCH organisation and CRUD for branches, teams and members.
- **Reqs**: REQ-ORG-001, REQ-ORG-007
- **Depends on**: T-045, T-047
- **Files**: `app/modules/organisations/router_partner.py`
- **Steps**:
  1. If-Match on PATCH.
  2. Archiving a branch is blocked while families are assigned to it.
  3. Changes to team membership bump `authz_version`.
- **Tests**: Matrix specs. Concurrency 409.
- **Acceptance**: Matches the OpenAPI spec.
- **Security**: Legal-identity fields require step-up (via the capability flag).

#### T-060 · Implement team invitations and role assignment without escalation
- **Objective**: Implement `GET /partner/team`, `POST /team/invitations`, `PATCH /team/{id}`, `PUT /team/{id}/roles` and `GET /partner/roles`.
- **Reqs**: REQ-RBAC-004, REQ-RBAC-005, REQ-RBAC-007, REQ-TIER-002
- **Depends on**: T-041, T-045, T-057
- **Files**: `app/modules/team/{router_partner,service}.py`
- **Steps**:
  1. The invitation is idempotent and checks the tier limit.
  2. Role assignment validates that the assigner's capabilities and scope form a superset of what is granted, and that at least one Owner remains.
  3. Bump `authz_version` and audit.
- **Tests**: An escalation attempt returns 403. Removing the last Owner returns 409. Matrix specs.
- **Acceptance**: Role changes are effective on the next request (REQ-RBAC-008).
- **Security**: Role assignment requires step-up.

#### T-061 · Build partner onboarding wizard
- **Objective**: Build the multi-step wizard UI: application, sections, evidence, agreement, submit and status tracking.
- **Reqs**: REQ-ONB-001, REQ-ONB-004, REQ-ONB-005, REQ-UX-006
- **Depends on**: T-042, T-051, T-053, T-054, T-055
- **Files**: `frontend/lib/features/onboarding/*`
- **Steps**:
  1. Build the stepper with save-as-draft.
  2. Validate on the client, then map server errors to fields.
  3. Show the reviewer's questions when status is `ADDITIONAL_INFO_REQUIRED`.
  4. Use a document viewer for the agreement.
- **Tests**: Widget tests for each step. An E2E test from application through to submission.
- **Acceptance**: Works at 1280 px and 768 px.
- **Security**: Only the evidence upload uses presigned URLs.

#### T-062 · Build organisation, team, roles and branches screens
- **Objective**: Build the Organisation section UI.
- **Reqs**: REQ-ORG-007, REQ-RBAC-*, REQ-UX-004
- **Depends on**: T-059, T-060, T-021
- **Files**: `frontend/lib/features/{organisation,team}/*`
- **Steps**:
  1. Team table: roles, scopes, MFA and key status.
  2. Invite dialog. Role editor, with step-up.
  3. Branch and team management.
- **Tests**: Widget and golden tests.
- **Acceptance**: Empty, error and denied states are present.
- **Security**: Role options are limited to those the server reports as assignable.

#### T-065 · Implement partner user key schema and registration API
- **Objective**: Create `partner_user_keys` and `partner_devices`, plus the challenge, register and list endpoints (first device, cross-sign, admin attestation).
- **Reqs**: REQ-KEY-002, REQ-KEY-003, REQ-KEY-004, REQ-KEY-006, REQ-KEY-007
- **Depends on**: T-038, T-045
- **Files**: `app/modules/keys/{models,router_partner,service,crypto_verify}.py`, migration `0030_keys.py`
- **Steps**:
  1. Implement the schemas per design §8.3, rejecting private-looking fields.
  2. Verify the proof-of-possession signature over JCS (Ed25519 / ECDSA P-256 via `cryptography`).
  3. Verify the endorsement signature, compute the fingerprint, and validate the suite allow-list.
  4. Implement the attest endpoint under `/partner/team/{user_id}/keys/{key_id}/attest`.
  5. Audit, and send email notifications to the user and Owner.
- **Tests**: PoP-forgery rejected. A payload containing a private key is rejected (422). FIRST_DEVICE is refused when an active key exists. A cross-signature by a revoked key is rejected.
- **Acceptance**: The key directory is queryable by the customer API (T-090).
- **Security**: No private key material is ever accepted. Fuzz tests run on the JWK `d` field and PEM private headers.

#### T-066 · Build client crypto foundation
- **Objective**: Build WebCrypto and HPKE interop, an IndexedDB key store, and a crypto worker, and validate them with RFC 9180 test vectors.
- **Reqs**: REQ-KEY-001, REQ-ZK-007, REQ-ZK-008, REQ-TEST-003
- **Depends on**: T-019
- **Files**: `frontend/js/{package.json,rollup.config.mjs,src/tj-hpke.ts,src/tj-crypto-worker.ts}`, `frontend/web/js/*`, `frontend/lib/core/crypto/{tj_crypto,hpke_interop,key_store_indexeddb,plaintext_vault,worker_bridge}.dart`, `backend/tests/crypto/vectors/*.json`
- **Steps**:
  1. Build reproducibly with pinned `@hpke/core` and `@hpke/dhkem-x25519`. Commit the hash and reference it with SRI.
  2. `generateDeviceKeys()` creates non-extractable keys stored in IndexedDB.
  3. `open(wrapped)`, `decryptContent(...)` (AAD), and manifest signature verification.
  4. Feature-detect X25519/Ed25519 and fall back to the P-256 suite.
  5. Implement `PlaintextVault` purge hooks.
- **Tests**: Run the RFC 9180 vectors in a headless browser (Playwright). Cross-implementation vectors from pyhpke. AAD tamper fails. A wrong recipient fails. `extractable=false` is asserted.
- **Acceptance**: Decrypting a 20 MB document in the worker keeps the UI responsive (no frame over 100 ms).
- **Security**: The bundle and worker are self-hosted, with no `eval`. The vendored bundle needs code-owner review.

#### T-067 · Build key revocation, listing and device key setup screens
- **Objective**: Implement the `POST /partner/keys/{id}/revoke` API and the frontend flows: first-device setup, cross-sign from an existing device, a pending-attestation view, and fingerprint display.
- **Reqs**: REQ-KEY-005, REQ-KEY-007
- **Depends on**: T-065, T-066, T-042
- **Files**: `app/modules/keys/router_partner.py`, `frontend/lib/features/settings/devices/*`, `components/tj_fingerprint.dart`
- **Steps**:
  1. Revocation sets the status and `revoked_at`, emits `partner.key.revoked`, and requires step-up.
  2. After the first login, the UI checks for a local key and runs setup.
  3. Cross-sign via a QR or short code shown on the old device: the old device signs the new key's public keys.
- **Tests**: A revoked key cannot fetch wrapped keys (asserted later in T-094). Widget tests for setup.
- **Acceptance**: A user can hold two devices with endorsement chains.
- **Security**: The cross-sign handshake is mediated by the server with a short-lived pairing code, and the server sees public keys only.

### M3 — Families and readiness

#### T-070 · Create family link and assignment schema
- **Objective**: Create `partner_family_links`, `partner_family_assignments` and `partner_family_snapshots`.
- **Reqs**: REQ-LINK-001, REQ-LINK-005, REQ-LINK-006
- **Depends on**: T-030, T-047
- **Files**: `app/modules/families/models.py`, migration `0040_family_links.py`
- **Steps**:
  1. Columns and indexes per design §12.5, including a partial unique index on (org, family) for non-ended links.
  2. Encrypt invitation contacts (C3).
  3. Add RLS.
  4. Implement the link state machine (design §15.3).
- **Tests**: Repository tests, transition tests, RLS coverage.
- **Acceptance**: Indexes support the visibility query in T-046.
- **Security**: A family linked to several orgs gets a separate row per org. No cross-org joins are exposed.

#### T-071 · Implement family invitation API and customer link acceptance API
- **Objective**: Implement `POST/GET /partner/families/invitations` on the partner side, and `/app/partner-links*` on the customer surface.
- **Reqs**: REQ-LINK-001 – REQ-LINK-004, REQ-AUTH-023
- **Depends on**: T-070, T-015, T-012
- **Files**: `app/modules/families/{router_partner,router_customer,service}.py`, `app/authz/customer_context.py`, `app/entrypoints/customer_partner_api.py`
- **Steps**:
  1. The invitation is idempotent and rate-limited, and notifies through the core port.
  2. Customer context: validate the core-issued token (`aud=customer`) and set the RLS `app.family_id`.
  3. Accept, with `summary_scope`, and record the approval reference. Decline, pause and end are also supported.
  4. Emit link events.
- **Tests**: A customer from another family gets 404. A partner token on the customer API is rejected. Ending a link triggers revocation (after T-095).
- **Acceptance**: A pending link shows the partner only the invitation fields.
- **Security**: Customer-surface routes have their own MatrixSpecs (customer variants).

#### T-072 · Implement family snapshot projection consumers
- **Objective**: Maintain `partner_family_snapshots` from core and partner events.
- **Reqs**: REQ-FAM-001, REQ-PERF-002, REQ-SCAL-004
- **Depends on**: T-012, T-070, T-015
- **Files**: `app/modules/families/projections.py`
- **Steps**:
  1. Consumers handle `core.family.*`, `core.readiness.updated`, and `partner.link/request/task/grant.*`.
  2. Upserts are version-guarded.
  3. Add a full-rebuild command for recovery.
- **Tests**: Idempotency, out-of-order handling, and rebuild equality.
- **Acceptance**: Projection lag p95 is under 5 s in staging.
- **Security**: Store only safe-summary fields. Fields outside the summary scope are stored as null.

#### T-073 · Implement family list API with filters and pagination
- **Objective**: Implement `GET /partner/families` with columns, filters, sorting and keyset pagination.
- **Reqs**: REQ-FAM-001, REQ-FAM-002, REQ-FAM-003, REQ-FAM-007, REQ-PERF-002, REQ-PERF-005
- **Depends on**: T-046, T-072, T-009
- **Files**: `app/modules/families/{router_partner,repository}.py`
- **Steps**:
  1. Visibility semi-join, then the filters.
  2. Search uses a trigram index on display name and contact name only.
  3. Apply summary-scope redaction (`redacted[]`).
- **Tests**: Filter tests. N+1 guard (`assert_max_queries(3)`). Matrix spec. A perf test on 100k links shows p95 under 250 ms.
- **Acceptance**: Matches the design §13.4 schema.
- **Security**: Filters cannot widen visibility (asserted by test).

#### T-074 · Implement family safe summary API
- **Objective**: Implement `GET /partner/families/{id}`, which returns only the safe summary.
- **Reqs**: REQ-FAM-004, REQ-FAM-005, REQ-LINK-003
- **Depends on**: T-073
- **Files**: `app/modules/families/summary.py`
- **Steps**:
  1. Compose from the snapshot, the link and the active-grant count.
  2. Filter by summary scope.
  3. Use an allow-list output schema.
- **Tests**: A schema test asserts that no vault-like fields exist in the response model. Redaction per scope. Matrix spec.
- **Acceptance**: A pending link returns 404 on the summary. Only the invitations endpoint shows it.
- **Security**: The output model is an explicit allow-list (`extra=forbid` on the response).

#### T-075 · Implement family assignment API
- **Objective**: Implement `PUT /partner/families/{id}/assignment` (branch, team, advisor).
- **Reqs**: REQ-LINK-005
- **Depends on**: T-074
- **Files**: `app/modules/families/assignments.py`
- **Steps**:
  1. Validate that the target user is active, belongs to the same org, and has a role able to see families.
  2. End the previous assignment, then insert the new one.
  3. Bump `authz_version` for affected users. Audit and notify the new assignee.
- **Tests**: Matrix spec. The visibility change is effective immediately.
- **Acceptance**: Assignment history is retained.
- **Security**: An RM can assign only within their own branch or team scope.

#### T-076 · Implement readiness API and readiness history
- **Objective**: Implement `GET /partner/readiness/{family_id}` from core safe metadata, with history.
- **Reqs**: REQ-RDY-001, REQ-RDY-002, REQ-RDY-003, REQ-RDY-005, REQ-RDY-006
- **Depends on**: T-074, T-015
- **Files**: `app/modules/readiness/{router_partner,service,consumer}.py`, migration `0041_readiness_history.py`
- **Steps**:
  1. Read through the core port, with a Redis cache keyed by `computed_at`.
  2. Missing items are item codes and labels only.
  3. A `NOT_SHARED` response when readiness is excluded from the scope.
  4. A history consumer.
- **Tests**: Schema allow-list (no values). Redis down falls back to the port. Port down returns 503.
- **Acceptance**: The response matches design §13.4.
- **Security**: Item labels come from the category schema, never from customer input.

#### T-077 · Implement checklist templates and instantiation
- **Objective**: Implement `partner_onboarding_templates` (versioned) and instantiate a checklist on link activation.
- **Reqs**: REQ-CHK-001, REQ-CHK-002, REQ-CHK-003
- **Depends on**: T-071, T-012
- **Files**: `app/modules/checklists/{models,service,consumer}.py`, `config/checklist-templates/default.v1.json`, migration `0042_checklists.py`
- **Steps**:
  1. Validate templates with a JSON Schema.
  2. The `partner.link.activated` consumer creates the instance, pinned to a template version.
  3. SYSTEM_SIGNAL items are completed from core events only.
- **Tests**: Instantiation idempotency. Partner-side completion of SYSTEM_SIGNAL items is rejected.
- **Acceptance**: The default template contains the 10 items from the brief §12.
- **Security**: No API allows a partner to mark SYSTEM_SIGNAL items complete (REQ-CHK-005).

#### T-078 · Implement checklist item actions
- **Objective**: Implement the GET checklist, PATCH item (assign, review), remind and comments endpoints.
- **Reqs**: REQ-CHK-004, REQ-CHK-005
- **Depends on**: T-077, T-015 (customer reminders go through the core port)
- **Files**: `app/modules/checklists/router_partner.py`
- **Steps**:
  1. Assign to a partner user.
  2. Mark REVIEWED only once the item is DONE.
  3. Remind is rate-limited to 1 per 24 h per item and sends a customer notification via the core port.
  4. Comments are plain text, 2000 characters maximum.
- **Tests**: Matrix spec. The reminder rate limit. A transition guard.
- **Acceptance**: Every action is audited.
- **Security**: Reminder content comes from templates, not arbitrary partner text.

#### T-079 · Implement family activity feed API
- **Objective**: Implement `GET /partner/families/{id}/activity`, an org-scoped feed built from audit events.
- **Reqs**: REQ-FAM-006, REQ-AUD-001
- **Depends on**: T-013, T-074
- **Files**: `app/modules/families/activity.py`
- **Steps**:
  1. Query audit by (org, family) using the partition index, with keyset pagination.
  2. Map event types to human-readable labels.
- **Tests**: Another org's events for the same family are never returned.
- **Acceptance**: p95 under 250 ms on 1M audit rows.
- **Security**: Only allow-listed event types are shown to non-auditor roles.

#### T-080 · Build families list screen
- **Objective**: Build the families table with filters, search, saved filter presets (stored in `localStorage` UI preferences) and an empty state.
- **Reqs**: REQ-FAM-001, REQ-FAM-002, REQ-UX-004, REQ-UX-005
- **Depends on**: T-021, T-073
- **Files**: `frontend/lib/features/families/*`
- **Steps**:
  1. Build the columns per REQ-FAM-001, the filter drawer, and the `permission_status` chip.
  2. Show a redaction indicator for fields outside the summary scope.
- **Tests**: Widget, golden and E2E tests (filter and paginate).
- **Acceptance**: The empty state includes an "Invite a family" CTA.
- **Security**: Presets store filter values only, with no family data.

#### T-081 · Build family detail screen (Overview, Readiness, Checklist, Activity)
- **Objective**: Build the family detail shell with the P1 tabs. The Requests, Documents, Tasks and Permissions tabs are wired in T-100, T-102, T-111 and T-103.
- **Reqs**: REQ-FAM-004, REQ-FAM-006, REQ-RDY-001, REQ-RDY-004, REQ-CHK-004
- **Depends on**: T-074, T-076, T-078, T-079, T-080
- **Files**: `frontend/lib/features/{family_detail,readiness,checklist}/*`
- **Steps**:
  1. The Overview tab shows the safe summary.
  2. The Readiness tab shows dimension tiles and a category list with missing items, multi-select and a "Request missing information" action (routes to T-100).
  3. The Checklist tab supports assign, comment, remind and mark reviewed.
- **Tests**: Widget, golden and E2E tests.
- **Acceptance**: Tabs not delivered in P1 are hidden.
- **Security**: No vault data is shown on these tabs.

### M4 — Requests, consent, grants, zero-knowledge sharing

#### T-085 · Integrate purpose taxonomy and category schemas
- **Objective**: Create `partner_purposes` (versioned) and integrate the category schemas from the core port.
- **Reqs**: REQ-PRIV-004, REQ-IREQ-007, REQ-GRANT-003
- **Depends on**: T-015, T-030
- **Files**: `app/modules/privacy/purposes.py`, `config/purposes.v1.yaml`, migration `0050_purposes.py`
- **Steps**:
  1. Seed the purposes from design §9.3.
  2. Provide validation helpers: `purpose_allowed(org.partner_type)`, `max_duration`, and `field_code_exists(schema_version, code)`.
- **Tests**: Unit tests for the helpers.
- **Acceptance**: The admin CRUD creates a new version, never an in-place edit.
- **Security**: —

#### T-086 · Implement information request schema and create/list/get API
- **Objective**: Create `partner_information_requests`, `partner_request_items` and `partner_request_comments`, and implement POST, GET (list) and GET by ID for `/partner/requests`.
- **Reqs**: REQ-IREQ-001, REQ-IREQ-007, REQ-IREQ-008, REQ-IREQ-009, REQ-PRIV-009
- **Depends on**: T-085, T-046, T-010
- **Files**: `app/modules/requests/{models,schemas,repository,router_partner,service}.py`, migration `0051_requests.py`
- **Steps**:
  1. Validate codes, due date, purpose, the open-request cap and text limits.
  2. The `request_no` sequence is per org.
  3. Status starts at DRAFT. Responses carry an ETag.
- **Tests**: Validation cases. Matrix spec. Idempotency replay. N+1 guard on the list.
- **Acceptance**: The schema matches design §13.4.
- **Security**: Text is stored as plain text, and the client renders it escaped.

#### T-087 · Implement request lifecycle state machine
- **Objective**: Implement send, cancel, PATCH (If-Match), review and close, plus the customer-side viewed and respond endpoints.
- **Reqs**: REQ-IREQ-002, REQ-IREQ-003, REQ-IREQ-005, REQ-IREQ-006
- **Depends on**: T-086, T-089
- **Files**: `app/modules/requests/state_machine.py`, `router_customer.py`
- **Steps**:
  1. Implement the transition table from design §15.4.
  2. Send creates the linked consent request via the consents service, in the same transaction.
  3. Review applies per-item decisions.
  4. Emit an event on every transition.
- **Tests**: Parametrised over all transitions. A version conflict returns 409.
- **Acceptance**: Every transition is audited.
- **Security**: Customer endpoints check that the request's family matches the token's family.

#### T-088 · Implement document request API
- **Objective**: Implement `GET/POST /partner/documents/requests` with `partner_document_requests` item details.
- **Reqs**: REQ-DREQ-001, REQ-DREQ-005, REQ-DREQ-006
- **Depends on**: T-086, T-087
- **Files**: `app/modules/requests/documents.py`
- **Steps**:
  1. Force `kind=DOCUMENT`.
  2. Validate document type codes, the period, and the accepted formats.
  3. Close the request when every item is ACCEPTED or WAIVED.
- **Tests**: Validation. Close rules. Closing does not revoke grants unless their duration is tied to the request.
- **Acceptance**: The document request list filters work.
- **Security**: —

#### T-089 · Implement consent request model and partner API
- **Objective**: Create `partner_consent_requests`, items and recipients, and implement `POST /partner/permissions/request`, list, get and cancel.
- **Reqs**: REQ-CONS-001, REQ-CONS-002, REQ-CONS-003, REQ-CONS-008, REQ-PRIV-004, REQ-PRIV-009
- **Depends on**: T-085, T-065, T-046
- **Files**: `app/modules/consents/{models,schemas,router_partner,service}.py`, migration `0052_consents.py`
- **Steps**:
  1. Validate that recipients hold `grant.use` and have at least one ACTIVE key.
  2. Check purpose and duration limits. Check that `UNTIL_CASE_COMPLETION` is unavailable in P1 (REQ-GRANT-009).
  3. Return minimisation warnings for CATEGORY or FAMILY scope.
  4. Apply the per-user, per-family rate limit.
  5. Set the unanswered expiry to 14 days.
- **Tests**: Validation matrix. Rate limit. Matrix spec.
- **Acceptance**: A notification goes to the family through the core port.
- **Security**: Scope references (asset/document refs) are opaque and must belong to the family. Validate via the core port when possible; otherwise CAPI rejects them at decision time.

#### T-090 · Implement customer consent API (list and detail with recipient keys)
- **Objective**: Implement `GET /app/partner-consent-requests[/{id}]`, including recipient keys, endorsements and fingerprints.
- **Reqs**: REQ-CONS-009, REQ-KEY-007, design §8.10
- **Depends on**: T-089, T-071
- **Files**: `app/modules/consents/router_customer.py`
- **Steps**:
  1. Return the org identity, verification badge, purpose, items and duration, and the recipients with their ACTIVE keys and endorsement chains.
- **Tests**: Another family gets 404. Revoked keys are excluded.
- **Acceptance**: The contract matches design §13.5.
- **Security**: The response includes the full endorsement chain so the client can verify it.

#### T-091 · Implement share preparation and atomic consent decision commit
- **Objective**: Implement `POST /app/partner-shares/prepare` and `POST /app/partner-consent-requests/{id}/decision`. The decision atomically creates grants, envelopes, wrapped keys and history, and updates the request status.
- **Reqs**: REQ-CONS-004, REQ-CONS-005, REQ-CONS-006, REQ-CONS-007, REQ-GRANT-001, REQ-GRANT-002, REQ-GRANT-006, REQ-GRANT-007, REQ-GRANT-012, REQ-ZK-001, REQ-ZK-003, REQ-ZK-004, REQ-DREQ-002, REQ-DREQ-004
- **Depends on**: T-090, T-016
- **Files**: `app/modules/shares/{models,service}.py`, `app/modules/grants/{models,service}.py`, `app/modules/consents/decision.py`, migration `0053_grants_shares.py`
- **Steps**:
  1. Prepare issues share IDs and size-pinned PUT URLs.
  2. Decision validation: an approver role; recent re-auth; approved items are a subset of those requested; `approved_expires_at ≤ requested_expires_at`; every wrapped key targets an ACTIVE key of an approved recipient; `hpke_info` binding fields match; the suite is known; the S3 object exists via HEAD with the declared length.
  3. In one transaction, create the grants, events, envelopes, `share_grants` and wrapped keys, update the request status, and write the audit and outbox entries.
  4. A deny decision records the outcome and notifies the partner.
- **Tests**: Partial approval yields only the approved grants. Lengthening the duration is rejected. A wrapped key for a non-recipient is rejected. A missing S3 object is rejected. The transaction is all or nothing (fault injection mid-transaction). Integrity binding is checked.
- **Acceptance**: Satisfies REQ-GRANT-006 (attribute subset only) end to end with the T-099 reference client.
- **Security**: The server never receives a DEK or any plaintext. A payload scanner test asserts this (T-099).

#### T-092 · Implement data-grant coverage evaluation in the PDP
- **Objective**: Implement `grants.evaluate(ctx, target, types)` per design §9.1 and §9.4, wired into `PDP.check(data=…)`.
- **Reqs**: REQ-AUTHZ-001, REQ-GRANT-004, REQ-GRANT-005, REQ-GRANT-013, REQ-RBAC-006
- **Depends on**: T-091, T-045
- **Files**: `app/modules/grants/evaluate.py`, `app/authz/pdp.py`
- **Steps**:
  1. The authoritative query uses `now()` and is never cached.
  2. The coverage predicates are built per scope level.
  3. The recipient binding is enforced.
- **Tests**: Hypothesis-generated scope trees: coverage is correct, and a grant never covers a sibling or parent. Expiry at boundary ± 1 s. Revoked. Another user in the same org is denied.
- **Acceptance**: p95 under 10 ms on 500k grants.
- **Security**: Any evaluation error is a deny.

#### T-093 · Implement permission expiry evaluation, sweep and warnings
- **Objective**: Run the scheduler sweep for display status and wrapped-key expiry, and send 72 h and 24 h warnings.
- **Reqs**: REQ-GRANT-004, REQ-GRANT-005, REQ-GRANT-010, REQ-REV-002
- **Depends on**: T-092, T-014, T-106
- **Files**: `app/modules/grants/jobs.py`
- **Steps**:
  1. Every minute, a batched update marks newly EXPIRED grants and their wrapped keys, and emits `grant.expired`.
  2. Warning events are de-duplicated through `partner_permission_events`.
- **Tests**: Access is denied after expiry even if the sweep has not run (the job is disabled in the test). Warnings are sent once.
- **Acceptance**: The dashboard "Expiring Permissions" count matches.
- **Security**: The sweep is a display convenience. Correctness never depends on it.

#### T-094 · Implement share retrieval and key material APIs
- **Objective**: Implement `GET /partner/shares/{id}`, `GET /partner/shares/{id}/key?key_id=`, `GET /partner/documents/shared`, and `POST /partner/shares/{id}/events`.
- **Reqs**: REQ-ZK-002, REQ-ZK-005, REQ-ZK-006, REQ-ZK-009, REQ-ZK-011, REQ-AUD-001, design §17.1
- **Depends on**: T-092, T-065, T-016
- **Files**: `app/modules/shares/router_partner.py`
- **Steps**:
  1. Metadata: PDP check (grant active, recipient), audit `share.metadata_read` in the same transaction, then a presigned 60 s GET or inline ciphertext.
  2. Key: check that the key is ACTIVE, owned by the caller and bound to the session device (`key.device_id == session.device_id`), that the wrapped key is ACTIVE and the grant active, and that the structural bindings hold (design §8.6). Commit the audit before responding.
  3. Return 403 `PERMISSION_*` only to the grant recipient, and 404 to everyone else.
- **Tests**: The full matrix: expired, revoked, other user, other org, revoked key, a key from another device of the same user, binding mismatch (alert metric incremented), audit failure returning 503 with no material.
- **Acceptance**: p95 under 250 ms.
- **Security**: Responses use `Cache-Control: no-store`. The presigned URL is scoped to a single object.

#### T-095 · Implement customer revocation and revocation orchestrator
- **Objective**: Implement `POST /app/partner-permissions/{id}/revoke`, `GET /app/partner-permissions`, and a consumer that revokes on link end, org termination and user offboarding, and flags orphaned work.
- **Reqs**: REQ-PRIV-002, REQ-REV-001, REQ-REV-002, REQ-REV-003, REQ-REV-005, REQ-REV-006, REQ-REV-007, REQ-LINK-004
- **Depends on**: T-094, T-012
- **Files**: `app/modules/grants/revocation.py`, `router_customer.py`, `app/modules/families/orphans.py`
- **Steps**:
  1. Revoke in one transaction: grant, wrapped keys, history, audit and outbox.
  2. The orchestrator consumes `partner.link.ended`, `partner.org.terminated` and `partner.user.offboarded`.
  3. Org suspension is not a revocation: the PDP denies while the org is suspended (design §15.5).
  4. Open requests and tasks without an authorised owner are flagged, and admins are notified.
  5. A lifecycle job deletes projection ciphertext after 24 h.
- **Tests**: Key retrieval fails immediately after the revoke commits. Link end revokes all of the org's grants for that family. Suspended-org access is denied, and reinstatement restores it.
- **Acceptance**: The `access.revoked` event is published (consumed by SSE in T-107).
- **Security**: Revocation is idempotent and audit is retained.

#### T-096 · Implement re-wrap queue for new devices
- **Objective**: Create `partner_rewrap_requests` with the customer endpoints to list and complete, and a partner "pending delivery" state.
- **Reqs**: REQ-KEY-004, design §8.8
- **Depends on**: T-095, T-067
- **Files**: `app/modules/shares/rewrap.py`, `router_customer.py`, migration `0054_rewrap.py`
- **Steps**:
  1. On `partner.key.registered` with a cross-sign endorsement, enqueue requests for active grants wrapped to the endorsing key.
  2. Admin-attested keys are marked `REQUIRES_REAPPROVAL`.
  3. Completion validates the new wrapped keys exactly as in T-091.
- **Tests**: The chain is required. Revoked grants are skipped. Duplicates are prevented.
- **Acceptance**: The partner UI shows "Pending delivery to this device" until the re-wrap completes.
- **Security**: The customer client verifies the chain, and the server re-verifies the structure.

#### T-097 · Implement customer request respond API
- **Objective**: Implement `GET /app/partner-requests[/{id}]`, `POST /viewed` and `POST /respond`, linking items to share IDs.
- **Reqs**: REQ-IREQ-004, REQ-DREQ-003
- **Depends on**: T-087, T-091
- **Files**: `app/modules/requests/router_customer.py`, `partner_request_responses` model
- **Steps**:
  1. Respond validates that each share belongs to the same family and was created under the request's consent.
  2. Update item and request statuses, and notify the partner.
- **Tests**: Responding with another family's share returns 404. Partial completion is reported correctly.
- **Acceptance**: The partner sees the responses with share links.
- **Security**: —

#### T-098 · Implement partner permissions register and relinquish API
- **Objective**: Implement `GET /partner/permissions[/{id}]`, `POST /partner/permissions/{id}/relinquish`, and `GET /partner/permissions/requests`.
- **Reqs**: REQ-GRANT-011, REQ-GRANT-012
- **Depends on**: T-092
- **Files**: `app/modules/grants/router_partner.py`
- **Steps**:
  1. Users with `grant.read` see the org-wide register. Others see only their own grants (`grant.use`).
  2. Filters per the requirement. Time remaining is computed.
  3. Relinquish acts as a partner-initiated revoke.
- **Tests**: Matrix spec. An Auditor sees metadata only and gets no share access.
- **Acceptance**: Matches the design §13.4 item schema.
- **Security**: No wrapped keys appear in register responses.

#### T-099 · Build ZK reference customer client and cross-implementation crypto tests
- **Objective**: Build a reference customer-client implementation for tests, plus no-plaintext assertions.
- **Reqs**: REQ-ZK-002, REQ-ZK-003, REQ-ZK-004, REQ-ZK-007, REQ-TEST-003, PRIN-03
- **Depends on**: T-091, T-094, T-066
- **Files**: `backend/tests/crypto/reference_customer.py` (pyhpke + cryptography), `tests/crypto/test_envelopes.py`, `tests/security/test_no_plaintext.py`, `e2e/tests/zk-roundtrip.spec.ts`
- **Steps**:
  1. The reference client builds projections, encrypts, wraps, signs manifests and calls CAPI.
  2. A plaintext canary: seed unique marker strings into the vault values, then scan every API request body, DB table dump, log line, event payload and S3 object for the markers. All must be absent (ciphertext only).
  3. Browser E2E: the reference customer shares, the Flutter partner client decrypts and displays the content.
- **Tests**: As described, plus a test that a substituted recipient key is detected by the reference client (TOFU and chain).
- **Acceptance**: The canary test is a release gate.
- **Security**: This task is the executable proof of PRIN-03.

#### T-100 · Build request composer, list, detail and review screens
- **Objective**: Build the request composer (prefilled from readiness), list, detail, item review and comments screens.
- **Reqs**: REQ-IREQ-001, REQ-IREQ-005, REQ-RDY-004, REQ-DREQ-001, REQ-UX-006
- **Depends on**: T-081, T-086, T-087, T-088
- **Files**: `frontend/lib/features/requests/*`, `features/documents/requests/*`
- **Steps**:
  1. Composer: category, items (field and document pickers from the schema), purpose, due date, priority, message, and the consent options.
  2. Detail: a timeline and per-item status; review actions.
- **Tests**: Widget and golden tests. An E2E test from readiness through a sent request.
- **Acceptance**: Server validation errors map to fields.
- **Security**: Free text is rendered as plain text.

#### T-101 · Build consent request composer with minimisation warnings
- **Objective**: Build the UI for creating a permission request with a scope picker, purpose, duration and recipients.
- **Reqs**: REQ-CONS-001, REQ-PRIV-009, REQ-UX-008
- **Depends on**: T-089, T-100
- **Files**: `frontend/lib/features/permissions/request/*`, `components/tj_scope_label.dart`
- **Steps**:
  1. The scope picker defaults to attribute and document level.
  2. Show a warning banner for broad scope.
  3. The duration picker is capped by the purpose maximum.
  4. Recipients without an active key are disabled, with an explanation.
- **Tests**: Widget tests for the cap and the warnings.
- **Acceptance**: A plain-language summary is shown before sending.
- **Security**: The client-side caps mirror the server. The server is authoritative.

#### T-102 · Build secure share viewer
- **Objective**: Build the viewer that fetches the manifest, verifies its signature, unwraps, decrypts in a worker and renders in memory, with a watermark, grant banner and purge on revocation.
- **Reqs**: REQ-ZK-007, REQ-ZK-008, REQ-ZK-011, REQ-ZK-012, REQ-UX-008, design §8.9
- **Depends on**: T-094, T-066, T-107
- **Files**: `frontend/lib/features/shares_viewer/*`, `components/{tj_grant_banner,tj_watermark}.dart`, `frontend/web/js/pdfjs/` (pinned), `web/viewer.html` (sandboxed)
- **Steps**:
  1. Run the pipeline from design §8.5 steps 17–21.
  2. Magic-byte check.
  3. PDF via a sandboxed iframe using a `blob:` URL.
  4. Images via canvas.
  5. Download appears only when `download_allowed` is set, and the event is reported.
  6. Purge on an `access.revoked` SSE event, on idle and on logout.
- **Tests**: E2E: view, then the customer revokes, and the viewer closes within 30 s. An integrity error is shown on a tampered manifest.
- **Acceptance**: No plaintext appears in IndexedDB, localStorage or Cache Storage (asserted in Playwright).
- **Security**: The viewer iframe is `sandbox` without `allow-scripts` for non-PDF content. pdf.js runs under the self-hosted CSP.

#### T-103 · Build permissions register screen
- **Objective**: Build Compliance › Permissions, the family Permissions tab, and Documents › Shared.
- **Reqs**: REQ-GRANT-011, REQ-UX-008
- **Depends on**: T-098, T-021
- **Files**: `frontend/lib/features/permissions/*`, `features/documents/shared/*`
- **Steps**:
  1. A table with status chips, a time-remaining column, filters and a relinquish action.
- **Tests**: Widget and golden tests.
- **Acceptance**: Expiring grants are highlighted.
- **Security**: —

### M4b — Tasks, notifications, dashboard

#### T-105 · Implement partner tasks schema and API
- **Objective**: Create `partner_tasks` and `partner_task_history`, and implement `GET/POST /partner/tasks` and `PATCH /partner/tasks/{id}` for partner-user owners.
- **Reqs**: REQ-TASK-001, REQ-TASK-002, REQ-TASK-004
- **Depends on**: T-046, T-086
- **Files**: `app/modules/tasks/*`, migration `0060_tasks.py`
- **Steps**:
  1. Implement the state machine (design §15.7).
  2. Write history on each field change.
  3. Validate links (family visible, request in the same org).
  4. If-Match on PATCH.
- **Tests**: Matrix spec. Transitions. History.
- **Acceptance**: In P1 only the `PARTNER_USER` owner type is accepted. Other types return 422 until P2.
- **Security**: The owner must be an active user in the same org.

#### T-106 · Implement notification engine (in-app and email)
- **Objective**: Implement `partner_notifications`, preferences, deliveries, consumers per event, and the email adapter.
- **Reqs**: REQ-NOTIF-001, REQ-NOTIF-002, REQ-NOTIF-003, REQ-NOTIF-004, REQ-NOTIF-005, REQ-TASK-005
- **Depends on**: T-012, T-015
- **Files**: `app/modules/notifications/*`, `templates/email/*.mjml`, migration `0061_notifications.py`
- **Steps**:
  1. Map each event to a template, using safe parameters only (the family display name at most).
  2. Security notifications cannot be disabled.
  3. Retry with backoff and track delivery status.
  4. Implement the `GET /partner/notifications` and `POST /read` APIs.
  5. Add a scheduler job for tasks due and overdue.
- **Tests**: A template-lint test fails if a template references a non-allow-listed parameter. Retry. Preferences.
- **Acceptance**: Every P1 event in REQ-NOTIF-001 has a template.
- **Security**: Email deep links carry no tokens. They require login.

#### T-107 · Implement SSE event stream with Redis fan-out
- **Objective**: Implement `GET /partner/events/stream` with notification, `access.revoked` and `session.revoked` events.
- **Reqs**: REQ-REV-003, design §14.4
- **Depends on**: T-106, T-095, T-036
- **Files**: `app/modules/notifications/sse.py`, `frontend/lib/core/events/sse_client.dart`
- **Steps**:
  1. Authenticate with a bearer token over fetch-streaming.
  2. Re-validate the session every 60 s on the open stream, and close it on revocation.
  3. Heartbeat every 25 s.
  4. If Redis is down, the client falls back to polling.
- **Tests**: The stream closes after the session is revoked. Events arrive in under 2 s.
- **Acceptance**: Supports 2,000 concurrent streams per node in the load test.
- **Security**: A stream carries only the authenticated user's own channel.

#### T-108 · Implement dashboard aggregate endpoint
- **Objective**: Implement `GET /partner/dashboard` with counters and lists per design §13.4.
- **Reqs**: REQ-DASH-001, REQ-DASH-002, REQ-DASH-003, REQ-DASH-005, REQ-DASH-006, REQ-PERF-003
- **Depends on**: T-072, T-093, T-105, T-106. The revenue and commission counters are wired once T-122 merges; until then they are omitted.
- **Files**: `app/modules/dashboard/*`
- **Steps**:
  1. Run the counter queries in parallel over the projections, within visibility.
  2. Omit widgets the user lacks capability for.
  3. Cache in Redis for 60 s, keyed with the authz versions.
  4. Lists are capped at 10.
- **Tests**: Correctness against the fixture world per role. p95 under 400 ms on the perf dataset. With Redis down, the live path is used with a timeout.
- **Acceptance**: `freshness_s` is reported.
- **Security**: Revenue widgets require `commission.read`.

#### T-109 · Implement next-best-action rules engine
- **Objective**: Build a rule-configured next-best-action list over safe metadata.
- **Reqs**: REQ-DASH-004, PRIN-09, PRIN-11
- **Depends on**: T-108
- **Files**: `app/modules/dashboard/nba.py`, `config/nba-rules.v1.json`
- **Steps**:
  1. Rules are condition (CEL over snapshot fields) → action code, with priority.
  2. Evaluate them in the projection worker, storing `next_action_code` on the snapshot.
- **Tests**: Rule evaluation. Inputs are limited to the snapshot schema (no vault fields exist to reference).
- **Acceptance**: Rules are editable through the admin API, with versioning.
- **Security**: CEL runs with cost limits.

#### T-110 · Build dashboard screen
- **Objective**: Build stat tiles, actionable lists, empty states and capability-dependent widgets.
- **Reqs**: REQ-DASH-001 – REQ-DASH-006, REQ-UX-003
- **Depends on**: T-108, T-020
- **Files**: `frontend/lib/features/dashboard/*`
- **Steps**:
  1. Use a grid of `TjStatTile`, with lists and CTAs linking to filtered views.
- **Tests**: Widget and golden tests per role fixture.
- **Acceptance**: The first meaningful paint after login is under 1.5 s with a warm API.
- **Security**: Render only the widgets returned by the server.

#### T-111 · Build tasks and notifications centre screens
- **Objective**: Build the tasks list and board, the task dialog, the family Tasks tab, and the notifications drawer.
- **Reqs**: REQ-TASK-001, REQ-NOTIF-001, REQ-NOTIF-004
- **Depends on**: T-105, T-106, T-107
- **Files**: `frontend/lib/features/{tasks,notifications,settings/notifications}/*`
- **Steps**:
  1. Optimistic status updates with rollback on 409.
  2. Notification preferences screen.
- **Tests**: Widget and E2E tests.
- **Acceptance**: The unread badge updates live via SSE.
- **Security**: —

### M5 — Growth and revenue

#### T-115 · Issue referral codes, URLs and QR codes on activation
- **Objective**: Create `partner_referral_codes`, a consumer of `partner.org.activated`, and the links and QR endpoints.
- **Reqs**: REQ-REF-001, REQ-TIER-002
- **Depends on**: T-056, T-057, T-012
- **Files**: `app/modules/referrals/{models,codes,router_partner}.py`, migration `0070_referrals.py`
- **Steps**:
  1. Codes are 8 characters of Crockford base32 from a CSPRNG, with uniqueness retry.
  2. Generate the QR as SVG and PNG server-side (segno).
  3. `POST /referrals/links` creates campaign or user codes, subject to the tier.
- **Tests**: Uniqueness. Tier gating. Matrix spec.
- **Acceptance**: An active org has a default code automatically.
- **Security**: Codes are not guessable at a useful rate thanks to rate limits on clicks.

#### T-116 · Implement click tracking endpoint, Cloudflare Worker and attribution token
- **Objective**: Implement `tijori.ai/r/{code}` → Worker → `POST /public/referrals/click`, then a signed token and cookie.
- **Reqs**: REQ-REF-002, REQ-REF-004, REQ-REF-007
- **Depends on**: T-115, T-018
- **Files**: `infra/cloudflare/workers/referral.ts`, `app/modules/referrals/clicks.py`
- **Steps**:
  1. The Worker authenticates to the API with an HMAC shared secret.
  2. Dedupe by visitor hash (a daily-rotated salt) and filter on bot score.
  3. Store the click event (partitioned).
  4. Return a signed attribution token, and redirect to the Tijori landing page, which carries the Tijori identity.
- **Tests**: Dedupe. A bot is rejected. A forged Worker call is rejected.
- **Acceptance**: Click p95 is under 100 ms at the edge.
- **Security**: No raw IPs are stored (REQ-REF-004).

#### T-117 · Implement attribution rules engine and signup attribution consumer
- **Objective**: Implement `partner_attribution_rules` (versioned), a consumer of `core.customer.signed_up`, and self-referral and fraud flags.
- **Reqs**: REQ-REF-003, REQ-REF-005, PRIN-09
- **Depends on**: T-116
- **Files**: `app/modules/referrals/{attribution,consumer}.py`, `config/attribution.v1.json`
- **Steps**:
  1. Verify the token. Apply the rule (last valid touch within 90 days). Lock the attribution and record the rule version.
  2. Self-referral check: the customer's email or phone hash matches a partner user of that org.
  3. Heuristic flags.
  4. Optionally create a REFERRAL family link in PENDING.
- **Tests**: Rule application, including the window boundary. Self-referral blocked. Determinism.
- **Acceptance**: Each attribution is explainable from the stored inputs.
- **Security**: Compare hashed identifiers only.

#### T-118 · Implement referral funnel stages and referrals API
- **Objective**: Consume `core.subscription.*` to advance stages, and implement `GET /partner/referrals`.
- **Reqs**: REQ-REF-002, REQ-REF-006
- **Depends on**: T-117
- **Files**: `app/modules/referrals/{funnel,router_partner}.py`
- **Steps**:
  1. Update the stage monotonically.
  2. Compute funnel aggregates per code and campaign.
  3. Show the family display name only if the link is ACTIVE.
- **Tests**: Stage ordering. Matrix spec. Aggregate correctness.
- **Acceptance**: Matches the design §13.4 schema.
- **Security**: No customer PII is shown to the partner beyond the link-consented summary.

#### T-119 · Implement commission plan schema, rule validation and CEL sandbox
- **Objective**: Implement `partner_commission_plans` and assignments, the JSON Schema `commission-plan.v1.json`, a CEL evaluator with cost limits, and admin CRUD.
- **Reqs**: REQ-COMM-001, PRIN-09, ADR-09
- **Depends on**: T-056
- **Files**: `app/modules/commissions/{models,plans,cel_eval}.py`, `app/core/rules/schemas/commission-plan.v1.json`, migration `0071_commissions.py`
- **Steps**:
  1. Implement every model type from design §11.2.
  2. Published plans are immutable. Changes create a new version.
  3. Assignment precedence: campaign, then org, then the tier default.
- **Tests**: Schema validation. CEL: a cost-limit breach errors, and there is no I/O or attribute access beyond the event context. Precedence.
- **Acceptance**: Admin can publish a plan and assign it.
- **Security**: CEL environment has an explicit variable allow-list.

#### T-120 · Implement commission computation consumer and ledger
- **Objective**: On qualifying events, compute and insert an immutable PENDING ledger entry.
- **Reqs**: REQ-COMM-002, REQ-COMM-003, REQ-COMM-006, REQ-ONB-009
- **Depends on**: T-118, T-119
- **Files**: `app/modules/commissions/{engine,consumer}.py`
- **Steps**:
  1. Inbox dedupe. Find the attribution. Skip orgs that are not ACTIVE.
  2. Resolve the plan version as of the event date and evaluate each line.
  3. Round half-even. Insert with the unique idempotency constraint and `inputs_hash`.
  4. Audit and emit an event.
- **Tests**: Determinism (recompute gives identical entries). Duplicate events produce no new rows. Golden tests per model type. Refund creates a reversal.
- **Acceptance**: The failure metric is wired up.
- **Security**: Amounts are integers only.

#### T-121 · Implement commission approval, holds and reversals
- **Objective**: Implement daily auto-approval after the hold period, the admin hold, release and approve endpoints, and reversal entries.
- **Reqs**: REQ-COMM-003, REQ-COMM-004
- **Depends on**: T-120, T-014
- **Files**: `app/modules/commissions/{jobs,router_admin}.py`
- **Steps**:
  1. Approve once `hold_until` has passed and the entry is not ON_HOLD.
  2. On a refund event, the consumer reverses the entry.
  3. A PAID entry gets an adjustment entry instead.
- **Tests**: State transitions (design §15.10). The notification `commission.approved`.
- **Acceptance**: Approval is audited.
- **Security**: Admin-only endpoints on the admin API.

#### T-122 · Implement commission summary and ledger API
- **Objective**: Implement `GET /partner/commissions` and `GET /partner/commissions/summary`.
- **Reqs**: REQ-COMM-005, REQ-DASH-001
- **Depends on**: T-120
- **Files**: `app/modules/commissions/router_partner.py`
- **Steps**:
  1. The summary aggregates the ledger by status.
  2. `next_payout` returns null until P2.
- **Tests**: Matrix spec (Finance, Owner, Admin and Auditor allowed; Advisor 403).
- **Acceptance**: Matches the design §13.4 schema.
- **Security**: —

#### T-123 · Build referrals, marketing assets and commissions screens
- **Objective**: Build Growth › Referrals and Marketing Assets, and Revenue › Earnings and Commissions.
- **Reqs**: REQ-REF-006, REQ-COMM-005, REQ-REF-007
- **Depends on**: T-118, T-122, T-021
- **Files**: `frontend/lib/features/{referrals,commissions}/*`
- **Steps**:
  1. A funnel visual. Copy-link and QR download.
  2. Approved collateral listing (static, admin-managed).
  3. Ledger table and summary tiles.
- **Tests**: Widget and golden tests.
- **Acceptance**: Currency formatting is en-IN.
- **Security**: —

### M6 — Offboarding, audit, privacy, hardening, GA

#### T-125 · Implement partner employee offboarding orchestration
- **Objective**: Implement `POST /partner/team/{user_id}/offboard` with reassignment validation and full revocation.
- **Reqs**: REQ-OFF-001, REQ-OFF-002, REQ-OFF-003, REQ-OFF-004, REQ-REV-005, REQ-AUTH-016
- **Depends on**: T-060, T-095, T-105, T-075
- **Files**: `app/modules/team/offboarding.py`
- **Steps**:
  1. Step-up. Validate that the reassignment covers every family, request and task assigned to the user.
  2. In one transaction: disable the user; revoke sessions, refresh tokens and keys; revoke grants where the user is the recipient; apply the reassignments; audit; emit `partner.user.offboarded`.
  3. Notify affected families and offer the replacement consent request.
- **Tests**: The leaving user's tokens fail immediately. The last Owner is blocked. Incomplete reassignment returns BLOCKED with the unresolved list. Audit history is retained.
- **Acceptance**: The UI flow lives in the team screen (extends T-062).
- **Security**: The offboarded user is retained as "former member" for display.

#### T-126 · Implement organisation termination and offboarding flow
- **Objective**: On admin termination, revoke all, end links, stop accrual after settlement, and produce a data-return attestation checklist.
- **Reqs**: REQ-OFF-005, REQ-AUTHZ-009
- **Depends on**: T-056, T-095, T-121
- **Files**: `app/modules/organisations/termination.py`
- **Steps**:
  1. The consumer revokes grants, ends links, disables users (except the Owner's audit-export access), and computes final commissions.
  2. Create the attestation checklist record.
- **Tests**: After termination, every API except logout and audit export is denied.
- **Acceptance**: The admin sees the termination report.
- **Security**: —

#### T-127 · Implement audit query, export, seal worker and WORM replication
- **Objective**: Implement `GET /partner/audit`, `POST /partner/audit/exports`, the 5-minute seal chain, nightly Parquet export to S3 Object Lock, and a seal verification job.
- **Reqs**: REQ-AUD-005, REQ-AUD-006, REQ-AUD-008
- **Depends on**: T-013, T-016, T-014
- **Files**: `app/audit/{query,seal,export}.py`, `app/audit/router_partner.py`
- **Steps**:
  1. Org-scoped search with keyset pagination.
  2. Export: step-up, an async job, a CSV or Parquet file with a presigned download valid for 15 minutes.
  3. Seal: Merkle root per window, chained to the previous seal hash, written to WORM.
  4. A verifier job recomputes the seals and raises an alert on mismatch.
- **Tests**: Tamper detection: modifying a row as superuser in a test makes the verifier fail. Export authz matrix.
- **Acceptance**: WORM objects cannot be deleted (S3 Object Lock test in staging).
- **Security**: Exports exclude `ip_enc` and are watermarked with the requester.

#### T-128 · Implement customer access log API
- **Objective**: Implement `GET /app/partner-access-log` for families.
- **Reqs**: REQ-AUD-007, REQ-PRIV-001, REQ-PRIV-003
- **Depends on**: T-127, T-071
- **Files**: `app/audit/router_customer.py`
- **Steps**:
  1. Query by family. Show the org, user name, action, scope label, purpose, grant and time.
- **Tests**: A family sees only its own events. Access by all linked orgs is included.
- **Acceptance**: The contract is documented in design §13.5.
- **Security**: Partner IP and device details are not exposed to customers.

#### T-129 · Implement retention jobs and partner-metadata DSR
- **Objective**: Implement `partner_retention_policies`, the nightly purge and anonymise jobs, and `partner_dsr_requests` with the admin workflow.
- **Reqs**: REQ-PRIV-005, REQ-PRIV-008
- **Depends on**: T-014, T-127
- **Files**: `app/modules/privacy/{retention,dsr}.py`, migration `0080_privacy.py`
- **Steps**:
  1. Implement the schedule from design §18.4.
  2. Audit partitions are dropped only after the WORM copy is verified.
  3. DSR: correction and deletion of invitation contacts and notes.
- **Tests**: Purge correctness with time travel. Purges are audited as counts only.
- **Acceptance**: Retention values are configurable per data class.
- **Security**: Purge jobs run under a dedicated role.

#### T-130 · Build audit logs, agreements and security settings screens
- **Objective**: Build Compliance › Audit Logs and Agreements, and finish Settings.
- **Reqs**: REQ-AUD-006, REQ-ONB-006/007, REQ-UX-001
- **Depends on**: T-127, T-054, T-042
- **Files**: `frontend/lib/features/{audit,compliance/agreements,settings}/*`
- **Steps**:
  1. Audit filters and the export flow with step-up.
  2. Agreement versions with an acceptance prompt.
- **Tests**: Widget and E2E tests.
- **Acceptance**: Every screen has all its states.
- **Security**: —

#### T-131 · Add security header, CSP and DAST verification to CI
- **Objective**: Run an OWASP ZAP baseline plus an authenticated scan against staging, and header tests.
- **Reqs**: REQ-SEC-001 – REQ-SEC-005, REQ-SEC-013, REQ-TEST-006
- **Depends on**: T-017, T-019, T-042
- **Files**: `.github/workflows/dast.yml`, `tests/security/test_headers.py`, `tests/security/test_mass_assignment.py`, `tests/security/test_csrf.py`, `tests/security/test_idor_fuzz.py` (schemathesis)
- **Steps**:
  1. Run the scans weekly and before each release, with a findings triage policy.
  2. Mass-assignment: inject `org_id`, `status` and `role` fields and expect 422.
  3. IDOR fuzz: swap IDs across fixture orgs and expect 404.
- **Tests**: As listed.
- **Acceptance**: Zero high or critical findings to release.
- **Security**: Use a dedicated scan account in staging.

#### T-132 · Build fail-closed fault-injection test suite
- **Objective**: Verify every row of design §20 with Toxiproxy.
- **Reqs**: PRIN-08, REQ-AUTHZ-006, REQ-AUTHZ-007, REQ-TEST-006
- **Depends on**: T-094, T-108, T-011
- **Files**: `backend/tests/faults/*`
- **Steps**:
  1. Write a scenario per dependency (PG, Redis, MQ, S3, KMS, core port) with the expected status codes.
  2. Assert that no 2xx response returns protected data during a fault.
- **Tests**: As listed.
- **Acceptance**: The suite runs in nightly CI.
- **Security**: —

#### T-133 · Run load tests and tune performance
- **Objective**: Write k6 scenarios per design §22.1, tune performance, and record the results.
- **Reqs**: REQ-PERF-001 – REQ-PERF-004, REQ-SCAL-003, REQ-TEST-005
- **Depends on**: T-108, T-094, T-073
- **Files**: `tests/load/{scenarios,data-seed}/*`, `ops/runbooks/perf-baseline.md`
- **Steps**:
  1. Seed a staging-size dataset.
  2. Run a ramp to 500 RPS with the request mix, a 30-minute soak, and a spike test.
  3. Check the p95 per endpoint class against the budgets.
- **Tests**: k6 thresholds act as pass/fail.
- **Acceptance**: All SLOs are met, with error rate under 1%.
- **Security**: Load data is synthetic only.

#### T-134 · Write Playwright E2E tests for critical journeys
- **Objective**: Cover the E2E journeys: login with MFA; onboarding to activation; invite a family and accept; readiness to request to approval to view to revoke; offboarding; referral to commission.
- **Reqs**: REQ-TEST-004
- **Depends on**: T-102, T-111, T-123, T-125
- **Files**: `e2e/tests/*.spec.ts`, `e2e/fixtures/*`
- **Steps**:
  1. Run against the compose stack with the fake core and the reference customer client.
  2. Select elements by semantics labels.
- **Tests**: As listed.
- **Acceptance**: Runs in CI on main, with a flake rate under 1%.
- **Security**: —

#### T-135 · Add observability dashboards and alerts as code
- **Objective**: Define the Grafana dashboards and alert rules from design §24.
- **Reqs**: REQ-OBS-001, REQ-OBS-004
- **Depends on**: T-006, T-017
- **Files**: `ops/grafana/*.json`, `ops/prometheus/rules/*.yaml`, `ops/runbooks/alerts/*.md`
- **Steps**:
  1. SLO burn-rate rules.
  2. Security alerts (integrity failures, audit write failures, denial spikes).
  3. A runbook link on every alert.
- **Tests**: promtool rule tests.
- **Acceptance**: Alerts route to the on-call channel in staging.
- **Security**: Dashboards contain no PII panels.

#### T-136 · Write backup and DR runbook and run a drill
- **Objective**: Configure cross-region replicas and copies, write the DR runbook, and run the first drill.
- **Reqs**: REQ-AVAIL-002
- **Depends on**: T-017, T-127
- **Files**: `infra/terraform/modules/dr/*`, `ops/runbooks/dr.md`
- **Steps**:
  1. Configure snapshot copy, replica, S3 CRR and multi-region KMS.
  2. Perform the drill: promote the replica in a DR sandbox, then verify the seal chain and the RPO/RTO measurements.
- **Tests**: The drill report.
- **Acceptance**: RPO ≤ 5 minutes and RTO ≤ 4 hours, demonstrated.
- **Security**: Restored environments keep the same access controls.

#### T-137 · Complete production readiness and go-live
- **Objective**: Apply the production environment, run the external penetration test and independent crypto review, and complete the launch checklist.
- **Reqs**: REQ-SEC-014, REQ-AVAIL-001
- **Depends on**: T-131 – T-136
- **Files**: `infra/terraform/envs/prod/*`, `docs/launch/phase1-checklist.md`
- **Steps**:
  1. Fix all findings from the penetration test and the crypto review.
  2. Plan the data migration (if any), the incident response contacts, and the support process.
- **Tests**: A re-test of the findings.
- **Acceptance**: Sign-off from Security, Engineering, Product and Compliance.
- **Security**: Use break-glass procedures with dual approval.

---

## 3. Phase 2 tasks

The template is unchanged. These entries are more compact, but each still lists every field.

#### T-200 · Implement workflow definition schema with versioning and admin CRUD
- **Objective**: Store versioned, JSON-Schema-validated workflow definitions (`partner_workflow_definitions`).
- **Reqs**: REQ-WF-001, PRIN-09 · **Depends on**: T-056 · **Files**: `app/modules/workflows/{models,schemas,router_admin}.py`, `app/core/rules/schemas/workflow.v1.json`, `config/workflows/insurance-death-claim.v1.json`
- **Steps**: (1) Write the schema: steps, depends_on, owner_role, target_offset_days, required_evidence and completion_rule. (2) Lifecycle DRAFT → PUBLISHED → RETIRED; published definitions are immutable. (3) Seed definitions for the case types in REQ-CASE-003.
- **Tests**: Schema validation; cycle detection in depends_on. · **Acceptance**: The insurance death claim definition with 6 steps (from the brief) validates. · **Security**: Admin-only authoring.

#### T-201 · Implement case schema and create/list/get/patch API
- **Objective**: Create `partner_cases`, the case number sequence, and the `/partner/cases` endpoints.
- **Reqs**: REQ-CASE-001 – REQ-CASE-004 · **Depends on**: T-200, T-046 · **Files**: `app/modules/cases/*`, migration `0100_cases.py`
- **Steps**: (1) State machine per design §15.6. (2) Links to requests, tasks and conversations via `case_id` foreign keys. (3) Creating a case grants no data access.
- **Tests**: Matrix spec; transitions; filters. · **Acceptance**: The family Cases tab API is ready. · **Security**: The assigned advisor must be able to see the family.

#### T-202 · Implement workflow runs, step execution and evidence
- **Objective**: Implement `partner_workflow_runs` and `partner_case_steps`; start, complete and block steps; evidence references.
- **Reqs**: REQ-WF-002, REQ-WF-003 · **Depends on**: T-201 · **Files**: `app/modules/workflows/{runtime,router_partner}.py`
- **Steps**: (1) Pin the definition version. (2) Validate the completion rule: required evidence must be share IDs or request IDs visible to the caller. (3) Unlock dependent steps.
- **Tests**: A definition change does not affect a running case; evidence from another family is rejected. · **Acceptance**: The insurance claim runs end to end. · **Security**: Evidence is references only, never content.

#### T-203 · Implement case SLA evaluator
- **Objective**: Run an hourly job that sets `sla_status` and emits notifications and metrics.
- **Reqs**: REQ-WF-005, REQ-OBS-001 · **Depends on**: T-202, T-014 · **Files**: `app/modules/workflows/sla.py`
- **Steps**: Derive on-track, at-risk (less than 20% of the time left) or breached from step target dates.
- **Tests**: Time-travel tests. · **Acceptance**: The `case_sla_status` metric is exported. · **Security**: —

#### T-204 · Enable UNTIL_CASE_COMPLETION grants
- **Objective**: Allow this duration and revoke grants when the case completes or is cancelled.
- **Reqs**: REQ-GRANT-003, REQ-GRANT-009 · **Depends on**: T-201, T-095 · **Files**: `app/modules/grants/case_link.py`, consents validation
- **Steps**: (1) Validate that the linked case is visible and open. (2) A consumer of `case.completed` and `case.cancelled` revokes the grants.
- **Tests**: Completion revokes the grant; the 365-day cap holds. · **Acceptance**: The PDP case-active predicate is tested. · **Security**: —

#### T-205 · Build case screens with definition-driven step rendering
- **Objective**: Build the cases list, case detail and steps view, rendered from definition data.
- **Reqs**: REQ-WF-004, REQ-CASE-001 · **Depends on**: T-202 · **Files**: `frontend/lib/features/cases/*`, custom lint `no_case_type_switch`
- **Steps**: Render generically from the step definition: label, owner, evidence pickers and SLA chip.
- **Tests**: Widget tests with two different definitions; the lint fails on a `caseType` switch. · **Acceptance**: Adding a new case type needs no frontend change. · **Security**: —

#### T-206 · Support tasks for customer, family member, coordinator and external owners
- **Objective**: Extend tasks to the remaining owner types, and add the customer task API.
- **Reqs**: REQ-TASK-002, REQ-TASK-003 · **Depends on**: T-105, T-201 · **Files**: `app/modules/tasks/{owners,router_customer}.py`
- **Steps**: (1) Customer tasks are delivered via the core port. (2) Only the assignee can complete a task. (3) External parties are named contacts with no login.
- **Tests**: A partner cannot complete a customer task (403). · **Acceptance**: Case steps can spawn tasks. · **Security**: External-party contact details are encrypted (C3).

#### T-207 · Implement conversations and messages
- **Objective**: Create conversations, participants and messages with types, encrypted at rest, plus the endpoints.
- **Reqs**: REQ-MSG-001, REQ-MSG-002, REQ-MSG-003, REQ-MSG-005, REQ-MSG-006 · **Depends on**: T-201, T-015 · **Files**: `app/modules/messaging/*`, migration `0110_messaging.py`
- **Steps**: (1) Scope by family, case or service request. (2) Check participants via the PDP. (3) Encrypt bodies with a KMS data key. (4) Edit window of 15 minutes; deletions leave tombstones. (5) `DOCUMENT_REFERENCE` carries a share ID only.
- **Tests**: Matrix spec; non-participant gets 404; edit window; reference-only. · **Acceptance**: Unread counts work. · **Security**: Resolve Q-04 (E2E encryption) before starting this task.

#### T-208 · Implement messaging read receipts, unread counts and SSE delivery
- **Objective**: Implement receipts and live delivery.
- **Reqs**: REQ-MSG-005, REQ-NOTIF-001 · **Depends on**: T-207, T-107 · **Files**: `app/modules/messaging/receipts.py`
- **Steps**: Receipts table; SSE `message.created` event.
- **Tests**: Unread count correctness. · **Acceptance**: The dashboard unread count is live. · **Security**: —

#### T-209 · Build messaging screens with sensitive-pattern guard
- **Objective**: Build the conversation UI with warnings for PAN, Aadhaar and account-number patterns.
- **Reqs**: REQ-MSG-004 · **Depends on**: T-208 · **Files**: `frontend/lib/features/messages/*`, `lib/core/guards/sensitive_patterns.dart`
- **Steps**: Thread view, composer and reference-share picker.
- **Tests**: Guard unit tests. · **Acceptance**: A warning dialog appears before sending matching text. · **Security**: The guard is advisory. Never send matched content to analytics.

#### T-210 · Implement document push prepare and commit API
- **Objective**: Implement `POST /partner/documents/push/prepare` and `POST /partner/documents/push` with client-side encryption to family keys.
- **Reqs**: REQ-PUSH-001, REQ-PUSH-002, REQ-PUSH-003, REQ-PUSH-005, REQ-PUSH-007 · **Depends on**: T-094, T-015, T-057 · **Files**: `app/modules/pushes/*`, migration `0120_pushes.py`
- **Steps**: Follow design §10.4: quota, MIME allow-list, size check, recipients from the core port, and withdraw.
- **Tests**: A push never appears in the vault without acceptance; quota; tamper. · **Acceptance**: State machine per design §15.11. · **Security**: The server never sees plaintext (extend the T-099 canary).

#### T-211 · Implement customer push accept/reject API and cleanup
- **Objective**: Implement `/app/partner-document-pushes/*` and the cleanup jobs.
- **Reqs**: REQ-PUSH-003, REQ-PUSH-004, REQ-PUSH-006 · **Depends on**: T-210 · **Files**: `app/modules/pushes/router_customer.py`, jobs
- **Steps**: Accept records the vault object reference; reject deletes within 24 h; expire at 30 days.
- **Tests**: Lifecycle with time travel. · **Acceptance**: The partner is notified of the outcome. · **Security**: —

#### T-212 · Build document push flow
- **Objective**: Build the partner UI for pushing a document.
- **Reqs**: REQ-PUSH-001, REQ-PUSH-002 · **Depends on**: T-210, T-066 · **Files**: `frontend/lib/features/documents/push/*`
- **Steps**: File pick, local encryption in the worker, target category/asset/type/period, and send.
- **Tests**: E2E with the reference customer accepting. · **Acceptance**: A progress indicator is shown for large files. · **Security**: Shows the recipient fingerprints.

#### T-213 · Implement service catalogue
- **Objective**: Implement `partner_services` CRUD and listing.
- **Reqs**: REQ-SVC-001 · **Depends on**: T-059 · **Files**: `app/modules/services/catalog.py`
- **Steps**: Offerings with cities, languages and indicative fees; an admin moderation flag.
- **Tests**: Matrix spec. · **Acceptance**: Listed to customers via the core marketplace port. · **Security**: Text is sanitised (plain text only).

#### T-214 · Implement service requests flow
- **Objective**: Implement `partner_service_requests` with the state machine (design §15.12): accept or decline.
- **Reqs**: REQ-SVC-002, REQ-SVC-003 · **Depends on**: T-213, T-201 · **Files**: `app/modules/services/requests.py`
- **Steps**: (1) The brief contains only customer-provided text. (2) Accepting creates a conversation. (3) Payment moves the request to IN_PROGRESS and creates a case.
- **Tests**: Transitions; matrix spec. · **Acceptance**: The end-to-end flow up to the quote. · **Security**: —

#### T-215 · Implement versioned quotes API
- **Objective**: Implement `partner_quotes` and line items, with create, send, revise and withdraw.
- **Reqs**: REQ-QUOTE-001, REQ-QUOTE-002 · **Depends on**: T-214 · **Files**: `app/modules/quotes/*`
- **Steps**: (1) Compute GST by rule configuration. (2) Quotes are immutable once sent, with a stored hash. (3) Revising creates a new version and supersedes the old one.
- **Tests**: Totals; immutability; supersede. · **Acceptance**: Matches the design §13.4 schema. · **Security**: Amounts are computed server-side only.

#### T-216 · Implement customer quote decisions API
- **Objective**: Implement customer accept, reject and clarify.
- **Reqs**: REQ-QUOTE-003 · **Depends on**: T-215 · **Files**: `app/modules/quotes/router_customer.py`
- **Steps**: Accept records the version hash and creates the order.
- **Tests**: Accepting a superseded or expired quote returns 409. · **Acceptance**: The partner is notified. · **Security**: Customer re-authentication on accept.

#### T-217 · Implement orders, payment gateway port and hosted checkout
- **Objective**: Implement `partner_orders` and `partner_payments`, the gateway adapter and hosted redirect.
- **Reqs**: REQ-PAY-001, REQ-PAY-002, REQ-PAY-004 · **Depends on**: T-216 · **Files**: `app/ports/payments.py`, `app/adapters/payments/<gateway>.py`, `app/modules/orders/*`, `app/modules/payments/*`
- **Steps**: Follow design §11.3, with the order ID as the gateway idempotency key.
- **Tests**: Gateway sandbox contract tests. · **Acceptance**: No card data touches Tijori (architecture review). · **Security**: Hosted redirect only.

#### T-218 · Implement payment webhooks, reconciliation and refunds
- **Objective**: Implement `POST /public/payments/webhook`, the reconciliation job and refunds.
- **Reqs**: REQ-PAY-002, REQ-PAY-003 · **Depends on**: T-217 · **Files**: `app/modules/payments/{webhook,reconcile,refunds}.py`
- **Steps**: (1) Verify the HMAC signature and timestamp. (2) Dedupe on the gateway event ID. (3) Append-only events. (4) Partial refunds.
- **Tests**: Forged webhook rejected; duplicates ignored; out-of-order handling. · **Acceptance**: The state machine matches design §15.9. · **Security**: An IP allow-list at the WAF.

#### T-219 · Build services, quotes, orders and payments screens
- **Objective**: Build the Services section UI.
- **Reqs**: REQ-SVC-*, REQ-QUOTE-*, REQ-PAY-* · **Depends on**: T-215, T-218 · **Files**: `frontend/lib/features/{services,quotes,orders}/*`
- **Steps**: Request inbox, quote builder with live totals, orders and payments list.
- **Tests**: Widget and E2E tests. · **Acceptance**: All states are present. · **Security**: —

#### T-220 · Implement payout batching with tax configuration and bank gate
- **Objective**: Implement `partner_payouts` and items, with scheduled batching, TDS configuration and the verified-bank requirement.
- **Reqs**: REQ-PAYOUT-001, REQ-PAYOUT-002 · **Depends on**: T-121, T-058 · **Files**: `app/modules/payouts/*`
- **Steps**: (1) Batch approved entries. (2) Apply tax rules from configuration (Q-06). (3) A 72-hour hold after a bank change. (4) Bank transfer via the provider port. (5) Record the UTR.
- **Tests**: Hold logic; idempotent payout. · **Acceptance**: `next_payout` is populated. · **Security**: Bank details are decrypted only in the payout worker.

#### T-221 · Implement campaigns, participation and metrics
- **Objective**: Implement campaigns, joining and per-campaign tracking.
- **Reqs**: REQ-CAMP-001, REQ-CAMP-002 · **Depends on**: T-118, T-119 · **Files**: `app/modules/campaigns/*`, frontend `features/campaigns/*`
- **Steps**: Admin creates campaigns; orgs join; campaign codes; aggregate metrics.
- **Tests**: Attribution to the campaign; campaign commission plan precedence. · **Acceptance**: The Growth › Campaigns screen. · **Security**: —

#### T-222 · Implement training modules, progress, certifications and gating
- **Objective**: Build the training module and replace the P1 attestation with certification checks.
- **Reqs**: REQ-TRN-001, REQ-TRN-002, REQ-ONB-010 · **Depends on**: T-045 · **Files**: `app/modules/training/*`, frontend `features/training/*`
- **Steps**: (1) Content references and assessments. (2) Certification with `valid_until`. (3) The PDP gates capabilities on the required certifications.
- **Tests**: Gated capability returns 403 `CERTIFICATION_REQUIRED`; expiry notifications. · **Acceptance**: Activation checks the certifications. · **Security**: —

#### T-223 · Implement support tickets and chat
- **Objective**: Implement support tickets and in-app chat.
- **Reqs**: REQ-SUP-001, REQ-SUP-002 · **Depends on**: T-016, T-107 · **Files**: `app/modules/support/*`, frontend `features/support/*`
- **Steps**: Ticket categories; scanned attachments; family referenced by ID only; chat threads.
- **Tests**: Matrix spec; attachment scanning. · **Acceptance**: Admin-side handling API. · **Security**: A vault-plaintext warning in the composer.

#### T-224 · Implement custom roles
- **Objective**: Let Owner/Admin create roles from the capability catalogue.
- **Reqs**: REQ-RBAC-003 · **Depends on**: T-060 · **Files**: `app/modules/team/custom_roles.py`, frontend roles editor
- **Steps**: (1) Owner-reserved capabilities are excluded. (2) Versioned role definitions. (3) Bump authz versions on change.
- **Tests**: Escalation prevention. · **Acceptance**: Matrix harness entries for custom-role fixtures. · **Security**: Step-up required.

#### T-225 · Implement web push and WhatsApp channels
- **Objective**: Add VAPID web push and an opt-in WhatsApp provider adapter.
- **Reqs**: REQ-NOTIF-002 · **Depends on**: T-106 · **Files**: `app/adapters/{webpush,whatsapp}.py`
- **Steps**: Opt-in records; provider templates pre-approved; safe content only.
- **Tests**: Opt-in enforcement. · **Acceptance**: Delivery tracking. · **Security**: WhatsApp is used only after opt-in (REQ-NOTIF-002).

#### T-226 · Implement grievance and incident workflows
- **Objective**: Implement grievance and breach/incident records with SLA timers.
- **Reqs**: REQ-PRIV-006, REQ-PRIV-007 · **Depends on**: T-127 · **Files**: `app/modules/privacy/{grievances,incidents}.py`
- **Steps**: (1) Families raise grievances through the customer API. (2) Admin triage. (3) Configurable deadlines (Q-05). (4) Partners file incident reports.
- **Tests**: SLA timers. · **Acceptance**: Compliance can view the reports. · **Security**: Restricted to the compliance role.

#### T-227 · Implement "include future items" grants
- **Objective**: Let a family opt in to continuous sharing for category- or asset-level grants.
- **Reqs**: REQ-GRANT-008 · **Depends on**: T-096 · **Files**: grants and shares modules; customer API flag
- **Steps**: (1) The customer client auto-wraps new items under the scope. (2) Record `ITEM_ADDED` in grant history.
- **Tests**: Items outside the scope are never added. · **Acceptance**: The partner sees new items appear. · **Security**: The flag is visible in the customer access log.

#### T-228 · Phase 2 hardening
- **Objective**: Extend the authz matrix, k6 scenarios, E2E tests, DAST and pen test to the P2 surface.
- **Reqs**: REQ-TEST-*, REQ-SEC-014 · **Depends on**: T-200 – T-227 · **Files**: tests/*
- **Steps**: Same as T-131 to T-134 for the P2 routes.
- **Tests**: As listed. · **Acceptance**: P2 GA sign-off. · **Security**: External penetration test.

---

## 4. Phase 3 backlog (epics; decompose into tasks before starting)

| Epic | Scope | Reqs | Prerequisites |
|---|---|---|---|
| E-301 | Enterprise SSO (SAML/OIDC) + SCIM provisioning | REQ-AUTH-024 | T-035, T-125 |
| E-302 | Co-branding (logo, landing page, contact, campaign URL, partner onboarding page) | REQ-BRAND-001 – 003 | T-116, T-016 |
| E-303 | White-label themes and custom domains with "Powered by Tijori" | REQ-BRAND-002, REQ-TIER-001 | E-302 |
| E-304 | Developer portal and OAuth client-credentials API | design §26 | T-045 |
| E-305 | Signed outbound webhooks | design §26 | T-012 |
| E-306 | Institutional integrations (insurers, banks) | REQ-CASE-002 | T-202 |
| E-307 | AI copilot on safe metadata only | REQ-AI-001 – 003 | T-109 |
| E-308 | Advanced reporting / warehouse | design §26 | T-072 |
| E-309 | Bulk operations (invitations, assignments) | design §26 | T-071, T-075 |
| E-310 | Key transparency log | design §8.10, Q-02 | T-065 |
| E-311 | Enterprise key management (org-held keys) | REQ-KEY-008 | T-065, T-091 |
| E-312 | Post-quantum hybrid suite `TJ-SHARE-v2-PQ` | design §8.2 | T-066 |

---

## 5. Traceability matrix (requirement group → tasks)

| Requirement group | Tasks |
|---|---|
| PRIN-01 – PRIN-14 | T-045, T-046, T-091, T-092, T-099, T-005, T-132, T-109, T-200, T-119, T-056, T-001 |
| AUTH-001 – 023 | T-032, T-033, T-034, T-035, T-036, T-037, T-038, T-039, T-040, T-041, T-042 |
| AUTH-024 | E-301 |
| KEY-001 – 007 | T-065, T-066, T-067, T-096 |
| KEY-008 | E-311 |
| ORG-001 – 007 | T-030, T-051, T-052, T-058, T-059 |
| ONB-001 – 011 | T-050 – T-056, T-061, T-222 (ONB-010 in P2) |
| RBAC-001 – 008 | T-031, T-045, T-048, T-060, T-224 |
| AUTHZ-001 – 012 | T-045, T-046, T-047, T-048, T-049, T-092 |
| LINK-001 – 006 | T-070, T-071, T-075, T-095 |
| DASH-001 – 006 | T-108, T-109, T-110 |
| FAM-001 – 007 | T-072, T-073, T-074, T-080, T-081 |
| RDY-001 – 006 | T-076, T-081, T-100 |
| CHK-001 – 005 | T-077, T-078, T-081 |
| IREQ-001 – 009 | T-086, T-087, T-097, T-100 |
| DREQ-001 – 006 | T-088, T-091, T-097, T-100, T-102 |
| CONS-001 – 009 | T-089, T-090, T-091, T-101 |
| GRANT-001 – 013 | T-091, T-092, T-093, T-098, T-103, T-204, T-227 |
| ZK-001 – 012 | T-066, T-091, T-094, T-099, T-102 |
| REV-001 – 007 | T-093, T-095, T-107, T-125, T-126 |
| OFF-001 – 005 | T-125, T-126 |
| PUSH-001 – 007 | T-210, T-211, T-212 |
| CASE-*, WF-* | T-200 – T-205 |
| TASK-001 – 005 | T-105, T-106, T-111, T-206 |
| MSG-001 – 006 | T-207, T-208, T-209 |
| SVC-*, QUOTE-*, PAY-* | T-213 – T-219 |
| REF-001 – 007 | T-115, T-116, T-117, T-118, T-123 |
| COMM-001 – 006 | T-119, T-120, T-121, T-122, T-123 |
| PAYOUT-*, CAMP-* | T-220, T-221 |
| TIER-001 – 002 | T-057 |
| BRAND-* | E-302, E-303 |
| TRN-* | T-222 |
| SUP-001 – 002 | T-223 |
| SUP-003 | T-021 |
| NOTIF-001 – 005 | T-106, T-107, T-111, T-225 |
| AUD-001 – 008 | T-013, T-079, T-127, T-128, T-130 |
| PRIV-001 – 009 | T-085, T-089, T-095, T-128, T-129, T-226 |
| AI-* | E-307 |
| SEC-001 – 017 | T-002, T-004, T-005, T-006, T-010, T-011, T-016, T-017, T-018, T-019, T-131, T-137 |
| PERF-001 – 007 | T-036, T-073, T-108, T-133, T-019 |
| SCAL-*, AVAIL-* | T-007, T-012, T-017, T-133, T-136 |
| OBS-001 – 004 | T-005, T-006, T-135 |
| UX-001 – 008 | T-020, T-021, T-042, T-080, T-081, T-101, T-102 |
| TEST-001 – 006 | T-002, T-049, T-066, T-099, T-131 – T-134 |
