"""Test data builders. They write through partner_app with the right RLS context, as the app does."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pyotp
from sqlalchemy import text

from app.authz.roles import builtin_role_id
from app.bootstrap import Services
from app.core.clock import utcnow
from app.core.config import Surface
from app.core.db import RlsContext
from app.core.ids import uuid7
from app.modules.identity.models import FactorType, MfaFactor

DEFAULT_PASSWORD = "correct horse battery staple 42"


@dataclass(frozen=True)
class SeedUser:
    id: uuid.UUID
    org_id: uuid.UUID
    email: str
    password: str
    totp_secret: str | None

    def totp_now(self, offset_steps: int = 0) -> str:
        assert self.totp_secret
        totp = pyotp.TOTP(self.totp_secret)
        return totp.at(int(utcnow().timestamp()) + offset_steps * 30)


async def create_org(services: Services, *, status: str = "ACTIVE", name: str = "Rao & Co") -> uuid.UUID:
    org_id = uuid7()
    async with services.db.transaction(RlsContext(Surface.PARTNER, org_id)) as s:
        await s.execute(
            text(
                "INSERT INTO partner_organisations (id, legal_name, display_name, partner_type, status) "
                "VALUES (:id, :n, :n, 'CHARTERED_ACCOUNTANT', :st)"
            ),
            {"id": org_id, "n": name, "st": status},
        )
    return org_id


async def create_user(
    services: Services,
    org_id: uuid.UUID,
    *,
    email: str,
    password: str = DEFAULT_PASSWORD,
    roles: tuple[tuple[str, str, uuid.UUID | None], ...] = (("ADVISOR", "ASSIGNED", None),),
    status: str = "ACTIVE",
    verified: bool = True,
    totp: bool = True,
    recovery_codes: list[str] | None = None,
) -> SeedUser:
    user_id = uuid7()
    now = utcnow()
    secret = pyotp.random_base32(32) if totp else None
    async with services.db.transaction(RlsContext(Surface.PARTNER, org_id)) as s:
        await s.execute(
            text(
                "INSERT INTO partner_users (id, org_id, email, full_name, status, password_hash, email_verified_at) "
                "VALUES (:id, :org, :email, :name, :st, :ph, :ver)"
            ),
            {
                "id": user_id,
                "org": org_id,
                "email": email,
                "name": email.split("@", 1)[0].title(),
                "st": status,
                "ph": services.passwords.hash(password) if status != "INVITED" else None,
                "ver": now if verified else None,
            },
        )
        for code, scope, scope_id in roles:
            await s.execute(
                text(
                    "INSERT INTO partner_user_roles (id, org_id, user_id, role_id, scope_type, scope_id, granted_at) "
                    "VALUES (:id, :org, :uid, :rid, :scope, :sid, :now)"
                ),
                {
                    "id": uuid7(),
                    "org": org_id,
                    "uid": user_id,
                    "rid": builtin_role_id(code),
                    "scope": scope,
                    "sid": scope_id,
                    "now": now,
                },
            )
        if secret:
            factor = MfaFactor(
                id=uuid7(),
                org_id=org_id,
                user_id=user_id,
                type=FactorType.TOTP,
                confirmed=True,
                label="Authenticator app",
                created_at=now,
            )
            factor.secret_enc = services.cipher.encrypt(secret.encode(), context=f"totp:{factor.id}".encode())
            s.add(factor)
        if recovery_codes:
            s.add(
                MfaFactor(
                    id=uuid7(),
                    org_id=org_id,
                    user_id=user_id,
                    type=FactorType.RECOVERY_CODES,
                    confirmed=True,
                    created_at=now,
                    code_hashes=services.identity.recovery.hash_all(recovery_codes),
                )
            )
    return SeedUser(user_id, org_id, email, password, secret)


async def set_org_status(services: Services, org_id: uuid.UUID, status: str) -> None:
    async with services.db.transaction(RlsContext(Surface.PARTNER, org_id)) as s:
        await s.execute(
            text(
                "UPDATE partner_organisations SET status = :st, authz_version = authz_version + 1 "
                "WHERE id = :id"
            ),
            {"st": status, "id": org_id},
        )


async def create_branch(services: Services, org_id: uuid.UUID, name: str) -> uuid.UUID:
    branch_id = uuid7()
    async with services.db.transaction(RlsContext(Surface.PARTNER, org_id)) as s:
        await s.execute(
            text("INSERT INTO partner_branches (id, org_id, name) VALUES (:id, :org, :n)"),
            {"id": branch_id, "org": org_id, "n": name},
        )
    return branch_id


async def create_team(
    services: Services, org_id: uuid.UUID, name: str, branch_id: uuid.UUID | None = None
) -> uuid.UUID:
    team_id = uuid7()
    async with services.db.transaction(RlsContext(Surface.PARTNER, org_id)) as s:
        await s.execute(
            text("INSERT INTO partner_teams (id, org_id, branch_id, name) VALUES (:id, :org, :b, :n)"),
            {"id": team_id, "org": org_id, "b": branch_id, "n": name},
        )
    return team_id


async def create_link(
    services: Services,
    org_id: uuid.UUID,
    *,
    branch_id: uuid.UUID | None = None,
    status: str = "ACTIVE",
    assign_user: uuid.UUID | None = None,
    assign_team: uuid.UUID | None = None,
) -> uuid.UUID:
    link_id = uuid7()
    now = utcnow()
    async with services.db.transaction(RlsContext(Surface.PARTNER, org_id)) as s:
        await s.execute(
            text(
                "INSERT INTO partner_family_links (id, org_id, family_id, origin, status, branch_id) "
                "VALUES (:id, :org, :fam, 'TIJORI_ASSIGNED', :st, :b)"
            ),
            {"id": link_id, "org": org_id, "fam": uuid7(), "st": status, "b": branch_id},
        )
        for user_id, team_id in ((assign_user, None), (None, assign_team)):
            if user_id or team_id:
                await s.execute(
                    text(
                        "INSERT INTO partner_family_assignments (id, org_id, family_link_id, user_id, team_id, started_at) "
                        "VALUES (:id, :org, :link, :u, :t, :now)"
                    ),
                    {"id": uuid7(), "org": org_id, "link": link_id, "u": user_id, "t": team_id, "now": now},
                )
    return link_id
