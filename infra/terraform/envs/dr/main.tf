# DR standby root (T-136, design §25): the production stack's pilot light in ap-south-2.
#
#   terraform init && terraform plan -var-file=dr.tfvars       (production credentials)
#
# The same stack module as prod, with standby = true: every service at 0 tasks, the database a
# cross-region read replica of production, and the C3 field and secret keys replicas of
# production's multi-region keys. Failover (ops/runbooks/dr.md) promotes the replica and scales
# the services up; nothing else about this environment changes.
#
# Cloudflare is not managed here: the production root owns the DNS records, and failover points
# them at this region's load balancer (origin_override in envs/prod).

terraform {
  required_version = ">= 1.9"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "~> 4.52"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
  backend "s3" {
    # Configured at init time. The state bucket must itself be readable from ap-south-2
    # (replicated state bucket, see ops/runbooks/dr.md "Before a disaster").
  }
}

variable "env" { type = string }
variable "aws_region" {
  type    = string
  default = "ap-south-2"
}
variable "azs" { type = list(string) }
variable "vpc_cidr" { type = string }
variable "db_instance_class" { type = string }
variable "redis_node_type" { type = string }
variable "mq_instance_type" { type = string }
variable "image_tag" { type = string }
variable "ecr_registry" { type = string }
variable "partner_hostname" { type = string }
variable "origin_certificate_arn" { type = string }
variable "api_desired" { type = number }
variable "api_max" { type = number }
variable "standby" {
  description = "true while production serves; false after failover (ops/runbooks/dr.md)."
  type        = bool
}
variable "primary_database_arn" {
  description = "Production database ARN. Set to null to promote the replica (failover)."
  type        = string
  default     = null
}
variable "primary_kms_key_arns" {
  description = "Production multi-region keys to replicate here: class => ARN."
  type        = map(string)
}

provider "aws" {
  region = var.aws_region
  default_tags {
    tags = {
      Project     = "tijori-partner-portal"
      Environment = var.env
      ManagedBy   = "terraform"
      DataClass   = "C2-C4" # see design §18.1
    }
  }
}

provider "cloudflare" {} # read-only here: the IP ranges for the ALB allow-list

data "cloudflare_ip_ranges" "this" {}

module "stack" {
  source                 = "../../modules/stack"
  env                    = var.env
  app_env                = "prod" # the application is production; only resource names say dr
  azs                    = var.azs
  vpc_cidr               = var.vpc_cidr
  single_nat_gateway     = false
  db_instance_class      = var.db_instance_class
  db_multi_az            = !var.standby # a replica is single-AZ; the promoted primary is Multi-AZ
  redis_node_type        = var.redis_node_type
  mq_instance_type       = var.mq_instance_type
  image_tag              = var.image_tag
  ecr_registry           = var.ecr_registry
  partner_origin         = "https://${var.partner_hostname}"
  origin_certificate_arn = var.origin_certificate_arn
  cloudflare_ipv4_cidrs  = data.cloudflare_ip_ranges.this.ipv4_cidr_blocks
  cloudflare_ipv6_cidrs  = data.cloudflare_ip_ranges.this.ipv6_cidr_blocks
  api_desired            = var.api_desired
  api_max                = var.api_max
  standby                = var.standby
  db_replicate_source    = var.primary_database_arn
  kms_replica_of         = var.primary_kms_key_arns
}

output "alb_dns_name" { value = module.stack.alb_dns_name }
output "database_endpoint" { value = module.stack.database_endpoint }
output "bucket_arns" { value = module.stack.bucket_arns }
output "kms_key_arns" { value = module.stack.kms_key_arns }
