# Tijori.ai Partner Portal — Requirements Specification

| Field | Value |
|---|---|
| Document | `specs/partner-portal/requirements.md` |
| Version | 1.0 (baseline for implementation) |
| Status | Approved for implementation (2026-10-04) |
| Date | 2026-10-04 |
| Companion documents | [design.md](design.md), [tasks.md](tasks.md) |

---

## 0. How to read this document

### 0.1 Requirement syntax (EARS)

Each requirement uses one of these EARS patterns:

| Pattern | Template |
|---|---|
| Ubiquitous | THE SYSTEM SHALL ⟨response⟩ |
| Event-driven | WHEN ⟨trigger⟩, THE SYSTEM SHALL ⟨response⟩ |
| State-driven | WHILE ⟨state⟩, THE SYSTEM SHALL ⟨response⟩ |
| Unwanted behaviour | IF ⟨unwanted condition⟩, THEN THE SYSTEM SHALL ⟨response⟩ |
| Optional feature | WHERE ⟨feature is enabled⟩, THE SYSTEM SHALL ⟨response⟩ |

"THE SERVER" means the Tijori backend and its storage. "THE PARTNER CLIENT" means the Partner Portal application running in the partner user's browser. "THE CUSTOMER CLIENT" means the family application at `app.tijori.ai`.

### 0.2 Identifiers and phases

- Requirement IDs look like `REQ-<AREA>-<NNN>`. They do not change once published. A requirement that is withdrawn is marked *Withdrawn*, and its ID is never reused.
- **Phase** column: `P1`, `P2` or `P3`, as defined in §50 of the brief; the phase plan is in tasks.md §1.
- Each requirement must be verifiable. The verification method is a test, an inspection or an analysis, and is recorded against tasks in [tasks.md](tasks.md).

### 0.3 Glossary

| Term | Meaning |
|---|---|
| **Family** | A Tijori customer household account owned by one or more family members (customers). |
| **Vault** | The family's zero-knowledge encrypted information store (assets, fields, documents). |
| **Partner Organisation (Org)** | An external professional entity onboarded to the Partner Portal. |
| **Partner User** | An individual login belonging to exactly one Partner Organisation. |
| **Capability** | An RBAC permission code (e.g. `request.create`) granted to a role. Capabilities control *what kind of action* a user may attempt. |
| **Data Grant** (stored in `partner_permissions`) | A customer-approved, purpose-bound, scope-bound, time-bound authorisation for a named partner user to perform a permission type (VIEW, COMMENT, UPLOAD, REQUEST, EDIT, DOWNLOAD) on a specific vault scope. Data grants control *which family data* may be touched. |
| **Consent Request** | A partner's request to a family for a data grant. |
| **Family Link** | A relationship between an Org and a Family (`partner_family_links`), which the family accepts. It permits access to the **Safe Summary** only. |
| **Safe Summary** | Non-vault metadata that a family agrees to show to a linked partner, such as display name, member count, readiness scores, onboarding status and counts of open items. |
| **Scope Path** | Family → Category → Asset → Section → Attribute, or Family → … → Document. |
| **Share Envelope** | Ciphertext of shared content plus its crypto metadata (nonce, tag, AAD, crypto version). |
| **Wrapped DEK** | A data-encryption key encrypted to one recipient public key. |
| **DEK** | Per-object symmetric data-encryption key. |
| **PDP** | Policy Decision Point, the single server-side authorisation evaluator. |
| **Step-up** | Re-authentication (MFA) required immediately before a sensitive action. |
| **Fail closed** | When any security dependency is unavailable or ambiguous, deny. |

### 0.4 Actors

| Actor | Surface |
|---|---|
| Partner User, in one of the roles in §6 | `partner.tijori.ai` |
| Customer / family member | `app.tijori.ai` (consent and approval UI; owned by the customer app team) |
| Tijori internal staff (reviewer, coordinator, finance, compliance) | `admin.tijori.ai` (separate identity realm) |
| Payment gateway, KYC providers, email/SMS/WhatsApp providers | External systems |
| Anonymous internet user | Referral landing pages; login page |

---

## 1. Scope

### 1.1 In scope

The Partner Portal web application, its backend APIs and data model, and its background workers. Also in scope:

- the **customer-facing consent APIs** that the customer client calls to approve, deny or revoke partner access
- the **admin-facing partner-management APIs** that Tijori staff use to review and activate partners

The partner side is unusable without these two API sets, so they are included.

### 1.2 Out of scope (dependencies)

- The customer application UI. This spec defines only the API contract it must call.
- The core vault: the customer key model, per-object DEK creation and vault storage. These are consumed through a defined port (see design §3.4).
- The internal admin UI. This spec defines the APIs only.
- Legal drafting of partner agreements.

### 1.3 Non-negotiable principles

| ID | Principle |
|---|---|
| PRIN-01 | Partners never receive unrestricted access to a family vault. The default is **no access**. |
| PRIN-02 | All partner data access is purpose-bound, scope-bound, time-bound, revocable and audited. |
| PRIN-03 | The server never decrypts protected customer content for a partner, and never holds partner private keys. |
| PRIN-04 | Uploading a document to Tijori never implies sharing it with any partner. |
| PRIN-05 | A partner never silently inserts content into a family vault. The family must approve it. |
| PRIN-06 | All authorisation is enforced server-side. Frontend checks are UX only. |
| PRIN-07 | Partner privileges and Tijori internal admin privileges are never mixed. |
| PRIN-08 | The system fails closed. |
| PRIN-09 | Business workflows, commission rules, onboarding templates, tier rules and attribution rules are configuration data. They are versioned and never hard-coded in UI or service logic. |
| PRIN-10 | Sensitive plaintext, secrets, credentials and keys are never logged. |
| PRIN-11 | Protected vault plaintext is never sent to an AI service by default. |
| PRIN-12 | Every persisted contract (DB schema, API, crypto, workflow, rule) is versioned. |
| PRIN-13 | The system starts as a modular monolith. Module boundaries allow later extraction. |
| PRIN-14 | No feature claims automatic legal compliance (for example under DPDP). The controls support compliance; they do not guarantee it. |

---

## 2. Authentication and sessions (AUTH)

| ID | Phase | Requirement |
|---|---|---|
| REQ-AUTH-001 | P1 | WHEN a partner user submits a valid email and password, THE SYSTEM SHALL issue an MFA challenge and SHALL NOT issue access or refresh tokens until MFA succeeds. |
| REQ-AUTH-002 | P1 | THE SYSTEM SHALL require every partner user to enrol at least one MFA factor (TOTP or passkey) before any non-enrolment API is accessible. |
| REQ-AUTH-003 | P1 | THE SYSTEM SHALL store passwords only as Argon2id hashes with per-hash salt and configurable cost parameters (default m=64 MiB, t=3, p=4). |
| REQ-AUTH-004 | P1 | IF the email or password is wrong, THEN THE SYSTEM SHALL return the same error code (`AUTH_INVALID_CREDENTIALS`) and comparable response time whether or not the account exists. |
| REQ-AUTH-005 | P1 | WHEN 5 consecutive failed login attempts occur for an account within 15 minutes, THE SYSTEM SHALL apply progressive delay. WHEN 10 occur, it SHALL lock the account for 30 minutes and notify the user by email. |
| REQ-AUTH-006 | P1 | THE SYSTEM SHALL rate-limit login, MFA and password-reset endpoints per IP and per account identifier. |
| REQ-AUTH-007 | P1 | THE SYSTEM SHALL verify TOTP codes per RFC 6238 (30 s step, ±1 step tolerance) and SHALL reject reuse of a code already accepted for that user. |
| REQ-AUTH-008 | P1 | WHEN a user enrols MFA, THE SYSTEM SHALL issue 10 single-use recovery codes, shown once and stored only as Argon2id hashes. |
| REQ-AUTH-009 | P1 | THE SYSTEM SHALL support WebAuthn passkeys as an MFA factor (registration, authentication, listing and removal). |
| REQ-AUTH-010 | P1 | WHEN MFA succeeds, THE SYSTEM SHALL create a server-side session and issue a short-lived access token (10 min) and a rotating refresh token. The refresh token is held in an `HttpOnly; Secure; SameSite=Strict` cookie scoped to the refresh path. |
| REQ-AUTH-011 | P1 | WHEN a refresh token is used, THE SYSTEM SHALL rotate it. IF a previously rotated refresh token is presented, THEN THE SYSTEM SHALL revoke the whole session and audit a `session.refresh_reuse_detected` event. |
| REQ-AUTH-012 | P1 | WHILE a session has been idle for 15 minutes (configurable per org, max 30), THE SYSTEM SHALL reject requests on that session with `AUTH_SESSION_EXPIRED`. |
| REQ-AUTH-013 | P1 | THE SYSTEM SHALL enforce an absolute session lifetime of 12 hours (configurable, max 24). |
| REQ-AUTH-014 | P1 | WHEN a session is revoked, THE SYSTEM SHALL reject every subsequent request bearing that session's access token, including tokens not yet expired. |
| REQ-AUTH-015 | P1 | THE SYSTEM SHALL let a user list their active sessions and devices, showing device label, approximate location, IP prefix, created time and last-seen time. It SHALL let the user revoke any of them. |
| REQ-AUTH-016 | P1 | WHEN a user attempts a sensitive action, THE SYSTEM SHALL require step-up re-authentication within the previous 5 minutes. Sensitive actions are: payout bank change, role change, user offboarding, MFA factor change, key registration or revocation, data export, agreement acceptance, and org profile legal-identity change. Otherwise the system SHALL return `AUTH_STEP_UP_REQUIRED`. |
| REQ-AUTH-017 | P1 | WHEN a login shows risk signals (new device, new country, impossible travel, Tor/known-bad IP, credential-stuffing pattern), THE SYSTEM SHALL record a risk score and SHALL require stronger verification or deny according to policy. It SHALL also notify the user. |
| REQ-AUTH-018 | P1 | THE SYSTEM SHALL require a verified email address before a partner user can complete first login. |
| REQ-AUTH-019 | P1 | WHEN a user logs out, THE SYSTEM SHALL revoke the session and refresh token and clear the refresh cookie. |
| REQ-AUTH-020 | P1 | THE SYSTEM SHALL provide password reset through a single-use, 30-minute, hashed email token. A completed reset SHALL revoke all of that user's sessions. |
| REQ-AUTH-021 | P1 | THE SYSTEM SHALL reject breached or common passwords and passwords under 12 characters. |
| REQ-AUTH-022 | P1 | Access tokens SHALL carry only identity claims (`sub`, `sid`, `org`, `aud=partner`, `iat`, `exp`, `jti`). THE SYSTEM SHALL NOT read roles, family IDs or permissions from token claims or request input for authorisation. |
| REQ-AUTH-023 | P1 | THE SYSTEM SHALL reject tokens whose audience is not `partner`. This includes customer-app and admin tokens. |
| REQ-AUTH-024 | P3 | WHERE an organisation has enterprise SSO enabled, THE SYSTEM SHALL support SAML 2.0 and OIDC login with MFA enforced either by the IdP (asserted) or by Tijori. |

