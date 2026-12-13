from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.domain.bookings.availability import compute_available_slots
from app.domain.bookings.service import cancel_booking, create_booking
from app.models.salon import Booking, Customer
from app.schemas.domain import (
    BookingCancelRequest,
    BookingCreateRequest,
    BookingResponse,
    SlotResponse,
)
from app.tenancy.context import TenantContext, get_current_tenant_context

router = APIRouter(tags=["bookings"])


@router.get("/availability", response_model=list[SlotResponse])
async def get_availability(
    service_id: UUID,
    start_date: date,
    end_date: date,
    staff_id: UUID | None = None,
    ctx: TenantContext = Depends(get_current_tenant_context),
    db: AsyncSession = Depends(get_db),
) -> list[SlotResponse]:
    slots = await compute_available_slots(
        db,
        business_id=ctx.business_id,
        service_id=service_id,
        start_date=start_date,
        end_date=end_date,
        staff_id=staff_id,
    )
    return [
        SlotResponse(
            staff_id=s.staff_id,
            staff_name=s.staff_name,
            starts_at=s.starts_at,
            ends_at=s.ends_at,
        )
        for s in slots
    ]


@router.post("/bookings", response_model=BookingResponse, status_code=status.HTTP_201_CREATED)
async def create_booking_endpoint(
    payload: BookingCreateRequest,
    ctx: TenantContext = Depends(get_current_tenant_context),
    db: AsyncSession = Depends(get_db),
) -> BookingResponse:
    booking = await create_booking(
        db,
        ctx=ctx,
        customer_id=payload.customer_id,
        service_id=payload.service_id,
        staff_id=payload.staff_id,
        starts_at=payload.starts_at,
        idempotency_key=payload.idempotency_key,
    )
    return BookingResponse.model_validate(booking)


@router.post("/bookings/{booking_id}/cancel", response_model=BookingResponse)
async def cancel_booking_endpoint(
    booking_id: UUID,
    payload: BookingCancelRequest,
    ctx: TenantContext = Depends(get_current_tenant_context),
    db: AsyncSession = Depends(get_db),
) -> BookingResponse:
    booking = await cancel_booking(
        db,
        ctx=ctx,
        booking_id=booking_id,
        reason=payload.reason,
    )
    return BookingResponse.model_validate(booking)


@router.get("/bookings", response_model=list[BookingResponse])
async def list_bookings(
    limit: int = Query(default=50, ge=1, le=100),
    ctx: TenantContext = Depends(get_current_tenant_context),
    db: AsyncSession = Depends(get_db),
) -> list[BookingResponse]:
    stmt = (
        select(Booking)
        .where(Booking.business_id == ctx.business_id)
        .order_by(Booking.starts_at.desc())
        .limit(limit)
    )
    if ctx.role == "customer":
        stmt = stmt.join(
            Customer,
            (Customer.id == Booking.customer_id) & (Customer.business_id == Booking.business_id),
        ).where(Customer.user_id == ctx.user_id)

    rows = (await db.scalars(stmt)).all()
    return [BookingResponse.model_validate(r) for r in rows]
