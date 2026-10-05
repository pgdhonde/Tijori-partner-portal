# ADR-13: Aws mumbai hyderabad managed services

- **Status**: Accepted
- **Date**: 2026-10-04
- **Requirements**: A-03, REQ-AVAIL-*

## Decision

AWS `ap-south-1` primary and `ap-south-2` DR. ECS Fargate, RDS PostgreSQL 16 Multi-AZ, ElastiCache Redis 7, Amazon MQ (RabbitMQ), S3, KMS, Secrets Manager. Terraform.

## Rationale

Managed services reduce operational risk. Data stays in India.

## Consequences

See the related design sections in [design.md](../../specs/partner-portal/design.md). Changing this decision needs a new ADR that supersedes this one, plus updates to requirements.md and tasks.md.
