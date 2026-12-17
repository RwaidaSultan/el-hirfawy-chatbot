"""Shared fixtures. Everything external (Gemini, backend) is faked."""

import os

# Must be set BEFORE importing the app.
os.environ["GEMINI_API_KEY"] = "test-gemini-key-0000"
os.environ["AI_SERVICE_API_KEY"] = "test-service-key-0000"
os.environ["BACKEND_CALLBACK_API_KEY"] = "test-backend-callback-key-0000"

import json  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.container import Container  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.chat_service import ChatService  # noqa: E402
from app.services.conversation_store import InMemoryConversationStore  # noqa: E402
from app.services.pricing.catalog import (  # noqa: E402
    PricingCatalog,
    load_catalog,
)
from app.services.pricing.engine import PricingEngine  # noqa: E402
from app.services.rate_limiter import SlidingWindowRateLimiter  # noqa: E402


# Current pricing catalog (EGP-based).
REAL_CATALOG = (
    Path(__file__).resolve().parent.parent
    / "app"
    / "data"
    / "source"
    / "data"
    / "pricing_catalog_500_egp.json"
)

API_HEADERS = {
    "x-api-key": "test-service-key-0000",
}

CALLBACK_HEADERS = {
    "x-backend-callback-key": "test-backend-callback-key-0000",
}

# TEST-ONLY category IDs. Real IDs always come from the backend.
FAKE_CATEGORIES = [
    {"id": "cat-electrical", "name": "Electrical"},
    {"id": "cat-painting", "name": "Painting"},
    {"id": "cat-plumbing", "name": "Plumbing"},
    {"id": "cat-carpentry", "name": "Carpentry"},
    {"id": "cat-plastering", "name": "Plastering"},
    {"id": "cat-tiling", "name": "Tiling"},
    {"id": "cat-ac", "name": "AC Repair"},
    {"id": "cat-appliances", "name": "Appliances"},
    {"id": "cat-cleaning", "name": "Cleaning"},
    {"id": "cat-gardening", "name": "Gardening"},
]


@pytest.fixture(params=["asyncio"])
def anyio_backend(request):
    return request.param


# -------------------------------------------------------------------
# Fakes
# -------------------------------------------------------------------

class FakeLLM:
    """Scripted LLM. Either a queue of responses or a responder(system, user)."""

    name = "fake"

    def __init__(self, responses=None, responder=None):
        self.responses = list(responses or [])
        self.responder = responder
        self.calls: list[dict] = []

    async def generate_json(self, *, system: str, user: str) -> str:
        self.calls.append({"system": system, "user": user})

        if self.responder is not None:
            result = await self.responder(system, user)
        else:
            assert self.responses, "FakeLLM has no more scripted responses"
            result = self.responses.pop(0)

        if isinstance(result, Exception):
            raise result

        return (
            result
            if isinstance(result, str)
            else json.dumps(result, ensure_ascii=False)
        )


class FakeCategories:
    def __init__(self, categories=None, error: Exception | None = None):
        self.categories = (
            categories if categories is not None else FAKE_CATEGORIES
        )
        self.error = error
        self.calls = 0

    async def get(self):
        self.calls += 1

        if self.error:
            raise self.error

        return self.categories

    def status(self):
        return {
            "cached": True,
            "count": len(self.categories),
            "age_seconds": 0,
        }


# -------------------------------------------------------------------
# Extraction helpers
# -------------------------------------------------------------------

def ext(**kw) -> dict:
    """Build an LLM extraction payload with sane defaults."""

    base = {
        "reply": "تمام",
        "intent": "provide_info",
        "service_name": None,
        "category_id": None,
        "title": None,
        "address": None,
        "description": None,
        "description_sufficient": None,
        "pricing_service_key": None,
        "quantity": None,
        "complexity": None,
        "budget_min_egp": None,
        "budget_max_egp": None,
        "problem_options": [],
        "inferred_fields": [],
    }

    base.update(kw)
    return base


def ready_ext(**kw) -> dict:
    """A complete plumbing request in one message."""

    return ext(
        category_id="cat-plumbing",
        service_name="إصلاح تسريب حنفية",
        description="حنفية المطبخ بتسرب مياه",
        description_sufficient=True,
        address="العباسية",
        **kw,
    )


# -------------------------------------------------------------------
# Current pricing catalog fixtures
# -------------------------------------------------------------------

@pytest.fixture
def test_catalog() -> PricingCatalog:
    """Load the current EGP pricing catalog for tests."""
    return load_catalog(REAL_CATALOG)


@pytest.fixture
def empty_catalog() -> PricingCatalog:
    """
    Load the current catalog for ChatService tests.

    The historical fixture name is preserved to avoid changing
    all existing tests that depend on it.
    """
    return load_catalog(REAL_CATALOG)


# -------------------------------------------------------------------
# Service factory
# -------------------------------------------------------------------

def build_service(
    llm,
    catalog,
    *,
    categories=None,
    limit=1000,
    **setting_overrides,
) -> ChatService:
    return ChatService(
        llm=llm,
        categories=categories or FakeCategories(),
        pricing=PricingEngine(catalog),
        store=InMemoryConversationStore(),
        rate_limiter=SlidingWindowRateLimiter(limit, 60),
        settings=settings.model_copy(update=setting_overrides),
    )


@pytest.fixture
def make_service(empty_catalog):
    def _make(llm, catalog=None, **kw):
        return build_service(
            llm,
            catalog or empty_catalog,
            **kw,
        )

    return _make


# -------------------------------------------------------------------
# FastAPI test client
# -------------------------------------------------------------------

@pytest.fixture
def make_client():
    from fastapi.testclient import TestClient

    clients = []

    def _make(service: ChatService, categories=None):
        container = Container(
            chat_service=service,
            categories=categories or FakeCategories(),
            llm=service._llm,
        )

        client = TestClient(create_app(container))
        client.__enter__()
        clients.append(client)

        return client

    yield _make

    for client in clients:
        client.__exit__(None, None, None)