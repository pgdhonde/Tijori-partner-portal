"""M1 identity end-to-end tests against real PostgreSQL (T-033–T-041, T-045)."""

from __future__ import annotations

import base64
import uuid
from datetime import timedelta
from typing import Any

import orjson
import pytest
import time_machine
from sqlalchemy import text

from app.bootstrap import Services
from app.core.clock import utcnow
from app.core.config import Surface
from app.core.db import RlsContext
from tests.support.factories import SeedUser, create_org, create_user, set_org_status

pytestmark = pytest.mark.usefixtures("clean_db")
Client = Any  # httpx2.AsyncClient


async def login(client: Client, user: SeedUser, *, password: str | None = None) -> Any:
    return await client.post(
        "/api/v1/partner/auth/login", json={"email": user.email, "password": password or user.password}
    )


async def full_login(client: Client, user: SeedUser, *, step: int = 0) -> dict[str, Any]:
    """``step`` picks a later TOTP time step: each code is single-use, so a second login inside
    the same 30 s window must use the next step (accepted within the ±1 drift window)."""
    first = await login(client, user)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["mfa_required"] is True
    second = await client.post(
        "/api/v1/partner/auth/mfa/verify",
        json={"challenge_id": body["challenge_id"], "method": "TOTP", "code": user.totp_now(step)},
    )
    assert second.status_code == 200, second.text
    return dict(second.json())


def bearer(tokens: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def csrf_headers(client: Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("tj_csrf", path="/") or ""}


async def audit_types(services: Services, org_id: uuid.UUID) -> list[str]:
    async with services.db.transaction(RlsContext(Surface.PARTNER, org_id)) as s:
        return list(
            (
                await s.execute(text("SELECT event_type FROM partner_audit_events ORDER BY occurred_at"))
            ).scalars()
        )


@pytest.fixture
async def org(services: Services) -> uuid.UUID:
    return await create_org(services)


@pytest.fixture
async def advisor(services: Services, org: uuid.UUID) -> SeedUser:
    return await create_user(services, org, email="asha@firm.in")


# ======================================================================== login (T-033)


def _without_request_id(response: Any) -> dict[str, Any]:
    return {k: v for k, v in response.json().items() if k != "request_id"}


async def test_unknown_email_and_wrong_password_are_indistinguishable(
    client: Client, advisor: SeedUser
) -> None:
    unknown = await client.post(
        "/api/v1/partner/auth/login", json={"email": "nobody@firm.in", "password": "x" * 12}
    )
    wrong = await login(client, advisor, password="wrong password here")
    assert unknown.status_code == wrong.status_code == 401
    assert _without_request_id(unknown) == _without_request_id(wrong)
    assert unknown.json()["code"] == "AUTH_INVALID_CREDENTIALS"


async def test_password_alone_never_yields_tokens(client: Client, advisor: SeedUser) -> None:
    response = await login(client, advisor)
    body = response.json()
    assert body["mfa_required"] is True
    assert body["access_token"] is None
    assert "tj_rt" not in response.cookies


async def test_full_login_issues_tokens_and_secure_cookies(
    client: Client, advisor: SeedUser, services: Services
) -> None:
    first = await login(client, advisor)
    response = await client.post(
        "/api/v1/partner/auth/mfa/verify",
        json={"challenge_id": first.json()["challenge_id"], "method": "TOTP", "code": advisor.totp_now()},
    )
    assert response.status_code == 200
    cookies = response.headers.get_list("set-cookie")
    refresh = next(c for c in cookies if c.startswith("tj_rt="))
    for flag in ("HttpOnly", "Secure", "SameSite=strict", "Path=/api/v1/partner/auth"):
        assert flag.lower() in refresh.lower()
    me = await client.get("/api/v1/partner/me", headers=bearer(response.json()))
    assert me.status_code == 200
    body = me.json()
    assert body["email"] == advisor.email
    assert body["roles"] == [{"code": "ADVISOR", "scope_type": "ASSIGNED"}]
    assert "request.create" in body["capabilities"]
    assert "audit.read" not in body["capabilities"]
    assert "auth.login_succeeded" in await audit_types(services, advisor.org_id)


async def test_access_token_carries_identity_claims_only(client: Client, advisor: SeedUser) -> None:
    tokens = await full_login(client, advisor)
    payload = tokens["access_token"].split(".")[1]
    claims = orjson.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    assert set(claims) == {"iss", "aud", "sub", "sid", "org", "iat", "nbf", "exp", "jti"}
    assert claims["aud"] == "partner"


async def test_unverified_email_blocked_after_correct_password(
    client: Client, services: Services, org: uuid.UUID
) -> None:
    user = await create_user(services, org, email="new@firm.in", verified=False)
    assert (await login(client, user)).json()["code"] == "AUTH_EMAIL_UNVERIFIED"
    assert (await login(client, user, password="wrong password!!")).json()[
        "code"
    ] == "AUTH_INVALID_CREDENTIALS"


async def test_progressive_delay_then_lockout(client: Client, advisor: SeedUser, email: Any) -> None:
    with time_machine.travel(utcnow(), tick=False) as clock:
        codes = []
        for _ in range(10):
            response = await login(client, advisor, password="definitely wrong")
            codes.append(response.json()["code"])
            if response.status_code == 429:
                clock.shift(int(response.headers["retry-after"]))
                response = await login(client, advisor, password="definitely wrong")
                codes[-1] = response.json()["code"]
        assert codes[:5] == ["AUTH_INVALID_CREDENTIALS"] * 5
        locked = await login(client, advisor)  # even the right password is refused while locked
        assert locked.status_code == 403
        assert locked.json()["code"] == "AUTH_ACCOUNT_LOCKED"
        assert email.last_to(advisor.email).template == "account_locked"
        clock.shift(timedelta(minutes=31))
        assert (await login(client, advisor)).status_code == 200


async def test_login_fails_closed_when_redis_is_down(
    client: Client, advisor: SeedUser, services: Services
) -> None:
    from redis.asyncio import Redis  # noqa: PLC0415

    from app.core.rate_limit import RateLimiter  # noqa: PLC0415

    dead = Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.2, socket_timeout=0.2)
    services.identity.limiter = RateLimiter(dead)
    response = await login(client, advisor)
    assert response.status_code == 503
    assert response.json()["code"] == "SERVICE_UNAVAILABLE"
    await dead.aclose()


