"""Capability catalogue (T-031, design §7.2).

Capabilities say what *kind* of action a user may attempt. None of them grants access to family
vault data; that always also needs a customer-approved data grant (REQ-RBAC-006).

``Capability`` + ``CATALOGUE`` are the source of truth. Migration 0007 seeds them into
``partner_capabilities``; a consistency test keeps this module, the database and
``seeds/roles.v1.json`` in step.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Capability(StrEnum):
    # Organisation
    ORG_READ = "org.read"
    ORG_UPDATE = "org.update"
    ORG_LEGAL_IDENTITY_UPDATE = "org.legal_identity.update"
    ORG_BANK_MANAGE = "org.bank.manage"
    ORG_AGREEMENT_ACCEPT = "org.agreement.accept"
    ORG_TRANSFER_OWNERSHIP = "org.transfer_ownership"
    ORG_TERMINATE_REQUEST = "org.terminate_request"
    BRANCH_MANAGE = "branch.manage"
    TEAM_MANAGE = "team.manage"
    # People
    USER_READ = "user.read"
    USER_INVITE = "user.invite"
    USER_UPDATE = "user.update"
    USER_OFFBOARD = "user.offboard"
    ROLE_ASSIGN = "role.assign"
    ROLE_MANAGE = "role.manage"
    KEY_ATTEST = "key.attest"
    # Families
    FAMILY_READ = "family.read"
    FAMILY_INVITE = "family.invite"
    FAMILY_ASSIGN = "family.assign"
    READINESS_READ = "readiness.read"
    CHECKLIST_READ = "checklist.read"
    CHECKLIST_MANAGE = "checklist.manage"
    # Work
    REQUEST_READ = "request.read"
    REQUEST_CREATE = "request.create"
    REQUEST_UPDATE = "request.update"
    REQUEST_REVIEW = "request.review"
    CONSENT_REQUEST_CREATE = "consent.request.create"
    GRANT_READ = "grant.read"
    GRANT_USE = "grant.use"
    TASK_READ = "task.read"
    TASK_MANAGE = "task.manage"
    # Phase 2 work
    CASE_READ = "case.read"
    CASE_CREATE = "case.create"
    CASE_MANAGE = "case.manage"
    MESSAGE_READ = "message.read"
    MESSAGE_SEND = "message.send"
    DOCPUSH_CREATE = "docpush.create"
    SERVICE_READ = "service.read"
    SERVICE_MANAGE = "service.manage"
    QUOTE_MANAGE = "quote.manage"
    ORDER_READ = "order.read"
    PAYMENT_READ = "payment.read"
    # Growth and revenue
    DASHBOARD_READ = "dashboard.read"
    REFERRAL_READ = "referral.read"
    REFERRAL_MANAGE = "referral.manage"
    COMMISSION_READ = "commission.read"
    PAYOUT_READ = "payout.read"
    CAMPAIGN_JOIN = "campaign.join"
    # Compliance
    AUDIT_READ = "audit.read"
    AUDIT_EXPORT = "audit.export"
    SUPPORT_USE = "support.use"
    TRAINING_READ = "training.read"

    @property
    def info(self) -> CapabilityInfo:
        return CATALOGUE[self]


@dataclass(frozen=True)
class CapabilityInfo:
    phase: int
    description: str
    requires_step_up: bool = False
    compliance_allowed: bool = False  # still usable while the org is SUSPENDED (design §7.6)
    reserved_owner: bool = False  # never attachable to a non-Owner role (REQ-RBAC-003)


C = Capability
CATALOGUE: dict[Capability, CapabilityInfo] = {
    C.ORG_READ: CapabilityInfo(1, "View organisation profile", compliance_allowed=True),
    C.ORG_UPDATE: CapabilityInfo(1, "Edit organisation profile and onboarding sections"),
    C.ORG_LEGAL_IDENTITY_UPDATE: CapabilityInfo(
        1, "Change PAN, GSTIN, CIN/LLPIN or legal name", requires_step_up=True
    ),
    C.ORG_BANK_MANAGE: CapabilityInfo(1, "Manage payout bank account", requires_step_up=True),
    C.ORG_AGREEMENT_ACCEPT: CapabilityInfo(
        1, "Accept partner agreements", requires_step_up=True, compliance_allowed=True
    ),
    C.ORG_TRANSFER_OWNERSHIP: CapabilityInfo(
        1, "Transfer organisation ownership", requires_step_up=True, reserved_owner=True
    ),
    C.ORG_TERMINATE_REQUEST: CapabilityInfo(
        1,
        "Request organisation termination",
        requires_step_up=True,
        compliance_allowed=True,
        reserved_owner=True,
    ),
    C.BRANCH_MANAGE: CapabilityInfo(1, "Manage branches"),
    C.TEAM_MANAGE: CapabilityInfo(1, "Manage teams and membership"),
    C.USER_READ: CapabilityInfo(1, "View team members", compliance_allowed=True),
    C.USER_INVITE: CapabilityInfo(1, "Invite team members"),
    C.USER_UPDATE: CapabilityInfo(1, "Edit team members"),
    C.USER_OFFBOARD: CapabilityInfo(
        1, "Offboard team members", requires_step_up=True, compliance_allowed=True
    ),
    C.ROLE_ASSIGN: CapabilityInfo(1, "Assign roles", requires_step_up=True),
    C.ROLE_MANAGE: CapabilityInfo(2, "Create custom roles", requires_step_up=True),
    C.KEY_ATTEST: CapabilityInfo(1, "Approve a team member's new device key", requires_step_up=True),
    C.FAMILY_READ: CapabilityInfo(1, "View family list and safe summary"),
    C.FAMILY_INVITE: CapabilityInfo(1, "Invite families"),
    C.FAMILY_ASSIGN: CapabilityInfo(1, "Assign families to branches, teams and advisors"),
    C.READINESS_READ: CapabilityInfo(1, "View readiness"),
    C.CHECKLIST_READ: CapabilityInfo(1, "View onboarding checklists"),
    C.CHECKLIST_MANAGE: CapabilityInfo(1, "Assign, comment on, remind and review checklist items"),
    C.REQUEST_READ: CapabilityInfo(1, "View information and document requests"),
    C.REQUEST_CREATE: CapabilityInfo(1, "Create requests"),
    C.REQUEST_UPDATE: CapabilityInfo(1, "Edit, send, cancel and close requests"),
    C.REQUEST_REVIEW: CapabilityInfo(1, "Review request responses"),
    C.CONSENT_REQUEST_CREATE: CapabilityInfo(1, "Ask a family for access"),
    C.GRANT_READ: CapabilityInfo(1, "View the organisation's grant register", compliance_allowed=True),
    C.GRANT_USE: CapabilityInfo(1, "Be a grant recipient and use own grants"),
    C.TASK_READ: CapabilityInfo(1, "View tasks"),
    C.TASK_MANAGE: CapabilityInfo(1, "Create and update tasks"),
    C.CASE_READ: CapabilityInfo(2, "View cases"),
    C.CASE_CREATE: CapabilityInfo(2, "Create cases"),
    C.CASE_MANAGE: CapabilityInfo(2, "Manage cases and steps"),
    C.MESSAGE_READ: CapabilityInfo(2, "Read messages"),
    C.MESSAGE_SEND: CapabilityInfo(2, "Send messages"),
    C.DOCPUSH_CREATE: CapabilityInfo(2, "Push documents to families"),
    C.SERVICE_READ: CapabilityInfo(2, "View service requests"),
    C.SERVICE_MANAGE: CapabilityInfo(2, "Manage service offerings and requests"),
    C.QUOTE_MANAGE: CapabilityInfo(2, "Create and send quotes"),
    C.ORDER_READ: CapabilityInfo(2, "View orders"),
    C.PAYMENT_READ: CapabilityInfo(2, "View payments"),
    C.DASHBOARD_READ: CapabilityInfo(1, "View dashboard"),
    C.REFERRAL_READ: CapabilityInfo(1, "View referrals"),
    C.REFERRAL_MANAGE: CapabilityInfo(1, "Create referral and campaign links"),
    C.COMMISSION_READ: CapabilityInfo(1, "View commissions", compliance_allowed=True),
    C.PAYOUT_READ: CapabilityInfo(1, "View payouts", compliance_allowed=True),
    C.CAMPAIGN_JOIN: CapabilityInfo(2, "Join campaigns"),
    C.AUDIT_READ: CapabilityInfo(1, "View audit logs", compliance_allowed=True),
    C.AUDIT_EXPORT: CapabilityInfo(1, "Export audit logs", requires_step_up=True, compliance_allowed=True),
    C.SUPPORT_USE: CapabilityInfo(1, "Use support", compliance_allowed=True),
    C.TRAINING_READ: CapabilityInfo(2, "View training"),
}
