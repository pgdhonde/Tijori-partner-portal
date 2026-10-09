"""Referral API shapes (design §13.4)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field

from app.modules.families.schemas import Out, PageInfo
from app.modules.onboarding.schemas import Strict

CampaignCode = Annotated[str, Field(pattern=r"^[A-Z0-9][A-Z0-9_-]{1,39}$")]


class LinkCreate(Strict):
    kind: Literal["CAMPAIGN", "USER"]
    label: Annotated[str, Field(min_length=1, max_length=80)]
    campaign_code: CampaignCode | None = None


class LinkOut(Out):
    id: str
    code: str
    kind: str
    label: str | None
    campaign_code: str | None
    owner_user_id: str | None
    url: str
    status: str
    created_at: datetime


class LinkList(Out):
    data: list[LinkOut]
    limit: int = Field(description="The tier's max_referral_links; every link counts, the default too.")


class Funnel(Out):
    clicks: int
    leads: int
    signups: int
    activations: int
    paid: int
    conversion_rate: float = Field(description="paid / clicks, 0 when there are no clicks.")


class ReferralRow(Out):
    referral_id: str
    stage: str
    attributed_at: datetime
    family_display_name: str | None = Field(description="Only while the family's link is ACTIVE.")
    plan_code: str | None
    code: str
    flagged: bool


class ReferralList(Out):
    funnel: Funnel
    data: list[ReferralRow]
    page: PageInfo


class ClickIn(Strict):
    """Sent by the edge Worker only; signed with the shared edge secret."""

    code: Annotated[str, Field(pattern=r"^[0-9A-HJKMNP-TV-Z]{8}$")]
    campaign: CampaignCode | None = None
    visitor_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    bot_score: Annotated[int, Field(ge=1, le=99)]


class ClickOut(Out):
    token: str | None = Field(description="Set as the tj_ref cookie; null for bot traffic.")
    landing_url: str
    deduplicated: bool
