# Share integrity failure

**Alert:** `ShareIntegrityFailure` (security, page). It fires on the first occurrence.

## What it means

A partner asked for a document key, and the stored wrapped-key record did not bind to the share,
the grant, the recipient key, the user or the crypto suite (design §8.6). The API answered 404 and
released nothing. That outcome is correct. What matters is the cause, because a mismatch should be
impossible unless records were changed outside the application, or a bug wrote a wrong binding.

## Steps

1. Treat it as a possible security incident and open one. Bring in the security on-call.
2. Find the events. They are audit entries `share.integrity_failure` with reason `BINDING_MISMATCH`.
   Run this as `admin_read`, on the replica:

   ```sql
   SELECT occurred_at, org_id, actor_id, object_id, request_id
   FROM partner_audit_events WHERE event_type = 'share.integrity_failure'
   ORDER BY occurred_at DESC LIMIT 50;
   ```

3. Check whether `partner_share_envelopes`, `partner_share_grants` or `partner_wrapped_keys` changed
   outside the API.
   - Look at database audit logs (pgaudit) for direct `UPDATE`s.
   - Look at recent migrations and break-glass sessions.
4. If only one user or organisation is involved, rule out a client bug first, such as a stale key ID
   after a key rotation, before assuming tampering.
5. If tampering cannot be ruled out:
   - Contain the affected organisation by suspending it
     (`POST /api/v1/admin/partners/organisations/{org_id}/suspend`). The PDP then denies its users.
     Ask the affected families, through Tijori core, to revoke the share. The admin API has no
     endpoint that revokes a single grant.
   - Preserve a database snapshot.
   - Follow the incident response plan in `docs/launch/phase1-checklist.md`.

Do not "repair" a binding by editing rows. The family's client must share again.
