
"""Parse and validate LLM structured output.

The LLM extracts customer-provided information only.
It must NEVER calculate, estimate, or invent service prices.
All pricing decisions belong to the deterministic pricing engine.
"""

import json
import logging
import math
import re
from typing import Literal, Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)

from app.llm.base import LLMInvalidResponseError, LLMProvider


logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------
# Supported conversation intents
# ---------------------------------------------------------------------

Intent = Literal[
    "provide_info",
    "greeting",
    "confirm",
    "cancel",
    "restart",
    "out_of_scope",
    "multiple_problems",
    "unclear",
]


# Complexity values must remain compatible with PricingEngine.
Complexity = Literal[
    "low",
    "normal",
    "medium",
    "high",
    "expanded",
]


# ---------------------------------------------------------------------
# Normalization helpers
# ---------------------------------------------------------------------

_NULLISH = {
    "",
    "null",
    "none",
    "n/a",
    "na",
    "غير محدد",
    "غير معروف",
    "لا يوجد",
}

_FENCE = re.compile(
    r"^\s*```(?:json)?\s*|\s*```\s*$",
    re.IGNORECASE,
)

_ARABIC_DIGITS = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩",
    "0123456789",
)

_ARABIC_DECIMAL = str.maketrans({
    "٫": ".",
    "٬": "",
})


def _clean_string(value: Any) -> Any:
    """Normalize empty and null-like string values."""

    if not isinstance(value, str):
        return value

    value = value.strip()

    if value.lower() in _NULLISH:
        return None

    return value or None


def _parse_number(value: Any) -> float | None:
    """Safely parse a finite numeric value, including Arabic digits."""

    if value is None or isinstance(value, bool):
        return None

    if isinstance(value, str):
        value = value.strip().translate(_ARABIC_DIGITS)
        value = value.translate(_ARABIC_DECIMAL)

        if value.lower() in _NULLISH:
            return None

        # Do not interpret arbitrary text as a number.
        value = value.replace(",", "")

        if not value:
            return None

    try:
        number = float(value)

        if not math.isfinite(number):
            return None

        return number

    except (TypeError, ValueError, OverflowError):
        return None


def _normalize_complexity(value: Any) -> Any:
    """Normalize common Arabic/English complexity descriptions."""

    value = _clean_string(value)

    if not isinstance(value, str):
        return value

    normalized = value.strip().lower()

    aliases = {
        # Easy / simple work
        "easy": "low",
        "simple": "low",
        "basic": "low",
        "سهل": "low",
        "بسيط": "low",
        "بسيطة": "low",

        # Ordinary work
        "ordinary": "normal",
        "standard": "normal",
        "regular": "normal",
        "عادي": "normal",
        "متوسط": "normal",

        # Medium complexity
        "moderate": "medium",
        "moderately_complex": "medium",
        "متوسط التعقيد": "medium",

        # Difficult work
        "hard": "high",
        "difficult": "high",
        "complex": "high",
        "صعب": "high",
        "معقد": "high",
        "معقدة": "high",

        # Multiple tasks / expanded scope
        "multiple": "expanded",
        "multiple_tasks": "expanded",
        "expanded_scope": "expanded",
        "أكثر من بند": "expanded",
        "اكتر من بند": "expanded",
        "شغل متعدد": "expanded",
    }

    return aliases.get(normalized, normalized)


# ---------------------------------------------------------------------
# Structured extraction model
# ---------------------------------------------------------------------

