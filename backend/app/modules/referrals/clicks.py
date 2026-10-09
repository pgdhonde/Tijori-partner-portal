"""Referral clicks and attribution tokens (T-116; REQ-REF-002, REQ-REF-004, design §11.1).

``tijori.ai/r/{code}`` is served by a Cloudflare Worker (``infra/cloudflare/workers/referral.ts``).
It calls ``POST /api/v1/public/referrals/click`` with:

* an HMAC-SHA256 over ``"{timestamp}.{body}"`` with the shared edge secret, sent as
  ``X-Tj-Edge-Signature`` and ``X-Tj-Edge-Timestamp``. Calls older than five minutes, or with any
  other signature, are refused with 401 (a forged call cannot record clicks);
* the visitor's hash, computed at the edge as SHA-256 over a salt that rotates daily, the /24
  (IPv4) or /48 (IPv6) network and the user agent. The API never receives an IP or user agent;
* Cloudflare's bot score. Scores below ``BOT_THRESHOLD`` are not recorded and get no token.

A repeat click by the same visitor on the same code within 24 hours is the same click: no new
row, the same token. The token is the attribution evidence the core app sends back at signup.
It is HMAC-signed and names the organisation, code and click, so the signup consumer can check
it without trusting anything else in the event.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.db import set_org
from app.core.errors import DomainError, ErrorCode
from app.core.ids import uuid7
from app.core.rate_limit import RateLimiter
from app.modules.organisations.models import OrgStatus
from app.modules.referrals.models import EventType, ReferralEvent

BOT_THRESHOLD = 30  # Cloudflare bot score: 1 = certainly automated, 99 = certainly human
DEDUPE_WINDOW = timedelta(hours=24)
EDGE_MAX_SKEW_S = 300
TOKEN_VERSION = 1


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text_: str) -> bytes:
    return base64.urlsafe_b64decode(text_ + "=" * (-len(text_) % 4))


@dataclass(frozen=True)
class Touch:
    """A verified attribution token: which click, on which code, of which organisation, when."""

    org_id: uuid.UUID
    code_id: uuid.UUID
    click_id: uuid.UUID
    clicked_at: datetime
    campaign_code: str | None


class AttributionTokens:
    def __init__(self, key: bytes) -> None:
        if len(key) < 32:
            raise ValueError("referral token key must be at least 32 bytes")
        self._key = key

    def _mac(self, body: str) -> str:
        return _b64(hmac.new(self._key, f"tj-ref.v{TOKEN_VERSION}.{body}".encode(), hashlib.sha256).digest())

    def issue(self, touch: Touch) -> str:
        payload = {
            "o": str(touch.org_id),
            "c": str(touch.code_id),
            "k": str(touch.click_id),
            "t": int(touch.clicked_at.timestamp()),
            "m": touch.campaign_code,
        }
        body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
        return f"{body}.{self._mac(body)}"

    def verify(self, token: str) -> Touch | None:
        """Return the touch, or None for anything malformed, tampered with or signed by another key."""
        if not isinstance(token, str) or len(token) > 512 or token.count(".") != 1:
            return None
        body, mac = token.split(".")
        if not hmac.compare_digest(mac, self._mac(body)):
            return None
        try:
            raw = json.loads(_unb64(body))
            return Touch(
                org_id=uuid.UUID(raw["o"]),
                code_id=uuid.UUID(raw["c"]),
                click_id=uuid.UUID(raw["k"]),
                clicked_at=datetime.fromtimestamp(int(raw["t"]), tz=UTC),
                campaign_code=raw.get("m"),
            )
        except (ValueError, KeyError, TypeError):
            return None


def verify_edge(secret: bytes, timestamp: str | None, signature: str | None, body: bytes) -> None:
    """Authenticate the Worker. Raises 401 for a missing, stale or wrong signature."""
    if not timestamp or not signature or not timestamp.isdigit():
        raise DomainError(ErrorCode.AUTH_REQUIRED)
    if abs(time.time() - int(timestamp)) > EDGE_MAX_SKEW_S:
        raise DomainError(ErrorCode.AUTH_REQUIRED)
    expected = hmac.new(secret, timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.lower()):
        raise DomainError(ErrorCode.AUTH_REQUIRED)


@dataclass(frozen=True)
class ClickResult:
    token: str | None  # None: a bot; the Worker redirects without setting the cookie
    deduplicated: bool


class ClickService:
    def __init__(self, tokens: AttributionTokens | None, limiter: RateLimiter) -> None:
        self.tokens = tokens
        self.limiter = limiter

    async def record(
        self,
        s: AsyncSession,
        *,
        code: str,
        campaign: str | None,
        visitor_hash: str,
        bot_score: int,
        now: datetime | None = None,
    ) -> ClickResult:
        if self.tokens is None:
            raise DomainError(ErrorCode.SERVICE_UNAVAILABLE)
        await self.limiter.enforce("referral_click_visitor", visitor_hash)
        row = (
            await s.execute(
                text(
                    "SELECT code_id, org_id, code_status, campaign_code, org_status "
                    "FROM referral_find_code(:c)"
                ),
                {"c": code},
            )
        ).first()
        if row is None or row.code_status != "ACTIVE" or row.org_status != OrgStatus.ACTIVE:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        if bot_score < BOT_THRESHOLD:
            return ClickResult(token=None, deduplicated=False)
        # A campaign code's campaign is fixed; a ?c= on another code is the partner's own tag.
        campaign_code = row.campaign_code or campaign
        now = now or utcnow()
        await set_org(s, row.org_id)
        previous = (
            await s.execute(
                select(ReferralEvent.id, ReferralEvent.occurred_at, ReferralEvent.campaign_code)
                .where(
                    ReferralEvent.code_id == row.code_id,
                    ReferralEvent.type == EventType.CLICK,
                    ReferralEvent.visitor_hash == visitor_hash,
                    ReferralEvent.occurred_at > now - DEDUPE_WINDOW,
                )
                .order_by(ReferralEvent.occurred_at.desc())
                .limit(1)
            )
        ).first()
        if previous is not None:
            touch = Touch(row.org_id, row.code_id, previous.id, previous.occurred_at, previous.campaign_code)
            return ClickResult(token=self.tokens.issue(touch), deduplicated=True)
        click = ReferralEvent(
            id=uuid7(),
            occurred_at=now,
            org_id=row.org_id,
            code_id=row.code_id,
            type=EventType.CLICK,
            visitor_hash=visitor_hash,
            bot_score=bot_score,
            campaign_code=campaign_code,
        )
        s.add(click)
        await s.flush()
        touch = Touch(row.org_id, row.code_id, click.id, now, campaign_code)
        return ClickResult(token=self.tokens.issue(touch), deduplicated=False)