# ======================================================================== MFA (T-034)


async def test_wrong_totp_code_rejected_and_counted(client: Client, advisor: SeedUser) -> None:
    challenge = (await login(client, advisor)).json()["challenge_id"]
    wrong = str((int(advisor.totp_now()) + 1) % 1_000_000).zfill(6)
    for _ in range(5):
        r = await client.post(
            "/api/v1/partner/auth/mfa/verify",
            json={"challenge_id": challenge, "method": "TOTP", "code": wrong},
        )
        assert r.json()["code"] in ("AUTH_MFA_INVALID", "RATE_LIMITED")
    # The challenge is now exhausted even for the right code.
    r = await client.post(
        "/api/v1/partner/auth/mfa/verify",
        json={"challenge_id": challenge, "method": "TOTP", "code": advisor.totp_now()},
    )
    assert r.json()["code"] in ("AUTH_CHALLENGE_EXPIRED", "RATE_LIMITED")


async def test_totp_code_cannot_be_replayed(client: Client, advisor: SeedUser) -> None:
    code = advisor.totp_now()
    for expected in (200, 401):
        challenge = (await login(client, advisor)).json()["challenge_id"]
        r = await client.post(
            "/api/v1/partner/auth/mfa/verify",
            json={"challenge_id": challenge, "method": "TOTP", "code": code},
        )
        assert r.status_code == expected
    assert r.json()["code"] == "AUTH_MFA_INVALID"


async def test_challenge_is_single_use_and_expires(client: Client, advisor: SeedUser) -> None:
    challenge = (await login(client, advisor)).json()["challenge_id"]
    ok = await client.post(
        "/api/v1/partner/auth/mfa/verify",
        json={"challenge_id": challenge, "method": "TOTP", "code": advisor.totp_now()},
    )
    assert ok.status_code == 200
    again = await client.post(
        "/api/v1/partner/auth/mfa/verify",
        json={"challenge_id": challenge, "method": "TOTP", "code": advisor.totp_now(1)},
    )
    assert again.json()["code"] == "AUTH_CHALLENGE_EXPIRED"

    challenge = (await login(client, advisor)).json()["challenge_id"]
    with time_machine.travel(utcnow() + timedelta(minutes=6), tick=False):
        late = await client.post(
            "/api/v1/partner/auth/mfa/verify",
            json={"challenge_id": challenge, "method": "TOTP", "code": advisor.totp_now()},
        )
    assert late.json()["code"] == "AUTH_CHALLENGE_EXPIRED"


