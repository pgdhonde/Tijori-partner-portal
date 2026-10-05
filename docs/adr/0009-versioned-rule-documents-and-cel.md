# ADR-09: Versioned rule documents and cel

- **Status**: Accepted
- **Date**: 2026-10-04
- **Requirements**: PRIN-09, REQ-COMM-001, REQ-WF-001

## Decision

Business rules (workflows, commissions, attribution, checklists, tiers, next-best-action) are **versioned JSON documents validated by JSON Schema**. Custom commission logic uses sandboxed **CEL** expressions.

## Rationale

No hard-coded business logic. Rules are deterministic and auditable.

## Consequences

See the related design sections in [design.md](../../specs/partner-portal/design.md). Changing this decision needs a new ADR that supersedes this one, plus updates to requirements.md and tasks.md.
