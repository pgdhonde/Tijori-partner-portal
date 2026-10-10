# T-136 DR: the cross-region protections that start from the primary region (design §25,
# REQ-AVAIL-002). Applied from envs/prod, after envs/dr has created the standby it copies into.
#
#   PostgreSQL  the warm standby is envs/dr's cross-region read replica (RPO = replica lag,
#               normally seconds). This module adds automated-backup replication (point-in-time
#               restore in ap-south-2 for 7 days) and an AWS Backup plan whose daily snapshot is
#               copied to the DR vault, for when the replica itself is lost or corrupt.
#   S3          versioned buckets replicate to the matching tj-dr-* bucket with Replication Time
#               Control (99.99% of objects within 15 minutes) and delete-marker replication, so
#               revocations and purges reach the copy too.
#   KMS         C3 field and secret keys are multi-region; envs/dr holds their replicas.
#   ECR         images replicate, so the DR region can start tasks while ap-south-1 is down.
#
# Restored environments keep the same access controls: the DR buckets come from the same
# storage module (private, TLS-only, KMS-only, Object Lock on audit-worm), and the replica is
# reached only from the DR application security group.

terraform {
  required_providers {
    aws = {
      source                = "hashicorp/aws"
      version               = "~> 6.0"
      configuration_aliases = [aws.dr]
    }
  }
}

variable "name" { type = string }
variable "database_arn" { type = string }
variable "source_buckets" {
  description = "Primary bucket class => ARN (stack output bucket_arns)."
  type        = map(string)
}
variable "source_kms_key_arns" {
  description = "Primary KMS class => key ARN (stack output kms_key_arns); used to read for replication."
  type        = map(string)
}
variable "dr_buckets" {
  description = "DR bucket class => ARN (envs/dr output bucket_arns)."
  type        = map(string)
}
variable "dr_kms_key_arns" {
  description = "DR KMS class => key ARN (envs/dr output kms_key_arns)."
  type        = map(string)
}
variable "replicate_classes" {
  description = <<-EOT
    Buckets to replicate. Quarantined uploads (1 day) and exports (7 days, regenerated on
    request) are transient and stay in the primary region.
  EOT
  type        = set(string)
  default     = ["shares", "pushes", "evidence", "audit-worm"]
}
variable "backup_retention_days" {
  type    = number
  default = 35
}
variable "pitr_replication_retention_days" {
  type    = number
  default = 7
}

data "aws_region" "dr" {
  provider = aws.dr
}

data "aws_caller_identity" "current" {}

# ---------------------------------------------------------------- PostgreSQL

resource "aws_db_instance_automated_backups_replication" "this" {
  provider               = aws.dr
  source_db_instance_arn = var.database_arn
  kms_key_id             = var.dr_kms_key_arns["database"]
  retention_period       = var.pitr_replication_retention_days
}

resource "aws_backup_vault" "primary" {
  name        = "${var.name}-primary"
  kms_key_arn = var.source_kms_key_arns["database"]
}

resource "aws_backup_vault" "dr" {
  provider    = aws.dr
  name        = "${var.name}-dr"
  kms_key_arn = var.dr_kms_key_arns["database"]
}

resource "aws_backup_vault_lock_configuration" "dr" {
  # Copies in the DR vault cannot be deleted early, even by an administrator (ransomware case).
  provider           = aws.dr
  backup_vault_name  = aws_backup_vault.dr.name
  min_retention_days = 7
  max_retention_days = var.backup_retention_days
}

resource "aws_backup_plan" "this" {
  name = "${var.name}-database"
  rule {
    rule_name         = "daily-with-dr-copy"
    target_vault_name = aws_backup_vault.primary.name
    schedule          = "cron(30 21 * * ? *)" # 03:00 IST, after the RDS backup window
    start_window      = 60
    completion_window = 360
    lifecycle {
      delete_after = var.backup_retention_days
    }
    copy_action {
      destination_vault_arn = aws_backup_vault.dr.arn
      lifecycle {
        delete_after = var.backup_retention_days
      }
    }
  }
}

data "aws_iam_policy_document" "backup_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["backup.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "backup" {
  name               = "${var.name}-backup"
  assume_role_policy = data.aws_iam_policy_document.backup_assume.json
}

