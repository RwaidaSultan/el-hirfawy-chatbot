
"""Domain models: request lifecycle and per-conversation state."""

from datetime import datetime, timezone
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class RequestStatus(StrEnum):
    """Request lifecycle."""

    NEW = "NEW"
    COLLECTING_INFORMATION = "COLLECTING_INFORMATION"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
    READY_FOR_REVIEW = "READY_FOR_REVIEW"
    CONFIRMED = "CONFIRMED"
    SUBMITTED = "SUBMITTED"
    CANCELLED = "CANCELLED"


# CONFIRMED is deliberately NOT terminal.
# The request must remain available until the backend confirms submission.
TERMINAL_STATUSES = frozenset(
    {
        RequestStatus.SUBMITTED,
        RequestStatus.CANCELLED,
    }
)


# Only the backend should move a confirmed request to SUBMITTED,
# after it has successfully created the real service request.
ALLOWED_TRANSITIONS: dict[RequestStatus, frozenset[RequestStatus]] = {
    RequestStatus.NEW: frozenset(
        {
            RequestStatus.CANCELLED,
        }
    ),
    RequestStatus.COLLECTING_INFORMATION: frozenset(
        {
            RequestStatus.CANCELLED,
        }
    ),
    RequestStatus.NEEDS_CLARIFICATION: frozenset(
        {
            RequestStatus.CANCELLED,
        }
    ),
    RequestStatus.READY_FOR_REVIEW: frozenset(
        {
            RequestStatus.CONFIRMED,
            RequestStatus.CANCELLED,
        }
    ),
    RequestStatus.CONFIRMED: frozenset(
        {
            RequestStatus.SUBMITTED,
            RequestStatus.CANCELLED,
        }
    ),
    RequestStatus.SUBMITTED: frozenset(),
    RequestStatus.CANCELLED: frozenset(),
}


class Source(StrEnum):
    """Who supplied a value."""

    CUSTOMER = "customer"
    AI_INFERRED = "ai_inferred"
    BACKEND = "backend"
    SYSTEM = "system"


class ChatTurn(BaseModel):
    message_id: str
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime


class RequestData(BaseModel):
    """Collected request information and customer-provided inputs."""

    service_name: str | None = None
    category_id: str | None = None
    category_name: str | None = None

    title: str | None = None
    address: str | None = None
    description: str | None = None
    description_sufficient: bool = False

    # How many times the LLM asked for a more detailed description for
    # this request. Python caps this (MAX_DESCRIPTION_CLARIFICATIONS) so the
    # LLM can delay readiness but never block it forever.
    description_clarifications: int = 0

    # Inputs used by the deterministic pricing engine.
    pricing_service_key: str | None = None
    quantity: float | None = None

    # Examples: low, normal, medium, high, expanded.
    complexity: str | None = None

    # Customer budget in EGP.
    # These values are NOT used to calculate the service estimate.
    budget_min_egp: float | None = None
    budget_max_egp: float | None = None

    # Pricing inputs already requested from the customer.
    pricing_inputs_asked: list[str] = Field(default_factory=list)

    # Field name -> Source value.
    provenance: dict[str, str] = Field(default_factory=dict)


class ConversationState(BaseModel):
    conversation_id: str
    user_id: str | None = None

    status: RequestStatus = RequestStatus.NEW

    data: RequestData = Field(default_factory=RequestData)
    history: list[ChatTurn] = Field(default_factory=list)

    # Multi-problem handling.
    awaiting_choice: bool = False
    service_options: list[str] = Field(default_factory=list)

    # request:ready idempotency.
    version: int = 0
    payload_hash: str | None = None
    last_emitted_key: str | None = None

    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