## 3. Partner device keys (KEY)

| ID | Phase | Requirement |
|---|---|---|
| REQ-KEY-001 | P1 | THE PARTNER CLIENT SHALL generate each device key pair locally, using a non-extractable private key. The private key SHALL never leave the device. |
| REQ-KEY-002 | P1 | WHEN a partner user registers a device public key, THE SYSTEM SHALL store `key_id`, `partner_user_id`, `organisation_id`, `algorithm`, `public_key`, `key_version`, `device_id`, `created_at`, `status` and a proof-of-possession signature, and SHALL require step-up. |
| REQ-KEY-003 | P1 | THE SERVER SHALL NOT accept, store or log any private key material. Any request payload containing a field that resembles a private key SHALL be rejected. |
| REQ-KEY-004 | P1 | WHEN a user registers a second or later key, THE SYSTEM SHALL require it to be cross-signed by an existing active key of that user, OR attested by a Partner Owner/Admin with step-up. It SHALL record which method was used. |
| REQ-KEY-005 | P1 | WHEN a key is revoked, THE SYSTEM SHALL set `status=REVOKED` and `revoked_at`, and SHALL refuse all future wrapped-DEK retrieval for that key. |
| REQ-KEY-006 | P1 | THE SYSTEM SHALL record a crypto suite identifier on every key, so that algorithms can migrate without schema change (crypto agility). |
| REQ-KEY-007 | P1 | THE SYSTEM SHALL let a user list their keys and fingerprints, and SHALL let customers see the fingerprint of any recipient key they are wrapping to. |
| REQ-KEY-008 | P3 | WHERE an organisation uses enterprise key management, THE SYSTEM SHALL support org-controlled recipient keys held in a partner-operated KMS/HSM. Tijori SHALL never hold those private keys. |

## 4. Partner organisation model (ORG)

| ID | Phase | Requirement |
|---|---|---|
| REQ-ORG-001 | P1 | THE SYSTEM SHALL model Partner Organisation → Branches → Teams → Partner Users. Each user belongs to exactly one organisation, optionally one primary branch, and zero or more teams. |
| REQ-ORG-002 | P1 | THE SYSTEM SHALL store, for each organisation: name, partner type, PAN, GSTIN, CIN/LLPIN, registration number, registered address, office locations, website, primary contact, phone, email, professional registrations, areas of expertise, cities served, languages, years of experience, client-base description, agreement version, privacy agreement reference, onboarding status, verification status and activation status. Payout bank details are stored separately. |
| REQ-ORG-003 | P1 | THE SYSTEM SHALL validate PAN (format `AAAAA9999A`), GSTIN (15-character checksum), CIN/LLPIN formats, email and E.164 phone before persisting. |
| REQ-ORG-004 | P1 | THE SYSTEM SHALL encrypt payout bank details at the field level with KMS-managed keys. It SHALL display them masked (last 4 digits) and SHALL require step-up to change them. |
| REQ-ORG-005 | P1 | THE SYSTEM SHALL support partner types: Chartered Accountant, Lawyer, Wealth Manager, Investment Advisor, Insurance Advisor, Family Office, Bank, NBFC, Estate Agent, Builder/Property Consultant, Professional Service Provider, Corporate/HR Distribution, Residential Society, Referral Partner, Affinity/Community Partner. The list is configuration-driven. |
| REQ-ORG-006 | P1 | WHEN an organisation's legal identity fields (PAN, GSTIN, CIN/LLPIN, legal name) change after approval, THE SYSTEM SHALL move verification status back to `PENDING` for the affected verification and SHALL require Tijori re-review. |
| REQ-ORG-007 | P1 | THE SYSTEM SHALL let Partner Owner/Admin create, rename and archive branches and teams, and manage team membership. |

## 5. Partner onboarding and verification (ONB)

| ID | Phase | Requirement |
|---|---|---|
| REQ-ONB-001 | P1 | THE SYSTEM SHALL implement the onboarding workflow: Application → Organisation Registration → Contact Verification → KYC/Business Verification → Professional Credential Verification → Agreement Acceptance → Commercial Setup → Tijori Review → Training → Approval → Activation. |
| REQ-ONB-002 | P1 | THE SYSTEM SHALL maintain organisation status ∈ {`DRAFT`, `SUBMITTED`, `UNDER_REVIEW`, `ADDITIONAL_INFO_REQUIRED`, `APPROVED`, `ACTIVE`, `SUSPENDED`, `REJECTED`, `TERMINATED`}. It SHALL permit only the transitions defined in design §15.1. |
| REQ-ONB-003 | P1 | THE SYSTEM SHALL record each verification in `partner_verifications`: type (`CONTACT_EMAIL`, `CONTACT_PHONE`, `PAN`, `GSTIN`, `CIN_LLPIN`, `BANK_ACCOUNT`, `PROFESSIONAL_CREDENTIAL`, `ADDRESS`, `DIRECTOR_KYC`), status ∈ {`PENDING`, `IN_REVIEW`, `VERIFIED`, `REJECTED`, `EXPIRED`}, method (`AUTOMATED`, `MANUAL`), provider reference, evidence references, reviewer, timestamps and expiry. |
| REQ-ONB-004 | P1 | WHEN an applicant submits the application, THE SYSTEM SHALL validate that every mandatory section for the partner type is complete. If any is incomplete, it SHALL return field-level errors and keep status `DRAFT`. |
| REQ-ONB-005 | P1 | WHEN a Tijori reviewer requests more information, THE SYSTEM SHALL set status `ADDITIONAL_INFO_REQUIRED`, record the reviewer's itemised questions, and notify the applicant. |
| REQ-ONB-006 | P1 | THE SYSTEM SHALL require acceptance of the current Partner Agreement and Data Protection Addendum versions before approval. The addendum covers confidentiality, purpose limitation, data minimisation, incident notification, deletion/retention obligations and subprocessor restrictions. The system SHALL record version, accepting user, timestamp, IP and a document hash. |
| REQ-ONB-007 | P1 | WHEN a new agreement version is published that requires re-acceptance, THE SYSTEM SHALL restrict the organisation to compliance-only functions until an Owner accepts it. The grace period is configurable. |
| REQ-ONB-008 | P1 | Approval and activation SHALL be performable only by Tijori staff through the admin surface. No partner role SHALL be able to approve or activate any organisation. |
| REQ-ONB-009 | P1 | WHILE an organisation is not `ACTIVE`, THE SYSTEM SHALL deny all family-related APIs, referral-link generation and commission accrual. |
| REQ-ONB-010 | P1 | THE SYSTEM SHALL let the Training step be satisfied in P1 by an admin-recorded attestation. In P2 it SHALL be satisfied by required certifications from the training module (§TRN). |
| REQ-ONB-011 | P1 | Uploaded onboarding evidence (registration certificates and similar) SHALL be stored encrypted (SSE-KMS). It SHALL be malware-scanned before reviewers can open it, and SHALL be accessible only to the applicant org's Owner/Admin and Tijori reviewers. |

## 6. Roles and capabilities (RBAC)

| ID | Phase | Requirement |
|---|---|---|
| REQ-RBAC-001 | P1 | THE SYSTEM SHALL provide built-in roles: Partner Owner, Partner Admin, Relationship Manager, Advisor, Case Manager, Document Executive, Referral Executive, Finance User, Viewer and Auditor. Their capabilities are as defined in design §7.3. |
| REQ-RBAC-002 | P1 | THE SYSTEM SHALL store roles, capabilities and role–capability mappings as data, and SHALL version role definitions. |
| REQ-RBAC-003 | P2 | THE SYSTEM SHALL allow Partner Owner/Admin to create custom roles from the capability catalogue. A custom role SHALL NOT include capabilities reserved to Owner (`org.transfer_ownership`, `org.terminate_request`). |
| REQ-RBAC-004 | P1 | THE SYSTEM SHALL scope each role assignment to the organisation, a branch or a team. Family visibility SHALL derive from that scope (see REQ-AUTHZ-004). |
| REQ-RBAC-005 | P1 | THE SYSTEM SHALL ensure each organisation always has at least one active Partner Owner. |
| REQ-RBAC-006 | P1 | No role, including Partner Owner, SHALL confer access to family vault data. Vault data access SHALL require an active data grant (§GRANT). |
| REQ-RBAC-007 | P1 | A user SHALL NOT be able to grant a role, or a role scope, greater than their own. |
| REQ-RBAC-008 | P1 | WHEN a user's roles change, THE SYSTEM SHALL apply the change to that user's next request. |

