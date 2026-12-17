"""Sanity-check a pricing catalog JSON before adopting it.

    python scripts/validate_catalog.py                       # active dataset
    python scripts/validate_catalog.py path/to/catalog.json

Prints ERRORS (must fix; exit code 1) and WARNINGS (review). It cannot tell
whether prices are TRUE - only that the file is structurally consistent and
the numbers are internally plausible.
"""

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

VARIANT_ORDER = [
    "اقتصادي / سهل",
    "عادي",
    "متوسط التعقيد",
    "صعب / وصول محدود",
    "موسع / أكثر من بند",
]
KNOWN_EVIDENCE = {"published_range", "estimated_benchmark"}
MAX_SPREAD_RATIO = 6.0          # max/min inside ONE row
MAX_STEP_RATIO = 4.0            # jump between neighbouring scenarios


def validate(raw: dict) -> tuple[list[str], list[str], dict]:
    errors: list[str] = []
    warnings: list[str] = []

    if raw.get("currency") != "EGP":
        errors.append(f"currency must be 'EGP' (got {raw.get('currency')!r})")

    records = raw.get("records")
    if not isinstance(records, list) or not records:
        return errors + ["`records` is missing or empty"], warnings, {}

    ids = Counter(r.get("service_id") for r in records)
    for sid, count in ids.items():
        if count > 1:
            errors.append(f"duplicate service_id {sid}")

    groups: dict[tuple, list[dict]] = defaultdict(list)

    for r in records:
        sid = r.get("service_id", "?")
        lo, hi = r.get("min_price_egp"), r.get("max_price_egp")

        if not isinstance(lo, (int, float)) or not isinstance(hi, (int, float)):
            errors.append(f"{sid}: min/max price must be numbers")
            continue

        if lo <= 0 or hi <= 0:
            errors.append(f"{sid}: prices must be > 0")
        if lo > hi:
            errors.append(f"{sid}: min {lo} > max {hi}")
        elif lo and hi / lo > MAX_SPREAD_RATIO:
            warnings.append(f"{sid}: very wide range {lo}-{hi} (x{hi/lo:.1f})")

        if r.get("evidence_class") not in KNOWN_EVIDENCE:
            errors.append(f"{sid}: unknown evidence_class {r.get('evidence_class')!r}")

        if r.get("service_scope_variant") not in VARIANT_ORDER:
            errors.append(f"{sid}: unknown scenario {r.get('service_scope_variant')!r}")

        for field in ("category_id", "service_name_ar", "unit"):
            if not r.get(field):
                errors.append(f"{sid}: missing {field}")

        groups[
            (r.get("category_id"), r.get("service_name_ar"), r.get("unit"))
        ].append(r)

    for (cat, name, unit), rows in groups.items():
        label = f"{cat} / {name} ({unit})"
        present = {r["service_scope_variant"]: r for r in rows}

        missing = [v for v in VARIANT_ORDER if v not in present]
        if missing:
            warnings.append(f"{label}: missing scenarios {missing}")

        ordered = [present[v] for v in VARIANT_ORDER if v in present]
        for a, b in zip(ordered, ordered[1:]):
            if b["min_price_egp"] < a["min_price_egp"]:
                warnings.append(
                    f"{label}: '{b['service_scope_variant']}' min "
                    f"{b['min_price_egp']} < previous scenario {a['min_price_egp']}"
                )
            if a["min_price_egp"] and b["min_price_egp"] / a["min_price_egp"] > MAX_STEP_RATIO:
                warnings.append(
                    f"{label}: jump x{b['min_price_egp']/a['min_price_egp']:.1f} "
                    f"to '{b['service_scope_variant']}'"
                )

    stats = {
        "records": len(records),
        "services": len(groups),
        "categories": len({k[0] for k in groups}),
        "evidence": dict(Counter(r.get("evidence_class") for r in records)),
        "units": dict(Counter(k[2] for k in groups)),
    }

    return errors, warnings, stats


def main() -> int:
    from app.core.config import settings

    path = Path(
        sys.argv[1] if len(sys.argv) > 1 else settings.PRICING_CATALOG_PATH
    )
    raw = json.loads(path.read_text(encoding="utf-8"))

    errors, warnings, stats = validate(raw)

    print(f"file: {path}")
    print(f"stats: {json.dumps(stats, ensure_ascii=False)}")
    print(f"ERRORS: {len(errors)}   WARNINGS: {len(warnings)}")
    for e in errors:
        print("  [ERROR]  ", e)
    for w in warnings[:60]:
        print("  [warning]", w)
    if len(warnings) > 60:
        print(f"  ... {len(warnings) - 60} more warnings")

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
