# DAST findings triage (T-131)

**Audience:** the engineer on security rotation. **Applies to:** `.github/workflows/dast.yml` runs (weekly, and before every release).

## What runs

| Job | Target | Auth | Fails the run on |
|---|---|---|---|
| ZAP baseline | Staging SPA (`vars.STAGING_PARTNER_URL`) | None | Any rule marked `FAIL` in `.zap/rules.tsv` |
| ZAP API scan | Every operation in `frontend/openapi/partner.json` against staging | Dedicated scan account (Viewer role, synthetic organisation, staging only) | Any `FAIL` rule, any HIGH alert |

The scan account's credentials live only in the `staging` GitHub environment (`DAST_EMAIL`, `DAST_PASSWORD`, `DAST_TOTP_SECRET`). Never point the workflow at production, and never give the scan account access to real data.

## Severity and deadlines

| ZAP risk | Our severity | Fix by | Release |
|---|---|---|---|
| High | Critical or high | 2 working days | **Blocked** until fixed and re-scanned |
| Medium | Medium | Next release, at most 30 days | Allowed with a ticket and an owner |
| Low or informational | Low | Backlog | Allowed |

A finding is **accepted** only if it is a false positive or does not apply. Accept it by adding a rule to `.zap/rules.tsv` as `IGNORE`, in a reviewed pull request, with the reason in the third column. Never accept a finding by turning off a rule wholesale.

## Steps for each new finding

1. Reproduce it against staging, using the request ZAP recorded.
2. Decide its class: real, false positive, or not applicable. Record the decision in the issue ZAP opened.
3. If it is real:
   - Fix it, and add a regression test in `backend/tests/security/` (headers, CSRF, mass assignment or ID swapping), or in a module's own tests.
   - Re-run the workflow (`workflow_dispatch`) and link the green run in the issue.
4. If it is not real, add the `IGNORE` rule with its reason, as described above.
5. Before each release, clear the release candidate:
   - Run the workflow with the `release` input set to the tag.
   - The release needs this run green, with no open high findings.

## Related checks in CI

These checks run on every pull request:
- `backend/tests/security/` covers headers on every route, CSRF, mass assignment, and cross-tenant ID swapping.
- The authorisation matrix.
- Semgrep, Bandit, pip-audit, OSV and Trivy, in `security.yml`.

DAST adds what only a running deployment shows: TLS and proxy headers, the CDN, and real routing.
