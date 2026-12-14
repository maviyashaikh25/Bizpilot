from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.runner import run_chat_turn
from app.core.exceptions import AppError
from app.db.session import get_db
from app.models.agent import Conversation, Message
from app.schemas.chat import (
    ChatMessageRequest,
    ChatMessageResponse,
    ConversationSummaryResponse,
    MessageItemResponse,
)
from app.tenancy.context import TenantContext, get_current_tenant_context

router = APIRouter(prefix="/chat", tags=["chat"])


@router.post("/messages", response_model=ChatMessageResponse)
async def post_chat_message(
    payload: ChatMessageRequest,
    ctx: TenantContext = Depends(get_current_tenant_context),
    db: AsyncSession = Depends(get_db),
) -> ChatMessageResponse:
    convo, run, final_state = await run_chat_turn(
        db,
        ctx=ctx,
        user_message=payload.message,
        conversation_id=payload.conversation_id,
        customer_id=payload.customer_id,
        confirm_pending_action=payload.confirm_pending_action,
    )
    return ChatMessageResponse(
        conversation_id=convo.id,
        run_id=run.id,
        intent=run.intent,
        outcome=run.outcome,
        response=final_state["response"],
        pending_action=final_state.get("pending_action"),
        available_slots=final_state.get("available_slots", []),
        tool_result=final_state.get("tool_result"),
        citations=final_state.get("retrieved_context", []) if run.intent == "faq" else [],
    )


@router.get("/conversations", response_model=list[ConversationSummaryResponse])
async def list_conversations(
    ctx: TenantContext = Depends(get_current_tenant_context),
    db: AsyncSession = Depends(get_db),
) -> list[ConversationSummaryResponse]:
    stmt = (
        select(Conversation)
        .where(Conversation.business_id == ctx.business_id)
        .order_by(Conversation.updated_at.desc())
        .limit(50)
    )
    if ctx.role == "customer":
        stmt = stmt.where(Conversation.actor_id == ctx.user_id)
    rows = (await db.scalars(stmt)).all()
    return [ConversationSummaryResponse.model_validate(r) for r in rows]


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageItemResponse])
async def list_conversation_messages(
    conversation_id: UUID,
    ctx: TenantContext = Depends(get_current_tenant_context),
    db: AsyncSession = Depends(get_db),
) -> list[MessageItemResponse]:
    convo = await db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.business_id == ctx.business_id,
        )
    )
    if convo is None:
        raise AppError("NOT_FOUND", "Conversation not found.", 404)
    if ctx.role == "customer" and convo.actor_id != ctx.user_id:
        raise AppError("FORBIDDEN", "Cannot view another customer's messages.", 403)

    rows = (
        await db.scalars(
            select(Message)
            .where(
                Message.business_id == ctx.business_id,
                Message.conversation_id == conversation_id,
            )
            .order_by(Message.created_at.asc())
        )
    ).all()
    return [MessageItemResponse.model_validate(r) for r in rows]