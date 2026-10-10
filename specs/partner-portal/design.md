# Tijori.ai Partner Portal — Design Specification

| Field | Value |
|---|---|
| Document | `specs/partner-portal/design.md` |
| Version | 1.0 (baseline for implementation) |
| Date | 2026-10-04 |
| Implements | [requirements.md](requirements.md) v1.0 |
| Drives | [tasks.md](tasks.md) v1.0 |

Requirement references appear as `REQ-…`. Every design element exists to satisfy one or more requirements. Elements with no requirement are marked *(enabling)*.

---

## 1. Key architecture decisions

| ADR | Decision | Rationale | Requirements |
|---|---|---|---|
| ADR-01 | **Modular monolith** (one Python codebase) with **three API entrypoints**: `partner_api`, `customer_partner_api` (consent endpoints mounted into the customer surface) and `admin_partner_api`. Each is deployed as a separate service with its own ingress, token audience and DB role. | Single deployable unit for velocity, while keeping hard privilege separation between surfaces. | PRIN-07, PRIN-13, REQ-SEC-015 |
| ADR-02 | Frontend is **Flutter Web** (Dart, CanvasKit/skwasm renderer, self-hosted engine assets). Vite/React are not used. | The brief names Flutter/Dart as the stack. Q-01 resolved 2026-10-04: Flutter Web. | A-04 |
| ADR-03 | **Authoritative security state lives in PostgreSQL.** Sessions, user/org status and grants are read from PG on every request. Redis holds only non-authoritative caches, rate-limit counters and ephemeral data. | Makes revocation immediate and fail-closed without a cache-coherence problem. | REQ-AUTH-014, REQ-AUTHZ-006/007, REQ-REV-004 |
| ADR-04 | **Two-layer authorisation**: capabilities (RBAC) + data grants (consent ABAC), evaluated by one PDP. Tenant isolation is enforced again with **PostgreSQL RLS**. | Defence in depth against IDOR/BOLA. | REQ-AUTHZ-001..012 |
| ADR-05 | **Client-side envelope encryption** using HPKE (RFC 9180) suite `TJ-SHARE-v1` = DHKEM(X25519, HKDF-SHA256) + HKDF-SHA256 + AES-256-GCM. A P-256 fallback suite exists. Signatures use Ed25519. The customer client wraps; the partner client unwraps; the server only stores and authorises. | Zero-knowledge preserved, using a standard, test-vectored construction. Crypto agility comes from the suite ID. | REQ-ZK-*, REQ-KEY-* |
| ADR-06 | **Attribute-level sharing via field projections**: a fresh DEK encrypts only the approved attributes. | Minimisation without per-field DEKs in the vault. | REQ-ZK-004, REQ-GRANT-006 |
| ADR-07 | Grants are **user-bound** (recipient partner user). Organisation is recorded but is not itself a recipient in P1. | ZK requires a concrete recipient key. Org-held keys come with enterprise KMS (P3). | REQ-GRANT-013, REQ-KEY-008 |
| ADR-08 | **Transactional outbox → RabbitMQ topic exchange → idempotent consumers** (aio-pika). The scheduler uses PG advisory-lock leader election. | Reliable events without dual-write risk. | REQ-SCAL-004, REQ-PERF-006 |
| ADR-09 | Business rules (workflows, commissions, attribution, checklists, tiers, next-best-action) are **versioned JSON documents validated by JSON Schema**. Custom commission logic uses sandboxed **CEL** expressions. | No hard-coded business logic. Rules are deterministic and auditable. | PRIN-09, REQ-COMM-001, REQ-WF-001 |
| ADR-10 | **Audit in the same transaction** as state changes. A periodic **seal chain** (Merkle root per partition window, chained) is replicated to S3 Object Lock. "No audit, no key material." | Tamper evidence and completeness. | REQ-AUD-* |
| ADR-11 | **Opaque, HMAC-signed keyset cursors** for pagination. | Stable performance; cursors cannot be tampered with. | REQ-FAM-003, REQ-PERF-005 |
| ADR-12 | **Hosted-redirect payment checkout**. The SPA never embeds gateway JS. | Keeps CSP strict and PCI scope minimal. | REQ-PAY-001, REQ-SEC-003 |
| ADR-13 | AWS `ap-south-1` primary and `ap-south-2` DR. ECS Fargate, RDS PostgreSQL 16 Multi-AZ, ElastiCache Redis 7, Amazon MQ (RabbitMQ), S3, KMS, Secrets Manager. Terraform. | Managed services reduce operational risk. Data stays in India. | A-03, REQ-AVAIL-* |

### 1.1 Technology baseline

| Layer | Choice (pinned in lockfiles) |
|---|---|
| Backend | Python 3.12, FastAPI, Pydantic v2 (`extra="forbid"`, strict), SQLAlchemy 2.x async + asyncpg, Alembic, orjson, argon2-cffi, pyotp, py_webauthn, cel-python, aio-pika, structlog, OpenTelemetry SDK, sentry-sdk |
| Frontend | Flutter (stable, pinned via FVM), Dart 3, Riverpod, go_router, dio (`BrowserHttpClientAdapter(withCredentials: true)`), freezed/json_serializable, `package:web` + `dart:js_interop` for WebCrypto/IndexedDB, vendored `@hpke/core` + `@hpke/dhkem-x25519` bundle (self-hosted, SRI) |
| Data | PostgreSQL 16, PgBouncer 1.2x (transaction mode), Redis 7 (TLS + AUTH), RabbitMQ 3.13 (quorum queues) |
| Testing | pytest, pytest-asyncio, testcontainers, hypothesis, schemathesis (OpenAPI fuzzing), pyhpke (test vectors only), flutter_test, golden_toolkit, Playwright, k6, OWASP ZAP |
| CI/CD | GitHub Actions: ruff, mypy --strict, import-linter, Semgrep, Bandit, pip-audit, osv-scanner, gitleaks, trivy, checkov; cosign signing, SBOM (syft) |

---

## 2. Logical architecture

```mermaid
flowchart LR
  subgraph Clients
    PW[Partner Web<br/>Flutter Web<br/>partner.tijori.ai]
    CA[Customer App<br/>app.tijori.ai]
    AW[Admin Web<br/>admin.tijori.ai]
  end
  subgraph Edge[Cloudflare]
    WAF[WAF / Bot / DDoS / TLS 1.3]
    ACC[Cloudflare Access<br/>admin only]
  end
  subgraph App[Application tier - stateless]
    PAPI[partner_api]
    CAPI[customer_partner_api]
    AAPI[admin_partner_api]
    RELAY[outbox_relay]
    WRK[workers:<br/>notifications, commissions,<br/>projections, audit-seal,<br/>scanner, exports]
    SCH[scheduler]
  end
  subgraph Data
    PGB[(PgBouncer)]
    PG[(PostgreSQL 16)]
    RD[(Redis 7)]
    MQ[[RabbitMQ]]
    S3[(S3: shares, uploads,<br/>evidence, audit-worm, exports)]
    KMS[KMS / Secrets Manager]
  end
  CORE[Core Tijori Platform<br/>families, vault, customer keys]
  EXT[External: KYC, Email/SMS,<br/>WhatsApp, Payment GW, AV]

  PW --> WAF --> PAPI
  CA --> WAF --> CAPI
  AW --> ACC --> AAPI
  PAPI & CAPI & AAPI --> PGB --> PG
  PAPI & CAPI & AAPI --> RD
  PAPI & CAPI & AAPI -. presign .-> S3
  PW -. direct ciphertext GET/PUT .-> S3
  CA -. direct ciphertext PUT .-> S3
  PG --> RELAY --> MQ --> WRK
  SCH --> MQ
  WRK --> PGB
  WRK --> EXT
  PAPI & CAPI --> CORE
  CORE -- events --> MQ
  PAPI & WRK --> KMS
```

### 2.1 Backend modules

Each module is a package under `backend/app/modules/<name>/`. It contains `models.py`, `schemas.py`, `repository.py`, `service.py`, `policy.py`, `events.py`, and routers per surface (`router_partner.py`, `router_customer.py`, `router_admin.py`).

| Module | Responsibility | Phase |
|---|---|---|
| `identity` | Login, MFA (TOTP, WebAuthn, recovery), sessions, tokens, step-up, risk, password reset, invitations | P1 |
| `authz` (core lib) | PDP, capability catalogue, visibility scopes, RLS session setup | P1 |
| `organisations` | Org, branches, teams, bank accounts, tiers binding | P1 |
| `onboarding` | Applications, sections, verifications, evidence, agreements, review workflow | P1 |
| `team` | Users, roles, role assignments, offboarding orchestration | P1 |
| `keys` | Partner device keys, cross-sign/attestation, key directory | P1 |
| `families` | Family links, invitations, assignments, safe summary projection, activity | P1 |
| `readiness` | Readiness read model from core signals, history | P1 |
| `checklists` | Templates, instances, items, reminders | P1 |
| `requests` | Information + document requests, items, responses, comments | P1 |
| `consents` | Consent requests, decisions (customer surface), approval manifests | P1 |
| `grants` | Data grants, grant history, coverage evaluation, expiry/revocation | P1 |
| `shares` | Share envelopes, wrapped keys, presign, rewrap queue | P1 |
| `tasks` | Tasks + history | P1 (partner-owned), P2 (all owners) |
| `dashboard` | Aggregates, next-best-action rules | P1 |
| `referrals` | Codes, links, QR, click/lead events, attribution rules | P1 |
| `commissions` | Plans, assignments, rule engine, ledger | P1 |
| `notifications` | In-app, email, push, WhatsApp; preferences; deliveries; SSE stream | P1 / P2 |
| `audit` | Audit writer, query, export, seal | P1 |
| `privacy` | Purpose registry, retention, DSR, grievances (P2), incidents (P2) | P1 / P2 |
| `files` | Presigned uploads, scanning pipeline for non-ZK files | P1 |
| `tiers` | Tier definitions and entitlement checks | P1 |
| `cases`, `workflows` | Cases, workflow definitions, runs, steps, SLA | P2 |
| `messaging` | Conversations, messages, receipts | P2 |
| `pushes` | Partner → family document pushes | P2 |
| `services`, `quotes`, `orders`, `payments` | Marketplace flow | P2 |
| `payouts` | Payout batching, bank verification gate | P2 |
| `campaigns`, `training`, `support` | Growth, training, support | P2 |
| `branding`, `sso`, `developer` | Co-branding, SSO, API/webhooks | P3 |

---

## 3. Module boundaries and integration

### 3.1 Surfaces and routing

| Host | Path prefix | Served by | Token audience | DB role |
|---|---|---|---|---|
| `partner.tijori.ai` | `/` (SPA static) | `partner_web` (nginx-unprivileged) | — | — |
| `partner.tijori.ai` | `/api/v1/partner/*`, `/api/v1/public/*` | `partner_api` | `partner` | `partner_app` |
| `app.tijori.ai` | `/api/v1/app/partner-*` | `customer_partner_api` | `customer` (issued by core) | `customer_partner_app` |
| `admin.tijori.ai` | `/api/v1/admin/partners/*` | `admin_partner_api` | `admin` (separate IdP, Cloudflare Access + MFA) | `admin_partner_app` |
| `tijori.ai` | `/r/{code}` | Cloudflare Worker → `partner_api` `/api/v1/public/referrals/click` | — | `partner_app` |

The SPA and the API share the `partner.tijori.ai` origin. This keeps CORS simple and cookies first-party (REQ-SEC-004).

### 3.2 Module dependency rules *(enabling)*

1. A module owns its tables. Other modules call its `service.py` public functions and never import its `models.py` or `repository.py`. `import-linter` contracts enforce this in CI.
2. `authz`, `audit`, `core.*` are foundational. Every module may import them.
3. Cross-module side effects that do not need to be atomic go through domain events (§14).
4. Atomic cross-module operations (e.g. consent decision creates grants + shares + audit) are orchestrated by one owning service within one DB transaction, calling other modules' service functions that accept the caller's `AsyncSession`.

### 3.3 Backend directory layout

```
backend/
  pyproject.toml  alembic.ini
  app/
    entrypoints/ partner_api.py  customer_partner_api.py  admin_partner_api.py  worker.py  relay.py  scheduler.py
    core/ config.py db.py rls.py errors.py problem.py logging.py redaction.py telemetry.py
          security_headers.py rate_limit.py idempotency.py pagination.py ids.py clock.py
          outbox.py inbox.py storage.py kms.py rules/ (jsonschema, cel)
    authz/ capabilities.py context.py pdp.py visibility.py decorators.py reasons.py
    audit/ writer.py models.py query.py seal.py
    modules/<module>/...
    ports/ core_platform.py  kyc.py  email.py  sms.py  whatsapp.py  payments.py  antivirus.py
    adapters/ (real + fake implementations of ports)
  migrations/versions/
  tests/ unit/ integration/ authz_matrix/ crypto/ security/ contract/ perf/
```

### 3.4 Core Platform Port

The Partner Portal depends on the core Tijori platform (A-01) only through `app/ports/core_platform.py`:

```python
class CorePlatformPort(Protocol):
    async def get_family_profile(self, family_id: UUID) -> FamilyProfile: ...          # display name, members count, plan, city, owner ids
    async def list_family_approvers(self, family_id: UUID) -> list[CustomerRef]: ...   # REQ-CONS-009
    async def get_customer_public_keys(self, customer_ids: list[UUID]) -> list[CustomerKey]: ...  # for push (P2) + manifest sig verification metadata
    async def get_category_schema(self, version: str) -> CategorySchema: ...          # field/document codes (REQ-IREQ-007)
    async def get_readiness(self, family_id: UUID) -> ReadinessSnapshot: ...           # safe metadata (REQ-RDY-003)
    async def notify_customer(self, family_id: UUID, template: str, params: SafeParams) -> None: ...
```

Adapters: `InProcessCoreAdapter` (if core shares the monolith), `HttpCoreAdapter` (mTLS, 2 s timeout, circuit breaker) and `FakeCoreAdapter` (tests/dev, seeded fixtures).

Core events consumed (topic `core.*`): `core.family.created`, `core.family.member_added`, `core.customer.email_verified`, `core.customer.mobile_verified`, `core.readiness.updated`, `core.trusted_contact.added`, `core.sharing.reviewed`, `core.customer.signed_up` (carries referral token), `core.subscription.activated`, `core.subscription.paid`, `core.subscription.renewed`, `core.subscription.refunded`.

The partner module stores only **projections** of core data that it needs for list performance: `partner_family_snapshots`. It never stores copies of vault content.

**Implemented in M3 (2026-10-06):**
- **Port surface.** `app/ports/core_platform.py` provides `get_family_profile`, `get_readiness`, `get_category_schema`, `notify_customer` and `invite_to_link`.
  - `invite_to_link` returns the family ID only when the contact is already a customer; otherwise core sends a sign-up link carrying a one-time claim token.
  - `list_family_approvers` and `get_customer_public_keys` arrive with M4.
- **Adapters.** `FakeCoreAdapter` runs in dev and tests. `UnavailableCore` is the deployed default until the HTTP adapter exists, so every family read returns 503 rather than guessing.
- **Core events and the worker.** Core events name a family, not an organisation. The worker therefore reads that family's links in a *system* context: `app.surface = 'system'`, a `worker_system_read` SELECT policy for `partner_worker` only. It then switches to each organisation's tenant context (`use_org`) to write.

---

## 4. Deployment architecture

```mermaid
flowchart TB
  subgraph CF[Cloudflare]
    Z1[partner.tijori.ai zone<br/>WAF managed + custom rules<br/>Bot Mgmt, Turnstile on apply/login<br/>Rate limiting rules<br/>Authenticated Origin Pulls]
    Z2[admin.tijori.ai<br/>Cloudflare Access - SSO + device posture]
  end
  subgraph AWS_prod[AWS account: tijori-prod, ap-south-1]
    subgraph VPC[VPC 3 AZ]
      subgraph PUB[Public subnets]
        ALB1[ALB partner<br/>SG: Cloudflare IPs only<br/>mTLS AOP]
        ALB2[ALB admin<br/>separate SG]
      end
      subgraph PRIV[Private app subnets]
        ECS1[ECS svc partner_web x2]
        ECS2[ECS svc partner_api x3..N<br/>autoscale CPU 60% / p95]
        ECS3[ECS svc customer_partner_api x2..N]
        ECS4[ECS svc admin_partner_api x2]
        ECS5[ECS svc workers x2..N<br/>autoscale on queue depth]
        ECS6[ECS svc relay x2 - leader via advisory lock]
        ECS7[ECS svc scheduler x2 - leader election]
        PGB[PgBouncer svc x2]
      end
      subgraph DATA[Isolated data subnets]
        RDS[(RDS PG16 Multi-AZ<br/>KMS encrypted, PITR 35d)]
        EC[(ElastiCache Redis 7<br/>Multi-AZ, TLS, AUTH)]
        MQ[(Amazon MQ RabbitMQ<br/>cluster, quorum queues)]
      end
      VPCE[VPC endpoints: S3, KMS,<br/>Secrets Manager, ECR, Logs]
      EGW[Egress proxy - allow-list<br/>KYC, email, SMS, PG, AV feeds]
    end
    S3B[(S3 buckets per class<br/>SSE-KMS, Block Public Access,<br/>audit-worm: Object Lock compliance)]
  end
  subgraph AWS_dr[ap-south-2 DR]
    RDSR[(Cross-region read replica / snapshots)]
    S3R[(S3 CRR replicas)]
  end
  Z1 --> ALB1 --> ECS1 & ECS2
  Z2 --> ALB2 --> ECS4
  ECS2 & ECS3 & ECS4 & ECS5 --> PGB --> RDS
  ECS2 --> EC
  ECS6 --> MQ --> ECS5
  ECS5 --> EGW
  RDS -.-> RDSR
  S3B -.-> S3R
```

**Environments**: `dev`, `staging` and `prod` run in separate AWS accounts under AWS Organizations, with SCPs denying region drift and public S3. Each has its own Cloudflare hostname (`partner.dev.tijori.ai`, `partner.staging.tijori.ai`), KMS keys, secrets and IdP clients. No production data is used in lower environments.

**Build and deploy**: Docker multi-stage, non-root, read-only root FS, distroless/slim base. Images are signed with cosign and carry an SBOM. Deploys are blue/green per ECS service. Migrations run as a one-off ECS task with the `partner_migrator` role before traffic shift, following the expand → migrate → contract pattern.

**Local development**: `docker compose` with postgres, pgbouncer, redis, rabbitmq, minio, mailpit and a fake core service.

---

## 5. Trust boundaries

```mermaid
flowchart LR
  subgraph TB1[TB1 Partner device - trusted for its own keys only]
    PC[Partner Client]
    PK[[Non-extractable private keys<br/>IndexedDB]]
  end
  subgraph TB2[TB2 Customer device]
    CC[Customer Client]
    CK[[Customer keys]]
  end
  subgraph TB3[TB3 Cloudflare edge - TLS termination]
  end
  subgraph TB4[TB4 Tijori app tier - trusted for AuthN/AuthZ + metadata,<br/>UNTRUSTED for confidentiality of ZK content]
    API[APIs + workers]
  end
  subgraph TB5[TB5 Data tier]
    DB[(PG)]
    OBJ[(S3 ciphertext)]
  end
  subgraph TB6[TB6 KMS/HSM - server-side keys only<br/>never customer/partner ZK keys]
  end
  subgraph TB7[TB7 Third parties]
  end
  subgraph TB8[TB8 Admin realm - separate IdP]
  end
  PC -- TLS --> TB3 -- mTLS --> API
  CC -- TLS --> TB3
  API --> DB & OBJ
  API --> TB6
  API --> TB7
  TB8 --> API
```

### 5.1 What the server can and cannot see

| Visible to server (metadata, classes C1–C3) | Never visible to server (C4) |
|---|---|
| Partner identities, org data, roles, sessions, IP/risk data | Vault field values |
| Family display name, members count, plan, city, readiness percentages, missing-item **codes** | Document contents, customer-chosen document titles |
| Category codes, field codes, document-type codes in requests and grants | Field projections (attribute values) |
| Grant scope paths (opaque asset/document refs), purposes, durations | DEKs (plaintext) |
| Ciphertext sizes, timestamps, access events | Partner and customer private keys |
| Message bodies (P2, server-encrypted at rest; see Q-04) | |

The server **is** trusted to enforce authorisation and to serve the correct recipient keys. Its residual power over ZK content is limited to (a) denying service and (b) attempting recipient-key substitution. (b) is mitigated in §8.10.

### 5.2 Boundary controls

| Boundary | Controls |
|---|---|
| Browser → Edge | TLS 1.3, HSTS preload, WAF, bot management, Turnstile on unauthenticated forms |
| Edge → ALB | Authenticated Origin Pulls (mTLS); SG allows only Cloudflare ranges |
| App → DB | IAM-authenticated, TLS, per-surface DB roles, RLS, PgBouncer |
| App → S3 | VPC endpoint, bucket policies restricted to task roles, presigned URLs only for clients |
| App → third parties | Egress proxy with domain allow-list (SSRF control, REQ-SEC-008); secrets from Secrets Manager |
| Admin realm | Separate IdP, Cloudflare Access with device posture, separate ALB and service, separate signing keys |

---

