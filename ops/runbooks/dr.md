# Runbook: disaster recovery (regional failover)

**Objectives (REQ-AVAIL-002):** RPO ≤ 5 minutes and RTO ≤ 4 hours, for the loss of ap-south-1.
**Design:** §25.
**Infrastructure:**

- `infra/terraform/envs/dr`: the standby stack in ap-south-2.
- `infra/terraform/modules/dr`: backup copies, PITR replication, S3 and ECR replication. It is
  applied from `envs/prod`.

**Drills:** quarterly, in a sandbox. See [Drill](#drill-quarterly). Record every drill in
`docs/dr-drills/`.

## What is where

| Asset | In ap-south-2 | Recovery point |
|---|---|---|
| PostgreSQL | Cross-region read replica (`tijori-partner-dr`), automated-backup replication (PITR, 7 days), daily AWS Backup copy in the locked `tijori-partner-prod-dr` vault | Replica lag, normally seconds. Alert above 60 s on the Database dashboard |
| S3: shares, pushes, evidence, audit-worm | `tj-dr-*` buckets, replication with RTC. Deletes replicate too | 99.99% of objects within 15 minutes |
| S3: uploads-quarantine, exports | Not replicated (transient) | Users re-upload, or request the export again |
| KMS: `fields`, `secrets` | Multi-region replicas, so C3 fields decrypt in ap-south-2 | Same key material |
| KMS: other classes | Separate keys of the DR stack (S3 and RDS re-encrypt on copy) | n/a |
| App secrets (JWT, blind index, cursor, referral) | `tijori-partner-dr/app/*`, written by the key ceremony at the same time as prod | Must be equal to prod. Checked monthly |
| Redis, RabbitMQ | The DR stack's own (empty). Redis is a cache. Unconsumed events replay from the outbox | n/a |
| Images | ECR replication of `tijori-partner-*` | Each push |
| Partner and customer private keys | **Not held by Tijori** (zero knowledge). They live on users' devices, so failover does not affect them | By design |

Why app secrets are not replicated by Secrets Manager: a replica secret is read-only and is owned
by the primary region. After a regional loss the DR stack must own and rotate its own secrets. The
values are created out-of-band in any case, so the key ceremony writes them to both regions.

## Before a disaster (monthly check, and after every change to this setup)

- [ ] On the Database dashboard, DR replica lag is < 60 s.
- [ ] AWS Backup: last night's copy job to the DR vault succeeded. `BackupJobFailed` would also page.
- [ ] S3 replication metrics: `OperationsFailedReplication` = 0, and `ReplicationLatency` < 900 s for
      each replicated bucket.
- [ ] ECR in ap-south-2 holds the release tag currently in production.
- [ ] Secret checksum comparison. A security engineer compares the SHA-256 of each
      `tijori-partner-prod/app/*` value with its `tijori-partner-dr/app/*` value, without printing
      either value.
- [ ] The ap-south-2 ACM certificate for the partner hostname is valid for more than 30 days.
- [ ] The Terraform state bucket is readable from ap-south-2 (it is replicated), and the lock still
      works.
- [ ] `envs/dr` plan is empty (`terraform plan -var-file=dr.tfvars`). Drift means the standby is not
      what this runbook expects.

## Declare

The incident commander (on-call engineering lead) declares DR when either is true:

- ap-south-1 is unavailable and AWS gives no recovery estimate within 1 hour, or
- the primary database is lost or corrupt beyond PITR repair in its own region.

Data correctness comes before speed. If the primary may come back within the RTO, wait.

Write the **failure time**: the last moment the primary was known to be healthy. It is the
reference for the RPO measurement in step 6.

## Failover (target: 2 hours, budget: 4)

Timings are the drill targets. Record the actual start and end time of each step in the incident
log.

**0. Freeze (5 minutes).**
- Stop all deploys. Pause the release pipeline.
- Post in `#tj-incidents`. Name the incident commander and the scribe.

**1. Confirm the replica stopped replicating cleanly (10 minutes).**
- `aws rds describe-db-instances --region ap-south-2 --db-instance-identifier tijori-partner-dr`.
- Note `ReplicaLag` at the moment the primary failed, from CloudWatch. This is the expected RPO.

**2. Promote the database (20 to 40 minutes).** In `envs/dr`, set these in `dr.tfvars`:
- `primary_database_arn = null`
- `standby = false`

Then run `terraform apply -var-file=dr.tfvars`.

This promotes the replica in place, enables Multi-AZ and raises the autoscaling minimums. Its
endpoint does not change, so the DR stack's database URLs remain valid.

If Terraform cannot reach ap-south-1 to refresh data sources, promote with
`aws rds promote-read-replica --region ap-south-2 --db-instance-identifier tijori-partner-dr`.
Then apply to reconcile the rest.

**3. Set the database role passwords (10 minutes).** The promoted database still has production's
role passwords. Run the bootstrap tool against the promoted database, using the DR secrets
(`ops/runbooks/db-bootstrap.md`, step 2 and "Rotation"). It runs `ALTER ROLE ... PASSWORD` for each
role. Do not copy production passwords.

**4. Start the services (15 minutes).**
- `partner-api` and `worker` scale up from their autoscaling minimums once step 2 is applied.
- The other services do not autoscale, because Terraform ignores their desired count. Start them:

  ```sh
  for svc in partner-web relay scheduler; do
    aws ecs update-service --region ap-south-2 --cluster tijori-partner-dr --service "$svc" --desired-count 2
  done
  ```

- Wait for `/readyz` to pass on every task, then check that the relay is publishing (heartbeat on
  the Workers dashboard).

**5. Replay recent events (5 minutes).** Events the old relay had published but RabbitMQ had not
yet delivered were lost with the old broker. Consumers deduplicate by event ID, so replaying the
last 30 minutes is safe. Run as `partner_migrator`:

```sql
UPDATE outbox_events SET published_at = NULL
WHERE published_at > TIMESTAMPTZ '<failure time>' - interval '30 minutes';
```

**6. Verify integrity and measure the RPO (10 minutes).** Run this from a task in the DR stack's
private subnets, as `partner_worker`:

```sh
TJ_S3_BUCKET_PREFIX=tj-dr TJ_S3_REGION=ap-south-2 \
  python scripts/dr_verify.py --failure-at <failure time> --json dr-verify.json
```

It recomputes the audit seal chain from the restored rows, compares the newest seal with its WORM
copy in `tj-dr-audit-worm`, and reports the RPO. A non-zero exit stops the failover:

- **Seal mismatch:** sealed rows changed, or the copy is incomplete. Escalate to Security. Do not
  open traffic until it is explained.
- **WORM disagreement:** the database is behind or ahead of the replicated seal copies. Compare the
  sequence numbers. A gap of one or two windows (5 minutes each) is replication timing, and the
  incident commander may accept it. Record the decision.
- **RPO above 5 minutes:** continue, but record the breach and the data window affected.

**7. Move traffic (10 minutes).** Cloudflare is managed by the production root. From `envs/prod`:

```sh
terraform apply -refresh=false -target=module.cloudflare \
  -var-file=prod.tfvars -var origin_override=<envs/dr output alb_dns_name>
```

`-refresh=false` avoids calling ap-south-1. If Terraform cannot run, edit the origin record in the
Cloudflare dashboard, then make the same change in code afterwards.

**8. Smoke test (15 minutes).**
- Sign in with the synthetic DR test partner (MFA).
- Open a family.
- Open a shared test document. This proves key release, and that the ciphertext replicated.
- Check that `share.key_released` appears in the audit log.
- Check the alert dashboards: no `ShareIntegrityFailure` or `AuditWriteFailure`.

**9. Communicate.**
- Status page.
- Partner email (template "Service restored from our backup region"), naming the data window if
  the RPO was missed.
- Customers: Tijori core handles this, and this incident's commander informs them.

## After failover

- **Shares created in the last ~15 minutes** may have metadata but no ciphertext yet, if S3
  replication was behind. The partner sees "This document is not available". The family's client
  re-shares when asked. Collect the affected share IDs from the API logs (404 on download).
- **Partner devices** keep their keys. No re-enrolment is needed.
- **Sessions:** JWT keys are the same, so access tokens stay valid. Refresh tokens live in the
  database and survive up to the RPO point.
- **Alerts:** Prometheus in ap-south-2 scrapes the DR services. Check that the runbook links and
  routes work.

## Failback (planned, after ap-south-1 recovers)

Do not fail back under pressure. Schedule it as a maintenance window.

1. Rebuild ap-south-1 as a replica of the DR database. Swap the roles in the Terraform variables:
   `envs/prod` gets `db_replicate_source` = the DR database ARN, and `standby = true`.
2. Wait for the replica to catch up. Then repeat steps 0 to 9 in the opposite direction.
3. Re-create the standby in ap-south-2 (`envs/dr` back to `standby = true`).

## Drill (quarterly)

A drill must never touch the production standby. Production keeps its DR protection throughout.

1. **Sandbox.** Restore the newest DR-vault snapshot copy into a new instance,
   `tijori-partner-drill-<date>`.
   - Use the drill VPC, which has no route to production.
   - Use the same parameter group and security rules as the DR stack.
   - Restored environments keep the same access controls: TLS-only, no public access, and only
     the drill task security group may connect.
2. **Start the clock.** The failure time is the snapshot time, or the time the drill replica was cut
   off. Note the wall-clock start.
3. **Run steps 2 to 8 against the sandbox**, with `TJ_S3_BUCKET_PREFIX` pointing at the DR buckets
   (read-only for the drill role). Skip step 7: no production traffic moves.
4. **Measure.**
   - RTO: from the start to the smoke test passing.
   - RPO: from `dr_verify.py`. For a snapshot restore, it equals the snapshot age plus the restore.
     Also measure the replica path: create a temporary second cross-region replica, cut it off,
     promote it, and run `dr_verify.py` with the cut-off time.
5. **Record** in `docs/dr-drills/<date>.md`, using the template below.
6. **Tear down** the sandbox instance and the tasks. Keep `dr-verify.json` with the record.

### Drill record template

```markdown
# DR drill <date>
- Participants:
- Path tested: snapshot restore / replica promotion
- Failure time (reference):          Start:          Smoke test passed:
- RTO measured:          (objective ≤ 4 h)
- RPO measured:          (objective ≤ 5 min; from dr-verify.json)
- Seal chain: <n> seals verified, mismatches: <list or none>; WORM copy matches: yes/no
- Access controls checked: TLS-only, not public, SG-restricted: yes/no
- Steps that failed or took longer than planned, and the follow-up ticket for each:
- Sign-off: Engineering        Security
```
