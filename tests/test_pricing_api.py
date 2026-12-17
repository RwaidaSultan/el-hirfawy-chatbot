"""Flow 1: POST /pricing/estimate and GET /pricing/services over HTTP.

Everything external is faked (backend Categories). These are API tests
with mocks, NOT real Main Backend integration tests.
"""

import json
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.container import Container
from app.main import create_app
from app.services.categories_service import CategoriesUnavailableError
from app.services.pricing.catalog import load_catalog
from app.services.pricing.engine import PricingEngine
from tests.conftest import (
    API_HEADERS,
    CALLBACK_HEADERS,
    FakeCategories,
)

RAW_CATALOG = (
    Path(__file__).resolve().parent.parent
    / "app" / "data" / "source" / "data" / "pricing_catalog_500_egp.json"
)

# Real services of the active dataset.
PLUMBING_VISIT = "EGP-0001"      # Plumbing, unit=visit, published_range
PAINTING_AREA = "EGP-0106"       # Painting, unit=m2, estimated_benchmark
TILING_AREA = "EGP-0251"         # Tiling, unit=m2

PLUMBING_ID = "cat-plumbing"
PAINTING_ID = "cat-painting"
TILING_ID = "cat-tiling"


@pytest.fixture(scope="module")
def raw_records():
    return json.loads(RAW_CATALOG.read_text(encoding="utf-8"))["records"]


@pytest.fixture
def make_pricing_client():
    clients: list[TestClient] = []

    def _make(*, categories=None, stale_after_days=None, engine=True):
        pricing = (
            PricingEngine(
                load_catalog(RAW_CATALOG),
                stale_after_days=stale_after_days,
            )
            if engine
            else None
        )

        container = Container(
            chat_service=None,
            categories=categories or FakeCategories(),
            llm=None,
            pricing=pricing,
        )

        client = TestClient(create_app(container))
        client.__enter__()
        clients.append(client)
        return client

    yield _make

    for client in clients:
        client.__exit__(None, None, None)


def estimate(client, body, headers=API_HEADERS):
    return client.post("/pricing/estimate", json=body, headers=headers)


def expected_range(raw_records, service_id_prefix_name, category, variant, qty):
    """Compute the expected EGP range directly from the raw dataset file."""
    row = next(
        r
        for r in raw_records
        if r["category_id"] == category
        and r["service_name_ar"] == service_id_prefix_name
        and r["service_scope_variant"] == variant
    )
    q = Decimal(str(qty))
    lo = (Decimal(str(row["min_price_egp"])) * q).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    hi = (Decimal(str(row["max_price_egp"])) * q).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return float(lo), float(hi), row


# ---------------------------------------------------------------- auth


def test_estimate_requires_api_key(make_pricing_client):
    client = make_pricing_client()
    body = {"categoryId": PLUMBING_ID, "serviceKey": PLUMBING_VISIT}

    assert estimate(client, body, headers={}).status_code == 401
    assert estimate(client, body, headers={"x-api-key": "wrong"}).status_code == 401


def test_callback_key_cannot_call_pricing(make_pricing_client):
    client = make_pricing_client()
    body = {"categoryId": PLUMBING_ID, "serviceKey": PLUMBING_VISIT}

    assert estimate(client, body, headers=CALLBACK_HEADERS).status_code == 401


def test_pricing_unavailable_when_engine_missing(make_pricing_client):
    client = make_pricing_client(engine=False)
    response = estimate(
        client, {"categoryId": PLUMBING_ID, "serviceKey": PLUMBING_VISIT}
    )

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "PRICING_UNAVAILABLE"


# ------------------------------------------------------------- success


def test_flat_service_success_is_egp_and_from_dataset(
    make_pricing_client, raw_records
):
    client = make_pricing_client()

    response = estimate(
        client, {"categoryId": PLUMBING_ID, "serviceKey": PLUMBING_VISIT}
    )

    assert response.status_code == 200
    body = response.json()

    lo, hi, row = expected_range(
        raw_records, "كشف ومعاينة سباكة", "Plumbing", "عادي", 1
    )

    assert body["currency"] == "EGP"
    assert body["status"] == "INSPECTION_REQUIRED"
    assert body["hasEstimate"] is True
    assert body["minEgp"] == lo == 100.0
    assert body["maxEgp"] == hi == 250.0
    assert body["categoryId"] == PLUMBING_ID
    assert body["inspectionRequired"] is True
    assert body["isEstimateOnly"] is True
    assert body["selectedVariant"] == "عادي"
    assert body["quantity"] == 1.0
    assert "quantity_defaulted_to_one_unit" in body["assumptions"]
    # No piastre conversion anywhere.
    assert body["maxEgp"] < 1000


