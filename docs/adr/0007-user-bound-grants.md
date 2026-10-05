# ADR-07: User bound grants

- **Status**: Accepted
- **Date**: 2026-10-04
- **Requirements**: REQ-GRANT-013, REQ-KEY-008

## Decision

Grants are **user-bound** (recipient partner user). Organisation is recorded but is not itself a recipient in P1.

## Rationale

ZK requires a concrete recipient key. Org-held keys come with enterprise KMS (P3).

## Consequences

See the related design sections in [design.md](../../specs/partner-portal/design.md). Changing this decision needs a new ADR that supersedes this one, plus updates to requirements.md and tasks.md.
