
"""Deterministic Egyptian-Arabic replies and safety guard for LLM responses."""

import re

from app.models.conversation import RequestData
from app.services.pricing.engine import PricingResult
from app.services.pricing.money import format_egp


# ---------------------------------------------------------------------
# General conversation replies
# ---------------------------------------------------------------------

CANCEL_REPLY = (
    "تمام، ألغيت الطلب. 😊 "
    "لو احتجت أي خدمة تانية في أي وقت، أنا موجود."
)

RESTART_REPLY = (
    "أهلاً بيك من جديد في حرفاوي! 👋 "
    "قولّي محتاج إيه المرة دي؟"
)

GREETING_REPLY = (
    "أهلاً بيك في حرفاوي! 👋 "
    "أنا مساعدك لاختيار الخدمة المناسبة وتجهيز طلبك. "
    "احكيلي محتاج إيه وأنا هساعدك خطوة بخطوة."
)

START_GREETING = (
    "أهلاً بيك في حرفاوي! 👋 أقدر أساعدك إزاي النهارده؟\n"
    "احكيلي المشكلة اللي عندك بالتفصيل (زي: تسريب مياه، عطل كهرباء، دهان…) "
    "وأنا هحدد معاك الخدمة المناسبة، وأجهزلك طلبك مع تكلفة تقديرية."
)

RESUME_COLLECTING_REPLY = (
    "أهلاً بيك تاني! 👋 طلبك لسه محفوظ وكنا بنكمل بياناته. "
    "كمّل معايا من حيث وقفنا، أو قولّي لو عايز تبدأ طلب جديد."
)

RESUME_READY_REPLY = (
    "أهلاً بيك تاني! 👋 طلبك جاهز للمراجعة زي ما سيبته. "
    "تحب تأكده ولا تعدّل فيه حاجة؟"
)

RESUME_CONFIRMED_REPLY = (
    "طلبك اتأكد بالفعل وفي انتظار تسجيله، ومينفعش يتعدل دلوقتي."
)

RESUME_TERMINAL_REPLY = (
    "أهلاً بيك تاني! 👋 الطلب اللي فات خلص. "
    "احكيلي محتاج إيه وهبدأ معاك طلب جديد."
)

CONFIRM_ACK_REPLY = (
    "تمام ✅ هأكد طلبك دلوقتي. هتلاقي التأكيد في التطبيق خلال لحظات."
)

CONFIRM_NOT_READY_REPLY = (
    "لسه في بيانات ناقصة قبل ما أقدر أأكد الطلب. "
    "كمّل معايا وأنا هجهزلك الملخص."
)

ALREADY_CONFIRMED_REPLY = (
    "طلبك اتأكد بالفعل وفي انتظار تسجيله. 👍"
)

NO_ACTIVE_REQUEST_REPLY = (
    "مفيش طلب شغّال دلوقتي. احكيلي محتاج إيه وهبدأ معاك طلب جديد."
)

EDIT_PROMPT_REPLY = (
    "تمام، تحب تعدّل إيه؟ ✏️ قولّي المعلومة الجديدة بالظبط "
    "(مثلًا: العنوان الجديد، أو وصف المشكلة، أو الكمية، أو مستوى الصعوبة) "
    "وأنا هحدّث الملخص والتكلفة."
)

EDIT_QUICK_REPLIES = [
    "عايز أغيّر العنوان",
    "عايز أغيّر وصف المشكلة",
    "عايز أغيّر الكمية أو المساحة",
    "عايز أغيّر الخدمة",
]

GENERIC_REPLY = (
    "معلش، محتاج أفهم منك تفاصيل أكتر عشان أقدر أساعدك صح. "
    "ممكن توضحلي المشكلة؟"
)

REVIEW_CONFIRM_HINT = (
    "بيانات طلبك اتجمعت. راجع التفاصيل كويس، "
    "وبعدها تقدر تأكد الطلب من شاشة المراجعة في التطبيق."
)

REVIEW_REMINDER = (
    "طلبك جاهز للمراجعة. 😊 "
    "لو محتاج تعدّل أي تفصيلة، قولّي. "
    "ولو كل حاجة تمام، تقدر تكمل من شاشة المراجعة."
)


# ---------------------------------------------------------------------
# One-question-at-a-time fallback questions
# ---------------------------------------------------------------------

FALLBACK_QUESTIONS = {
    "category_id": "ممكن توضحلي محتاج فني متخصص في إيه؟",
    "service_name": "ممكن توصفلي الخدمة اللي محتاجها بشكل أبسط؟",
    "description": "ممكن تحكيلي تفاصيل المشكلة وإيه اللي حصل بالظبط؟",
    "address": "تمام، إنت موجود في أنهي منطقة أو عنوان؟",
    "pricing_input:quantity": "تقريباً المساحة أو العدد المطلوب قد إيه؟",
    "pricing_input:complexity": (
        "المشكلة بسيطة ولا محتاجة شغل كبير أو أكتر من جزء؟"
    ),
}