def test_area_service_price_is_unit_price_times_quantity(
    make_pricing_client, raw_records
):
    client = make_pricing_client()

    response = estimate(
        client,
        {
            "categoryId": PAINTING_ID,
            "serviceKey": PAINTING_AREA,
            "quantity": 20,
            "complexity": "normal",
        },
    )

    assert response.status_code == 200
    body = response.json()

    lo, hi, _ = expected_range(
        raw_records, "دهان حائط داخلي (مصنعية)", "Painting", "عادي", 20
    )

    assert body["minEgp"] == lo == 400.0
    assert body["maxEgp"] == hi == 1200.0
    assert body["quantity"] == 20.0
    assert body["unit"] == "متر مربع"
    assert body["status"] == "OK"


def test_decimal_quantity_is_supported(make_pricing_client):
    client = make_pricing_client()

    body = estimate(
        client,
        {
            "categoryId": PAINTING_ID,
            "serviceKey": PAINTING_AREA,
            "quantity": 12.5,
            "complexity": "normal",
        },
    ).json()

    assert body["minEgp"] == 250.0
    assert body["maxEgp"] == 750.0


def test_complexity_selects_matching_dataset_variant(
    make_pricing_client, raw_records
):
    client = make_pricing_client()

    body = estimate(
        client,
        {
            "categoryId": TILING_ID,
            "serviceKey": TILING_AREA,
            "quantity": 10,
            "complexity": "high",
        },
    ).json()

    lo, hi, row = expected_range(
        raw_records, "تركيب سيراميك أرضيات (مصنعية)", "Tiling",
        "صعب / وصول محدود", 10,
    )

    assert body["selectedVariant"] == "صعب / وصول محدود"
    assert body["minEgp"] == lo
    assert body["maxEgp"] == hi


def test_estimated_benchmark_is_labelled_and_low_confidence(
    make_pricing_client,
):
    client = make_pricing_client()

    body = estimate(
        client,
        {
            "categoryId": PAINTING_ID,
            "serviceKey": PAINTING_AREA,
            "quantity": 5,
        },
    ).json()

    # 335/500 dataset rows are model-estimated benchmarks, not quotations.
    assert body["evidenceClass"] == "estimated_benchmark"
    assert body["confidence"] == "low"
    assert body["priceValidity"] == "indicative_only"
    assert body["isEstimateOnly"] is True


def test_published_range_is_labelled_medium_confidence(make_pricing_client):
    client = make_pricing_client()

    body = estimate(
        client, {"categoryId": PLUMBING_ID, "serviceKey": PLUMBING_VISIT}
    ).json()

    assert body["evidenceClass"] == "published_range"
    assert body["confidence"] == "medium"
    # Even a published range is a public-guide indication, not a quote.
    assert body["priceValidity"] == "indicative_only"


def test_optional_address_and_description_are_accepted_not_priced(
    make_pricing_client,
):
    client = make_pricing_client()

    plain = estimate(
        client, {"categoryId": PLUMBING_ID, "serviceKey": PLUMBING_VISIT}
    ).json()

    with_form = estimate(
        client,
        {
            "categoryId": PLUMBING_ID,
            "serviceKey": PLUMBING_VISIT,
            "address": "  المعادي   شارع 9 ",
            "description": "تسريب تحت الحوض",
        },
    )

    assert with_form.status_code == 200

    body = with_form.json()
    payload = body.pop("requestPayload")

    # Address/description never change the calculated price...
    assert plain.pop("requestPayload") is None
    assert body.pop("requestSummary") is not None
    assert plain.pop("requestSummary") is None
    assert body == plain

    # ...but they make the unified payload available.
    assert payload["address"] == "المعادي شارع 9"
    assert payload["minPrice"] == plain["minEgp"]


# ---------------------------------------------------- hard validation


