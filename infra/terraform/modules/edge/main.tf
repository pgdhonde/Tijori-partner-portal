# T-017/T-018 edge: public ALB reachable only by Cloudflare (REQ-SEC-002, design §5.2).
# Two independent controls: the security group admits only Cloudflare's IP ranges, and the
# listener requires Cloudflare's Authenticated Origin Pull client certificate (mutual TLS).

variable "name" { type = string }
variable "vpc_id" { type = string }
variable "public_subnet_ids" { type = list(string) }
variable "cloudflare_ipv4_cidrs" { type = list(string) }
variable "cloudflare_ipv6_cidrs" { type = list(string) }
variable "certificate_arn" {
  description = "ACM certificate for the origin hostname (Cloudflare Origin CA or public)."
  type        = string
}
variable "origin_pull_ca_s3_bucket" {
  description = "Bucket holding Cloudflare's origin-pull CA bundle (PEM) for the mTLS trust store."
  type        = string
}
variable "origin_pull_ca_s3_key" { type = string }
variable "logs_bucket" {
  description = "Bucket for ALB access logs."
  type        = string
}

resource "aws_security_group" "alb" {
  name        = "${var.name}-alb"
  description = "HTTPS from Cloudflare only"
  vpc_id      = var.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "cf_v4" {
  for_each          = toset(var.cloudflare_ipv4_cidrs)
  security_group_id = aws_security_group.alb.id
  cidr_ipv4         = each.value
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  description       = "Cloudflare"
}

resource "aws_vpc_security_group_ingress_rule" "cf_v6" {
  for_each          = toset(var.cloudflare_ipv6_cidrs)
  security_group_id = aws_security_group.alb.id
  cidr_ipv6         = each.value
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  description       = "Cloudflare"
}

resource "aws_lb" "this" {
  # checkov:skip=CKV2_AWS_28: WAF runs at Cloudflare (T-018); this ALB only accepts Cloudflare's mTLS client certificate.
  name                       = var.name
  load_balancer_type         = "application"
  internal                   = false
  subnets                    = var.public_subnet_ids
  security_groups            = [aws_security_group.alb.id]
  drop_invalid_header_fields = true
  enable_deletion_protection = true
  idle_timeout               = 75 # longer than the 25 s SSE heartbeat (design §14.4)
  access_logs {
    bucket  = var.logs_bucket
    prefix  = var.name
    enabled = true
  }
}

resource "aws_lb_trust_store" "cloudflare" {
  name                             = "${var.name}-cf-aop"
  ca_certificates_bundle_s3_bucket = var.origin_pull_ca_s3_bucket
  ca_certificates_bundle_s3_key    = var.origin_pull_ca_s3_key
}

resource "aws_lb_target_group" "web" {
  # checkov:skip=CKV_AWS_378: TLS terminates at the ALB; the hop to tasks stays inside private subnets and is security-group restricted.
  name        = "${var.name}-web"
  port        = 8080
  protocol    = "HTTP"
  vpc_id      = var.vpc_id
  target_type = "ip"
  health_check {
    path    = "/"
    matcher = "200"
  }
  deregistration_delay = 30
}

resource "aws_lb_target_group" "api" {
  # checkov:skip=CKV_AWS_378: TLS terminates at the ALB; the hop to tasks stays inside private subnets and is security-group restricted.
  name        = "${var.name}-api"
  port        = 8000
  protocol    = "HTTP"
  vpc_id      = var.vpc_id
  target_type = "ip"
  health_check {
    path                = "/readyz"
    matcher             = "200"
    healthy_threshold   = 2
    unhealthy_threshold = 2
    interval            = 10
  }
  deregistration_delay = 30
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.this.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-3-2021-06" # TLS 1.3 only (REQ-SEC-001)
  certificate_arn   = var.certificate_arn

  mutual_authentication {
    mode            = "verify"
    trust_store_arn = aws_lb_trust_store.cloudflare.arn
  }

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.web.arn
  }
}

resource "aws_lb_listener_rule" "api" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 10
  condition {
    path_pattern {
      values = ["/api/*", "/healthz", "/readyz"]
    }
  }
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }
}

output "alb_dns_name" { value = aws_lb.this.dns_name }
output "alb_security_group_id" { value = aws_security_group.alb.id }
output "web_target_group_arn" { value = aws_lb_target_group.web.arn }
output "api_target_group_arn" { value = aws_lb_target_group.api.arn }
