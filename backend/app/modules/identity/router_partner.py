"""Partner authentication and session endpoints (design §13.3). Mounted at /api/v1/partner."""

from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Cookie, Header, Request, Response, status
from sqlalchemy import select

from app.authz.context import AuthContext
from app.authz.guards import public, request_meta, services_of, session
from app.core.errors import DomainError, ErrorCode
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.identity import schemas as s
from app.modules.identity.models import PartnerSession
from app.modules.identity.service import IdentityService, IssuedSession
from app.modules.organisations.models import Organisation
from app.modules.team.models import PartnerUser

router = APIRouter(prefix="/partner", tags=["auth"])

REFRESH_COOKIE = "tj_rt"
CSRF_COOKIE = "tj_csrf"
DEVICE_COOKIE = "tj_dev"
AUTH_PATH = "/api/v1/partner/auth"
DEVICE_COOKIE_MAX_AGE = 365 * 24 * 3600


def _identity(request: Request) -> IdentityService:
    svc: Any = services_of(request)
    identity: IdentityService = svc.identity
    return identity


def _set_session_cookies(request: Request, response: Response, issued: IssuedSession) -> None:
    settings = _identity(request).settings
    response.set_cookie(
        REFRESH_COOKIE,
        issued.refresh_token,
        max_age=settings.session_absolute_ttl_s,
        path=AUTH_PATH,
        secure=True,
        httponly=True,
        samesite="strict",
    )
    # Double-submit CSRF token: readable by the SPA, echoed back in X-CSRF-Token (REQ-SEC-005).
    response.set_cookie(
        CSRF_COOKIE,
        issued.csrf_token,
        max_age=settings.session_absolute_ttl_s,
        path="/",
        secure=True,
        httponly=False,
        samesite="strict",
    )
    if issued.device_cookie:
        response.set_cookie(
            DEVICE_COOKIE,
            issued.device_cookie,
            max_age=DEVICE_COOKIE_MAX_AGE,
            path=AUTH_PATH,
            secure=True,
            httponly=True,
            samesite="strict",
        )


def _clear_session_cookies(response: Response) -> None:
    response.delete_cookie(REFRESH_COOKIE, path=AUTH_PATH, secure=True, httponly=True, samesite="strict")
    response.delete_cookie(CSRF_COOKIE, path="/", secure=True, samesite="strict")


def _check_csrf(cookie: str | None, header: str | None) -> None:
    if not cookie or not header or not secrets.compare_digest(cookie, header):
        raise DomainError(ErrorCode.AUTH_CSRF_FAILED)


def _token_response(issued: IssuedSession) -> s.TokenResponse:
    return s.TokenResponse(
        access_token=issued.access_token,
        expires_in=issued.expires_in,
        session_id=encode_id(Prefix.SESSION, issued.session_id),
        mfa_enrolment_required=issued.mfa_enrolment_required,
    )


# ---------------------------------------------------------------- login and MFA


@router.post("/auth/login", dependencies=[public])
async def login(
    body: s.LoginRequest,
    request: Request,
    response: Response,
    device: Annotated[str | None, Cookie(alias=DEVICE_COOKIE)] = None,
) -> s.LoginResponse:
    identity = _identity(request)
    outcome = await identity.login(str(body.email), body.password, request_meta(request), device)
    if outcome.session is not None:
        _set_session_cookies(request, response, outcome.session)
        return s.LoginResponse(
            mfa_required=False,
            access_token=outcome.session.access_token,
            token_type="Bearer",  # noqa: S106 - OAuth token type, not a secret
            expires_in=outcome.session.expires_in,
            session_id=encode_id(Prefix.SESSION, outcome.session.session_id),
            mfa_enrolment_required=True,
        )
    return s.LoginResponse(
        mfa_required=True,
        challenge_id=outcome.challenge_token,
        methods=list(outcome.methods),
        expires_in=identity.settings.mfa_challenge_ttl_s,
    )


@router.post("/auth/mfa/verify", dependencies=[public])
async def verify_mfa(
    body: s.MfaVerifyRequest,
    request: Request,
    response: Response,
    device: Annotated[str | None, Cookie(alias=DEVICE_COOKIE)] = None,
) -> s.TokenResponse:
    issued = await _identity(request).verify_mfa(
        body.challenge_id, body.method, body.code, request_meta(request), device
    )
    _set_session_cookies(request, response, issued)
    return _token_response(issued)


@router.post("/auth/refresh", dependencies=[public])
async def refresh(
    request: Request,
    response: Response,
    refresh_token: Annotated[str | None, Cookie(alias=REFRESH_COOKIE)] = None,
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    csrf_header: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> s.TokenResponse:
    _check_csrf(csrf_cookie, csrf_header)
    try:
        issued = await _identity(request).refresh(refresh_token, request_meta(request))
    except DomainError as exc:
        if exc.code in (ErrorCode.AUTH_SESSION_EXPIRED, ErrorCode.AUTH_SESSION_REVOKED):
            exc.headers["Set-Cookie"] = (
                f"{REFRESH_COOKIE}=; Max-Age=0; Path={AUTH_PATH}; Secure; HttpOnly; SameSite=Strict"
            )
        raise
    _set_session_cookies(request, response, issued)
    return _token_response(issued)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[public])
