"""Partner device key registration, attestation, revocation and pairing (T-065, T-067; REQ-KEY-*).

* ``FIRST_DEVICE`` is accepted only while the user has no ACTIVE key; later devices must be
  cross-signed by an existing active key, or wait for an Owner/Admin to attest them.
* A revoked key stays in the table with its reason (keys are never deleted) and can no longer be
  used to endorse anything or, from M4, to fetch wrapped keys.
* Cross-signing is mediated by a short-lived pairing code. The server relays *public* keys and the
  endorsement signature between the user's two devices and verifies the signature itself.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.authz.context import AuthContext
from app.authz.roles import BuiltinRole, builtin_role_id
from app.core import events
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.keys import crypto_verify as cv
from app.modules.keys import schemas as sc
from app.modules.keys.models import Endorsement, KeyChallenge, KeyPairing, KeyStatus, UserKey
from app.modules.team.models import PartnerUser, UserRole, UserStatus

CHALLENGE_TTL = timedelta(minutes=5)
PAIRING_TTL = timedelta(minutes=10)
MAX_PAIRING_ATTEMPTS = 5
_CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford: no I, L, O, U


def _hash(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


def _bad(field: str, message: str) -> DomainError:
    return DomainError(ErrorCode.VALIDATION_FAILED, [FieldError(field, "invalid", message)])


def _entry(
    ctx: AuthContext, event: str, action: str, key_id: uuid.UUID | None, **details: object
) -> AuditEntry:
    return AuditEntry(
        event,
        action,
        Result.ALLOWED,
        ActorType.PARTNER_USER,
        actor_id=ctx.user_id,
        org_id=ctx.org_id,
        object_type="device_key",
        object_id=key_id,
        session_id=ctx.session_id,
        device_id=ctx.device_id,
        details=dict(details),
    )


def normalise_code(code: str) -> str:
    return (
        "".join(ch for ch in code.upper() if ch.isalnum())
        .replace("O", "0")
        .replace("I", "1")
        .replace("L", "1")
    )


class KeyService:
    def __init__(self, audit: AuditWriter) -> None:
        self.audit = audit

    # ---------------------------------------------------------------- challenge

    async def challenge(self, s: AsyncSession, ctx: AuthContext) -> sc.ChallengeOut:
        value = cv.b64url(secrets.token_bytes(32))
        now = utcnow()
        row = KeyChallenge(
            org_id=ctx.org_id,
            user_id=ctx.user_id,
            session_id=ctx.session_id,
            challenge_hash=_hash(value),
            created_at=now,
            expires_at=now + CHALLENGE_TTL,
        )
        s.add(row)
        await s.flush()
        return sc.ChallengeOut(
            challenge_id=encode_id(Prefix.KEY_CHALLENGE, row.id),
            challenge=value,
            expires_in=int(CHALLENGE_TTL.total_seconds()),
        )

    async def _consume_challenge(
        self, s: AsyncSession, ctx: AuthContext, challenge_id: str, value: str
    ) -> None:
        cid = decode_id(Prefix.KEY_CHALLENGE, challenge_id)
        row = (
            (
                await s.execute(select(KeyChallenge).where(KeyChallenge.id == cid).with_for_update())
            ).scalar_one_or_none()
            if cid
            else None
        )
        now = utcnow()
        if (
            row is None
            or row.user_id != ctx.user_id
            or row.session_id != ctx.session_id
            or row.consumed_at is not None
            or row.expires_at <= now
            or not secrets.compare_digest(row.challenge_hash, _hash(value))
        ):
            raise _bad("challenge", "The registration challenge is invalid or has expired. Start again.")
        row.consumed_at = now

    # ---------------------------------------------------------------- registration

    async def register(
        self, s: AsyncSession, ctx: AuthContext, body: sc.KeyRegistration, meta: RequestMeta
    ) -> UserKey:
        if ctx.device_id is None or decode_id(Prefix.DEVICE, body.device_id) != ctx.device_id:
            raise _bad("device_id", "Keys can only be registered from the device that is signed in.")
        suite = cv.suite_of(body.suite)
        try:
            enc = cv.b64url_decode(body.enc_public_key, field="enc_public_key")
            sig = cv.b64url_decode(body.sig_public_key, field="sig_public_key")
            pop = cv.b64url_decode(body.pop_signature, field="pop_signature")
            cv.check_public_keys(suite, enc, sig)
        except cv.KeyMaterialError as exc:
            raise _bad("enc_public_key", str(exc)) from None
        await self._consume_challenge(s, ctx, body.challenge_id, body.challenge)
        statement = cv.registration_statement(
            challenge=body.challenge,
            user_id=encode_id(Prefix.USER, ctx.user_id),
            device_id=body.device_id,
            suite=body.suite,
            enc_public_key=body.enc_public_key,
            sig_public_key=body.sig_public_key,
        )
        if not cv.verify(suite, sig, statement, pop):
            raise _bad("pop_signature", "Proof of possession failed.")
        fp = cv.fingerprint(suite, enc, sig)

        user = (
            await s.execute(select(PartnerUser).where(PartnerUser.id == ctx.user_id).with_for_update())
        ).scalar_one()
        live_keys = (
            (
                await s.execute(
                    select(UserKey).where(UserKey.user_id == user.id, UserKey.status != KeyStatus.REVOKED)
                )
            )
            .scalars()
            .all()
        )
        if any(k.device_id == ctx.device_id for k in live_keys):
            raise DomainError(ErrorCode.CONFLICT_STATE)  # revoke this device's key before replacing it
        endorsement = body.endorsement
        endorser: UserKey | None = None
        endorsement_sig: bytes | None = None
        if endorsement.type == Endorsement.FIRST_DEVICE:
            if any(k.status == KeyStatus.ACTIVE for k in live_keys):
                raise _bad(
                    "endorsement.type", "You already have a device key. Approve this device from it instead."
                )
            status = KeyStatus.ACTIVE
        elif endorsement.type == Endorsement.CROSS_SIGN:
            endorser, endorsement_sig = await self._verify_endorsement(
                s,
                user_id=user.id,
                by_key_id=endorsement.by_key_id,
                signature_b64=endorsement.signature,
                suite=suite,
                body=body,
                fp=fp,
            )
            status = KeyStatus.ACTIVE
        else:
            status = KeyStatus.PENDING_ATTESTATION
        version = (
            await s.execute(select(func.count()).select_from(UserKey).where(UserKey.user_id == user.id))
        ).scalar_one() + 1
        now = utcnow()
        row = UserKey(
            org_id=ctx.org_id,
            user_id=user.id,
            device_id=ctx.device_id,
            suite=suite.id,
            enc_public_key=enc,
            sig_public_key=sig,
            fingerprint=fp,
            key_version=version,
            status=status,
            endorsement_type=endorsement.type,
            endorsed_by_key_id=endorser.id if endorser else None,
            endorsement_sig=endorsement_sig,
            created_at=now,
            activated_at=now if status == KeyStatus.ACTIVE else None,
        )
        s.add(row)
        try:
            await s.flush()
        except IntegrityError:
            raise DomainError(ErrorCode.DUPLICATE_RESOURCE) from None
        await self.audit.record(
            s,
            _entry(ctx, "key.registered", "register", row.id, endorsement=endorsement.type, status=status),
            meta,
        )
        await events.emit(
            s,
            "partner.key.registered",
            aggregate_type="device_key",
            aggregate_id=row.id,
            org_id=ctx.org_id,
            data={
                "key_id": str(row.id),
                "user_id": str(user.id),
                "endorsement_type": endorsement.type,
                "status": status,
            },
        )
        return row

    async def _verify_endorsement(
        self,
        s: AsyncSession,
        *,
        user_id: uuid.UUID,
        by_key_id: str | None,
        signature_b64: str | None,
        suite: cv.Suite,
        body: sc.KeyRegistration | sc.PairingCreate,
        fp: str,
    ) -> tuple[UserKey, bytes]:
        kid = decode_id(Prefix.KEY, by_key_id or "")
        endorser = (
            (await s.execute(select(UserKey).where(UserKey.id == kid))).scalar_one_or_none() if kid else None
        )
        if endorser is None or endorser.user_id != user_id or endorser.status != KeyStatus.ACTIVE:
            raise _bad("endorsement.by_key_id", "The approving device key is not active.")
        try:
            signature = cv.b64url_decode(signature_b64 or "", field="endorsement.signature")
        except cv.KeyMaterialError as exc:
            raise _bad("endorsement.signature", str(exc)) from None
        statement = cv.endorsement_statement(
            user_id=encode_id(Prefix.USER, user_id),
            suite=suite.id,
            enc_public_key=body.enc_public_key,
            sig_public_key=body.sig_public_key,
            fingerprint_text=fp,
        )
        if not cv.verify(cv.suite_of(endorser.suite), endorser.sig_public_key, statement, signature):
            raise _bad("endorsement.signature", "The approval signature is not valid.")
        return endorser, signature

    # ---------------------------------------------------------------- list, revoke, attest

    async def list_for_user(self, s: AsyncSession, user_id: uuid.UUID) -> list[UserKey]:
        return list(
            (
                await s.execute(
                    select(UserKey).where(UserKey.user_id == user_id).order_by(UserKey.created_at.desc())
                )
            ).scalars()
        )

    async def revoke(
        self, s: AsyncSession, ctx: AuthContext, key_id: uuid.UUID, reason: str, meta: RequestMeta
    ) -> UserKey:
        row = (
            await s.execute(select(UserKey).where(UserKey.id == key_id).with_for_update())
        ).scalar_one_or_none()
        if row is None or row.user_id != ctx.user_id:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        if row.status == KeyStatus.REVOKED:
            return row
        row.status, row.revoked_at, row.revoked_reason, row.revoked_by = (
            KeyStatus.REVOKED,
            utcnow(),
            reason,
            ctx.user_id,
        )
        await self.audit.record(s, _entry(ctx, "key.revoked", "revoke", row.id, reason=reason), meta)
        await events.emit(
            s,
            "partner.key.revoked",
            aggregate_type="device_key",
            aggregate_id=row.id,
            org_id=ctx.org_id,
            data={"key_id": str(row.id), "user_id": str(row.user_id), "reason": reason},
        )
        return row

    async def attest(
        self, s: AsyncSession, ctx: AuthContext, user_id: uuid.UUID, key_id: uuid.UUID, meta: RequestMeta
    ) -> UserKey:
        if user_id == ctx.user_id:
            raise DomainError(ErrorCode.AUTHZ_FORBIDDEN)  # nobody approves their own new device
        row = (
            await s.execute(select(UserKey).where(UserKey.id == key_id).with_for_update())
        ).scalar_one_or_none()
        if row is None or row.user_id != user_id:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        if row.status != KeyStatus.PENDING_ATTESTATION:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        owner = (await s.execute(select(PartnerUser.status).where(PartnerUser.id == user_id))).scalar_one()
        if owner != UserStatus.ACTIVE:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        row.status, row.activated_at, row.attested_by_user_id = KeyStatus.ACTIVE, utcnow(), ctx.user_id
        await self.audit.record(s, _entry(ctx, "key.attested", "attest", row.id, user_id=str(user_id)), meta)
        await events.emit(
            s,
            "partner.key.attested",
            aggregate_type="device_key",
            aggregate_id=row.id,
            org_id=ctx.org_id,
            data={"key_id": str(row.id), "user_id": str(user_id), "attested_by": str(ctx.user_id)},
        )
        return row

    async def notification_recipients(self, s: AsyncSession, user_id: uuid.UUID) -> list[str]:
        """The key holder plus every active Owner (security notification, REQ-KEY-006)."""
        owners = (
            await s.execute(
                select(PartnerUser.email)
                .join(UserRole, UserRole.user_id == PartnerUser.id)
                .where(
                    UserRole.role_id == builtin_role_id(BuiltinRole.PARTNER_OWNER),
                    UserRole.revoked_at.is_(None),
                    PartnerUser.status == UserStatus.ACTIVE,
                )
            )
        ).scalars()
        holder = (await s.execute(select(PartnerUser.email).where(PartnerUser.id == user_id))).scalar_one()
        return sorted({holder, *owners})

    # ---------------------------------------------------------------- pairing (cross-sign handshake)

    async def create_pairing(
        self, s: AsyncSession, ctx: AuthContext, body: sc.PairingCreate
    ) -> sc.PairingCreated:
        suite = cv.suite_of(body.suite)
        try:
            enc = cv.b64url_decode(body.enc_public_key, field="enc_public_key")
            sig = cv.b64url_decode(body.sig_public_key, field="sig_public_key")
            cv.check_public_keys(suite, enc, sig)
        except cv.KeyMaterialError as exc:
            raise _bad("enc_public_key", str(exc)) from None
        code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
        now = utcnow()
        row = KeyPairing(
            org_id=ctx.org_id,
            user_id=ctx.user_id,
            code_hash=_hash(code),
            suite=suite.id,
            enc_public_key=enc,
            sig_public_key=sig,
            fingerprint=cv.fingerprint(suite, enc, sig),
            created_at=now,
            expires_at=now + PAIRING_TTL,
        )
        s.add(row)
        await s.flush()
        return sc.PairingCreated(
            pairing_id=encode_id(Prefix.PAIRING, row.id),
            code=f"{code[:4]}-{code[4:]}",
            fingerprint=row.fingerprint,
            expires_in=int(PAIRING_TTL.total_seconds()),
        )

    async def lookup_pairing(self, s: AsyncSession, ctx: AuthContext, code: str) -> KeyPairing:
        row = (
            await s.execute(
                select(KeyPairing).where(
                    KeyPairing.user_id == ctx.user_id, KeyPairing.code_hash == _hash(normalise_code(code))
                )
            )
        ).scalar_one_or_none()
        if row is None or row.expires_at <= utcnow():
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        return row

    async def endorse_pairing(
        self,
        s: AsyncSession,
        ctx: AuthContext,
        pairing_id: uuid.UUID,
        body: sc.PairingEndorse,
        meta: RequestMeta,
    ) -> None:
        row = (
            await s.execute(select(KeyPairing).where(KeyPairing.id == pairing_id).with_for_update())
        ).scalar_one_or_none()
        if row is None or row.user_id != ctx.user_id or row.expires_at <= utcnow():
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        if row.endorsed_by_key_id is not None:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        row.attempts += 1
        if row.attempts > MAX_PAIRING_ATTEMPTS:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        candidate = sc.PairingCreate(
            suite=row.suite,
            enc_public_key=cv.b64url(row.enc_public_key),
            sig_public_key=cv.b64url(row.sig_public_key),
        )
        endorser, signature = await self._verify_endorsement(
            s,
            user_id=ctx.user_id,
            by_key_id=body.by_key_id,
            signature_b64=body.signature,
            suite=cv.suite_of(row.suite),
            body=candidate,
            fp=row.fingerprint,
        )
        row.endorsed_by_key_id, row.endorsement_sig = endorser.id, signature
        await self.audit.record(s, _entry(ctx, "key.pairing_endorsed", "endorse", endorser.id), meta)

    async def pairing_status(
        self, s: AsyncSession, ctx: AuthContext, pairing_id: uuid.UUID
    ) -> sc.PairingStatus:
        row = (await s.execute(select(KeyPairing).where(KeyPairing.id == pairing_id))).scalar_one_or_none()
        if row is None or row.user_id != ctx.user_id:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        if row.endorsed_by_key_id and row.endorsement_sig:
            return sc.PairingStatus(
                status="ENDORSED",
                by_key_id=encode_id(Prefix.KEY, row.endorsed_by_key_id),
                signature=cv.b64url(row.endorsement_sig),
            )
        return sc.PairingStatus(status="EXPIRED" if row.expires_at <= utcnow() else "WAITING")
