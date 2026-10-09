"""Referral codes, links and QR codes (T-115; REQ-REF-001, REQ-TIER-002).

* An organisation gets its DEFAULT code when it becomes ACTIVE, from the ``partner.org.activated``
  consumer. Partners with ``referral.manage`` add CAMPAIGN or USER codes, up to the tier's
  ``max_referral_links`` (every code counts, including the default).
* A code is 8 Crockford base32 characters from the OS CSPRNG (40 bits). Collisions are retried
  in a savepoint. Codes are public by design (they are printed on QR codes); what stops anyone
  walking the space is the per-visitor click rate limit (T-116), not secrecy.
* QR codes are rendered on the server (segno) as SVG or PNG, and encode only the public URL.
"""

from __future__ import annotations

import io
import secrets
import uuid
from typing import Any

import segno
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.authz.pdp import Principal
from app.core.consumer import Consumer
from app.core.errors import DomainError, ErrorCode
from app.core.events import Event
from app.core.ids import Prefix, decode_id, uuid7
from app.core.logging import get_logger
from app.modules.referrals.models import CodeKind, ReferralCode
from app.modules.tiers import service as tiers

log = get_logger(__name__)
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32: no I, L, O, U
CODE_LENGTH = 8
MAX_ATTEMPTS = 5


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))


def link_url(base: str, code: ReferralCode) -> str:
    url = f"{base.rstrip('/')}/{code.code}"
    return f"{url}?c={code.campaign_code}" if code.campaign_code else url


def render_qr(url: str, fmt: str) -> tuple[bytes, str]:
    qr = segno.make(url, error="m", micro=False)
    out = io.BytesIO()
    if fmt == "svg":
        qr.save(out, kind="svg", scale=8, border=4, xmldecl=False, svgns=True, title="Tijori referral link")
        return out.getvalue(), "image/svg+xml"
    qr.save(out, kind="png", scale=10, border=4)
    return out.getvalue(), "image/png"


async def _insert(s: AsyncSession, **fields: Any) -> ReferralCode:
    for _ in range(MAX_ATTEMPTS):
        code = ReferralCode(id=uuid7(), code=new_code(), **fields)
        try:
            async with s.begin_nested():
                s.add(code)
                await s.flush()
        except IntegrityError as exc:
            if "uq_prc_default" in str(exc.orig):
                raise  # a second default is a bug, not a collision
            continue  # a code collision: draw again
        return code
    raise DomainError(ErrorCode.SERVICE_UNAVAILABLE)  # 5 collisions in 2^40 means a broken RNG


class CodeService:
    def __init__(self, audit: AuditWriter) -> None:
        self.audit = audit

    async def issue_default(self, s: AsyncSession, org_id: uuid.UUID) -> ReferralCode | None:
        """Idempotent: a reactivated organisation keeps its existing default code."""
        existing = (
            await s.execute(
                select(ReferralCode).where(
                    ReferralCode.org_id == org_id, ReferralCode.kind == CodeKind.DEFAULT
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        tier = await tiers.tier_of(s, org_id)
        if int(tier.entitlements.get("max_referral_links") or 0) < 1:
            return None  # the tier does not include referrals (REQ-REF-001)
        code = await _insert(s, org_id=org_id, kind=CodeKind.DEFAULT, label="Default link")
        await self.audit.record(
            s,
            AuditEntry(
                "referral.code_issued",
                "create",
                Result.ALLOWED,
                ActorType.SYSTEM,
                org_id=org_id,
                object_type="referral_code",
                object_id=code.id,
                details={"kind": code.kind},
            ),
            RequestMeta(),
        )
        return code

    async def create(
        self,
        s: AsyncSession,
        principal: Principal,
        *,
        kind: str,
        label: str,
        campaign_code: str | None,
        meta: RequestMeta,
    ) -> ReferralCode:
        org_id = principal.ctx.org_id
        count = (
            await s.execute(
                select(func.count()).select_from(ReferralCode).where(ReferralCode.org_id == org_id)
            )
        ).scalar_one()
        await tiers.require(s, org_id, "max_referral_links", int(count) + 1)
        code = await _insert(
            s,
            org_id=org_id,
            kind=kind,
            label=label,
            campaign_code=campaign_code if kind == CodeKind.CAMPAIGN else None,
            owner_user_id=principal.ctx.user_id if kind == CodeKind.USER else None,
            created_by=principal.ctx.user_id,
        )
        await self.audit.record(
            s,
            AuditEntry(
                "referral.code_created",
                "create",
                Result.ALLOWED,
                ActorType.PARTNER_USER,
                actor_id=principal.ctx.user_id,
                org_id=org_id,
                object_type="referral_code",
                object_id=code.id,
                details={"kind": kind, "campaign_code": code.campaign_code},
            ),
            meta,
        )
        return code

    async def get(self, s: AsyncSession, link_id: str) -> ReferralCode:
        cid = decode_id(Prefix.REFERRAL_LINK, link_id)
        code = (
            (await s.execute(select(ReferralCode).where(ReferralCode.id == cid))).scalar_one_or_none()
            if cid
            else None
        )
        if code is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        return code

    def activation_consumer(self) -> Consumer:
        async def handle(event: Event, s: AsyncSession) -> None:
            if event.org_id is not None:
                await self.issue_default(s, event.org_id)

        return Consumer("referrals.issue_default_code", "partner.org.activated", handle)
