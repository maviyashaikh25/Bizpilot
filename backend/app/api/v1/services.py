from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.db.session import get_db
from app.models.salon import (
    BusinessException,
    BusinessHours,
    Customer,
    Service,
    StaffResource,
    StaffService,
)
from app.observability.audit import record_audit_event
from app.schemas.domain import (
    BusinessExceptionCreateRequest,
    BusinessHourItem,
    CustomerCreateRequest,
    CustomerResponse,
    ServiceCreateRequest,
    ServiceResponse,
    StaffCreateRequest,
    StaffResponse,
)
from app.tenancy.context import TenantContext, get_current_tenant_context, require_roles

router = APIRouter(tags=["catalog"])


@router.get("/services", response_model=list[ServiceResponse])
async def list_services(
    ctx: TenantContext = Depends(get_current_tenant_context),
    db: AsyncSession = Depends(get_db),
) -> list[ServiceResponse]:
    rows = (
        await db.scalars(
            select(Service)
            .where(Service.business_id == ctx.business_id)
            .order_by(Service.name.asc())
        )
    ).all()
    return [ServiceResponse.model_validate(r) for r in rows]


@router.post("/services", response_model=ServiceResponse, status_code=status.HTTP_201_CREATED)
async def create_service(
    payload: ServiceCreateRequest,
    ctx: TenantContext = Depends(require_roles("owner", "manager")),
    db: AsyncSession = Depends(get_db),
) -> ServiceResponse:
    service = Service(business_id=ctx.business_id, **payload.model_dump())
    db.add(service)
    await db.flush()
    record_audit_event(
        db,
        business_id=ctx.business_id,
        actor_id=ctx.user_id,
        action="service.created",
        target_type="service",
        target_id=service.id,
        details={"name": service.name},
    )
    await db.commit()
    await db.refresh(service)
    return ServiceResponse.model_validate(service)


@router.get("/staff", response_model=list[StaffResponse])
async def list_staff(
    ctx: TenantContext = Depends(get_current_tenant_context),
    db: AsyncSession = Depends(get_db),
) -> list[StaffResponse]:
    rows = (
        await db.scalars(
            select(StaffResource)
            .where(StaffResource.business_id == ctx.business_id)
            .order_by(StaffResource.name.asc())
        )
    ).all()
    return [StaffResponse.model_validate(r) for r in rows]


@router.post("/staff", response_model=StaffResponse, status_code=status.HTTP_201_CREATED)
async def create_staff(
    payload: StaffCreateRequest,
    ctx: TenantContext = Depends(require_roles("owner", "manager")),
    db: AsyncSession = Depends(get_db),
) -> StaffResponse:
    staff = StaffResource(business_id=ctx.business_id, **payload.model_dump())
    db.add(staff)
    await db.commit()
    await db.refresh(staff)
    return StaffResponse.model_validate(staff)


@router.post("/staff/{staff_id}/services/{service_id}", status_code=status.HTTP_204_NO_CONTENT)
async def assign_service_to_staff(
    staff_id: UUID,
    service_id: UUID,
    ctx: TenantContext = Depends(require_roles("owner", "manager")),
    db: AsyncSession = Depends(get_db),
) -> None:
    staff = await db.scalar(
        select(StaffResource).where(
            StaffResource.id == staff_id, StaffResource.business_id == ctx.business_id
        )
    )
    service = await db.scalar(
        select(Service).where(Service.id == service_id, Service.business_id == ctx.business_id)
    )
    if staff is None or service is None:
        raise AppError("NOT_FOUND", "Staff or service not found.", 404)

    existing = await db.scalar(
        select(StaffService).where(
            StaffService.business_id == ctx.business_id,
            StaffService.staff_id == staff_id,
            StaffService.service_id == service_id,
        )
    )
    if existing is None:
        db.add(StaffService(business_id=ctx.business_id, staff_id=staff_id, service_id=service_id))
        await db.commit()


@router.put("/businesses/me/hours", response_model=list[BusinessHourItem])
async def upsert_business_hours(
    items: list[BusinessHourItem],
    ctx: TenantContext = Depends(require_roles("owner", "manager")),
    db: AsyncSession = Depends(get_db),
) -> list[BusinessHourItem]:
    for item in items:
        existing = await db.scalar(
            select(BusinessHours).where(
                BusinessHours.business_id == ctx.business_id,
                BusinessHours.weekday == item.weekday,
            )
        )
        if existing is None:
            db.add(BusinessHours(business_id=ctx.business_id, **item.model_dump()))
        else:
            existing.open_time = item.open_time
            existing.close_time = item.close_time
            existing.is_closed = item.is_closed

    await db.commit()
    return items


