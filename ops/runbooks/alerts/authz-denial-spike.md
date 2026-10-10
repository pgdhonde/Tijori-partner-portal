# Permission denial spike for one organisation

**Alert:** `AuthzDenialSpikeForOrg` (security, ticket). The alert carries the organisation's UUID in
`org_id`.

## What it means

Members of one organisation are hitting permission denials at more than 5 times their usual rate.
Possible causes:

- A role change removed capabilities that people use every day. This is benign.
- A member is probing resources outside their scope (enumeration).
- A client bug is requesting the wrong resources.

## Steps

1. Look the organisation up with `GET /api/v1/admin/partners/organisations/{org_id}`. Check its
   audit rows for recent role changes (`action` starting with `team.`).
2. Summarise the denial records, as `admin_read` on the replica:

   ```sql
   SELECT actor_id, reason_code, action, count(*)
   FROM partner_audit_events
   WHERE org_id = :org AND event_type = 'authz.denied' AND occurred_at > now() - interval '1 hour'
   GROUP BY 1, 2, 3 ORDER BY 4 DESC;
   ```

3. If one user accounts for most denials, across many different resource IDs, suspect enumeration:
   - Ask the organisation's Owner to disable the user, which ends their sessions at once. If the
     Owner is unreachable or involved, suspend the organisation
     (`POST /api/v1/admin/partners/organisations/{org_id}/suspend`).
   - Inform the organisation's Owner.
   - Open a security incident.
4. If a role change explains it, tell the owner which capability is missing. Nothing else is needed
   on our side.
