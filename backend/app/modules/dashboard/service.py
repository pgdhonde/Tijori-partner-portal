"""Partner dashboard (T-108; REQ-DASH-001/002/003/005/006, design §13.4).

* Every counter and list is computed inside the caller's visibility; a widget the caller lacks
  the capability for is **omitted**, not zeroed (REQ-DASH-002). Empty widgets are explicit zeros
  and empty lists (REQ-DASH-006).
* Revenue counters (M5): ``new_referrals_30d`` needs ``referral.read``; revenue this (Indian
  calendar) month and approved commission payable need ``commission.read``. Unread messages
  arrive with P2 messaging.
* Cached per user for 60 s in Redis, keyed with the user's and organisation's authz versions so
  a role change invalidates it at once; ``freshness_s`` reports the age. Without Redis the live
  path is used.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession

from app.authz.capabilities import Capability
from app.authz.pdp import Principal
from app.authz.visibility import scoped_link_ids, visible_link_ids
from app.core.clock import utcnow
from app.core.ids import Prefix, encode_id
from app.core.logging import get_logger
from app.modules.commissions.engine import period_start
from app.modules.commissions.models import Commission, EntryStatus
from app.modules.consents.models import ConsentRequest, ConsentStatus
from app.modules.dashboard import nba
from app.modules.families.models import (
    FamilyAssignment,
    FamilyLink,
    FamilySnapshot,
    LinkStatus,
    ReadinessHistory,
)
from app.modules.grants.evaluate import active_now
from app.modules.grants.models import Grant
from app.modules.referrals.models import Referral, ReferralEvent
from app.modules.requests.models import InformationRequest, RequestStatus
from app.modules.shares.models import ShareEnvelope, ShareGrant
from app.modules.tasks.models import Task, TaskStatus

log = get_logger(__name__)
CACHE_TTL_S = 60
LIST_CAP = 10
LOW_READINESS = 50


def cache_key(principal: Principal) -> str:
    ctx = principal.ctx
    return f"dash:{ctx.user_id}:{ctx.user_authz_version}:{ctx.org_authz_version}"


def scope_label(g: Grant) -> str:
    parts = [
        g.category_code,
        g.asset_ref and "asset",
        g.section_code,
        g.attribute_code,
        g.document_ref and "document",
    ]
    return " › ".join(p for p in parts if p) or "Everything"


class DashboardService:
    def __init__(self, redis: Redis | None) -> None:
        self.redis = redis

    async def get(self, s: AsyncSession, principal: Principal) -> dict[str, Any]:
        cached = await self._cached(principal)
        if cached is not None:
            generated = datetime.fromisoformat(cached["generated_at"])
            cached["freshness_s"] = max(0, int((utcnow() - generated).total_seconds()))
            return cached
        out = await self.compute(s, principal)
        if self.redis is not None:
            try:
                await self.redis.set(cache_key(principal), json.dumps(out, default=str), ex=CACHE_TTL_S)
            except (RedisError, OSError):
                log.warning("dashboard_cache_unavailable")
        return out

    async def _cached(self, principal: Principal) -> dict[str, Any] | None:
        if self.redis is None:
            return None
        try:
            raw = await self.redis.get(cache_key(principal))
        except (RedisError, OSError):
            log.warning("dashboard_cache_unavailable")
            return None
        return json.loads(raw) if raw else None

    async def compute(self, s: AsyncSession, principal: Principal) -> dict[str, Any]:  # noqa: PLR0912, PLR0915 - one block per widget
        caps = principal.capabilities
        me = principal.ctx.user_id
        now = utcnow()
        counters: dict[str, int] = {}
        lists: dict[str, list[dict[str, Any]]] = {}

        async def count(q: Any) -> int:
            return int((await s.execute(q)).scalar_one())

        names: dict[Any, str] = {}

        async def family_names(link_ids: set[Any]) -> dict[Any, str]:
            missing = link_ids - set(names)
            if missing:
                for lid, name in (
                    await s.execute(
                        select(FamilySnapshot.family_link_id, FamilySnapshot.display_name).where(
                            FamilySnapshot.family_link_id.in_(missing)
                        )
                    )
                ).tuples():
                    names[lid] = name
            return names

        if Capability.FAMILY_READ in caps:
            visible = visible_link_ids(principal, Capability.FAMILY_READ)
            counters["active_clients"] = await count(
                select(func.count()).select_from(FamilyLink).where(FamilyLink.id.in_(visible))
            )
            counters["assigned_families"] = await count(
                select(func.count(func.distinct(FamilyAssignment.family_link_id))).where(
                    FamilyAssignment.user_id == me,
                    FamilyAssignment.ended_at.is_(None),
                    FamilyAssignment.family_link_id.in_(visible),
                )
            )
            counters["onboarding_in_progress"] = await count(
                select(func.count())
                .select_from(FamilySnapshot)
                .where(
                    FamilySnapshot.family_link_id.in_(visible),
                    FamilySnapshot.onboarding_stage.is_not(None),
                    FamilySnapshot.onboarding_stage != "COMPLETE",
                )
            )
            attention = (
                await s.execute(
                    select(FamilySnapshot)
                    .where(
                        FamilySnapshot.family_link_id.in_(visible),
                        FamilySnapshot.readiness_overall.is_not(None),
                        FamilySnapshot.readiness_overall < LOW_READINESS,
                    )
                    .order_by(FamilySnapshot.readiness_overall)
                    .limit(LIST_CAP)
                )
            ).scalars()
            lists["families_needing_attention"] = [
                {
                    "family_id": encode_id(Prefix.FAMILY_LINK, f.family_link_id),
                    "display_name": f.display_name,
                    "reason_code": "LOW_READINESS",
                    "readiness": f.readiness_overall,
                }
                for f in attention
            ]
            rules = await nba.active_rules(s)
            priority = {r["code"]: r["priority"] for r in rules}
            actions = list(
                (
                    await s.execute(
                        select(FamilySnapshot).where(
                            FamilySnapshot.family_link_id.in_(visible),
                            FamilySnapshot.next_action_code.is_not(None),
                        )
                    )
                ).scalars()
            )
            actions.sort(key=lambda f: (priority.get(f.next_action_code or "", 999), f.display_name))
            lists["next_best_actions"] = []
            for f in actions:
                action = nba.action_for(
                    rules, f.next_action_code, encode_id(Prefix.FAMILY_LINK, f.family_link_id)
                )
                if action and len(lists["next_best_actions"]) < LIST_CAP:
                    lists["next_best_actions"].append(
                        {
                            "action_code": action.code,
                            "family_id": encode_id(Prefix.FAMILY_LINK, f.family_link_id),
                            "family_display_name": f.display_name,
                            "label": action.label,
                            "cta": {"route": action.route},
                        }
                    )

        if Capability.FAMILY_INVITE in caps:
            counters["pending_invitations"] = await count(
                select(func.count())
                .select_from(FamilyLink)
                .where(FamilyLink.status == LinkStatus.PENDING_CUSTOMER_ACCEPTANCE)
            )

        if Capability.READINESS_READ in caps:
            visible_families = select(FamilyLink.family_id).where(
                FamilyLink.id.in_(visible_link_ids(principal, Capability.READINESS_READ))
            )
            window = (
                select(
                    ReadinessHistory.family_id,
                    func.array_agg(
                        aggregate_order_by(ReadinessHistory.overall, ReadinessHistory.computed_at)
                    ).label("scores"),
                )
                .where(
                    ReadinessHistory.computed_at > now - timedelta(days=30),
                    ReadinessHistory.family_id.in_(visible_families),
                )
                .group_by(ReadinessHistory.family_id)
                .subquery()
            )
            counters["readiness_improvements_30d"] = await count(
                select(func.count())
                .select_from(window)
                .where(window.c.scores[func.cardinality(window.c.scores)] > window.c.scores[1])
            )

        if Capability.REQUEST_READ in caps:
            counters["documents_requested_open"] = await count(
                select(func.count())
                .select_from(InformationRequest)
                .where(
                    InformationRequest.family_link_id.in_(
                        scoped_link_ids(principal, Capability.REQUEST_READ)
                    ),
                    InformationRequest.kind.in_(("DOCUMENT", "MIXED")),
                    InformationRequest.status.not_in((*RequestStatus.TERMINAL, RequestStatus.DRAFT)),
                )
            )

        if Capability.CONSENT_REQUEST_CREATE in caps:
            counters["awaiting_customer_approval"] = await count(
                select(func.count())
                .select_from(ConsentRequest)
                .where(
                    ConsentRequest.family_link_id.in_(
                        scoped_link_ids(principal, Capability.CONSENT_REQUEST_CREATE)
                    ),
                    ConsentRequest.status == ConsentStatus.PENDING,
                )
            )

        if Capability.TASK_READ in caps:
            mine = (Task.owner_ref == me, Task.status.in_(TaskStatus.ACTIVE))
            counters["tasks_due_7d"] = await count(
                select(func.count()).select_from(Task).where(*mine, Task.due_at <= now + timedelta(days=7))
            )
            end_of_day = now.replace(hour=23, minute=59, second=59)
            due = list(
                (
                    await s.execute(
                        select(Task)
                        .where(*mine, Task.due_at <= end_of_day)
                        .order_by(Task.due_at)
                        .limit(LIST_CAP)
                    )
                ).scalars()
            )
            fam = await family_names({t.family_link_id for t in due if t.family_link_id})
            lists["todays_follow_ups"] = [
                {
                    "task_id": encode_id(Prefix.TASK, t.id),
                    "title": t.title,
                    "family": {
                        "id": encode_id(Prefix.FAMILY_LINK, t.family_link_id),
                        "display_name": fam.get(t.family_link_id),
                    }
                    if t.family_link_id
                    else None,
                    "due_at": t.due_at,
                    "overdue": t.due_at < now,
                }
                for t in due
            ]

        if Capability.GRANT_READ in caps or Capability.GRANT_USE in caps:
            expiring = (active_now(), Grant.expires_at <= now + timedelta(days=7))
            if Capability.GRANT_READ in caps:
                in_scope = select(FamilyLink.family_id).where(
                    FamilyLink.id.in_(scoped_link_ids(principal, Capability.GRANT_READ))
                )
                counters["expiring_permissions_7d"] = await count(
                    select(func.count()).select_from(Grant).where(*expiring, Grant.family_id.in_(in_scope))
                )
            else:
                counters["expiring_permissions_7d"] = await count(
                    select(func.count()).select_from(Grant).where(*expiring, Grant.recipient_user_id == me)
                )

        if Capability.GRANT_USE in caps:
            recent = now - timedelta(days=7)
            link_of = (FamilyLink.org_id == Grant.org_id) & (FamilyLink.family_id == Grant.family_id)
            approved = (
                (
                    await s.execute(
                        select(Grant, FamilyLink.id)
                        .join(FamilyLink, link_of)
                        .where(
                            Grant.recipient_user_id == me,
                            Grant.created_at >= recent,
                            Grant.permission_type == "VIEW",
                            active_now(),
                        )
                        .order_by(Grant.created_at.desc())
                        .limit(LIST_CAP)
                    )
                )
                .tuples()
                .all()
            )
            fam = await family_names({lid for _, lid in approved})
            lists["recently_approved_permissions"] = [
                {
                    "permission_id": encode_id(Prefix.GRANT, g.id),
                    "family_id": encode_id(Prefix.FAMILY_LINK, lid),
                    "family_display_name": fam.get(lid),
                    "scope_label": scope_label(g),
                    "expires_at": g.expires_at,
                }
                for g, lid in approved
            ]
            shared = (
                (
                    await s.execute(
                        select(ShareEnvelope, FamilyLink.id)
                        .join(ShareGrant, ShareGrant.share_id == ShareEnvelope.id)
                        .join(Grant, Grant.id == ShareGrant.permission_id)
                        .join(FamilyLink, link_of)
                        .where(
                            ShareEnvelope.status == "ACTIVE",
                            ShareEnvelope.created_at >= recent,
                            Grant.recipient_user_id == me,
                            Grant.permission_type == "VIEW",
                            active_now(),
                        )
                        .order_by(ShareEnvelope.created_at.desc())
                        .limit(LIST_CAP * 2)
                    )
                )
                .tuples()
                .all()
            )
            fam = await family_names({lid for _, lid in shared})
            seen: set[Any] = set()
            lists["recently_shared_documents"] = []
            for env, lid in shared:
                if env.id in seen or len(seen) >= LIST_CAP:
                    continue
                seen.add(env.id)
                lists["recently_shared_documents"].append(
                    {
                        "share_id": encode_id(Prefix.SHARE, env.id),
                        "media_type": env.media_type,
                        "family_id": encode_id(Prefix.FAMILY_LINK, lid),
                        "family_display_name": fam.get(lid),
                        "shared_at": env.created_at,
                    }
                )

        if Capability.REFERRAL_READ in caps:
            counters["new_referrals_30d"] = await count(
                select(func.count())
                .select_from(Referral)
                .where(
                    Referral.org_id == principal.ctx.org_id, Referral.attributed_at > now - timedelta(days=30)
                )
            )

        if Capability.COMMISSION_READ in caps:
            month_start = period_start(now, "PAID_REFERRALS_CALENDAR_MONTH")
            counters["revenue_this_month_minor"] = await count(
                select(func.coalesce(func.sum(ReferralEvent.net_minor), 0)).where(
                    ReferralEvent.org_id == principal.ctx.org_id,
                    ReferralEvent.type.in_(("PAYMENT", "RENEWAL", "REFUND")),
                    ReferralEvent.occurred_at >= month_start,
                )
            )
            counters["commission_payable_minor"] = await count(
                select(func.coalesce(func.sum(Commission.amount_minor), 0)).where(
                    Commission.org_id == principal.ctx.org_id, Commission.status == EntryStatus.APPROVED
                )
            )

        out: dict[str, Any] = json.loads(
            json.dumps(
                {"generated_at": now.isoformat(), "freshness_s": 0, "counters": counters, "lists": lists},
                default=lambda v: v.isoformat() if isinstance(v, datetime) else str(v),
            )
        )
        return out
