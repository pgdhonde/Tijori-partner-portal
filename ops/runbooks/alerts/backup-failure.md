# Backup or cross-region copy failed

**Alert:** `BackupJobFailed` (page). An AWS Backup job, or its copy to ap-south-2, failed. The plan
is defined in `infra/terraform/modules/dr`.

## Why it matters

The DR plan (`ops/runbooks/dr.md`) depends on two protections in the DR region:

- The cross-region read replica, which covers RPO ≤ 5 minutes.
- Recent snapshot copies, for when the replica is lost or corrupt.

Without both, RTO ≤ 4 hours (REQ-AVAIL-002) is at risk.

## Steps

1. AWS Backup → Jobs: find the failed job and its status message.
2. Common causes:
   - KMS: the replica key in ap-south-2 is disabled, or its key policy changed.
   - IAM: the backup role lost a permission.
   - Quota: the snapshot limit was reached.
3. Once the cause is fixed, start an on-demand backup and copy, and confirm the copy completes.
4. While you are there, check the replica's lag (`ReplicaLag` in CloudWatch). Both protections must
   be healthy before you close the ticket.