## 6. Authentication design

### 6.1 Login and MFA sequence

```mermaid
sequenceDiagram
  autonumber
  participant B as Partner Client
  participant A as partner_api /auth
  participant DB as PostgreSQL
  participant R as Redis (rate limits)
  B->>A: POST /auth/login {email, password, device_id?} + Turnstile token
  A->>R: check rate limits (IP, email-hash)
  alt Redis unavailable
    A-->>B: 503 SERVICE_UNAVAILABLE (fail closed on auth endpoints)
  end
  A->>DB: load user by email (or dummy hash path if absent)
  A->>A: argon2id verify (constant work)
  alt invalid
    A->>DB: record failure, audit auth.login_failed
    A-->>B: 401 AUTH_INVALID_CREDENTIALS
  end
  A->>A: risk score (device cookie, CF-IPCountry, ASN, velocity)
  A->>DB: create auth_challenge (hashed, 5 min, single use, risk)
  A-->>B: 200 {mfa_required: true, challenge_id, methods:[TOTP,WEBAUTHN,RECOVERY]}
  B->>A: POST /auth/mfa/verify {challenge_id, method, code | assertion}
  A->>DB: verify factor, replay check (last_used_step), consume challenge
  A->>DB: create session (sid, device_id, ip_prefix, ua_hash, mfa_at, step_up_at=now)
  A->>DB: create refresh token (hash), audit auth.login_succeeded
  A-->>B: 200 {access_token (10m), expires_in, session_id} + Set-Cookie: tj_rt (HttpOnly, Secure, SameSite=Strict, Path=/api/v1/partner/auth) + tj_csrf
```

- **Enrolment gating** (REQ-AUTH-002): if the user has no MFA factor, `mfa/verify` is replaced by an enrolment flow. The resulting session has `mfa_enrolment_only=true`, and the PDP allows only `/auth/mfa/*` and `/auth/logout`.
- **Unknown email** (REQ-AUTH-004): verify against a fixed dummy Argon2id hash so that timing is equal.
- **Lockout** (REQ-AUTH-005): `partner_users.failed_login_count` and `locked_until`. Delays: 5 failures → 2^n s capped at 30 s; 10 → `locked_until = now+30m`, email sent.

### 6.2 Tokens and sessions

| Artifact | Format | Lifetime | Storage (client) | Storage (server) |
|---|---|---|---|---|
| Access token | JWT ES256, `kid` rotated every 90 d; claims `sub, sid, org, aud=partner, iat, exp, jti` | 10 min | Memory only (Riverpod state) | — (verified with public key) |
| Refresh token | 256-bit random, opaque | Rotating; bound to session absolute expiry | `HttpOnly` cookie `tj_rt` | `partner_refresh_tokens.token_hash` (SHA-256), `family_id`, `rotated_at` |
| CSRF token | 128-bit random | Session | Non-HttpOnly cookie `tj_csrf`, echoed in `X-CSRF-Token` | Compared (double submit) on refresh/logout |
| Device ID | 128-bit random | 1 year | HttpOnly cookie `tj_dev` | `partner_devices` |

**Per-request authentication** (REQ-AUTH-014, ADR-03):

```sql
-- single round trip, index-only on PKs
SELECT s.id, s.status, s.last_seen_at, s.absolute_expires_at, s.step_up_at, s.mfa_enrolment_only, s.device_id,
       u.id, u.status, u.authz_version, o.id, o.status, o.authz_version, o.tier_id
FROM partner_sessions s
JOIN partner_users u ON u.id = s.user_id
JOIN partner_organisations o ON o.id = u.org_id
WHERE s.id = :sid AND s.user_id = :sub;
```

The request is rejected if: the session is not `ACTIVE`; `now - last_seen_at > idle_timeout`; `now > absolute_expires_at`; the user is not `ACTIVE`; or the org status forbids the route (§7.6). `last_seen_at` is updated at most every 60 s (`UPDATE … WHERE last_seen_at < now()-interval '60s'`).

**Refresh reuse detection** (REQ-AUTH-011): each refresh marks the old token `rotated_at` and inserts a successor. If a token with `rotated_at IS NOT NULL` is presented, the whole session is set to `REVOKED`, with reason `REFRESH_REUSE`.

### 6.3 Step-up

`sessions.step_up_at` is set on successful MFA re-verification (`POST /auth/step-up`). Route decorator: `@requires_step_up(max_age=300)`. Sensitive actions are listed in REQ-AUTH-016. A failing check returns `401 AUTH_STEP_UP_REQUIRED`, and the client opens the MFA dialog and retries.

### 6.4 Risk engine (REQ-AUTH-017)

The score is 0–100, computed from weighted signals: new device (+30), new country vs 30-day history (+25), impossible travel (> 900 km/h, +40), Tor/hosting ASN (+30), failed-attempt velocity (+20). Cloudflare headers are trusted only when the request arrived via AOP-authenticated origin.

| Score | Action |
|---|---|
| < 40 | Normal MFA |
| 40–69 | MFA + "new sign-in" email; session flagged `elevated_risk` (shorter idle timeout, 10 min) |
| ≥ 70 | Deny; send email approval link (single-use, 15 min); audit `auth.login_blocked_risk` |

### 6.5 Enterprise SSO (P3)

The identity module abstracts `IdentityProvider` (local password, SAML, OIDC). An SSO user still gets a Tijori session with the same session model. MFA is accepted from the IdP only when the IdP asserts `amr` containing MFA methods and the org is configured to trust it.

---

## 7. Authorisation: RBAC + ABAC

### 7.1 Model

```mermaid
flowchart TD
  REQ[HTTP request] --> AUTHN[AuthN: token + session row]
  AUTHN -->|AuthContext: user, org, statuses, versions, device| ORGGATE{Org status allows route?}
  ORGGATE -- no --> D403[403 ORG_NOT_ACTIVE / allow-list]
  ORGGATE -- yes --> CAP{Capability in role assignments?}
  CAP -- no --> D403b[403 AUTHZ_FORBIDDEN]
  CAP -- yes --> RES{Resource visible?<br/>org_id match + family visibility scope<br/>+ assignment where required}
  RES -- no --> D404[404 RESOURCE_NOT_FOUND]
  RES -- yes --> DATA{Action touches vault data?}
  DATA -- no --> ALLOW[Allow]
  DATA -- yes --> GRANT{Active grant: recipient=user,<br/>covers scope, permission type,<br/>start<=now<expiry, not revoked,<br/>purpose matches, case active}
  GRANT -- no --> D404b[404 or 403 PERMISSION_* on own grant routes]
  GRANT -- yes --> KEY{Key material?<br/>key ACTIVE, owned by user,<br/>bound to session device}
  KEY -- no --> D403c[403 KEY_NOT_AUTHORISED]
  KEY -- yes --> AUD[Write audit - must succeed]
  AUD --> ALLOW
```

### 7.2 Capability catalogue

Capabilities are rows in `partner_capabilities` (code, description, phase, `compliance_allowed` bool, `reserved_owner` bool).

| Group | Capabilities |
|---|---|
| Organisation | `org.read`, `org.update`, `org.legal_identity.update`★, `org.bank.manage`★, `org.agreement.accept`★, `org.transfer_ownership`★ᴼ, `org.terminate_request`★ᴼ, `branch.manage`, `team.manage` |
| People | `user.read`, `user.invite`, `user.update`, `user.offboard`★, `role.assign`★, `role.manage`★ (P2), `key.attest`★ |
| Families | `family.read`, `family.invite`, `family.assign`, `readiness.read`, `checklist.read`, `checklist.manage` |
| Work | `request.read`, `request.create`, `request.update`, `request.review`, `consent.request.create`, `grant.read`, `grant.use`, `task.read`, `task.manage` |
| P2 work | `case.read`, `case.create`, `case.manage`, `message.read`, `message.send`, `docpush.create`, `service.read`, `service.manage`, `quote.manage`, `order.read`, `payment.read` |
| Growth/Revenue | `dashboard.read`, `referral.read`, `referral.manage`, `commission.read`, `payout.read`, `campaign.join` (P2) |
| Compliance | `audit.read`, `audit.export`★, `support.use`, `training.read` (P2) |

★ = requires step-up. ᴼ = reserved to Partner Owner (REQ-RBAC-003).

### 7.3 Built-in role matrix (REQ-RBAC-001)

Default family-visibility scope: **O** = organisation-wide, **B/T** = branch/team of the assignment, **A** = directly assigned families only, **—** = no family visibility.

| Capability | Owner | Admin | RM | Advisor | Case Mgr | Doc Exec | Referral Exec | Finance | Viewer | Auditor |
|---|---|---|---|---|---|---|---|---|---|---|
| Family visibility scope | O | O | B/T | A | A | A | — | — | A | — |
| org.read | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| org.update / branch.manage / team.manage | ✓ | ✓ | | | | | | | | |
| org.legal_identity.update / org.agreement.accept | ✓ | ✓ | | | | | | | | |
| org.bank.manage | ✓ | | | | | | | ✓ | | |
| org.transfer_ownership / org.terminate_request | ✓ | | | | | | | | | |
| user.read | ✓ | ✓ | ✓ | | | | | | | ✓ |
| user.invite / user.update / user.offboard / role.assign / key.attest | ✓ | ✓ | | | | | | | | |
| family.read / readiness.read / checklist.read | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | | ✓ | |
| family.invite | ✓ | ✓ | ✓ | ✓ | | | ✓ | | | |
| family.assign | ✓ | ✓ | ✓ | | | | | | | |
| checklist.manage | ✓ | ✓ | ✓ | ✓ | | | | | | |
| request.read | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | | ✓ | |
| request.create / request.update / request.review | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | | | |
| consent.request.create | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | | | |
| grant.use (may be a grant recipient) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | | | |
| grant.read (org-wide grant register) | ✓ | ✓ | ✓ | | | | | | | ✓ |
| task.read / task.manage | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | | read | |
| case.read / case.create / case.manage (P2) | ✓ | ✓ | ✓ | ✓ | ✓ | read | | | read | |
| message.read / message.send (P2) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | | | |
| docpush.create (P2) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | | | |
| service.* / quote.manage (P2) | ✓ | ✓ | ✓ | ✓ | | | | | | |
| order.read / payment.read (P2) | ✓ | ✓ | ✓ | | | | | ✓ | | ✓ |
| dashboard.read | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | |
| referral.read | ✓ | ✓ | ✓ | | | | ✓ | ✓ | | |
| referral.manage | ✓ | ✓ | | | | | ✓ | | | |
| commission.read / payout.read | ✓ | ✓ | | | | | | ✓ | | ✓ |
| audit.read / audit.export | ✓ | ✓ | | | | | | | | ✓ |
| support.use | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |

The matrix is seeded by migration as data (REQ-RBAC-002) and versioned in `partner_roles.definition_version`. No role confers vault data access (REQ-RBAC-006). Data access additionally requires `grant.use` **and** a grant.

### 7.4 Visibility scopes (REQ-AUTHZ-004)

`partner_user_roles(user_id, role_id, scope_type ∈ {ORG, BRANCH, TEAM, ASSIGNED, NONE}, scope_id)`. A user's effective family set is the union over role assignments:

```sql
-- visible_family_ids(:org, :uid) - used as a semi-join in every family-scoped query
SELECT l.family_id FROM partner_family_links l
WHERE l.org_id = :org AND l.status = 'ACTIVE' AND (
     EXISTS (SELECT 1 FROM partner_user_roles r WHERE r.user_id=:uid AND r.scope_type='ORG' AND r.revoked_at IS NULL)
  OR EXISTS (SELECT 1 FROM partner_user_roles r WHERE r.user_id=:uid AND r.scope_type='BRANCH' AND r.scope_id=l.branch_id AND r.revoked_at IS NULL)
  OR EXISTS (SELECT 1 FROM partner_user_roles r JOIN partner_family_assignments fa ON fa.team_id=r.scope_id
             WHERE r.user_id=:uid AND r.scope_type='TEAM' AND fa.family_link_id=l.id AND fa.ended_at IS NULL AND r.revoked_at IS NULL)
  OR EXISTS (SELECT 1 FROM partner_family_assignments fa WHERE fa.family_link_id=l.id AND fa.user_id=:uid AND fa.ended_at IS NULL)
);
```

This is implemented as `VisibilityScope.families(ctx)`, a SQLAlchemy selectable. **Scoped repositories** (`ScopedRepository[T]`) must receive the `AuthContext`. They always add `org_id = ctx.org_id` and, for family-scoped entities, `family_id IN visible_family_ids`. A lookup by ID that misses returns `None`, which the router maps to `404 RESOURCE_NOT_FOUND` (REQ-AUTHZ-002). Unscoped repository access is available only to workers, and only via `SystemContext` (audited).

### 7.5 PDP interface

```python
@dataclass(frozen=True)
class Decision:
    allowed: bool
    http_status: int            # 200 | 401 | 403 | 404 | 503
    error_code: str | None      # public code
    reason: str                 # internal reason code, audited only (REQ-AUTHZ-012)
    grant_id: UUID | None

class PolicyDecisionPoint:
    async def check(self, ctx: AuthContext, action: Capability, resource: ResourceRef | None = None,
                    data: DataAccess | None = None) -> Decision: ...
```

- FastAPI dependency: `Depends(authorize(Capability.REQUEST_CREATE, resource=family_from_body))`.
- Every router is registered through `SecureRouter`, which **refuses to start** the app if any route lacks an `authorize` dependency or an explicit `@public` marker (*enabling*; tested in CI).
- Any exception inside the PDP → `Decision(False, 503, "SERVICE_UNAVAILABLE", "PDP_ERROR")` (REQ-AUTHZ-006).

### 7.6 Organisation-status gating

| Org status | Allowed route classes |
|---|---|
| `DRAFT`, `SUBMITTED`, `UNDER_REVIEW`, `ADDITIONAL_INFO_REQUIRED`, `APPROVED` | auth, me, keys, onboarding, agreements, team (invite during onboarding, max 3), support |
| `ACTIVE` | all, subject to capabilities |
| `SUSPENDED` | compliance allow-list (`compliance_allowed=true` capabilities): `org.read`, `audit.read`, `audit.export`, `org.agreement.accept`, `support.use`, offboarding/data-return routes, logout |
| `REJECTED` | auth (logout), read-only view of rejection reason |
| `TERMINATED` | logout; Owner `audit.export` during retention window |

Pending agreement re-acceptance (REQ-ONB-007) behaves like `SUSPENDED` for non-Owner users, with an acceptance prompt for the Owner.

### 7.7 Row-level security (REQ-AUTHZ-010)

- Every tenant table has `org_id NOT NULL`. RLS is enabled and forced (`ALTER TABLE … FORCE ROW LEVEL SECURITY`).
- The request transaction begins with `SELECT set_config('app.org_id', :org, true), set_config('app.surface', 'partner', true)`. This is transaction-local, so it is safe under PgBouncer transaction pooling.
- Policy: `USING (org_id = current_setting('app.org_id', true)::uuid)`. A missing setting evaluates to NULL, which matches no rows (fail closed).
- `customer_partner_app` role policies key on `app.family_id`. `admin_partner_app` has a cross-org read policy and is audited. `partner_worker` sets `app.org_id` per job, or uses a `SystemContext` with a dedicated policy for cross-org jobs (expiry sweep, projections).
- No application role has `BYPASSRLS`. Migrations use `partner_migrator`.
- **Pre-tenant lookups** (implemented 2026-10-04): only login-by-email runs before the organisation is known. It uses one `SECURITY DEFINER` function, `auth_find_login(email)`, owned by the NOLOGIN role `partner_rls_definer`. Every other auth lookup carries its organisation inside the token, so it runs under normal RLS: the signed JWT `org` claim, and the opaque compound refresh, challenge and email tokens. A tampered organisation finds nothing.

### 7.8 Authorisation caching

| Data | Cached? | Key | Invalidation |
|---|---|---|---|
| Session, user status, org status | **No**. Read from PG per request. | — | — |
| Role → capability set | Redis, 10 min | `cap:{role_id}:{definition_version}` | Version in key; role edits bump the version |
| User role assignments | Redis, 10 min | `ura:{user_id}:{user.authz_version}` | `authz_version` (read per request from PG) bumped on any assignment change |
| Visible family IDs | Redis, 60 s | `vis:{user_id}:{user.authz_version}:{org.authz_version}` | Both versions bumped on link/assignment changes |
| Grants / wrapped keys | **Never cached** | — | — |

Because the version numbers come from the authoritative PG row on every request, a stale cache entry can never be used after a change (REQ-RBAC-008). If Redis is unavailable, the PDP computes from PG (REQ-AUTHZ-007).

---

## 8. Zero-knowledge sharing

### 8.1 Goals and non-goals

**Goals**: the server cannot read shared content (REQ-ZK-002); recipients are cryptographically bound; sharing is minimal (projections); algorithms are agile; revocation stops future key retrieval.
**Non-goals**: preventing a legitimate recipient from retaining content they have already decrypted (REQ-ZK-012); protecting against a fully compromised partner device.

### 8.2 Crypto suites

| Suite ID | KEM / wrap | KDF | AEAD (wrap + content) | Signature | Status |
|---|---|---|---|---|---|
| `TJ-SHARE-v1` | HPKE base mode, DHKEM(X25519, HKDF-SHA256) `0x0020` | HKDF-SHA256 `0x0001` | AES-256-GCM `0x0002`; content nonce 96-bit random, tag 128-bit | Ed25519 | Default |
| `TJ-SHARE-v1-P256` | HPKE DHKEM(P-256, HKDF-SHA256) `0x0010` | HKDF-SHA256 | AES-256-GCM | ECDSA P-256/SHA-256 | Fallback where WebCrypto lacks X25519/Ed25519 |
| `TJ-SHARE-v2-PQ` | Hybrid X25519 + ML-KEM-768 (X-Wing) | — | AES-256-GCM | Ed25519 (+ ML-DSA later) | Reserved; enabled when a vetted browser implementation exists |

The server rejects unknown suite IDs (REQ-ZK-010). A recipient key declares one suite. Wrapping always uses the recipient key's suite.

### 8.3 Partner device keys (REQ-KEY-*)

Each device holds two key pairs, generated with WebCrypto `generateKey(..., extractable=false)` and persisted as `CryptoKey` objects in IndexedDB database `tj-keys`, keyed by `user_id`:

- **Encryption key** (X25519 or P-256): the HPKE recipient.
- **Signing key** (Ed25519 or ECDSA P-256): proof of possession and cross-signing.

Registration (`POST /partner/keys`, step-up):

```json
{
  "device_id": "dev_…",
  "suite": "TJ-SHARE-v1",
  "enc_public_key": "base64url(raw)",
  "sig_public_key": "base64url(raw)",
  "challenge_id": "kch_…",
  "challenge": "base64url(32 random bytes)",
  "pop_signature": "sig_priv( JCS({purpose: \"tj-key-registration-v1\", challenge, user_id, device_id, suite, enc_public_key, sig_public_key}) )",
  "endorsement": { "type": "CROSS_SIGN", "by_key_id": "key_…", "signature": "…" }   // or {"type":"ADMIN_ATTESTATION"} or {"type":"FIRST_DEVICE"}
}
```

- `challenge` comes from `POST /partner/keys/challenge` (single-use, 5 min).
- `FIRST_DEVICE` is allowed only if the user has no `ACTIVE` keys.
- `ADMIN_ATTESTATION` creates the key in `PENDING_ATTESTATION` status. An Owner/Admin approves it via `POST /partner/team/{user_id}/keys/{key_id}/attest` (step-up).
- Fingerprint = first 160 bits of SHA-256 over `suite || enc_pub || sig_pub`, shown as 8 groups of 4 base32 characters (160 bits is exactly 32 characters; corrected 2026-10-05 from "groups of 5") (REQ-KEY-007).
- **Signed statements** (implemented 2026-10-05): every statement a device key signs carries a `purpose` (`tj-key-registration-v1`, `tj-key-endorsement-v1`), so a signature made for one purpose can never be replayed as another. The registration statement also binds the `suite`. The cross-sign endorsement is `JCS({purpose, user_id, suite, enc_public_key, sig_public_key, fingerprint})`, signed by an ACTIVE key of the same user. ECDSA signatures use WebCrypto's raw `r||s` form. Browser and server canonicalise with RFC 8785 and share test vectors (`frontend/test/fixtures/jcs_vectors.json`).
- **Pairing for cross-signing** (T-067): the new device posts its public keys to `POST /partner/keys/pairings` and shows an 8-character code (10 min, hashed at rest). The existing device looks it up (`GET /partner/keys/pairings/lookup?code=`, rate-limited, same user only), recomputes the fingerprint locally, and posts the endorsement after the user confirms both fingerprints match (`POST /partner/keys/pairings/{id}/endorse`, step-up). The server verifies the signature before relaying it. The new device then registers with `CROSS_SIGN`. The server only ever sees public keys.
- Request schemas reject any property named like `private*`, `priv*`, `secret*`, `d`, or a JWK containing `"d"` (REQ-KEY-003).

### 8.4 Envelope format

**Share manifest**, created by the customer client. It is canonicalised with RFC 8785 JCS and signed with the customer's signing key:

