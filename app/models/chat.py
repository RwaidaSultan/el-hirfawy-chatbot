
"""HTTP API contract (camelCase on the wire, EGP internally and externally)."""

from datetime import datetime
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from pydantic.alias_generators import to_camel

from app.core.config import settings
from app.models.conversation import RequestStatus


class CamelModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        serialize_by_alias=True,
        use_enum_values=True,
    )


# ---------------------------------------------------------------- requests

ChatActionId = Literal["confirm", "edit", "cancel"]


class ChatRequest(CamelModel):
    """One customer turn: EITHER free text (`message`) OR a button (`action`)."""

    message: str | None = Field(
        default=None,
        min_length=1,
        max_length=settings.MAX_MESSAGE_CHARS,
        description="Customer message",
    )

    # Button pressed on the Request Summary: confirm | edit | cancel.
    action: ChatActionId | None = None

    # Optional only because the first message creates a new conversation.
    conversation_id: str | None = Field(
        default=None,
        max_length=100,
    )

    # Required: supplied by the MAIN BACKEND after authenticating the user.
    # The AI service never receives or trusts the Flutter token itself.
    user_id: str = Field(
        min_length=1,
        max_length=100,
    )

    @field_validator("user_id", mode="before")
    @classmethod
    def validate_user_id(cls, value):
        if not isinstance(value, str):
            raise ValueError("user_id must be a non-empty string")

        value = value.strip()

        if not value:
            raise ValueError("user_id must not be empty")

        return value

    @model_validator(mode="after")
    def validate_message_or_action(self):
        if (self.message is None) == (self.action is None):
            raise ValueError("send exactly one of `message` or `action`")

        return self


class ChatStartRequest(CamelModel):
    """Open a chat screen: creates the conversation and the welcome message,
    or resumes an existing conversation."""

    user_id: str = Field(min_length=1, max_length=100)
    conversation_id: str | None = Field(default=None, max_length=100)

    @field_validator("user_id", mode="before")
    @classmethod
    def validate_user_id(cls, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("user_id must be a non-empty string")

        return value.strip()


class StatusUpdateRequest(CamelModel):
    status: RequestStatus

    # Recommended for CONFIRMED / SUBMITTED. The `idempotencyKey` of the
    # `requestPayload` the Main Backend actually used. When supplied and it
    # no longer matches the conversation's current payload version, the
    # callback is rejected with 409 PAYLOAD_VERSION_MISMATCH so a stale
    # payload can never be marked as submitted.
    idempotency_key: str | None = Field(
        default=None,
        max_length=200,
    )

    # Required: the main backend must identify the owner
    # when sending a status callback.
    user_id: str = Field(
        min_length=1,
        max_length=100,
    )

    @field_validator("user_id", mode="before")
    @classmethod
    def validate_user_id(cls, value):
        if not isinstance(value, str):
            raise ValueError("user_id must be a non-empty string")

        value = value.strip()

        if not value:
            raise ValueError("user_id must not be empty")

        return value


# --------------------------------------------------------------- responses

class ServiceData(CamelModel):
    service_name: str | None = None
    category_id: str | None = None
    category_name: str | None = None

    address: str | None = None
    description: str | None = None

    # Indicative estimate in EGP.
    min_price: float | None = None
    max_price: float | None = None

    currency: str = "EGP"


class PayloadPricing(CamelModel):
    """Pricing provenance that travels with the payload.

    Everything here comes from the deterministic PricingEngine and the
    pricing dataset, never from Gemini.
    """

    status: str
    confidence: str
    has_estimate: bool = False

    service_key: str | None = None
    unit: str | None = None
    selected_variant: str | None = None

    inspection_required: bool = False

    # published_range | estimated_benchmark. Only `published_range` is
    # anchored to a public price page; `estimated_benchmark` is a modelled
    # indicative range. Neither is a verified market quotation.
    evidence_class: str | None = None
    source_ref: str | None = None
    price_type: str | None = None
    materials_included: bool = False
    spare_parts_included: bool = False

    stale: bool = False
    dataset_version: str | None = None
    dataset_date: str | None = None

    is_estimate_only: bool = True


class RequestPayload(CamelModel):
    """
    Business payload for the request:ready event.

    All price values are EGP, never piastres.

    `quantity` is the quantity actually used for the estimate when one
    exists (it can be the defaulted value 1 for per-visit services),
    otherwise the customer-provided quantity, otherwise null.
    `complexity` is the customer-provided complexity key
    (low | normal | medium | high | expanded) or null.
    """

    service_name: str
    category_id: str
    title: str
    address: str
    description: str

    min_price: float | None = None
    max_price: float | None = None

    currency: str = "EGP"

    quantity: float | None = None
    complexity: str | None = None

    pricing: PayloadPricing | None = None


class PricingInfo(CamelModel):
    """Deterministic pricing result and its provenance."""

    status: str
    confidence: str

    has_estimate: bool = False

    min_egp: float | None = None
    max_egp: float | None = None
    currency: str = "EGP"

    service_key: str | None = None
    service_name: str | None = None
    category_key: str | None = None

    unit: str | None = None
    quantity: float | None = None
    selected_variant: str | None = None

    inspection_required: bool = False

    source_ref: str | None = None
    source_date_context: str | None = None
    evidence_class: str | None = None
    geographic_scope: str | None = None
    price_validity: str | None = None
    record_origin: str | None = None

    price_type: str | None = None
    materials_included: bool = False
    spare_parts_included: bool = False

    required_clarifications: str | None = None
    scope_note: str | None = None

    stale: bool = False
    data_age_days: int | None = None
    dataset_version: str | None = None
    dataset_date: str | None = None

    missing_inputs: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)

    is_estimate_only: bool = True