async def logout(
    request: Request,
    response: Response,
    refresh_token: Annotated[str | None, Cookie(alias=REFRESH_COOKIE)] = None,
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    csrf_header: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> None:
    _check_csrf(csrf_cookie, csrf_header)
    await _identity(request).logout(refresh_token, request_meta(request))
    _clear_session_cookies(response)


@router.post("/auth/step-up")
async def step_up(body: s.StepUpRequest, request: Request, ctx: AuthContext = session()) -> s.StepUpResponse:
    identity = _identity(request)
    at = await identity.step_up(ctx, body.method, body.code)
    return s.StepUpResponse(step_up_valid_until=at + timedelta(seconds=identity.settings.step_up_max_age_s))


@router.post("/auth/mfa/totp/enroll")
async def totp_enroll(
    request: Request, ctx: AuthContext = session(allow_enrolment=True)
) -> s.TotpEnrolResponse:
    enrolment = await _identity(request).start_totp_enrolment(ctx)
    return s.TotpEnrolResponse(
        factor_id=encode_id(Prefix.MFA_FACTOR, enrolment.factor_id),
        secret=enrolment.secret,
        otpauth_uri=enrolment.otpauth_uri,
    )


@router.post("/auth/mfa/totp/confirm")
async def totp_confirm(
    body: s.TotpConfirmRequest, request: Request, ctx: AuthContext = session(allow_enrolment=True)
) -> s.TotpConfirmResponse:
    factor_id = decode_id(Prefix.MFA_FACTOR, body.factor_id)
    if factor_id is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    confirmed = await _identity(request).confirm_totp_enrolment(ctx, factor_id, body.code)
    return s.TotpConfirmResponse(recovery_codes=confirmed.recovery_codes)


# ---------------------------------------------------------------- sessions


@router.get("/auth/sessions")
async def list_sessions(request: Request, ctx: AuthContext = session()) -> s.SessionList:
    rows = await _identity(request).list_sessions(ctx)
    return s.SessionList(
        data=[
            s.SessionOut(
                id=encode_id(Prefix.SESSION, r.id),
                device_label=r.device_label,
                ip_prefix=str(r.ip_prefix) if r.ip_prefix else None,
                created_at=r.created_at,
                last_seen_at=r.last_seen_at,
                current=r.id == ctx.session_id,
            )
            for r in rows
        ]
    )


@router.delete("/auth/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(session_id: str, request: Request, ctx: AuthContext = session()) -> None:
    target = decode_id(Prefix.SESSION, session_id)
    if target is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    await _identity(request).revoke_own_session(ctx, target)


# ---------------------------------------------------------------- passwords and invitations


@router.post("/auth/password/forgot", status_code=status.HTTP_202_ACCEPTED, dependencies=[public])
async def forgot_password(body: s.ForgotPasswordRequest, request: Request) -> None:
    await _identity(request).forgot_password(str(body.email), request_meta(request))


@router.post("/auth/password/reset", status_code=status.HTTP_204_NO_CONTENT, dependencies=[public])
async def reset_password(body: s.ResetPasswordRequest, request: Request) -> None:
    await _identity(request).reset_password(body.token, body.password, request_meta(request))


@router.post("/auth/invitations/accept", status_code=status.HTTP_204_NO_CONTENT, dependencies=[public])
async def accept_invitation(body: s.AcceptInvitationRequest, request: Request) -> None:
    await _identity(request).accept_invitation(
        body.token, body.full_name, body.password, request_meta(request)
    )


# ---------------------------------------------------------------- me


@router.get("/me")
async def me(request: Request, ctx: AuthContext = session(allow_enrolment=True)) -> s.MeResponse:
    svc: Any = services_of(request)
    principal = await svc.pdp.principal(ctx)
    async with svc.db.transaction(ctx.rls) as tx:
        user = (await tx.execute(select(PartnerUser).where(PartnerUser.id == ctx.user_id))).scalar_one()
        org = (await tx.execute(select(Organisation).where(Organisation.id == ctx.org_id))).scalar_one()
        idle_timeout = (
            await tx.execute(select(PartnerSession.idle_timeout_s).where(PartnerSession.id == ctx.session_id))
        ).scalar_one()
    step_until = (
        ctx.step_up_at + timedelta(seconds=svc.settings.step_up_max_age_s) if ctx.step_up_at else None
    )
    capabilities = [] if ctx.mfa_enrolment_only else sorted(c.value for c in principal.capabilities)
    return s.MeResponse(
        id=encode_id(Prefix.USER, user.id),
        full_name=user.full_name,
        email=user.email,
        organisation=s.OrganisationOut(
            id=encode_id(Prefix.ORGANISATION, org.id), display_name=org.display_name, status=org.status
        ),
        roles=[s.RoleOut(code=r.role_code, scope_type=r.scope_type) for r in principal.roles],
        capabilities=capabilities,
        session=s.MeSessionOut(
            id=encode_id(Prefix.SESSION, ctx.session_id),
            idle_timeout_s=idle_timeout,
            mfa_enrolment_required=ctx.mfa_enrolment_only,
            step_up_valid_until=step_until,
            device_id=encode_id(Prefix.DEVICE, ctx.device_id) if ctx.device_id else None,
        ),
    )