```json
{
  "crypto_version": "TJ-SHARE-v1",
  "share_id": "shr_01J…",
  "family_id": "fam_…",
  "consent_request_id": "pcr_…",
  "grant_ids": ["pgr_…"],
  "object_kind": "DOCUMENT | FIELD_PROJECTION",
  "object_ref": "opaque vault ref",
  "schema_version": "cat-schema-2026.09",
  "content": { "nonce": "b64", "tag": "b64", "length": 182344, "sha256": "hex", "storage": "S3 | INLINE" },
  "issued_at": "2026-10-04T10:00:00Z",
  "issuer_customer_key_id": "ck_…"
}
```

- **Content AAD** = `JCS({crypto_version, share_id, family_id, object_kind, object_ref, schema_version})`.
- **Wrapped DEK** per recipient key: `HPKE.Seal(pkR, info = JCS({crypto_version, share_id, grant_id, recipient_key_id}), aad = share_id, pt = DEK)`. The result is `enc` + `ct`.
- For `DOCUMENT`, the DEK is the vault object's existing per-version DEK. For `FIELD_PROJECTION`, the DEK is fresh and the plaintext is `JCS({attribute_code: value, …})` for approved attributes only (REQ-ZK-004).

The server stores the manifest fields structurally, plus the signature, in `partner_share_envelopes`, and the wrapped keys in `partner_wrapped_keys` (§12).

**Implemented in M4 (2026-10-06):**
- **HPKE `info` binds the consent item, not the grant** (deviation). It is `JCS({crypto_version, share_id, consent_item_id, recipient_key_id})`. Grants are created by the decision itself, so their IDs do not exist yet when the family's client wraps. The binding is just as specific: one approved item, one share, one recipient key. The server recomputes it byte for byte and rejects any mismatch (`app/modules/shares/bindings.py`).
- **`family_id` in manifests and the content AAD is the link ID** (`lnk_…`) of the requesting organisation, consistent with §15.4's partner-facing IDs. The manifest names no grant IDs, for the same reason as above. The server also checks the manifest's `schema_version` against the prepared envelope.
- **Ciphertext layout** is WebCrypto's `ct || tag`; `content.length` counts both, and the manifest repeats the tag.
- **Partner-side decryption** is HPKE base-mode `open`, implemented on WebCrypto in `web/js/tj-keys.js`. The device key is used in place (`deriveBits` on the non-extractable key), and the unwrapped data key is imported non-extractable and never reaches Dart. Python (pyhpke) and browser agree on shared vectors (`frontend/test/fixtures/hpke_vectors.json`, checked by `test/js/share_check.cjs` in CI and by `tests/unit/test_hpke_vectors.py`).
- **Pending:** checking the manifest signature in the viewer needs the family's public signing key from the core platform, and the family-side approval UI lives in the Tijori customer app. The customer API is complete and tested end to end against a reference client (`backend/tests/support/zk_client.py`).

### 8.5 Sharing sequence (approval → delivery → access)

```mermaid
sequenceDiagram
  autonumber
  participant P as Partner Client (user U, device key K)
  participant API as partner_api
  participant CAPI as customer_partner_api
  participant C as Customer Client
  participant S3 as S3 (ciphertext)
  participant DB as PostgreSQL
  P->>API: POST /partner/permissions/request {family, items, purpose, duration, recipients:[U]}
  API->>DB: PDP (family visible, consent.request.create, recipients hold grant.use)<br/>insert consent_request PENDING + audit + outbox
  API-->>C: (notification via core) "Firm X requests access to …"
  C->>CAPI: GET /app/partner-consent-requests/{id}
  CAPI->>DB: load request + recipient ACTIVE keys + endorsements + fingerprints
  CAPI-->>C: request detail incl. recipient key list
  C->>C: verify key endorsement chain (§8.10), show fingerprints, family selects subset
  C->>CAPI: POST /app/partner-shares/prepare {consent_request_id, objects:[{kind, length}]}
  CAPI-->>C: share_ids + presigned PUT URLs (15 min, size-pinned)
  C->>C: decrypt vault object DEK locally / build field projection + fresh DEK
  C->>S3: PUT ciphertext (AES-256-GCM, AAD bound)
  C->>C: HPKE-wrap DEK for each recipient key; sign manifest (Ed25519)
  C->>CAPI: POST /app/partner-consent-requests/{id}/decision {APPROVE, items, duration, manifests[], wrapped_keys[], approval_sig}
  CAPI->>S3: HEAD each object (exists, size == declared)
  CAPI->>DB: TX: create grants(+history) • share_envelopes • wrapped_keys • update consent request APPROVED/PARTIALLY_APPROVED • audit • outbox(grant.created)
  CAPI-->>C: 200
  API-->>P: notification + SSE "permission approved"
  P->>API: GET /partner/shares/{share_id}
  API->>DB: PDP: grant active & recipient=U & covers; audit share.metadata_read
  API-->>P: manifest + signature + presigned GET (60 s)
  P->>API: GET /partner/shares/{share_id}/key?key_id=K
  API->>DB: PDP: K ACTIVE, owner=U, K.device_id == session.device_id, wrapped key status ACTIVE, grant active<br/>audit share.key_released (must commit before response)
  API-->>P: {enc, wrapped_dek, info, suite}
  P->>S3: GET ciphertext
  P->>P: verify manifest sig → HPKE.Open → AES-GCM decrypt (AAD) → sha256 check → render in memory
```

### 8.6 Server-side validation (REQ-ZK-006)

The server cannot verify cryptography, but before releasing material it **does** verify the structural bindings:

- `wrapped_keys.share_id = :share_id`
- `wrapped_keys.recipient_key_id = :key_id`
- `wrapped_keys.grant_id ∈ envelope.grant_ids`
- `grant.recipient_user_id = ctx.user_id`
- `key.status = 'ACTIVE'`
- suite known
- `envelope.family_id = grant.family_id`

Any mismatch → nothing is returned, the response is `404`, and audit records `share.integrity_failure` at high severity, which raises an alert.

At decision time, CAPI validates that every wrapped key targets an `ACTIVE` key of an approved recipient, and that the `info` fields match.

### 8.7 Revocation semantics

- Revocation sets `grant.revoked_at` and `wrapped_keys.status = REVOKED` (bulk UPDATE) in one transaction with audit + outbox `grant.revoked`. The key endpoint checks both, so retrieval stops at commit (REQ-REV-002).
- `partner.access.revoked` is published to the user's SSE channel. The client purges plaintext and metadata for the share IDs (REQ-REV-003).
- Ciphertext objects for `FIELD_PROJECTION` shares are deleted after revocation (lifecycle job, 24 h). Document ciphertext shares reference copies placed in the shares bucket, and are deleted likewise.
- **Re-keying**: because document DEKs are per-version, a partner who cached a DEK cannot read *future* versions. The customer client may optionally re-encrypt the current version under a new DEK after revocation ("rotate on revoke"). This is a customer-side feature and is recommended.

### 8.8 Multi-device delivery (re-wrap queue)

When user U registers a new key K2 endorsed by a cross-signature from K1, and active grants exist wrapped to K1, the server inserts `partner_rewrap_requests(grant_id, share_id, new_key_id, endorsement_chain)`. On the customer client's next session, it verifies the chain (K2 signed by K1, which the customer previously wrapped to) and wraps for K2 automatically. This is allowed because the recipient *user* is unchanged and the chain is cryptographically anchored. The result is recorded in grant history.

Admin-attested keys (no chain) require a fresh customer approval: the client shows "Re-confirm access for U's new device". Until delivery, the partner UI shows "Pending delivery to this device".

### 8.9 Content safety for encrypted uploads (Q-03)

The server cannot scan ZK ciphertext. Controls:

1. Declared MIME is allow-listed (PDF, PNG, JPEG, HEIC, DOCX, XLSX, CSV, TXT) and the ciphertext length must equal the declared length plus a fixed overhead.
2. The receiving client sniffs magic bytes after decryption and rejects mismatches.
3. Documents render in the client through safe viewers only: PDF via pdf.js in a sandboxed `iframe` with no scripts allowed and `blob:` origin; images via canvas decode. Office files are offered as downloads only (if DOWNLOAD is granted), with a warning.
4. Customer-originated vault documents are the core platform's concern (on-device scanning where available).
5. Non-ZK uploads (onboarding evidence, logos, support attachments) go to a quarantine bucket. They are scanned by the ClamAV worker plus a commercial signature feed, and promoted only if clean (REQ-ONB-011, REQ-SEC-010).

### 8.10 Recipient key trust (Q-02)

Threat: a malicious or compromised server substitutes an attacker key in the recipient list.

P1 mitigations:

- (a) The customer client shows the recipient name, org and fingerprint.
- (b) Endorsement chains: each user's first key is bound at registration with MFA. Later keys must chain from it, or appear as visibly "admin-attested" in customer UI.
- (c) Customer clients pin the recipient keys they have previously wrapped to (TOFU per recipient). A changed key set without a valid chain triggers a warning.
- (d) Every key registration and attestation is audited and emailed to the user and the org Owner.

P3: an append-only key-transparency log (Merkle tree, signed tree heads, client audits).

### 8.11 Client implementation (Flutter Web)

- `frontend/lib/core/crypto/`: a Dart facade `TjCrypto` over `dart:js_interop` bindings to `crypto.subtle` and the vendored HPKE bundle `web/js/tj-hpke.<hash>.js`. The bundle is built reproducibly from pinned npm sources in `frontend/js/` and loaded with `integrity=` SRI.
- Decryption of large objects runs in a dedicated Web Worker (`web/js/tj-crypto-worker.js`), so the UI stays responsive. Plaintext is returned as an `ArrayBuffer` and transferred, never copied into persistent stores.
- `PlaintextVault` is an in-memory LRU (max 50 MB). It is cleared on logout, on idle timeout, on `visibilitychange` → hidden for more than 15 min, on `pagehide`, and on any revocation event (REQ-ZK-008). No service worker caches API or S3 responses (the Flutter service worker is disabled: `--pwa-strategy=none`).
- Cross-implementation tests: Python `pyhpke` generates vectors. The Dart/JS layer must open them, and vice versa (REQ-TEST-003).

---

## 9. Permission / consent engine

### 9.1 Scope model

```
scope_level ∈ FAMILY | CATEGORY | ASSET | SECTION | ATTRIBUTE | DOCUMENT
family_id (required)
category_code      (required when level ≥ CATEGORY)
asset_ref          (opaque; required when level ≥ ASSET, except category-level documents)
section_code       (SECTION, ATTRIBUTE)
attribute_code     (ATTRIBUTE)
document_ref       (DOCUMENT; opaque)
```

A **consent request** carries 1..N `partner_consent_request_items`. Each item has a scope + a set of permission types. The family's decision maps each item to `APPROVED` (possibly narrowed to a subset of attributes or documents) or `DENIED`. Each approved (scope, permission_type, recipient) yields one row in `partner_permissions`.

**Coverage rule** for non-share actions (REQUEST, COMMENT, UPLOAD, EDIT on a scope node):

```
covers(g, t) := g.family_id = t.family_id
  AND level(g) <= level(t)
  AND (g.category_code  IS NULL OR g.category_code  = t.category_code)
  AND (g.asset_ref      IS NULL OR g.asset_ref      = t.asset_ref)
  AND (g.section_code   IS NULL OR g.section_code   = t.section_code)
  AND (g.attribute_code IS NULL OR g.attribute_code = t.attribute_code)
  AND (g.document_ref   IS NULL OR g.document_ref   = t.document_ref)
```

For **content access** (VIEW/DOWNLOAD), coverage is additionally constrained by REQ-GRANT-007: the object must have a share envelope listing the grant. Crypto enforces this anyway.

**Permission-type semantics**:

| Type | Server action enabled | Client behaviour |
|---|---|---|
| VIEW | Share metadata + key retrieval | In-memory view with watermark |
| DOWNLOAD | VIEW + `download_allowed=true` flag in the share response | Save-as enabled; audit `share.downloaded` (client-reported, best effort) |
| COMMENT | Post comments on share/scope | — |
| UPLOAD | Upload into a requested slot (encrypted to the family) | P2 uses the push pipeline |
| REQUEST | Create follow-up requests on that scope without a new consent | — |
| EDIT | Submit an encrypted change proposal; the customer must accept | P2 |

### 9.2 Duration computation

`start_at` = approval time (or future start, giving `SCHEDULED`). `expires_at` = `start_at + {24h, 7d, 30d, 90d}`, or custom (≤ 365 d). `UNTIL_CASE_COMPLETION` sets `expires_at = start_at + 365d` and `linked_case_id`. When the case completes, `grant.revoked` fires with reason `CASE_COMPLETED` (REQ-GRANT-009). The family may shorten only (REQ-CONS-006). CAPI validates `approved_expires_at ≤ requested_expires_at`.

### 9.3 Purpose taxonomy

`partner_purposes(code, label, description, allowed_partner_types[], max_duration_days, version)`. Examples: `TAX_FILING` (CA; 90 d), `INSURANCE_CLAIM` (Insurance Advisor; 180 d), `ESTATE_PLANNING` (Lawyer, Wealth Manager; 180 d), `READINESS_REVIEW` (all; 30 d), `PROPERTY_TRANSACTION` (Lawyer, Estate Agent; 180 d), `LEGAL_ADVICE` (Lawyer; 90 d), `ONBOARDING_SUPPORT` (all; 30 d). A consent request is rejected if the purpose is not allowed for the partner type, or if the duration exceeds the purpose maximum (REQ-PRIV-004).

### 9.4 Authoritative grant query

```sql
SELECT g.id, g.permission_type, g.expires_at FROM partner_permissions g
WHERE g.org_id = :org AND g.recipient_user_id = :uid AND g.family_id = :fid
  AND g.permission_type = ANY(:types)
  AND g.revoked_at IS NULL AND g.start_at <= now() AND g.expires_at > now()
  AND (coverage predicates…)
  AND (g.linked_case_id IS NULL OR EXISTS (SELECT 1 FROM partner_cases c WHERE c.id=g.linked_case_id AND c.status NOT IN ('COMPLETED','CANCELLED')));
-- index: ix_pp_recipient_active (recipient_user_id, family_id, permission_type) WHERE revoked_at IS NULL
```

### 9.5 Expiry and warnings

- Access decisions use `now()` at query time, so expiry needs no job (REQ-GRANT-004).
- `scheduler` runs `grants.sweep` every minute: it sets `status='EXPIRED'` for display, marks wrapped keys `EXPIRED`, and emits `grant.expired`. It also emits `grant.expiring` at 72 h and 24 h, de-duplicated via `partner_permission_events`.

---

## 10. Core sequences

### 10.1 Partner onboarding

```mermaid
sequenceDiagram
  autonumber
  participant AP as Applicant (browser)
  participant API as partner_api
  participant W as workers
  participant KYC as KYC provider (via egress proxy)
  participant ADM as Tijori reviewer (admin_partner_api)
  AP->>API: POST /public/partner-applications {org name, type, owner name, email, phone} + Turnstile
  API->>API: create org DRAFT, owner user INVITED, email verification token
  API-->>AP: 202 (always same response - no account enumeration)
  AP->>API: POST /partner/auth/invitations/accept {token, password} → MFA enrolment
  AP->>API: PATCH /partner/onboarding/sections/{organisation|contacts|professional|commercial}
  AP->>API: POST /partner/onboarding/evidence/uploads → presigned PUT (quarantine)
  W->>W: AV scan → promote/reject; verification rows PENDING
  W->>KYC: PAN / GSTIN / CIN verification (async, idempotent)
  KYC-->>W: result → partner_verifications VERIFIED/REJECTED
  AP->>API: POST /partner/agreements/{version}/accept (step-up)
  AP->>API: POST /partner/onboarding/submit → validation (REQ-ONB-004) → SUBMITTED
  ADM->>API: (admin) start review → UNDER_REVIEW
  alt more info
    ADM->>API: request-info {items} → ADDITIONAL_INFO_REQUIRED → notify
    AP->>API: update sections → resubmit → UNDER_REVIEW
  end
  ADM->>API: approve (requires all mandatory verifications VERIFIED, agreement accepted, tier + commission plan assigned) → APPROVED
  ADM->>API: record training attestation (P1) / W checks certification (P2)
  ADM->>API: activate → ACTIVE; outbox partner.org.activated
  W->>W: issue referral code + URL + QR (REQ-REF-001); welcome notification
```

### 10.2 Family linking and safe-summary access

```mermaid
sequenceDiagram
  autonumber
  participant P as Partner User
  participant API as partner_api
  participant CORE as Core platform
  participant C as Customer Client
  participant CAPI as customer_partner_api
  P->>API: POST /partner/families/invitations {display_name, email|phone, message, purpose=ONBOARDING_SUPPORT}
  API->>API: PDP family.invite; create link PENDING_CUSTOMER_ACCEPTANCE (+ invitation contact, C2)
  API->>CORE: notify / invite (existing customer → in-app; new → signup link with link token)
  C->>CAPI: GET /app/partner-links (pending)
  C->>CAPI: POST /app/partner-links/{id}/accept {summary_scope:{readiness:true, primary_contact:true, members_count:true, plan:false}}
  CAPI->>CAPI: link ACTIVE, store accepted scope + approval ref, audit, outbox partner.link.activated
  Note over API: worker: create checklist instance (REQ-CHK-002), snapshot projection, notify assigned user
  P->>API: GET /partner/families/{id}
  API->>API: PDP family.read + visibility; build summary filtered by summary_scope (REQ-FAM-004/005)
  API-->>P: Safe Summary
```

### 10.3 Information / document request

```mermaid
sequenceDiagram
  autonumber
  participant P as Partner User
  participant API as partner_api
  participant C as Customer Client
  participant CAPI as customer_partner_api
  P->>API: POST /partner/documents/requests (Idempotency-Key) {family, category, items:[{kind:DOCUMENT, doc_type, period}], purpose, due}
  API->>API: PDP request.create; validate codes vs category schema; cap check; status DRAFT
  P->>API: POST /partner/requests/{id}/send
  API->>API: SENT; create linked consent request (VIEW[,DOWNLOAD,COMMENT] on requested items); notify family
  C->>CAPI: GET /app/partner-requests/{id} → mark VIEWED
  C->>C: upload new doc to vault (core) OR select existing — NOT shared yet (REQ-DREQ-002)
  C->>CAPI: approve consent for selected docs (§8.5) + POST /app/partner-requests/{id}/respond {item → share_id}
  CAPI->>CAPI: request PARTIALLY_COMPLETED / SUBMITTED; notify partner
  P->>API: GET /partner/shares/{share_id} (+ key) → view
  P->>API: POST /partner/requests/{id}/review {item decisions: ACCEPTED | NEEDS_CLARIFICATION + comment}
  alt clarification
    API->>C: notify; C responds with new share; → SUBMITTED
  end
  P->>API: PATCH /partner/requests/{id} {status: CLOSED}
```

### 10.4 Document push (P2)

```mermaid
sequenceDiagram
  autonumber
  participant P as Partner Client
  participant API as partner_api
  participant S3 as S3 (pushes bucket)
  participant C as Customer Client
  participant CAPI as customer_partner_api
  P->>API: POST /partner/documents/push/prepare {family, size, mime}
  API->>API: PDP docpush.create + visibility + tier quota; get family approver public keys (Core port)
  API-->>P: push_id, presigned PUT, recipient keys + fingerprints
  P->>P: fresh DEK, AES-GCM encrypt (AAD binds push_id/family), HPKE-wrap for each family key (+ own key)
  P->>S3: PUT ciphertext
  P->>API: POST /partner/documents/push (Idempotency-Key) {push_id, category, asset_ref?, doc_type, period, context, manifest, sig, wrapped_keys}
  API->>API: HEAD size check; status PENDING_CUSTOMER_REVIEW; notify family
  C->>CAPI: GET /app/partner-document-pushes/{id} → decrypt preview locally
  alt accept
    C->>C: import into vault (core): re-encrypt under vault object DEK, index
    C->>CAPI: POST …/accept {vault_object_ref} → ACCEPTED; audit; notify partner
  else reject
    C->>CAPI: POST …/reject {reason} → REJECTED; ciphertext deleted ≤ 24 h
  end
```

### 10.5 Case workflow (P2)

```mermaid
sequenceDiagram
  autonumber
  participant P as Case Manager
  participant API as partner_api
  participant WF as workflows module
  participant W as workers
  P->>API: POST /partner/cases {family, case_type: INSURANCE_DEATH_CLAIM, asset_ref?, purpose, target_date}
  API->>WF: resolve active definition (code, latest PUBLISHED version) → pin version
  WF->>WF: create workflow_run + case_steps from definition (owners, target dates from offsets)
  API-->>P: case NEW with steps
  P->>API: POST /partner/cases/{id}/steps/{step}/start → step IN_PROGRESS; case ASSESSMENT/IN_PROGRESS
  P->>API: POST /partner/permissions/request {linked_case_id, duration: UNTIL_CASE_COMPLETION}
  P->>API: POST /partner/cases/{id}/steps/{step}/complete {evidence:[share_id|request_id]}
  WF->>WF: validate completion rule (required evidence types present) → COMPLETED; unlock dependents
  W->>W: SLA evaluator (hourly): at-risk/breached → notifications, metrics
  P->>API: PATCH /partner/cases/{id} {status: COMPLETED} (all required steps done)
  API->>API: outbox case.completed → grants with linked_case_id revoked (REQ-GRANT-009)
```

