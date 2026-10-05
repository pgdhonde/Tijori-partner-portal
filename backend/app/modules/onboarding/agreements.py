"""Agreement templates and acceptance (T-054, REQ-ONB-006, REQ-ONB-007).

* Templates are versioned; each stores its text and the SHA-256 of that text (a database check
  keeps the two consistent). The partner client echoes the hash of what it displayed, and the
  acceptance records that hash, the user, the time and the IP prefix.
* The *current* template of a kind is the newest PUBLISHED version already in effect. An
  organisation satisfies a kind when it accepted the current version, or an earlier version when
  the current one does not require re-acceptance.
* When the current version of a kind requires re-acceptance and an active organisation has not
  accepted it, the PDP limits the organisation to reading and accepting (``REACCEPTANCE_SQL``).
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result, ip_prefix
from app.core import events
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode, FieldError
from app.modules.onboarding.models import Agreement, AgreementKind, AgreementTemplate

# Used inside identity.authenticate (one query per request); "o" is the caller's organisation.
REACCEPTANCE_SQL = """
    EXISTS (
        SELECT 1 FROM partner_agreement_templates t
        WHERE t.status = 'PUBLISHED' AND t.requires_reacceptance AND t.effective_at <= now()
          AND t.version = (SELECT max(t2.version) FROM partner_agreement_templates t2
                           WHERE t2.kind = t.kind AND t2.status = 'PUBLISHED' AND t2.effective_at <= now())
          AND NOT EXISTS (SELECT 1 FROM partner_agreements a
                          WHERE a.org_id = o.id AND a.template_id = t.id)
    )
"""


@dataclass(frozen=True)
class AgreementView:
    template: AgreementTemplate
    acceptance: Agreement | None

    @property
    def accepted(self) -> bool:
        return self.acceptance is not None


def document_hash(body: str) -> bytes:
    return hashlib.sha256(body.encode()).digest()


async def current_templates(s: AsyncSession) -> list[AgreementTemplate]:
    now = utcnow()
    rows = (
        await s.execute(
            select(AgreementTemplate)
            .where(AgreementTemplate.status == "PUBLISHED", AgreementTemplate.effective_at <= now)
            .order_by(AgreementTemplate.kind, AgreementTemplate.version.desc())
        )
    ).scalars()
    current: dict[str, AgreementTemplate] = {}
    for row in rows:
        current.setdefault(row.kind, row)
    return [current[k] for k in AgreementKind.ALL if k in current]


async def views(s: AsyncSession, org_id: uuid.UUID) -> list[AgreementView]:
    templates = await current_templates(s)
    accepted = {
        a.template_id: a
        for a in (await s.execute(select(Agreement).where(Agreement.org_id == org_id))).scalars()
    }
    earlier: dict[str, Agreement] = {}
    if accepted:
        for tmpl in (
            await s.execute(select(AgreementTemplate).where(AgreementTemplate.id.in_(accepted)))
        ).scalars():
            earlier.setdefault(tmpl.kind, accepted[tmpl.id])
    out = []
    for tmpl in templates:
        acceptance = accepted.get(tmpl.id)
        if acceptance is None and not tmpl.requires_reacceptance:
            acceptance = earlier.get(tmpl.kind)
        out.append(AgreementView(tmpl, acceptance))
    return out


async def missing_kinds(s: AsyncSession, org_id: uuid.UUID) -> list[str]:
    """Kinds required for approval (agreement + DPA) that the organisation has not satisfied."""
    satisfied = {v.template.kind for v in await views(s, org_id) if v.accepted}
    return [k for k in AgreementKind.REQUIRED_FOR_APPROVAL if k not in satisfied]


def verify_integrity(template: AgreementTemplate) -> None:
    """The stored text must still hash to the stored digest before it is served or accepted."""
    if not secrets.compare_digest(document_hash(template.document_body), template.document_sha256):
        raise DomainError(ErrorCode.SERVICE_UNAVAILABLE)


async def accept(
    s: AsyncSession,
    audit: AuditWriter,
    *,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    template_id: uuid.UUID,
    shown_sha256_hex: str,
    meta: RequestMeta,
) -> Agreement:
    template = next((t for t in await current_templates(s) if t.id == template_id), None)
    if template is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)  # unknown, draft, retired or superseded
    verify_integrity(template)
    if not secrets.compare_digest(bytes.fromhex(shown_sha256_hex), template.document_sha256):
        raise DomainError(
            ErrorCode.VALIDATION_FAILED,
            [
                FieldError(
                    "document_sha256", "stale", "This agreement has changed. Please read the latest version."
                )
            ],
        )
    existing = (
        await s.execute(
            select(Agreement).where(Agreement.org_id == org_id, Agreement.template_id == template_id)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing  # accepting twice is harmless; the first acceptance is the record
    row = Agreement(
        org_id=org_id,
        template_id=template.id,
        accepted_by=user_id,
        accepted_at=utcnow(),
        ip_prefix=ip_prefix(meta.ip),
        document_sha256=template.document_sha256,
    )
    s.add(row)
    try:
        await s.flush()
    except IntegrityError:
        raise DomainError(ErrorCode.CONFLICT_STATE) from None
    await audit.record(
        s,
        AuditEntry(
            "agreement.accepted",
            "accept",
            Result.ALLOWED,
            ActorType.PARTNER_USER,
            actor_id=user_id,
            org_id=org_id,
            object_type="agreement",
            object_id=row.id,
            session_id=session_id,
            details={"kind": template.kind, "version": template.version},
        ),
        meta,
    )
    await events.emit(
        s,
        "partner.agreement.accepted",
        aggregate_type="organisation",
        aggregate_id=org_id,
        org_id=org_id,
        data={
            "agreement_id": str(row.id),
            "template_id": str(template.id),
            "kind": template.kind,
            "version": template.version,
            "accepted_by": str(user_id),
        },
    )
    return row
