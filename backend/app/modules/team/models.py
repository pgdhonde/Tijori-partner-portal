"""Users, roles and capabilities (T-030, T-031, design §7.2–7.4, §12.5)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, Text
from sqlalchemy.dialects.postgresql import CITEXT
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, OrgScoped, Timestamps, UUIDv7PK, Versioned


class UserStatus:
    INVITED = "INVITED"
    ACTIVE = "ACTIVE"
    LOCKED = "LOCKED"
    DISABLED = "DISABLED"
    OFFBOARDED = "OFFBOARDED"
    ALL = (INVITED, ACTIVE, LOCKED, DISABLED, OFFBOARDED)


class ScopeType:
    """Family-visibility scope of a role assignment (design §7.4)."""

    ORG = "ORG"
    BRANCH = "BRANCH"
    TEAM = "TEAM"
    ASSIGNED = "ASSIGNED"
    NONE = "NONE"
    ALL = (ORG, BRANCH, TEAM, ASSIGNED, NONE)


class PartnerUser(UUIDv7PK, OrgScoped, Timestamps, Versioned, Base):
    __tablename__ = "partner_users"

    email: Mapped[str] = mapped_column(CITEXT, unique=True)
    email_verified_at: Mapped[datetime | None]
    full_name: Mapped[str] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default=UserStatus.INVITED)
    password_hash: Mapped[str | None] = mapped_column(Text)
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0)
    last_failed_login_at: Mapped[datetime | None]
    locked_until: Mapped[datetime | None]
    primary_branch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_branches.id"))
    authz_version: Mapped[int] = mapped_column(Integer, default=1)
    offboarded_at: Mapped[datetime | None]


class Capability(Base):
    __tablename__ = "partner_capabilities"

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    description: Mapped[str] = mapped_column(Text)
    phase: Mapped[int] = mapped_column(Integer)
    compliance_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    reserved_owner: Mapped[bool] = mapped_column(Boolean, default=False)
    requires_step_up: Mapped[bool] = mapped_column(Boolean, default=False)


class Role(UUIDv7PK, Timestamps, Base):
    """Built-in roles have ``org_id`` NULL; custom roles (P2) belong to one organisation."""

    __tablename__ = "partner_roles"

    org_id: Mapped[uuid.UUID | None]
    code: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    definition_version: Mapped[int] = mapped_column(Integer, default=1)
    default_scope_type: Mapped[str] = mapped_column(Text)


class RoleCapability(Base):
    __tablename__ = "partner_role_capabilities"

    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_roles.id"), primary_key=True)
    capability_code: Mapped[str] = mapped_column(ForeignKey("partner_capabilities.code"), primary_key=True)


class UserRole(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_user_roles"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_roles.id"))
    scope_type: Mapped[str] = mapped_column(Text)
    scope_id: Mapped[uuid.UUID | None]
    granted_by: Mapped[uuid.UUID | None]
    granted_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
