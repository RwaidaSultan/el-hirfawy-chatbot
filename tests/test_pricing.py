
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.services.pricing.catalog import (
    PricingCatalog,
    PricingService,
    PricingVariant,
    category_names_from_backend,
    load_catalog,
)
from app.services.pricing.engine import (
    PricingConfidence,
    PricingEngine,
    PricingStatus,
)


# ---------------------------------------------------------
# Test helpers
# ---------------------------------------------------------

def make_variant(
    *,
    service_id="TEST-001",
    scope_variant="عادي",
    unit="زيارة",
    minimum=100,
    maximum=200,
    confidence="medium",
    evidence_class="published_range",
    inspection_required=False,
):
    return PricingVariant(
        service_id=service_id,
        scope_variant=scope_variant,
        unit=unit,
        min_price_egp=minimum,
        max_price_egp=maximum,
        price_type="labor_only",
        materials_included=False,
        spare_parts_included=False,
        evidence_class=evidence_class,
        confidence=confidence,
        inspection_required=inspection_required,
    )


def make_service(
    *,
    key="TEST-001",
    category_key="Plumbing",
    category_ar="سباكة",
    name_ar="خدمة اختبار",
    unit="زيارة",
    variants=None,
):
    if variants is None:
        variants = [make_variant()]

    return PricingService(
        key=key,
        category_key=category_key,
        category_ar=category_ar,
        name_ar=name_ar,
        unit=unit,
        variants=variants,
    )


def make_catalog(*services):
    return PricingCatalog(
        dataset_name="Test Catalog",
        version="1.0",
        currency="EGP",
        categories=["Plumbing", "Painting"],
        services=list(services),
    )


# ---------------------------------------------------------
# Catalog loading
# ---------------------------------------------------------

def test_load_real_catalog():
    catalog = load_catalog()

    assert isinstance(catalog, PricingCatalog)
    assert catalog.currency == "EGP"
    assert len(catalog.services) > 0
    assert len(catalog.categories) == 10


def test_real_catalog_contains_egp_0001():
    catalog = load_catalog()

    service = catalog.get_service("EGP-0001")

    assert service is not None
    assert service.category_key == "Plumbing"
    assert service.category_ar == "سباكة"
    assert service.name_ar == "كشف ومعاينة سباكة"
    assert service.unit == "زيارة"


def test_real_service_has_five_pricing_variants():
    catalog = load_catalog()

    service = catalog.get_service("EGP-0001")

    assert service is not None
    assert len(service.variants) == 5

    variant_names = {
        variant.scope_variant
        for variant in service.variants
    }

    assert "اقتصادي / سهل" in variant_names
    assert "عادي" in variant_names
    assert "متوسط التعقيد" in variant_names
    assert "صعب / وصول محدود" in variant_names
    assert "موسع / أكثر من بند" in variant_names


def test_catalog_rejects_non_egp_currency():
    with pytest.raises(ValidationError):
        PricingCatalog(
            dataset_name="Invalid",
            version="1.0",
            currency="USD",
            categories=[],
            services=[],
        )


def test_catalog_rejects_duplicate_service_keys():
    service = make_service()

    with pytest.raises(ValidationError):
        make_catalog(service, service)


def test_catalog_rejects_service_without_variants():
    service = make_service(variants=[])

    with pytest.raises(ValidationError):
        make_catalog(service)


def test_variant_rejects_invalid_price_range():
    with pytest.raises(ValidationError):
        make_variant(minimum=300, maximum=100)


def test_services_for_prompt_does_not_expose_prices():
    catalog = load_catalog()

    prompt_services = catalog.services_for_prompt()

    assert prompt_services

    for service in prompt_services:
        assert "key" in service
        assert "category" in service
        assert "name" in service
        assert "unit" in service

        assert "min_price_egp" not in service
        assert "max_price_egp" not in service
        assert "price" not in service


# ---------------------------------------------------------
# Backend category names
# ---------------------------------------------------------

def test_category_names_from_backend():
    names = category_names_from_backend({
        "id": "cat-plumbing",
        "name": "Plumbing",
        "nameAr": "سباكة",
    })

    assert "Plumbing" in names
    assert "سباكة" in names


def test_category_names_from_backend_removes_duplicates():
    names = category_names_from_backend({
        "name": "Plumbing",
        "nameEn": "plumbing",
    })

    assert len(names) == 1


