from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.models.salon import AuditEvent
from app.schemas.domain import AuditEventResponse
from app.tenancy.context import TenantContext, require_roles

router = APIRouter(prefix="/audit-events", tags=["audit"])


@router.get("", response_model=list[AuditEventResponse])
async def list_audit_events(
    limit: int = Query(default=50, ge=1, le=200),
    ctx: TenantContext = Depends(require_roles("owner", "manager")),
    db: AsyncSession = Depends(get_db),
) -> list[AuditEventResponse]:
    rows = (
        await db.scalars(
            select(AuditEvent)
            .where(AuditEvent.business_id == ctx.business_id)
            .order_by(AuditEvent.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [AuditEventResponse.model_validate(r) for r in rows]