@router.post("/businesses/me/exceptions", status_code=status.HTTP_201_CREATED)
async def add_business_exception(
    payload: BusinessExceptionCreateRequest,
    ctx: TenantContext = Depends(require_roles("owner", "manager")),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    exc = BusinessException(business_id=ctx.business_id, **payload.model_dump())
    db.add(exc)
    await db.commit()
    return {"status": "created"}


@router.post("/customers", response_model=CustomerResponse, status_code=status.HTTP_201_CREATED)
async def create_customer(
    payload: CustomerCreateRequest,
    ctx: TenantContext = Depends(require_roles("owner", "manager", "staff")),
    db: AsyncSession = Depends(get_db),
) -> CustomerResponse:
    contact = payload.normalized_contact.strip().lower()
    existing = await db.scalar(
        select(Customer).where(
            Customer.business_id == ctx.business_id,
            Customer.normalized_contact == contact,
        )
    )
    if existing is not None:
        return CustomerResponse.model_validate(existing)

    customer = Customer(
        business_id=ctx.business_id,
        name=payload.name.strip(),
        normalized_contact=contact,
        consent_metadata=payload.consent_metadata,
    )
    db.add(customer)
    await db.commit()
    await db.refresh(customer)
    return CustomerResponse.model_validate(customer)


@router.get("/customers", response_model=list[CustomerResponse])
async def list_customers(
    ctx: TenantContext = Depends(require_roles("owner", "manager", "staff")),
    db: AsyncSession = Depends(get_db),
) -> list[CustomerResponse]:
    rows = (
        await db.scalars(
            select(Customer)
            .where(Customer.business_id == ctx.business_id)
            .order_by(Customer.created_at.desc())
            .limit(100)
        )
    ).all()
    return [CustomerResponse.model_validate(r) for r in rows]

    service = await db.scalar(
        select(Service).where(Service.id == service_id, Service.business_id == ctx.business_id)
    )
    if staff is None or service is None:
        raise AppError("NOT_FOUND", "Staff or service not found.", 404)

    existing = await db.scalar(
        select(StaffService).where(
            StaffService.business_id == ctx.business_id,
            StaffService.staff_id == staff_id,
            StaffService.service_id == service_id,
        )
    )
    if existing is None:
        db.add(StaffService(business_id=ctx.business_id, staff_id=staff_id, service_id=service_id))
        await db.commit()


@router.put("/businesses/me/hours", response_model=list[BusinessHourItem])
async def upsert_business_hours(
    items: list[BusinessHourItem],
    ctx: TenantContext = Depends(require_roles("owner", "manager")),
    db: AsyncSession = Depends(get_db),
) -> list[BusinessHourItem]:
    for item in items:
        existing = await db.scalar(
            select(BusinessHours).where(
                BusinessHours.business_id == ctx.business_id,
                BusinessHours.weekday == item.weekday,
            )
        )
        if existing is None:
            db.add(BusinessHours(business_id=ctx.business_id, **item.model_dump()))
        else:
            existing.open_time = item.open_time
            existing.close_time = item.close_time
            existing.is_closed = item.is_closed

    await db.commit()
    return items


@router.post("/businesses/me/exceptions", status_code=status.HTTP_201_CREATED)
async def add_business_exception(
    payload: BusinessExceptionCreateRequest,
    ctx: TenantContext = Depends(require_roles("owner", "manager")),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    exc = BusinessException(business_id=ctx.business_id, **payload.model_dump())
    db.add(exc)
    await db.commit()
    return {"status": "created"}


@router.post("/customers", response_model=CustomerResponse, status_code=status.HTTP_201_CREATED)
async def create_customer(
    payload: CustomerCreateRequest,
    ctx: TenantContext = Depends(require_roles("owner", "manager", "staff")),
    db: AsyncSession = Depends(get_db),
) -> CustomerResponse:
    contact = payload.normalized_contact.strip().lower()
    existing = await db.scalar(
        select(Customer).where(
            Customer.business_id == ctx.business_id,
            Customer.normalized_contact == contact,
        )
    )
    if existing is not None:
        return CustomerResponse.model_validate(existing)

    customer = Customer(
        business_id=ctx.business_id,
        name=payload.name.strip(),
        normalized_contact=contact,
        consent_metadata=payload.consent_metadata,
    )
    db.add(customer)
    await db.commit()
    await db.refresh(customer)
    return CustomerResponse.model_validate(customer)


@router.get("/customers", response_model=list[CustomerResponse])
async def list_customers(
    ctx: TenantContext = Depends(require_roles("owner", "manager", "staff")),
    db: AsyncSession = Depends(get_db),
) -> list[CustomerResponse]:
    rows = (
        await db.scalars(
            select(Customer)
            .where(Customer.business_id == ctx.business_id)
            .order_by(Customer.created_at.desc())
            .limit(100)
        )
    ).all()
    return [CustomerResponse.model_validate(r) for r in rows]