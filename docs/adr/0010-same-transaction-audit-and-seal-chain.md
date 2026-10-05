# ADR-10: Same transaction audit and seal chain

- **Status**: Accepted
- **Date**: 2026-10-04
- **Requirements**: REQ-AUD-*

## Decision

**Audit in the same transaction** as state changes. A periodic **seal chain** (Merkle root per partition window, chained) is replicated to S3 Object Lock. "No audit, no key material."

## Rationale

Tamper evidence and completeness.

## Consequences

See the related design sections in [design.md](../../specs/partner-portal/design.md). Changing this decision needs a new ADR that supersedes this one, plus updates to requirements.md and tasks.md.