def test_category_names_from_invalid_input():
    assert category_names_from_backend(None) == []
    assert category_names_from_backend("Plumbing") == []


# ---------------------------------------------------------
# Category validation
# ---------------------------------------------------------

def test_engine_accepts_matching_english_category():
    catalog = make_catalog(make_service())
    engine = PricingEngine(catalog)

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="TEST-001",
    )

    assert result.status == PricingStatus.OK
    assert result.min_egp == Decimal("100.00")
    assert result.max_egp == Decimal("200.00")


def test_engine_accepts_matching_arabic_category():
    catalog = make_catalog(make_service())
    engine = PricingEngine(catalog)

    result = engine.estimate(
        backend_category_names=["سباكة"],
        service_key="TEST-001",
    )

    assert result.status == PricingStatus.OK


def test_engine_rejects_category_mismatch():
    catalog = make_catalog(make_service())
    engine = PricingEngine(catalog)

    result = engine.estimate(
        backend_category_names=["Painting"],
        service_key="TEST-001",
    )

    assert result.status == PricingStatus.NO_PRICING_DATA
    assert (
        "service_category_does_not_match_backend_category"
        in result.assumptions
    )


@pytest.mark.parametrize(
    "category_names",
    [
        None,
        [],
        [""],
    ],
)
def test_engine_rejects_missing_backend_category(category_names):
    catalog = make_catalog(make_service())
    engine = PricingEngine(catalog)

    result = engine.estimate(
        backend_category_names=category_names,
        service_key="TEST-001",
    )

    assert result.status == PricingStatus.NO_PRICING_DATA


def test_engine_returns_no_data_for_unknown_service():
    catalog = make_catalog(make_service())
    engine = PricingEngine(catalog)

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="UNKNOWN-SERVICE",
    )

    assert result.status == PricingStatus.NO_PRICING_DATA
    assert "service_not_found_in_pricing_catalog" in result.assumptions


# ---------------------------------------------------------
# Pricing calculation
# ---------------------------------------------------------

def test_flat_service_defaults_quantity_to_one():
    catalog = make_catalog(make_service())
    engine = PricingEngine(catalog)

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="TEST-001",
    )

    assert result.status == PricingStatus.OK
    assert result.quantity == Decimal("1")
    assert result.min_egp == Decimal("100.00")
    assert result.max_egp == Decimal("200.00")
    assert "quantity_defaulted_to_one_unit" in result.assumptions


def test_flat_service_with_explicit_quantity():
    catalog = make_catalog(make_service())
    engine = PricingEngine(catalog)

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="TEST-001",
        quantity=2,
    )

    assert result.status == PricingStatus.OK
    assert result.min_egp == Decimal("200.00")
    assert result.max_egp == Decimal("400.00")


def test_area_service_requires_quantity():
    service = make_service(
        key="PAINT-001",
        category_key="Painting",
        category_ar="نقاشة",
        unit="متر مربع",
        variants=[
            make_variant(
                service_id="PAINT-001",
                unit="متر مربع",
                minimum=20,
                maximum=60,
            )
        ],
    )

    engine = PricingEngine(make_catalog(service))

    result = engine.estimate(
        backend_category_names=["Painting"],
        service_key="PAINT-001",
    )

    assert result.status == PricingStatus.NEEDS_INFO
    assert result.missing_inputs == ["quantity"]


def test_area_service_calculates_price_using_quantity():
    service = make_service(
        key="PAINT-001",
        category_key="Painting",
        category_ar="نقاشة",
        unit="متر مربع",
        variants=[
            make_variant(
                service_id="PAINT-001",
                unit="متر مربع",
                minimum=20,
                maximum=60,
            )
        ],
    )

    engine = PricingEngine(make_catalog(service))

    result = engine.estimate(
        backend_category_names=["Painting"],
        service_key="PAINT-001",
        quantity=10,
    )

    assert result.status == PricingStatus.OK
    assert result.min_egp == Decimal("200.00")
    assert result.max_egp == Decimal("600.00")
    assert result.quantity == Decimal("10.00")


