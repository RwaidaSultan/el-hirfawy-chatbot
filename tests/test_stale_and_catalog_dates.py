"""PRICING_STALE_AFTER_DAYS: dataset freshness is really enforced."""

import json
from datetime import date
from pathlib import Path

import pytest

from app.models.conversation import RequestData
from app.services import replies
from app.services.chat_service import to_pricing_info
from app.services.pricing.catalog import load_catalog
from app.services.pricing.engine import PricingEngine
from tests.conftest import REAL_CATALOG, FakeLLM, ready_ext

pytestmark = pytest.mark.anyio

DATASET_DATE = date(2026, 12, 9)  # created_date of the active dataset
PLUMBING_VISIT = "EGP-0001"


def engine(days):
    return PricingEngine(load_catalog(REAL_CATALOG), stale_after_days=days)


# ------------------------------------------------------------- catalog date


def test_active_dataset_declares_a_date():
    catalog = load_catalog(REAL_CATALOG)

    assert catalog.data_date == DATASET_DATE
    assert catalog.version == "2.0.0"


def _write_catalog(tmp_path: Path, **overrides) -> Path:
    raw = json.loads(REAL_CATALOG.read_text(encoding="utf-8"))
    raw["records"] = raw["records"][:5]
    raw.pop("created_date", None)
    raw.update(overrides)

    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return path


def test_last_updated_wins_over_created_date(tmp_path):
    path = _write_catalog(
        tmp_path, created_date="2026-01-01", last_updated="2026-11-30"
    )

    assert load_catalog(path).data_date == date(2026, 11, 30)


def test_invalid_or_missing_date_becomes_none(tmp_path):
    assert load_catalog(
        _write_catalog(tmp_path, created_date="not-a-date")
    ).data_date is None

    assert load_catalog(_write_catalog(tmp_path)).data_date is None

    assert load_catalog(
        _write_catalog(tmp_path, created_date=12345)
    ).data_date is None


def test_invalid_last_updated_falls_back_to_created_date(tmp_path):
    path = _write_catalog(
        tmp_path, created_date="2026-12-09", last_updated="garbage"
    )

    assert load_catalog(path).data_date == DATASET_DATE


# --------------------------------------------------------------- freshness


def test_boundary_exactly_at_limit_is_not_stale():
    eng = engine(90)
    day_90 = date.fromordinal(DATASET_DATE.toordinal() + 90)
    day_91 = date.fromordinal(DATASET_DATE.toordinal() + 91)

    assert eng.freshness(day_90) == (False, 90)
    assert eng.freshness(day_91) == (True, 91)


def test_same_day_and_future_dataset_date_are_fresh():
    eng = engine(90)

    assert eng.freshness(DATASET_DATE) == (False, 0)
    # Clock skew: dataset dated "tomorrow" must not crash or look stale.
    assert eng.freshness(date(2026, 12, 1)) == (False, 0)


def test_check_can_be_disabled():
    eng = engine(None)

    stale, age = eng.freshness(date(2100, 1, 1))

    assert stale is False
    assert age > 10000


def test_unknown_dataset_date_fails_safe_when_limit_configured(tmp_path):
    catalog = load_catalog(_write_catalog(tmp_path))

    limited = PricingEngine(catalog, stale_after_days=90)
    unlimited = PricingEngine(catalog, stale_after_days=None)

    assert limited.freshness() == (True, None)
    assert unlimited.freshness() == (False, None)

    key = catalog.services[0].key
    category = catalog.services[0].category_key

    result = limited.estimate([category], key)

    assert result.stale is True
    assert result.data_age_days is None
    assert "pricing_dataset_date_unknown" in result.assumptions


# ------------------------------------------------------------ pricing result


def test_fresh_result_carries_dataset_metadata_only():
    result = engine(90).estimate(
        ["Plumbing"], PLUMBING_VISIT, today=date(2026, 12, 20)
    )

    assert result.stale is False
    assert result.data_age_days == 11
    assert result.dataset_version == "2.0.0"
    assert result.dataset_date == "2026-12-09"
    assert "pricing_dataset_stale" not in result.assumptions
    assert result.confidence.value == "medium"  # published_range row


def test_stale_result_keeps_price_but_caps_confidence_and_flags():
    fresh = engine(90).estimate(
        ["Plumbing"], PLUMBING_VISIT, today=date(2026, 12, 20)
    )
    stale = engine(90).estimate(
        ["Plumbing"], PLUMBING_VISIT, today=date(2027, 6, 1)
    )

    # Same price: staleness warns, it never hides or changes the estimate.
    assert (stale.min_egp, stale.max_egp) == (fresh.min_egp, fresh.max_egp)
    assert stale.has_estimate is True

    assert stale.stale is True
    assert stale.data_age_days == 174
    assert stale.confidence.value == "low"
    assert fresh.confidence.value == "medium"
    assert stale.assumptions[-1] == "pricing_dataset_stale"


def test_results_without_a_price_carry_no_freshness_claims():
    eng = engine(90)

    unknown = eng.estimate(["Plumbing"], "EGP-9999", today=date(2027, 6, 1))
    mismatch = eng.estimate(["Painting"], PLUMBING_VISIT, today=date(2027, 6, 1))

    for result in (unknown, mismatch):
        assert result.has_estimate is False
        assert result.stale is False


# ------------------------------------------------- customer-facing surfaces


def test_review_reply_warns_when_prices_are_stale():
    result = engine(90).estimate(
        ["Plumbing"], PLUMBING_VISIT, today=date(2027, 6, 1)
    )

    text = replies.build_review_reply(
        RequestData(service_name="كشف سباكة", address="x", description="y y"),
        result,
        "no_budget",
    )

    assert "قديمة نسبيًا" in text
    assert "pricing_dataset_stale" not in text  # no internal codes leak


def test_review_reply_has_no_stale_warning_when_fresh():
    result = engine(90).estimate(
        ["Plumbing"], PLUMBING_VISIT, today=date(2026, 12, 10)
    )

    text = replies.build_review_reply(
        RequestData(service_name="كشف سباكة", address="x", description="y y"),
        result,
        "no_budget",
    )

    assert "قديمة نسبيًا" not in text


def test_pricing_info_exposes_freshness():
    result = engine(90).estimate(
        ["Plumbing"], PLUMBING_VISIT, today=date(2027, 6, 1)
    )

    info = to_pricing_info(result)

    assert info.stale is True
    assert info.data_age_days == 174
    assert info.dataset_version == "2.0.0"
    assert info.dataset_date == "2026-12-09"


async def test_chat_flow_surfaces_stale_in_payload(
    monkeypatch, make_service, test_catalog
):
    import app.services.pricing.engine as engine_module

    class FutureDate(date):
        @classmethod
        def today(cls):
            return date(2027, 6, 1)

    monkeypatch.setattr(engine_module, "date", FutureDate)

    svc = make_service(
        FakeLLM([ready_ext(pricing_service_key=PLUMBING_VISIT)]),
        catalog=test_catalog,
    )
    svc._pricing.stale_after_days = 90

    outcome = await svc.handle_message(
        message="x", conversation_id="stale-1", user_id="u1"
    )

    assert outcome.pricing.stale is True
    assert outcome.payload.pricing.stale is True
    # The price is still delivered.
    assert outcome.payload.min_price is not None
