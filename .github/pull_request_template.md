## Task

Task ID(s): T-___   ·   Requirements: REQ-___

## What changed

<!-- Short description of the change and why. -->

## Definition of Done (tasks.md §0.2)

- [ ] Requirement(s) implemented and traced in tasks.md
- [ ] UI implemented with loading / empty / error / denied states (if user-facing)
- [ ] API documented in OpenAPI
- [ ] Alembic migration exists and reviewed (if schema changed); RLS coverage test passes
- [ ] Authorisation goes through the PDP; authz-matrix spec added for new routes
- [ ] Privacy purpose and data class mapped
- [ ] Audit events emitted; redaction test passes
- [ ] Error codes registered and documented
- [ ] Unit, integration and security tests pass in CI
- [ ] `EXPLAIN (ANALYZE, BUFFERS)` attached for new queries; p95 impact reviewed
- [ ] Docs and changelog updated

## Security checklist (tasks.md §0.3)

- [ ] No authorisation input taken from the client (role, org, family, permission)
- [ ] New routes registered via `SecureRouter` with `authorize(...)` or `@public`
- [ ] Input models use `extra="forbid"` with strict types and length limits
- [ ] No secrets, keys, OTPs, tokens or vault data in logs, audit, events or errors
- [ ] Fails closed on dependency errors
