from typing import Any
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.salon import AuditEvent


def record_audit_event(
    db: AsyncSession,
    *,
    business_id: UUID,
    actor_id: UUID | None,
    action: str,
    target_type: str,
    target_id: UUID | str,
    outcome: str = "success",
    details: dict[str, Any] | None = None,
) -> AuditEvent:
    trace_id = structlog.contextvars.get_contextvars().get("trace_id")
    event = AuditEvent(
        business_id=business_id,
        actor_id=actor_id,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        outcome=outcome,
        details=details or {},
        trace_id=trace_id,
    )
    db.add(event)
    return event