resource "aws_iam_role_policy_attachment" "backup" {
  role       = aws_iam_role.backup.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSBackupServiceRolePolicyForBackup"
}

resource "aws_backup_selection" "database" {
  name         = "${var.name}-database"
  plan_id      = aws_backup_plan.this.id
  iam_role_arn = aws_iam_role.backup.arn
  resources    = [var.database_arn]
}

# Job failures reach the BackupJobFailed alert through the CloudWatch exporter (AWS/Backup).

# ---------------------------------------------------------------- S3 cross-region replication

locals {
  replicated = { for k, arn in var.source_buckets : k => arn if contains(var.replicate_classes, k) }
  # audit-worm is encrypted with the audit key; every other bucket with the storage key.
  source_key = { for k in keys(local.replicated) : k => k == "audit-worm" ? "audit" : "storage" }
}

data "aws_iam_policy_document" "s3_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["s3.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "replication" {
  statement {
    sid       = "ReadSource"
    actions   = ["s3:GetReplicationConfiguration", "s3:ListBucket"]
    resources = values(local.replicated)
  }
  statement {
    sid = "ReadSourceVersions"
    actions = [
      "s3:GetObjectVersionForReplication",
      "s3:GetObjectVersionAcl",
      "s3:GetObjectVersionTagging",
      "s3:GetObjectRetention",
      "s3:GetObjectLegalHold",
    ]
    resources = [for arn in values(local.replicated) : "${arn}/*"]
  }
  statement {
    sid       = "WriteDestination"
    actions   = ["s3:ReplicateObject", "s3:ReplicateDelete", "s3:ReplicateTags", "s3:ObjectOwnerOverrideToBucketOwner"]
    resources = [for k in keys(local.replicated) : "${var.dr_buckets[k]}/*"]
  }
  statement {
    sid       = "DecryptSource"
    actions   = ["kms:Decrypt"]
    resources = distinct([for k, cls in local.source_key : var.source_kms_key_arns[cls]])
  }
  statement {
    sid       = "EncryptDestination"
    actions   = ["kms:Encrypt", "kms:GenerateDataKey"]
    resources = distinct([for k, cls in local.source_key : var.dr_kms_key_arns[cls]])
  }
}

resource "aws_iam_role" "replication" {
  name               = "${var.name}-s3-replication"
  assume_role_policy = data.aws_iam_policy_document.s3_assume.json
}

resource "aws_iam_role_policy" "replication" {
  name   = "replicate-to-dr"
  role   = aws_iam_role.replication.id
  policy = data.aws_iam_policy_document.replication.json
}

resource "aws_s3_bucket_replication_configuration" "this" {
  for_each = local.replicated
  role     = aws_iam_role.replication.arn
  bucket   = element(split(":::", each.value), 1)

  rule {
    id     = "to-${data.aws_region.dr.region}"
    status = "Enabled"
    filter {}
    delete_marker_replication {
      status = "Enabled"
    }
    source_selection_criteria {
      sse_kms_encrypted_objects {
        status = "Enabled"
      }
    }
    destination {
      bucket        = var.dr_buckets[each.key]
      storage_class = "STANDARD"
      access_control_translation {
        owner = "Destination"
      }
      account = data.aws_caller_identity.current.account_id
      encryption_configuration {
        replica_kms_key_id = var.dr_kms_key_arns[local.source_key[each.key]]
      }
      replication_time {
        status = "Enabled"
        time {
          minutes = 15
        }
      }
      metrics {
        status = "Enabled"
        event_threshold {
          minutes = 15
        }
      }
    }
  }
}

# ---------------------------------------------------------------- ECR

resource "aws_ecr_replication_configuration" "this" {
  replication_configuration {
    rule {
      destination {
        region      = data.aws_region.dr.region
        registry_id = data.aws_caller_identity.current.account_id
      }
      repository_filter {
        filter      = "tijori-partner-"
        filter_type = "PREFIX_MATCH"
      }
    }
  }
}

output "backup_vault_dr_arn" { value = aws_backup_vault.dr.arn }
output "replication_role_arn" { value = aws_iam_role.replication.arn }
