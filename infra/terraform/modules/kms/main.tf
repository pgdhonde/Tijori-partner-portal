# T-017 KMS: one customer-managed key per data class (design §18.1, REQ-SEC-012).
# These protect Tijori's server-side data only. Customer and partner zero-knowledge keys never
# exist in KMS (PRIN-03).

variable "name" { type = string }
variable "multi_region" {
  description = "Multi-region keys so DR restores in ap-south-2 can decrypt (design §25)."
  type        = bool
  default     = true
}
variable "replica_of" {
  description = <<-EOT
    Classes whose key is a replica of a multi-region primary key in another region, as
    class => primary key ARN. The DR standby (envs/dr) replicates "fields" and "secrets", so data
    encrypted in ap-south-1 (C3 fields) still decrypts after failover (design §25).
  EOT
  type        = map(string)
  default     = {}
}

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

locals {
  classes = {
    database = "RDS storage, snapshots and Performance Insights"
    storage  = "S3 buckets (evidence, exports, ciphertext containers)"
    audit    = "Audit WORM bucket"
    fields   = "Application field encryption (C3: TOTP secrets, bank details, idempotency responses)"
    cache    = "ElastiCache at-rest encryption"
    logs     = "CloudWatch log groups"
    secrets  = "Secrets Manager secrets"
  }
}

data "aws_iam_policy_document" "key" {
  # checkov:skip=CKV_AWS_109: In a KMS key policy, Resource "*" means this key; root administration is the AWS baseline.
  # checkov:skip=CKV_AWS_111: Same: key-policy resource scope is the key itself.
  # checkov:skip=CKV_AWS_356: Same: a key policy cannot name its own ARN before the key exists.
  # Account root administers keys; services are granted use by their own IAM policies.
  statement {
    sid       = "AccountAdministers"
    actions   = ["kms:*"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${data.aws_caller_identity.current.account_id}:root"]
    }
  }
  statement {
    sid       = "CloudWatchLogs"
    actions   = ["kms:Encrypt*", "kms:Decrypt*", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["logs.${data.aws_region.current.region}.amazonaws.com"]
    }
  }
}

resource "aws_kms_key" "this" {
  for_each                = { for k, v in local.classes : k => v if !contains(keys(var.replica_of), k) }
  description             = "${var.name} ${each.key}: ${each.value}"
  enable_key_rotation     = true
  rotation_period_in_days = 365
  deletion_window_in_days = 30
  multi_region            = var.multi_region
  policy                  = data.aws_iam_policy_document.key.json
}

resource "aws_kms_replica_key" "this" {
  # Rotation follows the primary key; a replica cannot rotate on its own.
  for_each                = var.replica_of
  description             = "${var.name} ${each.key} (replica): ${local.classes[each.key]}"
  primary_key_arn         = each.value
  deletion_window_in_days = 30
  policy                  = data.aws_iam_policy_document.key.json
}

locals {
  keys = merge(aws_kms_key.this, aws_kms_replica_key.this)
}

resource "aws_kms_alias" "this" {
  for_each      = local.classes
  name          = "alias/${var.name}-${each.key}"
  target_key_id = local.keys[each.key].key_id
}

output "key_arns" { value = { for k, v in local.keys : k => v.arn } }
output "key_ids" { value = { for k, v in local.keys : k => v.key_id } }
