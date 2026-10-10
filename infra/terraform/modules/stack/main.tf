# T-017 stack: everything one environment needs, composed from the modules (design §4).
# envs/staging and envs/prod differ only in variables, so they cannot drift structurally.

variable "env" { type = string }
variable "vpc_cidr" { type = string }
variable "single_nat_gateway" { type = bool }
variable "db_instance_class" { type = string }
variable "db_multi_az" { type = bool }
variable "redis_node_type" { type = string }
variable "mq_instance_type" { type = string }
variable "image_tag" { type = string }
variable "ecr_registry" { type = string }
variable "partner_origin" {
  description = "https://partner.<env>.tijori.ai: the SPA origin (CORS, cookies, WebAuthn)."
  type        = string
}
variable "origin_certificate_arn" { type = string }
variable "cloudflare_ipv4_cidrs" { type = list(string) }
variable "cloudflare_ipv6_cidrs" { type = list(string) }
variable "api_desired" { type = number }
variable "azs" {
  type    = list(string)
  default = ["ap-south-1a", "ap-south-1b", "ap-south-1c"]
}
variable "api_max" { type = number }
variable "app_env" {
  description = "TJ_ENV for the application when it differs from env (the DR stack runs as prod)."
  type        = string
  default     = null
}
variable "standby" {
  description = <<-EOT
    DR pilot light in ap-south-2 (design §25, ops/runbooks/dr.md): every service starts with 0
    tasks, so nothing writes while the database is a read replica. Failover scales them up.
  EOT
  type        = bool
  default     = false
}
variable "db_replicate_source" {
  description = "Primary database ARN when this stack's database is its cross-region read replica."
  type        = string
  default     = null
}
variable "kms_replica_of" {
  description = "KMS classes replicated from the primary region (see modules/kms)."
  type        = map(string)
  default     = {}
}

locals {
  name   = "tijori-partner-${var.env}"
  prefix = "tj-${var.env}"
}

module "kms" {
  source     = "../kms"
  name       = local.name
  replica_of = var.kms_replica_of
}

data "aws_region" "current" {}

module "network" {
  source             = "../network"
  name               = local.name
  cidr               = var.vpc_cidr
  single_nat_gateway = var.single_nat_gateway
  azs                = var.azs
  kms_key_arn        = module.kms.key_arns["logs"]
}

module "storage" {
  source            = "../storage"
  access_log_bucket = aws_s3_bucket.alb_logs.id
  prefix            = local.prefix
  kms_key_arn       = module.kms.key_arns["storage"]
  audit_kms_key_arn = module.kms.key_arns["audit"]
  spa_origins       = [var.partner_origin]
}

