
"""Dependency container: built once at startup, closed at shutdown."""

import logging
from dataclasses import dataclass

import httpx

from app.core.config import Settings
from app.llm.base import LLMProvider, LLMRouter
from app.llm.gemini import GeminiProvider
from app.services.categories_service import CategoriesService
from app.services.chat_service import ChatService
from app.services.conversation_store import InMemoryConversationStore
from app.services.sqlite_store import SQLiteConversationStore
from app.services.pricing.catalog import load_catalog
from app.services.pricing.engine import PricingEngine
from app.services.rate_limiter import SlidingWindowRateLimiter

logger = logging.getLogger(__name__)


@dataclass
class Container:
    chat_service: ChatService
    categories: CategoriesService
    llm: LLMProvider
    http_client: httpx.AsyncClient | None = None
    pricing: PricingEngine | None = None
    store: object | None = None

    async def aclose(self) -> None:
        if self.http_client is not None:
            await self.http_client.aclose()

        close = getattr(self.store, "close", None)
        if callable(close):
            close()


def build_container(settings: Settings) -> Container:
    http_client = httpx.AsyncClient(
        timeout=settings.BACKEND_TIMEOUT_SECONDS,
        limits=httpx.Limits(
            max_connections=50,
            max_keepalive_connections=20,
        ),
    )

    # Gemini is the only configured LLM provider.
    llm = LLMRouter(
        [
            GeminiProvider(
                api_key=settings.GEMINI_API_KEY,
                model=settings.GEMINI_MODEL,
                timeout=settings.LLM_TIMEOUT_SECONDS,
                max_retries=settings.LLM_MAX_RETRIES,
                temperature=settings.GEMINI_TEMPERATURE,
                thinking_level=settings.GEMINI_THINKING_LEVEL,
            )
        ]
    )

    if settings.BACKEND_API_KEY:
        backend_key = settings.BACKEND_API_KEY
    else:
        # Backward-compatible fallback. This means ONE secret protects two
        # directions (Backend->Python and Python->Backend).
        logger.warning(
            "BACKEND_API_KEY is not set: falling back to "
            "AI_SERVICE_API_KEY for the Categories API. "
            "Configure a dedicated BACKEND_API_KEY."
        )
        backend_key = settings.AI_SERVICE_API_KEY

    categories = CategoriesService(
        http_client,
        url=settings.BACKEND_BASE_URL.rstrip("/") + settings.CATEGORIES_PATH,
        api_key=backend_key,
        ttl_seconds=settings.CATEGORIES_TTL_SECONDS,
        stale_max_seconds=settings.CATEGORIES_STALE_MAX_SECONDS,
        timeout=settings.BACKEND_TIMEOUT_SECONDS,
    )

    # Load the catalog once. Chat and manual pricing share this engine.
    pricing = PricingEngine(
        load_catalog(settings.PRICING_CATALOG_PATH),
        stale_after_days=settings.PRICING_STALE_AFTER_DAYS,
    )

    if settings.CONVERSATION_STORE == "sqlite":
        store = SQLiteConversationStore(
            settings.CONVERSATION_DB_PATH,
            retention_days=settings.CONVERSATION_RETENTION_DAYS,
        )
    else:
        logger.warning(
            "CONVERSATION_STORE=memory: conversations are lost on restart."
        )
        store = InMemoryConversationStore(
            ttl_seconds=settings.CONVERSATION_TTL_SECONDS,
            max_conversations=settings.MAX_CONVERSATIONS,
        )

    chat_service = ChatService(
        llm=llm,
        categories=categories,
        pricing=pricing,
        store=store,
        rate_limiter=SlidingWindowRateLimiter(
            settings.RATE_LIMIT_MESSAGES,
            settings.RATE_LIMIT_WINDOW_SECONDS,
        ),
        settings=settings,
    )

    return Container(
        chat_service=chat_service,
        categories=categories,
        llm=llm,
        http_client=http_client,
        pricing=pricing,
        store=store,
    )