def test_unknown_category_is_422(make_pricing_client):
    client = make_pricing_client()

    response = estimate(
        client, {"categoryId": "nope", "serviceKey": PLUMBING_VISIT}
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_CATEGORY"


def test_unknown_service_is_422(make_pricing_client):
    client = make_pricing_client()

    response = estimate(
        client, {"categoryId": PLUMBING_ID, "serviceKey": "EGP-9999"}
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "UNKNOWN_PRICING_SERVICE"


def test_service_category_mismatch_is_422(make_pricing_client):
    client = make_pricing_client()

    # A plumbing service sent with the Painting category.
    response = estimate(
        client, {"categoryId": PAINTING_ID, "serviceKey": PLUMBING_VISIT}
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "SERVICE_CATEGORY_MISMATCH"


def test_backend_category_without_names_is_503(make_pricing_client):
    client = make_pricing_client(
        categories=FakeCategories([{"id": "weird", "foo": "bar"}])
    )

    response = estimate(
        client, {"categoryId": "weird", "serviceKey": PLUMBING_VISIT}
    )

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "INVALID_CATEGORY_DATA"


def test_categories_unavailable_is_503(make_pricing_client):
    client = make_pricing_client(
        categories=FakeCategories(error=CategoriesUnavailableError("down"))
    )

    response = estimate(
        client, {"categoryId": PLUMBING_ID, "serviceKey": PLUMBING_VISIT}
    )

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "CATEGORIES_UNAVAILABLE"


@pytest.mark.parametrize(
    "extra",
    [
        {"minPrice": 1},
        {"unknownField": "x"},
        {"price": 100},
    ],
)
def test_unknown_request_fields_are_rejected(make_pricing_client, extra):
    client = make_pricing_client()

    response = estimate(
        client,
        {
            "categoryId": PLUMBING_ID,
            "serviceKey": PLUMBING_VISIT,
            **extra,
        },
    )

    assert response.status_code == 422


@pytest.mark.parametrize(
    "body",
    [
        {"serviceKey": PLUMBING_VISIT},
        {"categoryId": PLUMBING_ID},
        {"categoryId": "  ", "serviceKey": PLUMBING_VISIT},
        {"categoryId": PLUMBING_ID, "serviceKey": ""},
        {"categoryId": PLUMBING_ID, "serviceKey": PLUMBING_VISIT, "quantity": True},
        {"categoryId": PLUMBING_ID, "serviceKey": PLUMBING_VISIT, "quantity": "abc"},
        {"categoryId": PLUMBING_ID, "serviceKey": PLUMBING_VISIT, "address": "x" * 301},
        {"categoryId": PLUMBING_ID, "serviceKey": PLUMBING_VISIT, "description": "x" * 1001},
    ],
)
def test_malformed_requests_are_422(make_pricing_client, body):
    client = make_pricing_client()

    assert estimate(client, body).status_code == 422


# ------------------------------------------- quantity / complexity rules


def test_area_service_without_quantity_needs_info_and_no_price(
    make_pricing_client,
):
    client = make_pricing_client()

    response = estimate(
        client, {"categoryId": PAINTING_ID, "serviceKey": PAINTING_AREA}
    )

    assert response.status_code == 200
    body = response.json()

    assert body["status"] == "NEEDS_INFO"
    assert body["hasEstimate"] is False
    assert body["minEgp"] is None and body["maxEgp"] is None
    assert body["missingInputs"] == ["quantity"]


@pytest.mark.parametrize("quantity", [0, -3, 5001, 10**9])
def test_out_of_range_quantity_never_returns_a_price(
    make_pricing_client, quantity
):
    client = make_pricing_client()

    response = estimate(
        client,
        {
            "categoryId": PAINTING_ID,
            "serviceKey": PAINTING_AREA,
            "quantity": quantity,
        },
    )

    assert response.status_code == 200
    body = response.json()

    assert body["status"] == "NEEDS_INFO"
    assert body["hasEstimate"] is False
    assert body["minEgp"] is None
    assert body["missingInputs"] == ["valid_quantity"]


def test_quantity_upper_bound_is_inclusive(make_pricing_client):
    client = make_pricing_client()

    body = estimate(
        client,
        {
            "categoryId": PAINTING_ID,
            "serviceKey": PAINTING_AREA,
            "quantity": 5000,
            "complexity": "normal",
        },
    ).json()

    assert body["hasEstimate"] is True
    assert body["minEgp"] == 100000.0


def test_unknown_complexity_does_not_fall_back_to_ordinary(
    make_pricing_client,
):
    client = make_pricing_client()

    body = estimate(
        client,
        {
            "categoryId": PAINTING_ID,
            "serviceKey": PAINTING_AREA,
            "quantity": 10,
            "complexity": "super-duper",
        },
    ).json()

    assert body["status"] == "NEEDS_INFO"
    assert body["hasEstimate"] is False
    assert body["missingInputs"] == ["complexity"]
    assert "unsupported_complexity_requires_clarification" in body["assumptions"]


def test_exact_arabic_variant_label_is_accepted(make_pricing_client):
    client = make_pricing_client()

    body = estimate(
        client,
        {
            "categoryId": PAINTING_ID,
            "serviceKey": PAINTING_AREA,
            "quantity": 10,
            "complexity": "عادي",
        },
    ).json()

    assert body["hasEstimate"] is True
    assert body["selectedVariant"] == "عادي"


# ------------------------------------------------------------- staleness


def test_fresh_dataset_is_not_stale(make_pricing_client):
    client = make_pricing_client(stale_after_days=36500)

    body = estimate(
        client, {"categoryId": PLUMBING_ID, "serviceKey": PLUMBING_VISIT}
    ).json()

    assert body["stale"] is False
    assert body["datasetVersion"] == "2.0.0"
    assert body["datasetDate"] == "2026-12-09"
    assert body["dataAgeDays"] >= 0
    assert "pricing_dataset_stale" not in body["assumptions"]


def test_old_dataset_is_flagged_stale_but_still_priced(make_pricing_client):
    # created_date 2026-12-09 is always older than a 0-day limit tomorrow;
    # use 1 day so the dataset is stale as soon as the clock moves on.
    client = make_pricing_client(stale_after_days=1)
    engine = client.app.state.container.pricing

    from datetime import date

    result = engine.estimate(
        ["Plumbing"], PLUMBING_VISIT, today=date(2027, 6, 1)
    )

    assert result.stale is True
    assert result.has_estimate is True
    assert result.confidence.value == "low"
    assert "pricing_dataset_stale" in result.assumptions


# -------------------------------------------------------- services list


def test_services_requires_api_key(make_pricing_client):
    client = make_pricing_client()

    assert client.get(
        "/pricing/services", params={"categoryId": PLUMBING_ID}
    ).status_code == 401


def test_services_requires_category_id(make_pricing_client):
    client = make_pricing_client()

    assert client.get(
        "/pricing/services", headers=API_HEADERS
    ).status_code == 422


def test_services_unknown_category_is_422(make_pricing_client):
    client = make_pricing_client()

    response = client.get(
        "/pricing/services",
        params={"categoryId": "nope"},
        headers=API_HEADERS,
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_CATEGORY"


def test_services_lists_only_that_category_without_prices(
    make_pricing_client,
):
    client = make_pricing_client()

    response = client.get(
        "/pricing/services",
        params={"categoryId": PAINTING_ID},
        headers=API_HEADERS,
    )

    assert response.status_code == 200
    body = response.json()

    assert body["categoryId"] == PAINTING_ID
    assert body["currency"] == "EGP"
    assert len(body["services"]) == 10
    assert {s["categoryKey"] for s in body["services"]} == {"Painting"}

    raw = json.dumps(body, ensure_ascii=False)
    for forbidden in ("minEgp", "maxEgp", "min_price", "minPrice"):
        assert forbidden not in raw

    area = next(s for s in body["services"] if s["serviceKey"] == PAINTING_AREA)
    assert area["quantityRequired"] is True
    assert {o["key"] for o in area["complexityOptions"]} == {
        "low", "normal", "medium", "high", "expanded",
    }


def test_every_listed_service_is_estimable_for_its_category(
    make_pricing_client,
):
    """Listing and estimating must agree (no unusable services listed)."""
    client = make_pricing_client()

    for category_id in (PLUMBING_ID, PAINTING_ID, TILING_ID):
        listing = client.get(
            "/pricing/services",
            params={"categoryId": category_id},
            headers=API_HEADERS,
        ).json()

        for item in listing["services"]:
            body = {
                "categoryId": category_id,
                "serviceKey": item["serviceKey"],
                "complexity": "normal",
            }
            if item["quantityRequired"]:
                body["quantity"] = 2

            response = estimate(client, body)

            assert response.status_code == 200, item
            assert response.json()["hasEstimate"] is True, item
