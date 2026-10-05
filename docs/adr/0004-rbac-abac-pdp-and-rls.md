# ADR-04: Rbac abac pdp and rls

- **Status**: Accepted
- **Date**: 2026-10-04
- **Requirements**: REQ-AUTHZ-001..012

## Decision

**Two-layer authorisation**: capabilities (RBAC) + data grants (consent ABAC), evaluated by one PDP. Tenant isolation is enforced again with **PostgreSQL RLS**.

## Rationale

Defence in depth against IDOR/BOLA.

## Consequences

See the related design sections in [design.md](../../specs/partner-portal/design.md). Changing this decision needs a new ADR that supersedes this one, plus updates to requirements.md and tasks.md.
