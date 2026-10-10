# T-017 storage: one S3 bucket per data class (design §4, §12, REQ-SEC-010/012, REQ-AUD-005).
# Every bucket: private, owner-enforced, versioned, SSE-KMS, TLS-only, KMS-only uploads.
# audit-worm additionally has Object Lock in COMPLIANCE mode, so no one, including the
# account root, can delete audit exports before retention ends.

variable "prefix" {
  description = "Bucket name prefix, e.g. tj-staging. Must match TJ_S3_BUCKET_PREFIX."
  type        = string
}
variable "kms_key_arn" { type = string }
variable "audit_kms_key_arn" { type = string }
variable "audit_retention_years" {
  type    = number
  default = 8 # REQ-AUD-008 default; subject to legal confirmation (Q-05)
}
variable "access_log_bucket" {
  description = "Bucket receiving S3 server access logs (log delivery cannot use SSE-KMS)."
  type        = string
}
variable "spa_origins" {
  description = "Origins allowed to PUT/GET presigned objects from the browser (exact, no wildcards)."
  type        = list(string)
}

locals {
  buckets = {
    "shares"             = { browser = true, expire_days = null, noncurrent_days = 1 }
    "pushes"             = { browser = true, expire_days = 30, noncurrent_days = 1 }
    "uploads-quarantine" = { browser = true, expire_days = 1, noncurrent_days = 1 }
    "evidence"           = { browser = true, expire_days = null, noncurrent_days = 30 }
    "exports"            = { browser = true, expire_days = 7, noncurrent_days = 1 }
    "audit-worm"         = { browser = false, expire_days = null, noncurrent_days = null }
  }
}

resource "aws_s3_bucket" "this" {
  # checkov:skip=CKV2_AWS_6: Public access block is aws_s3_bucket_public_access_block.this (checkov does not link for_each).
  # checkov:skip=CKV_AWS_18: Access logging is aws_s3_bucket_logging.this (same for_each limitation).
  # checkov:skip=CKV_AWS_21: Versioning is aws_s3_bucket_versioning.this (same for_each limitation).
  # checkov:skip=CKV_AWS_145: SSE-KMS is aws_s3_bucket_server_side_encryption_configuration.this (same).
  # checkov:skip=CKV2_AWS_61: Lifecycle is aws_s3_bucket_lifecycle_configuration.this; audit-worm is governed by Object Lock.
  # checkov:skip=CKV2_AWS_62: Uploads are confirmed through the API (T-016), not S3 events.
  # checkov:skip=CKV_AWS_144: Replication is aws_s3_bucket_replication_configuration in modules/dr (T-136), applied from envs/prod; the DR buckets are themselves the replicas.
  for_each            = local.buckets
  bucket              = "${var.prefix}-${each.key}"
  object_lock_enabled = each.key == "audit-worm"
}

resource "aws_s3_bucket_logging" "this" {
  for_each      = aws_s3_bucket.this
  bucket        = each.value.id
  target_bucket = var.access_log_bucket
  target_prefix = "s3/${each.key}/"
}

resource "aws_s3_bucket_ownership_controls" "this" {
  for_each = aws_s3_bucket.this
  bucket   = each.value.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_public_access_block" "this" {
  for_each                = aws_s3_bucket.this
  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "this" {
  for_each = aws_s3_bucket.this
  bucket   = each.value.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "this" {
  for_each = aws_s3_bucket.this
  bucket   = each.value.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = each.key == "audit-worm" ? var.audit_kms_key_arn : var.kms_key_arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_object_lock_configuration" "audit" {
  bucket = aws_s3_bucket.this["audit-worm"].id
  rule {
    default_retention {
      mode  = "COMPLIANCE"
      years = var.audit_retention_years
    }
  }
  depends_on = [aws_s3_bucket_versioning.this]
}

resource "aws_s3_bucket_lifecycle_configuration" "this" {
  for_each = { for k, v in local.buckets : k => v if v.noncurrent_days != null }
  bucket   = aws_s3_bucket.this[each.key].id

  rule {
    id     = "retention"
    status = "Enabled"
    filter {}
    dynamic "expiration" {
      for_each = each.value.expire_days == null ? [] : [each.value.expire_days]
      content {
        days = expiration.value
      }
    }
    noncurrent_version_expiration {
      noncurrent_days = each.value.noncurrent_days
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
  depends_on = [aws_s3_bucket_versioning.this]
}

data "aws_iam_policy_document" "bucket" {
  for_each = aws_s3_bucket.this

  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [each.value.arn, "${each.value.arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }

  statement {
    sid       = "DenyNonKmsUploads"
    effect    = "Deny"
    actions   = ["s3:PutObject"]
    resources = ["${each.value.arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "StringNotEqualsIfExists"
      variable = "s3:x-amz-server-side-encryption"
      values   = ["aws:kms"]
    }
  }
}

resource "aws_s3_bucket_policy" "this" {
  for_each   = aws_s3_bucket.this
  bucket     = each.value.id
  policy     = data.aws_iam_policy_document.bucket[each.key].json
  depends_on = [aws_s3_bucket_public_access_block.this]
}

# Browsers upload/download directly with presigned URLs, only from the SPA origin.
resource "aws_s3_bucket_cors_configuration" "this" {
  for_each = { for k, v in local.buckets : k => v if v.browser }
  bucket   = aws_s3_bucket.this[each.key].id
  cors_rule {
    allowed_methods = ["GET", "PUT", "POST"]
    allowed_origins = var.spa_origins
    allowed_headers = ["content-type", "content-length", "x-amz-*"]
    expose_headers  = ["ETag"]
    max_age_seconds = 600
  }
}

output "bucket_arns" { value = { for k, v in aws_s3_bucket.this : k => v.arn } }
output "bucket_names" { value = { for k, v in aws_s3_bucket.this : k => v.bucket } }