@pytest.mark.parametrize("tamper", ["org", "row", "garbage"])
async def test_tampered_challenge_rejected(client: Client, advisor: SeedUser, tamper: str) -> None:
    challenge = (await login(client, advisor)).json()["challenge_id"]
    head, body = challenge.split(".")
    raw = bytearray(base64.urlsafe_b64decode(body + "=="))
    if tamper == "org":
        raw[0] ^= 1
    elif tamper == "row":
        raw[20] ^= 1
    forged = (
        f"{head}.{base64.urlsafe_b64encode(bytes(raw)).rstrip(b'=').decode()}"
        if tamper != "garbage"
        else "chl1.xyz"
    )
    r = await client.post(
        "/api/v1/partner/auth/mfa/verify",
        json={"challenge_id": forged, "method": "TOTP", "code": advisor.totp_now()},
    )
    assert r.json()["code"] in ("AUTH_CHALLENGE_EXPIRED", "VALIDATION_FAILED")


async def test_recovery_code_works_exactly_once(client: Client, services: Services, org: uuid.UUID) -> None:
    user = await create_user(services, org, email="rc@firm.in", recovery_codes=["ABCDE-FGHJK", "LMNPQ-RSTUV"])
    for expected in (200, 401):
        challenge = (await login(client, user)).json()["challenge_id"]
        r = await client.post(
            "/api/v1/partner/auth/mfa/verify",
            json={"challenge_id": challenge, "method": "RECOVERY_CODE", "code": "abcde fghjk"},
        )
        assert r.status_code == expected


