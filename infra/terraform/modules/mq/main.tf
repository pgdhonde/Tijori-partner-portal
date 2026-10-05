# T-017 broker: Amazon MQ for RabbitMQ, 3-node cluster across AZs, private only (ADR-08).
# Amazon MQ for RabbitMQ encrypts at rest with an AWS-owned key (customer-managed keys are not
# supported for this engine). Messages carry IDs and codes only, never vault data (design §14.1).

variable "name" { type = string }
variable "vpc_id" { type = string }
variable "subnet_ids" { type = list(string) }
variable "client_security_group_ids" { type = list(string) }
variable "instance_type" { type = string }
variable "secrets_kms_key_arn" { type = string }

resource "aws_security_group" "mq" {
  name        = "${var.name}-mq"
  description = "AMQPS from application tasks only"
  vpc_id      = var.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "mq" {
  for_each                     = toset(var.client_security_group_ids)
  security_group_id            = aws_security_group.mq.id
  referenced_security_group_id = each.value
  from_port                    = 5671
  to_port                      = 5671
  ip_protocol                  = "tcp"
  description                  = "AMQPS from app"
}

resource "random_password" "mq" {
  length           = 40
  special          = true
  override_special = "-_.~"
}

resource "aws_secretsmanager_secret" "mq" {
  # checkov:skip=CKV2_AWS_57: Rotated via ops/runbooks/db-bootstrap.md (Rotation); automating it is a follow-up in tasks.md 1.4.
  name       = "${var.name}/amqp"
  kms_key_id = var.secrets_kms_key_arn
}

resource "aws_secretsmanager_secret_version" "mq" {
  secret_id     = aws_secretsmanager_secret.mq.id
  secret_string = jsonencode({ username = "tijori", password = random_password.mq.result })
}

resource "aws_mq_broker" "this" {
  # checkov:skip=CKV_AWS_209: Amazon MQ for RabbitMQ does not support customer-managed KMS keys; messages carry IDs and codes only.
  broker_name                = var.name
  engine_type                = "RabbitMQ"
  engine_version             = "3.13"
  host_instance_type         = var.instance_type
  deployment_mode            = "CLUSTER_MULTI_AZ"
  publicly_accessible        = false
  subnet_ids                 = var.subnet_ids
  security_groups            = [aws_security_group.mq.id]
  auto_minor_version_upgrade = true
  apply_immediately          = false

  user {
    username = "tijori"
    password = random_password.mq.result
  }

  logs {
    general = true
  }

  maintenance_window_start_time {
    day_of_week = "SUNDAY"
    time_of_day = "21:30"
    time_zone   = "UTC"
  }
}

output "amqps_endpoint" { value = aws_mq_broker.this.instances[0].endpoints[0] }
output "credentials_secret_arn" { value = aws_secretsmanager_secret.mq.arn }
