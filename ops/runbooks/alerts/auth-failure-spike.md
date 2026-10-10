# Sign-in failure spike

**Alert:** `AuthFailureSpike` (security, page). It fires when sign-in failures stay above 5 times the
daily baseline, and above 0.2 per second, for 5 minutes.

## Triage

1. On the **AuthN / AuthZ** dashboard, see which `type` is spiking:

   | Type | Likely cause |
   |---|---|
   | `AUTH_INVALID_CREDENTIALS` across many accounts | Credential stuffing |
   | `AUTH_MFA_INVALID` | Someone holds valid passwords. Treat this as more serious |
   | `AUTH_TOKEN_INVALID` | A broken email link, or someone guessing link tokens |
   | `AUTH_CSRF_FAILED` | A broken client release, or a cross-site attempt |

2. Was there a frontend release in the last hour? A broken login form looks like a spike. Roll back.
3. In Cloudflare analytics, check whether the source IPs are concentrated or spread out, and their
   ASNs and countries.

## Mitigate

- Account lockout and per-IP rate limits already apply. Check that `RATE_LIMITED` responses rise
  alongside the failures.
- For distributed credential stuffing, add a Cloudflare custom rule with a managed challenge for
  `/api/v1/partner/auth/*`, in the Cloudflare dashboard. Afterwards, add the rule to
  `infra/cloudflare` so the next apply does not remove it.
- If `AUTH_MFA_INVALID` is concentrated on specific accounts:
  - Find the organisation with `GET /api/v1/admin/partners/organisations/{org_id}` (the user and
    organisation UUIDs are in the `auth.login_failed` audit rows).
  - Contact the organisation's Owner and advise a password change.
  - The Owner can disable the user, which ends their sessions at once. If the Owner cannot be
    reached and the account is being used, suspend the organisation
    (`POST /api/v1/admin/partners/organisations/{org_id}/suspend`).