async def test_user_without_mfa_gets_enrolment_only_session(
    client: Client, services: Services, org: uuid.UUID
) -> None:
    user = await create_user(services, org, email="fresh@firm.in", totp=False)
    first = await login(client, user)
    body = first.json()
    assert body["mfa_required"] is False
    assert body["mfa_enrolment_required"] is True
    headers = {"Authorization": f"Bearer {body['access_token']}"}

    me = await client.get("/api/v1/partner/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["capabilities"] == []
    blocked = await client.get("/api/v1/partner/auth/sessions", headers=headers)
    assert blocked.json()["code"] == "AUTH_MFA_ENROLMENT_REQUIRED"

    enrol = (await client.post("/api/v1/partner/auth/mfa/totp/enroll", headers=headers)).json()
    import pyotp  # noqa: PLC0415

    code = pyotp.TOTP(enrol["secret"]).now()
    bad = await client.post(
        "/api/v1/partner/auth/mfa/totp/confirm",
        headers=headers,
        json={"factor_id": enrol["factor_id"], "code": "000000" if code != "000000" else "111111"},
    )
    assert bad.json()["code"] == "AUTH_MFA_INVALID"
    done = await client.post(
        "/api/v1/partner/auth/mfa/totp/confirm",
        headers=headers,
        json={"factor_id": enrol["factor_id"], "code": code},
    )
    assert done.status_code == 200
    codes = done.json()["recovery_codes"]
    assert len(codes) == 10
    assert len(set(codes)) == 10
    assert (await client.get("/api/v1/partner/auth/sessions", headers=headers)).status_code == 200
    assert (
        "request.create" in (await client.get("/api/v1/partner/me", headers=headers)).json()["capabilities"]
    )


# ======================================================================== sessions and refresh (T-035, T-036, T-039)


async def test_refresh_rotates_and_reuse_kills_the_session(
    client: Client, advisor: SeedUser, services: Services
) -> None:
    tokens = await full_login(client, advisor)
    old_refresh = client.cookies.get("tj_rt", path="/api/v1/partner/auth")
    rotated = await client.post("/api/v1/partner/auth/refresh", headers=csrf_headers(client))
    assert rotated.status_code == 200
    assert client.cookies.get("tj_rt", path="/api/v1/partner/auth") != old_refresh
    assert (await client.get("/api/v1/partner/me", headers=bearer(rotated.json()))).status_code == 200

    # An attacker replays the stolen pre-rotation token.
    client.cookies.set("tj_rt", old_refresh, path="/api/v1/partner/auth")
    replay = await client.post("/api/v1/partner/auth/refresh", headers=csrf_headers(client))
    assert replay.json()["code"] == "AUTH_SESSION_REVOKED"
    for t in (tokens, rotated.json()):
        assert (await client.get("/api/v1/partner/me", headers=bearer(t))).json()[
            "code"
        ] == "AUTH_SESSION_REVOKED"
    assert "session.refresh_reuse_detected" in await audit_types(services, advisor.org_id)


async def test_refresh_and_logout_require_csrf(client: Client, advisor: SeedUser) -> None:
    await full_login(client, advisor)
    for path in ("/api/v1/partner/auth/refresh", "/api/v1/partner/auth/logout"):
        assert (await client.post(path)).json()["code"] == "AUTH_CSRF_FAILED"
        assert (await client.post(path, headers={"X-CSRF-Token": "forged"})).json()[
            "code"
        ] == "AUTH_CSRF_FAILED"


async def test_logout_revokes_unexpired_access_token(client: Client, advisor: SeedUser) -> None:
    tokens = await full_login(client, advisor)
    assert (await client.post("/api/v1/partner/auth/logout", headers=csrf_headers(client))).status_code == 204
    after = await client.get("/api/v1/partner/me", headers=bearer(tokens))
    assert after.json()["code"] == "AUTH_SESSION_REVOKED"


async def test_idle_and_absolute_timeouts(client: Client, advisor: SeedUser, services: Services) -> None:
    # Shortest allowed absolute lifetime (1 h) so the test needs a handful of steps, not 50.
    services.identity.settings = services.settings.model_copy(update={"session_absolute_ttl_s": 3600})
    start = utcnow()
    with time_machine.travel(start, tick=False) as clock:
        tokens = await full_login(client, advisor)
        clock.shift(timedelta(minutes=9))
        assert (await client.get("/api/v1/partner/me", headers=bearer(tokens))).status_code == 200
        clock.shift(timedelta(minutes=16))  # idle > 15 min; the token itself expired too, so refresh
        refresh = await client.post("/api/v1/partner/auth/refresh", headers=csrf_headers(client))
        assert refresh.json()["code"] == "AUTH_SESSION_EXPIRED"

    with time_machine.travel(start + timedelta(hours=1), tick=False) as clock:
        tokens = await full_login(client, advisor)
        for _ in range(8):  # active every 14 minutes, until the 1 h absolute limit
            clock.shift(timedelta(minutes=14))
            r = await client.post("/api/v1/partner/auth/refresh", headers=csrf_headers(client))
            if r.status_code != 200:
                break
            tokens = r.json()
            await client.get("/api/v1/partner/me", headers=bearer(tokens))
        assert r.json()["code"] == "AUTH_SESSION_EXPIRED"


async def test_user_can_list_and_revoke_own_sessions_only(
    client: Client, advisor: SeedUser, services: Services, org: uuid.UUID
) -> None:
    first = await full_login(client, advisor)
    second = await full_login(client, advisor, step=1)
    listed = (await client.get("/api/v1/partner/auth/sessions", headers=bearer(second))).json()["data"]
    assert len(listed) == 2
    assert sum(s["current"] for s in listed) == 1
    assert all(s["ip_prefix"] == "203.0.113.0/24" for s in listed)

    other = await create_user(services, org, email="other@firm.in")
    other_tokens = await full_login(client, other)
    revoke_other = await client.delete(
        f"/api/v1/partner/auth/sessions/{first['session_id']}", headers=bearer(other_tokens)
    )
    assert revoke_other.status_code == 404

    revoke = await client.delete(
        f"/api/v1/partner/auth/sessions/{first['session_id']}", headers=bearer(second)
    )
    assert revoke.status_code == 204
    assert (await client.get("/api/v1/partner/me", headers=bearer(first))).json()[
        "code"
    ] == "AUTH_SESSION_REVOKED"
    assert (await client.get("/api/v1/partner/me", headers=bearer(second))).status_code == 200


async def test_disabled_user_loses_access_immediately(
    client: Client, advisor: SeedUser, services: Services
) -> None:
    tokens = await full_login(client, advisor)
    async with services.db.transaction(RlsContext(Surface.PARTNER, advisor.org_id)) as s:
        await s.execute(
            text("UPDATE partner_users SET status = 'DISABLED' WHERE id = :id"), {"id": advisor.id}
        )
    assert (await client.get("/api/v1/partner/me", headers=bearer(tokens))).json()[
        "code"
    ] == "AUTH_SESSION_REVOKED"


# ======================================================================== token validation


async def test_wrong_audience_and_forged_tokens_rejected(
    client: Client, advisor: SeedUser, services: Services
) -> None:
    tokens = await full_login(client, advisor)
    claims = services.jwt.verify(tokens["access_token"], audience="partner", now=utcnow())
    for audience in ("customer", "admin"):
        foreign = services.jwt.issue(
            user_id=claims.user_id,
            session_id=claims.session_id,
            org_id=claims.org_id,
            audience=audience,
            now=utcnow(),
            ttl=timedelta(minutes=5),
        )
        assert (
            await client.get("/api/v1/partner/me", headers={"Authorization": f"Bearer {foreign}"})
        ).status_code == 401
    head, payload, sig = tokens["access_token"].split(".")
    data = orjson.loads(base64.urlsafe_b64decode(payload + "=="))
    data["org"] = str(uuid.uuid4())
    forged_payload = base64.urlsafe_b64encode(orjson.dumps(data)).rstrip(b"=").decode()
    forged = f"{head}.{forged_payload}.{sig}"
    assert (await client.get("/api/v1/partner/me", headers={"Authorization": f"Bearer {forged}"})).json()[
        "code"
    ] == "AUTH_REQUIRED"
    none_alg = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode()
    assert (
        await client.get("/api/v1/partner/me", headers={"Authorization": f"Bearer {none_alg}.{payload}."})
    ).status_code == 401
    assert (await client.get("/api/v1/partner/me")).json()["code"] == "AUTH_REQUIRED"


# ======================================================================== step-up and org gating (T-038, T-045)


async def test_step_up(client: Client, advisor: SeedUser) -> None:
    with time_machine.travel(utcnow(), tick=False) as clock:
        tokens = await full_login(client, advisor)
        clock.shift(timedelta(minutes=6))
        assert (await client.get("/api/v1/partner/me", headers=bearer(tokens))).json()["session"][
            "step_up_valid_until"
        ] < utcnow().isoformat()
        r = await client.post(
            "/api/v1/partner/auth/step-up",
            headers=bearer(tokens),
            json={"method": "TOTP", "code": advisor.totp_now()},
        )
        assert r.status_code == 200
        until = (await client.get("/api/v1/partner/me", headers=bearer(tokens))).json()["session"][
            "step_up_valid_until"
        ]
        assert until > utcnow().isoformat()


async def test_pdp_gating(services: Services, org: uuid.UUID) -> None:
    from app.authz.capabilities import Capability  # noqa: PLC0415
    from app.core.errors import ErrorCode  # noqa: PLC0415

    owner = await create_user(services, org, email="owner@firm.in", roles=(("PARTNER_OWNER", "ORG", None),))
    viewer = await create_user(services, org, email="viewer@firm.in", roles=(("VIEWER", "ASSIGNED", None),))

    async def principal(u: SeedUser, step_up_minutes_ago: float | None = 0) -> Any:
        from app.authz.context import AuthContext  # noqa: PLC0415

        async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
            org_row = (await s.execute(text("SELECT status, authz_version FROM partner_organisations"))).one()
        ctx = AuthContext(
            user_id=u.id,
            org_id=org,
            session_id=uuid.uuid4(),
            device_id=None,
            user_status="ACTIVE",
            org_status=org_row.status,
            user_authz_version=1,
            org_authz_version=org_row.authz_version,
            mfa_enrolment_only=False,
            step_up_at=None
            if step_up_minutes_ago is None
            else utcnow() - timedelta(minutes=step_up_minutes_ago),
            risk_score=0,
        )
        return await services.pdp.principal(ctx)

    pdp = services.pdp
    assert pdp.check(await principal(viewer), Capability.REQUEST_READ) is None
    assert pdp.check(await principal(viewer), Capability.REQUEST_CREATE) is ErrorCode.AUTHZ_FORBIDDEN
    assert pdp.check(await principal(owner), Capability.ROLE_ASSIGN) is None
    assert pdp.check(await principal(owner, 10), Capability.ROLE_ASSIGN) is ErrorCode.AUTH_STEP_UP_REQUIRED
    assert pdp.check(await principal(owner, None), Capability.AUDIT_EXPORT) is ErrorCode.AUTH_STEP_UP_REQUIRED

    await set_org_status(services, org, "SUSPENDED")
    assert pdp.check(await principal(owner), Capability.FAMILY_READ) is ErrorCode.ORG_NOT_ACTIVE
    assert pdp.check(await principal(owner), Capability.AUDIT_READ) is None  # compliance allow-list
    await set_org_status(services, org, "DRAFT")
    assert pdp.check(await principal(owner), Capability.ORG_UPDATE) is None
    assert pdp.check(await principal(owner), Capability.FAMILY_READ) is ErrorCode.ORG_NOT_ACTIVE
    await set_org_status(services, org, "TERMINATED")
    assert pdp.check(await principal(owner), Capability.AUDIT_READ) is ErrorCode.ORG_NOT_ACTIVE
    assert pdp.check(await principal(owner), Capability.AUDIT_EXPORT) is None


async def test_pdp_fails_closed_on_database_error(services: Services, org: uuid.UUID) -> None:
    from app.authz.context import AuthContext  # noqa: PLC0415
    from app.core.errors import DomainError, ErrorCode  # noqa: PLC0415

    await services.db.dispose()
    services.pdp._db = type(services.db)("postgresql+asyncpg://nobody:x@127.0.0.1:1/none", use_null_pool=True)
    ctx = AuthContext(
        user_id=uuid.uuid4(),
        org_id=org,
        session_id=uuid.uuid4(),
        device_id=None,
        user_status="ACTIVE",
        org_status="ACTIVE",
        user_authz_version=1,
        org_authz_version=1,
        mfa_enrolment_only=False,
        step_up_at=None,
        risk_score=0,
    )
    with pytest.raises(DomainError) as caught:
        await services.pdp.principal(ctx)
    assert caught.value.code is ErrorCode.SERVICE_UNAVAILABLE


async def test_partner_app_guards_every_route(client: Client) -> None:
    app = client._transport.app
    assert app.state.guarded_route_count >= 13


def test_unguarded_route_prevents_startup() -> None:
    from fastapi import APIRouter, FastAPI  # noqa: PLC0415

    from app.authz.guards import assert_routes_guarded  # noqa: PLC0415

    app = FastAPI()
    router = APIRouter()

    @router.get("/api/v1/partner/oops")
    async def oops() -> None:
        return None

    app.include_router(router)
    with pytest.raises(RuntimeError, match="unguarded"):
        assert_routes_guarded(app.routes)


# ======================================================================== password reset and invitations (T-041)


async def test_password_reset_flow(client: Client, advisor: SeedUser, email: Any) -> None:
    tokens = await full_login(client, advisor)
    for address in (advisor.email, "nobody@firm.in"):
        r = await client.post("/api/v1/partner/auth/password/forgot", json={"email": address})
        assert r.status_code == 202
    assert [m.to for m in email.sent] == [advisor.email]
    token = email.last_to(advisor.email).params["link"].split("#token=")[1]

    weak = await client.post(
        "/api/v1/partner/auth/password/reset", json={"token": token, "password": "password1234"}
    )
    assert weak.json()["errors"][0]["code"] == "too_weak"
    new_password = "a much better passphrase for 2026"
    ok = await client.post(
        "/api/v1/partner/auth/password/reset", json={"token": token, "password": new_password}
    )
    assert ok.status_code == 204
    again = await client.post(
        "/api/v1/partner/auth/password/reset", json={"token": token, "password": new_password}
    )
    assert again.json()["code"] == "AUTH_TOKEN_INVALID"
    assert (await client.get("/api/v1/partner/me", headers=bearer(tokens))).json()[
        "code"
    ] == "AUTH_SESSION_REVOKED"
    assert (await login(client, advisor, password=new_password)).status_code == 200


async def test_invitation_acceptance_verifies_email_and_activates(
    client: Client, services: Services, org: uuid.UUID
) -> None:
    invited = await create_user(
        services, org, email="invitee@firm.in", status="INVITED", verified=False, totp=False
    )
    async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        from app.modules.identity.models import EmailTokenPurpose  # noqa: PLC0415
        from app.modules.team.models import PartnerUser  # noqa: PLC0415

        user = await s.get(PartnerUser, invited.id)
        assert user is not None
        token = await services.identity.issue_email_token(
            s, user, EmailTokenPurpose.INVITATION, timedelta(days=7)
        )
    password = "invited user strong passphrase"
    r = await client.post(
        "/api/v1/partner/auth/invitations/accept",
        json={"token": token, "full_name": "Invitee Rao", "password": password},
    )
    assert r.status_code == 204
    first = await client.post(
        "/api/v1/partner/auth/login", json={"email": invited.email, "password": password}
    )
    assert first.json()["mfa_enrolment_required"] is True


async def test_validation_rejects_unknown_fields(client: Client) -> None:
    r = await client.post(
        "/api/v1/partner/auth/login",
        json={"email": "a@firm.in", "password": "x" * 12, "org_id": "org_x", "role": "OWNER"},
    )
    assert r.status_code == 422
    assert {e["field"] for e in r.json()["errors"]} == {"org_id", "role"}