## 7. Authorisation (AUTHZ)

| ID | Phase | Requirement |
|---|---|---|
| REQ-AUTHZ-001 | P1 | THE SYSTEM SHALL evaluate every partner API request through a single Policy Decision Point. The PDP SHALL combine: session validity, user status, organisation status, role capability, resource ownership, family relationship, case/request assignment, data-grant scope, purpose, and grant time window/status. |
| REQ-AUTHZ-002 | P1 | IF a partner user requests an object that belongs to another organisation, or to a family not visible to that user, THEN THE SYSTEM SHALL return `404 RESOURCE_NOT_FOUND`. The response SHALL be identical to the one for a non-existent ID. |
| REQ-AUTHZ-003 | P1 | IF a partner user can see a resource but lacks the capability for the attempted action, THEN THE SYSTEM SHALL return `403 AUTHZ_FORBIDDEN`. |
| REQ-AUTHZ-004 | P1 | THE SYSTEM SHALL restrict family visibility to families with an `ACTIVE` family link to the user's organisation that also fall within the user's visibility scope: ORG-wide, BRANCH (families assigned to the branch), TEAM (families assigned to the team) or ASSIGNED (families assigned directly to the user). |
| REQ-AUTHZ-005 | P1 | THE SYSTEM SHALL derive organisation, role and family context only from the authenticated session and the database. It SHALL NOT use client-supplied role, organisation, permission or family-relationship values for authorisation. |
| REQ-AUTHZ-006 | P1 | IF any authorisation dependency (database, policy data, key directory) is unavailable or returns an error, THEN THE SYSTEM SHALL deny the request with `503 SERVICE_UNAVAILABLE` and SHALL NOT fall back to a permissive decision. |
| REQ-AUTHZ-007 | P1 | IF the cache (Redis) is unavailable, THEN THE SYSTEM SHALL evaluate authorisation against the primary database. If the database is also unavailable, it SHALL deny. |
| REQ-AUTHZ-008 | P1 | WHILE an organisation is `SUSPENDED`, THE SYSTEM SHALL deny all APIs except the compliance allow-list: own profile read, audit read, agreements, support tickets, offboarding/data-return actions, session logout. |
| REQ-AUTHZ-009 | P1 | WHILE an organisation is `TERMINATED`, THE SYSTEM SHALL deny all APIs except logout and the Owner's audit export for the contractual retention window. |
| REQ-AUTHZ-010 | P1 | THE SYSTEM SHALL enforce tenant isolation a second time at the database layer through PostgreSQL row-level security keyed to the request's organisation. |
| REQ-AUTHZ-011 | P1 | THE SYSTEM SHALL use non-sequential identifiers (UUIDv7) for all externally visible IDs. |
| REQ-AUTHZ-012 | P1 | THE SYSTEM SHALL record every authorisation denial as an audit event with a reason code. The reason code SHALL NOT be returned to the client. |

## 8. Partner–family relationship (LINK)

| ID | Phase | Requirement |
|---|---|---|
| REQ-LINK-001 | P1 | THE SYSTEM SHALL create a family link with origin ∈ {`REFERRAL`, `CUSTOMER_INVITED`, `TIJORI_ASSIGNED`, `SERVICE_ENGAGEMENT`} and status ∈ {`PENDING_CUSTOMER_ACCEPTANCE`, `ACTIVE`, `PAUSED`, `ENDED`}. |
| REQ-LINK-002 | P1 | WHEN a family link is created by a party other than the family, THE SYSTEM SHALL keep it `PENDING_CUSTOMER_ACCEPTANCE` until a family owner accepts it in the customer client. Until then, the partner sees only the invitation record: the name and contact the partner entered, and its status. |
| REQ-LINK-003 | P1 | WHEN a family accepts a link, THE SYSTEM SHALL record the accepted Safe Summary scope (which summary fields are visible) and SHALL treat that acceptance as the consent record for the summary. |
| REQ-LINK-004 | P1 | WHEN a family ends or pauses a link, THE SYSTEM SHALL immediately hide the family from partner lists. On end, it SHALL also revoke all data grants for that organisation and family (REQ-REV-001). |
| REQ-LINK-005 | P1 | THE SYSTEM SHALL let Partner Owner/Admin/Relationship Manager assign a linked family to a branch, team or advisor. It SHALL audit each assignment change. |
| REQ-LINK-006 | P1 | THE SYSTEM SHALL allow a family to be linked to multiple organisations. Each organisation's link, data and grants SHALL be isolated from the others. |

## 9. Dashboard (DASH)

| ID | Phase | Requirement |
|---|---|---|
| REQ-DASH-001 | P1 | THE SYSTEM SHALL provide `GET /partner/dashboard`. It SHALL return counters for: Assigned Families, Active Clients, New Referrals, Pending Invitations, Onboarding In Progress, Documents Requested, Awaiting Customer Approval, Tasks Due, Readiness Improvements, Expiring Permissions, Unread Messages, Revenue This Month and Commission Payable. P2 adds Active Cases, Proposals Pending and Services Completed. |
| REQ-DASH-002 | P1 | THE SYSTEM SHALL compute dashboard counters only over objects the requesting user is authorised to see. Revenue and commission widgets SHALL appear only for users holding `commission.read`. |
| REQ-DASH-003 | P1 | THE SYSTEM SHALL return actionable lists: today's follow-ups, families needing attention, recently approved permissions, recently shared documents and a next-best-action list. P2 adds blocked cases. Each list is capped at 10 items and carries a link to the full list. |
| REQ-DASH-004 | P1 | THE SYSTEM SHALL compute next-best actions from rule configuration over safe metadata only (PRIN-11). |
| REQ-DASH-005 | P1 | THE SYSTEM SHALL serve the dashboard endpoint at p95 < 250 ms with a cache freshness of ≤ 60 s. Security-relevant counts (expiring permissions, awaiting approval) SHALL be no more than 60 s stale. |
| REQ-DASH-006 | P1 | WHEN a widget has no data, THE SYSTEM SHALL return explicit zero values, and THE PARTNER CLIENT SHALL show an instructive empty state. |

## 10. Family list and safe summary (FAM)

| ID | Phase | Requirement |
|---|---|---|
| REQ-FAM-001 | P1 | THE SYSTEM SHALL provide a paginated family list. Columns: family display name, primary contact, plan, assigned advisor, readiness score, onboarding status, open tasks, missing information count, last interaction, next action and permission status. P2 adds active cases. |
| REQ-FAM-002 | P1 | THE SYSTEM SHALL support filters: advisor, branch, location (city), plan, readiness score range, onboarding stage, referral source and last-activity range. P2 adds service type and case status. Each filter SHALL apply after visibility scoping. |
| REQ-FAM-003 | P1 | THE SYSTEM SHALL use cursor-based pagination with a default page size of 25 and a maximum of 100. Sorting SHALL be by a whitelisted column. |
| REQ-FAM-004 | P1 | WHEN a partner opens a family, THE SYSTEM SHALL return only Safe Summary fields within the family's accepted summary scope. These are: display name, primary contact (as accepted), number of members, readiness score, categories completed, onboarding status, open requests count, open cases count and active permissions count. |
| REQ-FAM-005 | P1 | THE SYSTEM SHALL NOT include any vault field values, document names, document contents or asset identifiers in the family summary response unless an active data grant covers them. |
| REQ-FAM-006 | P1 | THE PARTNER CLIENT SHALL present family tabs: Overview, Readiness, Information Requests, Documents, Tasks, Permissions and Activity in P1. Cases, Services, Messages and Billing are added in P2. A tab with no backend support in the current phase SHALL be hidden, not disabled. |
| REQ-FAM-007 | P1 | Free-text search on the family list SHALL match only display name and primary contact name, within visibility scope. |

## 11. Readiness workspace (RDY)

| ID | Phase | Requirement |
|---|---|---|
| REQ-RDY-001 | P1 | THE SYSTEM SHALL expose readiness for a visible family: overall, information, document, continuity, nomination/succession, emergency, review currency, and per-category readiness, as percentages with a computed-at timestamp. |
| REQ-RDY-002 | P1 | THE SYSTEM SHALL expose missing items per category as **item codes and labels only** (e.g. `property.insurance_policy` → "Property insurance"). It SHALL never expose values. |
| REQ-RDY-003 | P1 | Readiness signals SHALL originate from the customer client as safe metadata. The server SHALL NOT derive them by decrypting vault content. |
| REQ-RDY-004 | P1 | WHEN a partner selects missing items and chooses "Request missing information", THE SYSTEM SHALL pre-populate an information request draft containing those item codes. |
| REQ-RDY-005 | P1 | THE SYSTEM SHALL record readiness history so that "Readiness Improvements" can be computed over a period. |
| REQ-RDY-006 | P1 | WHERE the family has excluded readiness from the accepted summary scope, THE SYSTEM SHALL return `readiness: null` with reason `NOT_SHARED`. |

## 12. Customer onboarding checklist (CHK)

