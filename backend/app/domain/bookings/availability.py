from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.models.identity import Business
from app.models.salon import (
    Booking,
    BusinessException,
    BusinessHours,
    Service,
    StaffResource,
    StaffService,
)


@dataclass(frozen=True)
class AvailableSlot:
    staff_id: UUID
    staff_name: str
    starts_at: datetime
    ends_at: datetime


async def compute_available_slots(
    db: AsyncSession,
    *,
    business_id: UUID,
    service_id: UUID,
    start_date: date,
    end_date: date,
    staff_id: UUID | None = None,
    slot_step_minutes: int = 30,
) -> list[AvailableSlot]:
    if end_date < start_date or (end_date - start_date).days > 14:
        raise AppError("INVALID_DATE_RANGE", "Date range must be between 1 and 15 days.", 422)

    business = await db.scalar(select(Business).where(Business.id == business_id))
    if business is None:
        raise AppError("NOT_FOUND", "Business not found.", 404)

    service = await db.scalar(
        select(Service).where(
            Service.id == service_id,
            Service.business_id == business_id,
            Service.active.is_(True),
        )
    )
    if service is None:
        raise AppError("NOT_FOUND", "Active service not found.", 404)

    staff_stmt = (
        select(StaffResource)
        .join(
            StaffService,
            (StaffService.staff_id == StaffResource.id)
            & (StaffService.business_id == StaffResource.business_id),
        )
        .where(
            StaffResource.business_id == business_id,
            StaffResource.active.is_(True),
            StaffService.service_id == service_id,
        )
    )
    if staff_id is not None:
        staff_stmt = staff_stmt.where(StaffResource.id == staff_id)

    staff_list = list((await db.scalars(staff_stmt)).all())
    if not staff_list:
        return []

    hours_rows = list(
        (await db.scalars(select(BusinessHours).where(BusinessHours.business_id == business_id))).all()
    )
    hours_by_weekday = {h.weekday: h for h in hours_rows}

    exc_rows = list(
        (
            await db.scalars(
                select(BusinessException).where(
                    BusinessException.business_id == business_id,
                    BusinessException.exception_date >= start_date,
                    BusinessException.exception_date <= end_date,
                )
            )
        ).all()
    )
    exc_by_date = {e.exception_date: e for e in exc_rows}

    tz = ZoneInfo(business.timezone)
    range_start_utc = datetime.combine(start_date, time.min, tzinfo=tz).astimezone(timezone.utc)
    range_end_utc = datetime.combine(
        end_date + timedelta(days=1), time.min, tzinfo=tz
    ).astimezone(timezone.utc)

    staff_ids = [s.id for s in staff_list]
    existing_bookings = list(
        (
            await db.scalars(
                select(Booking).where(
                    Booking.business_id == business_id,
                    Booking.staff_id.in_(staff_ids),
                    Booking.status.in_(["pending", "confirmed"]),
                    Booking.ends_at > range_start_utc,
                    Booking.starts_at < range_end_utc,
                )
            )
        ).all()
    )

    booked_by_staff: dict[UUID, list[tuple[datetime, datetime]]] = {sid: [] for sid in staff_ids}
    for b in existing_bookings:
        booked_by_staff[b.staff_id].append((b.starts_at, b.ends_at))

    now_utc = datetime.now(timezone.utc)
    block_delta = timedelta(minutes=service.duration_minutes + service.buffer_minutes)
    step_delta = timedelta(minutes=slot_step_minutes)
    slots: list[AvailableSlot] = []

    current_day = start_date
    while current_day <= end_date:
        open_t, close_t = _resolve_day_window(current_day, hours_by_weekday, exc_by_date)
        if open_t is not None and close_t is not None and open_t < close_t:
            day_open_utc = datetime.combine(current_day, open_t, tzinfo=tz).astimezone(timezone.utc)
            day_close_utc = datetime.combine(current_day, close_t, tzinfo=tz).astimezone(timezone.utc)

            cursor = day_open_utc
            while cursor + block_delta <= day_close_utc:
                slot_end = cursor + block_delta
                if cursor > now_utc:
                    for member in staff_list:
                        if not _overlaps(cursor, slot_end, booked_by_staff[member.id]):
                            slots.append(
                                AvailableSlot(
                                    staff_id=member.id,
                                    staff_name=member.name,
                                    starts_at=cursor,
                                    ends_at=slot_end,
                                )
                            )
                cursor += step_delta

        current_day += timedelta(days=1)

    return slots


def _resolve_day_window(
    day: date,
    hours_by_weekday: dict[int, BusinessHours],
    exc_by_date: dict[date, BusinessException],
) -> tuple[time | None, time | None]:
    exc = exc_by_date.get(day)
    if exc is not None:
        if exc.is_closed:
            return None, None
        return exc.open_time, exc.close_time

    regular = hours_by_weekday.get(day.weekday())
    if regular is None or regular.is_closed:
        return None, None
    return regular.open_time, regular.close_time


def _overlaps(
    starts_at: datetime,
    ends_at: datetime,
    existing: list[tuple[datetime, datetime]],
) -> bool:
    return any(starts_at < ex_end and ends_at > ex_start for ex_start, ex_end in existing)