# ADR-06: Field projections for attribute sharing

- **Status**: Accepted
- **Date**: 2026-10-04
- **Requirements**: REQ-ZK-004, REQ-GRANT-006

## Decision

**Attribute-level sharing via field projections**: a fresh DEK encrypts only the approved attributes.

## Rationale

Minimisation without per-field DEKs in the vault.

## Consequences

See the related design sections in [design.md](../../specs/partner-portal/design.md). Changing this decision needs a new ADR that supersedes this one, plus updates to requirements.md and tasks.md.
