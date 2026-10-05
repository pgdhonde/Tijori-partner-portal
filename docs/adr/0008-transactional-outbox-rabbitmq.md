# ADR-08: Transactional outbox rabbitmq

- **Status**: Accepted
- **Date**: 2026-10-04
- **Requirements**: REQ-SCAL-004, REQ-PERF-006

## Decision

**Transactional outbox → RabbitMQ topic exchange → idempotent consumers** (aio-pika). The scheduler uses PG advisory-lock leader election.

## Rationale

Reliable events without dual-write risk.

## Consequences

See the related design sections in [design.md](../../specs/partner-portal/design.md). Changing this decision needs a new ADR that supersedes this one, plus updates to requirements.md and tasks.md.
