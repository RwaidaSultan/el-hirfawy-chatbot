"""The evaluation/validation tools themselves (no real Gemini, no network)."""

import csv
import importlib.util
import json
from pathlib import Path

import pytest

from app.models.conversation import RequestStatus
from tests.conftest import FakeLLM, ext
from tests.test_persistence_and_unified_payload import service_on

pytestmark = pytest.mark.anyio

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
ROOT = SCRIPTS.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------ evaluation


def test_messy_set_is_well_formed_and_covers_every_category():
    rows = list(csv.DictReader(
        open(ROOT / "app/data/eval/messy_arabic_utterances.csv", encoding="utf-8-sig")
    ))
    categories = {r["category_id"] for r in rows}

    assert len(rows) >= 40
    assert categories == {
        "Plumbing", "Electrical", "Painting", "Carpentry", "Plastering",
        "Tiling", "AC Repair", "Appliances", "Cleaning", "Gardening",
    }
    assert all(r["text_ar"].strip() for r in rows)
    assert any(r["text_ar"].isascii() for r in rows)         # franco-arabic


def test_load_samples_is_deterministic_and_balanced():
    mod = load("evaluate_extraction")

    a = mod.load_samples(per_category=2, messy=False, dataset=True, seed=1)
    b = mod.load_samples(per_category=2, messy=False, dataset=True, seed=1)

    assert a == b and len(a) == 20
    assert {s["source"] for s in a} == {"dataset"}
    assert len(mod.load_samples(0, messy=True, dataset=True, seed=1)) >= 40


async def test_evaluate_and_summarize_with_fake_llm(tmp_path):
    mod = load("evaluate_extraction")

    llm = FakeLLM([
        ext(category_id="Plumbing"),                 # correct
        ext(category_id="Electrical"),               # wrong
        ext(),                                       # no category -> clarification
    ])
    svc = service_on(tmp_path / "e.db", llm)
    svc._categories = mod.StaticCategories(["Plumbing", "Electrical"])

    samples = [
        {"text": "a", "expected": "Plumbing", "source": "t", "note": ""},
        {"text": "b", "expected": "Plumbing", "source": "t", "note": "n"},
        {"text": "c", "expected": "Electrical", "source": "t", "note": ""},
    ]

    results = await mod.evaluate(svc, samples, delay=0)
    summary = mod.summarize(results)

    assert summary["total"] == 3 and summary["errors"] == 0
    assert summary["correct"] == 1
    assert summary["wrong_category"] == 1
    assert summary["no_category_asked_clarification"] == 1
    assert summary["accuracy_over_all"] == 0.333
    assert summary["per_category"]["Plumbing"] == "1/2"
    assert summary["wrong_examples"][0]["got"] == "Electrical"


async def test_evaluate_records_gemini_failures_instead_of_crashing(tmp_path):
    from app.llm.base import LLMUnavailableError

    mod = load("evaluate_extraction")

    class Down:
        name = "down"

        async def generate_json(self, **_):
            raise LLMUnavailableError("down")

    svc = service_on(tmp_path / "e.db", FakeLLM([]))
    svc._llm = Down()
    svc._categories = mod.StaticCategories(["Plumbing"])

    results = await mod.evaluate(
        svc, [{"text": "x", "expected": "Plumbing", "source": "t", "note": ""}], 0
    )
    summary = mod.summarize(results)

    assert summary["errors"] == 1
    assert summary["accuracy_over_answered"] is None


# ------------------------------------------------------ catalog validator


def good_catalog():
    raw = json.loads(
        (ROOT / "app/data/source/data/pricing_catalog_500_egp.json").read_text(encoding="utf-8")
    )
    return raw


def test_active_dataset_has_no_structural_errors():
    errors, warnings, stats = load("validate_catalog").validate(good_catalog())

    assert errors == []
    assert stats["records"] == 500 and stats["services"] == 100


def test_validator_catches_real_problems():
    mod = load("validate_catalog")
    raw = good_catalog()

    raw["currency"] = "USD"
    raw["records"][0]["min_price_egp"] = 500
    raw["records"][0]["max_price_egp"] = 100              # min > max
    raw["records"][1]["min_price_egp"] = -5               # negative
    raw["records"][2]["evidence_class"] = "verified"      # unknown class
    raw["records"][3]["service_id"] = raw["records"][4]["service_id"]  # dup

    errors, _, _ = mod.validate(raw)
    text = " | ".join(errors)

    assert "currency" in text
    assert "min 500 > max 100" in text
    assert "must be > 0" in text
    assert "unknown evidence_class" in text
    assert "duplicate service_id" in text


def test_validator_warns_on_non_monotonic_scenarios():
    mod = load("validate_catalog")
    raw = good_catalog()

    rows = [r for r in raw["records"] if r["service_name_ar"] == raw["records"][0]["service_name_ar"]]
    rows[2]["min_price_egp"] = 1                          # cheaper than 'عادي'

    _, warnings, _ = mod.validate(raw)

    assert any("min 1 <" in w for w in warnings)


def test_validator_handles_empty_catalog():
    errors, _, _ = load("validate_catalog").validate({"currency": "EGP", "records": []})

    assert errors


# ------------------------------------------------------------- setup_env


