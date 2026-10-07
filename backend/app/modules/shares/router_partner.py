"""Partner share retrieval (T-094; design §8.5, §8.6, §13.3).

Every response carries ``Cache-Control: no-store``: neither ciphertext locations nor wrapped
keys may be cached by browsers or proxies. Decryption happens only in the partner's browser.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel

from app.authz.capabilities import Capability
from app.authz.guards import authorize, request_meta, services_of
from app.authz.pdp import Principal
from app.core.errors import DomainError, ErrorCode
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.onboarding.schemas import Strict
from app.modules.shares.service import b64

router = APIRouter(prefix="/partner", tags=["shares"])

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


class ShareEventIn(Strict):
    event: Literal["VIEWED", "DOWNLOADED", "DECRYPT_FAILED"]


class SharedDocument(BaseModel):
    share_id: str
    family_id: str
    object_kind: str
    media_type: str
    created_at: Any
    expires_at: Any
    manifest_sig: str | None


def _share_id(value: str) -> uuid.UUID:
    decoded = decode_id(Prefix.SHARE, value)
    if decoded is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return decoded


@router.get("/shares/{share_id}")
async def get_share(
    share_id: str,
    request: Request,
    response: Response,
    principal: Principal = authorize(Capability.GRANT_USE),
) -> dict[str, Any]:
    svc: Any = services_of(request)
    response.headers.update(NO_STORE)
    async with svc.db.transaction(principal.ctx.rls) as s:
        return dict(await svc.shares.metadata(s, principal.ctx, _share_id(share_id), request_meta(request)))


@router.get("/shares/{share_id}/key")
async def get_share_key(
    share_id: str,
    request: Request,
    response: Response,
    key_id: str = Query(min_length=4, max_length=80),
    principal: Principal = authorize(Capability.GRANT_USE),
) -> dict[str, Any]:
    svc: Any = services_of(request)
    response.headers.update(NO_STORE)
    kid = decode_id(Prefix.KEY, key_id)
    if kid is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    async with svc.db.transaction(principal.ctx.rls) as s:
        return dict(await svc.shares.key(s, principal.ctx, _share_id(share_id), kid, request_meta(request)))


@router.post("/shares/{share_id}/events", status_code=204)
async def report_share_event(
    share_id: str,
    body: ShareEventIn,
    request: Request,
    principal: Principal = authorize(Capability.GRANT_USE),
) -> None:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        await svc.shares.report(s, principal.ctx, _share_id(share_id), body.event, request_meta(request))


@router.get("/documents/shared")
async def shared_documents(
    request: Request, response: Response, principal: Principal = authorize(Capability.GRANT_USE)
) -> dict[str, list[SharedDocument]]:
    svc: Any = services_of(request)
    response.headers.update(NO_STORE)
    async with svc.db.transaction(principal.ctx.rls) as s:
        rows = await svc.shares.shared_with_me(s, principal.ctx)
        return {
            "data": [
                SharedDocument(
                    share_id=encode_id(Prefix.SHARE, env.id),
                    family_id=encode_id(Prefix.FAMILY_LINK, link_id),
                    object_kind=env.object_kind,
                    media_type=env.media_type,
                    created_at=env.created_at,
                    expires_at=grant.expires_at,
                    manifest_sig=b64(env.manifest_sig),
                )
                for env, grant, link_id in rows
            ]
        }