def test_area_service_supports_decimal_quantity():
    service = make_service(
        key="PAINT-001",
        category_key="Painting",
        category_ar="نقاشة",
        unit="متر مربع",
        variants=[
            make_variant(
                service_id="PAINT-001",
                unit="متر مربع",
                minimum=20,
                maximum=60,
            )
        ],
    )

    engine = PricingEngine(make_catalog(service))

    result = engine.estimate(
        backend_category_names=["Painting"],
        service_key="PAINT-001",
        quantity=12.5,
    )

    assert result.status == PricingStatus.OK
    assert result.min_egp == Decimal("250.00")
    assert result.max_egp == Decimal("750.00")


# ---------------------------------------------------------
# Quantity validation
# ---------------------------------------------------------

@pytest.mark.parametrize(
    "quantity",
    [
        0,
        -1,
        5001,
        "abc",
        True,
    ],
)
def test_engine_rejects_invalid_quantity(quantity):
    catalog = make_catalog(make_service())
    engine = PricingEngine(catalog)

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="TEST-001",
        quantity=quantity,
    )

    assert result.status == PricingStatus.NEEDS_INFO
    assert result.missing_inputs == ["valid_quantity"]


def test_engine_rejects_invalid_area_quantity():
    service = make_service(
        key="PAINT-001",
        category_key="Painting",
        category_ar="نقاشة",
        unit="متر مربع",
        variants=[
            make_variant(
                service_id="PAINT-001",
                unit="متر مربع",
                minimum=20,
                maximum=60,
            )
        ],
    )

    engine = PricingEngine(make_catalog(service))

    result = engine.estimate(
        backend_category_names=["Painting"],
        service_key="PAINT-001",
        quantity="invalid",
    )

    assert result.status == PricingStatus.NEEDS_INFO
    assert result.missing_inputs == ["valid_quantity"]


# ---------------------------------------------------------
# Complexity / variant selection
# ---------------------------------------------------------

def test_engine_selects_ordinary_variant_by_default():
    variants = [
        make_variant(
            service_id="TEST-001",
            scope_variant="اقتصادي / سهل",
            minimum=80,
            maximum=150,
        ),
        make_variant(
            service_id="TEST-002",
            scope_variant="عادي",
            minimum=100,
            maximum=200,
        ),
        make_variant(
            service_id="TEST-003",
            scope_variant="متوسط التعقيد",
            minimum=120,
            maximum=250,
        ),
    ]

    service = make_service(variants=variants)
    engine = PricingEngine(make_catalog(service))

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="TEST-001",
    )

    assert result.status == PricingStatus.OK
    assert result.selected_variant == "عادي"
    assert result.min_egp == Decimal("100.00")
    assert result.max_egp == Decimal("200.00")


@pytest.mark.parametrize(
    "complexity, expected_variant, expected_min, expected_max",
    [
        ("low", "اقتصادي / سهل", "80.00", "150.00"),
        ("normal", "عادي", "100.00", "200.00"),
        ("medium", "متوسط التعقيد", "120.00", "250.00"),
    ],
)
def test_engine_selects_complexity_variant(
    complexity,
    expected_variant,
    expected_min,
    expected_max,
):
    variants = [
        make_variant(
            service_id="TEST-001",
            scope_variant="اقتصادي / سهل",
            minimum=80,
            maximum=150,
        ),
        make_variant(
            service_id="TEST-002",
            scope_variant="عادي",
            minimum=100,
            maximum=200,
        ),
        make_variant(
            service_id="TEST-003",
            scope_variant="متوسط التعقيد",
            minimum=120,
            maximum=250,
        ),
    ]

    service = make_service(variants=variants)
    engine = PricingEngine(make_catalog(service))

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="TEST-001",
        complexity=complexity,
    )

    assert result.status == PricingStatus.OK
    assert result.selected_variant == expected_variant
    assert result.min_egp == Decimal(expected_min)
    assert result.max_egp == Decimal(expected_max)


def test_engine_selects_high_complexity_variant():
    variants = [
        make_variant(
            service_id="TEST-001",
            scope_variant="عادي",
            minimum=100,
            maximum=200,
        ),
        make_variant(
            service_id="TEST-002",
            scope_variant="صعب / وصول محدود",
            minimum=300,
            maximum=600,
        ),
    ]

    service = make_service(variants=variants)
    engine = PricingEngine(make_catalog(service))

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="TEST-001",
        complexity="high",
    )

    assert result.status == PricingStatus.OK
    assert result.selected_variant == "صعب / وصول محدود"
    assert result.min_egp == Decimal("300.00")
    assert result.max_egp == Decimal("600.00")