def test_setup_env_generates_separate_keys_and_never_reuses_gemini():
    mod = load("setup_env")

    text, generated = mod.build_env(
        gemini_key="gemini-key-xyz",
        backend_url="https://be.example.com/",
        backend_api_key="backend-given-key",
    )
    values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)

    assert values["GEMINI_API_KEY"] == "gemini-key-xyz"
    assert values["BACKEND_API_KEY"] == "backend-given-key"
    assert values["BACKEND_BASE_URL"] == "https://be.example.com"
    assert set(generated) == {"AI_SERVICE_API_KEY", "BACKEND_CALLBACK_API_KEY"}
    assert len({values["AI_SERVICE_API_KEY"], values["BACKEND_CALLBACK_API_KEY"],
                values["GEMINI_API_KEY"], values["BACKEND_API_KEY"]}) == 4
    assert len(values["AI_SERVICE_API_KEY"]) >= 48


def test_setup_env_shared_key_mode_uses_fallback():
    mod = load("setup_env")

    text, generated = mod.build_env(
        gemini_key="g", backend_url="https://x", backend_api_key="one-shared-key",
        shared_key=True,
    )
    values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)

    assert values["AI_SERVICE_API_KEY"] == "one-shared-key"
    assert "BACKEND_API_KEY" not in values
    assert set(generated) == {"BACKEND_CALLBACK_API_KEY"}

    with pytest.raises(ValueError):
        mod.build_env(gemini_key="g", backend_url="u", backend_api_key=None,
                      shared_key=True)


def test_setup_env_output_is_a_valid_settings_file(tmp_path):
    """The generated .env must actually load into the service's Settings."""
    from app.core.config import Settings

    mod = load("setup_env")
    text, _ = mod.build_env(gemini_key="g-real-looking-key",
                            backend_url="https://x", backend_api_key="bk-123456789")
    env_file = tmp_path / ".env"
    env_file.write_text(text, encoding="utf-8")

    import os
    saved = {k: os.environ.pop(k) for k in
             ("GEMINI_API_KEY", "AI_SERVICE_API_KEY", "BACKEND_CALLBACK_API_KEY")
             if k in os.environ}
    try:
        s = Settings(_env_file=str(env_file))
    finally:
        os.environ.update(saved)

    assert s.GEMINI_API_KEY == "g-real-looking-key"
    assert s.BACKEND_API_KEY == "bk-123456789"
    assert s.AI_SERVICE_API_KEY != s.BACKEND_CALLBACK_API_KEY


# ------------------------------------------------- build_catalog_from_csv

DATA = ROOT / "app/data/source/data"


def test_csv_round_trip_reproduces_the_active_catalog_exactly():
    mod = load("build_catalog_from_csv")
    base = json.loads((DATA / "pricing_catalog_500_egp.json").read_text(encoding="utf-8"))

    records = mod.read_records(DATA / "service_pricing_500_egp.csv")

    assert records == base["records"]            # byte-for-byte same data
    catalog = mod.build_catalog(records, base, version="2.0.1", today="2027-01-15")
    assert catalog["version"] == "2.0.1"
    assert catalog["last_updated"] == "2027-01-15"
    assert catalog["categories"] == base["categories"]


def test_edited_price_flows_into_a_loadable_catalog_and_the_engine(tmp_path):
    from app.services.pricing.catalog import load_catalog
    from app.services.pricing.engine import PricingEngine

    mod = load("build_catalog_from_csv")
    text = (DATA / "service_pricing_500_egp.csv").read_text(encoding="utf-8-sig")

    lines = text.splitlines()
    header = lines[0].split(",")
    edited = lines[1].split(",")
    assert edited[0] == "EGP-0001"
    # NB: first fields have no embedded commas, so a plain split is safe here
    edited[header.index("min_price_egp")] = "111"
    edited[header.index("max_price_egp")] = "222"
    lines[1] = ",".join(edited)

    csv_path = tmp_path / "prices.csv"
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = tmp_path / "out.json"

    import sys
    argv = sys.argv
    sys.argv = ["x", "--csv", str(csv_path), "--out", str(out), "--date", "2027-02-01"]
    try:
        assert mod.main() == 0
    finally:
        sys.argv = argv

    engine = PricingEngine(load_catalog(out), stale_after_days=90)
    result = engine.estimate(["Plumbing"], "EGP-0001", complexity="low")

    assert (int(result.min_egp), int(result.max_egp)) == (111, 222)
    assert engine.catalog.data_date.isoformat() == "2027-02-01"


def test_bad_csv_values_are_rejected_with_a_line_number(tmp_path):
    mod = load("build_catalog_from_csv")
    text = (DATA / "service_pricing_500_egp.csv").read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    header = lines[0].split(",")
    row = lines[1].split(",")
    row[header.index("min_price_egp")] = "abc"
    lines[1] = ",".join(row)
    bad = tmp_path / "bad.csv"
    bad.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="line 2: min_price_egp"):
        mod.read_records(bad)


def test_builder_refuses_to_write_an_invalid_catalog(tmp_path):
    mod = load("build_catalog_from_csv")
    text = (DATA / "service_pricing_500_egp.csv").read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    header = lines[0].split(",")
    row = lines[1].split(",")
    row[header.index("min_price_egp")] = "900"
    row[header.index("max_price_egp")] = "100"          # min > max
    lines[1] = ",".join(row)
    csv_path = tmp_path / "bad.csv"
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = tmp_path / "never.json"

    import sys
    argv = sys.argv
    sys.argv = ["x", "--csv", str(csv_path), "--out", str(out)]
    try:
        assert mod.main() == 1
    finally:
        sys.argv = argv

    assert not out.exists()
