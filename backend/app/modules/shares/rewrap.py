"""Re-wrap queue: deliver existing shares to a recipient's new device (T-096, design §8.8).

When a user's new key becomes ACTIVE and that user holds active shares wrapped to their other
keys, one request per (share, grant, new key) is queued for the family's client:

* ``PENDING`` - the key is cross-signed by one of the user's existing keys. The customer client
  verifies the chain and wraps for the new key without asking again: the recipient *user* is
  unchanged and the chain is anchored in a key the family already trusted.
* ``REQUIRES_REAPPROVAL`` - the key was attested by an organisation admin (no chain). The family
  must re-confirm access for the new device.

Completion is checked exactly like the decision's wrapped keys: same binding, lengths and an
active grant. Revoking the grant or the key rejects pending requests (grants service).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, Result
from app.authz.customer_context import CustomerContext
from app.core import events
from app.core.clock import utcnow
from app.core.consumer import Consumer
from app.core.db import set_org
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.events import Event
from app.core.ids import Prefix, encode_id, uuid7
from app.core.logging import get_logger
from app.modules.grants.evaluate import active_now
from app.modules.grants.models import Grant, GrantEvent
from app.modules.keys.models import Endorsement, KeyStatus, UserKey
from app.modules.shares import bindings
from app.modules.shares.models import RewrapRequest, ShareEnvelope, WrappedKey
from app.ports.core_platform import CorePlatformPort, CoreUnavailable

log = get_logger(__name__)

OPEN = ("PENDING", "REQUIRES_REAPPROVAL")


def _chain(key: UserKey) -> dict[str, Any]:
    return {
        "endorsement_type": key.endorsement_type,
        "endorsed_by_key_id": encode_id(Prefix.KEY, key.endorsed_by_key_id)
        if key.endorsed_by_key_id
        else None,
        "endorsement_sig": bindings.b64encode(key.endorsement_sig) if key.endorsement_sig else None,
    }


class RewrapService:
    def __init__(self, audit: AuditWriter, core: CorePlatformPort) -> None:
        self.audit = audit
        self.core = core

    async def enqueue(self, s: AsyncSession, key_id: uuid.UUID) -> int:
        """Queue deliveries for a newly active key (runs in the key's organisation context)."""
        key = (await s.execute(select(UserKey).where(UserKey.id == key_id))).scalar_one_or_none()
        if key is None or key.status != KeyStatus.ACTIVE:
            return 0
        status = (
            "PENDING"
            if key.endorsement_type == Endorsement.CROSS_SIGN and key.endorsed_by_key_id
            else "REQUIRES_REAPPROVAL"
        )
        rows = (
            await s.execute(
                select(WrappedKey.share_id, WrappedKey.grant_id, Grant.family_id)
                .join(Grant, Grant.id == WrappedKey.grant_id)
                .where(
                    WrappedKey.recipient_user_id == key.user_id,
                    WrappedKey.recipient_key_id != key.id,
                    WrappedKey.status == "ACTIVE",
                    active_now(),
                )
                .distinct()
            )
        ).all()
        created = 0
        families: set[uuid.UUID] = set()
        for share_id, grant_id, family_id in rows:
            rid = (
                await s.execute(
                    insert(RewrapRequest)
                    .values(
                        id=uuid7(),
                        org_id=key.org_id,
                        family_id=family_id,
                        permission_id=grant_id,
                        share_id=share_id,
                        new_key_id=key.id,
                        endorsing_key_id=key.endorsed_by_key_id,
                        chain=_chain(key),
                        status=status,
                        created_at=utcnow(),
                    )
                    .on_conflict_do_nothing()
                    .returning(RewrapRequest.id)
                )
            ).scalar_one_or_none()
            if rid is None:
                continue
            created += 1
            families.add(family_id)
            await events.emit(
                s,
                "partner.rewrap.requested",
                aggregate_type="rewrap_request",
                aggregate_id=rid,
                org_id=key.org_id,
                family_id=family_id,
                data={"rewrap_id": str(rid), "status": status},
            )
        for family_id in families:
            try:
                await self.core.notify_customer(family_id, "partner_rewrap_requested", {"status": status})
            except CoreUnavailable:
                log.warning("rewrap_notify_unavailable")  # the client also polls the queue
        return created

    def consumers(self) -> list[Consumer]:
        async def on_key(event: Event, s: AsyncSession) -> None:
            if event.type == "partner.key.registered" and event.data.get("status") != KeyStatus.ACTIVE:
                return  # pending attestation: queued when it is attested
            await self.enqueue(s, uuid.UUID(str(event.data["key_id"])))

        return [
            Consumer("shares.rewrap_registered", "partner.key.registered", on_key),
            Consumer("shares.rewrap_attested", "partner.key.attested", on_key),
        ]

    # ------------------------------------------------------------ customer side

    async def pending(self, s: AsyncSession) -> list[tuple[RewrapRequest, Grant, UserKey]]:
        return [
            (r, g, k)
            for r, g, k in (
                await s.execute(
                    select(RewrapRequest, Grant, UserKey)
                    .join(Grant, Grant.id == RewrapRequest.permission_id)
                    .join(UserKey, UserKey.id == RewrapRequest.new_key_id)
                    .where(RewrapRequest.status.in_(OPEN))
                    .order_by(RewrapRequest.created_at)
                    .limit(200)
                )
            ).tuples()
        ]

    async def complete(
        self,
        s: AsyncSession,
        ctx: CustomerContext,
        rewrap_id: uuid.UUID,
        *,
        hpke_enc: str,
        wrapped_dek: str,
        hpke_info: str,
    ) -> RewrapRequest:
        req = (
            await s.execute(select(RewrapRequest).where(RewrapRequest.id == rewrap_id).with_for_update())
        ).scalar_one_or_none()
        if req is None or req.family_id != ctx.family_id:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        await set_org(s, req.org_id)
        if req.status not in OPEN:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        grant = (
            await s.execute(select(Grant).where(Grant.id == req.permission_id, active_now()))
        ).scalar_one_or_none()
        key = (await s.execute(select(UserKey).where(UserKey.id == req.new_key_id))).scalar_one_or_none()
        env = (
            await s.execute(select(ShareEnvelope).where(ShareEnvelope.id == req.share_id))
        ).scalar_one_or_none()
        if (
            grant is None
            or key is None
            or key.status != KeyStatus.ACTIVE
            or env is None
            or env.status != "ACTIVE"
        ):
            raise DomainError(ErrorCode.CONFLICT_STATE)
        try:
            enc, dek, info = (bindings.b64decode(x) for x in (hpke_enc, wrapped_dek, hpke_info))
        except ValueError:
            raise _bad("hpke_enc", "The wrapped key is not valid base64.") from None
        expected = bindings.hpke_info(
            crypto_version=key.suite,
            share_id=encode_id(Prefix.SHARE, env.id),
            consent_item_id=encode_id(Prefix.CONSENT_ITEM, grant.consent_item_id),
            recipient_key_id=encode_id(Prefix.KEY, key.id),
        )
        if (
            info != expected
            or len(enc) != bindings.ENC_LENGTHS.get(key.suite)
            or len(dek) != bindings.WRAPPED_DEK_LENGTH
        ):
            raise _bad("hpke_info", "The wrapped key is not bound to this share and key.", "binding")
        now = utcnow()
        s.add(
            WrappedKey(
                org_id=req.org_id,
                family_id=req.family_id,
                share_id=env.id,
                grant_id=grant.id,
                recipient_key_id=key.id,
                recipient_user_id=key.user_id,
                crypto_version=key.suite,
                hpke_enc=enc,
                wrapped_dek=dek,
                hpke_info=info,
                status="ACTIVE",
                expires_at=grant.expires_at,
                created_at=now,
            )
        )
        req.status, req.completed_at = "DONE", now
        s.add(
            GrantEvent(
                org_id=grant.org_id,
                family_id=grant.family_id,
                permission_id=grant.id,
                event="REWRAPPED",
                actor_type=ActorType.CUSTOMER,
                actor_id=ctx.customer_id,
                at=now,
                details={"new_key_id": str(key.id), "share_id": str(env.id)},
            )
        )
        await self.audit.record(
            s,
            AuditEntry(
                "share.rewrapped",
                "rewrap",
                Result.ALLOWED,
                ActorType.CUSTOMER,
                actor_id=ctx.customer_id,
                org_id=req.org_id,
                family_id=req.family_id,
                object_type="share",
                object_id=env.id,
                details={"rewrap_id": str(req.id)},
            ),
            ctx.meta,
        )
        await s.flush()
        return req

    async def reject(self, s: AsyncSession, ctx: CustomerContext, rewrap_id: uuid.UUID) -> RewrapRequest:
        req = (
            await s.execute(select(RewrapRequest).where(RewrapRequest.id == rewrap_id).with_for_update())
        ).scalar_one_or_none()
        if req is None or req.family_id != ctx.family_id:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        await set_org(s, req.org_id)
        if req.status not in OPEN:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        req.status, req.completed_at = "REJECTED", utcnow()
        await self.audit.record(
            s,
            AuditEntry(
                "share.rewrap_rejected",
                "reject",
                Result.ALLOWED,
                ActorType.CUSTOMER,
                actor_id=ctx.customer_id,
                org_id=req.org_id,
                family_id=req.family_id,
                object_type="share",
                object_id=req.share_id,
            ),
            ctx.meta,
        )
        return req


def _bad(field: str, message: str, code: str = "invalid") -> DomainError:
    return DomainError(ErrorCode.VALIDATION_FAILED, [FieldError(field, code, message)])
