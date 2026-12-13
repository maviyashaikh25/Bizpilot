from datetime import datetime, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.models.identity import Business
from app.models.salon import (
    Booking,
    BusinessException,
    BusinessHours,
    Customer,
    Service,
    StaffResource,
    StaffService,
)
from app.observability.audit import record_audit_event
from app.tenancy.context import TenantContext


async def create_booking(
    db: AsyncSession,
    *,
    ctx: TenantContext,
    customer_id: UUID,
    service_id: UUID,
    staff_id: UUID,
    starts_at: datetime,
    idempotency_key: str,
) -> Booking:
    if starts_at.tzinfo is None:
        raise AppError("VALIDATION_ERROR", "starts_at must include timezone info.", 422)

    starts_utc = starts_at.astimezone(timezone.utc)

    # Fast-path idempotent replay check
    existing = await db.scalar(
        select(Booking).where(
            Booking.business_id == ctx.business_id,
            Booking.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        return existing

    business = await db.scalar(select(Business).where(Business.id == ctx.business_id))
    customer = await db.scalar(
        select(Customer).where(
            Customer.id == customer_id,
            Customer.business_id == ctx.business_id,
        )
    )
    service = await db.scalar(
        select(Service).where(
            Service.id == service_id,
            Service.business_id == ctx.business_id,
            Service.active.is_(True),
        )
    )
    staff = await db.scalar(
        select(StaffResource).where(
            StaffResource.id == staff_id,
            StaffResource.business_id == ctx.business_id,
            StaffResource.active.is_(True),
        )
    )
    if business is None or customer is None or service is None or staff is None:
        raise AppError("NOT_FOUND", "Customer, active service, or active staff not found.", 404)

    if ctx.role == "customer" and customer.user_id != ctx.user_id:
        raise AppError("FORBIDDEN", "Customers can only book for their own profile.", 403)

    link = await db.scalar(
        select(StaffService).where(
            StaffService.business_id == ctx.business_id,
            StaffService.staff_id == staff_id,
            StaffService.service_id == service_id,
        )
    )
    if link is None:
        raise AppError("STAFF_SERVICE_MISMATCH", "Selected staff does not perform this service.", 422)

    ends_utc = starts_utc + timedelta(minutes=service.duration_minutes + service.buffer_minutes)
    await _validate_within_business_hours(db, business, starts_utc, ends_utc)

    booking = Booking(
        business_id=ctx.business_id,
        customer_id=customer_id,
        service_id=service_id,
        staff_id=staff_id,
        starts_at=starts_utc,
        ends_at=ends_utc,
        status="confirmed",
        idempotency_key=idempotency_key,
    )
    db.add(booking)
    await db.flush()

    record_audit_event(
        db,
        business_id=ctx.business_id,
        actor_id=ctx.user_id,
        action="booking.created",
        target_type="booking",
        target_id=booking.id,
        details={
            "service_id": str(service_id),
            "staff_id": str(staff_id),
            "starts_at": starts_utc.isoformat(),
            "idempotency_key": idempotency_key,
        },
    )

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        err_text = str(exc)
        if "uq_bookings_business_idempotency" in err_text:
            replayed = await db.scalar(
                select(Booking).where(
                    Booking.business_id == ctx.business_id,
                    Booking.idempotency_key == idempotency_key,
                )
            )
            if replayed is not None:
                return replayed
        if "no_overlapping_active_bookings" in err_text or "ExclusionViolationError" in err_text:
            raise AppError(
                "BOOKING_SLOT_UNAVAILABLE",
                "That time is no longer available.",
                status_code=409,
            ) from exc
        raise

    await db.refresh(booking)
    return booking


async def cancel_booking(
    db: AsyncSession,
    *,
    ctx: TenantContext,
    booking_id: UUID,
    reason: str | None = None,
) -> Booking:
    booking = await db.scalar(
        select(Booking).where(
            Booking.id == booking_id,
            Booking.business_id == ctx.business_id,
        )
    )
    if booking is None:
        raise AppError("NOT_FOUND", "Booking not found.", 404)

    if ctx.role == "customer":
        customer = await db.scalar(
            select(Customer).where(
                Customer.id == booking.customer_id,
                Customer.business_id == ctx.business_id,
            )
        )
        if customer is None or customer.user_id != ctx.user_id:
            raise AppError("FORBIDDEN", "You can only cancel your own booking.", 403)

    if booking.status == "cancelled":
        return booking
    if booking.status not in {"pending", "confirmed"}:
        raise AppError("INVALID_BOOKING_STATE", "Only active bookings can be cancelled.", 409)

    business = await db.scalar(select(Business).where(Business.id == ctx.business_id))
    notice_hours = int((business.booking_policy or {}).get("cancellation_notice_hours", 0)) if business else 0
    if ctx.role == "customer" and notice_hours > 0:
        cutoff = booking.starts_at - timedelta(hours=notice_hours)
        if datetime.now(timezone.utc) > cutoff:
            raise AppError(
                "CANCELLATION_WINDOW_CLOSED",
                f"Cancellations require at least {notice_hours} hours notice.",
                422,
            )

    booking.status = "cancelled"
    booking.cancellation_reason = reason
    booking.cancelled_at = datetime.now(timezone.utc)

    record_audit_event(
        db,
        business_id=ctx.business_id,
        actor_id=ctx.user_id,
        action="booking.cancelled",
        target_type="booking",
        target_id=booking.id,
        details={"reason": reason or ""},
    )

    await db.commit()
    await db.refresh(booking)
    return booking


async def _validate_within_business_hours(
    db: AsyncSession,
    business: Business,
    starts_utc: datetime,
    ends_utc: datetime,
) -> None:
    now_utc = datetime.now(timezone.utc)
    if starts_utc <= now_utc:
        raise AppError("BOOKING_IN_PAST", "Cannot book a slot in the past.", 422)

    tz = ZoneInfo(business.timezone)
    local_start = starts_utc.astimezone(tz)
    local_end = ends_utc.astimezone(tz)
    if local_start.date() != local_end.date():
        raise AppError("OUTSIDE_BUSINESS_HOURS", "Booking cannot span across midnight.", 422)

    exc = await db.scalar(
        select(BusinessException).where(
            BusinessException.business_id == business.id,
            BusinessException.exception_date == local_start.date(),
        )
    )
    if exc is not None:
        if exc.is_closed or exc.open_time is None or exc.close_time is None:
            raise AppError("OUTSIDE_BUSINESS_HOURS", "Business is closed on this date.", 422)
        open_t, close_t = exc.open_time, exc.close_time
    else:
        regular = await db.scalar(
            select(BusinessHours).where(
                BusinessHours.business_id == business.id,
                BusinessHours.weekday == local_start.weekday(),
            )
        )
        if regular is None or regular.is_closed or regular.open_time is None or regular.close_time is None:
            raise AppError("OUTSIDE_BUSINESS_HOURS", "Business is closed on this weekday.", 422)
        open_t, close_t = regular.open_time, regular.close_time

    if local_start.time() < open_t or local_end.time() > close_t:
        raise AppError("OUTSIDE_BUSINESS_HOURS", "Requested time is outside business hours.", 422)
