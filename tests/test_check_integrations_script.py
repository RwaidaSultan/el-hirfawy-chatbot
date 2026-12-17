"""Unit test for the category-coverage logic of scripts/check_integrations.py.

This tests only the pure comparison function with FAKE categories. It does
NOT contact the real Main Backend.
"""

import importlib.util
from pathlib import Path

from app.services.pricing.engine import PricingEngine
from tests.conftest import FAKE_CATEGORIES, REAL_CATALOG
from app.services.pricing.catalog import load_catalog

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_integrations.py"


def load_script():
    spec = importlib.util.spec_from_file_location("check_integrations", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def engine():
    return PricingEngine(load_catalog(REAL_CATALOG))


def test_full_match_for_expected_backend_categories():
    report = load_script().category_coverage(FAKE_CATEGORIES, engine())

    assert report["unmatched_backend"] == []
    assert report["unmatched_catalog"] == []
    assert all(row["services"] == 10 for row in report["backend"])


def test_arabic_backend_names_also_match():
    arabic = [{"id": "1", "name": "سباكة"}, {"id": "2", "nameAr": "كهرباء"}]

    report = load_script().category_coverage(arabic, engine())

    assert [r["services"] for r in report["backend"]] == [10, 10]
    assert report["backend"][0]["catalog_categories"] == ["Plumbing"]


def test_name_mismatch_is_reported_both_ways():
    categories = [
        {"id": "1", "name": "Plumber"},        # not a catalog name
        {"id": "2", "name": "Electrical"},
    ]

    report = load_script().category_coverage(categories, engine())

    assert [r["id"] for r in report["unmatched_backend"]] == ["1"]
    assert "Plumbing" in report["unmatched_catalog"]
    assert "Electrical" not in report["unmatched_catalog"]
