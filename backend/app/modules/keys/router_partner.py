"""Device key endpoints (T-065, T-067; design §8.3, §13.3). Mounted at /api/v1/partner.

Registration and revocation need a fresh step-up (★). Key attestation by an Owner/Admin needs
``key.attest`` (which itself requires step-up). Everything here handles public keys only.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from app.authz.capabilities import Capability
from app.authz.context import AuthContext
from app.authz.guards import authorize, request_meta, services_of, session
from app.authz.pdp import Principal
from app.core.errors import DomainError, ErrorCode
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.identity.models import Device
from app.modules.keys import crypto_verify as cv
from app.modules.keys import schemas as sc
from app.modules.keys.models import UserKey
from app.modules.keys.service import KeyService
from app.modules.team.models import PartnerUser
from app.ports.email import EmailMessage

router = APIRouter(prefix="/partner", tags=["keys"])


def _svc(request: Request) -> tuple[Any, KeyService]:
    svc: Any = services_of(request)
    return svc, svc.keys


def _id(prefix: str, value: str) -> uuid.UUID:
    decoded = decode_id(prefix, value)
    if decoded is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return decoded


async def _out(s: Any, rows: list[UserKey], current_device: uuid.UUID | None) -> list[sc.KeyOut]:
    labels = {
        d.id: d.label
        for d in (await s.execute(select(Device).where(Device.id.in_([r.device_id for r in rows])))).scalars()
    }
    return [
        sc.KeyOut(
            id=encode_id(Prefix.KEY, r.id),
            device_id=encode_id(Prefix.DEVICE, r.device_id),
            device_label=labels.get(r.device_id),
            suite=r.suite,
            enc_public_key=cv.b64url(r.enc_public_key),
            sig_public_key=cv.b64url(r.sig_public_key),
            fingerprint=r.fingerprint,
            key_version=r.key_version,
            status=r.status,
            endorsement_type=r.endorsement_type,
            endorsed_by_key_id=encode_id(Prefix.KEY, r.endorsed_by_key_id) if r.endorsed_by_key_id else None,
            created_at=r.created_at,
            activated_at=r.activated_at,
            revoked_at=r.revoked_at,
            current_device=r.device_id == current_device,
        )
        for r in rows
    ]


async def _notify(s: Any, keys: KeyService, user_id: uuid.UUID, template: str, fp: str) -> list[EmailMessage]:
    return [
        EmailMessage(address, template, {"fingerprint": fp})
        for address in await keys.notification_recipients(s, user_id)
    ]


@router.post("/keys/challenge")
async def key_challenge(request: Request, ctx: AuthContext = session()) -> sc.ChallengeOut:
    svc, keys = _svc(request)
    async with svc.db.transaction(ctx.rls) as s:
        return await keys.challenge(s, ctx)


@router.get("/keys")
async def list_keys(request: Request, ctx: AuthContext = session()) -> sc.KeyList:
    svc, keys = _svc(request)
    async with svc.db.transaction(ctx.rls) as s:
        rows = await keys.list_for_user(s, ctx.user_id)
        return sc.KeyList(data=await _out(s, rows, ctx.device_id))


@router.post("/keys", status_code=201)
async def register_key(body: sc.KeyRegistration, request: Request, ctx: AuthContext = session()) -> sc.KeyOut:
    svc, keys = _svc(request)
    svc.identity.require_step_up(ctx)
    async with svc.db.transaction(ctx.rls) as s:
        row = await keys.register(s, ctx, body, request_meta(request))
        out = (await _out(s, [row], ctx.device_id))[0]
        mail = await _notify(s, keys, ctx.user_id, "device_key_registered", row.fingerprint)
    for message in mail:
        await svc.email.send(message)
    return out


@router.post("/keys/{key_id}/revoke")
async def revoke_key(
    key_id: str, body: sc.RevokeRequest, request: Request, ctx: AuthContext = session()
) -> sc.KeyOut:
    svc, keys = _svc(request)
    svc.identity.require_step_up(ctx)
    async with svc.db.transaction(ctx.rls) as s:
        row = await keys.revoke(s, ctx, _id(Prefix.KEY, key_id), body.reason, request_meta(request))
        out = (await _out(s, [row], ctx.device_id))[0]
        mail = await _notify(s, keys, ctx.user_id, "device_key_revoked", row.fingerprint)
    for message in mail:
        await svc.email.send(message)
    return out


@router.get("/team/{user_id}/keys")
async def list_member_keys(
    user_id: str, request: Request, principal: Principal = authorize(Capability.USER_READ)
) -> sc.KeyList:
    svc, keys = _svc(request)
    uid = _id(Prefix.USER, user_id)
    async with svc.db.transaction(principal.ctx.rls) as s:
        # Someone outside the organisation is "not found", exactly like an ID that never existed.
        if (await s.execute(select(PartnerUser.id).where(PartnerUser.id == uid))).first() is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        rows = await keys.list_for_user(s, uid)
        return sc.KeyList(data=await _out(s, rows, None))


@router.post("/team/{user_id}/keys/{key_id}/attest")
async def attest_key(
    user_id: str, key_id: str, request: Request, principal: Principal = authorize(Capability.KEY_ATTEST)
) -> sc.KeyOut:
    svc, keys = _svc(request)
    uid = _id(Prefix.USER, user_id)
    async with svc.db.transaction(principal.ctx.rls) as s:
        row = await keys.attest(s, principal.ctx, uid, _id(Prefix.KEY, key_id), request_meta(request))
        out = (await _out(s, [row], None))[0]
        mail = await _notify(s, keys, uid, "device_key_attested", row.fingerprint)
    for message in mail:
        await svc.email.send(message)
    return out


# ---------------------------------------------------------------- pairing (T-067)


@router.post("/keys/pairings", status_code=201)
async def create_pairing(
    body: sc.PairingCreate, request: Request, ctx: AuthContext = session()
) -> sc.PairingCreated:
    svc, keys = _svc(request)
    async with svc.db.transaction(ctx.rls) as s:
        return await keys.create_pairing(s, ctx, body)


@router.get("/keys/pairings/lookup")
async def lookup_pairing(
    request: Request, code: str = Query(min_length=8, max_length=12), ctx: AuthContext = session()
) -> sc.PairingDetails:
    svc, keys = _svc(request)
    await svc.limiter.enforce("key_pairing_lookup", str(ctx.user_id))
    async with svc.db.transaction(ctx.rls) as s:
        row = await keys.lookup_pairing(s, ctx, code)
    return sc.PairingDetails(
        pairing_id=encode_id(Prefix.PAIRING, row.id),
        suite=row.suite,
        enc_public_key=cv.b64url(row.enc_public_key),
        sig_public_key=cv.b64url(row.sig_public_key),
        fingerprint=row.fingerprint,
        expires_at=row.expires_at,
    )


@router.post("/keys/pairings/{pairing_id}/endorse", status_code=204)
async def endorse_pairing(
    pairing_id: str, body: sc.PairingEndorse, request: Request, ctx: AuthContext = session()
) -> None:
    svc, keys = _svc(request)
    svc.identity.require_step_up(ctx)
    async with svc.db.transaction(ctx.rls) as s:
        await keys.endorse_pairing(s, ctx, _id(Prefix.PAIRING, pairing_id), body, request_meta(request))


@router.get("/keys/pairings/{pairing_id}")
async def pairing_status(pairing_id: str, request: Request, ctx: AuthContext = session()) -> sc.PairingStatus:
    svc, keys = _svc(request)
    async with svc.db.transaction(ctx.rls) as s:
        return await keys.pairing_status(s, ctx, _id(Prefix.PAIRING, pairing_id))
