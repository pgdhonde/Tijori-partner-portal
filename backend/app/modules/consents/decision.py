"""Share preparation and the family's consent decision (T-091; REQ-CONS-004–007, REQ-GRANT-001/006/012,
REQ-ZK-001/003/004, REQ-DREQ-002/004; design §8.5, §8.6, §9.2).

The decision commits in **one transaction**: grants and their history, share envelopes,
share-grant links, wrapped keys, item decisions, the request status, audit and outbox. Any
failed check rejects the whole decision and nothing is written.

What the server checks (it cannot check cryptography, which the partner client verifies):

* the caller is a family approver who signed in recently (route guard);
* approved items are a subset of those requested, and narrowed only within each item's scope;
* the approved expiry is not later than the requested one (shorten only, REQ-CONS-006);
* every share was prepared for this request, its ciphertext exists at the declared length, and
  its manifest names this share and this request;
* every wrapped key targets an ACTIVE key of an approved recipient, its HPKE ``info`` is exactly
  the canonical binding for (crypto version, share, consent item, key), and *every* active key of
  every recipient got one (REQ-ZK-003);
* the server never receives a data key or plaintext: only ciphertext and wrapped keys.

Identifiers inside manifests and bindings are the external ones the customer client sees; the
family is identified by its link ID with this organisation (``lnk_…``), never the core family ID.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, Result
from app.authz.customer_context import CustomerContext
from app.core import events
from app.core.clock import utcnow
from app.core.db import set_org
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.ids import Prefix, decode_id, encode_id, uuid7
from app.core.storage import BucketClass, ObjectStore, new_key
from app.modules.consents import schemas as sc
from app.modules.consents.models import ConsentItem, ConsentRequest, ConsentStatus
from app.modules.consents.service import items_of, recipients_of
from app.modules.grants.models import Grant, GrantEvent, GrantStatus
from app.modules.keys.crypto_verify import SUITES, jcs
from app.modules.keys.models import KeyStatus, UserKey
from app.modules.shares import bindings
from app.modules.shares.models import INLINE_MAX_BYTES, ShareEnvelope, ShareGrant, WrappedKey
from app.ports.core_platform import CategorySchema

GCM_TAG = 16


def _bad(field: str, message: str, code: str = "invalid") -> DomainError:
    return DomainError(ErrorCode.VALIDATION_FAILED, [FieldError(field, code, message)])


def _decode(prefix: str, value: str, field: str) -> uuid.UUID:
    decoded = decode_id(prefix, value)
    if decoded is None:
        raise _bad(field, "Unknown identifier.", "unknown")
    return decoded


async def _locked_request(s: AsyncSession, ctx: CustomerContext, consent_id: uuid.UUID) -> ConsentRequest:
    request = (
        await s.execute(select(ConsentRequest).where(ConsentRequest.id == consent_id).with_for_update())
    ).scalar_one_or_none()
    if request is None or request.family_id != ctx.family_id:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    await set_org(s, request.org_id)  # audit, outbox and grants belong to that organisation
    if request.status != ConsentStatus.PENDING or request.expires_at <= utcnow():
        raise DomainError(ErrorCode.CONFLICT_STATE)
    return request


# ================================================================ prepare (customer)


async def prepare(
    s: AsyncSession, ctx: CustomerContext, store: ObjectStore, body: sc.PrepareRequest, schema_version: str
) -> sc.PrepareResponse:
    request = await _locked_request(
        s, ctx, _decode(Prefix.CONSENT, body.consent_request_id, "consent_request_id")
    )
    out = []
    now = utcnow()
    for i, obj in enumerate(body.objects):
        inline = obj.inline
        if inline and obj.ciphertext_length > INLINE_MAX_BYTES + GCM_TAG:
            raise _bad(f"objects.{i}.inline", "Objects over 64 KiB are uploaded to storage, not inline.")
        share_id = uuid7()
        key = None if inline else new_key(BucketClass.SHARES, request.org_id)
        s.add(
            ShareEnvelope(
                id=share_id,
                org_id=request.org_id,
                family_id=request.family_id,
                consent_request_id=request.id,
                object_kind=obj.object_kind,
                object_ref=obj.object_ref,
                media_type=obj.media_type,
                crypto_version="TJ-SHARE-v1",
                schema_version=schema_version,
                content_length=obj.ciphertext_length,
                storage="INLINE" if inline else "S3",
                storage_key=key,
                status="PREPARED",
                created_at=now,
            )
        )
        upload = (
            None
            if key is None
            else store.presign_upload(
                BucketClass.SHARES, key, size=obj.ciphertext_length, content_type="application/octet-stream"
            )
        )
        out.append(
            sc.PreparedShare(
                share_id=encode_id(Prefix.SHARE, share_id),
                storage="INLINE" if inline else "S3",
                upload_url=upload.url if upload else None,
                upload_fields=upload.fields if upload else None,
                expires_in=upload.expires_in if upload else None,
            )
        )
    await s.flush()
    return sc.PrepareResponse(schema_version=schema_version, shares=out)


# ================================================================ decision (customer)


@dataclass
class _Approved:
    item: ConsentItem
    scopes: list[dict[str, Any]]


def _narrow(
    i: int, item: ConsentItem, subset: sc.ApprovedSubset | None, schema: CategorySchema
) -> list[dict[str, Any]]:
    """Scopes to grant for one approved item: the item itself, or a narrower subset of it."""
    base = {
        "scope_level": item.scope_level,
        "category_code": item.category_code,
        "asset_ref": item.asset_ref,
        "section_code": item.section_code,
        "attribute_code": item.attribute_code,
        "document_ref": item.document_ref,
    }
    if subset is None or (not subset.attribute_codes and not subset.document_refs):
        return [base]
    scopes: list[dict[str, Any]] = []
    if subset.attribute_codes:
        if item.scope_level not in ("CATEGORY", "ASSET", "SECTION"):
            raise _bad(
                f"items.{i}.approved_subset", "Only a category, asset or section can be narrowed to details."
            )
        for code in dict.fromkeys(subset.attribute_codes):
            if not schema.field_exists(item.category_code or "", code):
                raise _bad(
                    f"items.{i}.approved_subset.attribute_codes",
                    "A detail is outside the requested category.",
                )
            scopes.append(
                {
                    **base,
                    "scope_level": "ATTRIBUTE",
                    "attribute_code": code,
                    "section_code": item.section_code or code.split(".")[0],
                }
            )
    if subset.document_refs:
        if item.scope_level not in ("CATEGORY", "ASSET"):
            raise _bad(f"items.{i}.approved_subset", "Only a category or asset can be narrowed to documents.")
        scopes.extend(
            {**base, "scope_level": "DOCUMENT", "document_ref": ref}
            for ref in dict.fromkeys(subset.document_refs)
        )
    return scopes


class DecisionService:
    def __init__(self, audit: AuditWriter, store: ObjectStore) -> None:
        self.audit = audit
        self.store = store

    async def decide(  # noqa: PLR0912, PLR0915 - one linear validation pass; split would hide the rules
        self,
        s: AsyncSession,
        ctx: CustomerContext,
        consent_id: uuid.UUID,
        body: sc.DecisionRequest,
        schema: CategorySchema,
    ) -> ConsentRequest:
        request = await _locked_request(s, ctx, consent_id)
        items = await items_of(s, request.id)
        recipients = set(await recipients_of(s, request.id))
        by_id = {i.id: i for i in items}
        now = utcnow()

        if body.decision == "DENY":
            for item in items:
                item.decision = "DENIED"
            request.status = ConsentStatus.DENIED
            await self._finish(s, ctx, request, body, grants=[])
            return request

        # ---------------------------------------------------------- items (subset of requested)
        decisions: dict[uuid.UUID, sc.ItemDecision] = {}
        for i, d in enumerate(body.items):
            item_id = _decode(Prefix.CONSENT_ITEM, d.item_id, f"items.{i}.item_id")
            if item_id not in by_id or item_id in decisions:
                raise _bad(f"items.{i}.item_id", "Each requested item must be decided once.", "unknown")
            decisions[item_id] = d
        if set(decisions) != set(by_id):
            raise _bad("items", "Decide every requested item.", "incomplete")
        approved: dict[uuid.UUID, _Approved] = {}
        for i, (item_id, d) in enumerate(decisions.items()):
            item = by_id[item_id]
            item.decision = d.decision
            if d.decision == "APPROVED":
                item.approved_subset = (
                    d.approved_subset.model_dump(exclude_none=True) if d.approved_subset else None
                )
                approved[item_id] = _Approved(item, _narrow(i, item, d.approved_subset, schema))
        if not approved:
            raise _bad("decision", "Approve at least one item, or decline the request.", "nothing_approved")

        # ---------------------------------------------------------- duration (shorten only)
        start = (
            request.requested_start_at
            if request.requested_start_at and request.requested_start_at > now
            else now
        )
        expires = body.approved_expires_at or request.requested_expires_at
        if expires > request.requested_expires_at:
            raise _bad("approved_expires_at", "Access can be shortened, never lengthened.", "lengthened")
        if expires <= max(now, start):
            raise _bad("approved_expires_at", "Choose an end time in the future.")

        # ---------------------------------------------------------- grants
        approval_ref = f"consent:{request.id}:{now.isoformat()}"
        grants: list[Grant] = []
        grants_by: dict[tuple[uuid.UUID, uuid.UUID], list[Grant]] = {}  # (item, recipient) -> grants
        for item_id, a in approved.items():
            for scope in a.scopes:
                for user_id in sorted(recipients):
                    for ptype in a.item.permission_types:
                        g = Grant(
                            id=uuid7(),
                            org_id=request.org_id,
                            family_id=request.family_id,
                            recipient_user_id=user_id,
                            consent_request_id=request.id,
                            consent_item_id=item_id,
                            permission_type=ptype,
                            purpose_code=request.purpose_code,
                            duration_type=request.duration_type,
                            start_at=start,
                            expires_at=expires,
                            status=GrantStatus.SCHEDULED if start > now else GrantStatus.ACTIVE,
                            approval_ref=approval_ref,
                            **scope,
                        )
                        grants.append(g)
                        grants_by.setdefault((item_id, user_id), []).append(g)
        s.add_all(grants)
        await s.flush()

        # ---------------------------------------------------------- shares and wrapped keys
        link_ext = encode_id(Prefix.FAMILY_LINK, request.family_link_id)
        consent_ext = encode_id(Prefix.CONSENT, request.id)
        active_keys = {
            k.id: k
            for k in (
                await s.execute(
                    select(UserKey).where(UserKey.user_id.in_(recipients), UserKey.status == KeyStatus.ACTIVE)
                )
            ).scalars()
        }
        share_items: dict[uuid.UUID, set[uuid.UUID]] = {}
        envelopes: dict[uuid.UUID, ShareEnvelope] = {}
        for i, share in enumerate(body.shares):
            share_id = _decode(Prefix.SHARE, share.share_id, f"shares.{i}.share_id")
            env = (
                await s.execute(select(ShareEnvelope).where(ShareEnvelope.id == share_id).with_for_update())
            ).scalar_one_or_none()
            if (
                env is None
                or env.consent_request_id != request.id
                or env.status != "PREPARED"
                or share_id in envelopes
            ):
                raise _bad(f"shares.{i}.share_id", "This share was not prepared for this request.", "unknown")
            item_ids = {_decode(Prefix.CONSENT_ITEM, x, f"shares.{i}.item_ids") for x in share.item_ids}
            if not item_ids <= set(approved):
                raise _bad(f"shares.{i}.item_ids", "A share can only be released under approved items.")
            m = share.manifest
            if (
                m.get("share_id") != share.share_id
                or m.get("consent_request_id") != consent_ext
                or m.get("family_id") != link_ext
                or m.get("crypto_version") not in SUITES
                or m.get("object_kind") != env.object_kind
                or m.get("object_ref") != env.object_ref
                or m.get("schema_version") != env.schema_version
            ):
                raise _bad(f"shares.{i}.manifest", "The share manifest does not match this share.", "binding")
            if share.content.length != env.content_length:
                raise _bad(
                    f"shares.{i}.content.length", "The ciphertext length differs from what was prepared."
                )
            if env.storage == "INLINE":
                if not share.inline_ciphertext:
                    raise _bad(f"shares.{i}.inline_ciphertext", "Inline shares carry their ciphertext.")
                blob = bindings.b64decode(share.inline_ciphertext)
                if len(blob) != env.content_length or len(blob) > INLINE_MAX_BYTES + GCM_TAG:
                    raise _bad(
                        f"shares.{i}.inline_ciphertext",
                        "The ciphertext length differs from what was prepared.",
                    )
                env.inline_ciphertext = blob
            else:
                size = await self.store.head(BucketClass.SHARES, env.storage_key or "")
                if size != env.content_length:
                    raise _bad(
                        f"shares.{i}",
                        "The encrypted file has not been uploaded completely.",
                        "missing_upload",
                    )
            env.crypto_version = str(m["crypto_version"])
            env.nonce = bindings.b64decode(share.content.nonce)
            env.auth_tag = bindings.b64decode(share.content.tag)
            env.content_sha256 = bytes.fromhex(share.content.sha256)
            env.manifest = dict(m)
            env.manifest_sig = bindings.b64decode(share.manifest_sig)
            env.issuer_customer_key_id = body.issuer_customer_key_id
            env.status = "ACTIVE"
            envelopes[share_id] = env
            share_items[share_id] = item_ids
            for item_id in item_ids:
                for user_id in recipients:
                    for g in grants_by.get((item_id, user_id), []):
                        s.add(
                            ShareGrant(
                                share_id=share_id,
                                permission_id=g.id,
                                org_id=request.org_id,
                                family_id=request.family_id,
                            )
                        )

        wrapped: set[tuple[uuid.UUID, uuid.UUID]] = set()
        for i, w in enumerate(body.wrapped_keys):
            share_id = _decode(Prefix.SHARE, w.share_id, f"wrapped_keys.{i}.share_id")
            item_id = _decode(Prefix.CONSENT_ITEM, w.item_id, f"wrapped_keys.{i}.item_id")
            key_id = _decode(Prefix.KEY, w.recipient_key_id, f"wrapped_keys.{i}.recipient_key_id")
            env = envelopes.get(share_id)
            key = active_keys.get(key_id)
            if (
                env is None
                or item_id not in share_items[share_id]
                or key is None
                or (share_id, key_id) in wrapped
            ):
                raise _bad(
                    f"wrapped_keys.{i}",
                    "Keys may only be wrapped for active keys of approved recipients.",
                    "binding",
                )
            expected = bindings.hpke_info(
                crypto_version=key.suite,
                share_id=w.share_id,
                consent_item_id=w.item_id,
                recipient_key_id=w.recipient_key_id,
            )
            info = bindings.b64decode(w.hpke_info)
            enc = bindings.b64decode(w.hpke_enc)
            dek = bindings.b64decode(w.wrapped_dek)
            if (
                not secrets.compare_digest(info, expected)
                or len(enc) != bindings.ENC_LENGTHS[key.suite]
                or len(dek) != bindings.WRAPPED_DEK_LENGTH
            ):
                raise _bad(
                    f"wrapped_keys.{i}", "The wrapped key is not bound to this share and key.", "binding"
                )
            view = next(
                (g for g in grants_by.get((item_id, key.user_id), []) if g.permission_type == "VIEW"), None
            )
            if view is None:
                raise _bad(f"wrapped_keys.{i}", "The item does not grant viewing.", "binding")
            s.add(
                WrappedKey(
                    org_id=request.org_id,
                    family_id=request.family_id,
                    share_id=share_id,
                    grant_id=view.id,
                    recipient_key_id=key_id,
                    recipient_user_id=key.user_id,
                    crypto_version=key.suite,
                    hpke_enc=enc,
                    wrapped_dek=dek,
                    hpke_info=info,
                    status="ACTIVE",
                    expires_at=expires,
                    created_at=now,
                )
            )
            wrapped.add((share_id, key_id))
        # REQ-ZK-003: the family's client wraps for every active key of every recipient it shares with.
        for share_id, item_ids in share_items.items():
            viewers = {
                u
                for (item, u), gs in grants_by.items()
                if item in item_ids and any(g.permission_type == "VIEW" for g in gs)
            }
            missing = [
                k for k in active_keys.values() if k.user_id in viewers and (share_id, k.id) not in wrapped
            ]
            if missing:
                raise _bad(
                    "wrapped_keys", "Wrap the key for every active device of each recipient.", "incomplete"
                )

        request.status = (
            ConsentStatus.APPROVED if len(approved) == len(items) else ConsentStatus.PARTIALLY_APPROVED
        )
        await self._finish(s, ctx, request, body, grants=grants)
        return request

    async def _finish(
        self,
        s: AsyncSession,
        ctx: CustomerContext,
        request: ConsentRequest,
        body: sc.DecisionRequest,
        *,
        grants: list[Grant],
    ) -> None:
        now = utcnow()
        summary = body.model_dump(mode="json", exclude={"approval_sig", "shares", "wrapped_keys"})
        summary["shares"] = [s_.share_id for s_ in body.shares]
        request.decided_at, request.decided_by_customer_id = now, ctx.customer_id
        request.decision_manifest_sha256 = hashlib.sha256(jcs(summary)).digest()
        request.approval_sig = bindings.b64decode(body.approval_sig) if body.approval_sig else None
        for g in grants:
            s.add(
                GrantEvent(
                    org_id=g.org_id,
                    family_id=g.family_id,
                    permission_id=g.id,
                    event="CREATED",
                    actor_type="CUSTOMER",
                    actor_id=ctx.customer_id,
                    at=now,
                    details={"approval_ref": g.approval_ref, "scope_level": g.scope_level},
                )
            )
            await events.emit(
                s,
                "partner.grant.created",
                aggregate_type="grant",
                aggregate_id=g.id,
                org_id=g.org_id,
                family_id=g.family_id,
                data={
                    "grant_id": str(g.id),
                    "recipient_user_id": str(g.recipient_user_id),
                    "permission_type": g.permission_type,
                },
            )
        await self.audit.record(
            s,
            AuditEntry(
                "consent.decided",
                body.decision.lower(),
                Result.ALLOWED,
                ActorType.CUSTOMER,
                actor_id=ctx.customer_id,
                org_id=request.org_id,
                family_id=request.family_id,
                object_type="consent_request",
                object_id=request.id,
                purpose_code=request.purpose_code,
                details={"status": request.status, "grants": len(grants), "shares": len(body.shares)},
            ),
            ctx.meta,
        )
        await events.emit(
            s,
            f"partner.consent.{request.status.lower()}",
            aggregate_type="consent_request",
            aggregate_id=request.id,
            org_id=request.org_id,
            family_id=request.family_id,
            data={"consent_request_id": str(request.id), "status": request.status},
        )
