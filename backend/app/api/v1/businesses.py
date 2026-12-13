from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.db.session import get_db
from app.models.identity import Business
from app.schemas.auth import BusinessResponse, BusinessUpdateRequest
from app.tenancy.context import TenantContext, get_current_tenant_context, require_roles

router = APIRouter(prefix="/businesses", tags=["businesses"])


@router.get("/me", response_model=BusinessResponse)
async def get_my_business(
    ctx: TenantContext = Depends(get_current_tenant_context),
    db: AsyncSession = Depends(get_db),
) -> BusinessResponse:
    business = await db.scalar(select(Business).where(Business.id == ctx.business_id))
    if business is None:
        raise AppError("NOT_FOUND", "Business not found.", 404)
    return BusinessResponse.model_validate(business)


@router.patch("/me", response_model=BusinessResponse)
async def update_my_business(
    payload: BusinessUpdateRequest,
    ctx: TenantContext = Depends(require_roles("owner")),
    db: AsyncSession = Depends(get_db),
) -> BusinessResponse:
    business = await db.scalar(select(Business).where(Business.id == ctx.business_id))
    if business is None:
        raise AppError("NOT_FOUND", "Business not found.", 404)

    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(business, field, value)

    await db.commit()
    await db.refresh(business)
    return BusinessResponse.model_validate(business)
