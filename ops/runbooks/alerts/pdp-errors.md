# Policy decision errors

**Alert:** `PolicyDecisionErrors` (page).

The policy decision point (PDP) raised an unexpected error. The request was answered 503 and
audited with reason `PDP_ERROR`. This is fail closed (design §20).

## Steps

1. Logs: search `pdp_error`. The stack trace shows the failing lookup. The cause is usually one of:
   - the database (role, assignment or grant queries),
   - Redis (the capability cache).
2. Check the dependency on the **Database** dashboard, and Redis with `INFO` (`connected_clients`).
3. If a deploy introduced it, roll back.
4. Never switch to a permissive fallback. Partners see "service unavailable" until the PDP is
   healthy, and that is the intended behaviour.
