# ADR-12: Hosted redirect payment checkout

- **Status**: Accepted
- **Date**: 2026-10-04
- **Requirements**: REQ-PAY-001, REQ-SEC-003

## Decision

**Hosted-redirect payment checkout**. The SPA never embeds gateway JS.

## Rationale

Keeps CSP strict and PCI scope minimal.

## Consequences

See the related design sections in [design.md](../../specs/partner-portal/design.md). Changing this decision needs a new ADR that supersedes this one, plus updates to requirements.md and tasks.md.
