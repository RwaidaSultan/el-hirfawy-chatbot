"""Manual checks against the REAL Main Backend and REAL Gemini.

Not part of the automated test-suite (it needs real credentials/network):

    python scripts/check_integrations.py              # both checks
    python scripts/check_integrations.py --categories # backend only
    python scripts/check_integrations.py --gemini     # gemini only

Reads the same `.env` as the service. Never prints secret values.
Exit code 0 = every selected check passed.
"""

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def category_coverage(categories: list[dict], engine) -> dict:
    """Compare backend categories with the pricing catalog categories.

    A backend category is "priced" when at least one catalog service
    matches it by name. Unmatched catalog categories mean customers can
    never get a price for those services.
    """
    from app.services.pricing.catalog import category_names_from_backend

    catalog_categories = {
        service.category_key: service
        for service in engine.catalog.services
    }

    matched_catalog: set[str] = set()
    rows = []

    for category in categories:
        names = category_names_from_backend(category)
        services = [
            service
            for service in engine.catalog.services
            if engine.service_in_category(service, names)
        ]
        keys = sorted({service.category_key for service in services})
        matched_catalog.update(keys)

        rows.append(
            {
                "id": str(category.get("id")),
                "names": names,
                "catalog_categories": keys,
                "services": len(services),
            }
        )

    return {
        "backend": rows,
        "unmatched_backend": [r for r in rows if r["services"] == 0],
        "unmatched_catalog": sorted(set(catalog_categories) - matched_catalog),
    }


async def check_categories() -> bool:
    import httpx

    from app.core.config import settings
    from app.services.categories_service import (
        CategoriesService,
        CategoriesUnavailableError,
    )
    from app.services.pricing.catalog import load_catalog
    from app.services.pricing.engine import PricingEngine

    key = settings.BACKEND_API_KEY or settings.AI_SERVICE_API_KEY
    url = settings.BACKEND_BASE_URL.rstrip("/") + settings.CATEGORIES_PATH

    print(f"[categories] GET {url}")
    print(
        "[categories] credential:",
        "BACKEND_API_KEY" if settings.BACKEND_API_KEY
        else "AI_SERVICE_API_KEY (fallback - set BACKEND_API_KEY)",
    )

    async with httpx.AsyncClient() as client:
        service = CategoriesService(
            client,
            url=url,
            api_key=key,
            timeout=settings.BACKEND_TIMEOUT_SECONDS,
            retries=0,
        )

        try:
            categories = await service.get()
        except CategoriesUnavailableError as exc:
            print(f"[categories] FAIL: {exc}")
            return False

    engine = PricingEngine(load_catalog(settings.PRICING_CATALOG_PATH))
    report = category_coverage(categories, engine)

    print(f"[categories] OK: {len(categories)} valid categories")
    for row in report["backend"]:
        print(
            f"  id={row['id']} names={row['names']} -> "
            f"{row['services']} priced services {row['catalog_categories']}"
        )

    ok = True

    if report["unmatched_backend"]:
        ok = False
        print("[categories] WARN: backend categories with NO pricing match:")
        for row in report["unmatched_backend"]:
            print(f"  - {row['id']} {row['names']}")

    if report["unmatched_catalog"]:
        ok = False
        print(
            "[categories] WARN: catalog categories missing from backend "
            f"(names do not match): {report['unmatched_catalog']}"
        )

    return ok


async def check_gemini() -> bool:
    from app.core.config import settings
    from app.llm.base import LLMError
    from app.llm.gemini import GeminiProvider
    from app.services.extraction import parse_extraction

    print(f"[gemini] model={settings.GEMINI_MODEL}")

    provider = GeminiProvider(
        api_key=settings.GEMINI_API_KEY,
        model=settings.GEMINI_MODEL,
        timeout=settings.LLM_TIMEOUT_SECONDS,
        max_retries=0,
    )

    system = (
        "Return ONLY a JSON object with keys: reply (string), intent "
        "(one of provide_info, greeting, unclear)."
    )

    try:
        raw = await provider.generate_json(system=system, user="مرحبا")
        parse_extraction(raw)
    except (LLMError, ValueError) as exc:
        print(f"[gemini] FAIL: {type(exc).__name__}: {exc}")
        return False

    print("[gemini] OK: model answered with a parsable extraction")
    return True


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--categories", action="store_true")
    parser.add_argument("--gemini", action="store_true")
    args = parser.parse_args()

    run_all = not (args.categories or args.gemini)
    results = []

    if args.categories or run_all:
        results.append(await check_categories())

    if args.gemini or run_all:
        results.append(await check_gemini())

    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
