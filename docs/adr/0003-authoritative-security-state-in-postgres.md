# ADR-03: Authoritative security state in postgres

- **Status**: Accepted
- **Date**: 2026-10-04
- **Requirements**: REQ-AUTH-014, REQ-AUTHZ-006/007, REQ-REV-004

## Decision

**Authoritative security state lives in PostgreSQL.** Sessions, user/org status and grants are read from PG on every request. Redis holds only non-authoritative caches, rate-limit counters and ephemeral data.

## Rationale

Makes revocation immediate and fail-closed without a cache-coherence problem.

## Consequences

See the related design sections in [design.md](../../specs/partner-portal/design.md). Changing this decision needs a new ADR that supersedes this one, plus updates to requirements.md and tasks.md.
