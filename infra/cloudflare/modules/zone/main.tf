# T-018 Cloudflare for one partner hostname (REQ-SEC-001, REQ-SEC-002, REQ-SEC-009).
# TLS 1.3 only, HSTS preload, OWASP + Cloudflare managed WAF rules, rate limiting on auth
# endpoints, Authenticated Origin Pulls (the ALB rejects any request without Cloudflare's client
# certificate), and Cloudflare Access in front of the admin hostname.

terraform {
  required_providers {
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "~> 4.52"
    }
  }
}

variable "zone_id" { type = string }
variable "partner_hostname" {
  description = "e.g. partner.staging.tijori.ai"
  type        = string
}
variable "admin_hostname" {
  description = "e.g. admin.staging.tijori.ai"
  type        = string
}
variable "origin_dns_name" {
  description = "The ALB DNS name to proxy to."
  type        = string
}
variable "admin_allowed_email_domain" {
  description = "Tijori staff domain allowed through Cloudflare Access to the admin surface."
  type        = string
}
variable "account_id" { type = string }

# Cloudflare's managed ruleset IDs are global constants published by Cloudflare.
locals {
  cloudflare_managed_ruleset = "efb7b8c949ac4650a09736fc376e9aee"
  owasp_core_ruleset         = "4814384a9e5d4991b9815dcfc25d2f1f"
}

resource "cloudflare_record" "partner" {
  zone_id = var.zone_id
  name    = var.partner_hostname
  type    = "CNAME"
  content = var.origin_dns_name
  proxied = true # traffic must flow through Cloudflare; the origin only trusts Cloudflare
}

resource "cloudflare_zone_settings_override" "this" {
  zone_id = var.zone_id
  settings {
    ssl                      = "strict"
    min_tls_version          = "1.3"
    tls_1_3                  = "zrt"
    always_use_https         = "on"
    automatic_https_rewrites = "on"
    opportunistic_encryption = "off"
    browser_check            = "on"
    security_level           = "medium"
    security_header {
      enabled            = true
      max_age            = 63072000
      include_subdomains = true
      preload            = true
      nosniff            = true
    }
  }
}

resource "cloudflare_authenticated_origin_pulls" "zone" {
  zone_id = var.zone_id
  enabled = true
}

resource "cloudflare_ruleset" "waf_managed" {
  zone_id     = var.zone_id
  name        = "managed WAF"
  description = "Cloudflare Managed Ruleset and OWASP Core Ruleset (REQ-SEC-002)"
  kind        = "zone"
  phase       = "http_request_firewall_managed"

  rules {
    action      = "execute"
    expression  = "true"
    description = "Cloudflare Managed Ruleset"
    enabled     = true
    action_parameters {
      id = local.cloudflare_managed_ruleset
    }
  }

  rules {
    action      = "execute"
    expression  = "true"
    description = "OWASP Core Ruleset"
    enabled     = true
    action_parameters {
      id = local.owasp_core_ruleset
    }
  }
}

resource "cloudflare_ruleset" "custom" {
  zone_id     = var.zone_id
  name        = "partner custom rules"
  description = "Surface separation (PRIN-07)"
  kind        = "zone"
  phase       = "http_request_firewall_custom"

  rules {
    action      = "block"
    description = "Admin and customer APIs are never served on the partner hostname"
    enabled     = true
    expression  = "(http.host eq \"${var.partner_hostname}\" and (starts_with(http.request.uri.path, \"/api/v1/admin\") or starts_with(http.request.uri.path, \"/api/v1/app\")))"
  }
}

resource "cloudflare_ruleset" "rate_limits" {
  zone_id     = var.zone_id
  name        = "partner rate limits"
  description = "Edge rate limits in front of the application limiter (REQ-SEC-009)"
  kind        = "zone"
  phase       = "http_ratelimit"

  rules {
    action      = "block"
    description = "Sign-in, MFA and password reset: 30 requests per minute per IP"
    enabled     = true
    expression  = "(http.host eq \"${var.partner_hostname}\" and starts_with(http.request.uri.path, \"/api/v1/partner/auth/\") and http.request.method eq \"POST\")"
    ratelimit {
      characteristics     = ["ip.src", "cf.colo.id"]
      period              = 60
      requests_per_period = 30
      mitigation_timeout  = 600
    }
  }
}

# ---------------------------------------------------------------- admin surface: Tijori staff only
resource "cloudflare_zero_trust_access_application" "admin" {
  zone_id                   = var.zone_id
  name                      = "Tijori partner admin"
  domain                    = var.admin_hostname
  type                      = "self_hosted"
  session_duration          = "8h"
  app_launcher_visible      = false
  auto_redirect_to_identity = true
}

resource "cloudflare_zero_trust_access_policy" "admin_staff" {
  application_id = cloudflare_zero_trust_access_application.admin.id
  zone_id        = var.zone_id
  name           = "Tijori staff with MFA"
  precedence     = 1
  decision       = "allow"
  include {
    email_domain = [var.admin_allowed_email_domain]
  }
  require {
    auth_method = "mfa"
  }
}
