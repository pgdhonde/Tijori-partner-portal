# T-017 cache: ElastiCache Redis 7 with TLS, AUTH and at-rest encryption (design §4).
# Redis is non-authoritative (ADR-03): sessions and grants are never stored here.

variable "name" { type = string }
variable "vpc_id" { type = string }
variable "subnet_ids" { type = list(string) }
variable "client_security_group_ids" { type = list(string) }
variable "node_type" { type = string }
variable "kms_key_arn" { type = string }
variable "secrets_kms_key_arn" { type = string }

resource "aws_elasticache_subnet_group" "this" {
  name       = var.name
  subnet_ids = var.subnet_ids
}

resource "aws_security_group" "redis" {
  name        = "${var.name}-redis"
  description = "Redis from application tasks only"
  vpc_id      = var.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "redis" {
  for_each                     = toset(var.client_security_group_ids)
  security_group_id            = aws_security_group.redis.id
  referenced_security_group_id = each.value
  from_port                    = 6379
  to_port                      = 6379
  ip_protocol                  = "tcp"
  description                  = "Redis from app"
}

resource "random_password" "auth" {
  length  = 48
  special = false # ElastiCache AUTH tokens allow a restricted character set
}

resource "aws_secretsmanager_secret" "auth" {
  # checkov:skip=CKV2_AWS_57: Rotated via ops/runbooks/db-bootstrap.md (Rotation); automating it is a follow-up in tasks.md 1.4.
  name       = "${var.name}/redis-auth"
  kms_key_id = var.secrets_kms_key_arn
}

resource "aws_secretsmanager_secret_version" "auth" {
  secret_id     = aws_secretsmanager_secret.auth.id
  secret_string = random_password.auth.result
}

resource "aws_elasticache_replication_group" "this" {
  replication_group_id       = var.name
  description                = "${var.name} cache and rate limiting"
  engine                     = "redis"
  engine_version             = "7.1"
  node_type                  = var.node_type
  num_cache_clusters         = 2
  automatic_failover_enabled = true
  multi_az_enabled           = true
  port                       = 6379
  subnet_group_name          = aws_elasticache_subnet_group.this.name
  security_group_ids         = [aws_security_group.redis.id]
  at_rest_encryption_enabled = true
  kms_key_id                 = var.kms_key_arn
  transit_encryption_enabled = true
  auth_token                 = random_password.auth.result
  snapshot_retention_limit   = 0 # contents are reconstructible; nothing to restore
  apply_immediately          = false
}

output "primary_endpoint" { value = aws_elasticache_replication_group.this.primary_endpoint_address }
output "auth_secret_arn" { value = aws_secretsmanager_secret.auth.arn }