| ID | Phase | Requirement |
|---|---|---|
| REQ-CHK-001 | P1 | THE SYSTEM SHALL support versioned onboarding checklist templates, defined as ordered items with codes, labels, completion sources (`SYSTEM_SIGNAL` or `PARTNER_REVIEW`) and optional due-offset days. |
| REQ-CHK-002 | P1 | WHEN a family link becomes `ACTIVE`, THE SYSTEM SHALL instantiate the organisation's default checklist template version for that family. |
| REQ-CHK-003 | P1 | THE SYSTEM SHALL mark `SYSTEM_SIGNAL` items complete only from customer-side system events (e.g. `email_verified`, `members_added`). It SHALL NOT allow partner input to mark them complete. |
| REQ-CHK-004 | P1 | THE SYSTEM SHALL let a partner assign, comment on, send a reminder for, and mark-reviewed any checklist item. Reminders are rate-limited to one per item per 24 h. |
| REQ-CHK-005 | P1 | THE SYSTEM SHALL NOT let a partner complete a protected customer action on the family's behalf, such as verifying contact details, adding members, granting sharing or adding trusted contacts. |

## 13. Information requests (IREQ)

| ID | Phase | Requirement |
|---|---|---|
| REQ-IREQ-001 | P1 | THE SYSTEM SHALL let a user with `request.create` create an information request for a visible family with: category, optional asset reference, requested field codes, requested documents, purpose (from a controlled purpose list plus free-text detail), due date, priority (`LOW`, `NORMAL`, `HIGH`, `URGENT`), message, and optional linked case. |
| REQ-IREQ-002 | P1 | THE SYSTEM SHALL maintain request status ∈ {`DRAFT`, `SENT`, `VIEWED`, `PARTIALLY_COMPLETED`, `SUBMITTED`, `REVIEWED`, `ACCEPTED`, `NEEDS_CLARIFICATION`, `CLOSED`, `CANCELLED`}. It SHALL permit only the transitions in design §15.4. |
| REQ-IREQ-003 | P1 | WHEN a request is sent, THE SYSTEM SHALL notify the family's owners and SHALL create the corresponding consent request(s) for the scope needed to fulfil it (REQ-CONS-001). |
| REQ-IREQ-004 | P1 | WHEN the customer responds, THE SYSTEM SHALL attach the response as share envelopes under a data grant. The partner SHALL be able to read the response only through the grant (REQ-ZK-*). |
| REQ-IREQ-005 | P1 | THE SYSTEM SHALL let a partner mark a submitted request as `REVIEWED`, `ACCEPTED` or `NEEDS_CLARIFICATION` (with a comment), and `CLOSED`. |
| REQ-IREQ-006 | P1 | THE SYSTEM SHALL use optimistic concurrency (`If-Match` version) on request updates. On mismatch it SHALL return `409 CONFLICT_VERSION`. |
| REQ-IREQ-007 | P1 | THE SYSTEM SHALL validate that requested field codes exist in the category schema version and that the due date is in the future. |
| REQ-IREQ-008 | P1 | THE SYSTEM SHALL cap the number of open (non-terminal) requests per family per organisation (default 25) to prevent customer spam. |
| REQ-IREQ-009 | P1 | Request free-text (message, purpose detail) SHALL be length-limited, stored as plain text and rendered escaped. HTML/Markdown SHALL NOT be rendered. |

## 14. Document requests (DREQ)

| ID | Phase | Requirement |
|---|---|---|
| REQ-DREQ-001 | P1 | THE SYSTEM SHALL support document requests as information requests whose items are of kind `DOCUMENT`. Each item specifies document type, period/date range, accepted formats and notes. |
| REQ-DREQ-002 | P1 | WHEN a customer uploads a document to Tijori in response to a request, THE SYSTEM SHALL NOT share it with the partner until the customer separately and explicitly selects it for sharing and approves a grant (PRIN-04). |
| REQ-DREQ-003 | P1 | THE SYSTEM SHALL let the customer satisfy a document item by selecting an existing vault document or uploading a new one, then approving its share. |
| REQ-DREQ-004 | P1 | WHEN the customer approves a document share, THE SYSTEM SHALL make it available to the requesting partner user(s) named in the grant, and SHALL notify them. |
| REQ-DREQ-005 | P1 | THE SYSTEM SHALL let the partner comment on a shared document and request clarification. A comment SHALL require `COMMENT` permission on that document's grant. |
| REQ-DREQ-006 | P1 | WHEN all items are accepted or explicitly waived, THE SYSTEM SHALL allow the request to close. Closing SHALL NOT revoke grants unless the grant's duration is tied to request completion. |

## 15. Consent requests and approvals (CONS)

| ID | Phase | Requirement |
|---|---|---|
| REQ-CONS-001 | P1 | WHEN a partner user requests access to family data, THE SYSTEM SHALL create a consent request specifying: requesting org, requesting user, intended recipient users, family, scope items (scope path + permission types), purpose code and detail, requested duration, and optional linked case/request. |
| REQ-CONS-002 | P1 | THE SYSTEM SHALL maintain consent request status ∈ {`DRAFT`, `PENDING`, `APPROVED`, `PARTIALLY_APPROVED`, `DENIED`, `EXPIRED`, `CANCELLED`}. |
| REQ-CONS-003 | P1 | WHEN a consent request is not answered within 14 days (configurable), THE SYSTEM SHALL set it to `EXPIRED`. |
| REQ-CONS-004 | P1 | WHEN the family approves only some scope items, attributes or permission types, THE SYSTEM SHALL create grants for only the approved subset and SHALL mark the request `PARTIALLY_APPROVED`. |
| REQ-CONS-005 | P1 | WHEN the family approves, THE SYSTEM SHALL record the approving family member, timestamp, approved scope, approved duration, the customer client's signed approval manifest, and its hash (customer approval reference). |
| REQ-CONS-006 | P1 | THE SYSTEM SHALL allow the family to shorten, but not lengthen, the requested duration at approval time. Lengthening requires a new consent request. |
| REQ-CONS-007 | P1 | WHEN a family denies a request, THE SYSTEM SHALL notify the partner without revealing any vault metadata beyond what the request already contained. |
| REQ-CONS-008 | P1 | THE SYSTEM SHALL rate-limit consent requests per partner user per family (default 5 per 24 h). |
| REQ-CONS-009 | P1 | Only family members holding owner/administrator rights in the core family model SHALL approve consent requests. Which roles qualify is determined by the core platform contract. |

## 16. Data grants / permission engine (GRANT)

| ID | Phase | Requirement |
|---|---|---|
| REQ-GRANT-001 | P1 | THE SYSTEM SHALL store each grant with: partner organisation, partner user (recipient), family, scope level, category, asset reference, section, attribute or document reference, permission type, purpose, created time, start time, expiry, status, revoked time, revoked by, revocation reason, and customer approval reference. |
| REQ-GRANT-002 | P1 | THE SYSTEM SHALL support permission types `VIEW`, `COMMENT`, `UPLOAD`, `REQUEST`, `EDIT` and `DOWNLOAD`. `EDIT` SHALL mean *propose an edit that the customer must accept*. It SHALL never mean a direct write to the vault. |
| REQ-GRANT-003 | P1 | THE SYSTEM SHALL support durations `24h`, `7d`, `30d`, `90d`, `CUSTOM` (≤ 365 days) and `UNTIL_CASE_COMPLETION` (hard cap 365 days). |
| REQ-GRANT-004 | P1 | THE SYSTEM SHALL compute grant status ∈ {`SCHEDULED`, `ACTIVE`, `EXPIRED`, `REVOKED`}. Access decisions SHALL evaluate `start_at ≤ now < expires_at AND revoked_at IS NULL` at request time and SHALL NOT rely on a background job having updated the status. |
| REQ-GRANT-005 | P1 | WHEN a permission expires, THE SYSTEM SHALL reject subsequent access attempts that depend on it. |
| REQ-GRANT-006 | P1 | WHEN the family approves only selected attributes, THE SYSTEM SHALL expose only those approved attributes to the partner. |
| REQ-GRANT-007 | P1 | A grant SHALL cover the scope node it names and that node's descendants **as they existed in the approved share manifest**. Objects created after approval SHALL NOT be covered (P1). |
| REQ-GRANT-008 | P2 | WHERE the family opts in to "include future items" for a category or asset grant, THE CUSTOMER CLIENT SHALL wrap DEKs for new items under that scope automatically, and THE SYSTEM SHALL record each addition in the grant history. |
| REQ-GRANT-009 | P1 | WHEN a grant's duration is `UNTIL_CASE_COMPLETION` and the linked case reaches `COMPLETED` or `CANCELLED`, THE SYSTEM SHALL revoke the grant. In P1, before cases exist, this duration SHALL be unavailable. |
| REQ-GRANT-010 | P1 | THE SYSTEM SHALL notify recipients 72 h and 24 h before a grant expires, and SHALL surface expiring grants on the dashboard. |
| REQ-GRANT-011 | P1 | THE SYSTEM SHALL let the partner view their organisation's grants (by users with `grant.read`) with filters by family, status, recipient, purpose and expiry window. |
| REQ-GRANT-012 | P1 | THE SYSTEM SHALL record every grant lifecycle change (created, activated, accessed, expiry warned, expired, revoked) in an append-only grant history. |
| REQ-GRANT-013 | P1 | A grant SHALL be bound to its recipient partner user. Another user in the same organisation SHALL NOT use it. |

## 17. Zero-knowledge sharing (ZK)

