# ADR-05: Client side hpke envelope encryption

- **Status**: Accepted
- **Date**: 2026-10-04
- **Requirements**: REQ-ZK-*, REQ-KEY-*

## Decision

**Client-side envelope encryption** using HPKE (RFC 9180) suite `TJ-SHARE-v1` = DHKEM(X25519, HKDF-SHA256) + HKDF-SHA256 + AES-256-GCM. A P-256 fallback suite exists. Signatures use Ed25519. The customer client wraps; the partner client unwraps; the server only stores and authorises.

## Rationale

Zero-knowledge preserved, using a standard, test-vectored construction. Crypto agility comes from the suite ID.

## Consequences

See the related design sections in [design.md](../../specs/partner-portal/design.md). Changing this decision needs a new ADR that supersedes this one, plus updates to requirements.md and tasks.md.
