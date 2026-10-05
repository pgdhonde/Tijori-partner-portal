# ADR-11: Signed keyset cursors

- **Status**: Accepted
- **Date**: 2026-10-04
- **Requirements**: REQ-FAM-003, REQ-PERF-005

## Decision

**Opaque, HMAC-signed keyset cursors** for pagination.

## Rationale

Stable performance; cursors cannot be tampered with.

## Consequences

See the related design sections in [design.md](../../specs/partner-portal/design.md). Changing this decision needs a new ADR that supersedes this one, plus updates to requirements.md and tasks.md.
