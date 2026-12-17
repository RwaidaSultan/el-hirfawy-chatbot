"""Request and response models for manual pricing estimates (Flow 1)."""

import math
from typing import Any

from app.models.chat import RequestPayload, RequestSummary
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)

MAX_ADDRESS = 300
MAX_DESCRIPTION = 1000


def to_camel(value: str) -> str:
    parts = value.split("_")
    return parts[0] + "".join(
        part.capitalize() for part in parts[1:]
    )


class PricingAPIModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
    )


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None

    value = " ".join(value.split())
    return value or None


class PricingEstimateRequest(PricingAPIModel):
    category_id: str = Field(min_length=1, max_length=128)
    service_key: str = Field(min_length=1, max_length=128)
    quantity: float | None = None
    complexity: str | None = Field(default=None, max_length=100)

    # Accepted so the Main Backend can forward the whole customer form
    # without a 422. They are validated for shape but are NOT used for
    # pricing. Enforcing that they are mandatory for a Service Request is
    # the Main Backend's job at creation time.
    address: str | None = Field(default=None, max_length=MAX_ADDRESS)
    description: str | None = Field(
        default=None,
        max_length=MAX_DESCRIPTION,
    )

    @field_validator("category_id", "service_key")
    @classmethod
    def validate_required_strings(cls, value: str) -> str:
        value = value.strip()

        if not value:
            raise ValueError("This field cannot be empty")

        return value

    @field_validator("quantity", mode="before")
    @classmethod
    def validate_quantity(cls, value: Any):
        if isinstance(value, bool):
            raise ValueError("quantity must be a number")
        return value

    @field_validator("quantity")
    @classmethod
    def validate_finite_quantity(
        cls,
        value: float | None,
    ) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("quantity must be finite")

        return value

    @field_validator("complexity")
    @classmethod
    def normalize_complexity(
        cls,
        value: str | None,
    ) -> str | None:
        if value is None:
            return None

        value = value.strip()
        return value or None

    @field_validator("address", "description")
    @classmethod
    def normalize_optional_text(
        cls,
        value: str | None,
    ) -> str | None:
        return _clean_optional_text(value)


class PricingEstimateResponse(PricingAPIModel):
    status: str
    currency: str = "EGP"

    has_estimate: bool = False
    min_egp: float | None = None
    max_egp: float | None = None

    service_key: str | None = None
    service_name: str | None = None
    category_id: str | None = None
    category_key: str | None = None

    unit: str | None = None
    quantity: float | None = None
    selected_variant: str | None = None

    confidence: str | None = None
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

    # The SAME unified payload the chatbot produces. Present only when the
    # request included address + description and a price/estimate exists.
    request_payload: RequestPayload | None = None

    # The SAME Request Summary screen the chatbot returns.
    request_summary: RequestSummary | None = None


# ----------------------------------------------------------- service listing


class ComplexityOption(PricingAPIModel):
    key: str
    label: str


class PricingServiceItem(PricingAPIModel):
    """One selectable service. Never contains prices."""

    service_key: str
    service_name: str
    category_key: str
    category_name_ar: str
    unit: str

    # True when the unit is an area/length unit and `quantity` is mandatory.
    quantity_required: bool
    complexity_options: list[ComplexityOption]


class PricingServicesResponse(PricingAPIModel):
    category_id: str
    currency: str = "EGP"
    dataset_version: str | None = None
    services: list[PricingServiceItem]