def test_engine_returns_needs_info_when_no_ordinary_variant():
    service = make_service(
        variants=[
            make_variant(
                service_id="TEST-001",
                scope_variant="اقتصادي / سهل",
            )
        ]
    )

    engine = PricingEngine(make_catalog(service))

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="TEST-001",
    )

    assert result.status == PricingStatus.NEEDS_INFO
    assert result.missing_inputs == ["complexity"]


def test_unknown_complexity_does_not_fallback_to_ordinary():
    service = make_service(
        variants=[
            make_variant(
                scope_variant="عادي",
                minimum=100,
                maximum=200,
            )
        ]
    )

    engine = PricingEngine(make_catalog(service))

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="TEST-001",
        complexity="extreme",
    )

    assert result.status == PricingStatus.NEEDS_INFO
    assert result.missing_inputs == ["complexity"]
    assert result.min_egp is None
    assert result.max_egp is None
    assert (
        "unsupported_complexity_requires_clarification"
        in result.assumptions
    )


def test_unavailable_known_complexity_does_not_fallback_to_ordinary():
    service = make_service(
        variants=[
            make_variant(
                scope_variant="عادي",
                minimum=100,
                maximum=200,
            )
        ]
    )

    engine = PricingEngine(make_catalog(service))

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="TEST-001",
        complexity="high",
    )

    assert result.status == PricingStatus.NEEDS_INFO
    assert result.missing_inputs == ["complexity"]
    assert result.min_egp is None
    assert result.max_egp is None
    assert (
        "requested_complexity_variant_not_available"
        in result.assumptions
    )


def test_engine_matches_variant_after_normalizing_whitespace():
    service = make_service(
        variants=[
            make_variant(
                scope_variant="  متوسط   التعقيد  ",
                minimum=120,
                maximum=250,
            )
        ]
    )

    engine = PricingEngine(make_catalog(service))

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="TEST-001",
        complexity="متوسط التعقيد",
    )

    assert result.status == PricingStatus.OK
    assert result.min_egp == Decimal("120.00")
    assert result.max_egp == Decimal("250.00")


# ---------------------------------------------------------
# Inspection and confidence
# ---------------------------------------------------------

def test_inspection_required_can_still_return_price_estimate():
    service = make_service(
        variants=[
            make_variant(
                inspection_required=True,
                minimum=100,
                maximum=250,
            )
        ]
    )

    engine = PricingEngine(make_catalog(service))

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="TEST-001",
    )

    assert result.status == PricingStatus.INSPECTION_REQUIRED
    assert result.inspection_required is True
    assert result.has_estimate is True
    assert result.price_range == (
        Decimal("100.00"),
        Decimal("250.00"),
    )


def test_published_medium_confidence_maps_to_medium():
    service = make_service(
        variants=[
            make_variant(
                confidence="medium",
                evidence_class="published_range",
            )
        ]
    )

    engine = PricingEngine(make_catalog(service))

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="TEST-001",
    )

    assert result.confidence == PricingConfidence.MEDIUM


def test_non_published_medium_confidence_maps_to_low():
    service = make_service(
        variants=[
            make_variant(
                confidence="medium",
                evidence_class="estimated",
            )
        ]
    )

    engine = PricingEngine(make_catalog(service))

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="TEST-001",
    )

    assert result.confidence == PricingConfidence.LOW


# ---------------------------------------------------------
# Result metadata
# ---------------------------------------------------------

def test_result_contains_catalog_metadata():
    service = make_service(
        variants=[
            make_variant(
                minimum=100,
                maximum=200,
                inspection_required=True,
            )
        ]
    )

    engine = PricingEngine(make_catalog(service))

    result = engine.estimate(
        backend_category_names=["Plumbing"],
        service_key="TEST-001",
    )

    assert result.service_key == "TEST-001"
    assert result.service_name == "خدمة اختبار"
    assert result.category_key == "Plumbing"
    assert result.unit == "زيارة"
    assert result.selected_variant == "عادي"
    assert result.inspection_required is True
    assert result.materials_included is False
    assert result.spare_parts_included is False
