"""Rate limiting (T-011, REQ-SEC-009, REQ-AUTH-006).

GCRA (generic cell rate algorithm) in a single Redis Lua script, so check-and-update is atomic.
Identifiers are hashed before use, so no raw email or IP is stored in Redis.

Failure policy (design §20): if Redis is unavailable, policies marked ``fail_closed`` (auth
endpoints) deny with 503; others fall back to a per-process token bucket.
"""

from __future__ import annotations

import hashlib
import math
import time
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.errors import DomainError, ErrorCode
from app.core.logging import get_logger

log = get_logger(__name__)

_GCRA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local emission = tonumber(ARGV[2])
local burst_tolerance = tonumber(ARGV[3])
local tat = tonumber(redis.call('GET', key) or now)
if tat < now then tat = now end
local allow_at = tat - burst_tolerance
if now < allow_at then
  return {0, tostring(allow_at - now)}
end
local new_tat = tat + emission
redis.call('SET', key, tostring(new_tat), 'PX', math.ceil(new_tat - now + emission))
return {1, tostring(math.max(0, burst_tolerance - (new_tat - now)))}
"""


@dataclass(frozen=True)
class Policy:
    name: str
    limit: int  # requests ...
    period_s: int  # ... per period
    fail_closed: bool = False

    @property
    def emission_ms(self) -> float:
        return self.period_s * 1000 / self.limit


POLICIES: dict[str, Policy] = {
    p.name: p
    for p in (
        Policy("auth_login_ip", 20, 60, fail_closed=True),
        # Above the 10-failure lockout (REQ-AUTH-005), so the lockout is what users see; this is a backstop.
        Policy("auth_login_account", 30, 900, fail_closed=True),
        Policy("auth_mfa_challenge", 5, 300, fail_closed=True),
        Policy("auth_password_reset_ip", 5, 900, fail_closed=True),
        Policy("auth_password_reset_account", 3, 3600, fail_closed=True),
        Policy("auth_refresh_session", 30, 60, fail_closed=True),
        Policy("public_application_ip", 5, 3600, fail_closed=True),
        Policy("public_application_email", 3, 86_400, fail_closed=True),
        Policy("key_pairing_lookup", 10, 600, fail_closed=True),
        Policy("family_invite_user", 30, 3600, fail_closed=True),
        Policy("customer_link_claim", 10, 600, fail_closed=True),
        # REQ-CONS-008: at most 5 consent requests per partner user per family per day.
        Policy("consent_request_user_family", 5, 86_400, fail_closed=True),
        # Referral clicks (T-116): per visitor, so codes cannot be enumerated at a useful rate.
        # Open on Redis failure: a click is not a security decision, and the edge dedupes too.
        Policy("referral_click_visitor", 30, 600),
        Policy("referral_link_create_user", 20, 3600, fail_closed=True),
        Policy("general_user", 600, 60),
    )
}


@dataclass(frozen=True)
class Decision:
    allowed: bool
    retry_after_s: int
    remaining: int


class _LocalBucket:
    """Fallback limiter for fail-open policies when Redis is unreachable (per process only)."""

    def __init__(self) -> None:
        self._tat: dict[str, float] = {}

    def check(self, key: str, policy: Policy) -> Decision:
        now = time.monotonic() * 1000
        tolerance = policy.emission_ms * (policy.limit - 1)
        tat = max(self._tat.get(key, now), now)
        if now < tat - tolerance:
            return Decision(False, math.ceil((tat - tolerance - now) / 1000), 0)
        self._tat[key] = tat + policy.emission_ms
        if len(self._tat) > 100_000:
            self._tat.clear()
        return Decision(True, 0, 0)


class RateLimiter:
    def __init__(self, redis: Redis | None) -> None:
        self._redis = redis
        self._local = _LocalBucket()
        self._script = redis.register_script(_GCRA) if redis is not None else None

    async def check(self, policy_name: str, identifier: str) -> Decision:
        policy = POLICIES[policy_name]
        key = f"rl:{policy.name}:{hashlib.sha256(identifier.encode()).hexdigest()[:32]}"
        if self._script is None:
            return self._unavailable(policy, key)
        try:
            now_ms = time.time() * 1000
            allowed, value = await self._script(
                keys=[key], args=[now_ms, policy.emission_ms, policy.emission_ms * (policy.limit - 1)]
            )
        except (RedisError, OSError):
            log.warning("rate_limiter_unavailable", policy=policy.name)
            return self._unavailable(policy, key)
        if int(allowed) == 1:
            return Decision(True, 0, int(float(value) / policy.emission_ms))
        return Decision(False, max(1, math.ceil(float(value) / 1000)), 0)

    def _unavailable(self, policy: Policy, key: str) -> Decision:
        if policy.fail_closed:
            raise DomainError(ErrorCode.SERVICE_UNAVAILABLE)
        return self._local.check(key, policy)

    async def enforce(self, policy_name: str, identifier: str) -> None:
        decision = await self.check(policy_name, identifier)
        if not decision.allowed:
            raise DomainError(ErrorCode.RATE_LIMITED, headers={"Retry-After": str(decision.retry_after_s)})
