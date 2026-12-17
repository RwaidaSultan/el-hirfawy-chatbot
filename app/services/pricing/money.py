
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any


MAX_EGP = Decimal("10000000")
ZERO = Decimal("0")

# Convert Arabic-Indic and Persian digits to Western digits.
_DIGIT_TRANSLATION = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
    "01234567890123456789",
)

# Accept plain numbers or correctly grouped thousands.
_AMOUNT_PATTERN = re.compile(
    r"^(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?$"
)


def to_egp(value: Any) -> Decimal | None:
    """Convert a valid amount to EGP without piastre conversion."""
    if value is None or isinstance(value, bool):
        return None

    try:
        if isinstance(value, str):
            value = (
                value.strip()
                .translate(_DIGIT_TRANSLATION)
                .replace("٫", ".")
                .replace("٬", ",")
            )

            if not value or not _AMOUNT_PATTERN.fullmatch(value):
                return None

            value = value.replace(",", "")

        amount = Decimal(str(value))

        if not amount.is_finite():
            return None

        if amount < ZERO or amount > MAX_EGP:
            return None

        return amount.quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )

    except (InvalidOperation, ValueError, TypeError):
        return None


def require_egp(value: Any) -> Decimal:
    """Convert to EGP or raise ValueError."""
    amount = to_egp(value)

    if amount is None:
        raise ValueError("Invalid EGP amount")

    return amount


def format_egp(value: Any) -> str:
    """Format an EGP amount for Arabic user-facing replies."""
    amount = to_egp(value)

    if amount is None:
        return "غير محدد"

    formatted = f"{amount:,.2f}"

    if amount == amount.to_integral_value():
        formatted = f"{amount:,.0f}"

    return f"{formatted} جنيه"


def normalize_budget(
    minimum: Any = None,
    maximum: Any = None,
) -> tuple[Decimal | None, Decimal | None]:
    """
    Normalize customer budget in EGP.

    Existing project behavior:
    - No valid amounts: (None, None)
    - Maximum only: (None, maximum)
    - Minimum only: (minimum, minimum)
    - Both supplied: reorder if minimum exceeds maximum.
    """
    low = to_egp(minimum)
    high = to_egp(maximum)

    if low is None and high is None:
        return None, None

    if low is None:
        return None, high

    if high is None:
        return low, low

    if low > high:
        low, high = high, low

    return low, high


def compare_budget(
    estimate_min: Any,
    estimate_max: Any,
    budget_min: Any,
    budget_max: Any,
) -> str:
    """
    Compare customer budget with the estimate.

    A missing budget boundary is treated as unbounded.
    The function never changes either amount.
    """
    e_min = to_egp(estimate_min)
    e_max = to_egp(estimate_max)
    b_min = to_egp(budget_min)
    b_max = to_egp(budget_max)

    if e_min is None or e_max is None or e_min > e_max:
        return "no_estimate"

    if b_min is None and b_max is None:
        return "no_budget"

    if b_max is not None and b_max < e_min:
        return "below_estimate"

    if b_min is not None and b_min > e_max:
        return "above_estimate"

    return "overlaps_estimate"