---

## 11. Growth and revenue flows

### 11.1 Referral flow

```mermaid
sequenceDiagram
  autonumber
  participant V as Visitor
  participant CFW as Cloudflare Worker tijori.ai/r/{code}
  participant API as partner_api /public
  participant APP as app.tijori.ai (core)
  participant W as workers (referrals)
  V->>CFW: GET /r/ABCD12?c=CAMP42
  CFW->>API: POST /public/referrals/click {code, campaign, ua, cf-bot-score, ip_hash_24h}
  API->>API: validate code active; dedupe (fingerprint hash, 24 h); bot filter; store click
  API-->>CFW: signed attribution token (HMAC, code, campaign, click_id, ts)
  CFW-->>V: 302 → landing (co-branded P3) + Set-Cookie tj_ref (90 d, Secure, SameSite=Lax)
  V->>APP: signup (carries tj_ref)
  APP-->>W: core.customer.signed_up {customer_id, family_id, ref_token}
  W->>W: verify token; apply attribution rule version (last valid touch ≤ 90 d); self-referral check; lock attribution
  W->>W: partner_referrals row stage SIGNUP; partner_referral_events; family link created PENDING (origin REFERRAL) if family consents at signup
  APP-->>W: core.subscription.activated / paid / renewed → stage updates → commission engine
```

### 11.2 Commission flow

```mermaid
flowchart LR
  E[core.subscription.paid / renewed / refunded<br/>payments.order.paid P2] --> I{inbox dedupe<br/>source_event_id}
  I -- new --> A[Find attribution<br/>partner_referrals locked]
  A -- none --> X[ignore]
  A --> P[Resolve plan assignment<br/>effective at event date<br/>org → tier default → campaign override]
  P --> R[Evaluate rule JSON / CEL<br/>pure function: event, history, plan]
  R --> L[Insert ledger entry PENDING<br/>hold_until = event + hold_days<br/>idempotency: source_event_id + plan_version + line]
  L --> AUD[audit + outbox commission.accrued]
  H[scheduler daily] --> APPR{hold elapsed &<br/>not ON_HOLD?}
  APPR -- yes --> AP[APPROVED + notify]
  REF[refund / chargeback] --> REV[REVERSAL entry negative amount<br/>links original]
  AP --> PO[P2 payout batching → PAID]
```

**Rule document** (`partner_commission_plans.rules`, validated by JSON Schema `commission-plan.v1.json`):

```json
{
  "schema": "commission-plan.v1",
  "currency": "INR",
  "hold_days": 30,
  "lines": [
    { "id": "first_year", "model": "PERCENTAGE", "trigger": ["SUBSCRIPTION_PAID"], "basis": "NET_OF_TAX",
      "rate_bps": 2000, "window": { "type": "FIRST_YEAR_FROM_SIGNUP" } },
    { "id": "renewals", "model": "RECURRING", "trigger": ["SUBSCRIPTION_RENEWED"], "basis": "NET_OF_TAX",
      "rate_bps": 1000, "window": { "type": "LIFETIME" } },
    { "id": "volume_bonus", "model": "TIERED", "trigger": ["SUBSCRIPTION_PAID"], "tier_basis": "PAID_REFERRALS_CALENDAR_QUARTER",
      "tiers": [ { "from": 1, "to": 10, "fixed_minor": 0 }, { "from": 11, "to": null, "fixed_minor": 25000 } ] },
    { "id": "enterprise", "model": "CUSTOM", "trigger": ["SUBSCRIPTION_PAID"],
      "cel": "event.plan_code == 'FAMILY_PREMIUM' ? event.net_minor * 15 / 100 : 0" }
  ]
}
```

- `FIXED`, `FIRST_YEAR_ONLY`, `LIFETIME_REFERRAL` and `CAMPAIGN_INCENTIVE` are expressible by `model` + `window` + `campaign_code` filters.
- CEL runs with a cost limit, no I/O, and integer-only arithmetic. Rounding is half-even to paise.
- Each ledger entry stores `plan_id`, `plan_version`, `line_id` and `inputs_hash` for reproducibility (REQ-COMM-006).

**Implemented in M5 (2026-10-09):**

- **Clicks.** The Worker (`infra/cloudflare/workers/referral.ts`) computes the visitor hash at the edge: SHA-256 over a daily salt, the /24 or /48 network and the user agent. The API never receives an IP. A repeat click within 24 h returns the same token. Bot scores below 30 get no token. The click endpoint looks the code up through one SECURITY DEFINER function (`referral_find_code`).
- **Attribution tokens.** These are HMAC-signed and carry the organisation, code, click and click time. Without `TJ_REFERRAL_TOKEN_KEY` / `TJ_REFERRAL_EDGE_SECRET` in a deployed environment, clicks answer 503 and signups are not attributed.
- **Self-referral.** The core sends SHA-256 hashes of the customer's normalised email and phone, and these are compared with the organisation's users hashed the same way.
- **Flagged signups.** Token reuse and velocity flags keep the attribution, but its commissions start `ON_HOLD`.
- **Event order.** The funnel consumer advances stages from `core.customer.email_verified` and `core.subscription.*`. It then re-emits `partner.referral.payment / renewal / refund` with the checked payment facts, which the commission engine consumes. This guarantees the engine sees the updated referral.
- **Refunds.** A refund reverses every entry of that payment. Reversals and adjustments are new rows; amounts are never updated (column grants allow status columns only).
- **Plans.** Published plans are immutable, enforced by a trigger. Assignments name a tier by **code** (tier versions change), an organisation, or a campaign code. In P1 a campaign is a partner-chosen code on a campaign link; the `partner_campaigns` table arrives in P2.
- **Deviation: rule expressions.** `CUSTOM` lines use a sandboxed integer subset of CEL implemented in `app/modules/commissions/cel_eval.py`, not a CEL library. It supports literals, `event.<field>` from an allow-list, `?:`, `|| && !`, comparisons, `in`, `+ - * / %`, and `min`/`max`, with a token, depth and step budget.
- **Deviation: lead counts.** Leads are counted from `LEAD` events, and nothing produces those in P1.
- **Deviation: calendar periods.** Calendar periods for tiered lines use IST (fixed +05:30).

### 11.3 Payment flow (P2)

```mermaid
sequenceDiagram
  autonumber
  participant C as Customer Client
  participant CAPI as customer_partner_api
  participant PAY as payments module
  participant GW as Payment Gateway
  participant W as webhook endpoint (partner_api /public/payments/webhook)
  C->>CAPI: POST /app/partner-quotes/{id}/accept (quote_version_hash)
  CAPI->>PAY: create order (amount from quote server-side) → PAYMENT_PENDING
  PAY->>GW: create gateway order (Idempotency-Key = order_id)
  CAPI-->>C: hosted checkout URL
  C->>GW: pay (card/UPI/netbanking on gateway domain)
  GW->>W: webhook (signed)
  W->>W: verify HMAC signature + timestamp tolerance; dedupe gateway_event_id
  W->>PAY: payment AUTHORISED/PAID/FAILED; payment_events append
  PAY->>PAY: order PAID → service request IN_PROGRESS; outbox payments.order.paid
  Note over PAY: reconciliation job hourly: fetch gateway status for PENDING > 30 min
```

---

## 12. Data model

### 12.1 Conventions

- PK `id UUID` (UUIDv7, generated in the app). External IDs are rendered with a type prefix in the API (`fam_`, `pcr_`, `pgr_`, `shr_` …). The prefix is cosmetic and validated on input.
- Every tenant table has `org_id UUID NOT NULL` (RLS), `created_at timestamptz NOT NULL DEFAULT now()`, `updated_at timestamptz`, `version int NOT NULL DEFAULT 1` (optimistic locking; ETag) and `created_by UUID NULL`.
- Status columns use `text` + `CHECK` constraint (not PG enums), for easier evolution. Transitions are enforced in the service layer state machines (§15).
- Soft archival uses `archived_at`. No hard deletes of business records, except retention purges (§18.4).
- Money: `amount_minor bigint` + `currency char(3)`.
- Free text: `varchar(n)` with explicit limits.
- Sensitive server-side fields (bank account, KYC numbers beyond PAN/GSTIN, TOTP secrets, invitation contacts) are encrypted at the application layer with AES-256-GCM. Per-field data keys are wrapped by KMS (`kms_key_ref`, `ciphertext`, `nonce`). PAN and GSTIN are stored encrypted, plus an HMAC blind index for uniqueness and search.
- Time-series tables (`partner_audit_events`, `partner_referral_events`, `partner_notifications`, `outbox_events`) are range-partitioned monthly. Partitions are created ahead of time by `tj_ensure_monthly_partitions()`, called by the scheduler. This replaced `pg_partman` (2026-10-04) to avoid an extension dependency. The function also revokes app-role privileges on each new partition, because RLS applies only through the parent table.

### 12.2 ERD — organisation, identity, keys

```mermaid
erDiagram
  partner_tiers ||--o{ partner_organisations : "tier"
  partner_organisations ||--o{ partner_branches : has
  partner_organisations ||--o{ partner_teams : has
  partner_organisations ||--o{ partner_users : employs
  partner_organisations ||--o{ partner_verifications : verified_by
  partner_organisations ||--o{ partner_agreements : accepts
  partner_agreement_templates ||--o{ partner_agreements : version
  partner_organisations ||--o{ partner_bank_accounts : payout_to
  partner_teams ||--o{ partner_team_members : includes
  partner_users ||--o{ partner_team_members : member
  partner_users ||--o{ partner_user_roles : assigned
  partner_roles ||--o{ partner_user_roles : role
  partner_roles ||--o{ partner_role_capabilities : grants
  partner_capabilities ||--o{ partner_role_capabilities : cap
  partner_users ||--o{ partner_mfa_factors : has
  partner_users ||--o{ partner_sessions : opens
  partner_sessions ||--o{ partner_refresh_tokens : rotates
  partner_users ||--o{ partner_devices : uses
  partner_devices ||--o{ partner_user_keys : holds
  partner_users ||--o{ partner_user_keys : owns
  partner_organisations { uuid id PK text status text partner_type uuid tier_id FK int authz_version }
  partner_users { uuid id PK uuid org_id FK citext email text status int authz_version uuid primary_branch_id }
  partner_user_keys { uuid key_id PK uuid partner_user_id FK uuid organisation_id text suite bytea enc_public_key bytea sig_public_key int key_version uuid device_id text status timestamptz revoked_at }
  partner_sessions { uuid id PK uuid user_id FK uuid device_id text status timestamptz last_seen_at timestamptz step_up_at }
```

### 12.3 ERD — families, consent, grants, shares, requests

```mermaid
erDiagram
  partner_organisations ||--o{ partner_family_links : links
  partner_family_links ||--o{ partner_family_assignments : assigned
  partner_family_links ||--|| partner_family_snapshots : projection
  partner_family_links ||--o{ partner_family_checklists : checklist
  partner_onboarding_templates ||--o{ partner_family_checklists : from
  partner_family_checklists ||--o{ partner_family_checklist_items : items
  partner_family_links ||--o{ partner_consent_requests : asks
  partner_consent_requests ||--o{ partner_consent_request_items : items
  partner_consent_requests ||--o{ partner_consent_request_recipients : for
  partner_consent_request_items ||--o{ partner_permissions : yields
  partner_permissions ||--o{ partner_permission_events : history
  partner_share_envelopes }o--o{ partner_permissions : "share_grants"
  partner_share_envelopes ||--o{ partner_wrapped_keys : wrapped_for
  partner_user_keys ||--o{ partner_wrapped_keys : recipient
  partner_permissions ||--o{ partner_wrapped_keys : under
  partner_family_links ||--o{ partner_information_requests : requests
  partner_information_requests ||--o{ partner_request_items : items
  partner_request_items ||--o| partner_document_requests : doc_detail
  partner_request_items ||--o{ partner_request_responses : answered_by
  partner_request_responses }o--|| partner_share_envelopes : share
  partner_information_requests ||--o{ partner_consent_requests : triggers
  partner_family_links ||--o{ partner_tasks : tasks
  partner_permissions { uuid id PK uuid org_id uuid recipient_user_id uuid family_id text scope_level text category_code text asset_ref text section_code text attribute_code text document_ref text permission_type text purpose_code timestamptz start_at timestamptz expires_at timestamptz revoked_at uuid consent_request_id text approval_ref }
  partner_share_envelopes { uuid id PK uuid org_id uuid family_id text object_kind text object_ref text crypto_version bytea nonce bytea auth_tag bytea aad text storage_key bigint length bytea sha256 bytea manifest_sig }
  partner_wrapped_keys { uuid id PK uuid share_id FK uuid recipient_key_id FK uuid recipient_user_id uuid grant_id FK text crypto_version bytea hpke_enc bytea wrapped_dek text status timestamptz expires_at }
```

### 12.4 ERD — work, services, growth, revenue (P1 + P2)

```mermaid
erDiagram
  partner_workflow_definitions ||--o{ partner_workflow_runs : instantiates
  partner_cases ||--|| partner_workflow_runs : runs
  partner_workflow_runs ||--o{ partner_case_steps : steps
  partner_cases ||--o{ partner_tasks : tasks
  partner_cases ||--o{ partner_information_requests : requests
  partner_conversations ||--o{ partner_messages : contains
  partner_conversations ||--o{ partner_conversation_participants : participants
  partner_services ||--o{ partner_service_requests : offered_as
  partner_service_requests ||--o{ partner_quotes : quoted
  partner_quotes ||--o{ partner_quote_line_items : lines
  partner_quotes ||--o| partner_orders : accepted_into
  partner_orders ||--o{ partner_payments : paid_by
  partner_payments ||--o{ partner_payment_events : events
  partner_organisations ||--o{ partner_referral_codes : owns
  partner_referral_codes ||--o{ partner_referral_events : tracks
  partner_referral_codes ||--o{ partner_referrals : attributes
  partner_campaigns ||--o{ partner_campaign_participants : joined_by
  partner_commission_plans ||--o{ partner_commission_plan_assignments : assigned
  partner_referrals ||--o{ partner_commissions : earns
  partner_payouts ||--o{ partner_payout_items : includes
  partner_commissions ||--o| partner_payout_items : paid_in
  partner_training ||--o{ partner_training_progress : progress
  partner_training ||--o{ partner_certifications : certifies
  partner_document_pushes ||--o{ partner_push_wrapped_keys : wrapped_for
```

### 12.5 Table catalogue

**P1 tables.** Key columns are listed; common columns (§12.1) are omitted.

| Table | Key columns | Constraints / indexes |
|---|---|---|
| `partner_tiers` | code, name, version, entitlements jsonb, status | uq(code, version) |
| `partner_organisations` | legal_name, display_name, partner_type, pan_enc, pan_bidx, gstin_enc, gstin_bidx, cin_llpin, registration_no, registered_address jsonb, office_locations jsonb, website, primary_contact jsonb, phone, email, professional_registrations jsonb, expertise text[], cities_served text[], languages text[], years_experience, client_base_desc, tier_id, status, verification_status, activation_status, authz_version, agreement_version_id, privacy_agreement_id, suspended_reason, terminated_at | uq(pan_bidx) where not archived; ix(status) |
| `partner_branches` | org_id, name, city, address jsonb, archived_at | uq(org_id, name) |
| `partner_teams` | org_id, branch_id, name, archived_at | uq(org_id, name) |
| `partner_team_members` | org_id, team_id, user_id, added_at, removed_at | uq(team_id, user_id) where removed_at is null |
| `partner_users` | org_id, email citext, email_verified_at, full_name, phone, status ∈ {INVITED, ACTIVE, LOCKED, DISABLED, OFFBOARDED}, password_hash, failed_login_count, locked_until, primary_branch_id, authz_version, offboarded_at | uq(email) global; ix(org_id, status) |
| `partner_capabilities` | code PK, description, phase, compliance_allowed, reserved_owner, requires_step_up | — |
| `partner_roles` | org_id NULL (built-in) / org, code, name, is_builtin, definition_version, default_scope_type | uq(coalesce(org_id), code) |
| `partner_role_capabilities` | role_id, capability_code | pk(role_id, capability_code) |
| `partner_user_roles` | org_id, user_id, role_id, scope_type, scope_id, granted_by, revoked_at | ix(user_id) where revoked_at is null |
| `partner_mfa_factors` | user_id, type ∈ {TOTP, WEBAUTHN, RECOVERY_CODES}, secret_enc / credential_id / public_key / sign_count / codes_hashes, last_used_step, label, created_at, removed_at | uq(credential_id) |
| `partner_auth_challenges` | user_id, purpose ∈ {LOGIN_MFA, STEP_UP, KEY_REG, RISK_APPROVAL}, secret_hash, risk_score, expires_at, consumed_at | ix(expires_at) |
| `partner_sessions` | org_id, user_id, device_id, status ∈ {ACTIVE, REVOKED, EXPIRED}, created_at, last_seen_at, absolute_expires_at, step_up_at, mfa_enrolment_only, risk_score, ip_prefix, geo, ua_hash, revoked_reason | ix(user_id, status) |
| `partner_refresh_tokens` | session_id, token_hash, issued_at, rotated_at, revoked_at | uq(token_hash) |
| `partner_devices` | org_id, user_id, device_cookie_hash, label, first_seen_at, last_seen_at, revoked_at | uq(user_id, device_cookie_hash) |
| `partner_user_keys` | key_id PK, partner_user_id, organisation_id(=org_id), suite, algorithm, enc_public_key, sig_public_key, fingerprint, key_version, device_id, status ∈ {PENDING_ATTESTATION, ACTIVE, REVOKED}, endorsement_type, endorsed_by_key_id, endorsement_sig, attested_by_user_id, created_at, revoked_at, revoked_reason | ix(partner_user_id, status); uq(fingerprint) |
| `partner_verifications` | org_id, type, status, method, provider, provider_ref, evidence_file_ids uuid[], reviewer_admin_id, notes, verified_at, expires_at | ix(org_id, type) |
| `partner_agreement_templates` | kind ∈ {PARTNER_AGREEMENT, DPA, CODE_OF_CONDUCT}, version, document_sha256, storage_key, effective_at, requires_reacceptance, status | uq(kind, version) |
| `partner_agreements` | org_id, template_id, accepted_by, accepted_at, ip_prefix, document_sha256 | uq(org_id, template_id) |
| `partner_onboarding_applications` | org_id, sections jsonb (non-sensitive), section_status jsonb, submitted_at, review_questions jsonb, decision, decided_by_admin, decided_at | uq(org_id) |
| `partner_bank_accounts` | org_id, account_holder, account_no_enc, ifsc, last4, verification_id, status, created_by | ix(org_id) |
| `partner_files` | org_id, purpose ∈ {ONBOARDING_EVIDENCE, LOGO, SUPPORT_ATTACHMENT, EXPORT}, storage_key, mime, size, sha256, scan_status ∈ {PENDING, CLEAN, INFECTED, ERROR}, scanned_at | ix(scan_status) |
| `partner_family_links` | org_id, family_id, origin, status, branch_id, invited_by, invitation_contact_enc, invitation_display_name, summary_scope jsonb, accepted_by_customer_id, accepted_at, approval_ref, ended_at, ended_reason, referral_id | uq(org_id, family_id) where status <> 'ENDED'; ix(org_id, status, branch_id) |
| `partner_family_assignments` | org_id, family_link_id, user_id NULL, team_id NULL, role ∈ {PRIMARY_ADVISOR, SUPPORT}, started_at, ended_at, assigned_by | ix(user_id) where ended_at is null; ix(team_id) where ended_at is null |
| `partner_family_snapshots` | org_id, family_link_id PK, display_name, primary_contact_name, plan_code, city, members_count, readiness_overall, onboarding_stage, open_tasks, missing_info_count, open_requests, active_grants, expiring_grants, last_interaction_at, next_action_code, next_action_due, permission_status, referral_source, updated_at | ix(org_id, readiness_overall); ix(org_id, last_interaction_at desc, family_link_id); trigram ix on display_name |
| `partner_readiness_history` | org_id, family_id, computed_at, scores jsonb | ix(family_id, computed_at desc) |
| `partner_onboarding_templates` | org_id NULL (Tijori default) / org, code, version, items jsonb, status | uq(org_id, code, version) |
| `partner_family_checklists` | org_id, family_link_id, template_id, template_version | uq(family_link_id) |
| `partner_family_checklist_items` | org_id, checklist_id, item_code, status ∈ {PENDING, DONE, REVIEWED}, source, assigned_to, completed_at, reviewed_by, reviewed_at, last_reminder_at | uq(checklist_id, item_code) |
| `partner_checklist_comments` | org_id, item_id, author_id, body varchar(2000) | — |
| `partner_purposes` | code, version, label, allowed_partner_types text[], max_duration_days, status | uq(code, version) |
| `partner_information_requests` | org_id, family_id, family_link_id, request_no, kind ∈ {INFORMATION, DOCUMENT, MIXED}, category_code, asset_ref, purpose_code, purpose_detail varchar(500), due_at, priority, message varchar(4000), linked_case_id, status, sent_at, viewed_at, closed_at, created_by, assigned_to | ix(org_id, family_id, status); ix(org_id, assigned_to, status, due_at) |
| `partner_request_items` | org_id, request_id, kind ∈ {FIELD, DOCUMENT}, field_code, section_code, label, status ∈ {PENDING, RESPONDED, ACCEPTED, NEEDS_CLARIFICATION, WAIVED} | ix(request_id) |
| `partner_document_requests` | org_id, request_item_id PK, document_type_code, period_from, period_to, accepted_formats text[], notes | — |
| `partner_request_responses` | org_id, request_item_id, share_id, responded_by_customer_id, responded_at | ix(request_item_id) |
| `partner_request_comments` | org_id, request_id, item_id, author_type, author_id, body, created_at | ix(request_id, created_at) |
| `partner_consent_requests` | org_id, family_id, requested_by, purpose_code, purpose_detail, duration_type, requested_start_at, requested_expires_at, linked_request_id, linked_case_id, status, decided_at, decided_by_customer_id, decision_manifest_sha256, approval_sig, expires_at (unanswered) | ix(org_id, family_id, status); ix(status, expires_at) |
| `partner_consent_request_items` | org_id, consent_request_id, scope fields…, permission_types text[], decision ∈ {PENDING, APPROVED, DENIED}, approved_subset jsonb | ix(consent_request_id) |
| `partner_consent_request_recipients` | org_id, consent_request_id, user_id | pk(consent_request_id, user_id) |
| `partner_permissions` | see ERD + duration_type, linked_case_id, status, revoked_by_type ∈ {CUSTOMER, PARTNER, SYSTEM, ADMIN}, revoked_by_id, revoked_reason, include_future_items (P2) | ix_pp_recipient_active; ix(org_id, family_id, status); ix(expires_at) where revoked_at is null |
| `partner_permission_events` | org_id, permission_id, event ∈ {CREATED, ACTIVATED, ACCESSED, WARNED_72H, WARNED_24H, EXPIRED, REVOKED, REWRAPPED, ITEM_ADDED}, actor, at, details jsonb (no plaintext) | ix(permission_id, at) |
| `partner_share_envelopes` | see ERD + consent_request_id, schema_version, storage ∈ {S3, INLINE}, inline_ciphertext bytea (≤ 64 KiB), issuer_customer_key_id, status ∈ {ACTIVE, REVOKED, DELETED} | ix(org_id, family_id) |
| `partner_share_grants` | share_id, permission_id | pk(share_id, permission_id) |
| `partner_wrapped_keys` | see ERD + hpke_info bytea, created_at, revoked_at | uq(share_id, recipient_key_id); ix(recipient_user_id, status) |
| `partner_rewrap_requests` | org_id, permission_id, share_id, new_key_id, chain jsonb, status ∈ {PENDING, DONE, REJECTED, REQUIRES_REAPPROVAL}, completed_at | ix(status) |
| `partner_tasks` | org_id, family_id NULL, title varchar(200), description varchar(4000), owner_type, owner_ref, asset_ref, case_id, request_id, due_at, priority, status, created_by, completed_at | ix(org_id, owner_ref, status, due_at); ix(org_id, family_id, status) |
| `partner_task_history` | org_id, task_id, actor_type, actor_id, field, old_value, new_value, at | ix(task_id, at) |
| `partner_referral_codes` | org_id, code (8 base32, unique), campaign_id, kind ∈ {DEFAULT, CAMPAIGN, USER}, owner_user_id, url, status | uq(code) |
| `partner_referral_events` | org_id, code_id, referral_id NULL, type, occurred_at, visitor_hash, bot_score, source_event_id | uq(source_event_id); partition by month |
| `partner_referrals` | org_id, code_id, customer_id, family_id, stage, attribution_rule_id, attribution_rule_version, attributed_at, locked, flagged_reason | uq(customer_id) where locked |
| `partner_attribution_rules` | version, rule jsonb, effective_from, status | uq(version) |
| `partner_commission_plans` | code, version, rules jsonb, status ∈ {DRAFT, PUBLISHED, RETIRED}, effective_from | uq(code, version) |
| `partner_commission_plan_assignments` | org_id NULL / tier_id NULL / campaign_id NULL, plan_id, effective_from, effective_to | ix(org_id, effective_from) |
| `partner_commissions` (ledger) | org_id, referral_id, source_event_id, plan_id, plan_version, line_id, entry_type ∈ {ACCRUAL, REVERSAL, ADJUSTMENT}, amount_minor, currency, status, hold_until, approved_at, reverses_id, payout_item_id, inputs_hash | uq(source_event_id, plan_id, plan_version, line_id, entry_type); ix(org_id, status) |
| `partner_notifications` | org_id, user_id, event_type, title, body_safe, deep_link, read_at, created_at | ix(user_id, read_at, created_at desc); partition by month |
| `partner_notification_preferences` | user_id, event_type, channels text[] | pk(user_id, event_type) |
| `partner_notification_deliveries` | notification_id, channel, provider_ref, status, attempts, last_error_code | ix(status) |
| `partner_audit_events` | see §17.2 | partition by month |
| `partner_audit_seals` | partition, window_start, window_end, merkle_root, prev_seal_hash, seal_hash, worm_key | uq(partition, window_start) |
| `outbox_events` | id, aggregate_type, aggregate_id, event_type, payload jsonb, occurred_at, published_at | ix(published_at) where null |
| `inbox_processed` | consumer, event_id, processed_at | pk(consumer, event_id) |
| `idempotency_keys` | org_id, user_id, key, route, request_sha256, response_status, response_body (encrypted), created_at, expires_at | pk(user_id, key) |
| `partner_retention_policies` | data_class, retention_days, action ∈ {DELETE, ANONYMISE}, version | uq(data_class, version) |
| `partner_dsr_requests` | family_id/subject_ref, type ∈ {ACCESS, CORRECTION, DELETION}, target, status, due_at | — |