| ID | Phase | Requirement |
|---|---|---|
| REQ-ZK-001 | P1 | THE SERVER SHALL store for each shared object: ciphertext (object storage or inline for ≤ 64 KiB), nonce, auth tag, AAD, crypto version and content hash. For each recipient it SHALL store: wrapped DEK, recipient key ID, permission (grant) reference, crypto version and expiry. |
| REQ-ZK-002 | P1 | WHEN a partner downloads authorised encrypted content, THE SERVER SHALL NOT possess the private key needed to decrypt it. |
| REQ-ZK-003 | P1 | THE CUSTOMER CLIENT SHALL wrap DEKs for each active key of each approved recipient. The server SHALL NOT perform wrapping. |
| REQ-ZK-004 | P1 | WHEN the family approves attribute-level sharing, THE CUSTOMER CLIENT SHALL create a field projection containing only the approved attributes, encrypt it under a fresh DEK, and wrap that DEK. It SHALL NOT share the DEK of the whole asset record. |
| REQ-ZK-005 | P1 | WHEN a partner client requests key material, THE SYSTEM SHALL return the wrapped DEK only if: the grant is active and covers the object; the requester is the grant recipient; the key ID belongs to the requester's current authenticated device; and the key is `ACTIVE`. |
| REQ-ZK-006 | P1 | IF the wrapped key's binding (grant ID, recipient key ID, share ID or crypto version) cannot be validated, THEN THE SYSTEM SHALL NOT return the ciphertext or the wrapped key, and SHALL audit a `share.integrity_failure` event. |
| REQ-ZK-007 | P1 | THE PARTNER CLIENT SHALL verify the customer's signature on the share manifest, and AEAD authenticity, before rendering decrypted content. If either fails, it SHALL display an integrity error and render nothing. |
| REQ-ZK-008 | P1 | THE PARTNER CLIENT SHALL keep decrypted plaintext only in memory. It SHALL NOT write plaintext to browser storage, service-worker caches or logs. It SHALL clear plaintext on logout, idle timeout, tab close, or receipt of a revocation event. |
| REQ-ZK-009 | P1 | THE SYSTEM SHALL serve ciphertext only through short-lived (≤ 60 s), single-object presigned URLs with `Cache-Control: no-store`, after authorisation. |
| REQ-ZK-010 | P1 | THE SYSTEM SHALL support at least two crypto versions at once, and SHALL reject unknown crypto versions. |
| REQ-ZK-011 | P1 | Where `DOWNLOAD` is not granted, THE PARTNER CLIENT SHALL offer view-only rendering with a visible watermark (viewer name, org, timestamp). THE SYSTEM SHALL document that view-only is a deterrent and an audit control, not a cryptographic guarantee. |
| REQ-ZK-012 | P1 | THE SYSTEM SHALL document clearly to customers and partners that revocation prevents future access, but cannot recall content a partner has already decrypted. |

## 18. Access revocation (REV)

| ID | Phase | Requirement |
|---|---|---|
| REQ-REV-001 | P1 | WHEN a family revokes a grant, a grant expires, a linked case ends (P2), an organisation is suspended or terminated, a partner user is offboarded, or a family ends the link, THE SYSTEM SHALL deny all subsequent API access dependent on the affected grants or relationship. |
| REQ-REV-002 | P1 | WHEN a grant is revoked or expires, THE SYSTEM SHALL mark its wrapped keys unretrievable. Future wrapped-DEK retrieval for that grant SHALL fail. |
| REQ-REV-003 | P1 | WHEN revocation occurs, THE SYSTEM SHALL publish a revocation event. Connected partner clients SHALL purge in-memory plaintext and cached metadata for the affected scope within 30 s while online. |
| REQ-REV-004 | P1 | WHEN an organisation is suspended, THE SYSTEM SHALL deny non-compliance access starting with the next request after the status change commits. |
| REQ-REV-005 | P1 | WHEN a user is disabled or offboarded, THE SYSTEM SHALL revoke all of that user's sessions, refresh tokens and device keys. |
| REQ-REV-006 | P1 | THE SYSTEM SHALL retain all audit evidence of revoked grants, links and users for the configured retention period. |
| REQ-REV-007 | P1 | WHEN revocation leaves open work (requests, tasks; cases in P2) without an authorised owner, THE SYSTEM SHALL flag the work for reassignment and notify Partner Admins. |

## 19. Partner employee offboarding (OFF)

| ID | Phase | Requirement |
|---|---|---|
| REQ-OFF-001 | P1 | WHEN Partner Owner/Admin offboards a user (step-up required), THE SYSTEM SHALL: disable the account; revoke all sessions, refresh tokens and device keys; revoke all grants where that user is the recipient; and require reassignment of their families, requests and tasks (cases in P2) to active users before the offboarding completes. |
| REQ-OFF-002 | P1 | THE SYSTEM SHALL retain the offboarded user's audit history and authored records with the user shown as "former member". |
| REQ-OFF-003 | P1 | THE SYSTEM SHALL prevent offboarding the last active Partner Owner. |
| REQ-OFF-004 | P1 | WHEN grants are revoked because of offboarding, THE SYSTEM SHALL notify affected families that access was withdrawn. It SHALL offer them a one-click consent request to the replacement user, which the partner initiates and the family must approve. |
| REQ-OFF-005 | P1 | THE SYSTEM SHALL support organisation offboarding (termination). It SHALL revoke everything per REQ-REV-001, end all family links, stop commission accrual after the final settlement, and produce a data-return/deletion attestation checklist. |

## 20. Document push to families (PUSH) — Phase 2

| ID | Phase | Requirement |
|---|---|---|
| REQ-PUSH-001 | P2 | THE SYSTEM SHALL let a user with `docpush.create` push a document to a visible family, choosing target category, optional asset, document type, period/date and context note. |
| REQ-PUSH-002 | P2 | THE PARTNER CLIENT SHALL encrypt the document locally under a fresh DEK and wrap it for the family recipients' active customer keys. Optionally, it also wraps for the sender's own key (sender copy). |
| REQ-PUSH-003 | P2 | THE SYSTEM SHALL hold a pushed document in a pending inbox outside the family vault until a family owner explicitly approves adding it (PRIN-05). |
| REQ-PUSH-004 | P2 | WHEN the family approves, THE SYSTEM SHALL record the acceptance, and the customer client SHALL import the document into the vault under the chosen category/asset. WHEN the family rejects, THE SYSTEM SHALL delete the pending ciphertext within 24 h and notify the partner. |
| REQ-PUSH-005 | P2 | THE SYSTEM SHALL enforce upload limits: 50 MiB maximum by default, an allow-listed declared MIME type set, a per-org daily quota, and ciphertext-length consistency with the declared size. |
| REQ-PUSH-006 | P2 | Pending pushes not acted upon within 30 days SHALL expire and be deleted. |
| REQ-PUSH-007 | P2 | The partner SHALL be able to withdraw a push before the customer accepts it. |

## 21. Cases and workflows (CASE, WF) — Phase 2

| ID | Phase | Requirement |
|---|---|---|
| REQ-CASE-001 | P2 | THE SYSTEM SHALL support cases with: case number, family, optional asset/category, organisation, assigned advisor, case type, status, priority, created date, target date, purpose, and links to requests, documents, tasks and conversations. |
| REQ-CASE-002 | P2 | THE SYSTEM SHALL maintain case status ∈ {`NEW`, `ASSESSMENT`, `WAITING_FOR_CUSTOMER`, `WAITING_FOR_PARTNER`, `WAITING_FOR_INSTITUTION`, `IN_PROGRESS`, `BLOCKED`, `COMPLETED`, `CANCELLED`}, with transitions per design §15.6. |
| REQ-CASE-003 | P2 | THE SYSTEM SHALL support case types including insurance claim, death claim, property sale, property transfer, will creation, succession, inheritance, tax filing, loan closure, nomination update, bank account closure, legal matter and estate administration. The list is configuration-driven. |
| REQ-CASE-004 | P2 | Creating a case SHALL NOT grant data access. Data needed for the case SHALL be requested through consent requests linked to the case. |
| REQ-WF-001 | P2 | THE SYSTEM SHALL store workflow definitions as versioned, schema-validated data containing ordered or dependent steps, owner role, target-offset days, required evidence types and completion rules. |
| REQ-WF-002 | P2 | WHEN a case is created with a workflow, THE SYSTEM SHALL pin the workflow definition version and create a workflow run with step instances. Later definition changes SHALL NOT alter running cases. |
| REQ-WF-003 | P2 | THE SYSTEM SHALL record for each step: status (`PENDING`, `IN_PROGRESS`, `BLOCKED`, `COMPLETED`, `SKIPPED`), owner, target date, completion date and evidence references (share IDs or request IDs, never plaintext). |
| REQ-WF-004 | P2 | THE PARTNER CLIENT SHALL render workflow steps from definition data. It SHALL NOT contain case-type-specific UI logic. |
| REQ-WF-005 | P2 | THE SYSTEM SHALL compute case SLA status (on track, at risk, breached) from step target dates. |

## 22. Tasks (TASK)

| ID | Phase | Requirement |
|---|---|---|
| REQ-TASK-001 | P1 | THE SYSTEM SHALL support tasks with: title, description, owner (type ∈ {`CUSTOMER`, `FAMILY_MEMBER`, `PARTNER_USER`, `TIJORI_COORDINATOR`, `EXTERNAL_PARTY`} plus reference), family, optional asset reference, case (P2), request, due date, priority, status ∈ {`OPEN`, `IN_PROGRESS`, `WAITING`, `COMPLETED`, `CANCELLED`}, created-by, and history. |
| REQ-TASK-002 | P1 | P1 SHALL support partner-user-owned tasks (follow-ups) linked to families and requests. P2 SHALL support customer, family-member, coordinator and external-party owners. |
| REQ-TASK-003 | P2 | WHEN a task is assigned to a customer or family member, THE SYSTEM SHALL deliver it to the customer client. Only the assignee SHALL be able to complete it. |
| REQ-TASK-004 | P1 | THE SYSTEM SHALL record every task field change in task history, with actor and timestamp. |
| REQ-TASK-005 | P1 | THE SYSTEM SHALL notify task owners of due tasks 24 h ahead and on overdue, according to notification preferences. |

## 23. Secure messaging (MSG) — Phase 2