# One security group for all application tasks; data stores admit only this group.
resource "aws_security_group" "app" {
  name        = "${local.name}-app"
  description = "Partner portal application tasks"
  vpc_id      = module.network.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "app_from_alb" {
  for_each                     = toset(["8000", "8080"])
  security_group_id            = aws_security_group.app.id
  referenced_security_group_id = module.edge.alb_security_group_id
  from_port                    = tonumber(each.value)
  to_port                      = tonumber(each.value)
  ip_protocol                  = "tcp"
  description                  = "From the ALB"
}

resource "aws_vpc_security_group_egress_rule" "app_out" {
  security_group_id = aws_security_group.app.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
  description       = "Data stores, VPC endpoints and the egress proxy"
}

module "database" {
  source                    = "../database"
  name                      = local.name
  vpc_id                    = module.network.vpc_id
  subnet_ids                = module.network.data_subnet_ids
  client_security_group_ids = [aws_security_group.app.id]
  instance_class            = var.db_instance_class
  multi_az                  = var.db_multi_az
  kms_key_arn               = module.kms.key_arns["database"]
  replicate_source_db       = var.db_replicate_source
}

module "cache" {
  source                    = "../cache"
  name                      = local.name
  vpc_id                    = module.network.vpc_id
  subnet_ids                = module.network.data_subnet_ids
  client_security_group_ids = [aws_security_group.app.id]
  node_type                 = var.redis_node_type
  kms_key_arn               = module.kms.key_arns["cache"]
  secrets_kms_key_arn       = module.kms.key_arns["secrets"]
}

module "mq" {
  source                    = "../mq"
  name                      = local.name
  vpc_id                    = module.network.vpc_id
  subnet_ids                = module.network.data_subnet_ids
  client_security_group_ids = [aws_security_group.app.id]
  instance_type             = var.mq_instance_type
  secrets_kms_key_arn       = module.kms.key_arns["secrets"]
}

# ---------------------------------------------------------------- per-role database credentials
# Each surface connects as its own role (design §7.7). Passwords live only in Secrets Manager;
# the one-off bootstrap task creates the roles with them (ops/runbooks/db-bootstrap.md).
locals {
  db_roles = ["partner_app", "customer_partner_app", "admin_partner_app", "partner_worker", "partner_migrator"]
}

resource "random_password" "db" {
  for_each = toset(local.db_roles)
  length   = 40
  special  = false
}

resource "aws_secretsmanager_secret" "db" {
  # checkov:skip=CKV2_AWS_57: Rotated via ops/runbooks/db-bootstrap.md (Rotation); automating it is a follow-up in tasks.md 1.4.
  for_each   = toset(local.db_roles)
  name       = "${local.name}/db/${each.value}"
  kms_key_id = module.kms.key_arns["secrets"]
}

resource "aws_secretsmanager_secret_version" "db" {
  for_each      = toset(local.db_roles)
  secret_id     = aws_secretsmanager_secret.db[each.value].id
  secret_string = "postgresql+asyncpg://${each.value}:${random_password.db[each.value].result}@${module.database.endpoint}:${module.database.port}/tijori_partner?ssl=require"
}

# Application keys (JWT signing, blind index, cursor HMAC) are created out-of-band and
# rotated by the security team; Terraform only creates the empty containers.
resource "aws_secretsmanager_secret" "app" {
  # checkov:skip=CKV2_AWS_57: App keys rotate with overlapping key IDs (JWT kid, cursor dual-key), done by the security team, not a Lambda.
  for_each   = toset(["jwt-signing-keys", "blind-index-key", "cursor-hmac-key", "referral-token-key", "referral-edge-secret"])
  name       = "${local.name}/app/${each.value}"
  kms_key_id = module.kms.key_arns["secrets"]
}

# ---------------------------------------------------------------- edge
resource "aws_s3_bucket" "alb_logs" {
  # checkov:skip=CKV_AWS_145: ALB and S3 access-log delivery do not support SSE-KMS; SSE-S3 is used.
  # checkov:skip=CKV_AWS_18: This is the access-log target bucket itself.
  # checkov:skip=CKV2_AWS_62: Log bucket; nothing consumes its events.
  # checkov:skip=CKV_AWS_144: Logs are not replicated; DR covers the data buckets (T-136).
  bucket = "${local.prefix}-alb-logs"
}

resource "aws_s3_bucket_versioning" "alb_logs" {
  bucket = aws_s3_bucket.alb_logs.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_public_access_block" "alb_logs" {
  bucket                  = aws_s3_bucket.alb_logs.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "alb_logs" {
  bucket = aws_s3_bucket.alb_logs.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256" # ALB log delivery does not support SSE-KMS
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "alb_logs" {
  bucket = aws_s3_bucket.alb_logs.id
  rule {
    id     = "expire"
    status = "Enabled"
    filter {}
    expiration {
      days = 365
    }
    noncurrent_version_expiration {
      noncurrent_days = 30
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

data "aws_elb_service_account" "this" {}

data "aws_iam_policy_document" "alb_logs" {
  statement {
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.alb_logs.arn}/*"]
    principals {
      type        = "AWS"
      identifiers = [data.aws_elb_service_account.this.arn]
    }
  }
  statement {
    sid       = "S3ServerAccessLogs"
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.alb_logs.arn}/s3/*"]
    principals {
      type        = "Service"
      identifiers = ["logging.s3.amazonaws.com"]
    }
  }
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.alb_logs.arn, "${aws_s3_bucket.alb_logs.arn}/*"]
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
}

resource "aws_s3_bucket_policy" "alb_logs" {
  bucket = aws_s3_bucket.alb_logs.id
  policy = data.aws_iam_policy_document.alb_logs.json
}

resource "aws_s3_object" "origin_pull_ca" {
  bucket  = aws_s3_bucket.alb_logs.id
  key     = "trust/cloudflare-origin-pull-ca.pem"
  content = file("${path.module}/../../../cloudflare/origin-pull-ca.pem")
}

module "edge" {
  source                   = "../edge"
  name                     = local.name
  vpc_id                   = module.network.vpc_id
  public_subnet_ids        = module.network.public_subnet_ids
  cloudflare_ipv4_cidrs    = var.cloudflare_ipv4_cidrs
  cloudflare_ipv6_cidrs    = var.cloudflare_ipv6_cidrs
  certificate_arn          = var.origin_certificate_arn
  origin_pull_ca_s3_bucket = aws_s3_bucket.alb_logs.id
  origin_pull_ca_s3_key    = aws_s3_object.origin_pull_ca.key
  logs_bucket              = aws_s3_bucket.alb_logs.id
}

# ---------------------------------------------------------------- services
data "aws_iam_policy_document" "api" {
  statement {
    sid       = "ObjectStorage"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:HeadObject"]
    resources = [for k, arn in module.storage.bucket_arns : "${arn}/*" if k != "audit-worm"]
  }
  statement {
    sid       = "FieldEncryption"
    actions   = ["kms:GenerateDataKey", "kms:Decrypt"]
    resources = [module.kms.key_arns["fields"], module.kms.key_arns["storage"]]
  }
}

data "aws_iam_policy_document" "worker" {
  statement {
    sid       = "ScanAndPromote"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${module.storage.bucket_arns["uploads-quarantine"]}/*", "${module.storage.bucket_arns["evidence"]}/*"]
  }
  statement {
    sid       = "AuditExportsAppendOnly"
    actions   = ["s3:PutObject"]
    resources = ["${module.storage.bucket_arns["audit-worm"]}/*"]
  }
  statement {
    actions   = ["kms:GenerateDataKey", "kms:Decrypt"]
    resources = [module.kms.key_arns["fields"], module.kms.key_arns["storage"], module.kms.key_arns["audit"]]
  }
}

locals {
  image = "${var.ecr_registry}/tijori-partner-backend:${var.image_tag}"
  common_env = {
    TJ_ENV                     = coalesce(var.app_env, var.env)
    TJ_PARTNER_ALLOWED_ORIGINS = jsonencode([var.partner_origin])
    TJ_PUBLIC_BASE_URL         = var.partner_origin
    TJ_WEBAUTHN_ORIGIN         = var.partner_origin
    TJ_WEBAUTHN_RP_ID          = trimprefix(var.partner_origin, "https://")
    TJ_KMS_KEY_ID              = module.kms.key_arns["fields"]
    TJ_S3_BUCKET_PREFIX        = local.prefix
    TJ_FORWARDED_ALLOW_IPS     = var.vpc_cidr
  }
  app_secrets = {
    TJ_JWT_SIGNING_KEYS     = aws_secretsmanager_secret.app["jwt-signing-keys"].arn
    TJ_BLIND_INDEX_KEY      = aws_secretsmanager_secret.app["blind-index-key"].arn
    TJ_CURSOR_HMAC_KEY      = aws_secretsmanager_secret.app["cursor-hmac-key"].arn
    TJ_REFERRAL_TOKEN_KEY   = aws_secretsmanager_secret.app["referral-token-key"].arn
    TJ_REFERRAL_EDGE_SECRET = aws_secretsmanager_secret.app["referral-edge-secret"].arn
    TJ_REDIS_URL            = module.cache.auth_secret_arn
    TJ_AMQP_URL             = module.mq.credentials_secret_arn
  }
}

module "ecs" {
  source                = "../ecs"
  name                  = local.name
  vpc_id                = module.network.vpc_id
  private_subnet_ids    = module.network.private_subnet_ids
  app_security_group_id = aws_security_group.app.id
  logs_kms_key_arn      = module.kms.key_arns["logs"]
  services = {
    partner-web = {
      image            = "${var.ecr_registry}/tijori-partner-web:${var.image_tag}"
      port             = 8080
      cpu              = 256
      memory           = 512
      desired_count    = var.standby ? 0 : 2
      target_group_arn = module.edge.web_target_group_arn
      environment      = { TJ_CONNECT_SRC = "https://${local.prefix}-shares.s3.${data.aws_region.current.region}.amazonaws.com" }
    }
    partner-api = {
      image            = local.image
      port             = 8000
      cpu              = 1024
      memory           = 2048
      desired_count    = var.standby ? 0 : var.api_desired
      max_count        = var.api_max
      target_group_arn = module.edge.api_target_group_arn
      environment      = merge(local.common_env, { TJ_ENTRYPOINT = "partner_api" })
      secrets          = merge(local.app_secrets, { TJ_DATABASE_URL = aws_secretsmanager_secret.db["partner_app"].arn })
      task_policy_json = data.aws_iam_policy_document.api.json
    }
    relay = {
      image         = local.image
      command       = ["python", "-m", "app.entrypoints.relay"]
      cpu           = 256
      memory        = 512
      desired_count = var.standby ? 0 : 2 # leader election: one publishes, one waits
      environment   = local.common_env
      secrets       = merge(local.app_secrets, { TJ_DATABASE_URL = aws_secretsmanager_secret.db["partner_worker"].arn })
    }
    scheduler = {
      image         = local.image
      command       = ["python", "-m", "app.entrypoints.scheduler"]
      cpu           = 256
      memory        = 512
      desired_count = var.standby ? 0 : 2
      environment   = local.common_env
      secrets       = merge(local.app_secrets, { TJ_DATABASE_URL = aws_secretsmanager_secret.db["partner_worker"].arn })
    }
    worker = {
      image            = local.image
      command          = ["python", "-m", "app.entrypoints.worker"]
      cpu              = 512
      memory           = 1024
      desired_count    = var.standby ? 0 : 2
      max_count        = 10
      environment      = local.common_env
      secrets          = merge(local.app_secrets, { TJ_DATABASE_URL = aws_secretsmanager_secret.db["partner_worker"].arn })
      task_policy_json = data.aws_iam_policy_document.worker.json
    }
  }
}

output "alb_dns_name" { value = module.edge.alb_dns_name }
output "bucket_names" { value = module.storage.bucket_names }
output "database_endpoint" { value = module.database.endpoint }
output "database_arn" { value = module.database.arn }
output "bucket_arns" { value = module.storage.bucket_arns }
output "kms_key_arns" { value = module.kms.key_arns }