**P2 tables** (summary):

| Table | Key columns |
|---|---|
| `partner_document_pushes` | org_id, family_id, created_by, category_code, asset_ref, document_type_code, period, context, mime, length, storage_key, manifest jsonb, manifest_sig, status ∈ {DRAFT, UPLOADED, PENDING_CUSTOMER_REVIEW, ACCEPTED, REJECTED, WITHDRAWN, EXPIRED}, decided_at, vault_object_ref |
| `partner_push_wrapped_keys` | push_id, recipient_type ∈ {CUSTOMER, SENDER}, recipient_key_id, hpke_enc, wrapped_dek |
| `partner_workflow_definitions` | org_id NULL/org, code, version, case_type, definition jsonb, status ∈ {DRAFT, PUBLISHED, RETIRED}; uq(org_id, code, version) |
| `partner_cases` | org_id, family_id, case_no, case_type, category_code, asset_ref, assigned_advisor_id, status, priority, purpose_code, target_date, sla_status, completed_at |
| `partner_workflow_runs` | org_id, case_id, definition_id, definition_version, status, started_at, completed_at |
| `partner_case_steps` | org_id, run_id, step_code, sequence, depends_on text[], status, owner_type, owner_ref, target_date, completed_at, evidence_refs jsonb |
| `partner_conversations` / `partner_conversation_participants` / `partner_messages` / `partner_message_receipts` | scope_type ∈ {FAMILY, CASE, SERVICE_REQUEST}, scope_id; message type, body_enc, ref_share_id, edited_at, deleted_at |
| `partner_services` | org_id, service_code, title, description, cities, languages, indicative_fee_minor, status |
| `partner_service_requests` | org_id, family_id, service_code, brief (customer-provided, C2), status |
| `partner_quotes` / `partner_quote_line_items` | service_request_id, version, supersedes_id, fees, tax lines, tijori_fee_minor, scope, deliverables, timeline, assumptions, terms, expires_at, status, sent_hash |
| `partner_orders` | quote_id, quote_hash, amount_minor, status ∈ {CREATED, PAYMENT_PENDING, PAID, IN_PROGRESS, COMPLETED, CANCELLED, REFUNDED} |
| `partner_payments` / `partner_payment_events` | order_id, gateway, gateway_order_id, gateway_payment_id, status, amount_minor, refunded_minor; events: gateway_event_id (uq), type, payload_hash, received_at |
| `partner_payouts` / `partner_payout_items` | org_id, period, gross_minor, tds_minor, net_minor, bank_account_id, status, utr |
| `partner_campaigns` / `partner_campaign_participants` | code, name, audience, starts_at, ends_at, plan_id, landing jsonb, status |
| `partner_training` / `partner_training_progress` / `partner_certifications` | module code/version, content refs, assessment; progress status; certification valid_until |
| `partner_support_tickets` / `partner_support_messages` | category, priority, status, family_id ref only |
| `partner_grievances` / `partner_incidents` | P2 privacy workflows |
| `partner_branding` (P3) | org_id, logo_file_id, landing jsonb, status |

---

## 13. API architecture

### 13.1 Conventions

| Topic | Rule |
|---|---|
| Base | `https://partner.tijori.ai/api/v1`. Paths in this document and in the brief (e.g. `/partner/families`) are relative to the base. |
| Versioning | URL major version (`/v1`). Additive changes are allowed within v1. Breaking changes need `/v2`, with ≥ 6 months of overlap and a `Deprecation` + `Sunset` header on v1 (PRIN-12). |
| Auth | `Authorization: Bearer <access_token>`. Refresh/logout use the cookie + `X-CSRF-Token`. |
| Content | `application/json; charset=utf-8`. Errors use `application/problem+json` (RFC 9457). Timestamps are RFC 3339 UTC. IDs are prefixed strings. |
| Validation | Pydantic strict, `extra="forbid"`. Unknown fields → `422 VALIDATION_FAILED` with `errors[]` (`field`, `code`, `message`). |
| Pagination | `?limit=25&cursor=<opaque>`. Response `{ "data": [...], "page": { "next_cursor": "...", "has_more": true } }`. The cursor is HMAC-signed (`sort_key, id, filter_hash`); a tampered cursor → `400 INVALID_CURSOR`. Max limit 100. No total counts on large lists (counts come from the dashboard). |
| Filtering/sorting | Explicit, whitelisted query params. `sort=-last_interaction_at`. |
| Concurrency | Responses include `ETag: "v<version>"`. PATCH requires `If-Match`; mismatch → `409 CONFLICT_VERSION`. Missing → `428 PRECONDITION_REQUIRED`. |
| Idempotency | `Idempotency-Key` (UUID) is required on the POSTs listed in REQ-SEC-016. Stored 24 h, keyed (user, key); body hash compared. |
| Rate limits | `RateLimit-Limit`, `RateLimit-Remaining`, `RateLimit-Reset` headers. 429 with `Retry-After`. |
| Tracing | `traceparent` is accepted. Each response carries `X-Request-Id`. |
| Caching | API responses default to `Cache-Control: no-store`. |

### 13.2 Error model and codes

```json
{
  "type": "https://docs.tijori.ai/errors/AUTHZ_FORBIDDEN",
  "title": "You do not have permission to perform this action.",
  "status": 403,
  "code": "AUTHZ_FORBIDDEN",
  "request_id": "req_01J…",
  "errors": []
}
```

| HTTP | Code | Meaning |
|---|---|---|
| 400 | `INVALID_CURSOR`, `INVALID_ID_FORMAT` | Malformed input outside schema validation |
| 401 | `AUTH_REQUIRED` | Missing or invalid token |
| 401 | `AUTH_INVALID_CREDENTIALS` | Login failed (uniform) |
| 401 | `AUTH_MFA_REQUIRED`, `AUTH_MFA_INVALID`, `AUTH_CHALLENGE_EXPIRED` | MFA flow |
| 401 | `AUTH_SESSION_EXPIRED`, `AUTH_SESSION_REVOKED` | Session ended (idle, absolute, revoked) |
| 401 | `AUTH_STEP_UP_REQUIRED` | Sensitive action requires recent MFA |
| 403 | `AUTH_ACCOUNT_LOCKED`, `AUTH_EMAIL_UNVERIFIED`, `AUTH_MFA_ENROLMENT_REQUIRED` | Account state |
| 403 | `AUTHZ_FORBIDDEN` | Visible resource, missing capability |
| 403 | `ORG_NOT_ACTIVE`, `AGREEMENT_ACCEPTANCE_REQUIRED` | Org-status gating |
| 403 | `PERMISSION_EXPIRED`, `PERMISSION_REVOKED`, `PERMISSION_NOT_STARTED` | Only on the partner's *own* grant/share routes, where the grant is already known to the caller |
| 403 | `KEY_NOT_AUTHORISED`, `KEY_REVOKED`, `KEY_PENDING_ATTESTATION` | Key-material checks |
| 403 | `TIER_LIMIT_REACHED`, `CERTIFICATION_REQUIRED` | Entitlements |
| 404 | `RESOURCE_NOT_FOUND` | Non-existent **or** not visible (indistinguishable) |
| 409 | `CONFLICT_STATE` | Illegal state transition |
| 409 | `CONFLICT_VERSION` | ETag mismatch |
| 409 | `DUPLICATE_RESOURCE` | Uniqueness (e.g. link already exists) |
| 413 | `PAYLOAD_TOO_LARGE` | Upload limits |
| 422 | `VALIDATION_FAILED` | Field errors |
| 422 | `IDEMPOTENCY_KEY_REUSED` | Same key, different body |
| 422 | `PURPOSE_NOT_ALLOWED`, `DURATION_EXCEEDS_PURPOSE_MAX`, `OPEN_REQUEST_LIMIT_REACHED` | Business validation |
| 428 | `PRECONDITION_REQUIRED` | Missing If-Match / Idempotency-Key |
| 429 | `RATE_LIMITED` | — |
| 503 | `SERVICE_UNAVAILABLE` | Fail-closed dependency failure |

### 13.3 Partner API catalogue (`partner_api`)

Cap = required capability. ★ = step-up. Ⓘ = Idempotency-Key required. Paths are relative to `/api/v1`.

| Method | Path | Cap | Phase | Notes |
|---|---|---|---|---|
| POST | `/partner/auth/login` | public | P1 | → MFA challenge |
| POST | `/partner/auth/mfa/verify` | challenge | P1 | → tokens |
| POST | `/partner/auth/refresh` | cookie + CSRF | P1 | Rotates |
| POST | `/partner/auth/logout` | cookie + CSRF | P1 | |
| POST | `/partner/auth/step-up` | session | P1 | Re-verify MFA |
| POST | `/partner/auth/password/forgot`, `/password/reset` | public | P1 | Uniform 202 |
| POST | `/partner/auth/invitations/accept` | token | P1 | Set password |
| POST | `/partner/auth/mfa/totp/enroll`, `/totp/confirm` | session (enrolment) | P1 | |
| POST | `/partner/auth/mfa/webauthn/register/options`, `/register/verify`, `/authenticate/options` | session / challenge | P1 | |
| DELETE | `/partner/auth/mfa/factors/{id}` | session ★ | P1 | Cannot remove the last factor |
| GET / DELETE | `/partner/auth/sessions`, `/partner/auth/sessions/{id}` | session | P1 | |
| GET / PATCH | `/partner/me` | session | P1 | |
| GET / PUT | `/partner/me/notification-preferences` | session | P1 | |
| POST | `/partner/keys/challenge` | session | P1 | |
| GET / POST | `/partner/keys` | session ★ (POST) | P1 | Register |
| POST | `/partner/keys/{key_id}/revoke` | session ★ | P1 | |
| GET | `/partner/organisation` | org.read | P1 | |
| PATCH | `/partner/organisation` | org.update (+ legal ★) | P1 | |
| GET / POST / PATCH | `/partner/organisation/branches[/{id}]`, `/partner/organisation/teams[/{id}]`, `/teams/{id}/members` | branch.manage / team.manage | P1 | |
| PUT | `/partner/organisation/bank-account` | org.bank.manage ★ | P1 | |
| GET | `/partner/agreements` | org.read | P1 | |
| POST | `/partner/agreements/{template_id}/accept` | org.agreement.accept ★ | P1 | |
| GET | `/partner/onboarding` | org.read | P1 | |
| PATCH | `/partner/onboarding/sections/{section}` | org.update | P1 | |
| POST | `/partner/onboarding/evidence/uploads` | org.update | P1 | Presign |
| POST | `/partner/onboarding/submit` | org.update | P1 | |
| GET | `/partner/team` | user.read | P1 | |
| POST | `/partner/team/invitations` | user.invite Ⓘ | P1 | Tier limit |
| PATCH | `/partner/team/{user_id}` | user.update | P1 | |
| PUT | `/partner/team/{user_id}/roles` | role.assign ★ | P1 | |
| POST | `/partner/team/{user_id}/offboard` | user.offboard ★ Ⓘ | P1 | Reassignment plan |
| POST | `/partner/team/{user_id}/keys/{key_id}/attest` | key.attest ★ | P1 | |
| GET | `/partner/roles` | user.read | P1 | |
| GET | `/partner/dashboard` | dashboard.read | P1 | |
| GET | `/partner/families` | family.read | P1 | Filters per REQ-FAM-002 |
| GET | `/partner/families/{id}` | family.read | P1 | Safe Summary |
| GET / POST | `/partner/families/invitations` | family.invite Ⓘ | P1 | |
| PUT | `/partner/families/{id}/assignment` | family.assign | P1 | |
| GET | `/partner/families/{id}/activity` | family.read | P1 | |
| GET | `/partner/families/{id}/checklist` | checklist.read | P1 | |
| PATCH | `/partner/families/{id}/checklist/items/{item_id}` | checklist.manage | P1 | assign / review |
| POST | `/partner/families/{id}/checklist/items/{item_id}/remind` | checklist.manage | P1 | 1/24 h |
| POST | `/partner/families/{id}/checklist/items/{item_id}/comments` | checklist.manage | P1 | |
| GET | `/partner/readiness/{family_id}` | readiness.read | P1 | |
| GET | `/partner/requests` | request.read | P1 | `?kind=&status=&family_id=` |
| POST | `/partner/requests` | request.create Ⓘ | P1 | |
| GET | `/partner/requests/{id}` | request.read | P1 | |
| PATCH | `/partner/requests/{id}` | request.update | P1 | If-Match; draft edits, close |
| POST | `/partner/requests/{id}/send`, `/cancel` | request.update | P1 | |
| POST | `/partner/requests/{id}/review` | request.review | P1 | Item decisions |
| POST | `/partner/requests/{id}/comments` | request.update | P1 | |
| GET | `/partner/documents/requests` | request.read | P1 | kind=DOCUMENT view |
| POST | `/partner/documents/requests` | request.create Ⓘ | P1 | |
| GET | `/partner/documents/shared` | grant.use | P1 | Shares where the caller is a recipient |
| POST | `/partner/documents/push/prepare` | docpush.create | P2 | |
| POST | `/partner/documents/push` | docpush.create Ⓘ | P2 | |
| GET | `/partner/documents/pushes[/{id}]`, POST `/{id}/withdraw` | docpush.create | P2 | |
| GET | `/partner/shares/{share_id}` | grant.use | P1 | Manifest + presigned GET |
| GET | `/partner/shares/{share_id}/key?key_id=` | grant.use | P1 | Wrapped DEK |
| POST | `/partner/shares/{share_id}/comments` | grant.use (COMMENT) | P1 | |
| POST | `/partner/shares/{share_id}/events` | grant.use | P1 | Client-reported `VIEWED` / `DOWNLOADED` |
| GET | `/partner/permissions` | grant.read (org) / grant.use (own) | P1 | |
| GET | `/partner/permissions/{id}` | as above | P1 | |
| POST | `/partner/permissions/request` | consent.request.create Ⓘ | P1 | Creates consent request |
| GET | `/partner/permissions/requests[/{id}]` | consent.request.create / grant.read | P1 | |
| POST | `/partner/permissions/requests/{id}/cancel` | consent.request.create | P1 | |
| POST | `/partner/permissions/{id}/relinquish` | grant.use | P1 | Partner voluntarily ends own grant |
| GET | `/partner/tasks` | task.read | P1 | |
| POST | `/partner/tasks` | task.manage | P1 | |
| PATCH | `/partner/tasks/{id}` | task.manage | P1 | If-Match |
| GET | `/partner/referrals` | referral.read | P1 | Funnel + list |
| GET / POST | `/partner/referrals/links` | referral.read / referral.manage | P1 | |
| GET | `/partner/referrals/links/{id}/qr?format=svg\|png` | referral.read | P1 | |
| GET | `/partner/commissions` | commission.read | P1 | Ledger list |
| GET | `/partner/commissions/summary` | commission.read | P1 | Dashboard |
| GET | `/partner/notifications`, POST `/partner/notifications/read` | session | P1 | |
| GET | `/partner/events/stream` | session | P1 | SSE (fetch-stream) |
| GET | `/partner/audit` | audit.read | P1 | |
| POST | `/partner/audit/exports` | audit.export ★ Ⓘ | P1 | Async → file |
| GET | `/partner/cases`, POST, GET/PATCH `/{id}`, POST `/{id}/steps/{step}/start\|complete\|block` | case.* | P2 | |
| GET / POST | `/partner/messages?conversation_id=`, `/partner/conversations` | message.* | P2 | |
| GET | `/partner/services`, `/partner/service-requests[/{id}]`, POST `/{id}/accept\|decline` | service.* | P2 | |
| POST | `/partner/quotes` Ⓘ, POST `/partner/quotes/{id}/send\|withdraw\|revise` | quote.manage | P2 | |
| GET | `/partner/orders`, `/partner/payments` | order.read / payment.read | P2 | |
| GET | `/partner/payouts` | payout.read | P2 | |
| GET / POST | `/partner/campaigns`, `/campaigns/{id}/join` | campaign.join | P2 | |
| GET / POST | `/partner/training`, `/training/{id}/progress` | training.read | P2 | |
| GET / POST | `/partner/support/tickets` | support.use | P2 | |
| POST | `/public/partner-applications` | public + Turnstile | P1 | |
| POST | `/public/referrals/click` | Worker HMAC | P1 | Edge only |
| POST | `/public/payments/webhook` | gateway signature | P2 | |

