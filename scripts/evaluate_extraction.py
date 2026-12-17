"""Measure how well the REAL Gemini understands Egyptian Arabic.

Runs real utterances through the SAME ChatService pipeline the API uses
(prompt -> Gemini -> validation) and compares the chosen category with the
expected one. Needs a real GEMINI_API_KEY in .env and internet. It does NOT
need the Main Backend (categories come from the pricing catalog).

    python scripts/evaluate_extraction.py                    # 40 messy + 30 dataset
    python scripts/evaluate_extraction.py --per-category 10  # more dataset rows
    python scripts/evaluate_extraction.py --messy-only
    python scripts/evaluate_extraction.py --report out.json

Interpreting results: category accuracy is the key number. Ambiguous rows
(marked in the `note` column) may legitimately end with a clarification
question instead of a category.
"""

import argparse
import asyncio
import csv
import json
import random
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DATASET_CSV = ROOT / "app/data/source/data/synthetic_arabic_utterances_2000.csv"
MESSY_CSV = ROOT / "app/data/eval/messy_arabic_utterances.csv"


class StaticCategories:
    """Categories derived from the pricing catalog (no Main Backend needed)."""

    def __init__(self, names: list[str]):
        self._items = [{"id": n, "name": n} for n in names]

    async def get(self):
        return self._items


def load_samples(per_category: int, messy: bool, dataset: bool, seed: int):
    samples = []

    if messy:
        with open(MESSY_CSV, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                samples.append(
                    {"text": r["text_ar"], "expected": r["category_id"],
                     "source": "messy", "note": r["note"]}
                )

    if dataset and per_category > 0:
        by_cat = defaultdict(list)
        with open(DATASET_CSV, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                by_cat[r["category_id"]].append(r["text_ar"])

        rng = random.Random(seed)
        for cat, texts in sorted(by_cat.items()):
            for text in rng.sample(texts, min(per_category, len(texts))):
                samples.append(
                    {"text": text, "expected": cat,
                     "source": "dataset", "note": ""}
                )

    return samples


async def evaluate(service, samples, delay: float = 0.3) -> list[dict]:
    results = []

    for i, sample in enumerate(samples):
        started = time.perf_counter()
        row = {**sample, "got": None, "service": None, "status": None,
               "error": None, "reply": None}

        try:
            outcome = await service.handle_message(
                message=sample["text"],
                conversation_id=f"eval-{i}",
                user_id="evaluator",
            )
            data = outcome.state.data
            row.update(
                got=data.category_id,
                service=data.service_name,
                status=outcome.state.status.value,
                reply=outcome.reply,
            )
        except Exception as exc:  # real-world errors are the point
            row["error"] = f"{type(exc).__name__}: {exc}"[:200]

        row["seconds"] = round(time.perf_counter() - started, 2)
        results.append(row)

        if delay:
            await asyncio.sleep(delay)

    return results


def summarize(results: list[dict]) -> dict:
    total = len(results)
    errors = [r for r in results if r["error"]]
    answered = [r for r in results if not r["error"]]
    correct = [r for r in answered if r["got"] == r["expected"]]
    no_category = [r for r in answered if r["got"] is None]
    wrong = [r for r in answered if r["got"] not in (None, r["expected"])]

    per = defaultdict(lambda: [0, 0])
    for r in answered:
        per[r["expected"]][1] += 1
        per[r["expected"]][0] += r["got"] == r["expected"]

    return {
        "total": total,
        "errors": len(errors),
        "correct": len(correct),
        "wrong_category": len(wrong),
        "no_category_asked_clarification": len(no_category),
        "accuracy_over_answered": round(len(correct) / len(answered), 3) if answered else None,
        "accuracy_over_all": round(len(correct) / total, 3) if total else None,
        "avg_seconds": round(sum(r["seconds"] for r in results) / total, 2) if total else None,
        "per_category": {k: f"{v[0]}/{v[1]}" for k, v in sorted(per.items())},
        "wrong_examples": [
            {"text": r["text"], "expected": r["expected"], "got": r["got"], "note": r["note"]}
            for r in wrong[:15]
        ],
        "error_examples": [
            {"text": r["text"], "error": r["error"]} for r in errors[:5]
        ],
    }


def build_real_service():
    from app.core.config import settings
    from app.llm.gemini import GeminiProvider
    from app.llm.base import LLMRouter
    from app.services.chat_service import ChatService
    from app.services.conversation_store import InMemoryConversationStore
    from app.services.pricing.catalog import load_catalog
    from app.services.pricing.engine import PricingEngine
    from app.services.rate_limiter import SlidingWindowRateLimiter

    catalog = load_catalog(settings.PRICING_CATALOG_PATH)
    names = sorted({s.category_key for s in catalog.services})

    llm = LLMRouter([
        GeminiProvider(
            api_key=settings.GEMINI_API_KEY,
            model=settings.GEMINI_MODEL,
            timeout=settings.LLM_TIMEOUT_SECONDS,
            max_retries=settings.LLM_MAX_RETRIES,
            temperature=settings.GEMINI_TEMPERATURE,
            thinking_level=settings.GEMINI_THINKING_LEVEL,
        )
    ])

    return ChatService(
        llm=llm,
        categories=StaticCategories(names),
        pricing=PricingEngine(catalog),
        store=InMemoryConversationStore(ttl_seconds=3600, max_conversations=10000),
        rate_limiter=SlidingWindowRateLimiter(10_000, 60),
        settings=settings,
    ), settings


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--per-category", type=int, default=3)
    parser.add_argument("--messy-only", action="store_true")
    parser.add_argument("--dataset-only", action="store_true")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--delay", type=float, default=0.3)
    parser.add_argument("--report")
    args = parser.parse_args()

    samples = load_samples(
        args.per_category,
        messy=not args.dataset_only,
        dataset=not args.messy_only,
        seed=args.seed,
    )

    service, settings = build_real_service()
    print(f"model={settings.GEMINI_MODEL} "
          f"thinking={settings.GEMINI_THINKING_LEVEL or 'default'} "
          f"samples={len(samples)}")

    results = await evaluate(service, samples, args.delay)
    summary = summarize(results)

    print(json.dumps(summary, ensure_ascii=False, indent=2))

    if args.report:
        Path(args.report).write_text(
            json.dumps({"summary": summary, "results": results},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"full report: {args.report}")

    return 1 if summary["errors"] == summary["total"] else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
