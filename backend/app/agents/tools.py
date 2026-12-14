from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.domain.bookings.availability import compute_available_slots
from app.domain.bookings.service import cancel_booking, create_booking
from app.models.salon import Booking, BusinessException, BusinessHours, Customer, Service
from app.observability.audit import record_audit_event
from app.tenancy.context import TenantContext


async def search_services_tool(
    db: AsyncSession,
    *,
    ctx: TenantContext,
    query: str = "",
) -> list[dict[str, Any]]:
    stmt = (
        select(Service)
        .where(Service.business_id == ctx.business_id, Service.active.is_(True))
        .order_by(Service.name.asc())
    )
    rows = list((await db.scalars(stmt)).all())
    q = query.strip().lower()
    if q:
        filtered = [s for s in rows if q in s.name.lower()]
        if filtered:
            rows = filtered

    return [
        {
            "service_id": str(s.id),
            "name": s.name,
            "duration_minutes": s.duration_minutes,
            "price": str(s.price),
            "active": s.active,
        }
        for s in rows
    ]


async def get_business_hours_tool(
    db: AsyncSession,
    *,
    ctx: TenantContext,
    start_date: date,
    end_date: date,
) -> dict[str, Any]:
    hours = list(
        (
            await db.scalars(
                select(BusinessHours)
                .where(BusinessHours.business_id == ctx.business_id)
                .order_by(BusinessHours.weekday.asc())
            )
        ).all()
    )
    exceptions = list(
        (
            await db.scalars(
                select(BusinessException).where(
                    BusinessException.business_id == ctx.business_id,
                    BusinessException.exception_date >= start_date,
                    BusinessException.exception_date <= end_date,
                )
            )
        ).all()
    )
    return {
        "regular_hours": [
            {
                "weekday": h.weekday,
                "open_time": h.open_time.isoformat() if h.open_time else None,
                "close_time": h.close_time.isoformat() if h.close_time else None,
                "is_closed": h.is_closed,
            }
            for h in hours
        ],
        "exceptions": [
            {
                "date": e.exception_date.isoformat(),
                "is_closed": e.is_closed,
                "reason": e.reason,
            }
            for e in exceptions
        ],
    }


async def check_availability_tool(
    db: AsyncSession,
    *,
    ctx: TenantContext,
    service_id: UUID,
    start_date: date,
    end_date: date,
    staff_id: UUID | None = None,
) -> list[dict[str, Any]]:
    slots = await compute_available_slots(
        db,
        business_id=ctx.business_id,
        service_id=service_id,
        start_date=start_date,
        end_date=end_date,
        staff_id=staff_id,
    )
    return [
        {
            "staff_id": str(s.staff_id),
            "staff_name": s.staff_name,
            "starts_at": s.starts_at.isoformat(),
            "ends_at": s.ends_at.isoformat(),
        }
        for s in slots
    ]


async def create_booking_tool(
    db: AsyncSession,
    *,
    ctx: TenantContext,
    customer_id: UUID,
    service_id: UUID,
    staff_id: UUID,
    starts_at: datetime,
    idempotency_key: str,
    confirmed_by_user: bool,
) -> dict[str, Any]:
    if not confirmed_by_user:
        raise AppError("CONFIRMATION_REQUIRED", "Customer confirmation is required before booking.", 422)

    booking = await create_booking(
        db,
        ctx=ctx,
        customer_id=customer_id,
        service_id=service_id,
        staff_id=staff_id,
        starts_at=starts_at,
        idempotency_key=idempotency_key,
    )
    return {
        "booking_id": str(booking.id),
        "status": booking.status,
        "starts_at": booking.starts_at.isoformat(),
        "ends_at": booking.ends_at.isoformat(),
        "staff_id": str(booking.staff_id),
        "service_id": str(booking.service_id),
    }


async def cancel_booking_tool(
    db: AsyncSession,
    *,
    ctx: TenantContext,
    booking_id: UUID,
    reason: str | None,
    confirmed_by_user: bool,
) -> dict[str, Any]:
    if not confirmed_by_user:
        raise AppError("CONFIRMATION_REQUIRED", "Explicit confirmation is required to cancel.", 422)

    booking = await cancel_booking(db, ctx=ctx, booking_id=booking_id, reason=reason)
    return {
        "booking_id": str(booking.id),
        "status": booking.status,
        "cancelled_at": booking.cancelled_at.isoformat() if booking.cancelled_at else None,
    }


async def get_booking_status_tool(
    db: AsyncSession,
    *,
    ctx: TenantContext,
    booking_id: UUID | None = None,
) -> list[dict[str, Any]]:
    stmt = (
        select(Booking)
        .where(Booking.business_id == ctx.business_id)
        .order_by(Booking.starts_at.desc())
        .limit(5)
    )
    if booking_id is not None:
        stmt = stmt.where(Booking.id == booking_id)
    if ctx.role == "customer":
        stmt = stmt.join(
            Customer,
            (Customer.id == Booking.customer_id) & (Customer.business_id == Booking.business_id),
        ).where(Customer.user_id == ctx.user_id)

    rows = list((await db.scalars(stmt)).all())
    return [
        {
            "booking_id": str(b.id),
            "status": b.status,
            "starts_at": b.starts_at.isoformat(),
            "ends_at": b.ends_at.isoformat(),
            "service_id": str(b.service_id),
            "staff_id": str(b.staff_id),
        }
        for b in rows
    ]


def request_human_handoff_tool(
    db: AsyncSession,
    *,
    ctx: TenantContext,
    conversation_id: UUID,
    summary: str,
) -> dict[str, Any]:
    record_audit_event(
        db,
        business_id=ctx.business_id,
        actor_id=ctx.user_id,
        action="agent.handoff_requested",
        target_type="conversation",
        target_id=conversation_id,
        details={"summary": summary[:300]},
    )
    return {"escalated": True, "summary": summary[:300]}