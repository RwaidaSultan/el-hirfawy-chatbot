"""ONE Request Summary builder shared by Flow 1 and Flow 2.

Both flows feed the same unified RequestPayload and the same PricingEngine
result in, so the customer sees the same screen and the same
minimum/maximum price whichever way the request was created.
"""

from app.models.chat import ChatAction, RequestPayload, RequestSummary
from app.services import replies
from app.services.pricing.engine import PricingResult

DISCLAIMER = (
    "التكلفة تقديرية واسترشادية وليست عرض سعر ملزم. "
    "السعر النهائي بيتحدد حسب حالة المكان وحجم الشغل والاتفاق مع الفني."
)

CONFIDENCE_LABELS = {
    "high": "مرتفع",
    "medium": "متوسط",
    "low": "استرشادي",
}

DEFAULT_ACTIONS = [
    ChatAction(id="confirm", label="تأكيد الطلب"),
    ChatAction(id="edit", label="تعديل البيانات"),
]


def _notes(pricing: PricingResult) -> list[str]:
    notes: list[str] = []

    if pricing.has_estimate:
        if pricing.inspection_required:
            notes.append(
                "الفني محتاج يعاين المكان أو المشكلة عشان يحدد السعر "
                "النهائي بدقة."
            )

        if not pricing.materials_included:
            notes.append("التقدير لا يشمل تكلفة الخامات.")

        if not pricing.spare_parts_included:
            notes.append("التقدير لا يشمل قطع الغيار.")

        if pricing.scope_note:
            notes.append(f"نطاق الخدمة: {pricing.scope_note}")

    for code in pricing.assumptions:
        message = replies._ASSUMPTION_MESSAGES.get(code)

        if message and message not in notes:
            notes.append(message)

    return notes


def build_request_summary(
    payload: RequestPayload,
    pricing: PricingResult,
    category_name: str | None,
    *,
    actions: list[ChatAction] | None = None,
) -> RequestSummary:
    has_estimate = pricing.has_estimate
    confidence = (
        pricing.confidence.value if pricing.confidence else None
    )

    price_label = None

    if has_estimate and payload.min_price is not None:
        price_label = (
            f"من {replies.format_egp(pricing.min_egp)} "
            f"إلى {replies.format_egp(pricing.max_egp)}"
        )

    return RequestSummary(
        category_id=payload.category_id,
        category_name=category_name,
        service_name=payload.service_name,
        problem=payload.description,
        address=payload.address,
        quantity=payload.quantity,
        unit=pricing.unit if has_estimate else None,
        quantity_label=(
            replies._format_quantity(pricing) if has_estimate else None
        ),
        complexity=payload.complexity,
        complexity_label=(
            pricing.selected_variant if has_estimate else None
        ),
        has_estimate=has_estimate,
        min_price=payload.min_price,
        max_price=payload.max_price,
        currency="EGP",
        price_label=price_label,
        confidence=confidence,
        confidence_label=CONFIDENCE_LABELS.get(confidence or ""),
        inspection_required=pricing.inspection_required,
        materials_included=pricing.materials_included,
        spare_parts_included=pricing.spare_parts_included,
        stale=pricing.stale,
        is_estimate_only=True,
        notes=_notes(pricing),
        disclaimer=DISCLAIMER,
        actions=(
            DEFAULT_ACTIONS if actions is None else actions
        ),
    )
