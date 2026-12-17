"""A tiny STAND-IN for the Main Backend's Categories API (local testing only).

Lets you run the whole chatbot on your laptop with the REAL Gemini before the
real Main Backend is reachable:

    # terminal 1
    python scripts/dev_fake_backend.py                 # http://127.0.0.1:9000
    # .env  ->  BACKEND_BASE_URL=http://127.0.0.1:9000
    # terminal 2
    uvicorn app.main:app --reload --port 8000
    # terminal 3
    python scripts/chat_cli.py

It returns the 10 categories of the pricing catalog. The header it expects is
the same one the service sends (x-api-key = BACKEND_API_KEY, falling back to
AI_SERVICE_API_KEY). NEVER use this in production: the real category IDs
come from the real Main Backend.
"""

import sys
from pathlib import Path

import uvicorn
from dotenv import dotenv_values
from fastapi import FastAPI, Header, HTTPException

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

env = dotenv_values(ROOT / ".env")
KEY = env.get("BACKEND_API_KEY") or env.get("AI_SERVICE_API_KEY")

app = FastAPI(title="DEV fake backend (categories only)")


def _categories() -> list[dict]:
    from app.core.config import settings
    from app.services.pricing.catalog import load_catalog

    catalog = load_catalog(settings.PRICING_CATALOG_PATH)
    seen: dict[str, str] = {}
    for service in catalog.services:
        seen.setdefault(service.category_key, service.category_ar)

    return [
        {"id": f"dev-{key.lower().replace(' ', '-')}", "name": key, "nameAr": ar}
        for key, ar in seen.items()
    ]


@app.get("/internal/ai/categories")
def categories(x_api_key: str | None = Header(default=None)):
    if not KEY:
        raise HTTPException(500, "set AI_SERVICE_API_KEY in .env")
    if x_api_key != KEY:
        raise HTTPException(401, "invalid x-api-key")
    return {"success": True, "data": _categories()}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=9000)
