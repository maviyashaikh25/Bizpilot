from dataclasses import dataclass
from typing import Callable
from uuid import UUID

import structlog
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import decode_access_token
from app.core.exceptions import AppError
from app.db.session import get_db, set_tenant_context
from app.models.identity import Business, BusinessMember, User

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class TenantContext:
    user_id: UUID
    business_id: UUID
    role: str
    email: str


async def get_current_tenant_context(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> TenantContext:
    if credentials is None or not credentials.credentials:
        raise AppError("UNAUTHENTICATED", "Authentication required.", status_code=401)

    payload = decode_access_token(credentials.credentials)
    try:
        user_id = UUID(payload["sub"])
        business_id = UUID(payload["bid"])
    except (KeyError, ValueError) as exc:
        raise AppError("UNAUTHENTICATED", "Malformed token claims.", status_code=401) from exc

    stmt = (
        select(User, BusinessMember, Business)
        .join(BusinessMember, BusinessMember.user_id == User.id)
        .join(Business, Business.id == BusinessMember.business_id)
        .where(
            User.id == user_id,
            User.status == "active",
            BusinessMember.business_id == business_id,
            BusinessMember.status == "active",
            Business.status == "active",
        )
    )
    row = (await db.execute(stmt)).first()
    if row is None:
        raise AppError("FORBIDDEN", "Tenant membership is invalid or inactive.", status_code=403)

    user, member, _ = row
    await set_tenant_context(db, member.business_id)

    structlog.contextvars.bind_contextvars(
        tenant_id=str(member.business_id),
        actor_id=str(user.id),
        role=member.role,
    )
    return TenantContext(
        user_id=user.id,
        business_id=member.business_id,
        role=member.role,
        email=user.email,
    )


def require_roles(*allowed_roles: str) -> Callable[..., TenantContext]:
    async def dependency(
        ctx: TenantContext = Depends(get_current_tenant_context),
    ) -> TenantContext:
        if ctx.role not in allowed_roles:
            raise AppError(
                "FORBIDDEN",
                "You do not have permission to perform this action.",
                status_code=403,
            )
        return ctx

    return dependency