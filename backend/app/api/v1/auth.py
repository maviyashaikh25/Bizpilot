from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import create_access_token, hash_password, verify_password
from app.core.exceptions import AppError
from app.db.session import get_db
from app.models.identity import Business, BusinessMember, User
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest, db: AsyncSession = Depends(get_db)) -> TokenResponse:
    email = payload.email.lower().strip()
    existing = await db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise AppError("EMAIL_ALREADY_EXISTS", "An account with this email already exists.", 409)

    user = User(email=email, password_hash=hash_password(payload.password), status="active")
    business = Business(
        name=payload.business_name.strip(),
        timezone=payload.timezone,
        locale=payload.locale,
    )
    db.add_all([user, business])
    await db.flush()

    member = BusinessMember(
        business_id=business.id,
        user_id=user.id,
        role="owner",
        status="active",
    )
    db.add(member)
    await db.commit()

    token, expires_in = create_access_token(user.id, business.id, member.role)
    return TokenResponse(
        access_token=token,
        expires_in=expires_in,
        business_id=business.id,
        role=member.role,
    )


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_db)) -> TokenResponse:
    email = payload.email.lower().strip()
    user = await db.scalar(select(User).where(User.email == email, User.status == "active"))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise AppError("INVALID_CREDENTIALS", "Invalid email or password.", 401)

    stmt = (
        select(BusinessMember)
        .join(Business, Business.id == BusinessMember.business_id)
        .where(
            BusinessMember.user_id == user.id,
            BusinessMember.status == "active",
            Business.status == "active",
        )
    )
    if payload.business_id is not None:
        stmt = stmt.where(BusinessMember.business_id == payload.business_id)

    memberships = list((await db.scalars(stmt)).all())
    if not memberships:
        raise AppError("FORBIDDEN", "No active business workspace found for this user.", 403)
    if len(memberships) > 1 and payload.business_id is None:
        raise AppError(
            "WORKSPACE_SELECTION_REQUIRED",
            "Multiple workspaces found; provide business_id.",
            409,
        )

    member = memberships[0]
    token, expires_in = create_access_token(user.id, member.business_id, member.role)
    return TokenResponse(
        access_token=token,
        expires_in=expires_in,
        business_id=member.business_id,
        role=member.role,
    )