"""Share retrieval and key release for partners (T-094; REQ-ZK-005/006/009/011, design §8.5, §8.6).

* Metadata (manifest, signature, ciphertext location) is returned only to a user holding an
  active VIEW or DOWNLOAD grant on that share. Everyone else gets 404; the recipient of a grant
  that has expired or been revoked gets 403 with the reason (REQ-AUTHZ-002).
* The wrapped data key is released only if: the key is ACTIVE, belongs to the caller and to the
  device of this session; the wrapped key for (share, key) is ACTIVE; every VIEW grant the share
  was approved under for this user is active; and the structural bindings hold. A binding
  mismatch returns 404 and is audited as ``share.integrity_failure`` (alerting).
* Both audits commit before the response: the route returns after the transaction commits, so
  material is never released unaudited.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.authz.context import AuthContext
from app.core import telemetry
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode
from app.core.ids import Prefix, encode_id
from app.core.logging import get_logger
from app.core.storage import DOWNLOAD_TTL_S, BucketClass, ObjectStore
from app.modules.consents.models import ConsentRequest
from app.modules.grants.evaluate import active_now, status_now
from app.modules.grants.models import Grant
from app.modules.keys.models import KeyStatus, UserKey
from app.modules.shares import bindings
from app.modules.shares.models import ShareEnvelope, ShareGrant, WrappedKey

log = get_logger(__name__)


def b64(data: bytes | None) -> str | None:
    return bindings.b64encode(data) if data is not None else None


@dataclass(frozen=True)
class Access:
    envelope: ShareEnvelope
    grants: list[Grant]  # this user's grants listed for the share

    @property
    def view_grants(self) -> list[Grant]:
        return [g for g in self.grants if g.permission_type == "VIEW"]

    def active(self, ptype: str) -> list[Grant]:
        now = utcnow()
        return [g for g in self.grants if g.permission_type == ptype and status_now(g, now) == "ACTIVE"]


class ShareService:
    def __init__(self, audit: AuditWriter, store: ObjectStore) -> None:
        self.audit = audit
        self.store = store

    def _entry(self, ctx: AuthContext, event: str, env: ShareEnvelope, result: str, **kw: Any) -> AuditEntry:
        return AuditEntry(
            event,
            event.split(".", 1)[1],
            result,
            ActorType.PARTNER_USER,
            actor_id=ctx.user_id,
            org_id=ctx.org_id,
            family_id=env.family_id,
            object_type="share",
            object_id=env.id,
            session_id=ctx.session_id,
            device_id=ctx.device_id,
            **kw,
        )

    async def access(self, s: AsyncSession, ctx: AuthContext, share_id: uuid.UUID) -> Access:
        """The caller's grants on this share; 404 when there are none (never reveal the share)."""
        env = (
            await s.execute(
                select(ShareEnvelope).where(ShareEnvelope.id == share_id, ShareEnvelope.status == "ACTIVE")
            )
        ).scalar_one_or_none()
        if env is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        grants = list(
            (
                await s.execute(
                    select(Grant)
                    .join(ShareGrant, ShareGrant.permission_id == Grant.id)
                    .where(ShareGrant.share_id == env.id, Grant.recipient_user_id == ctx.user_id)
                )
            ).scalars()
        )
        if not grants:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        return Access(env, grants)

    @staticmethod
    def _refuse(access: Access) -> None:
        """403 with the reason, for the grant's own recipient only (REQ-AUTHZ-002)."""
        now = utcnow()
        statuses = {status_now(g, now) for g in access.view_grants}
        if not access.view_grants or statuses == {"REVOKED"}:
            raise DomainError(ErrorCode.PERMISSION_REVOKED)
        if "ACTIVE" not in statuses or statuses != {"ACTIVE"}:
            if "SCHEDULED" in statuses:
                raise DomainError(ErrorCode.PERMISSION_NOT_STARTED)
            if "REVOKED" in statuses:
                raise DomainError(ErrorCode.PERMISSION_REVOKED)
            raise DomainError(ErrorCode.PERMISSION_EXPIRED)

    async def metadata(
        self, s: AsyncSession, ctx: AuthContext, share_id: uuid.UUID, meta: RequestMeta
    ) -> dict[str, Any]:
        access = await self.access(s, ctx, share_id)
        self._refuse(access)
        env = access.envelope
        used = access.view_grants[0]  # every use names a grant and its purpose (REQ-PRIV-001)
        await self.audit.record(
            s,
            self._entry(
                ctx, "share.metadata_read", env, Result.ALLOWED,
                permission_id=used.id, purpose_code=used.purpose_code,
            ),
            meta,
        )  # fmt: skip
        download = bool(access.active("DOWNLOAD"))
        expires = min(g.expires_at for g in access.view_grants)
        url = (
            None
            if env.storage == "INLINE"
            else self.store.presign_download(BucketClass.SHARES, env.storage_key or "")
        )
        link_id = (
            await s.execute(
                select(ConsentRequest.family_link_id).where(ConsentRequest.id == env.consent_request_id)
            )
        ).scalar_one()
        return {
            "share_id": encode_id(Prefix.SHARE, env.id),
            "family_id": encode_id(Prefix.FAMILY_LINK, link_id),
            "object_kind": env.object_kind,
            "media_type": env.media_type,
            "crypto_version": env.crypto_version,
            "manifest": env.manifest,
            "manifest_sig": b64(env.manifest_sig),
            "content": {
                "nonce": b64(env.nonce),
                "tag": b64(env.auth_tag),
                "length": env.content_length,
                "sha256": env.content_sha256.hex() if env.content_sha256 else None,
                "storage": env.storage,
            },
            "ciphertext_url": url,
            "ciphertext_url_expires_in": DOWNLOAD_TTL_S if url else None,
            "inline_ciphertext": b64(env.inline_ciphertext),
            "download_allowed": download,
            "expires_at": expires,
        }

    async def key(
        self, s: AsyncSession, ctx: AuthContext, share_id: uuid.UUID, key_id: uuid.UUID, meta: RequestMeta
    ) -> dict[str, Any]:
        access = await self.access(s, ctx, share_id)
        self._refuse(access)
        env = access.envelope
        # Authoritative re-check against the database clock right before release (REQ-GRANT-004).
        view_ids = [g.id for g in access.view_grants]
        live = (
            await s.execute(
                select(func.count()).select_from(Grant).where(Grant.id.in_(view_ids), active_now())
            )
        ).scalar_one()
        if live != len(view_ids):
            raise DomainError(ErrorCode.PERMISSION_EXPIRED)
        key = (await s.execute(select(UserKey).where(UserKey.id == key_id))).scalar_one_or_none()
        if key is None or key.user_id != ctx.user_id:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        if key.status == KeyStatus.REVOKED:
            raise DomainError(ErrorCode.KEY_REVOKED)
        if key.status != KeyStatus.ACTIVE:
            raise DomainError(ErrorCode.KEY_PENDING_ATTESTATION)
        if ctx.device_id is None or key.device_id != ctx.device_id:
            raise DomainError(ErrorCode.KEY_NOT_AUTHORISED)  # a key works only on its own device
        wrapped = (
            await s.execute(
                select(WrappedKey).where(WrappedKey.share_id == env.id, WrappedKey.recipient_key_id == key.id)
            )
        ).scalar_one_or_none()
        if wrapped is None:
            # The caller holds live grants and an active key on this device: the family's client
            # has not delivered to this device yet (re-wrap queue, design §8.8).
            raise DomainError(ErrorCode.KEY_NOT_AUTHORISED)
        if wrapped.status != "ACTIVE":
            raise DomainError(
                ErrorCode.PERMISSION_REVOKED if wrapped.status == "REVOKED" else ErrorCode.PERMISSION_EXPIRED
            )
        grant_ids = {g.id for g in access.grants}
        bound = (
            wrapped.share_id == env.id
            and wrapped.recipient_key_id == key.id
            and wrapped.recipient_user_id == ctx.user_id
            and wrapped.grant_id in grant_ids
            and wrapped.crypto_version == key.suite
            and all(g.family_id == env.family_id for g in access.grants)
        )
        if not bound:
            await self.audit.record_denial(
                self._entry(
                    ctx, "share.integrity_failure", env, Result.DENIED, reason_code="BINDING_MISMATCH"
                ),
                meta,
            )
            log.error("share_integrity_failure", share_id=str(env.id))
            telemetry.instruments.share_integrity_failures.add(1)
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        used = next(g for g in access.grants if g.id == wrapped.grant_id)
        telemetry.instruments.share_key_released.add(1)
        await self.audit.record(
            s,
            self._entry(
                ctx, "share.key_released", env, Result.ALLOWED,
                permission_id=used.id, purpose_code=used.purpose_code,
            ),
            meta,
        )  # fmt: skip
        return {
            "share_id": encode_id(Prefix.SHARE, env.id),
            "key_id": encode_id(Prefix.KEY, key.id),
            "suite": wrapped.crypto_version,
            "hpke_enc": b64(wrapped.hpke_enc),
            "wrapped_dek": b64(wrapped.wrapped_dek),
            "hpke_info": b64(wrapped.hpke_info),
            "aad": encode_id(Prefix.SHARE, env.id),
        }

    async def report(
        self, s: AsyncSession, ctx: AuthContext, share_id: uuid.UUID, event: str, meta: RequestMeta
    ) -> None:
        access = await self.access(s, ctx, share_id)
        self._refuse(access)
        if event == "DOWNLOADED" and not access.active("DOWNLOAD"):
            raise DomainError(ErrorCode.AUTHZ_FORBIDDEN)
        await self.audit.record(
            s,
            self._entry(
                ctx, f"share.{event.lower()}", access.envelope, Result.ALLOWED, reason_code="CLIENT_REPORTED"
            ),
            meta,
        )

    async def shared_with_me(
        self, s: AsyncSession, ctx: AuthContext
    ) -> list[tuple[ShareEnvelope, Grant, uuid.UUID]]:
        """Shares where the caller holds an active VIEW grant (Documents > Shared), with the link ID."""
        rows = (
            await s.execute(
                select(ShareEnvelope, Grant, ConsentRequest.family_link_id)
                .join(ShareGrant, ShareGrant.share_id == ShareEnvelope.id)
                .join(Grant, Grant.id == ShareGrant.permission_id)
                .join(ConsentRequest, ConsentRequest.id == ShareEnvelope.consent_request_id)
                .where(
                    ShareEnvelope.status == "ACTIVE",
                    Grant.recipient_user_id == ctx.user_id,
                    Grant.permission_type == "VIEW",
                    active_now(),
                )
                .order_by(ShareEnvelope.created_at.desc())
                .limit(500)
            )
        ).tuples()
        seen: dict[uuid.UUID, tuple[ShareEnvelope, Grant, uuid.UUID]] = {}
        for env, grant, link_id in rows:
            seen.setdefault(env.id, (env, grant, link_id))
        return list(seen.values())
