
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services.pricing.engine import (
    PricingConfidence,
    PricingResult,
    PricingStatus,
)
from app.services.replies import (
    _format_quantity,
    _humanize_assumption,
    build_review_reply,
    guard_reply,
    reply_is_safe,
)


def make_request_data():
    return SimpleNamespace(
        service_name="إصلاح تسريب حنفية",
        address="العباسية",
        description="حنفية المطبخ بتسرب مياه",
    )


def make_pricing(**overrides):
    values = {
        "status": PricingStatus.OK,
        "min_egp": Decimal("200"),
        "max_egp": Decimal("500"),
        "confidence": PricingConfidence.MEDIUM,
        "assumptions": [],
        "missing_inputs": [],
        "service_key": "EGP-0001",
        "service_name": "إصلاح تسريب حنفية",
        "category_key": "Plumbing",
        "unit": "زيارة",
        "quantity": Decimal("1"),
        "selected_variant": "عادي",
        "inspection_required": False,
        "source_ref": None,
        "source_date_context": None,
        "evidence_class": "published_range",
        "geographic_scope": "Egypt_general_not_city_verified",
        "price_validity": "indicative_only",
        "record_origin": "expanded_scenario_from_public_benchmark",
        "price_type": "labor_only_or_basic_service_estimate",
        "materials_included": False,
        "spare_parts_included": False,
        "required_clarifications": None,
        "scope_note": None,
    }

    values.update(overrides)

    return PricingResult(**values)


def test_quantity_is_displayed_with_unit():
    pricing = make_pricing(
        quantity=Decimal("20"),
        unit="متر مربع",
    )

    assert _format_quantity(pricing) == "20 متر مربع"


def test_quantity_without_unit_is_still_displayed():
    pricing = make_pricing(
        quantity=Decimal("2.50"),
        unit=None,
    )

    assert _format_quantity(pricing) == "2.5"


def test_missing_quantity_is_not_displayed():
    pricing = make_pricing(quantity=None)

    assert _format_quantity(pricing) is None


def test_internal_assumption_is_translated_to_arabic():
    message = _humanize_assumption(
        "quantity_defaulted_to_one_unit"
    )

    assert "وحدة واحدة" in message
    assert "quantity_defaulted_to_one_unit" not in message


def test_unknown_assumption_does_not_expose_internal_code():
    message = _humanize_assumption(
        "some_unknown_internal_assumption"
    )

    assert "some_unknown_internal_assumption" not in message
    assert "التقدير" in message


def test_review_reply_displays_quantity_and_unit():
    pricing = make_pricing(
        quantity=Decimal("20"),
        unit="متر مربع",
    )

    reply = build_review_reply(
        make_request_data(),
        pricing,
        "no_budget",
    )

    assert "الكمية أو المساحة: 20 متر مربع" in reply


def test_review_reply_explains_indicative_price():
    reply = build_review_reply(
        make_request_data(),
        make_pricing(),
        "no_budget",
    )

    assert "تقديرية واسترشادية" in reply
    assert "ليست سعرًا نهائيًا" in reply


def test_review_reply_explains_labor_materials_and_parts():
    reply = build_review_reply(
        make_request_data(),
        make_pricing(),
        "no_budget",
    )

    assert "المصنعية أو الخدمة الأساسية" in reply
    assert "لا يشمل تكلفة الخامات" in reply
    assert "لا يشمل قطع الغيار" in reply


def test_review_reply_explains_inspection_requirement():
    pricing = make_pricing(inspection_required=True)

    reply = build_review_reply(
        make_request_data(),
        pricing,
        "no_budget",
    )

    assert "المعاينة" in reply
    assert "السعر النهائي بدقة" in reply


def test_review_reply_translates_pricing_assumptions():
    pricing = make_pricing(
        assumptions=[
            "complexity_not_confirmed_used_ordinary_scenario",
            "quantity_defaulted_to_one_unit",
        ]
    )

    reply = build_review_reply(
        make_request_data(),
        pricing,
        "no_budget",
    )

    assert "السيناريو العادي" in reply
    assert "وحدة واحدة" in reply
    assert "complexity_not_confirmed" not in reply
    assert "quantity_defaulted" not in reply


def test_review_reply_without_estimate_does_not_show_price():
    pricing = make_pricing(
        status=PricingStatus.NEEDS_INFO,
        min_egp=None,
        max_egp=None,
        missing_inputs=["quantity"],
    )

    reply = build_review_reply(
        make_request_data(),
        pricing,
        "no_budget",
    )

    assert "محتاجين معلومات إضافية" in reply
    assert "التكلفة التقديرية: من" not in reply


def test_review_reply_includes_scope_note():
    pricing = make_pricing(
        scope_note="وصول سهل دون تكسير",
    )

    reply = build_review_reply(
        make_request_data(),
        pricing,
        "no_budget",
    )

    assert "وصول سهل دون تكسير" in reply


@pytest.mark.parametrize(
    "reply",
    [
        "هيكلفك حوالي 500 جنيه",
        "تم تأكيد طلبك",
        "طلبك جاهز",
        "السعر ٣٠٠ جنيه",
        None,
        "",
    ],
)
def test_unsafe_llm_replies_are_rejected(reply):
    assert reply_is_safe(reply) is False


def test_safe_llm_reply_is_accepted():
    assert reply_is_safe("ممكن توضحلي مكان المشكلة؟") is True


def test_guard_replaces_unsafe_reply():
    result = guard_reply(
        "السعر 500 جنيه",
        ["description"],
    )

    assert result == (
        "ممكن تحكيلي تفاصيل المشكلة وإيه اللي حصل بالظبط؟"
    )


def test_guard_keeps_safe_reply():
    result = guard_reply(
        "ممكن توضحلي مكان المشكلة؟",
        ["description"],
    )

    assert result == "ممكن توضحلي مكان المشكلة؟"
