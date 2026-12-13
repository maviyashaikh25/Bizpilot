from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ServiceCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    duration_minutes: int = Field(ge=5, le=480)
    price: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    buffer_minutes: int = Field(default=0, ge=0, le=120)
    active: bool = True


class ServiceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    business_id: UUID
    name: str
    duration_minutes: int
    price: Decimal
    buffer_minutes: int
    active: bool


class StaffCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    resource_type: str = Field(default="stylist", max_length=50)
    active: bool = True


class StaffResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    business_id: UUID
    name: str
    resource_type: str
    active: bool


class BusinessHourItem(BaseModel):
    weekday: int = Field(ge=0, le=6)
    open_time: time | None = None
    close_time: time | None = None
    is_closed: bool = False


class BusinessExceptionCreateRequest(BaseModel):
    exception_date: date
    is_closed: bool = True
    open_time: time | None = None
    close_time: time | None = None
    reason: str | None = Field(default=None, max_length=200)


class CustomerCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    normalized_contact: str = Field(min_length=3, max_length=255)
    consent_metadata: dict[str, Any] = Field(default_factory=dict)


class CustomerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    business_id: UUID
    name: str
    normalized_contact: str
    consent_metadata: dict[str, Any]


class SlotResponse(BaseModel):
    staff_id: UUID
    staff_name: str
    starts_at: datetime
    ends_at: datetime


class BookingCreateRequest(BaseModel):
    customer_id: UUID
    service_id: UUID
    staff_id: UUID
    starts_at: datetime
    idempotency_key: str = Field(min_length=8, max_length=128)


class BookingCancelRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class BookingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    business_id: UUID
    customer_id: UUID
    service_id: UUID
    staff_id: UUID
    starts_at: datetime
    ends_at: datetime
    status: str
    idempotency_key: str
    cancellation_reason: str | None
    cancelled_at: datetime | None


class AuditEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    business_id: UUID
    actor_id: UUID | None
    action: str
    target_type: str
    target_id: str
    outcome: str
    details: dict[str, Any]
    trace_id: str | None
    created_at: datetime
