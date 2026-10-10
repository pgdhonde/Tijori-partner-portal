# Production environment root (T-017/T-018). Apply only with production credentials:
#   terraform init && terraform plan -var-file=prod.tfvars
# Production differs only in envs/prod/*.tfvars sizes and hostnames.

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
    # Configured per environment at init time: bucket, key, region, use_lockfile = true
  }
}

variable "env" { type = string }
variable "aws_region" {
  type    = string
  default = "ap-south-1"
}
variable "vpc_cidr" { type = string }
variable "single_nat_gateway" { type = bool }
variable "db_instance_class" { type = string }
variable "db_multi_az" { type = bool }
variable "redis_node_type" { type = string }
variable "mq_instance_type" { type = string }
variable "image_tag" { type = string }
variable "ecr_registry" { type = string }
variable "partner_hostname" { type = string }
variable "admin_hostname" { type = string }
variable "origin_certificate_arn" { type = string }
variable "cloudflare_zone_id" { type = string }
variable "cloudflare_account_id" { type = string }
variable "admin_allowed_email_domain" { type = string }
variable "api_desired" { type = number }
variable "api_max" { type = number }
variable "dr_region" {
  type    = string
  default = "ap-south-2"
}
variable "dr" {
  description = <<-EOT
    The DR standby's outputs (envs/dr: bucket_arns, kms_key_arns). null until envs/dr exists;
    then the DR module adds backup copies and S3 replication into it (ops/runbooks/dr.md).
  EOT
  type = object({
    bucket_arns  = map(string)
    kms_key_arns = map(string)
  })
  default = null
}
variable "origin_override" {
  description = "Failover only: the DR load balancer's DNS name, so Cloudflare sends traffic there."
  type        = string
  default     = null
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

provider "aws" {
  alias  = "dr"
  region = var.dr_region
  default_tags {
    tags = {
      Project     = "tijori-partner-portal"
      Environment = var.env
      ManagedBy   = "terraform"
      DataClass   = "C2-C4"
    }
  }
}

provider "cloudflare" {}

data "cloudflare_ip_ranges" "this" {}

module "stack" {
  source                 = "../../modules/stack"
  env                    = var.env
  vpc_cidr               = var.vpc_cidr
  single_nat_gateway     = var.single_nat_gateway
  db_instance_class      = var.db_instance_class
  db_multi_az            = var.db_multi_az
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
}

module "cloudflare" {
  source                     = "../../../cloudflare/modules/zone"
  zone_id                    = var.cloudflare_zone_id
  account_id                 = var.cloudflare_account_id
  partner_hostname           = var.partner_hostname
  admin_hostname             = var.admin_hostname
  origin_dns_name            = coalesce(var.origin_override, module.stack.alb_dns_name)
  admin_allowed_email_domain = var.admin_allowed_email_domain
}

module "dr" {
  count  = var.dr == null ? 0 : 1
  source = "../../modules/dr"
  providers = {
    aws    = aws
    aws.dr = aws.dr
  }
  name                = "tijori-partner-${var.env}"
  database_arn        = module.stack.database_arn
  source_buckets      = module.stack.bucket_arns
  source_kms_key_arns = module.stack.kms_key_arns
  dr_buckets          = var.dr.bucket_arns
  dr_kms_key_arns     = var.dr.kms_key_arns
}

output "alb_dns_name" { value = module.stack.alb_dns_name }
output "database_arn" { value = module.stack.database_arn }
output "kms_key_arns" { value = module.stack.kms_key_arns }
output "buckets" { value = module.stack.bucket_names }