### 13.4 Representative schemas

**Login**

```http
POST /api/v1/partner/auth/login
{ "email": "ca@firm.in", "password": "••••", "turnstile_token": "…" }

200 { "mfa_required": true, "challenge_id": "chl_…", "methods": ["TOTP","WEBAUTHN","RECOVERY_CODE"], "expires_in": 300 }
401 AUTH_INVALID_CREDENTIALS | 403 AUTH_ACCOUNT_LOCKED | 429 RATE_LIMITED | 503 SERVICE_UNAVAILABLE
```

**MFA verify**

```http
POST /api/v1/partner/auth/mfa/verify
{ "challenge_id": "chl_…", "method": "TOTP", "code": "123456" }
200 { "access_token": "eyJ…", "token_type": "Bearer", "expires_in": 600, "session_id": "ses_…", "mfa_enrolment_required": false }
    Set-Cookie: tj_rt=…; HttpOnly; Secure; SameSite=Strict; Path=/api/v1/partner/auth
401 AUTH_MFA_INVALID | AUTH_CHALLENGE_EXPIRED
```

**Me**

```json
GET /partner/me → 200
{ "id": "pus_…", "full_name": "Asha Rao", "email": "asha@firm.in",
  "organisation": { "id": "org_…", "display_name": "Rao & Co", "status": "ACTIVE", "tier": "CERTIFIED_CONTINUITY_PARTNER" },
  "roles": [ { "code": "ADVISOR", "scope_type": "ASSIGNED" } ],
  "capabilities": ["family.read","request.create","consent.request.create","grant.use","task.manage","dashboard.read"],
  "keys": { "this_device": { "key_id": "key_…", "status": "ACTIVE", "fingerprint": "K3F9Q-…" } },
  "session": { "idle_timeout_s": 900, "absolute_expires_at": "…", "step_up_valid_until": null } }
```

`capabilities` is returned for **UI rendering only**. The server re-evaluates every request (PRIN-06).

**Dashboard**

```json
GET /partner/dashboard → 200
{ "generated_at": "2026-10-04T09:00:12Z", "freshness_s": 42,
  "counters": { "assigned_families": 38, "active_clients": 31, "new_referrals_30d": 6, "pending_invitations": 4,
    "onboarding_in_progress": 9, "documents_requested_open": 12, "awaiting_customer_approval": 5, "tasks_due_7d": 7,
    "readiness_improvements_30d": 11, "expiring_permissions_7d": 3, "unread_messages": 0,
    "revenue_this_month_minor": 4500000, "commission_payable_minor": 675000, "currency": "INR" },
  "lists": {
    "todays_follow_ups": [ { "task_id": "tsk_…", "title": "Call re: nominee details", "family": { "id": "fam_…", "display_name": "Mehta Family" }, "due_at": "…" } ],
    "families_needing_attention": [ { "family_id": "fam_…", "display_name": "…", "reason_code": "READINESS_DROPPED", "readiness": 48 } ],
    "recently_approved_permissions": [ { "permission_id": "pgr_…", "family_display_name": "…", "scope_label": "Property › Flat 2B › Insurance", "expires_at": "…" } ],
    "recently_shared_documents": [ { "share_id": "shr_…", "document_type": "INSURANCE_POLICY", "family_display_name": "…", "shared_at": "…" } ],
    "next_best_actions": [ { "action_code": "REQUEST_MISSING_PROPERTY_INSURANCE", "family_id": "fam_…", "label": "Request property insurance details", "cta": { "route": "/families/fam_…/readiness" } } ] } }
```

Counters the user lacks capability for are **omitted**, not zeroed (REQ-DASH-002).

**Families list**

```http
GET /partner/families?advisor_id=pus_…&readiness_lt=60&onboarding_stage=MEMBERS_ADDED&sort=-last_interaction_at&limit=25
200 { "data": [ { "id": "fam_…", "display_name": "Mehta Family", "primary_contact": "R. Mehta", "plan": "FAMILY_PLUS",
   "assigned_advisor": { "id": "pus_…", "name": "Asha Rao" }, "readiness_score": 54, "onboarding_status": "MEMBERS_ADDED",
   "open_tasks": 2, "missing_information_count": 7, "last_interaction_at": "…",
   "next_action": { "code": "FOLLOW_UP_REQUEST", "due_at": "…" },
   "permission_status": "ACTIVE_EXPIRING" } ],
  "page": { "next_cursor": "eyJ…", "has_more": true } }
```

`permission_status` ∈ {`NONE`, `PENDING`, `ACTIVE`, `ACTIVE_EXPIRING`}. Fields excluded by the family's summary scope are returned as `null` with `"redacted": ["plan"]`.

**Family summary** — `GET /partner/families/{id}` → `{ id, display_name, primary_contact, members_count, readiness_score, categories_completed: ["IDENTITY","INSURANCE"], onboarding_status, open_requests, open_cases (P2), active_permissions, link: { origin, since, summary_scope }, redacted: [] }`. **No vault fields.**

**Readiness**

```json
GET /partner/readiness/{family_id} → 200
{ "family_id": "fam_…", "computed_at": "…", "overall": 61,
  "dimensions": { "information": 66, "document": 52, "continuity": 70, "nomination_succession": 40, "emergency": 75, "review_currency": 58 },
  "categories": [ { "code": "PROPERTY", "label": "Property", "score": 62,
      "missing": [ { "item_code": "property.insurance_policy", "label": "Property insurance", "kind": "DOCUMENT" },
                   { "item_code": "property.valuation", "label": "Valuation", "kind": "DOCUMENT" },
                   { "item_code": "property.lawyer_contact", "label": "Lawyer", "kind": "FIELD" },
                   { "item_code": "property.nomination_ref", "label": "Nomination reference", "kind": "FIELD" },
                   { "item_code": "property.tax_receipt_latest", "label": "Latest tax receipt", "kind": "DOCUMENT" } ] } ] }
```

**Create information / document request**

```http
POST /partner/requests            Idempotency-Key: 7d1c…
{ "family_id": "fam_…", "kind": "MIXED", "category_code": "PROPERTY", "asset_ref": null,
  "items": [ { "kind": "FIELD", "field_code": "property.lawyer_contact" },
             { "kind": "DOCUMENT", "document_type_code": "PROPERTY_INSURANCE_POLICY", "period_from": "2025-04-01", "period_to": "2026-03-31", "accepted_formats": ["PDF","JPEG"] } ],
  "purpose_code": "READINESS_REVIEW", "purpose_detail": "Annual continuity review", "due_at": "2026-10-20T18:30:00Z",
  "priority": "NORMAL", "message": "Please share…", "linked_case_id": null,
  "consent": { "permission_types": ["VIEW","COMMENT"], "duration_type": "D30", "recipients": ["pus_…"] } }
201 { "id": "pir_…", "request_no": "REQ-2026-000123", "status": "DRAFT", "version": 1, "items": [ … ] }   ETag: "v1"
422 VALIDATION_FAILED (unknown field_code) | PURPOSE_NOT_ALLOWED | OPEN_REQUEST_LIMIT_REACHED
404 RESOURCE_NOT_FOUND (family not visible) | 403 AUTHZ_FORBIDDEN
```

`POST /partner/documents/requests` accepts the same schema, with `kind` forced to `DOCUMENT` and only DOCUMENT items allowed.

**Patch request** — `PATCH /partner/requests/{id}` with `If-Match: "v3"` and body `{ "due_at"?, "priority"?, "message"?, "status"?: "CLOSED" }`. An illegal transition → `409 CONFLICT_STATE`.

**Review request** — `POST /partner/requests/{id}/review` `{ "items": [ { "item_id": "pri_…", "decision": "ACCEPTED" }, { "item_id": "…", "decision": "NEEDS_CLARIFICATION", "comment": "Policy page 2 missing" } ] }`.

**Consent (permission) request**

```http
POST /partner/permissions/request     Idempotency-Key: …
{ "family_id": "fam_…", "purpose_code": "TAX_FILING", "purpose_detail": "AY 2026-27 ITR",
  "duration_type": "D90", "start_at": null, "recipients": ["pus_…"], "linked_request_id": "pir_…",
  "items": [ { "scope": { "level": "ATTRIBUTE", "category_code": "BANK_ACCOUNTS", "asset_ref": "ast_…", "section_code": "interest", "attribute_code": "fy_interest_total" },
               "permission_types": ["VIEW"] },
             { "scope": { "level": "DOCUMENT", "category_code": "INVESTMENTS", "document_ref": "doc_…" }, "permission_types": ["VIEW","DOWNLOAD"] } ] }
201 { "id": "pcr_…", "status": "PENDING", "expires_at": "…(+14d)", "minimisation_warnings": [] }
422 DURATION_EXCEEDS_PURPOSE_MAX | VALIDATION_FAILED (recipient lacks grant.use / no active key) | 429 RATE_LIMITED
```

Before a request can be sent, each recipient must have at least one `ACTIVE` key. Otherwise → `422` with `errors[].code = RECIPIENT_HAS_NO_ACTIVE_KEY`.

**Permissions list item**

```json
{ "id": "pgr_…", "family": { "id": "fam_…", "display_name": "…" }, "recipient": { "id": "pus_…", "name": "…" },
  "scope": { "level": "DOCUMENT", "category_code": "INVESTMENTS", "label": "Investments › CAS statement FY26" },
  "permission_type": "VIEW", "purpose_code": "TAX_FILING", "start_at": "…", "expires_at": "…",
  "status": "ACTIVE", "time_remaining_s": 604800, "customer_approval_ref": "apr_…", "share_ids": ["shr_…"] }
```

**Share fetch / key**

```json
GET /partner/shares/{share_id} → 200
{ "share_id": "shr_…", "family_id": "fam_…", "grant": { "id": "pgr_…", "permission_types": ["VIEW"], "expires_at": "…", "purpose_code": "TAX_FILING" },
  "download_allowed": false, "manifest": { … §8.4 … }, "manifest_sig": "b64", "issuer_public_key": { "key_id": "ck_…", "suite": "TJ-SHARE-v1", "sig_public_key": "b64" },
  "content_url": "https://s3…X-Amz-Expires=60…", "content_url_expires_at": "…" }
403 PERMISSION_EXPIRED | PERMISSION_REVOKED   (caller is the grant recipient)
404 RESOURCE_NOT_FOUND                        (anyone else)

GET /partner/shares/{share_id}/key?key_id=key_… → 200
{ "wrapped_key_id": "pwk_…", "suite": "TJ-SHARE-v1", "hpke_enc": "b64", "wrapped_dek": "b64", "hpke_info": "b64" }
403 KEY_NOT_AUTHORISED (key not bound to this session device) | KEY_REVOKED
404 RESOURCE_NOT_FOUND (no wrapped key for this device; client shows "pending delivery")
```

**Tasks** — `POST /partner/tasks` `{ title, description?, owner: { type: "PARTNER_USER", id }, family_id?, request_id?, case_id? (P2), asset_ref?, due_at, priority }` → `201 { id, status: "OPEN", version }`. `PATCH` with If-Match: `{ status?, owner?, due_at?, priority?, description? }`.

**Referrals** — `GET /partner/referrals?from=&to=&code_id=` → `{ funnel: { clicks, leads, signups, activations, paid, conversion_rate }, data: [ { referral_id, stage, attributed_at, family_display_name?(only if link ACTIVE), plan_code?, code } ], page }`.

**Commissions** — `GET /partner/commissions/summary` → `{ total_referrals, paid_customers, conversion_rate, revenue_generated_minor, commission_earned_minor, approved_minor, pending_minor, paid_minor, next_payout: { date, estimated_minor } | null, currency }`. `GET /partner/commissions` → ledger entries `{ id, entry_type, amount_minor, status, hold_until, source: { type, occurred_at }, plan: { code, version }, referral_id }`.

**Team** — `GET /partner/team` → `{ data: [ { id, full_name, email, status, roles: [{code, scope_type, scope_label}], branch, teams, last_active_at, mfa_enrolled, active_keys } ] }`. `POST /partner/team/{id}/offboard` `{ reassignments: { families: [{family_link_id, to_user_id}], requests: [...], tasks: [...], cases: [...] }, reason }` → `202 { offboarding_id, status: "COMPLETED" | "BLOCKED", unresolved: [...] }`.

**Audit** — `GET /partner/audit?from=&to=&actor_id=&family_id=&action=&result=` → `{ data: [ { event_id, occurred_at, event_type, actor: { type, id, name, roles }, family?: { id, display_name }, object: { type, id }, action, purpose_code?, permission_id?, result, request_id, device_label?, ip_prefix? } ], page }`. Denied-reason details are not exposed.

**Quotes (P2)** — `POST /partner/quotes` `{ service_request_id, line_items: [{ description, amount_minor }], tax: { rule: "GST_18" }, tijori_fee_minor?, scope, deliverables[], timeline, assumptions[], terms, expires_at }` → `201 { id, version: 1, status: "DRAFT", totals: { subtotal_minor, tax_minor, tijori_fee_minor, total_minor } }`.

**Payments (P2)** — `GET /partner/payments` → `{ data: [ { id, order_id, status, amount_minor, refunded_minor, gateway, paid_at, events: [{type, at}] } ] }`.

### 13.5 Customer-surface API contract (`customer_partner_api`, REQ A-02)

| Method | Path | Purpose | Phase |
|---|---|---|---|
| GET | `/app/partner-links` | Pending and active links with org identity, verification badge and tier | P1 |
| POST | `/app/partner-links/{id}/accept` | `{ summary_scope }` → ACTIVE | P1 |
| POST | `/app/partner-links/{id}/decline`, `/pause`, `/end` | REQ-LINK-004 | P1 |
| GET | `/app/partner-consent-requests[?status=]`, `/{id}` | Includes recipients, keys, endorsements and fingerprints | P1 |
| POST | `/app/partner-shares/prepare` | Presigned PUTs + share_ids | P1 |
| POST | `/app/partner-consent-requests/{id}/decision` Ⓘ | `{ decision: APPROVE\|DENY, items: [{item_id, decision, approved_subset}], approved_expires_at, shares: [{share_id, manifest, manifest_sig, inline_ciphertext?}], wrapped_keys: [{share_id, grant_item_id, recipient_key_id, hpke_enc, wrapped_dek, hpke_info}], approval_sig }` | P1 |
| POST | `/app/partner-permissions/{id}/revoke` | Immediate | P1 |
| GET | `/app/partner-permissions` | Active and historical grants | P1 |
| GET | `/app/partner-access-log` | REQ-AUD-007 | P1 |
| GET / POST | `/app/partner-rewrap-requests`, `/{id}/complete` | §8.8 | P1 |
| GET | `/app/partner-requests[/{id}]`; POST `/{id}/viewed`, `/{id}/respond` | Requests addressed to the family | P1 |
| GET / POST | `/app/partner-document-pushes[/{id}]`, `/{id}/accept`, `/{id}/reject` | P2 | P2 |
| GET / POST | `/app/partner-quotes/{id}`, `/accept`, `/reject`, `/clarify` | P2 | P2 |
| POST | `/app/partner-tasks/{id}/complete` | Customer-owned tasks | P2 |

Authorisation on this surface: a customer token (core-issued, `aud=customer`); `family_id` is taken from the token's family membership; RLS uses `app.family_id`. Decisions require an approver role (REQ-CONS-009) and a recent customer re-authentication (≤ 5 min), using the core platform's step-up mechanism.

### 13.6 Admin API (`admin_partner_api`) — Tijori staff only

`GET /admin/partners/organisations[?status=]`, `GET /{id}`, `POST /{id}/review/start`, `POST /{id}/review/request-info`, `POST /{id}/approve`, `POST /{id}/reject`, `POST /{id}/activate`, `POST /{id}/suspend`, `POST /{id}/reinstate`, `POST /{id}/terminate`, `PUT /{id}/tier`, `PUT /{id}/commission-plan`, `PATCH /verifications/{id}`, `POST /{id}/training-attestation`, `CRUD /tiers`, `/commission-plans`, `/attribution-rules`, `/onboarding-templates`, `/purposes`, `/agreement-templates`, `/workflow-definitions` (P2), `POST /commissions/{id}/hold|release|approve`, `GET /audit`.

Admin actions require admin-realm MFA and Cloudflare Access, and they are audited with `actor_type=ADMIN`. **No admin endpoint can read share ciphertext keys, or act as a partner user** (PRIN-07).

**Implemented in M2 (2026-10-05):**
- **Tokens.** ES256 JWTs from the admin IdP, verified against `TJ_ADMIN_JWKS` with `aud=admin` and the configured issuer. `amr` must contain `mfa`, the lifetime is at most 1 h, and an unknown `kid` is rejected. If the surface is not configured it returns 503 (fail closed).
- **Roles** (token `roles` claim):
  - `PARTNER_REVIEWER`: review, request info, approve, reject, reopen, activate, verifications, evidence, training attestation.
  - `PARTNER_COMPLIANCE`: everything the reviewer can do, plus suspend, reinstate, terminate and agreement templates.
  - `PARTNER_FINANCE`: tiers and tier assignment.
  - Unknown roles grant nothing.
- **Database.** The surface uses the `admin_partner_app` role. That role has an `admin_read` RLS policy, valid only when `app.surface = 'admin'`, on organisations, applications, verifications, agreements, bank accounts (public columns only), users, role assignments and files. Writes still set `app.org_id`, so the tenant policy applies.
- **Isolation (PRIN-07).** The admin role has no grants on `partner_user_keys`, `partner_key_pairings` or `partner_key_challenges`. An import-linter contract keeps admin code from importing the keys module, and a route-inventory test checks the admin process.
- **Deferred.** `PUT /{id}/commission-plan` arrives with commission plans (T-119); until then approval checks verifications, agreements and the tier. Template creation (`POST /agreement-templates`) creates a DRAFT; `POST /agreement-templates/{id}/publish` publishes it.

---

## 14. Event model

### 14.1 Envelope

```json
{ "id": "evt_01J…", "type": "partner.grant.revoked", "version": 1, "occurred_at": "…", "producer": "partner_api",
  "org_id": "org_…", "family_id": "fam_…", "aggregate": { "type": "permission", "id": "pgr_…", "version": 4 },
  "actor": { "type": "CUSTOMER", "id": "cus_…" }, "trace_id": "…",
  "data": { "reason": "CUSTOMER_REVOKED", "share_ids": ["shr_…"], "recipient_user_id": "pus_…" } }
```

The payload contains **IDs and codes only, never plaintext or secrets**. Schemas are kept in `backend/app/events/schemas/*.json`. Versions are additive, and consumers tolerate unknown fields.

### 14.2 Transport

- Producers insert into `outbox_events` in the business transaction.
- The relay (leader via `pg_try_advisory_lock`) polls with `FOR UPDATE SKIP LOCKED` (batch 500), publishes to the topic exchange `tijori.partner` with routing key = `type`, and uses publisher confirms before marking `published_at`.
- Consumers use per-consumer quorum queues with a DLX → `<queue>.dlq`. Retries are 5 attempts with exponential backoff (1 s → 5 min) via delayed retry queues.
- Idempotency: `inbox_processed(consumer, event_id)` is inserted in the consumer's transaction.
- Ordering: not guaranteed. Consumers check `aggregate.version` against the projection version and ignore stale events.

### 14.3 Catalogue

| Event | Producers | Consumers |
|---|---|---|
| `partner.org.submitted / approved / activated / suspended / reinstated / terminated` | onboarding, admin | notifications, referrals (issue codes), revocation orchestrator, commissions (stop accrual) |
| `partner.user.invited / activated / roles_changed / offboarded` | team | notifications, projections, revocation orchestrator |
| `partner.key.registered / attested / revoked` | keys | notifications (security), shares (rewrap queue) |
| `partner.link.created / activated / paused / ended / assigned` | families, consents (customer) | checklists, projections, notifications, revocation orchestrator |
| `partner.request.created / sent / viewed / responded / reviewed / closed` | requests | projections, notifications, dashboard |
| `partner.consent.requested / approved / partially_approved / denied / expired / cancelled` | consents | notifications, projections |
| `partner.grant.created / expiring / expired / revoked` | grants | notifications, SSE fan-out, shares (key status), projections, lifecycle (ciphertext deletion) |
| `partner.share.key_released / integrity_failure` | shares | metrics, security alerts |
| `partner.task.created / updated / due / overdue` | tasks, scheduler | notifications, projections |
| `partner.referral.click / lead / signup / activation / payment / subscription / renewal` | referrals | commissions, projections |
| `partner.commission.accrued / approved / reversed / paid` | commissions | notifications, dashboard |
| `partner.case.* / step.*`, `partner.push.*`, `partner.quote.*`, `partner.payment.*`, `partner.message.created` | P2 modules | notifications, commissions, projections, grants (case completion) |
| `core.*` (§3.4) | core platform | checklists, readiness, referrals, commissions, projections |

