"""Identity service (T-033–T-036, T-038, T-039, T-041; design §6).

Rules that hold across every flow here:
* No tokens are issued until MFA succeeds; a user with no MFA factor gets an enrolment-only
  session that the PDP limits to MFA enrolment and logout (REQ-AUTH-001, REQ-AUTH-002).
* Failure bookkeeping (attempt counters, lockouts, refresh-reuse revocation) is committed before
  the error is raised, so a rejected request still leaves its trace.
* Unknown emails take the same code path and timing as wrong passwords (REQ-AUTH-004).
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result, ip_prefix
from app.authz.context import AuthContext
from app.core import events
from app.core.clock import utcnow
from app.core.config import Settings, Surface
from app.core.db import Database, RlsContext
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.ids import uuid7
from app.core.kms import FieldCipher
from app.core.rate_limit import RateLimiter
from app.modules.identity import mfa
from app.modules.identity.models import (
    AuthChallenge,
    ChallengePurpose,
    Device,
    EmailToken,
    EmailTokenPurpose,
    FactorType,
    MfaFactor,
    PartnerSession,
    RefreshToken,
    SessionStatus,
)
from app.modules.identity.passwords import PasswordService
from app.modules.identity.tokens import (
    CompoundToken,
    JwtKeys,
    new_compound,
    parse_compound,
    secret_matches,
)
from app.modules.onboarding.agreements import REACCEPTANCE_SQL
from app.modules.team.models import PartnerUser, UserStatus
from app.ports.email import EmailMessage, EmailSender

PROGRESSIVE_DELAY_AFTER = 5
LOCK_AFTER = 10
FAILURE_WINDOW = timedelta(minutes=15)
LOCK_DURATION = timedelta(minutes=30)
MAX_CHALLENGE_ATTEMPTS = 5
RESET_TOKEN_TTL = timedelta(minutes=30)
INVITATION_TTL = timedelta(days=7)
LAST_SEEN_WRITE_INTERVAL = timedelta(seconds=60)

KIND_CHALLENGE = "chl"
KIND_REFRESH = "rt"
KIND_EMAIL = "et"

# Session, user and organisation state for every authenticated request (T-036). Read from
# PostgreSQL each time, never cached, so revocations and status changes apply immediately.
_AUTH_QUERY = text(f"""
    SELECT s.status, s.last_seen_at, s.absolute_expires_at, s.idle_timeout_s, s.step_up_at,
           s.mfa_enrolment_only, s.device_id, s.risk_score,
           u.status AS user_status, u.authz_version AS user_authz_version,
           o.status AS org_status, o.authz_version AS org_authz_version,
           {REACCEPTANCE_SQL} AS agreement_required
    FROM partner_sessions s
    JOIN partner_users u ON u.id = s.user_id
    JOIN partner_organisations o ON o.id = u.org_id
    WHERE s.id = :sid AND s.user_id = :uid
