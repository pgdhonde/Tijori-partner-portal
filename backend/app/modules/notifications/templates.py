"""Notification templates (T-106; REQ-NOTIF-001/003/004).

Each template is fixed wording plus *allow-listed* parameters. The only family detail a
template may carry is the family's display name; nothing from the vault, no partner-written
free text (task titles, messages), and no tokens in links. ``test_notification_templates`` fails
if a template references a parameter outside ``SAFE_PARAMS``.

Deep links are portal routes only; opening one requires signing in (REQ-NOTIF-003).

Deviation from T-106 (``templates/email/*.mjml``): email bodies are rendered by the email
adapter from the template name and these same parameters; no MJML renderer exists yet.
"""

from __future__ import annotations

import string
from dataclasses import dataclass

# Every parameter any template may use. Identifiers are opaque portal IDs.
SAFE_PARAMS = frozenset(
    {"family_name", "family_id", "request_id", "request_no", "task_id", "window_hours", "count"}
)


@dataclass(frozen=True)
class Template:
    event_type: str
    title: str
    body: str
    link: str
    security: bool = False  # cannot be turned off (REQ-NOTIF-004)
    coalesce_s: int = 0  # drop repeats for the same user and link within this window

    @property
    def email_template(self) -> str:
        return f"notify_{self.event_type.lower()}"

    def params(self) -> set[str]:
        return {
            name
            for text in (self.title, self.body, self.link)
            for _, name, _, _ in string.Formatter().parse(text)
            if name
        }

    def render(self, params: dict[str, str]) -> tuple[str, str, str]:
        unknown = set(params) - SAFE_PARAMS
        if unknown:
            raise ValueError(f"unsafe notification parameters: {sorted(unknown)}")
        return self.title.format(**params), self.body.format(**params), self.link.format(**params)


TEMPLATES: dict[str, Template] = {
    t.event_type: t
    for t in (
        Template(
            "FAMILY_ASSIGNED",
            "New family assigned",
            "{family_name} was assigned to you.",
            "/families/{family_id}",
        ),
        Template(
            "CONSENT_APPROVED",
            "Access approved",
            "{family_name} approved your access request.",
            "/families/{family_id}/requests",
        ),
        Template(
            "CONSENT_DENIED",
            "Access declined",
            "{family_name} declined your access request.",
            "/families/{family_id}/requests",
        ),
        Template(
            "DOCUMENT_RECEIVED",
            "New answer received",
            "{family_name} answered part of {request_no}.",
            "/requests/{request_id}",
            coalesce_s=300,
        ),
        Template(
            "REQUEST_COMPLETED",
            "Request answered",
            "{family_name} answered every item of {request_no}.",
            "/requests/{request_id}",
        ),
        Template("TASK_DUE", "Task due soon", "A task is due within 24 hours.", "/tasks/{task_id}"),
        Template("TASK_OVERDUE", "Task overdue", "A task is past its due date.", "/tasks/{task_id}"),
        Template(
            "ACCESS_EXPIRING",
            "Access ending soon",
            "Your access to {family_name}'s shared information ends within {window_hours} hours.",
            "/compliance/permissions",
            coalesce_s=3600,
        ),
        Template(
            "ACCESS_REVOKED",
            "Access revoked",
            "{family_name} revoked your access. Shared items can no longer be opened.",
            "/compliance/permissions",
            security=True,
            coalesce_s=300,
        ),
        Template(
            "COMMISSION_APPROVED",
            "Commission approved",
            "One or more commissions were approved.",
            "/revenue/commissions",
            coalesce_s=3600,  # the daily approval run may approve many entries at once
        ),
        Template(
            "NEW_DEVICE",
            "New device key",
            "A new device key was added to your account. If this was not you, revoke it now.",
            "/settings",
            security=True,
        ),
        Template(
            "SESSION_REVOKED",
            "Signed out",
            "One of your sessions was ended. If this was not you, change your password.",
            "/settings",
            security=True,
            coalesce_s=60,
        ),
    )
}

# What users can configure (security templates are listed but locked).
CONFIGURABLE = tuple(sorted(TEMPLATES))
