"""Information and document requests (T-086–T-088, T-097; REQ-IREQ-001–009, REQ-DREQ-001–006).

* A request names schema codes only (fields, document types); labels come from Tijori's schema.
* Sending creates the consent request for the scope needed, in the same transaction
  (REQ-IREQ-003): one attribute-level item per requested field, and for documents one item at
  the category (or asset) level which the family narrows to the documents it picks (REQ-DREQ-002).
* The partner reads responses only through the share and its grant (REQ-IREQ-004).
* At most 25 open requests per family per organisation (REQ-IREQ-008).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.authz.capabilities import Capability
from app.authz.customer_context import CustomerContext
from app.authz.pdp import Principal
from app.authz.visibility import get_visible_link
from app.core import events
from app.core.clock import utcnow
from app.core.db import set_org
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.consents import schemas as csc
from app.modules.consents.models import ConsentRequest, ConsentStatus
from app.modules.consents.service import ConsentService
from app.modules.organisations.models import Organisation
from app.modules.privacy import purposes
from app.modules.requests import schemas as sc
from app.modules.requests import state_machine
from app.modules.requests.models import (
    DocumentRequest,
    InformationRequest,
    ItemStatus,
    RequestComment,
    RequestCounter,
    RequestItem,
    RequestResponse,
    RequestStatus,
)
from app.modules.shares.models import ShareEnvelope
from app.modules.team.models import PartnerUser, UserStatus
from app.ports.core_platform import CorePlatformPort, CoreUnavailable

OPEN_CAP = 25
DONE = frozenset({ItemStatus.ACCEPTED, ItemStatus.WAIVED})
ANSWERED = frozenset({ItemStatus.RESPONDED, ItemStatus.ACCEPTED, ItemStatus.WAIVED})
RESPONDABLE = (
    RequestStatus.SENT,
    RequestStatus.VIEWED,
    RequestStatus.PARTIALLY_COMPLETED,
    RequestStatus.NEEDS_CLARIFICATION,
)


def _bad(field: str, message: str, code: str = "invalid") -> DomainError:
    return DomainError(ErrorCode.VALIDATION_FAILED, [FieldError(field, code, message)])


def request_no(req: InformationRequest) -> str:
    return f"REQ-{req.created_at.year}-{req.request_no:06d}"


@dataclass(frozen=True)
class Actor:
    type: str
    id: uuid.UUID | None
    meta: RequestMeta


class RequestService:
    def __init__(self, *, audit: AuditWriter, consents: ConsentService, core: CorePlatformPort) -> None:
        self.audit = audit
        self.consents = consents
        self.core = core

    # ------------------------------------------------------------ create (T-086, T-088)

    async def create(  # noqa: PLR0912, PLR0915 - one branch per validation rule
        self,
        s: AsyncSession,
        principal: Principal,
        body: sc.RequestCreate,
        meta: RequestMeta,
        *,
        documents_only: bool = False,
    ) -> InformationRequest:
        ctx = principal.ctx
        link = await get_visible_link(
            s, principal, decode_id(Prefix.FAMILY_LINK, body.family_id), Capability.REQUEST_CREATE
        )
        if link.family_id is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        now = utcnow()
        if body.due_at <= now:
            raise _bad("due_at", "Choose a due date in the future.")
        if body.linked_case_id:
            raise _bad("linked_case_id", "Cases arrive in a later release.", "unavailable")
        kinds = {i.kind for i in body.items}
        if documents_only and kinds != {"DOCUMENT"}:
            raise _bad("items", "A document request contains document items only.")
        kind = (
            "DOCUMENT"
            if documents_only
            else body.kind
            or ("MIXED" if len(kinds) > 1 else "INFORMATION" if kinds == {"FIELD"} else "DOCUMENT")
        )
        if (kind == "INFORMATION" and kinds != {"FIELD"}) or (kind == "DOCUMENT" and kinds != {"DOCUMENT"}):
            raise _bad("kind", "The request type does not match its items.")
        org = (await s.execute(select(Organisation).where(Organisation.id == ctx.org_id))).scalar_one()
        await purposes.require(s, body.purpose_code, org.partner_type)
        schema = await self.consents.schema()
        if body.category_code not in schema.category_labels:
            raise _bad("category_code", "Unknown category.", "unknown")
        seen: set[str] = set()
        for i, item in enumerate(body.items):
            if isinstance(item, sc.FieldItemIn):
                code = item.field_code
                if not schema.field_exists(body.category_code, code):
                    raise _bad(f"items.{i}.field_code", "Choose a detail from this category.", "unknown")
            else:
                code = f"doc:{item.document_type_code}:{item.period_from}:{item.period_to}"
                if not schema.document_type_exists(body.category_code, item.document_type_code):
                    raise _bad(
                        f"items.{i}.document_type_code",
                        "Choose a document type from this category.",
                        "unknown",
                    )
                if item.period_from and item.period_to and item.period_from > item.period_to:
                    raise _bad(f"items.{i}.period_to", "The period ends before it starts.")
            if code in seen:
                raise _bad(f"items.{i}", "This item is already in the request.", "duplicate")
            seen.add(code)
        assignee = None
        if body.assigned_to:
            assignee = decode_id(Prefix.USER, body.assigned_to)
            user = (
                (await s.execute(select(PartnerUser).where(PartnerUser.id == assignee))).scalar_one_or_none()
                if assignee
                else None
            )
            if user is None or user.status != UserStatus.ACTIVE:
                raise _bad("assigned_to", "Choose an active member of your organisation.", "unknown")
        open_count = (
            await s.execute(
                select(func.count())
                .select_from(InformationRequest)
                .where(
                    InformationRequest.family_link_id == link.id,
                    InformationRequest.status.not_in(RequestStatus.TERMINAL),
                )
            )
        ).scalar_one()
        if open_count >= OPEN_CAP:
            raise DomainError(ErrorCode.OPEN_REQUEST_LIMIT_REACHED)

        number = (
            await s.execute(
                insert(RequestCounter)
                .values(org_id=ctx.org_id, last_no=1)
                .on_conflict_do_update(
                    index_elements=[RequestCounter.org_id], set_={"last_no": RequestCounter.last_no + 1}
                )
                .returning(RequestCounter.last_no)
            )
        ).scalar_one()
        req = InformationRequest(
            org_id=ctx.org_id,
            family_id=link.family_id,
            family_link_id=link.id,
            request_no=number,
            kind=kind,
            category_code=body.category_code,
            asset_ref=body.asset_ref,
            purpose_code=body.purpose_code,
            purpose_detail=body.purpose_detail,
            due_at=body.due_at,
            priority=body.priority,
            message=body.message,
            status=RequestStatus.DRAFT,
            consent_options=body.consent.model_dump(mode="json"),
            created_by=ctx.user_id,
            assigned_to=assignee,
            created_at=now,
        )
        s.add(req)
        await s.flush()
        for position, item in enumerate(body.items):
            if isinstance(item, sc.FieldItemIn):
                s.add(
                    RequestItem(
                        org_id=ctx.org_id,
                        family_id=link.family_id,
                        request_id=req.id,
                        position=position,
                        kind="FIELD",
                        field_code=item.field_code,
                        section_code=item.field_code.split(".")[0],
                        label=schema.item_labels.get(item.field_code, item.field_code),
                    )
                )
                continue
            row = RequestItem(
                org_id=ctx.org_id,
                family_id=link.family_id,
                request_id=req.id,
                position=position,
                kind="DOCUMENT",
                label=schema.document_types[item.document_type_code][1],
            )
            s.add(row)
            await s.flush()
            s.add(
                DocumentRequest(
                    request_item_id=row.id,
                    org_id=ctx.org_id,
                    family_id=link.family_id,
                    document_type_code=item.document_type_code,
                    period_from=item.period_from,
                    period_to=item.period_to,
                    accepted_formats=list(dict.fromkeys(item.accepted_formats)),
                    notes=item.notes,
                )
            )
        await s.flush()
        await self._record(
            s,
            req,
            "request.created",
            None,
            Actor(ActorType.PARTNER_USER, ctx.user_id, meta),
            event_type="partner.request.created",
        )
        return req

    # ------------------------------------------------------------ transitions (T-087)

    async def _record(
        self,
        s: AsyncSession,
        req: InformationRequest,
        audit_event: str,
        from_status: str | None,
        actor: Actor,
        *,
        event_type: str | None = None,
        **details: Any,
    ) -> None:
        await self.audit.record(
            s,
            AuditEntry(
                audit_event,
                audit_event.split(".", 1)[1],
                Result.ALLOWED,
                actor.type,
                actor_id=actor.id,
                org_id=req.org_id,
                family_id=req.family_id,
                object_type="information_request",
                object_id=req.id,
                purpose_code=req.purpose_code,
                details={"from": from_status, "to": req.status, **details},
            ),
            actor.meta,
        )
        if event_type:
            await events.emit(
                s,
                event_type,
                aggregate_type="information_request",
                aggregate_id=req.id,
                org_id=req.org_id,
                family_id=req.family_id,
                data={"request_id": str(req.id), "from_status": from_status, "to_status": req.status},
            )

    async def move(
        self, s: AsyncSession, req: InformationRequest, target: str, actor: Actor, **details: Any
    ) -> None:
        state_machine.check(req.status, target)
        before, req.status = req.status, target
        now = utcnow()
        if target == RequestStatus.SENT:
            req.sent_at = now
        elif target == RequestStatus.VIEWED:
            req.viewed_at = now
        elif target in RequestStatus.TERMINAL:
            req.closed_at = now
        req.updated_at = now
        await s.flush()
        await self._record(
            s,
            req,
            f"request.{target.lower()}",
            before,
            actor,
            event_type=state_machine.EVENTS.get(target),
            **details,
        )

    async def send(
        self, s: AsyncSession, principal: Principal, req: InformationRequest, meta: RequestMeta
    ) -> None:
        state_machine.check(req.status, RequestStatus.SENT)
        link = await get_visible_link(s, principal, req.family_link_id, Capability.REQUEST_UPDATE)
        options = sc.ConsentOptions.model_validate(req.consent_options or {})
        items = await items_of(s, req.id)
        scope_items: list[csc.ConsentItemIn] = []
        for item in items:
            if item.kind == "FIELD":
                scope_items.append(
                    csc.ConsentItemIn(
                        scope_level="ATTRIBUTE",
                        category_code=req.category_code,
                        asset_ref=req.asset_ref,
                        section_code=item.section_code,
                        attribute_code=item.field_code,
                        permission_types=options.permission_types,
                    )
                )
        if any(i.kind == "DOCUMENT" for i in items):
            scope_items.append(
                csc.ConsentItemIn(
                    scope_level="ASSET" if req.asset_ref else "CATEGORY",
                    category_code=req.category_code,
                    asset_ref=req.asset_ref,
                    permission_types=options.permission_types,
                )
            )
        created = await self.consents.create(
            s,
            principal,
            csc.ConsentCreate(
                family_id=encode_id(Prefix.FAMILY_LINK, link.id),
                items=scope_items,
                purpose_code=req.purpose_code,
                purpose_detail=req.purpose_detail,
                duration_type=options.duration_type,
                expires_at=options.expires_at,
                recipients=options.recipients,
            ),
            meta,
            link=link,
            linked_request_id=req.id,
            notify=False,
        )
        req.consent_request_id = created.request.id
        await self.move(
            s, req, RequestStatus.SENT, Actor(ActorType.PARTNER_USER, principal.ctx.user_id, meta)
        )
        try:
            await self.core.notify_customer(
                req.family_id, "partner_information_request", {"request_no": request_no(req)}
            )
        except CoreUnavailable:
            raise DomainError(ErrorCode.SERVICE_UNAVAILABLE) from None

    async def cancel(
        self, s: AsyncSession, principal: Principal, req: InformationRequest, meta: RequestMeta
    ) -> None:
        await self.move(
            s, req, RequestStatus.CANCELLED, Actor(ActorType.PARTNER_USER, principal.ctx.user_id, meta)
        )
        if req.consent_request_id:
            consent = (
                await s.execute(
                    select(ConsentRequest)
                    .where(ConsentRequest.id == req.consent_request_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if consent is not None and consent.status == ConsentStatus.PENDING:
                await self.consents.cancel(s, principal, consent, meta, force=True)

    async def patch(
        self,
        s: AsyncSession,
        principal: Principal,
        req: InformationRequest,
        body: sc.RequestPatch,
        meta: RequestMeta,
    ) -> None:
        if req.status in RequestStatus.TERMINAL:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        changed = [k for k in ("due_at", "priority", "message") if getattr(body, k) is not None]
        if body.due_at is not None and body.due_at <= utcnow():
            raise _bad("due_at", "Choose a due date in the future.")
        for k in changed:
            setattr(req, k, getattr(body, k))
        actor = Actor(ActorType.PARTNER_USER, principal.ctx.user_id, meta)
        if changed:
            req.updated_at = utcnow()
            await s.flush()
            await self._record(s, req, "request.updated", req.status, actor, fields=changed)
        if body.status == RequestStatus.CLOSED:
            await self.close(s, req, actor)

    async def close(self, s: AsyncSession, req: InformationRequest, actor: Actor) -> None:
        """Closes when every item is accepted or waived (REQ-DREQ-006). Grants stay: their
        duration is not tied to the request in P1 (UNTIL_CASE_COMPLETION is not offered)."""
        if req.status == RequestStatus.REVIEWED and any(
            i.status not in DONE for i in await items_of(s, req.id)
        ):
            raise DomainError(ErrorCode.CONFLICT_STATE)
        await self.move(s, req, RequestStatus.CLOSED, actor)

    async def review(
        self,
        s: AsyncSession,
        principal: Principal,
        req: InformationRequest,
        body: sc.ReviewIn,
        meta: RequestMeta,
    ) -> None:
        if req.status not in (RequestStatus.SUBMITTED, RequestStatus.REVIEWED):
            raise DomainError(ErrorCode.CONFLICT_STATE)
        items = {i.id: i for i in await items_of(s, req.id)}
        decided: set[uuid.UUID] = set()
        for n, d in enumerate(body.items):
            item_id = decode_id(Prefix.REQUEST_ITEM, d.item_id)
            item = items.get(item_id) if item_id else None
            if item is None or item.id in decided:
                raise _bad(f"items.{n}.item_id", "Each item can be reviewed once.", "unknown")
            decided.add(item.id)
            if d.decision in ("ACCEPTED", "NEEDS_CLARIFICATION") and item.status != ItemStatus.RESPONDED:
                raise _bad(f"items.{n}.decision", "Only answered items can be accepted or questioned.")
            if d.decision == "NEEDS_CLARIFICATION" and not d.comment:
                raise _bad(f"items.{n}.comment", "Say what needs clarifying.", "required")
            item.status = d.decision
            if d.comment:
                s.add(
                    RequestComment(
                        org_id=req.org_id,
                        family_id=req.family_id,
                        request_id=req.id,
                        item_id=item.id,
                        author_type="PARTNER_USER",
                        author_id=principal.ctx.user_id,
                        body=d.comment,
                        created_at=utcnow(),
                    )
                )
        statuses = {i.status for i in items.values()}
        if statuses <= DONE:
            target = RequestStatus.ACCEPTED
        elif ItemStatus.NEEDS_CLARIFICATION in statuses:
            target = RequestStatus.NEEDS_CLARIFICATION
        else:
            target = RequestStatus.REVIEWED
        actor = Actor(ActorType.PARTNER_USER, principal.ctx.user_id, meta)
        if target == req.status:  # REVIEWED again with more decisions
            await s.flush()
            await self._record(
                s, req, "request.reviewed", req.status, actor, event_type="partner.request.reviewed"
            )
        else:
            await self.move(s, req, target, actor)

    async def comment(
        self,
        s: AsyncSession,
        req: InformationRequest,
        body: sc.CommentIn,
        author_type: str,
        author_id: uuid.UUID,
    ) -> RequestComment:
        if req.status in RequestStatus.TERMINAL or (
            req.status == RequestStatus.DRAFT and author_type == "CUSTOMER"
        ):
            raise DomainError(ErrorCode.CONFLICT_STATE)
        item_id = None
        if body.item_id:
            item_id = decode_id(Prefix.REQUEST_ITEM, body.item_id)
            if item_id is None or item_id not in {i.id for i in await items_of(s, req.id)}:
                raise _bad("item_id", "Unknown item.", "unknown")
        row = RequestComment(
            org_id=req.org_id,
            family_id=req.family_id,
            request_id=req.id,
            item_id=item_id,
            author_type=author_type,
            author_id=author_id,
            body=body.body,
            created_at=utcnow(),
        )
        s.add(row)
        await s.flush()
        return row

    # ------------------------------------------------------------ customer (T-097)

    async def customer_request(
        self, s: AsyncSession, ctx: CustomerContext, request_id: uuid.UUID | None, *, lock: bool = False
    ) -> InformationRequest:
        q = select(InformationRequest).where(
            InformationRequest.id == request_id, InformationRequest.status != RequestStatus.DRAFT
        )
        req = (await s.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
        if req is None or req.family_id != ctx.family_id:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        await set_org(s, req.org_id)
        return req

    async def viewed(self, s: AsyncSession, ctx: CustomerContext, req: InformationRequest) -> None:
        if req.status == RequestStatus.SENT:
            await self.move(
                s, req, RequestStatus.VIEWED, Actor(ActorType.CUSTOMER, ctx.customer_id, ctx.meta)
            )

    async def respond(
        self, s: AsyncSession, ctx: CustomerContext, req: InformationRequest, body: sc.RespondIn
    ) -> None:
        if req.status not in RESPONDABLE:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        await self.viewed(s, ctx, req)
        items = {i.id: i for i in await items_of(s, req.id)}
        now = utcnow()
        for n, r in enumerate(body.items):
            item_id = decode_id(Prefix.REQUEST_ITEM, r.item_id)
            item = items.get(item_id) if item_id else None
            if item is None:
                raise _bad(f"items.{n}.item_id", "Unknown item.", "unknown")
            if item.status in DONE:
                raise _bad(f"items.{n}.item_id", "This item is already complete.", "complete")
            share_id = decode_id(Prefix.SHARE, r.share_id)
            env = (
                (
                    await s.execute(select(ShareEnvelope).where(ShareEnvelope.id == share_id))
                ).scalar_one_or_none()
                if share_id
                else None
            )
            if (
                env is None
                or env.family_id != req.family_id
                or env.status != "ACTIVE"
                or env.consent_request_id != req.consent_request_id
            ):
                raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)  # another family's or another request's share
            s.add(
                RequestResponse(
                    org_id=req.org_id,
                    family_id=req.family_id,
                    request_item_id=item.id,
                    share_id=env.id,
                    responded_by_customer_id=ctx.customer_id,
                    responded_at=now,
                )
            )
            item.status = ItemStatus.RESPONDED
        await s.flush()
        all_answered = all(i.status in ANSWERED for i in items.values())
        actor = Actor(ActorType.CUSTOMER, ctx.customer_id, ctx.meta)
        if all_answered and req.status != RequestStatus.SUBMITTED:
            await self.move(s, req, RequestStatus.SUBMITTED, actor)
        elif not all_answered and req.status == RequestStatus.VIEWED:
            await self.move(s, req, RequestStatus.PARTIALLY_COMPLETED, actor)
        else:
            await self._record(
                s, req, "request.responded", req.status, actor, event_type="partner.request.responded"
            )


# ================================================================ read models


async def items_of(s: AsyncSession, request_id: uuid.UUID) -> list[RequestItem]:
    return list(
        (
            await s.execute(
                select(RequestItem).where(RequestItem.request_id == request_id).order_by(RequestItem.position)
            )
        ).scalars()
    )


async def request_out(s: AsyncSession, req: InformationRequest, *, customer: bool = False) -> dict[str, Any]:
    """Shared body of the partner and customer views."""
    items = await items_of(s, req.id)
    ids = [i.id for i in items]
    docs = {
        d.request_item_id: d
        for d in (
            await s.execute(select(DocumentRequest).where(DocumentRequest.request_item_id.in_(ids)))
        ).scalars()
    }
    responses: dict[uuid.UUID, list[sc.ResponseOut]] = {}
    for r in (
        await s.execute(
            select(RequestResponse)
            .where(RequestResponse.request_item_id.in_(ids))
            .order_by(RequestResponse.responded_at)
        )
    ).scalars():
        responses.setdefault(r.request_item_id, []).append(
            sc.ResponseOut(share_id=encode_id(Prefix.SHARE, r.share_id), responded_at=r.responded_at)
        )
    comments = list(
        (
            await s.execute(
                select(RequestComment)
                .where(RequestComment.request_id == req.id)
                .order_by(RequestComment.created_at)
            )
        ).scalars()
    )
    authors = {c.author_id for c in comments if c.author_type == "PARTNER_USER"}
    names = (
        dict(
            (
                await s.execute(
                    select(PartnerUser.id, PartnerUser.full_name).where(PartnerUser.id.in_(authors))
                )
            )
            .tuples()
            .all()
        )
        if authors
        else {}
    )
    return {
        "items": [
            sc.ItemOut(
                id=encode_id(Prefix.REQUEST_ITEM, i.id),
                position=i.position,
                kind=i.kind,
                field_code=i.field_code,
                section_code=i.section_code,
                label=i.label,
                status=i.status,
                document=sc.DocumentDetails(
                    document_type_code=docs[i.id].document_type_code,
                    period_from=docs[i.id].period_from,
                    period_to=docs[i.id].period_to,
                    accepted_formats=list(docs[i.id].accepted_formats),
                    notes=docs[i.id].notes,
                )
                if i.id in docs
                else None,
                responses=responses.get(i.id, []),
            )
            for i in items
        ],
        "comments": [
            sc.CommentOut(
                id=str(c.id),
                item_id=encode_id(Prefix.REQUEST_ITEM, c.item_id) if c.item_id else None,
                author_type=c.author_type,
                author_name=names.get(c.author_id)
                if c.author_type == "PARTNER_USER"
                else ("You" if customer else "Family"),
                body=c.body,
                created_at=c.created_at,
            )
            for c in comments
        ],
    }


async def partner_out(s: AsyncSession, req: InformationRequest) -> sc.RequestOut:
    return sc.RequestOut(
        id=encode_id(Prefix.REQUEST, req.id),
        request_no=request_no(req),
        family_id=encode_id(Prefix.FAMILY_LINK, req.family_link_id),
        kind=req.kind,
        category_code=req.category_code,
        asset_ref=req.asset_ref,
        purpose_code=req.purpose_code,
        purpose_detail=req.purpose_detail,
        due_at=req.due_at,
        priority=req.priority,
        message=req.message,
        status=req.status,
        consent_request_id=encode_id(Prefix.CONSENT, req.consent_request_id)
        if req.consent_request_id
        else None,
        created_by=encode_id(Prefix.USER, req.created_by),
        assigned_to=encode_id(Prefix.USER, req.assigned_to) if req.assigned_to else None,
        created_at=req.created_at,
        sent_at=req.sent_at,
        viewed_at=req.viewed_at,
        closed_at=req.closed_at,
        version=req.version,
        **(await request_out(s, req)),
    )