""")  # noqa: S608 - interpolates a module constant only


@dataclass(frozen=True)
class IssuedSession:
    access_token: str
    expires_in: int
    session_id: uuid.UUID
    refresh_token: str
    csrf_token: str
    device_cookie: str | None
    mfa_enrolment_required: bool


@dataclass(frozen=True)
class LoginOutcome:
    challenge_token: str | None = None
    methods: tuple[str, ...] = ()
    session: IssuedSession | None = None


@dataclass(frozen=True)
class TotpEnrolment:
    factor_id: uuid.UUID
    secret: str
    otpauth_uri: str


@dataclass(frozen=True)
class EnrolmentConfirmed:
    recovery_codes: list[str] = field(default_factory=list)


def _user_entry(user: PartnerUser, event_type: str, action: str, result: str, **kwargs: Any) -> AuditEntry:
    return AuditEntry(
        event_type, action, result, ActorType.PARTNER_USER, actor_id=user.id, org_id=user.org_id, **kwargs
    )


class _DeferredError(Exception):
    """Carries an error out of a transaction that must still commit (attempt counters etc.)."""

    def __init__(self, error: DomainError) -> None:
        self.error = error


class IdentityService:
    def __init__(
        self,
        *,
        settings: Settings,
        db: Database,
        passwords: PasswordService,
        jwt_keys: JwtKeys,
        cipher: FieldCipher,
        audit: AuditWriter,
        limiter: RateLimiter,
        email: EmailSender,
        recovery: mfa.RecoveryCodeHasher,
    ) -> None:
        self.settings = settings
        self.db = db
        self.passwords = passwords
        self.jwt = jwt_keys
        self.cipher = cipher
        self.audit = audit
        self.limiter = limiter
        self.email = email
        self.recovery = recovery

    # ================================================================ login (T-033)

    async def login(
        self, email: str, password: str, meta: RequestMeta, device_cookie: str | None
    ) -> LoginOutcome:
        await self.limiter.enforce("auth_login_ip", meta.ip or "unknown")
        await self.limiter.enforce("auth_login_account", email.lower())
        now = utcnow()

        async with self.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
            row = (
                (await s.execute(text("SELECT * FROM auth_find_login(:e)"), {"e": email})).mappings().first()
            )
        if row is None:
            self.passwords.verify_dummy(password)
            await self.audit.record_denial(
                AuditEntry(
                    "auth.login_failed",
                    "login",
                    Result.DENIED,
                    ActorType.ANONYMOUS,
                    reason_code="UNKNOWN_ACCOUNT",
                ),
                meta,
            )
            raise DomainError(ErrorCode.AUTH_INVALID_CREDENTIALS)

        org_id, user_id = row["org_id"], row["user_id"]
        deferred: _DeferredError | None = None
        async with self.db.transaction(RlsContext(Surface.PARTNER, org_id)) as s:
            try:
                user = (
                    await s.execute(select(PartnerUser).where(PartnerUser.id == user_id).with_for_update())
                ).scalar_one()
                return await self._login_locked(
                    s, user, password=password, meta=meta, device_cookie=device_cookie, now=now
                )
            except _DeferredError as caught:
                deferred = caught  # commit the bookkeeping, then fail
        if deferred is not None:
            raise deferred.error
        raise AssertionError("unreachable")  # pragma: no cover

    async def _login_locked(
        self,
        s: AsyncSession,
        user: PartnerUser,
        *,
        password: str,
        meta: RequestMeta,
        device_cookie: str | None,
        now: datetime,
    ) -> LoginOutcome:

        if (user.locked_until is not None and user.locked_until > now) or user.status == UserStatus.LOCKED:
            self.passwords.verify_dummy(password)
            await self.audit.record(
                s, _user_entry(user, "auth.login_failed", "login", Result.DENIED, reason_code="LOCKED"), meta
            )
            raise _DeferredError(DomainError(ErrorCode.AUTH_ACCOUNT_LOCKED))

        recent = user.last_failed_login_at is not None and now - user.last_failed_login_at < FAILURE_WINDOW
        failures = user.failed_login_count if recent else 0
        if failures >= PROGRESSIVE_DELAY_AFTER and user.last_failed_login_at is not None:
            wait = timedelta(seconds=min(30, 2 ** (failures - PROGRESSIVE_DELAY_AFTER + 1)))
            if now < user.last_failed_login_at + wait:
                retry = max(1, int((user.last_failed_login_at + wait - now).total_seconds()) + 1)
                raise _DeferredError(DomainError(ErrorCode.RATE_LIMITED, headers={"Retry-After": str(retry)}))

        if not self.passwords.verify(user.password_hash, password) or user.status in (
            UserStatus.DISABLED,
            UserStatus.OFFBOARDED,
            UserStatus.INVITED,
        ):
            user.failed_login_count = failures + 1
            user.last_failed_login_at = now
            reason = "BAD_PASSWORD"
            if user.failed_login_count >= LOCK_AFTER:
                user.locked_until = now + LOCK_DURATION
                reason = "LOCKED_OUT"
                await self.email.send(EmailMessage(user.email, "account_locked", {"minutes": "30"}))
            await self.audit.record(
                s, _user_entry(user, "auth.login_failed", "login", Result.DENIED, reason_code=reason), meta
            )
            raise _DeferredError(DomainError(ErrorCode.AUTH_INVALID_CREDENTIALS))

        if user.email_verified_at is None:
            raise _DeferredError(DomainError(ErrorCode.AUTH_EMAIL_UNVERIFIED))

        prior_failures = failures
        user.failed_login_count, user.last_failed_login_at, user.locked_until = 0, None, None
        if user.password_hash and self.passwords.needs_rehash(user.password_hash):
            user.password_hash = self.passwords.hash(password)

        device = await self._find_device(s, user, device_cookie)
        risk = (30 if device is None else 0) + (20 if prior_failures >= 3 else 0)
        factors = await self._confirmed_factors(s, user.id)

        if not factors:
            issued = await self._create_session(
                s,
                user,
                meta=meta,
                device=device,
                device_cookie=device_cookie,
                now=now,
                risk=risk,
                enrolment_only=True,
            )
            await self.audit.record(
                s,
                _user_entry(
                    user,
                    "auth.login_succeeded",
                    "login",
                    Result.ALLOWED,
                    risk_score=risk,
                    session_id=issued.session_id,
                    details={"mfa_enrolment": True},
                ),
                meta,
            )
            return LoginOutcome(session=issued)

        challenge = new_compound(KIND_CHALLENGE, user.org_id)
        s.add(
            AuthChallenge(
                id=challenge.row_id,
                org_id=user.org_id,
                user_id=user.id,
                purpose=ChallengePurpose.LOGIN_MFA,
                secret_hash=challenge.secret_hash,
                risk_score=risk,
                created_at=now,
                expires_at=now + timedelta(seconds=self.settings.mfa_challenge_ttl_s),
            )
        )
        await self.audit.record(
            s, _user_entry(user, "auth.mfa_challenge_issued", "login", Result.ALLOWED, risk_score=risk), meta
        )
        names = {
            FactorType.TOTP: "TOTP",
            FactorType.WEBAUTHN: "WEBAUTHN",
            FactorType.RECOVERY_CODES: "RECOVERY_CODE",
        }
        return LoginOutcome(
            challenge_token=challenge.encode(), methods=tuple(sorted({names[f.type] for f in factors}))
        )

    # ================================================================ MFA verification (T-034)

    async def verify_mfa(
        self, challenge_token: str, method: str, code: str, meta: RequestMeta, device_cookie: str | None
    ) -> IssuedSession:
        token = parse_compound(KIND_CHALLENGE, challenge_token)
        if token is None:
            raise DomainError(ErrorCode.AUTH_CHALLENGE_EXPIRED)
        await self.limiter.enforce("auth_mfa_challenge", str(token.row_id))
        now = utcnow()
        deferred: _DeferredError | None = None
        async with self.db.transaction(RlsContext(Surface.PARTNER, token.org_id)) as s:
            try:
                challenge = await self._load_challenge(s, token, ChallengePurpose.LOGIN_MFA, now)
                user = (
                    await s.execute(select(PartnerUser).where(PartnerUser.id == challenge.user_id))
                ).scalar_one()
                if user.status != UserStatus.ACTIVE:
                    raise _DeferredError(DomainError(ErrorCode.AUTH_CHALLENGE_EXPIRED))
                if not await self._check_factor(s, user.id, method, code, now):
                    challenge.attempts += 1
                    await self.audit.record(
                        s,
                        AuditEntry(
                            "auth.mfa_failed",
                            "mfa_verify",
                            Result.DENIED,
                            ActorType.PARTNER_USER,
                            user.id,
                            user.org_id,
                            reason_code=method,
                        ),
                        meta,
                    )
                    raise _DeferredError(DomainError(ErrorCode.AUTH_MFA_INVALID))
                challenge.consumed_at = now
                device = await self._find_device(s, user, device_cookie)
                issued = await self._create_session(
                    s,
                    user,
                    meta=meta,
                    device=device,
                    device_cookie=device_cookie,
                    now=now,
                    risk=challenge.risk_score,
                )
                await self.audit.record(
                    s,
                    AuditEntry(
                        "auth.login_succeeded",
                        "login",
                        Result.ALLOWED,
                        ActorType.PARTNER_USER,
                        user.id,
                        user.org_id,
                        session_id=issued.session_id,
                        risk_score=challenge.risk_score,
                        details={"method": method},
                    ),
                    meta,
                )
                return issued
            except _DeferredError as caught:
                deferred = caught  # commit the bookkeeping, then fail
        if deferred is not None:
            raise deferred.error
        raise AssertionError("unreachable")  # pragma: no cover

    async def _load_challenge(
        self, s: AsyncSession, token: CompoundToken, purpose: str, now: datetime
    ) -> AuthChallenge:
        challenge = (
            await s.execute(select(AuthChallenge).where(AuthChallenge.id == token.row_id).with_for_update())
        ).scalar_one_or_none()
        if (
            challenge is None
            or not secret_matches(challenge.secret_hash, token)
            or challenge.purpose != purpose
            or challenge.consumed_at is not None
            or challenge.expires_at <= now
            or challenge.attempts >= MAX_CHALLENGE_ATTEMPTS
        ):
            raise _DeferredError(DomainError(ErrorCode.AUTH_CHALLENGE_EXPIRED))
        return challenge

    async def _confirmed_factors(self, s: AsyncSession, user_id: uuid.UUID) -> list[MfaFactor]:
        return list(
            (
                await s.execute(
                    select(MfaFactor).where(
                        MfaFactor.user_id == user_id,
                        MfaFactor.confirmed.is_(True),
                        MfaFactor.removed_at.is_(None),
                    )
                )
            ).scalars()
        )

    async def _check_factor(
        self, s: AsyncSession, user_id: uuid.UUID, method: str, code: str, now: datetime
    ) -> bool:
        factors = await self._confirmed_factors(s, user_id)
        if method == "TOTP":
            for factor in factors:
                if factor.type != FactorType.TOTP or factor.secret_enc is None:
                    continue
                secret = self.cipher.decrypt(factor.secret_enc, context=f"totp:{factor.id}".encode()).decode()
                step = mfa.verify_totp(
                    secret, code, last_used_step=factor.last_used_step, now=now.timestamp()
                )
                if step is not None:
                    factor.last_used_step, factor.last_used_at = step, now
                    return True
            return False
        if method == "RECOVERY_CODE":
            for factor in (f for f in factors if f.type == FactorType.RECOVERY_CODES and f.code_hashes):
                index = self.recovery.match(list(factor.code_hashes or []), code)
                if index is not None:
                    remaining = list(factor.code_hashes or [])
                    remaining.pop(index)
                    factor.code_hashes, factor.last_used_at = remaining, now
                    return True
            return False
        return False  # WEBAUTHN assertions are verified by the WebAuthn flow (T-037)

    # ================================================================ sessions and tokens (T-035)

    async def _find_device(
        self, s: AsyncSession, user: PartnerUser, device_cookie: str | None
    ) -> Device | None:
        if not device_cookie or len(device_cookie) > 64:
            return None
        digest = hashlib.sha256(device_cookie.encode()).digest()
        return (
            await s.execute(
                select(Device).where(
                    Device.user_id == user.id,
                    Device.device_cookie_hash == digest,
                    Device.revoked_at.is_(None),
                )
            )
        ).scalar_one_or_none()

    async def _create_session(
        self,
        s: AsyncSession,
        user: PartnerUser,
        *,
        meta: RequestMeta,
        device: Device | None,
        device_cookie: str | None,
        now: datetime,
        risk: int,
        enrolment_only: bool = False,
    ) -> IssuedSession:
        new_cookie: str | None = None
        if device is None:
            new_cookie = (
                device_cookie
                if device_cookie and 16 <= len(device_cookie) <= 64
                else secrets.token_urlsafe(24)
            )
            device = Device(
                id=uuid7(),
                org_id=user.org_id,
                user_id=user.id,
                device_cookie_hash=hashlib.sha256(new_cookie.encode()).digest(),
                label=_device_label(meta.user_agent),
                first_seen_at=now,
                last_seen_at=now,
            )
            s.add(device)
        else:
            device.last_seen_at = now
        idle = (
            self.settings.elevated_risk_idle_timeout_s if risk >= 40 else self.settings.session_idle_timeout_s
        )
        session = PartnerSession(
            id=uuid7(),
            org_id=user.org_id,
            user_id=user.id,
            device_id=device.id,
            status=SessionStatus.ACTIVE,
            created_at=now,
            last_seen_at=now,
            absolute_expires_at=now + timedelta(seconds=self.settings.session_absolute_ttl_s),
            idle_timeout_s=idle,
            step_up_at=None if enrolment_only else now,
            mfa_enrolment_only=enrolment_only,
            risk_score=risk,
            ip_prefix=ip_prefix(meta.ip),
            device_label=device.label,
            ua_hash=hashlib.sha256(meta.user_agent.encode()).digest() if meta.user_agent else None,
        )
        s.add(session)
        refresh = new_compound(KIND_REFRESH, user.org_id)
        s.add(
            RefreshToken(
                id=refresh.row_id,
                org_id=user.org_id,
                session_id=session.id,
                token_hash=refresh.secret_hash,
                issued_at=now,
            )
        )
        await s.flush()
        return IssuedSession(
            access_token=self._access_token(user.id, session.id, user.org_id, now),
            expires_in=self.settings.access_token_ttl_s,
            session_id=session.id,
            refresh_token=refresh.encode(),
            csrf_token=secrets.token_urlsafe(24),
            device_cookie=new_cookie,
            mfa_enrolment_required=enrolment_only,
        )

    def _access_token(
        self, user_id: uuid.UUID, session_id: uuid.UUID, org_id: uuid.UUID, now: datetime
    ) -> str:
        return self.jwt.issue(
            user_id=user_id,
            session_id=session_id,
            org_id=org_id,
            audience=self.settings.partner_token_audience,
            now=now,
            ttl=timedelta(seconds=self.settings.access_token_ttl_s),
        )

    async def refresh(self, refresh_token: str | None, meta: RequestMeta) -> IssuedSession:
        token = parse_compound(KIND_REFRESH, refresh_token)
        if token is None:
            raise DomainError(ErrorCode.AUTH_SESSION_EXPIRED)
        await self.limiter.enforce("auth_refresh_session", str(token.row_id))
        now = utcnow()
        deferred: _DeferredError | None = None
        async with self.db.transaction(RlsContext(Surface.PARTNER, token.org_id)) as s:
            try:
                row = (
                    await s.execute(
                        select(RefreshToken).where(RefreshToken.id == token.row_id).with_for_update()
                    )
                ).scalar_one_or_none()
                if row is None or not secret_matches(row.token_hash, token):
                    raise _DeferredError(DomainError(ErrorCode.AUTH_SESSION_EXPIRED))
                session = (
                    await s.execute(
                        select(PartnerSession).where(PartnerSession.id == row.session_id).with_for_update()
                    )
                ).scalar_one()
                if row.rotated_at is not None:
                    # A rotated token came back: someone else holds a copy. Kill the session (REQ-AUTH-011).
                    await self._revoke_session(s, session, "REFRESH_REUSE", now)
                    await self.audit.record(
                        s,
                        AuditEntry(
                            "session.refresh_reuse_detected",
                            "refresh",
                            Result.DENIED,
                            ActorType.PARTNER_USER,
                            session.user_id,
                            session.org_id,
                            session_id=session.id,
                        ),
                        meta,
                    )
                    raise _DeferredError(DomainError(ErrorCode.AUTH_SESSION_REVOKED))
                if row.revoked_at is not None or session.status != SessionStatus.ACTIVE:
                    raise _DeferredError(DomainError(ErrorCode.AUTH_SESSION_REVOKED))
                expired = self._expiry_reason(session, now)
                if expired:
                    session.status, session.revoked_reason = SessionStatus.EXPIRED, expired
                    raise _DeferredError(DomainError(ErrorCode.AUTH_SESSION_EXPIRED))
                user = (
                    await s.execute(select(PartnerUser).where(PartnerUser.id == session.user_id))
                ).scalar_one()
                if user.status != UserStatus.ACTIVE:
                    await self._revoke_session(s, session, "USER_NOT_ACTIVE", now)
                    raise _DeferredError(DomainError(ErrorCode.AUTH_SESSION_REVOKED))
                row.rotated_at = now
                successor = new_compound(KIND_REFRESH, session.org_id)
                s.add(
                    RefreshToken(
                        id=successor.row_id,
                        org_id=session.org_id,
                        session_id=session.id,
                        token_hash=successor.secret_hash,
                        issued_at=now,
                    )
                )
                return IssuedSession(
                    access_token=self._access_token(user.id, session.id, session.org_id, now),
                    expires_in=self.settings.access_token_ttl_s,
                    session_id=session.id,
                    refresh_token=successor.encode(),
                    csrf_token=secrets.token_urlsafe(24),
                    device_cookie=None,
                    mfa_enrolment_required=session.mfa_enrolment_only,
                )
            except _DeferredError as caught:
                deferred = caught  # commit the bookkeeping, then fail
        if deferred is not None:
            raise deferred.error
        raise AssertionError("unreachable")  # pragma: no cover

    @staticmethod
    def _expiry_reason(session: PartnerSession, now: datetime) -> str | None:
        if now >= session.absolute_expires_at:
            return "ABSOLUTE_TIMEOUT"
        if now - session.last_seen_at > timedelta(seconds=session.idle_timeout_s):
            return "IDLE_TIMEOUT"
        return None

    async def revoke_user_sessions(self, s: AsyncSession, user_id: uuid.UUID, reason: str) -> int:
        """End every active session of a user (disable, offboard, role-holder removal)."""
        now = utcnow()
        sessions = (
            (
                await s.execute(
                    select(PartnerSession)
                    .where(PartnerSession.user_id == user_id, PartnerSession.status == SessionStatus.ACTIVE)
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        for session in sessions:
            await self._revoke_session(s, session, reason, now)
        return len(sessions)

    async def _revoke_session(
        self, s: AsyncSession, session: PartnerSession, reason: str, now: datetime
    ) -> None:
        session.status, session.revoked_at, session.revoked_reason = SessionStatus.REVOKED, now, reason
        await s.execute(
            update(RefreshToken)
            .where(RefreshToken.session_id == session.id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        await events.emit(
            s,
            "partner.session.revoked",
            aggregate_type="session",
            aggregate_id=session.id,
            org_id=session.org_id,
            data={"session_id": str(session.id), "user_id": str(session.user_id), "reason": reason},
        )

    async def logout(self, refresh_token: str | None, meta: RequestMeta) -> None:
        token = parse_compound(KIND_REFRESH, refresh_token)
        if token is None:
            return  # nothing to revoke; logout is idempotent
        now = utcnow()
        async with self.db.transaction(RlsContext(Surface.PARTNER, token.org_id)) as s:
            row = (
                await s.execute(select(RefreshToken).where(RefreshToken.id == token.row_id))
            ).scalar_one_or_none()
            if row is None or not secret_matches(row.token_hash, token):
                return
            session = (
                await s.execute(
                    select(PartnerSession).where(PartnerSession.id == row.session_id).with_for_update()
                )
            ).scalar_one()
            if session.status == SessionStatus.ACTIVE:
                await self._revoke_session(s, session, "LOGOUT", now)
                await self.audit.record(
                    s,
                    AuditEntry(
                        "auth.logout",
                        "logout",
                        Result.ALLOWED,
                        ActorType.PARTNER_USER,
                        session.user_id,
                        session.org_id,
                        session_id=session.id,
                    ),
                    meta,
                )

    # ================================================================ per-request authentication (T-036)

    async def authenticate(self, bearer: str | None, meta: RequestMeta) -> AuthContext:
        if not bearer:
            raise DomainError(ErrorCode.AUTH_REQUIRED)
        now = utcnow()
        try:
            claims = self.jwt.verify(bearer, audience=self.settings.partner_token_audience, now=now)
        except Exception:
            raise DomainError(ErrorCode.AUTH_REQUIRED) from None
        async with self.db.transaction(RlsContext(Surface.PARTNER, claims.org_id)) as s:
            row = (
                (
                    await s.execute(
                        _AUTH_QUERY,
                        {"sid": claims.session_id, "uid": claims.user_id},
                    )
                )
                .mappings()
                .first()
            )
            if row is None or row["status"] != SessionStatus.ACTIVE:
                raise DomainError(ErrorCode.AUTH_SESSION_REVOKED)
            if now >= row["absolute_expires_at"] or now - row["last_seen_at"] > timedelta(
                seconds=row["idle_timeout_s"]
            ):
                raise DomainError(ErrorCode.AUTH_SESSION_EXPIRED)
            if row["user_status"] != UserStatus.ACTIVE:
                raise DomainError(ErrorCode.AUTH_SESSION_REVOKED)
            if now - row["last_seen_at"] >= LAST_SEEN_WRITE_INTERVAL:
                await s.execute(
                    text("UPDATE partner_sessions SET last_seen_at = :now WHERE id = :sid"),
                    {"now": now, "sid": claims.session_id},
                )
        return AuthContext(
            user_id=claims.user_id,
            org_id=claims.org_id,
            session_id=claims.session_id,
            device_id=row["device_id"],
            user_status=row["user_status"],
            org_status=row["org_status"],
            user_authz_version=row["user_authz_version"],
            org_authz_version=row["org_authz_version"],
            mfa_enrolment_only=row["mfa_enrolment_only"],
            step_up_at=row["step_up_at"],
            risk_score=row["risk_score"],
            meta=meta,
            agreement_required=bool(row["agreement_required"]),
        )

    async def session_alive(self, ctx: AuthContext) -> bool:
        """For long-lived streams (T-107): is the session still active and its user still active?
        Independent of the access token's lifetime, which may lapse while a stream stays open."""
        async with self.db.transaction(ctx.rls) as s:
            row = (
                await s.execute(
                    select(PartnerSession.status, PartnerSession.absolute_expires_at, PartnerUser.status)
                    .join(PartnerUser, PartnerUser.id == PartnerSession.user_id)
                    .where(PartnerSession.id == ctx.session_id, PartnerSession.user_id == ctx.user_id)
                )
            ).first()
        return (
            row is not None
            and row[0] == SessionStatus.ACTIVE
            and utcnow() < row[1]
            and row[2] == UserStatus.ACTIVE
        )

    # ================================================================ TOTP enrolment (T-034)

    async def start_totp_enrolment(self, ctx: AuthContext) -> TotpEnrolment:
        now = utcnow()
        async with self.db.transaction(ctx.rls) as s:
            user = (await s.execute(select(PartnerUser).where(PartnerUser.id == ctx.user_id))).scalar_one()
            if not ctx.mfa_enrolment_only:
                self.require_step_up(ctx)
            # Discard any earlier unconfirmed TOTP enrolment.
            await s.execute(
                update(MfaFactor)
                .where(
                    MfaFactor.user_id == user.id,
                    MfaFactor.type == FactorType.TOTP,
                    MfaFactor.confirmed.is_(False),
                    MfaFactor.removed_at.is_(None),
                )
                .values(removed_at=now)
            )
            secret = mfa.new_totp_secret()
            factor = MfaFactor(
                id=uuid7(),
                org_id=user.org_id,
                user_id=user.id,
                type=FactorType.TOTP,
                label="Authenticator app",
                confirmed=False,
                created_at=now,
            )
            factor.secret_enc = self.cipher.encrypt(secret.encode(), context=f"totp:{factor.id}".encode())
            s.add(factor)
            await self.audit.record(
                s,
                AuditEntry(
                    "auth.mfa_enrolment_started",
                    "mfa_enrol",
                    Result.ALLOWED,
                    ActorType.PARTNER_USER,
                    user.id,
                    user.org_id,
                    session_id=ctx.session_id,
                ),
                ctx.meta,
            )
        return TotpEnrolment(
            factor.id,
            secret,
            mfa.provisioning_uri(secret, account=user.email, issuer=self.settings.totp_issuer),
        )

    async def confirm_totp_enrolment(
        self, ctx: AuthContext, factor_id: uuid.UUID, code: str
    ) -> EnrolmentConfirmed:
        now = utcnow()
        deferred: _DeferredError | None = None
        async with self.db.transaction(ctx.rls) as s:
            try:
                factor = (
                    await s.execute(
                        select(MfaFactor)
                        .where(
                            MfaFactor.id == factor_id,
                            MfaFactor.user_id == ctx.user_id,
                            MfaFactor.type == FactorType.TOTP,
                            MfaFactor.confirmed.is_(False),
                            MfaFactor.removed_at.is_(None),
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if factor is None or factor.secret_enc is None:
                    raise _DeferredError(DomainError(ErrorCode.RESOURCE_NOT_FOUND))
                secret = self.cipher.decrypt(factor.secret_enc, context=f"totp:{factor.id}".encode()).decode()
                step = mfa.verify_totp(secret, code, last_used_step=None, now=now.timestamp())
                if step is None:
                    raise _DeferredError(DomainError(ErrorCode.AUTH_MFA_INVALID))
                factor.confirmed, factor.last_used_step, factor.last_used_at = True, step, now
                codes: list[str] = []
                has_recovery = (
                    await s.execute(
                        select(MfaFactor.id).where(
                            MfaFactor.user_id == ctx.user_id,
                            MfaFactor.type == FactorType.RECOVERY_CODES,
                            MfaFactor.removed_at.is_(None),
                        )
                    )
                ).first()
                if has_recovery is None:
                    codes = mfa.new_recovery_codes()
                    s.add(
                        MfaFactor(
                            id=uuid7(),
                            org_id=ctx.org_id,
                            user_id=ctx.user_id,
                            type=FactorType.RECOVERY_CODES,
                            label="Recovery codes",
                            confirmed=True,
                            created_at=now,
                            code_hashes=self.recovery.hash_all(codes),
                        )
                    )
                await s.execute(
                    update(PartnerSession)
                    .where(PartnerSession.id == ctx.session_id)
                    .values(mfa_enrolment_only=False, step_up_at=now)
                )
                await self.audit.record(
                    s,
                    AuditEntry(
                        "auth.mfa_enrolled",
                        "mfa_enrol",
                        Result.ALLOWED,
                        ActorType.PARTNER_USER,
                        ctx.user_id,
                        ctx.org_id,
                        session_id=ctx.session_id,
                        details={"factor": "TOTP"},
                    ),
                    ctx.meta,
                )
                return EnrolmentConfirmed(codes)
            except _DeferredError as caught:
                deferred = caught  # commit the bookkeeping, then fail
        if deferred is not None:
            raise deferred.error
        raise AssertionError("unreachable")  # pragma: no cover

    # ================================================================ step-up (T-038)

    def require_step_up(self, ctx: AuthContext) -> None:
        max_age = timedelta(seconds=self.settings.step_up_max_age_s)
        if ctx.step_up_at is None or utcnow() - ctx.step_up_at > max_age:
            raise DomainError(ErrorCode.AUTH_STEP_UP_REQUIRED)

    async def step_up(self, ctx: AuthContext, method: str, code: str) -> datetime:
        await self.limiter.enforce("auth_mfa_challenge", f"stepup:{ctx.session_id}")
        now = utcnow()
        deferred: _DeferredError | None = None
        async with self.db.transaction(ctx.rls) as s:
            try:
                if not await self._check_factor(s, ctx.user_id, method, code, now):
                    await self.audit.record(
                        s,
                        AuditEntry(
                            "auth.step_up_failed",
                            "step_up",
                            Result.DENIED,
                            ActorType.PARTNER_USER,
                            ctx.user_id,
                            ctx.org_id,
                            session_id=ctx.session_id,
                        ),
                        ctx.meta,
                    )
                    raise _DeferredError(DomainError(ErrorCode.AUTH_MFA_INVALID))
                await s.execute(
                    update(PartnerSession).where(PartnerSession.id == ctx.session_id).values(step_up_at=now)
                )
                await self.audit.record(
                    s,
                    AuditEntry(
                        "auth.step_up",
                        "step_up",
                        Result.ALLOWED,
                        ActorType.PARTNER_USER,
                        ctx.user_id,
                        ctx.org_id,
                        session_id=ctx.session_id,
                    ),
                    ctx.meta,
                )
            except _DeferredError as caught:
                deferred = caught  # commit the bookkeeping, then fail
        if deferred is not None:
            raise deferred.error
        return now

    # ================================================================ session management (T-039)

    async def list_sessions(self, ctx: AuthContext) -> list[PartnerSession]:
        async with self.db.transaction(ctx.rls) as s:
            return list(
                (
                    await s.execute(
                        select(PartnerSession)
                        .where(
                            PartnerSession.user_id == ctx.user_id,
                            PartnerSession.status == SessionStatus.ACTIVE,
                        )
                        .order_by(PartnerSession.last_seen_at.desc())
                    )
                ).scalars()
            )

    async def revoke_own_session(self, ctx: AuthContext, session_id: uuid.UUID) -> None:
        now = utcnow()
        async with self.db.transaction(ctx.rls) as s:
            target = (
                await s.execute(
                    select(PartnerSession)
                    .where(PartnerSession.id == session_id, PartnerSession.user_id == ctx.user_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if target is None:
                raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
            if target.status == SessionStatus.ACTIVE:
                await self._revoke_session(s, target, "USER_REVOKED", now)
                await self.audit.record(
                    s,
                    AuditEntry(
                        "session.revoked",
                        "revoke_session",
                        Result.ALLOWED,
                        ActorType.PARTNER_USER,
                        ctx.user_id,
                        ctx.org_id,
                        object_type="session",
                        object_id=session_id,
                        session_id=ctx.session_id,
                    ),
                    ctx.meta,
                )

    # ================================================================ email tokens (T-041)

    async def issue_email_token(
        self, s: AsyncSession, user: PartnerUser, purpose: str, ttl: timedelta
    ) -> str:
        token = new_compound(KIND_EMAIL, user.org_id)
        now = utcnow()
        # Only the newest token of each purpose stays usable.
        await s.execute(
            update(EmailToken)
            .where(
                EmailToken.user_id == user.id, EmailToken.purpose == purpose, EmailToken.consumed_at.is_(None)
            )
            .values(consumed_at=now)
        )
        s.add(
            EmailToken(
                id=token.row_id,
                org_id=user.org_id,
                user_id=user.id,
                purpose=purpose,
                token_hash=token.secret_hash,
                created_at=now,
                expires_at=now + ttl,
            )
        )
        return token.encode()

    async def _consume_email_token(
        self, s: AsyncSession, token: CompoundToken, purpose: str, now: datetime
    ) -> PartnerUser:
        row = (
            await s.execute(select(EmailToken).where(EmailToken.id == token.row_id).with_for_update())
        ).scalar_one_or_none()
        if (
            row is None
            or not secret_matches(row.token_hash, token)
            or row.purpose != purpose
            or row.consumed_at is not None
            or row.expires_at <= now
        ):
            raise DomainError(ErrorCode.AUTH_TOKEN_INVALID)
        row.consumed_at = now
        return (
            await s.execute(select(PartnerUser).where(PartnerUser.id == row.user_id).with_for_update())
        ).scalar_one()

    async def forgot_password(self, email: str, meta: RequestMeta) -> None:
        """Always succeeds from the caller's view (REQ-AUTH-004).

        A reset link is sent only to real, active accounts.
        """
        await self.limiter.enforce("auth_password_reset_ip", meta.ip or "unknown")
        await self.limiter.enforce("auth_password_reset_account", email.lower())
        async with self.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
            row = (
                (await s.execute(text("SELECT * FROM auth_find_login(:e)"), {"e": email})).mappings().first()
            )
        if row is None or row["user_status"] != UserStatus.ACTIVE:
            return
        async with self.db.transaction(RlsContext(Surface.PARTNER, row["org_id"])) as s:
            user = (await s.execute(select(PartnerUser).where(PartnerUser.id == row["user_id"]))).scalar_one()
            token = await self.issue_email_token(s, user, EmailTokenPurpose.PASSWORD_RESET, RESET_TOKEN_TTL)
            await self.audit.record(
                s,
                AuditEntry(
                    "auth.password_reset_requested",
                    "password_reset",
                    Result.ALLOWED,
                    ActorType.PARTNER_USER,
                    user.id,
                    user.org_id,
                ),
                meta,
            )
        await self.email.send(
            EmailMessage(
                user.email,
                "password_reset",
                {"link": f"{self.settings.public_base_url}/reset-password#token={token}"},
            )
        )

    async def reset_password(self, token_value: str, new_password: str, meta: RequestMeta) -> None:
        token = parse_compound(KIND_EMAIL, token_value)
        if token is None:
            raise DomainError(ErrorCode.AUTH_TOKEN_INVALID)
        now = utcnow()
        async with self.db.transaction(RlsContext(Surface.PARTNER, token.org_id)) as s:
            user = await self._consume_email_token(s, token, EmailTokenPurpose.PASSWORD_RESET, now)
            self._enforce_policy(new_password, user)
            user.password_hash = self.passwords.hash(new_password)
            user.failed_login_count, user.locked_until = 0, None
            # A completed reset ends every session (REQ-AUTH-020).
            for session in (
                await s.execute(
                    select(PartnerSession).where(
                        PartnerSession.user_id == user.id, PartnerSession.status == SessionStatus.ACTIVE
                    )
                )
            ).scalars():
                await self._revoke_session(s, session, "PASSWORD_RESET", now)
            await self.audit.record(
                s,
                AuditEntry(
                    "auth.password_reset",
                    "password_reset",
                    Result.ALLOWED,
                    ActorType.PARTNER_USER,
                    user.id,
                    user.org_id,
                ),
                meta,
            )
        await self.email.send(EmailMessage(user.email, "password_changed", {}))

    async def accept_invitation(
        self, token_value: str, full_name: str | None, password: str, meta: RequestMeta
    ) -> None:
        """Accepting the emailed invitation proves control of the address (REQ-AUTH-018)."""
        token = parse_compound(KIND_EMAIL, token_value)
        if token is None:
            raise DomainError(ErrorCode.AUTH_TOKEN_INVALID)
        now = utcnow()
        async with self.db.transaction(RlsContext(Surface.PARTNER, token.org_id)) as s:
            user = await self._consume_email_token(s, token, EmailTokenPurpose.INVITATION, now)
            if user.status != UserStatus.INVITED:
                raise DomainError(ErrorCode.AUTH_TOKEN_INVALID)
            if full_name:
                user.full_name = full_name
            self._enforce_policy(password, user)
            user.password_hash = self.passwords.hash(password)
            user.status, user.email_verified_at = UserStatus.ACTIVE, now
            user.authz_version += 1
            await self.audit.record(
                s,
                AuditEntry(
                    "user.invitation_accepted",
                    "accept_invitation",
                    Result.ALLOWED,
                    ActorType.PARTNER_USER,
                    user.id,
                    user.org_id,
                ),
                meta,
            )

    def _enforce_policy(self, password: str, user: PartnerUser) -> None:
        check = self.passwords.check_policy(password, user_inputs=(user.email, user.full_name))
        if not check.ok:
            raise DomainError(ErrorCode.VALIDATION_FAILED, list(check.errors))


def _device_label(user_agent: str | None) -> str:
    ua = (user_agent or "").lower()
    browser = next((b for b in ("edg", "chrome", "firefox", "safari") if b in ua), "browser")
    os_name = next(
        (
            o
            for o, k in (
                ("Windows", "windows"),
                ("macOS", "mac os"),
                ("Android", "android"),
                ("iOS", "iphone"),
                ("Linux", "linux"),
            )
            if k in ua
        ),
        "unknown OS",
    )
    names = {
        "edg": "Edge",
        "chrome": "Chrome",
        "firefox": "Firefox",
        "safari": "Safari",
        "browser": "Browser",
    }
    return f"{names[browser]} on {os_name}"


__all__ = [
    "EnrolmentConfirmed",
    "FieldError",
    "IdentityService",
    "IssuedSession",
    "LoginOutcome",
    "TotpEnrolment",
]