### 14.4 Real-time to clients

**Implemented in M4b (2026-10-07):** streams are read with `fetch` (the bearer token goes in a header, never a URL), carry only `u:{caller}`, heartbeat every 25 s, re-check the session every 60 s, and end after 15 minutes so the client reconnects with a fresh token. Without Redis the endpoint answers 503 and clients poll. Notification templates are a code registry with allow-listed parameters, not MJML files (no renderer exists yet). Next-best-action conditions are a bounded JSON form over snapshot fields rather than CEL (`app/modules/dashboard/nba.py`). Dashboard queries run one after another in a single transaction, not in parallel.

A `notifications` consumer writes to Redis Pub/Sub channels `u:{user_id}`. API nodes hold SSE streams (`/partner/events/stream`, heartbeat 25 s) and forward the messages: `notification`, `access.revoked {share_ids, permission_ids}` and `session.revoked`. If Redis is down, SSE degrades, and clients poll `/partner/notifications` every 60 s. Security is unaffected, because the server enforces revocation on every request.

---

## 15. State machines

Transitions not shown are illegal (`409 CONFLICT_STATE`). Each transition writes an audit event.

### 15.1 Partner organisation (REQ-ONB-002)

```mermaid
stateDiagram-v2
  [*] --> DRAFT
  DRAFT --> SUBMITTED: owner submits (validation passes)
  SUBMITTED --> UNDER_REVIEW: admin starts review
  UNDER_REVIEW --> ADDITIONAL_INFO_REQUIRED: admin requests info
  ADDITIONAL_INFO_REQUIRED --> SUBMITTED: owner resubmits
  UNDER_REVIEW --> APPROVED: admin approves (verifications + agreement + commercial)
  UNDER_REVIEW --> REJECTED: admin rejects
  APPROVED --> ACTIVE: admin activates (training satisfied)
  ACTIVE --> SUSPENDED: admin suspends
  SUSPENDED --> ACTIVE: admin reinstates
  ACTIVE --> TERMINATED: admin terminates
  SUSPENDED --> TERMINATED: admin terminates
  REJECTED --> DRAFT: admin reopens (optional)
  TERMINATED --> [*]
```

### 15.2 Verification

`PENDING → IN_REVIEW → VERIFIED | REJECTED`. `VERIFIED → EXPIRED` (credential expiry date), and `EXPIRED → PENDING` on resubmission. A legal-identity change sets `VERIFIED → PENDING` (REQ-ORG-006).

### 15.3 Family link

```mermaid
stateDiagram-v2
  [*] --> PENDING_CUSTOMER_ACCEPTANCE: partner invites / referral / Tijori assigns
  [*] --> ACTIVE: customer-initiated (CUSTOMER_INVITED)
  PENDING_CUSTOMER_ACCEPTANCE --> ACTIVE: family accepts
  PENDING_CUSTOMER_ACCEPTANCE --> ENDED: family declines / invite expires (30d) / partner cancels
  ACTIVE --> PAUSED: family pauses
  PAUSED --> ACTIVE: family resumes
  ACTIVE --> ENDED: family ends / org terminated / admin
  PAUSED --> ENDED
  ENDED --> [*]
```

**Implemented in M3 (2026-10-06):**
- **One writer.** `app/modules/families/links.py` is the only writer of link status.
- **Extra transitions.** It adds two transitions the diagram implies:
  - `PENDING → ENDED` by the partner (`cancel`, withdrawing its own invitation);
  - `PAUSED → ACTIVE` (`resume`).
- **Unbound invitations.** A link to someone who is not yet a customer has no `family_id` until they sign up and claim it. The claim runs through the `SECURITY DEFINER` function `tj_claim_family_link`, is single-use and expires after 30 days.
- **Partner-facing IDs.** Partners address families by their **link** ID (`lnk_…`), never the core family ID, so two organisations serving the same family cannot correlate it. This is a deviation from the `fam_…` examples in §13.4.

**Implemented in M4 (2026-10-06):** requests follow the diagram below (`app/modules/requests/state_machine.py`). Sending a request creates its consent request in the same transaction, using the `consent_options` stored with the draft (a column added for this): one attribute-level item per requested field, plus one category- or asset-level item for documents, which the family narrows to the documents it picks. Closing needs every item ACCEPTED or WAIVED and never revokes grants. A new `GET /partner/catalog` gives composers the schema codes and the organisation's purposes.

### 15.4 Information / document request (REQ-IREQ-002)

```mermaid
stateDiagram-v2
  [*] --> DRAFT
  DRAFT --> SENT: partner sends
  DRAFT --> CANCELLED
  SENT --> VIEWED: customer opens
  SENT --> CANCELLED
  VIEWED --> PARTIALLY_COMPLETED: some items responded
  VIEWED --> SUBMITTED: all items responded
  PARTIALLY_COMPLETED --> SUBMITTED: remaining responded or waived
  SUBMITTED --> REVIEWED: partner reviews (mixed outcomes)
  SUBMITTED --> ACCEPTED: all items accepted
  SUBMITTED --> NEEDS_CLARIFICATION
  REVIEWED --> NEEDS_CLARIFICATION
  REVIEWED --> ACCEPTED
  NEEDS_CLARIFICATION --> SUBMITTED: customer responds
  ACCEPTED --> CLOSED
  REVIEWED --> CLOSED
  VIEWED --> CANCELLED
  PARTIALLY_COMPLETED --> CANCELLED
  CLOSED --> [*]
  CANCELLED --> [*]
```

### 15.5 Consent request and grant

```mermaid
stateDiagram-v2
  state ConsentRequest {
    [*] --> DRAFT
    DRAFT --> PENDING: sent
    PENDING --> APPROVED: all items approved
    PENDING --> PARTIALLY_APPROVED: subset approved
    PENDING --> DENIED
    PENDING --> EXPIRED: 14d unanswered
    PENDING --> CANCELLED: partner cancels
  }
  state Grant {
    [*] --> SCHEDULED: start_at > now
    [*] --> ACTIVE: start_at <= now
    SCHEDULED --> ACTIVE: time
    ACTIVE --> EXPIRED: expires_at
    ACTIVE --> REVOKED: customer / partner relinquish / case end / offboarding / org suspend-terminate / link end
    SCHEDULED --> REVOKED
  }
```

An org **suspension** does not revoke grants. The PDP denies them while the org is suspended. **Termination** revokes them.

### 15.6 Case (P2, REQ-CASE-002)

```mermaid
stateDiagram-v2
  [*] --> NEW
  NEW --> ASSESSMENT
  NEW --> CANCELLED
  ASSESSMENT --> IN_PROGRESS
  ASSESSMENT --> WAITING_FOR_CUSTOMER
  IN_PROGRESS --> WAITING_FOR_CUSTOMER
  IN_PROGRESS --> WAITING_FOR_PARTNER
  IN_PROGRESS --> WAITING_FOR_INSTITUTION
  IN_PROGRESS --> BLOCKED
  WAITING_FOR_CUSTOMER --> IN_PROGRESS
  WAITING_FOR_PARTNER --> IN_PROGRESS
  WAITING_FOR_INSTITUTION --> IN_PROGRESS
  BLOCKED --> IN_PROGRESS
  IN_PROGRESS --> COMPLETED: all required steps COMPLETED/SKIPPED
  ASSESSMENT --> CANCELLED
  IN_PROGRESS --> CANCELLED
  BLOCKED --> CANCELLED
  WAITING_FOR_CUSTOMER --> CANCELLED
  COMPLETED --> [*]
  CANCELLED --> [*]
```

### 15.7 Task

`OPEN → IN_PROGRESS → WAITING → IN_PROGRESS → COMPLETED`. `OPEN | IN_PROGRESS | WAITING → CANCELLED`. `OPEN → COMPLETED` is allowed. `COMPLETED` → `OPEN` (reopen) is allowed within 7 days by the owner or a creator with task.manage.

### 15.8 Quote (P2)

`DRAFT → SENT → {ACCEPTED, REJECTED, CLARIFICATION_REQUESTED, EXPIRED, WITHDRAWN}`. From `CLARIFICATION_REQUESTED`, the partner either revises (creating a new version, which moves the old one to `SUPERSEDED`) or the quote expires. `SENT → SUPERSEDED` happens on revise.

### 15.9 Payment (P2)

```mermaid
stateDiagram-v2
  [*] --> PENDING
  PENDING --> AUTHORISED
  PENDING --> PAID
  PENDING --> FAILED
  AUTHORISED --> PAID: captured
  AUTHORISED --> FAILED: auth expired/voided
  PAID --> PARTIALLY_REFUNDED
  PAID --> REFUNDED
  PARTIALLY_REFUNDED --> REFUNDED
```

### 15.10 Commission ledger entry

`PENDING → APPROVED → PAID`. `PENDING | APPROVED → ON_HOLD → PENDING | APPROVED`. `PENDING | APPROVED → REVERSED` (with a reversal entry). A `PAID` entry is never reversed in place; a negative adjustment entry is created instead.

### 15.11 Document push (P2)

`DRAFT → UPLOADED → PENDING_CUSTOMER_REVIEW → ACCEPTED | REJECTED | EXPIRED (30 d)`. `PENDING_CUSTOMER_REVIEW → WITHDRAWN` (partner).

### 15.12 Service request (P2)

`REQUESTED → BRIEFED → ACCEPTED | DECLINED`. `ACCEPTED → QUOTED → QUOTE_ACCEPTED → PAYMENT_PENDING → IN_PROGRESS → COMPLETED`. Any non-terminal state → `CANCELLED`.

### 15.13 Partner user

`INVITED → ACTIVE` (invite accepted + MFA). `ACTIVE ↔ LOCKED` (lockout, or time/admin unlock). `ACTIVE → DISABLED → ACTIVE`. `ACTIVE | DISABLED → OFFBOARDED` (terminal).

---

## 16. Caching model

| Item | Layer | TTL | Key / invalidation | Notes |
|---|---|---|---|---|
| Static SPA assets | Cloudflare edge + browser | `no-cache` (revalidate by ETag) | ETag | Flutter web output is not content-hashed, so every file revalidates on load (corrected 2026-10-04 during T-019). Long-lived caching needs a hashing post-build step (future optimisation). |
| Role → capabilities, user role assignments, visible family IDs | Redis | 10 min / 10 min / 60 s | Version-keyed (§7.8) | Never authoritative |
| Dashboard aggregate | Redis | 60 s | `dash:{user_id}:{authz_versions}`; invalidated by projection events for that org | REQ-DASH-005 |
| Family list pages | **Not cached**; served from the `partner_family_snapshots` projection | — | Projection updated by events (≤ 5 s lag) | Index-backed |
| Category schemas, purposes, tiers, rule documents | In-process LRU | 5 min | Version-keyed | Immutable versions |
| Readiness snapshot | Redis | 5 min | `rdy:{family_id}:{computed_at}`; invalidated on `core.readiness.updated` | |
| Rate-limit counters | Redis | Window | Sliding window (GCRA) | Auth endpoints fail closed if Redis is down; others fall back to a per-node limiter |
| Session, grants, wrapped keys, key status | **Never cached** | — | — | ADR-03 |
| Client: API JSON | Memory only (Riverpod) | Screen lifetime | Purged on logout / revocation | No `localStorage` for data. Only UI preferences (theme, table density) in `localStorage`. |
| Client: decrypted plaintext | Memory only (`PlaintextVault`) | ≤ session | §8.11 | |

---

## 17. Audit architecture

### 17.1 Write path

```mermaid
flowchart LR
  H[Request handler] -->|same TX| AE[(partner_audit_events<br/>monthly partition)]
  H -->|denials: separate short TX| AE
  AE --> SEAL[seal worker every 5 min:<br/>Merkle root of window,<br/>chained to previous seal]
  SEAL --> AS[(partner_audit_seals)]
  SEAL --> WORM[(S3 audit-worm<br/>Object Lock COMPLIANCE<br/>retention 8y)]
  AE --> EXP[nightly export: Parquet<br/>partitioned by org/day → WORM]
  AE --> Q[audit query API<br/>org-scoped, RLS]
```

- `AuditWriter.record(ctx, event_type, object, action, result, purpose?, permission_id?, details?)`. `details` passes through `redaction.scrub()`: a deny-list of key patterns (`password`, `otp`, `code`, `secret`, `token`, `private`, `dek`, `wrapped`, `ciphertext`, `content`, `pan`, `aadhaar`, `account_no`), an allow-list of value types, and a max length (REQ-AUD-003).
- **Grant use** (share metadata or key release) writes audit in the same transaction. If the audit insert fails, the response is `503` and no material is returned ("no audit, no access").
- Denials are written in their own transaction, so the audit survives the rolled-back business transaction. If that write fails, it is logged to stderr as a structured alert and counted in the metric `audit_write_failures_total`.

### 17.2 `partner_audit_events` schema

```sql
CREATE TABLE partner_audit_events (
  id uuid NOT NULL, occurred_at timestamptz NOT NULL, event_type text NOT NULL,
  actor_type text NOT NULL,            -- PARTNER_USER | CUSTOMER | ADMIN | SYSTEM | ANONYMOUS
  actor_id uuid, org_id uuid, actor_roles text[], family_id uuid,
  object_type text, object_id uuid, action text NOT NULL, purpose_code text, permission_id uuid,
  session_id uuid, device_id uuid, ip_prefix inet, ip_enc bytea, ua_hash bytea, risk_score smallint,
  result text NOT NULL,                -- ALLOWED | DENIED | FAILED
  reason_code text, request_id text, details jsonb,
  row_hash bytea NOT NULL,             -- sha256(canonical row)
  PRIMARY KEY (id, occurred_at)
) PARTITION BY RANGE (occurred_at);
-- indexes per partition: (org_id, occurred_at desc), (family_id, occurred_at desc), (actor_id, occurred_at desc), (permission_id)
-- privileges: INSERT + SELECT only for app roles; no UPDATE/DELETE grants; purge via partition drop by retention job (privileged role)
```

The full IP address is encrypted (`ip_enc`, KMS) for investigations. Query APIs show only `ip_prefix` (/24 or /48).

**Implemented in M6a (2026-10-09):**

- **Seals.** Seals cover five-minute windows across all organisations. A window is sealed two minutes after it closes, so in-flight transactions have committed. The verifier recomputes each row's hash from its content, so editing a row is caught, not only deleting one.
- **Seal storage.** Each seal is stored in `partner_audit_seals` and in the WORM bucket. The `ObjectStore` port gained `write(..., retain_until=)`, which sets Object Lock COMPLIANCE retention.
- **Exports.** Partner exports are CSV built by the worker, with a watermark header and formula-injection-safe cells.
- **Deviation: WORM copy format.** The nightly WORM copy is JSON lines per organisation and day, not Parquet.
- **Share access audit.** Share access now records `permission_id` and `purpose_code`, the grant it used (REQ-PRIV-001).
- **Customer access log.** The customer surface reads its family's audit rows through a dedicated `customer_family_read` policy.

---

## 18. Privacy architecture

### 18.1 Data classification

| Class | Examples | Controls |
|---|---|---|
| C0 Public | Partner public profile, service catalogue | — |
| C1 Internal | Metrics, config | Access control |
| C2 Confidential | Partner org/user data, family safe summary, request metadata, grants metadata, audit | RLS, encryption at rest, minimised logs |
| C3 Restricted | PAN/GSTIN, bank details, TOTP secrets, invitation contacts, full IPs | Field-level encryption (KMS), masked display, step-up to change, restricted roles |
| C4 Zero-knowledge | Vault values, documents, projections | Client-side encryption only; the server never holds plaintext or keys |

### 18.2 Consent and purpose ledger

The ledger consists of `partner_family_links` (summary consent), `partner_consent_requests` + items (asks), `partner_permissions` + `partner_permission_events` (grants and lifecycle) and `partner_audit_events` (uses). Together they answer, per family: *who, what scope, why, how long, approved by whom, when withdrawn, every use* (REQ-PRIV-001/003, REQ-AUD-007).

### 18.3 Data-subject and partner obligations

- **Withdrawal**: one-tap revoke in the customer app (REQ-PRIV-002) → §8.7.
- **Correction/deletion** of partner-held metadata (invitation contacts, notes): via `partner_dsr_requests`, with an admin workflow and SLA tracking (REQ-PRIV-008).
- **Partner obligations** (DPA, REQ-ONB-006): confidentiality, purpose limitation, minimisation, incident notification, deletion/retention, subprocessor restrictions. Acceptance is recorded with a document hash. Offboarding produces an attestation checklist (REQ-OFF-005).
- **Minimisation UX**: the consent composer defaults to attribute/document level, shows warnings for CATEGORY or FAMILY scope, and caps durations by purpose (REQ-PRIV-009).
- **Grievances and incidents** (P2): `partner_grievances` and `partner_incidents`, with SLA timers and a notification-deadline configuration. Deadlines are configured, not hard-coded, pending counsel (Q-05).

### 18.4 Retention schedule (defaults; configurable; subject to legal review)

| Data class | Default retention | Action |
|---|---|---|
| Audit events | 8 years | Partition drop after WORM copy is verified |
| Grants metadata + history, consent requests | 8 years after end | Retain |
| Revoked/expired share ciphertext (projections, share copies) | 24 hours after revocation/expiry | Delete object + envelope status DELETED |
| Rejected/expired pushes | 24 h / 30 d | Delete |
| Referral click events | Raw 90 days; aggregates 8 years | Delete raw |
| Notifications | 13 months | Delete |
| Ended family-link invitation contacts | 90 days after end | Anonymise |
| Sessions, refresh tokens, challenges | 90 days after expiry | Delete |
| Idempotency keys | 24 hours | Delete |
| Offboarded user PII | Retained while audit references; name kept, contact anonymised after 1 year | Anonymise |

A retention worker runs nightly. Each purge is itself audited (count only).

**Implemented in M6a (2026-10-09):**

- **Purge function.** Purges run through `tj_retention_purge(class, cutoff)`. It is a SECURITY DEFINER function owned by the NOLOGIN role `partner_retention`, which is created with the other roles in `infra/local/init.sql` and in deployment provisioning. The function refuses any cutoff inside the policy period.
- **Referral clicks.** Raw clicks are rolled into `partner_referral_click_daily` before deletion.
- **Share ciphertext.** It is deleted once every grant on the share has ended and the retention period has passed. The envelope is then marked DELETED.
- **Audit partitions.** These are never dropped automatically in P1. The job reports how many sealed, verified and WORM-copied windows are past retention.

---

## 19. Frontend architecture (Flutter Web)

### 19.1 Structure

```
frontend/
  pubspec.yaml  analysis_options.yaml (strict + custom lints)  .fvmrc
  lib/
    main.dart                     # ensureSemantics(), ProviderScope, router
    app/ router.dart  shell.dart  guards.dart  env.dart
    core/
      api/ (generated from OpenAPI: openapi-generator dart-dio; wrapped by ApiClient with auth/refresh/idempotency/ETag interceptors)
      auth/ session_controller.dart  idle_timer.dart  step_up.dart  webauthn_interop.dart
      crypto/ tj_crypto.dart  hpke_interop.dart  key_store_indexeddb.dart  plaintext_vault.dart  worker_bridge.dart
      events/ sse_client.dart (fetch streaming, Authorization header)
      errors/ problem.dart  error_mapper.dart
      telemetry/ otel_web.dart (no PII)
    design_system/ tokens.dart theme.dart typography.dart
      components/ tj_button tj_text_field tj_select tj_date_field tj_table (paged, sortable, keyboard) tj_card tj_status_chip
                  tj_empty_state tj_error_state tj_denied_state tj_skeleton tj_dialog tj_toast tj_tabs tj_nav_rail tj_stat_tile
                  tj_scope_label tj_grant_banner tj_fingerprint tj_watermark
    features/
      auth/ onboarding/ dashboard/ families/ family_detail/ readiness/ checklist/ requests/ documents/ permissions/
      shares_viewer/ tasks/ referrals/ commissions/ team/ organisation/ audit/ settings/ notifications/ support/
      (P2: cases/ messages/ services/ quotes/ orders/ campaigns/ training/ payouts/)
      each: data/ (repository over ApiClient), application/ (Riverpod notifiers), presentation/ (screens, widgets)
  web/ index.html (no inline script; bootstrap via flutter_bootstrap.js) js/tj-hpke.<hash>.js js/tj-crypto-worker.js js/pdfjs/
  js/ (package.json, lockfile, rollup config for the HPKE bundle — reproducible build)
  test/ (unit, widget, golden)  integration_test/
e2e/ (Playwright TypeScript; relies on Flutter semantics labels)
```

**Build**: `flutter build web --release --wasm --no-web-resources-cdn --pwa-strategy=none --source-maps` (source maps uploaded to Sentry, not served). If wasm is not supported by the browser, CanvasKit is used. All assets are self-hosted, so CSP allows only `'self'`.

### 19.2 Client security rules