# ---------------------------------------------------------------------
# LLM reply safety
# ---------------------------------------------------------------------

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

_FORBIDDEN = [
    re.compile(
        r"تم\s+(?:ال)?(?:تأكيد|تاكيد|حجز|إرسال|ارسال|تعيين|استلام)"
    ),
    re.compile(
        r"(?:اتأكد|اتحجز|اتبعت|اتسجل|اتعين|تم\s+تعيين)"
    ),
    re.compile(
        r"(?:الطلب|طلبك)\s+(?:جاهز|اتأكد|اتحجز|اتبعت|اتسجل)"
    ),
    re.compile(
        r"(?:الفني|الصنايعي)\s+(?:في\s+طريقه|اتحدد|تم\s+اختياره)"
    ),
    re.compile(
        r"\d[\d.,]*\s*(?:جنيه|جنية|ج\.?م|egp|le\b|l\.e)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:جنيه|جنية|egp)\s*\d",
        re.IGNORECASE,
    ),
]


def reply_is_safe(reply: str | None) -> bool:
    """Check whether an LLM-generated reply is safe to show."""

    if not reply or not reply.strip():
        return False

    normalized = reply.translate(_ARABIC_DIGITS)

    return not any(pattern.search(normalized) for pattern in _FORBIDDEN)


def guard_reply(
    llm_reply: str | None,
    missing_fields: list[str],
) -> str:
    """Use a natural LLM reply only when it passes safety checks."""

    if reply_is_safe(llm_reply):
        return llm_reply.strip()

    return fallback_question(missing_fields)


def fallback_question(missing_fields: list[str]) -> str:
    """Ask only the next missing question."""

    for field in missing_fields:
        question = FALLBACK_QUESTIONS.get(field)
        if question:
            return question

    return GENERIC_REPLY


def choice_question(options: list[str]) -> str:
    """Ask the customer to choose between possible services."""

    if len(options) >= 2:
        return (
            f"أكيد أقدر أساعدك. 😊 "
            f"تحب نبدأ بـ {options[0]} ولا {options[1]}؟"
        )

    return GENERIC_REPLY


# ---------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------

def _enum_value(value) -> str:
    """Return the string value of an enum or ordinary value."""

    if value is None:
        return ""

    return str(getattr(value, "value", value))


def _format_quantity(pricing: PricingResult) -> str | None:
    """Format quantity together with its unit."""

    if pricing.quantity is None:
        return None

    quantity = format(pricing.quantity, "f")

    if "." in quantity:
        quantity = quantity.rstrip("0").rstrip(".")

    if pricing.unit:
        return f"{quantity} {pricing.unit}"

    return quantity


_ASSUMPTION_MESSAGES = {
    "complexity_not_confirmed_used_ordinary_scenario": (
        "لم يتم تحديد مستوى صعوبة الشغل، لذلك استخدمنا السيناريو العادي."
    ),
    "quantity_defaulted_to_one_unit": (
        "لم يتم تحديد العدد، لذلك حُسب التقدير على وحدة واحدة."
    ),
    "requested_complexity_variant_not_available": (
        "سيناريو الصعوبة المطلوب غير متاح لهذه الخدمة."
    ),
    "unsupported_complexity_requires_clarification": (
        "محتاجين نحدد مستوى صعوبة الشغل بشكل أوضح."
    ),
    "complexity_required_to_select_pricing_scenario": (
        "محتاجين نحدد مستوى صعوبة الشغل قبل اختيار التقدير."
    ),
    "pricing_dataset_stale": (
        "بيانات الأسعار المستخدمة قديمة نسبيًا وقد لا تعكس الأسعار الحالية."
    ),
    "pricing_dataset_date_unknown": (
        "تاريخ تحديث بيانات الأسعار غير معروف، لذلك التقدير تقريبي جدًا."
    ),
}


def _humanize_assumption(assumption: str) -> str:
    """Convert internal pricing assumptions into customer-friendly Arabic."""

    message = _ASSUMPTION_MESSAGES.get(assumption)

    if message:
        return message

    # Never expose internal snake_case identifiers to customers.
    return "تم إعداد التقدير بناءً على المعلومات المتاحة حاليًا."


def _append_budget_comparison(
    lines: list[str],
    budget_comparison: str,
) -> None:
    """Explain the relation between the customer's budget and estimate."""

    comparison = _enum_value(budget_comparison)

    if comparison == "below_estimate":
        lines.append(
            "ملحوظة: الميزانية اللي حددتها أقل من نطاق التكلفة التقديرية. "
            "ممكن نراجع تفاصيل الخدمة أو نشوف بدائل مناسبة."
        )

    elif comparison == "above_estimate":
        lines.append(
            "ميزانيتك أعلى من نطاق التكلفة التقديرية الحالية. "
            "وده مش معناه إنك هتدفع المبلغ كله؛ التكلفة بتتحدد حسب الشغل الفعلي."
        )

    elif comparison in {"overlaps_estimate", "within_estimate"}:
        lines.append(
            "ميزانيتك متوافقة مع نطاق التكلفة التقديرية. 👍"
        )

    elif comparison == "no_budget":
        lines.append(
            "لسه ما حددتش ميزانية، وده عادي. "
            "تقدر تناقش التكلفة مع الفني بعد مراجعة تفاصيل الشغل."
        )