class LLMExtraction(BaseModel):
    """Validated information extracted from a customer message."""

    model_config = ConfigDict(
        extra="ignore",
        str_strip_whitespace=True,
    )

    # Natural language reply
    reply: str | None = None

    # Conversation intent
    intent: Intent = "unclear"

    # Service information
    service_name: str | None = None
    category_id: str | None = None
    title: str | None = None

    # Customer-provided information
    address: str | None = None
    description: str | None = None
    description_sufficient: bool | None = None

    # Pricing catalog selection
    # This is a catalog service key, NOT a price.
    pricing_service_key: str | None = None

    # Inputs for deterministic pricing
    quantity: float | None = Field(default=None, gt=0, le=1000000)
    complexity: Complexity | None = None

    # Customer budget, always in EGP.
    # These fields are NOT service price estimates.
    budget_min_egp: float | None = Field(
        default=None,
        ge=0,
        le=10_000_000,
    )
    budget_max_egp: float | None = Field(
        default=None,
        ge=0,
        le=10_000_000,
    )

    # Multiple possible problems/services
    problem_options: list[str] = Field(default_factory=list)

    # Fields inferred by the LLM.
    # The application must not treat inferred values as confirmed facts.
    inferred_fields: list[str] = Field(default_factory=list)

    # -----------------------------------------------------------------
    # String normalization
    # -----------------------------------------------------------------

    @field_validator(
        "reply",
        "service_name",
        "category_id",
        "title",
        "address",
        "description",
        "pricing_service_key",
        mode="before",
    )
    @classmethod
    def normalize_strings(cls, value):
        return _clean_string(value)

    @field_validator("category_id", mode="before")
    @classmethod
    def normalize_category_id(cls, value):
        value = _clean_string(value)

        if value is None:
            return None

        return str(value).strip()

    # -----------------------------------------------------------------
    # Intent validation
    # -----------------------------------------------------------------

    @field_validator("intent", mode="before")
    @classmethod
    def normalize_intent(cls, value):
        if not isinstance(value, str):
            return "unclear"

        value = value.strip().lower()

        allowed = {
            "provide_info",
            "greeting",
            "confirm",
            "cancel",
            "restart",
            "out_of_scope",
            "multiple_problems",
            "unclear",
        }

        return value if value in allowed else "unclear"

    # -----------------------------------------------------------------
    # Description sufficiency
    # -----------------------------------------------------------------

    @field_validator("description_sufficient", mode="before")
    @classmethod
    def normalize_description_sufficient(cls, value):
        if value is None:
            return None

        if isinstance(value, bool):
            return value

        if isinstance(value, str):
            normalized = value.strip().lower()

            if normalized in _NULLISH:
                return None

            if normalized in {"true", "yes", "1", "نعم", "كافي", "كافية"}:
                return True

            if normalized in {"false", "no", "0", "لا", "غير كافي", "غير كافية"}:
                return False

            return None

        if isinstance(value, (int, float)):
            return bool(value)

        return None

    # -----------------------------------------------------------------
    # Numeric fields
    # -----------------------------------------------------------------

    @field_validator(
        "quantity",
        "budget_min_egp",
        "budget_max_egp",
        mode="before",
    )
    @classmethod
    def normalize_numeric_fields(cls, value):
        return _parse_number(value)

    # -----------------------------------------------------------------
    # Complexity
    # -----------------------------------------------------------------

    @field_validator("complexity", mode="before")
    @classmethod
    def normalize_complexity_field(cls, value):
        return _normalize_complexity(value)

    # -----------------------------------------------------------------
    # List fields
    # -----------------------------------------------------------------

    @field_validator("problem_options", "inferred_fields", mode="before")
    @classmethod
    def normalize_lists(cls, value):
        if not isinstance(value, list):
            return []

        cleaned = []

        for item in value:
            if item is None:
                continue

            item = str(item).strip()

            if item and item.lower() not in _NULLISH:
                cleaned.append(item)

        return cleaned


# ---------------------------------------------------------------------
# JSON parsing
# ---------------------------------------------------------------------

def parse_extraction(raw: str) -> LLMExtraction:
    """Parse and validate the model's JSON response."""

    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("LLM response is empty")

    text = _FENCE.sub("", raw.strip())

    try:
        data = json.loads(text)

    except json.JSONDecodeError as exc:
        raise ValueError("LLM response is not valid JSON") from exc

    if not isinstance(data, dict):
        raise ValueError("Extraction must be a JSON object")

    return LLMExtraction.model_validate(data)


# ---------------------------------------------------------------------
# LLM extraction with one retry
# ---------------------------------------------------------------------

async def run_extraction(
    llm: LLMProvider,
    *,
    system: str,
    user: str,
) -> LLMExtraction:
    """
    Call the LLM and validate its structured output.

    Retry once if the response is malformed or fails validation.

    The LLM is never trusted to provide service prices.
    """

    raw = await llm.generate_json(
        system=system,
        user=user,
    )

    try:
        return parse_extraction(raw)

    except (ValueError, ValidationError, TypeError):
        logger.warning(
            "LLM returned invalid extraction output. Retrying once."
        )

    retry_instruction = """
الرد السابق لم يكن JSON صالحًا أو لم يطابق الحقول المطلوبة.

أعد المحاولة والتزم بالتعليمات التالية:
- أرسل JSON object صالحًا فقط.
- لا تضف Markdown أو شرحًا خارج JSON.
- استخدم null عند عدم توفر معلومة.
- لا تخترع عنوانًا أو كمية أو تفاصيل لم يذكرها العميل.
- لا تخترع أسعارًا أو تقديرات تكلفة.
- الميزانية التي يذكرها العميل تكون بالجنيه المصري EGP.
- complexity يجب أن تكون واحدة من:
  low, normal, medium, high, expanded.
- category_id يجب أن يكون من التصنيفات المتاحة فقط.
- pricing_service_key يجب أن يكون من خدمات كتالوج التسعير فقط.
"""

    raw = await llm.generate_json(
        system=system,
        user=user + "\n\n" + retry_instruction,
    )

    try:
        return parse_extraction(raw)

    except (ValueError, ValidationError, TypeError) as exc:
        logger.exception(
            "LLM returned invalid extraction output twice."
        )

        raise LLMInvalidResponseError(
            "LLM returned invalid structured output twice"
        ) from exc
