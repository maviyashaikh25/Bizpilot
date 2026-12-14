from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ChatMessageRequest(BaseModel):
    conversation_id: UUID | None = None
    customer_id: UUID | None = None
    message: str = Field(min_length=1, max_length=2000)
    confirm_pending_action: bool = False


class ChatMessageResponse(BaseModel):
    conversation_id: UUID
    run_id: UUID
    intent: str
    outcome: str
    response: str
    pending_action: dict[str, Any] | None = None
    available_slots: list[dict[str, Any]] = Field(default_factory=list)
    tool_result: dict[str, Any] | None = None
    citations: list[dict[str, Any]] = Field(default_factory=list)


class ConversationSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    business_id: UUID
    customer_id: UUID | None
    channel: str
    status: str
    created_at: datetime
    updated_at: datetime


class MessageItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    sender_role: str
    content: str
    metadata_json: dict[str, Any]
    created_at: datetime