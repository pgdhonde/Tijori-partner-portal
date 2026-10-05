# ADR-01: Modular monolith three entrypoints

- **Status**: Accepted
- **Date**: 2026-10-04
- **Requirements**: PRIN-07, PRIN-13, REQ-SEC-015

## Decision

**Modular monolith** (one Python codebase) with **three API entrypoints**: `partner_api`, `customer_partner_api` (consent endpoints mounted into the customer surface) and `admin_partner_api`. Each is deployed as a separate service with its own ingress, token audience and DB role.

## Rationale

Single deployable unit for velocity, while keeping hard privilege separation between surfaces.

## Consequences

See the related design sections in [design.md](../../specs/partner-portal/design.md). Changing this decision needs a new ADR that supersedes this one, plus updates to requirements.md and tasks.md.