class BudgetInfo(CamelModel):
    """Customer budget, kept separate from the estimated service price."""

    min_egp: float | None = None
    max_egp: float | None = None
    currency: str = "EGP"

    # below_estimate | overlaps_estimate | above_estimate
    # | no_estimate | no_budget
    comparison: str = "no_budget"


class ChatAction(CamelModel):
    id: ChatActionId
    label: str


class RequestSummary(CamelModel):
    """The Request Summary screen. Identical in Flow 1 and Flow 2.

    Built by ONE function from the unified payload + PricingEngine result.
    `minPrice`/`maxPrice` are EGP from the pricing dataset only.
    """

    category_id: str
    category_name: str | None = None
    service_name: str
    problem: str
    address: str

    quantity: float | None = None
    unit: str | None = None
    quantity_label: str | None = None
    complexity: str | None = None
    complexity_label: str | None = None

    has_estimate: bool = False
    min_price: float | None = None
    max_price: float | None = None
    currency: str = "EGP"
    price_label: str | None = None

    confidence: str | None = None
    confidence_label: str | None = None
    inspection_required: bool = False
    materials_included: bool = False
    spare_parts_included: bool = False
    stale: bool = False
    is_estimate_only: bool = True

    notes: list[str] = Field(default_factory=list)
    disclaimer: str

    actions: list[ChatAction] = Field(default_factory=list)


class ChatResponse(CamelModel):
    reply: str

    conversation_id: str
    message_id: str
    created_at: datetime

    status: RequestStatus

    service_data: ServiceData
    missing_fields: list[str] = Field(default_factory=list)

    request_ready: bool = False

    # True only the FIRST time a given payload version becomes ready.
    # The backend must emit request:ready only when this is true.
    emit_ready_event: bool = False

    idempotency_key: str | None = None
    request_payload: RequestPayload | None = None

    pricing: PricingInfo | None = None
    budget: BudgetInfo | None = None

    needs_service_choice: bool = False
    service_options: list[str] = Field(default_factory=list)

    # Structured Request Summary (present when the request is ready).
    request_summary: RequestSummary | None = None

    # Tappable text suggestions (welcome screen / edit prompt).
    suggested_replies: list[str] = Field(default_factory=list)

    # True ONLY after the customer pressed "confirm" on a ready request.
    # Python never confirms by itself: the Main Backend must then run its
    # own confirmation (callback CONFIRMED + create the request).
    confirm_requested: bool = False

    # True when /chat/start found an existing conversation (resume).
    resumed: bool = False


class ConversationMessage(CamelModel):
    message_id: str
    role: str
    content: str
    created_at: datetime


class ConversationSnapshot(CamelModel):
    conversation_id: str
    status: RequestStatus
    version: int

    service_data: ServiceData
    missing_fields: list[str] = Field(default_factory=list)

    request_ready: bool = False
    idempotency_key: str | None = None
    request_payload: RequestPayload | None = None
    request_summary: RequestSummary | None = None

    pricing: PricingInfo | None = None
    budget: BudgetInfo | None = None

    messages: list[ConversationMessage] = Field(default_factory=list)

    created_at: datetime
    updated_at: datetime


class ConversationListItem(CamelModel):
    conversation_id: str
    status: RequestStatus
    service_name: str | None = None
    last_message: str | None = None
    created_at: datetime
    updated_at: datetime


class ConversationList(CamelModel):
    conversations: list[ConversationListItem] = Field(default_factory=list)