| ID | Phase | Requirement |
|---|---|---|
| REQ-MSG-001 | P2 | THE SYSTEM SHALL support conversations scoped to a family, a case or a service request. Participants are the family's owners, authorised partner users and (optionally) Tijori coordinators. |
| REQ-MSG-002 | P2 | THE SYSTEM SHALL support message types: `TEXT`, `TASK`, `DOCUMENT_REQUEST`, `DOCUMENT_REFERENCE`, `STATUS_UPDATE`, `SYSTEM`, `QUOTE_CLARIFICATION`. |
| REQ-MSG-003 | P2 | A `DOCUMENT_REFERENCE` message SHALL carry only a share ID. Recipients SHALL access the content only through the grant. |
| REQ-MSG-004 | P2 | THE SYSTEM SHALL NOT copy vault data into messages. THE PARTNER CLIENT SHALL warn users before they send text matching sensitive patterns (PAN, Aadhaar, account numbers). |
| REQ-MSG-005 | P2 | THE SYSTEM SHALL encrypt message bodies at rest, enforce participant-only access, and support read receipts and unread counts. |
| REQ-MSG-006 | P2 | Messages SHALL be immutable after 15 minutes. Edits within the window SHALL keep history. Deletion SHALL produce a tombstone. |

## 24. Services, quotes, orders and payments (SVC, QUOTE, PAY) — Phase 2

| ID | Phase | Requirement |
|---|---|---|
| REQ-SVC-001 | P2 | THE SYSTEM SHALL let organisations publish service offerings (legal consultation, CA consultation, estate planning, property advisory, insurance claim assistance, valuation, family continuity review) with cities, languages and indicative pricing. |
| REQ-SVC-002 | P2 | THE SYSTEM SHALL implement the flow Request → Brief → Partner Accepts/Declines → Quote → Customer Approves → Payment → Service Starts → Case/Tasks → Completion → Feedback. Service request status ∈ {`REQUESTED`, `BRIEFED`, `ACCEPTED`, `DECLINED`, `QUOTED`, `QUOTE_ACCEPTED`, `PAYMENT_PENDING`, `IN_PROGRESS`, `COMPLETED`, `CANCELLED`}. |
| REQ-SVC-003 | P2 | A service brief SHALL contain only what the customer chose to include. Any vault data SHALL be shared through a grant. |
| REQ-QUOTE-001 | P2 | THE SYSTEM SHALL let a partner create a quote containing: professional fees (line items), taxes (GST computed by rule), Tijori fee where applicable, scope, deliverables, timeline, assumptions, expiry and terms. |
| REQ-QUOTE-002 | P2 | THE SYSTEM SHALL maintain quote status ∈ {`DRAFT`, `SENT`, `CLARIFICATION_REQUESTED`, `ACCEPTED`, `REJECTED`, `EXPIRED`, `SUPERSEDED`, `WITHDRAWN`}. A revision SHALL create a new version that supersedes the prior one. A quote SHALL be immutable once sent. |
| REQ-QUOTE-003 | P2 | THE SYSTEM SHALL let the customer accept, reject or request clarification. Acceptance SHALL record the quote version hash. |
| REQ-PAY-001 | P2 | THE SYSTEM SHALL process payments through an external PCI-DSS-compliant gateway. It SHALL NOT store or transmit card credentials through Tijori servers. |
| REQ-PAY-002 | P2 | THE SYSTEM SHALL maintain payment status ∈ {`PENDING`, `AUTHORISED`, `PAID`, `FAILED`, `REFUNDED`, `PARTIALLY_REFUNDED`}. It SHALL update status only from signature-verified gateway webhooks or server-side verified gateway API reads. |
| REQ-PAY-003 | P2 | THE SYSTEM SHALL process webhooks idempotently, keyed by gateway event ID, and SHALL keep an immutable payment event audit trail. |
| REQ-PAY-004 | P2 | THE SYSTEM SHALL store all monetary amounts as integer minor units (paise) with an ISO 4217 currency code. |

## 25. Referrals, campaigns, commissions and payouts (REF, CAMP, COMM, PAYOUT)

| ID | Phase | Requirement |
|---|---|---|
| REQ-REF-001 | P1 | WHEN an organisation becomes `ACTIVE` and its tier permits referrals, THE SYSTEM SHALL issue a unique referral ID, referral URL, QR code (SVG/PNG) and default campaign code. |
| REQ-REF-002 | P1 | THE SYSTEM SHALL track referral events: `CLICK`, `LEAD`, `SIGNUP`, `ACTIVATION`, `PAYMENT`, `SUBSCRIPTION`, `RENEWAL`, plus `COMMISSION` as a derived event. |
| REQ-REF-003 | P1 | THE SYSTEM SHALL apply versioned attribution rules. The default is last valid partner touch within a 90-day window before signup, locked at signup. Each attribution SHALL record the rule version applied. |
| REQ-REF-004 | P1 | THE SYSTEM SHALL de-duplicate clicks (per visitor fingerprint hash per 24 h) and SHALL filter known bots. It SHALL NOT store raw IPs for click events beyond a 24-hour truncated-hash window. |
| REQ-REF-005 | P1 | THE SYSTEM SHALL prevent self-referral, meaning a partner user referring their own account. It SHALL flag suspicious patterns (many signups from one device/IP range) for review. |
| REQ-REF-006 | P1 | THE SYSTEM SHALL let users with `referral.read` view the referral funnel per code/campaign: clicks, leads, signups, activations, paid, conversion rate. |
| REQ-REF-007 | P1 | Referral landing pages SHALL identify Tijori as the platform and data custodian, and SHALL link to Tijori's privacy notice. |
| REQ-COMM-001 | P1 | THE SYSTEM SHALL support versioned commission plans with models: percentage, fixed amount, tiered, recurring, first-year-only, lifetime referral, campaign incentive and custom enterprise (rule-expression). Plans are defined as data. |
| REQ-COMM-002 | P1 | WHEN a qualifying payment or subscription event occurs for an attributed customer, THE SYSTEM SHALL compute commission using the plan version in force on the event date, and SHALL record an immutable commission ledger entry with status `PENDING`. |
| REQ-COMM-003 | P1 | THE SYSTEM SHALL maintain commission status ∈ {`PENDING`, `APPROVED`, `ON_HOLD`, `REVERSED`, `PAID`}. A refund or chargeback SHALL create a reversing entry. Entries SHALL never be edited in place. |
| REQ-COMM-004 | P1 | THE SYSTEM SHALL approve commissions automatically after a configurable hold period (default 30 days), unless placed on hold. Tijori finance SHALL be able to approve or hold manually via the admin surface. |
| REQ-COMM-005 | P1 | THE SYSTEM SHALL show a commission dashboard: total referrals, paid customers, conversion, revenue generated, commission earned, approved, pending, paid and next payout date. |
| REQ-COMM-006 | P1 | Commission computation SHALL be deterministic and idempotent per source event. Recomputation SHALL produce identical results. |
| REQ-PAYOUT-001 | P2 | THE SYSTEM SHALL batch approved commissions into payouts on a configurable schedule. It SHALL apply tax deductions per configuration (e.g. TDS) and record payout status ∈ {`SCHEDULED`, `PROCESSING`, `PAID`, `FAILED`, `CANCELLED`}. |
| REQ-PAYOUT-002 | P2 | THE SYSTEM SHALL pay out only to a verified bank account (`BANK_ACCOUNT` verification `VERIFIED`). A bank change SHALL place pending payouts on hold for 72 h. |
| REQ-CAMP-001 | P2 | THE SYSTEM SHALL support campaigns with name, audience, period, landing content, campaign code and campaign commission plan. Organisations can join eligible campaigns. |
| REQ-CAMP-002 | P2 | THE SYSTEM SHALL track per campaign: invitations, leads, signups, paid users, conversion, revenue and campaign commission. |

## 26. Tiers, co-branding and training (TIER, BRAND, TRN)

| ID | Phase | Requirement |
|---|---|---|
| REQ-TIER-001 | P1 | THE SYSTEM SHALL support configurable tiers (Connector, Referral Partner, Certified Continuity Partner, Family Office Alliance, Institutional Alliance). Each tier holds versioned limits/entitlements: commission plan, max team users, lead access, training requirements, API access, support SLA, analytics, branding and white-label. |
| REQ-TIER-002 | P1 | THE SYSTEM SHALL enforce tier entitlements server-side. For example, inviting a user beyond the tier's max team users SHALL return `403 TIER_LIMIT_REACHED`. |
| REQ-BRAND-001 | P3 | WHERE the tier allows co-branding, THE SYSTEM SHALL support partner logo, co-branded landing page, contact details, campaign URL and partner-specific onboarding page. |
| REQ-BRAND-002 | P3 | Co-branded pages SHALL always display "Powered by Tijori" and Tijori's privacy/security identity. Co-branding SHALL NOT allow hiding Tijori's role as data custodian. |
| REQ-BRAND-003 | P3 | Uploaded logos SHALL be validated (raster formats only, or sanitised SVG; size limits) and served from a separate static origin. |
| REQ-TRN-001 | P2 | THE SYSTEM SHALL provide training modules (product, security, privacy/DPDP, zero-knowledge, onboarding, sales, objection handling, service workflow, partner ethics) with status ∈ {`NOT_STARTED`, `IN_PROGRESS`, `ASSESSMENT_PENDING`, `CERTIFIED`, `EXPIRED`}. |
| REQ-TRN-002 | P2 | WHERE a tier or role requires a certification, THE SYSTEM SHALL block the gated capability (e.g. `consent.request.create`) until the user is `CERTIFIED`, and SHALL notify the user 30 days before expiry. |

## 27. Support, notifications, audit, privacy, AI

