import asyncio
import time
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.graph import build_agent_graph
from app.agents.state import AgentState
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.integrations.embeddings import EmbeddingProvider
from app.integrations.llm import LLMProvider, get_llm_provider
from app.models.agent import AgentRun, Conversation, Message
from app.models.identity import Business
from app.models.salon import Customer
from app.tenancy.context import TenantContext


async def run_chat_turn(
    db: AsyncSession,
    *,
    ctx: TenantContext,
    user_message: str,
    conversation_id: UUID | None = None,
    customer_id: UUID | None = None,
    confirm_pending_action: bool = False,
    llm_provider: LLMProvider | None = None,
    embedding_provider: EmbeddingProvider | None = None,
) -> tuple[Conversation, AgentRun, dict]:
    settings = get_settings()
    started = time.perf_counter()

    business = await db.scalar(select(Business).where(Business.id == ctx.business_id))
    if business is None:
        raise AppError("NOT_FOUND", "Business not found.", 404)

    resolved_customer_id = await _resolve_customer_id(db, ctx=ctx, explicit_customer_id=customer_id)

    if conversation_id is not None:
        convo = await db.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.business_id == ctx.business_id,
            )
        )
        if convo is None:
            raise AppError("NOT_FOUND", "Conversation not found.", 404)
        if ctx.role == "customer" and convo.actor_id != ctx.user_id:
            raise AppError("FORBIDDEN", "Cannot access another customer's conversation.", 403)
    else:
        convo = Conversation(
            business_id=ctx.business_id,
            actor_id=ctx.user_id,
            customer_id=resolved_customer_id,
            channel="web",
            status="active",
            graph_state={},
        )
        db.add(convo)
        await db.flush()

    db.add(
        Message(
            business_id=ctx.business_id,
            conversation_id=convo.id,
            sender_role="customer" if ctx.role == "customer" else "staff",
            content=user_message.strip(),
        )
    )
    await db.flush()

    saved = convo.graph_state or {}
    trace_id = structlog.contextvars.get_contextvars().get("trace_id") or ""
    initial_state: AgentState = {
        "tenant_id": str(ctx.business_id),
        "actor_id": str(ctx.user_id),
        "actor_role": ctx.role,
        "customer_id": str(convo.customer_id or resolved_customer_id),
        "business_timezone": business.timezone,
        "conversation_id": str(convo.id),
        "trace_id": trace_id,
        "user_message": user_message.strip(),
        "confirm_pending_action": confirm_pending_action,
        "intent": "faq",
        "extracted_fields": saved.get("extracted_fields", {}),
        "retrieved_context": [],
        "evidence_status": "",
        "available_slots": saved.get("available_slots", []),
        "pending_action": saved.get("pending_action"),
        "approval_status": None,
        "tool_result": None,
        "response": "",
        "outcome": "completed",
        "step_count": 0,
        "tool_calls_count": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "model_used": "none",
    }

    compiled = build_agent_graph(
        db=db,
        ctx=ctx,
        llm=llm_provider or get_llm_provider(),
        embedder=embedding_provider,
    )

    try:
        final_state = await asyncio.wait_for(
            compiled.ainvoke(initial_state),
            timeout=settings.agent_wall_clock_seconds,
        )
    except TimeoutError:
        final_state = {
            **initial_state,
            "response": "The assistant took too long to respond. Please try again or use the booking calendar directly.",
            "outcome": "failed",
        }
    except AppError as exc:
        if exc.code == "AGENT_BUDGET_EXCEEDED":
            final_state = {
                **initial_state,
                "response": "I reached the maximum steps for this request. Let me connect you with a staff member.",
                "outcome": "budget_exceeded",
            }
        else:
            raise

    convo.graph_state = {
        "extracted_fields": final_state.get("extracted_fields", {}),
        "available_slots": final_state.get("available_slots", []),
        "pending_action": final_state.get("pending_action"),
    }
    if final_state.get("outcome") == "escalated":
        convo.status = "escalated"

    db.add(
        Message(
            business_id=ctx.business_id,
            conversation_id=convo.id,
            sender_role="assistant",
            content=final_state["response"],
            metadata_json={
                "intent": final_state.get("intent"),
                "outcome": final_state.get("outcome"),
                "tool_result": final_state.get("tool_result"),
            },
        )
    )

    latency_ms = int((time.perf_counter() - started) * 1000)
    run = AgentRun(
        business_id=ctx.business_id,
        conversation_id=convo.id,
        actor_id=ctx.user_id,
        graph_version="v1",
        model=final_state.get("model_used", "none"),
        intent=final_state.get("intent", "faq"),
        outcome=final_state.get("outcome", "completed"),
        latency_ms=latency_ms,
        prompt_tokens=final_state.get("prompt_tokens", 0),
        completion_tokens=final_state.get("completion_tokens", 0),
        tool_calls_count=final_state.get("tool_calls_count", 0),
        trace_id=trace_id or None,
    )
    db.add(run)
    await db.commit()
    await db.refresh(convo)
    await db.refresh(run)
    return convo, run, final_state


async def _resolve_customer_id(
    db: AsyncSession,
    *,
    ctx: TenantContext,
    explicit_customer_id: UUID | None,
) -> UUID:
    if explicit_customer_id is not None:
        cust = await db.scalar(
            select(Customer).where(
                Customer.id == explicit_customer_id,
                Customer.business_id == ctx.business_id,
            )
        )
        if cust is None:
            raise AppError("NOT_FOUND", "Customer not found in this business.", 404)
        if ctx.role == "customer" and cust.user_id != ctx.user_id:
            raise AppError("FORBIDDEN", "Cannot act on another customer's profile.", 403)
        return cust.id

    existing = await db.scalar(
        select(Customer).where(
            Customer.business_id == ctx.business_id,
            Customer.user_id == ctx.user_id,
        )
    )
    if existing is not None:
        return existing.id

    cust = Customer(
        business_id=ctx.business_id,
        user_id=ctx.user_id,
        name=ctx.email.split("@")[0],
        normalized_contact=ctx.email.lower(),
        consent_metadata={"source": "chat"},
    )
    db.add(cust)
    await db.flush()
    return cust.id