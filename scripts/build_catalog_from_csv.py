"""Rebuild the pricing catalog JSON from the editable CSV (Excel-friendly).

Workflow to update prices WITHOUT touching code:
  1. Open  app/data/source/data/service_pricing_500_egp.csv  in Excel/Sheets.
  2. Change min_price_egp / max_price_egp (and evidence_class / source_ref /
     source_date_context when a price now comes from a real quote).
  3. python scripts/build_catalog_from_csv.py
  4. python scripts/validate_catalog.py app/data/source/data/pricing_catalog_updated.json
  5. Set PRICING_CATALOG_PATH to the new file in .env and restart.

It NEVER overwrites the active catalog: the output is a new file. Prices are
taken exactly as written in the CSV; this tool does not invent or adjust any.
"""

import argparse
import csv
import importlib.util
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app/data/source/data"

BOOL_FIELDS = {"materials_included", "spare_parts_included", "inspection_required"}
NUMBER_FIELDS = {"min_price_egp", "max_price_egp"}


def _validator():
    spec = importlib.util.spec_from_file_location(
        "validate_catalog", ROOT / "scripts/validate_catalog.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.validate


def _to_bool(value: str, field: str, line: int) -> bool:
    text = value.strip().lower()
    if text in {"true", "1", "yes"}:
        return True
    if text in {"false", "0", "no"}:
        return False
    raise ValueError(f"line {line}: {field} must be True/False (got {value!r})")


def _to_number(value: str, field: str, line: int):
    try:
        number = float(value.strip().replace(",", ""))
    except ValueError:
        raise ValueError(f"line {line}: {field} must be a number (got {value!r})")

    return int(number) if number.is_integer() else number


def read_records(csv_path: Path) -> list[dict]:
    with open(csv_path, encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        records = []

        for line, row in enumerate(reader, start=2):
            record = {}

            for field, value in row.items():
                value = (value or "").strip() if field not in BOOL_FIELDS | NUMBER_FIELDS else (value or "")

                if field in BOOL_FIELDS:
                    record[field] = _to_bool(value, field, line)
                elif field in NUMBER_FIELDS:
                    record[field] = _to_number(value, field, line)
                else:
                    record[field] = value

            records.append(record)

    return records


def build_catalog(records: list[dict], base: dict, *, version: str, today: str) -> dict:
    catalog = {k: v for k, v in base.items() if k != "records"}

    catalog["version"] = version
    catalog["last_updated"] = today
    catalog["total_pricing_records"] = len(records)
    catalog["categories"] = list(dict.fromkeys(r["category_id"] for r in records))
    catalog["records"] = records

    return catalog


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", default=str(DATA / "service_pricing_500_egp.csv"))
    parser.add_argument("--base", default=str(DATA / "pricing_catalog_500_egp.json"))
    parser.add_argument("--out", default=str(DATA / "pricing_catalog_updated.json"))
    parser.add_argument("--version", default=None, help="default: base version with patch+1")
    parser.add_argument("--date", default=date.today().isoformat())
    args = parser.parse_args()

    base = json.loads(Path(args.base).read_text(encoding="utf-8"))

    version = args.version
    if not version:
        major, minor, patch = (base.get("version", "1.0.0").split(".") + ["0", "0"])[:3]
        version = f"{major}.{minor}.{int(patch) + 1}"

    try:
        records = read_records(Path(args.csv))
    except ValueError as exc:
        print(f"ERROR: {exc}")
        return 1

    catalog = build_catalog(records, base, version=version, today=args.date)
    errors, warnings, stats = _validator()(catalog)

    print(f"records={stats.get('records')} services={stats.get('services')} "
          f"errors={len(errors)} warnings={len(warnings)}")
    for message in errors:
        print("  [ERROR]  ", message)

    if errors:
        print("Nothing written. Fix the CSV and run again.")
        return 1

    for message in warnings[:20]:
        print("  [warning]", message)

    Path(args.out).write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"written: {args.out}  (version {version}, last_updated {args.date})")
    print("Activate with PRICING_CATALOG_PATH in .env, then restart the service.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