### 27.1 Support (SUP) — Phase 2

| ID | Phase | Requirement |
|---|---|---|
| REQ-SUP-001 | P2 | THE SYSTEM SHALL let partner users raise tickets with category ∈ {`TECHNICAL`, `BILLING`, `CLIENT_ISSUE`, `COMPLIANCE`, `FEATURE_REQUEST`, `ESCALATION`}, priority and attachments. Tickets SHALL NOT include vault plaintext; a ticket references a family by ID only. |
| REQ-SUP-002 | P2 | THE SYSTEM SHALL support in-app chat with Tijori support, tracked against tickets. |
| REQ-SUP-003 | P1 | Until P2, THE SYSTEM SHALL provide a support contact page and a compliance-query email route. |

### 27.2 Notifications (NOTIF)

| ID | Phase | Requirement |
|---|---|---|
| REQ-NOTIF-001 | P1 | THE SYSTEM SHALL generate notifications for: new assigned family, customer approval, customer denial, document received, request completed, task due, access expiring, access revoked, commission approved. P2 adds case updated, quote accepted, payment completed and message received. |
| REQ-NOTIF-002 | P1 | THE SYSTEM SHALL deliver notifications in-app and by email (P1), and by web push (P2). WhatsApp SHALL be used only where the recipient has opted in and an approved provider is integrated (P2). |
| REQ-NOTIF-003 | P1 | Email/push/WhatsApp notification content SHALL contain no vault data and no family-identifying detail beyond the family display name. It SHALL deep-link to the portal. |
| REQ-NOTIF-004 | P1 | THE SYSTEM SHALL let users set per-event channel preferences. Security notifications (new device, session revoked, access revoked) SHALL be non-optional. |
| REQ-NOTIF-005 | P1 | THE SYSTEM SHALL deliver notifications asynchronously through queues. It SHALL retry with exponential backoff and record delivery status and failures. |

### 27.3 Audit (AUD)

| ID | Phase | Requirement |
|---|---|---|
| REQ-AUD-001 | P1 | THE SYSTEM SHALL audit every state-changing action, every data-grant use (share/key retrieval), every authentication event and every authorisation denial. |
| REQ-AUD-002 | P1 | Each audit event SHALL record: event ID, event type, actor (type + ID), organisation, actor roles at time of event, family, object type + ID, action, purpose, grant ID, timestamp (UTC), session ID, device ID, IP (truncated or encrypted per policy), user-agent hash, risk score, result (`ALLOWED`/`DENIED`/`FAILED`), reason code and request ID. |
| REQ-AUD-003 | P1 | Audit events SHALL NOT contain: plaintext sensitive fields, passwords, OTPs, recovery codes, private keys, DEKs, wrapped DEKs, access/refresh tokens, or document contents. A redaction filter SHALL enforce this at write time and a test SHALL verify it. |
| REQ-AUD-004 | P1 | THE SYSTEM SHALL write audit events for state changes in the same database transaction as the change. |
| REQ-AUD-005 | P1 | THE SYSTEM SHALL make audit storage append-only, with hash-chained seals per partition (design §17), and SHALL replicate to WORM object storage (Object Lock, compliance mode) within 15 minutes. |
| REQ-AUD-006 | P1 | THE SYSTEM SHALL let users with `audit.read` search their organisation's audit events by date, actor, family, action and result, and export them with step-up. |
| REQ-AUD-007 | P1 | THE SYSTEM SHALL let families see, via the customer API, every partner access to their data: who, what scope, when, purpose and grant. |
| REQ-AUD-008 | P1 | THE SYSTEM SHALL retain audit events for a configurable period (default 8 years, subject to legal confirmation). |

### 27.4 Privacy / DPDP (PRIV)

| ID | Phase | Requirement |
|---|---|---|
| REQ-PRIV-001 | P1 | Every partner data access SHALL be traceable to a purpose, recipient, scope, duration, approval and current status (withdrawn or expired). |
| REQ-PRIV-002 | P1 | THE SYSTEM SHALL let a family withdraw any grant or link at any time, as easily as it was given. |
| REQ-PRIV-003 | P1 | THE SYSTEM SHALL maintain the full consent history per family and per organisation. |
| REQ-PRIV-004 | P1 | THE SYSTEM SHALL use a controlled purpose taxonomy (e.g. `TAX_FILING`, `INSURANCE_CLAIM`, `ESTATE_PLANNING`, `READINESS_REVIEW`, `PROPERTY_TRANSACTION`, `LEGAL_ADVICE`, `ONBOARDING_SUPPORT`). Every consent request SHALL carry one purpose code. |
| REQ-PRIV-005 | P1 | THE SYSTEM SHALL apply retention rules per data class: link records, requests, grants metadata, audit, referral clicks, notifications, pending pushes. Each class has a configurable retention period and a scheduled purge job. |
| REQ-PRIV-006 | P2 | THE SYSTEM SHALL support grievance records raised by families against partners, with assignment to Tijori compliance, SLA tracking and resolution. |
| REQ-PRIV-007 | P2 | THE SYSTEM SHALL support breach/incident records: detection, triage, affected scope, notifications and partner incident reports. Each record has configurable notification deadlines (to be confirmed by counsel). |
| REQ-PRIV-008 | P1 | THE SYSTEM SHALL support correction and deletion requests about partner-held metadata (e.g. invitation contact details entered by the partner). |
| REQ-PRIV-009 | P1 | THE SYSTEM SHALL capture data-minimisation at request time: consent request UIs SHALL require the partner to select specific fields/documents, and SHALL warn when a request targets a whole category. |

### 27.5 AI (AI) — Phase 3

| ID | Phase | Requirement |
|---|---|---|
| REQ-AI-001 | P3 | AI features SHALL operate by default only on safe metadata, workflow state, missing-field indicators and expressly consented data. |
| REQ-AI-002 | P3 | THE SYSTEM SHALL NOT send protected zero-knowledge plaintext to any cloud AI service without a specific, purpose-bound, customer-approved grant that names the AI processing. |
| REQ-AI-003 | P3 | AI outputs presented to partners SHALL be labelled as suggestions, and SHALL require human confirmation before any customer-facing action. |

---

## 28. Security requirements (SEC)

| ID | Phase | Requirement |
|---|---|---|
| REQ-SEC-001 | P1 | THE SYSTEM SHALL serve all surfaces over TLS 1.3 only at the edge (TLS 1.2 disabled) with HSTS (`max-age=63072000; includeSubDomains; preload`). |
| REQ-SEC-002 | P1 | THE SYSTEM SHALL front all public endpoints with Cloudflare WAF (OWASP managed rules), DDoS protection and bot management. The origin SHALL accept only Cloudflare traffic (authenticated origin pulls / mTLS). |
| REQ-SEC-003 | P1 | THE SYSTEM SHALL send a strict CSP (`default-src 'self'`; no `unsafe-inline` scripts; `wasm-unsafe-eval` only as required by the Flutter renderer; `frame-ancestors 'none'`; `object-src 'none'`; `base-uri 'none'`). It SHALL also send `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy` (deny unused features), and COOP/CORP same-origin. |
| REQ-SEC-004 | P1 | THE SYSTEM SHALL restrict CORS to the exact `https://partner.tijori.ai` origin per environment. Credentialed wildcard origins are prohibited. |
| REQ-SEC-005 | P1 | THE SYSTEM SHALL protect cookie-authenticated endpoints (refresh, logout) with SameSite=Strict plus a CSRF double-submit token. |
| REQ-SEC-006 | P1 | THE SYSTEM SHALL use parameterised queries/ORM only. Raw SQL with string interpolation SHALL fail CI static analysis. |
| REQ-SEC-007 | P1 | THE SYSTEM SHALL validate all input with Pydantic schemas: strict types, length limits, enum checks, and rejection of unknown fields (`extra=forbid`). |
| REQ-SEC-008 | P1 | THE SYSTEM SHALL prevent SSRF. It SHALL make no server-side fetch of user-supplied URLs except through an allow-listed egress proxy that blocks private/link-local/metadata IP ranges. |
| REQ-SEC-009 | P1 | THE SYSTEM SHALL apply rate limits per IP, per user and per organisation, with stricter limits on auth, consent and export endpoints. It SHALL return `429 RATE_LIMITED` with `Retry-After`. |
| REQ-SEC-010 | P1 | Uploads SHALL go directly to object storage through presigned, size-limited, content-type-pinned URLs with server-generated keys. Non-ZK uploads (onboarding evidence) SHALL be malware-scanned before use. |
| REQ-SEC-011 | P1 | THE SYSTEM SHALL keep secrets only in a secrets manager. No secret SHALL exist in source, images or environment files committed to VCS. Secret scanning SHALL run in CI and pre-commit. |
| REQ-SEC-012 | P1 | THE SYSTEM SHALL encrypt databases, backups, queues-at-rest and object storage with KMS-managed keys. |
| REQ-SEC-013 | P1 | CI SHALL run SAST (Semgrep, Bandit, dart analyze with custom lints), dependency scanning (pip-audit, OSV for pub), container scanning, IaC scanning, and DAST (OWASP ZAP baseline against staging). Critical/high findings SHALL block release. |
| REQ-SEC-014 | P1 | THE SYSTEM SHALL undergo an independent penetration test before production launch of each phase. |
| REQ-SEC-015 | P1 | Partner and admin identity realms SHALL use separate user tables, token signing keys, audiences and session stores. |
| REQ-SEC-016 | P1 | All idempotent-critical POST operations (consent request, information request create, document push, quote send, payment initiation, payout, user invite) SHALL require an `Idempotency-Key` header. A repeat with the same key and the same body SHALL return the original response. A repeat with the same key and a different body SHALL return `422 IDEMPOTENCY_KEY_REUSED`. |
| REQ-SEC-017 | P1 | THE SYSTEM SHALL never return stack traces or internal identifiers in error responses outside development. |