1. Access token in memory only. Silent refresh happens 60 s before expiry via the cookie. Multi-tab: refresh is serialised with the Web Locks API (`navigator.locks`). The tab holding the lock refreshes and posts the new access token to other tabs over a same-origin `BroadcastChannel`. No rotation grace window is needed, so refresh-reuse detection (REQ-AUTH-011) stays strict.
2. The idle timer (activity events) shows a warning at T-60 s, then logs out locally and calls logout.
3. Route guards hide navigation for missing capabilities (UX only). 401/403/404 responses from the server are always rendered appropriately, regardless of guard state.
4. No `HtmlElementView` with untrusted HTML. All user text is rendered as plain `Text`. Links are validated against an allow-list of schemes (`https`, `mailto`, `tel`).
5. The sensitive-pattern guard for messages (P2) and request free text warns on PAN, Aadhaar and account-number patterns.
6. Telemetry sends route templates (`/families/:id`), never IDs with names, and never payloads.

### 19.3 Navigation (REQ-UX-001)

```
Dashboard
Clients        ▸ Families · Onboarding · Readiness
Work           ▸ Requests · Documents · Tasks · Cases (P2) · Messages (P2)
Services (P2)  ▸ Service Requests · Quotes · Orders
Growth         ▸ Referrals · Campaigns (P2) · Marketing Assets (P1: referral link, QR, approved collateral)
Revenue        ▸ Earnings · Commissions · Payouts (P2)
Organisation   ▸ Team · Roles · Branches
Compliance     ▸ Permissions · Audit Logs · Agreements
Training (P2)
Support        (P1: contact page; P2: tickets/chat)
Settings       ▸ Profile · Security (MFA, sessions, devices/keys) · Notifications
```

Route map (go_router): `/dashboard`, `/families`, `/families/:id/(overview|readiness|requests|documents|tasks|cases|services|messages|permissions|activity|billing)`, `/onboarding-checklists`, `/readiness`, `/requests[/:id|/new]`, `/documents/(requests|shared|pushes)`, `/shares/:id`, `/tasks`, `/referrals`, `/marketing-assets`, `/revenue/(earnings|commissions|payouts)`, `/org/(team|roles|branches)`, `/compliance/(permissions|audit|agreements)`, `/settings/(profile|security|notifications)`, `/support`, `/onboarding` (partner onboarding wizard).

### 19.4 Design system

| Token | Value | Use |
|---|---|---|
| `color.primary` | `#1D4ED8` (blue 700) | Primary actions, links (contrast 6.7:1 on white) |
| `color.primaryStrong` | `#1E3A8A` | Headers, active nav |
| `color.ink` | `#0F172A` | Body text (17:1) |
| `color.inkMuted` | `#475569` | Secondary text (7.5:1) |
| `color.surface` | `#FFFFFF`; `surfaceAlt` `#F6F8FB`; `border` `#DCE3EC` | |
| `color.success` | `#166534`; `warning` `#92400E`; `danger` `#B91C1C`; `info` `#1D4ED8` | Status chips: text + icon + tinted background |
| Typography | Self-hosted **Inter** (variable). Body 16/24, table 15/22, label 14/20 (minimum for non-body), H1 28/36, H2 22/30, H3 18/26 | Readable for users aged 40+ |
| Spacing | 4-pt scale; page gutter 32 px desktop, 16 px mobile | |
| Targets | Min 44×44 px; table row height 52 px (comfortable) / 44 px (compact) | REQ-UX-002 |
| Motion | 150 ms ease-out for state changes only; respect `prefers-reduced-motion` | REQ-UX-003 |
| Dark mode | Not in P1 (enterprise default light). Tokens are structured to allow it later. | |

Status chips map one-to-one from API enums via a single `StatusPresenter` table (label, icon, tone). No widget hard-codes status semantics.

**Grant banner** (REQ-UX-008): every data view shows "Shared by Mehta Family for *Tax filing* · View only · expires in 6 days". If expiry is under 24 h, the banner switches to the warning tone.

**Workflow rendering** (P2, REQ-WF-004): the `CaseStepsView` renders from the definition JSON (step label, owner, evidence requirements). It has no `switch (caseType)` anywhere, enforced by a custom lint rule.

---

## 20. Failure modes (fail closed)

| Dependency / condition | Behaviour | Requirement |
|---|---|---|
| PostgreSQL unavailable | All authenticated APIs → 503. Login → 503. No cached authz decisions are used. | REQ-AUTHZ-006 |
| PgBouncer pool exhausted | 503 after a 2 s acquire timeout; alert | |
| Redis unavailable | AuthZ continues from PG (slower). Auth endpoints' rate limiting fails closed (503). Other endpoints use a per-node token-bucket fallback. Dashboard computed live with a 3 s timeout, else 503 for the dashboard only. SSE degrades to polling. | REQ-AUTHZ-007 |
| RabbitMQ unavailable | Outbox accumulates; business writes continue. Notifications are delayed. Alert on outbox lag > 5 min. | REQ-SCAL-004 |
| Core platform port timeout | Summary/readiness → 503 for that call (no stale vault-derived data). Consent creation that needs the category schema → 503. | |
| KMS unavailable | Operations needing C3 decrypt/encrypt (bank details, TOTP verify) → 503. Login MFA fails closed. | |
| S3 unavailable | Share content_url issuance → 503. No fallback to inline. | |
| Audit write failure on grant use | No key material returned; 503 | §17.1 |
| Wrapped-key binding mismatch | 404 + high-severity alert | REQ-ZK-006 |
| Unknown crypto suite | 422 on upload; 404 on retrieval + alert | REQ-ZK-010 |
| Clock skew > 2 s on a node | Health check fails; node removed (grant expiry correctness) | REQ-GRANT-004 |
| PDP exception | 503, audited `PDP_ERROR` | REQ-AUTHZ-006 |
| Org status read fails | 503 | REQ-REV-004 |
| Payment webhook signature invalid | 401; no state change; alert on spikes | REQ-PAY-002 |
| KYC provider down | Verification stays PENDING; retried with backoff; never auto-VERIFIED | REQ-ONB-003 |
| AV scanner down | Files remain PENDING (unusable); never served | REQ-ONB-011 |
| Commission worker error | Message → DLQ after retries; `commission_processing_failures_total` alert; no partial ledger writes (TX) | REQ-OBS-001 |

Fault-injection tests (Toxiproxy in CI integration stage) verify each row (REQ-TEST-006).

---

## 21. Security threat model

Method: STRIDE per trust boundary, plus abuse cases. Each threat maps to controls and tests.

| ID | Threat | STRIDE | Mitigations | Verification |
|---|---|---|---|---|
| TH-01 | Credential stuffing / brute force | S | Argon2id, lockout, rate limits, Turnstile, breached-password check, mandatory MFA, risk engine | Rate-limit + lockout tests; ZAP |
| TH-02 | Session hijack / token theft | S, E | Memory-only access tokens (10 min), HttpOnly SameSite=Strict refresh, rotation + reuse detection, device binding of key retrieval, idle/absolute timeouts | Reuse-detection tests |
| TH-03 | XSS → token or key misuse | T, I, E | Flutter renders to canvas (no DOM injection of user content), strict CSP with no inline scripts, SRI, Trusted Types (`require-trusted-types-for 'script'`), non-extractable keys | CSP header tests; DAST |
| TH-04 | IDOR/BOLA across orgs or families | I, E | Scoped repositories, PDP, RLS, UUIDv7, uniform 404, signed cursors | Authz matrix; schemathesis + ID-swap fuzzing |
| TH-05 | Mass assignment (setting `org_id`, `status`, `role` via body) | T, E | `extra="forbid"`, separate input/output schemas, server-derived fields | Mass-assignment tests |
| TH-06 | Malicious or compromised server substitutes recipient keys | I | Endorsement chains, fingerprint display, customer-side TOFU pinning, audit + email on key changes; P3 key transparency | Crypto tests: substituted-key detection in customer reference client |
| TH-07 | Server-side plaintext leak | I | ZK design; plaintext never transmitted; redaction; payload scanners in tests | ZK no-plaintext assertion test |
| TH-08 | Partner insider over-collects (consent phishing) | I, E | Purpose taxonomy + max durations, minimisation warnings, rate limits on consent requests, plain-language customer UI, family-visible access logs, grievance channel | Unit tests on validation; UX review |
| TH-09 | Partner employee leaves with data | I | Offboarding revokes keys/grants; ZK-012 disclosure; watermarking; contractual obligations | Offboarding tests |
| TH-10 | Tijori insider (ops/admin) | I, E | Separate admin realm, no admin route to keys or ciphertext, RLS for admin with audit, break-glass with dual approval, ZK by design | Admin route review; audit |
| TH-11 | Replay of critical POSTs / double payment | T | Idempotency keys, gateway idempotency, webhook dedupe | Idempotency tests |
| TH-12 | Webhook spoofing | S | HMAC signature + timestamp tolerance + IP allow-list at WAF | Webhook tests |
| TH-13 | SSRF via KYC/website fields | I, E | No server fetch of user URLs; egress proxy allow-list; IMDSv2 only, hop limit 1 | SSRF tests |
| TH-14 | Malicious uploads | T, E | Presigned size/type-pinned, quarantine + AV (non-ZK), safe viewers (ZK) | Upload tests (EICAR) |
| TH-15 | Referral fraud (self-referral, click farms) | T | Self-referral check, device/IP-range heuristics, bot score, hold periods, manual review flags | Unit tests |
| TH-16 | Enumeration (accounts, families, codes) | I | Uniform responses, rate limits, 8-char base32 codes (40 bits) + rate limits, no counts leaked | Tests |
| TH-17 | Log/telemetry leakage | I | structlog redaction processor, Sentry scrubbing, route templates, redaction tests | Log redaction test |
| TH-18 | Supply chain (pub, PyPI, npm HPKE bundle, images) | T | Lockfiles with hashes, pip `--require-hashes`, osv/pip-audit, vendored + reviewed HPKE build, SBOM, cosign, Renovate with review | CI gates |
| TH-19 | DoS (app-layer) | D | Cloudflare, rate limits, pagination caps, request size limits (1 MiB JSON), timeouts, autoscaling, queue backpressure | Load tests |
| TH-20 | Timing side channels | I | Constant-time comparisons (`hmac.compare_digest`), dummy hash path | Unit tests |
| TH-21 | Clickjacking | T | `frame-ancestors 'none'` | Header test |
| TH-22 | Repudiation of approvals | R | Customer-signed approval manifests, audit seals, WORM | Seal verification job |
| TH-23 | Privilege escalation via role assignment | E | REQ-RBAC-007 checks, step-up, audit, owner-only capabilities | Authz tests |
| TH-24 | Cross-surface token confusion | S, E | Distinct audiences, signing keys and issuers per surface | Token tests |

Security testing cadence: SAST and dependency scans on every PR; DAST weekly on staging; external penetration test before each phase GA; ZK design review by an independent cryptographer before P1 GA (*enabling*).

---

## 22. Performance strategy

### 22.1 Load profile and capacity (REQ-PERF-*, REQ-SCAL-003)

| Assumption | Value |
|---|---|
| Partner users (Y1) | 5,000 registered; 25% daily active |
| Concurrent active (platform target) | 1,000 total; ~400 partner users at peak |
| Partner request rate | ~1 request / 4 s per active user → **~100 RPS** steady peak; design for **500 RPS** (5× headroom) |
| Request mix | 55% list/detail reads, 15% dashboard, 10% share/key, 10% writes, 10% auth/refresh/notifications |
| Sizing | `partner_api`: 3 × (2 vCPU / 4 GB), each running 4 uvicorn workers. ~150 RPS per task at p95 < 250 ms. Autoscale 3 → 12. |
| DB | RDS db.r7g.xlarge (4 vCPU / 32 GB) Multi-AZ; PgBouncer `default_pool_size=40`, `max_client_conn=2000`; app pool per worker 5 (async) |

### 22.2 Latency budgets (server-side)

| Endpoint class | Budget p95 | Approach |
|---|---|---|
| Auth context resolution | ≤ 5 ms | Single PK join (§6.2) |
| Simple cached read (`/me`, notifications count) | < 150 ms | Redis + PK lookups |
| Family list | < 250 ms | `partner_family_snapshots` + composite indexes + keyset pagination + visibility semi-join on indexed columns |
| Family summary / readiness | < 250 ms | Projection + Redis readiness cache |
| Dashboard | < 400 ms (target 200) | Redis 60 s cache; counters from projections; `asyncio.gather` of independent queries |
| Share metadata / key release | < 250 ms | Two indexed queries + audit insert + presign (local signing, no network) |
| Request create | < 250 ms | Schema validation in memory; one transaction |

### 22.3 Practices

- **N+1 prevention**: `selectinload`/explicit joins in repositories. The test helper `assert_max_queries(n)` wraps list endpoint tests (REQ-PERF-005).
- **Index review**: every new query requires `EXPLAIN (ANALYZE, BUFFERS)` in the PR for staging-sized data (1M audit rows, 100k links, 500k grants). `pg_stat_statements` is monitored.
- `orjson` responses; Brotli at the edge; HTTP/2 + HTTP/3 at Cloudflare.
- Bulk-safe APIs: batch endpoints are capped (100 items) and processed transactionally, or chunked via jobs.
- Slow work is always async (REQ-PERF-006). Exports and reports use job + polling + presigned download.
- Frontend: deferred loading of feature libraries (`deferred as`), table virtualisation, skeletons, optimistic updates on task/status changes, prefetch of the next page on scroll.

---

## 23. Scalability strategy

1. Stateless API/worker containers. All state lives in PG, Redis, MQ or S3 (REQ-SCAL-001).
2. Horizontal autoscaling: API on CPU and p95 latency, workers on queue depth.
3. PgBouncer transaction pooling (REQ-SCAL-002). Any prepared statements must be compatible (asyncpg `statement_cache_size=0`, or PgBouncer ≥ 1.21 with prepared-statement support).
4. Read replica (later): read-only, non-security list/report endpoints are routed via a `ReadSession`. **Security reads (session, grants, keys) always use the primary** (replica lag would break revocation).
5. Partitioning: time-series tables are partitioned monthly. Tenant-heavy tables are indexed with `org_id` leading.
6. Direct-to-S3 uploads/downloads with presigned URLs. API nodes never proxy file bytes.
7. Queue-based notifications, commission computation and projections.
8. Module extraction path: `notifications` → `referrals/commissions` → `messaging`. These are the first candidates for separate services, because their interfaces are already events.
9. Idempotent critical POSTs make client retries and load-balancer retries safe.

---

## 24. Observability

| Signal | Implementation |
|---|---|
| Traces | OpenTelemetry auto-instrumentation (FastAPI, SQLAlchemy, asyncpg, Redis, aio-pika, httpx) → OTel Collector → Tempo/X-Ray. Span attributes exclude PII (no family names, emails). |
| Metrics (Prometheus via OTel) | `http_server_duration_seconds{route,method,status}` (p50/95/99), `db_query_duration_seconds{op}`, `cache_duration_seconds{op,result}`, `authz_denials_total{reason}`, `auth_failures_total{type}`, `queue_depth{queue}`, `outbox_lag_seconds`, `document_request_latency_seconds` (sent → submitted), `case_sla_status{status}` (P2), `notification_failures_total{channel}`, `commission_processing_failures_total`, `share_key_released_total`, `share_integrity_failures_total`, `audit_write_failures_total` |
| Logs | structlog JSON → CloudWatch → Loki/OpenSearch. Fields: ts, level, msg, request_id, trace_id, route_template, org_id (UUID), user_id (UUID), status, duration_ms. The redaction processor drops known sensitive keys and masks patterns (PAN, Aadhaar, email, phone). |
| Errors | Sentry with `send_default_pii=False`, a `before_send` scrubber, and request bodies disabled |
| Dashboards (Grafana) | API golden signals; AuthN/AuthZ; Consent & sharing funnel; Workers & queues; DB; Business (referrals, commissions) |
| Alerts | SLO burn rate (2%/1 h, 5%/6 h) for availability and p95; auth failure spike (> 5× baseline); authz denial spike per org; `share_integrity_failures_total > 0`; `audit_write_failures_total > 0`; outbox lag > 5 min; DLQ depth > 0; certificate expiry; backup failure |

Dashboards and alert rules are stored as code in `ops/grafana/` and `ops/prometheus/`.

- **Latency buckets.** The latency histograms use explicit second-scale boundaries that include
  0.15, 0.25 and 0.4 (`SECONDS_BUCKETS`). The burn-rate rules then read the REQ-PERF targets
  exactly. The SDK's default boundaries assume milliseconds.
- **Outbox lag** is a gauge set by the relay every 15 s, with a heartbeat gauge
  (`outbox_relay_heartbeat_timestamp_seconds`). A stopped relay alerts separately from a slow one.
- **Queue depth, DLQ and DB metrics** come from exporters: the RabbitMQ plugin's detailed metrics,
  and YACE for AWS/RDS and AWS/Backup. The `queue_depth`, `db_query_duration_seconds`,
  `cache_duration_seconds` and `document_request_latency_seconds` instruments are not recorded yet.
- **Dashboards** are generated by `ops/grafana/generate.py`. A test enforces that panels group only
  by allow-listed labels and that SQL panels return aggregates only.

---

## 25. Backup and disaster recovery

| Asset | Mechanism | RPO / RTO |
|---|---|---|
| PostgreSQL | RDS Multi-AZ (sync standby); PITR 35 days; daily snapshots copied cross-region (ap-south-2); cross-region read replica (warm standby) | RPO ≤ 5 min (replica lag), RTO ≤ 4 h (promote replica + redeploy) |
| S3 (shares, evidence, exports) | Versioning; cross-region replication; Object Lock on audit-worm | RPO ≤ 15 min |
| Redis | Non-authoritative; rebuilt on start | n/a |
| RabbitMQ | Quorum queues across AZs; outbox replays on loss | Events recoverable from outbox |
| Secrets/KMS | Multi-region KMS keys for C3 data; Secrets Manager replication | Required for restore |
| IaC | Terraform state in versioned S3 + DynamoDB lock; DR environment definable from the same modules | |
| Partner/customer private keys | **Not backed up by Tijori** (ZK). Recovery via multi-device + re-wrap (§8.8), or customer re-approval (Q-09) | By design |

- **As built (T-136).**
  - The warm standby is the same `stack` module, applied in ap-south-2 by `infra/terraform/envs/dr`
    with `standby = true`. Every service is at 0 tasks, and the database is the cross-region read
    replica. Promotion sets the replica source to null, which promotes it in place.
  - Cross-region copies that start in the primary (backup copy, PITR replication, S3 and ECR
    replication) are in `modules/dr`, applied from `envs/prod`.
- **Deviation: app secrets.** They are written to both regions by the key ceremony, not by Secrets
  Manager replication. A replica secret is owned by its primary region, and after a failover the
  DR stack must own and rotate its secrets.
- **Not replicated:** quarantined uploads and exports. They are transient.

DR runbook (`ops/runbooks/dr.md`): declare the incident → freeze deploys → promote the replica → switch Terraform workspace variables → redeploy services in ap-south-2 → update Cloudflare origin → verify the seal chain and audit continuity → communicate. Drills run quarterly (REQ-AVAIL-002), with results recorded.

---

## 26. Future enterprise architecture (P3+)

| Capability | Design direction |
|---|---|
| Enterprise SSO | SAML/OIDC per org (`partner_sso_configs`); JIT provisioning off by default; SCIM 2.0 for user lifecycle (deprovision → REQ-OFF flow) |
| Org-held keys (REQ-KEY-008) | Org recipient keys in a partner-operated KMS/HSM. Customer wraps to the org key, and the partner org's own gateway unwraps for its users. Tijori never holds those private keys. Suite registered as `TJ-SHARE-v1-ORG`. |
| Key transparency | Append-only Merkle log of all partner and customer public keys; signed tree heads; clients verify inclusion and consistency |
| Developer portal / APIs | OAuth 2.1 client credentials with fine-grained scopes mapped to capabilities; per-client rate limits; same PDP; no ZK plaintext via API (ciphertext + wrapped keys only to registered keys) |
| Webhooks | Signed (Ed25519) outbound webhooks from outbox events; per-org endpoints validated through the egress proxy; retries + DLQ; replay UI |
| Institutional integrations | Insurer/bank adapters for claim/closure status → `WAITING_FOR_INSTITUTION` automation |
| White-label | Tier-gated themes from the design-token layer; custom domains with mandatory "Powered by Tijori" (REQ-BRAND-002) |
| AI copilot (REQ-AI-*) | A feature store of safe metadata only (readiness codes, workflow state, timestamps). Suggestions generated server-side from metadata. Any plaintext-assisted feature runs **on the partner device** after decryption, or requires an explicit AI-processing grant naming the provider. Outputs are labelled; actions require human confirmation. |
| Advanced reporting | Nightly ELT of C1/C2 projections to a warehouse (no C3/C4); row-level org isolation in BI |
| Bulk operations | Job-based bulk invitations and assignments, with per-item results and audit |
| Scale-out | Service extraction (§23.8); Kafka if event volume exceeds RabbitMQ comfort; Citus/sharding by `org_id` only if a single PG primary is exceeded (not expected < 1M families) |
| Post-quantum | `TJ-SHARE-v2-PQ` hybrid suite once vetted browser implementations exist; re-wrap migration job driven by customer clients |
