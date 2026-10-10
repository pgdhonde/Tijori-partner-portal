# T-017 database: RDS PostgreSQL 16, Multi-AZ, encrypted, PITR 35 days (design §4, §25, REQ-AVAIL-002).
# Not publicly accessible; reachable only from the application security group, TLS enforced.
# The master password is generated and held by Secrets Manager (never in Terraform state).

variable "name" { type = string }
variable "vpc_id" { type = string }
variable "subnet_ids" { type = list(string) }
variable "client_security_group_ids" {
  description = "Security groups allowed to connect (ECS tasks / PgBouncer)."
  type        = list(string)
}
variable "instance_class" { type = string }
variable "allocated_storage_gb" {
  type    = number
  default = 100
}
variable "multi_az" {
  type    = bool
  default = true
}
variable "kms_key_arn" { type = string }
variable "deletion_protection" {
  type    = bool
  default = true
}
variable "replicate_source_db" {
  description = <<-EOT
    ARN of a primary in another region: this instance is then its cross-region read replica, the
    DR warm standby (design §25). Setting it back to null promotes the replica to a standalone
    primary in place (ops/runbooks/dr.md).
  EOT
  type        = string
  default     = null
}

locals {
  replica = var.replicate_source_db != null
}

resource "aws_db_subnet_group" "this" {
  name       = var.name
  subnet_ids = var.subnet_ids
}

resource "aws_security_group" "db" {
  name        = "${var.name}-db"
  description = "PostgreSQL from application tasks only"
  vpc_id      = var.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "db" {
  for_each                     = toset(var.client_security_group_ids)
  security_group_id            = aws_security_group.db.id
  referenced_security_group_id = each.value
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
  description                  = "PostgreSQL from app"
}

resource "aws_db_parameter_group" "this" {
  name   = "${var.name}-pg16"
  family = "postgres16"
  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }
  parameter {
    name         = "shared_preload_libraries"
    value        = "pg_stat_statements"
    apply_method = "pending-reboot"
  }
  parameter {
    name  = "log_min_duration_statement"
    value = "250" # ms; slow-query visibility for the p95 budgets (design §22)
  }
  parameter {
    name  = "idle_in_transaction_session_timeout"
    value = "30000"
  }
}

resource "aws_db_instance" "this" {
  # checkov:skip=CKV_AWS_157: Multi-AZ is var.multi_az: true in prod; the DR read replica (envs/dr) is single-AZ until promoted, then Multi-AZ.
  identifier     = var.name
  engine         = "postgres"
  engine_version = "16"
  instance_class = var.instance_class

  # A replica inherits the database, the master user and its password from the source.
  replicate_source_db         = var.replicate_source_db
  db_name                     = local.replica ? null : "tijori_partner"
  username                    = local.replica ? null : "tijori_admin"
  manage_master_user_password = local.replica ? null : true

  allocated_storage     = var.allocated_storage_gb
  max_allocated_storage = var.allocated_storage_gb * 4
  storage_type          = "gp3"
  storage_encrypted     = true
  kms_key_id            = var.kms_key_arn

  multi_az               = var.multi_az
  db_subnet_group_name   = aws_db_subnet_group.this.name
  vpc_security_group_ids = [aws_security_group.db.id]
  publicly_accessible    = false
  parameter_group_name   = aws_db_parameter_group.this.name
  ca_cert_identifier     = "rds-ca-rsa2048-g1"

  iam_database_authentication_enabled = true
  backup_retention_period             = 35
  backup_window                       = "20:00-21:00" # 01:30-02:30 IST
  maintenance_window                  = "sun:21:30-sun:22:30"
  copy_tags_to_snapshot               = true
  deletion_protection                 = var.deletion_protection
  skip_final_snapshot                 = false
  final_snapshot_identifier           = "${var.name}-final"
  auto_minor_version_upgrade          = true

  monitoring_interval = 60
  monitoring_role_arn = aws_iam_role.monitoring.arn

  performance_insights_enabled    = true
  performance_insights_kms_key_id = var.kms_key_arn
  enabled_cloudwatch_logs_exports = ["postgresql"]
}

data "aws_iam_policy_document" "monitoring_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["monitoring.rds.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "monitoring" {
  name               = "${var.name}-rds-monitoring"
  assume_role_policy = data.aws_iam_policy_document.monitoring_assume.json
}

resource "aws_iam_role_policy_attachment" "monitoring" {
  role       = aws_iam_role.monitoring.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonRDSEnhancedMonitoringRole"
}

output "endpoint" { value = aws_db_instance.this.address }
output "port" { value = aws_db_instance.this.port }
output "arn" { value = aws_db_instance.this.arn }
output "master_secret_arn" { value = try(aws_db_instance.this.master_user_secret[0].secret_arn, null) }
output "security_group_id" { value = aws_security_group.db.id }