def _append_pricing_details(
    lines: list[str],
    pricing: PricingResult,
) -> None:
    """Add transparent pricing assumptions and limitations."""

    if pricing.inspection_required:
        lines.append(
            "• المعاينة: الفني محتاج يعاين المكان أو المشكلة "
            "عشان يحدد السعر النهائي بدقة."
        )

    if pricing.price_type == "labor_only_or_basic_service_estimate":
        lines.append(
            "• طبيعة التقدير: التقدير خاص بالمصنعية أو الخدمة الأساسية."
        )

    if pricing.materials_included is False:
        lines.append(
            "• الخامات: التقدير لا يشمل تكلفة الخامات."
        )

    if pricing.spare_parts_included is False:
        lines.append(
            "• قطع الغيار: التقدير لا يشمل قطع الغيار."
        )

    if pricing.scope_note:
        lines.append(
            f"• ملاحظات نطاق الخدمة: {pricing.scope_note}"
        )

    if pricing.stale:
        lines.append(
            "• تنبيه: بيانات الأسعار قديمة نسبيًا وقد لا تعكس "
            "الأسعار الحالية."
        )

    if pricing.assumptions:
        assumptions = [
            _humanize_assumption(str(item).strip())
            for item in pricing.assumptions
            if str(item).strip()
        ]

        if assumptions:
            lines.append("• ملاحظات التقدير:")
            for assumption in assumptions[:3]:
                lines.append(f"  - {assumption}")


def _append_estimate(
    lines: list[str],
    pricing: PricingResult,
    budget_comparison: str,
) -> None:
    """Display the deterministic EGP estimate."""

    if pricing.min_egp is None or pricing.max_egp is None:
        lines.append(
            "• التكلفة: محتاجين تفاصيل أو معاينة إضافية "
            "قبل ما نقدر نعرض تقدير مناسب."
        )
        return

    lines.append(
        f"• التكلفة التقديرية: من "
        f"{format_egp(pricing.min_egp)} إلى "
        f"{format_egp(pricing.max_egp)}"
    )

    lines.append(
        "التكلفة دي تقديرية واسترشادية وليست سعرًا نهائيًا أو عرض سعر ملزم."
    )

    if pricing.confidence:
        confidence = _enum_value(pricing.confidence)

        if confidence == "medium":
            lines.append(
                "• مستوى التقدير: متوسط، بناءً على بيانات تسعير متاحة."
            )
        elif confidence in {"low", "indicative"}:
            lines.append(
                "• مستوى التقدير: استرشادي، وقد يتغير بعد مراجعة تفاصيل الشغل."
            )

    _append_pricing_details(lines, pricing)
    _append_budget_comparison(lines, budget_comparison)


# ---------------------------------------------------------------------
# Final request review
# ---------------------------------------------------------------------

def build_review_reply(
    data: RequestData,
    pricing: PricingResult,
    budget_comparison: str,
) -> str:
    """
    Build a deterministic customer-facing summary before confirmation.

    This function does not confirm or submit the request.
    The Flutter review screen handles customer confirmation.
    """

    lines = [
        "تمام! 😊 جمعت بيانات طلبك، ودي مراجعة سريعة قبل ما تكمل:",
        "",
        f"• الخدمة: {data.service_name or 'لم يتم تحديدها'}",
    ]

    if data.address:
        lines.append(f"• العنوان: {data.address}")

    if data.description:
        lines.append(f"• وصف المشكلة: {data.description}")

    formatted_quantity = _format_quantity(pricing)

    if formatted_quantity:
        lines.append(f"• الكمية أو المساحة: {formatted_quantity}")

    lines.append("")

    if pricing.has_estimate:
        _append_estimate(lines, pricing, budget_comparison)

    else:
        status = _enum_value(pricing.status)

        if status == "NO_PRICING_DATA":
            lines.append(
                "• التكلفة: مفيش بيانات تسعير كافية للخدمة دي حاليًا. "
                "ممكن الفني يحدد التكلفة بعد مراجعة تفاصيل الطلب."
            )

        elif status == "NEEDS_INFO":
            lines.append(
                "• التكلفة: محتاجين معلومات إضافية عشان نقدر نحدد "
                "نطاق تكلفة مناسب."
            )

        else:
            lines.append(
                "• التكلفة: هتتحدد بعد مراجعة تفاصيل الخدمة والمعاينة "
                "لو كانت مطلوبة."
            )

    lines.extend([
        "",
        "خد بالك: التقدير استرشادي، والسعر النهائي بيتحدد حسب "
        "حالة المكان وحجم الشغل والاتفاق مع الفني.",
        "",
        "راجع بياناتك من شاشة المراجعة في التطبيق. "
        "تحب تأكد الطلب ولا تعدّل أي معلومة؟",
    ])

    return "\n".join(lines)
