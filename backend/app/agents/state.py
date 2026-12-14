from typing import Any, Literal, TypedDict

IntentType = Literal["faq", "booking", "cancel", "status", "handoff"]


class AgentState(TypedDict):
    # Trusted server-injected context (never overwritten by LLM)
    tenant_id: str
    actor_id: str
    actor_role: str
    customer_id: str
    business_timezone: str
    conversation_id: str
    trace_id: str

    # Turn inputs
    user_message: str
    confirm_pending_action: bool

    # Orchestration & checkpointed fields
    intent: IntentType
    extracted_fields: dict[str, Any]
    retrieved_context: list[dict[str, Any]]
    evidence_status: str
    available_slots: list[dict[str, Any]]
    pending_action: dict[str, Any] | None
    approval_status: str | None
    tool_result: dict[str, Any] | None

    # Output & budgets
    response: str
    outcome: str
    step_count: int
    tool_calls_count: int
    prompt_tokens: int
    completion_tokens: int
    model_used: str