## 29. Non-functional requirements (NFR)

### 29.1 Performance

| ID | Phase | Requirement |
|---|---|---|
| REQ-PERF-001 | P1 | Cached simple reads SHALL have server-side p95 < 150 ms, measured at the API edge, excluding client network. |
| REQ-PERF-002 | P1 | Normal API calls SHALL have p95 < 250 ms. |
| REQ-PERF-003 | P1 | Complex workflow queries (dashboard aggregate, filtered family list, case detail) SHALL have p95 < 400 ms. |
| REQ-PERF-004 | P1 | The error rate (5xx, excluding fail-closed 503s caused by injected dependency failure in tests) SHALL be < 1% at the expected peak load profile (design §22.1). |
| REQ-PERF-005 | P1 | All list endpoints SHALL be paginated and index-backed. CI SHALL include a query-count assertion test that detects N+1 patterns on list endpoints. |
| REQ-PERF-006 | P1 | Slow operations (notifications, commission computation, report generation, malware scans, exports) SHALL run in background workers, never inline in request handling. |
| REQ-PERF-007 | P1 | THE PARTNER CLIENT SHALL acknowledge interactions within 100 ms (optimistic UI or progress indicator). First load of the authenticated shell SHALL be ≤ 3 s at p75 on a 10 Mbps connection. |

### 29.2 Scalability and availability

| ID | Phase | Requirement |
|---|---|---|
| REQ-SCAL-001 | P1 | API instances SHALL be stateless and horizontally scalable behind a load balancer. |
| REQ-SCAL-002 | P1 | THE SYSTEM SHALL use PgBouncer (transaction pooling) between API/workers and PostgreSQL. |
| REQ-SCAL-003 | P1 | THE SYSTEM SHALL support at least 1,000 concurrently active users platform-wide and thousands of partner users. It SHALL be able to scale linearly by adding API/worker instances. |
| REQ-SCAL-004 | P1 | THE SYSTEM SHALL use event-driven processing via transactional outbox → message broker. Consumers SHALL be idempotent. |
| REQ-AVAIL-001 | P1 | Production availability target: 99.9% monthly for the partner API. |
| REQ-AVAIL-002 | P1 | Recovery objectives: RPO ≤ 5 minutes and RTO ≤ 4 hours for regional failure. Restore drills SHALL run quarterly. |

### 29.3 Observability

| ID | Phase | Requirement |
|---|---|---|
| REQ-OBS-001 | P1 | THE SYSTEM SHALL emit OpenTelemetry traces and metrics. Metrics SHALL include API p50/p95/p99 per route, DB latency, cache latency, error rate, permission denials, authentication failures, queue depth, request count, document-request latency, notification failures and commission-processing failures. P2 adds case SLA metrics. |
| REQ-OBS-002 | P1 | THE SYSTEM SHALL emit structured JSON logs with request ID and trace ID. A PII-redaction processor SHALL drop or mask sensitive keys. |
| REQ-OBS-003 | P1 | THE SYSTEM SHALL report exceptions to Sentry (or equivalent) with PII scrubbing enabled and request bodies excluded. |
| REQ-OBS-004 | P1 | THE SYSTEM SHALL define SLO-based alerts (burn-rate) for availability and latency, and alerts for spikes in authentication failures or permission denials. |

### 29.4 UX and accessibility

| ID | Phase | Requirement |
|---|---|---|
| REQ-UX-001 | P1 | THE PARTNER CLIENT SHALL implement the navigation in design §19.3. Items for later phases SHALL be hidden until delivered. |
| REQ-UX-002 | P1 | THE PARTNER CLIENT SHALL meet WCAG 2.2 AA. Requirements: base font ≥ 16 px (body default 16 px, tables 15 px minimum), contrast ≥ 4.5:1, click targets ≥ 44×44 px, visible focus, full keyboard operation, and Flutter semantics enabled for screen readers. |
| REQ-UX-003 | P1 | THE PARTNER CLIENT SHALL use a reusable design system (tokens, typography, buttons, inputs, tables, cards, status chips, empty states, dialogs, toasts). The visual language is premium white and blue with no decorative animation. Motion is ≤ 200 ms and respects reduced-motion settings. |
| REQ-UX-004 | P1 | Every list and widget SHALL have loading, empty, error and permission-denied states. |
| REQ-UX-005 | P1 | Every status SHALL be shown with text plus colour, never colour alone. |
| REQ-UX-006 | P1 | Forms SHALL validate on the client for UX and on the server authoritatively. Server field errors SHALL map to form fields. |
| REQ-UX-007 | P1 | THE PARTNER CLIENT SHALL be desktop-first and fully usable from 1280 px. It SHALL degrade gracefully to tablet (≥ 768 px) and remain usable on mobile for read and approve-style tasks. |
| REQ-UX-008 | P1 | Data-access screens SHALL show the active grant's purpose, scope and time remaining. |

### 29.5 Testing

| ID | Phase | Requirement |
|---|---|---|
| REQ-TEST-001 | P1 | Each module SHALL have unit tests, API integration tests (against real PostgreSQL/Redis in containers) and repository tests. |
| REQ-TEST-002 | P1 | THE SYSTEM SHALL maintain an authorisation matrix test suite. For every protected endpoint it SHALL verify: correct partner allowed; other partner denied (404); same org correct role allowed; wrong role denied (403); unrelated family denied (404); expired permission denied; revoked permission denied; suspended partner denied; anonymous denied (401); tampered ID denied (404). |
| REQ-TEST-003 | P1 | THE SYSTEM SHALL include zero-knowledge envelope tests covering: RFC 9180 test vectors; wrap/unwrap round-trip across the customer and partner implementations; AAD tamper detection; wrong-recipient failure; and a server-side assertion that no plaintext or private key reaches any API payload, log or DB row. |
| REQ-TEST-004 | P1 | THE SYSTEM SHALL include Flutter widget tests for all design-system components and screens, golden tests for key screens, and Playwright E2E tests for critical journeys. |
| REQ-TEST-005 | P1 | THE SYSTEM SHALL include k6 load tests that verify REQ-PERF-001 to REQ-PERF-004 before each phase release. |
| REQ-TEST-006 | P1 | THE SYSTEM SHALL include security tests: IDOR/BOLA fuzzing over ID parameters, mass-assignment tests, CSRF tests, header tests, rate-limit tests, fail-closed fault injection (Redis down, DB down, broker down), and log redaction tests. |

## 30. Definition of Done (applies to every feature)

A feature is done only when **all** of the following are true:

1. Its requirement(s) are implemented and traced in tasks.md.
2. UI is implemented, including loading, empty, error and denied states.
3. API is implemented and documented in OpenAPI.
4. DB migration exists, is reversible where safe, and has been reviewed.
5. Authorisation is enforced through the PDP and covered by matrix tests.
6. Privacy purpose is mapped (purpose code and data class).
7. Audit events are generated and redaction-tested.
8. Error states are handled with documented error codes.
9. Unit, integration and security tests pass in CI.
10. Performance impact is reviewed (query plan, index, p95 measured in staging).
11. Documentation is updated (API reference, runbook, changelog).

## 31. Assumptions and open questions

Assumptions (A-) and open questions (Q-) are tracked here. Design and tasks state any default they adopt.

| ID | Item |
|---|---|
| A-01 | The core Tijori platform already provides: customer identity; family/member model; a per-user customer key pair (encryption and signing); per-object DEK envelope encryption of vault objects; readiness signals published by the customer client as safe metadata. |
| A-02 | The customer client team will implement the consent-approval UI and client-side wrapping against the API contract in design §13.5. |
| A-03 | Cloud: AWS `ap-south-1` (Mumbai) primary and `ap-south-2` (Hyderabad) DR, behind Cloudflare. |
| A-04 | Frontend is Flutter Web (Dart). See Q-01. |
| A-05 | Payment gateway is an India-licensed PA/PG (e.g. Razorpay or Cashfree) behind a provider-neutral port. |
| Q-01 | The brief lists Flutter/Dart **and** Vite and refers to React components. These conflict. **Resolved 2026-10-04:** Flutter Web, approved with the specs. Vite is not used, and "React components" is read as "Flutter widgets". |
| Q-02 | Recipient key trust: is a key-transparency log required for P1, or is first-device trust plus cross-signing and fingerprint display acceptable until P3? |
| Q-03 | Malware scanning of ZK-encrypted content is not possible server-side. Is client-side validation plus sandboxed rendering acceptable (design §8.9)? |
| Q-04 | Should messaging be end-to-end encrypted (P2), or is server-side at-rest encryption with the sensitive-data guard acceptable? |
| Q-05 | DPDP role classification of partners (independent Data Fiduciary vs Data Processor) per service type. Also: retention periods and breach-notification timelines. Needs legal counsel. |
| Q-06 | Commission tax treatment (TDS under applicable sections, GST on commissions, self-billing invoices). Needs finance. |
| Q-07 | Verification providers: PAN/GSTIN/CIN API providers, and the professional-credential verification method (ICAI, Bar Council — likely manual in P1). |
| Q-08 | Merchant of record and Tijori fee model for marketplace services (P2). |
| Q-09 | Partner private-key loss: is an encrypted key backup (passphrase-wrapped, stored server-side) acceptable? Or must loss of all devices require customer re-approval? The default is re-approval. |
| Q-10 | Attribution conflicts when multiple partners touch the same family. |
| Q-11 | Should Tijori coordinators participate in partner conversations and cases, and with what visibility? |
