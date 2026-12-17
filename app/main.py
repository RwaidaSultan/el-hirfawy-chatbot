from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.chat import router as chat_router
from app.api.health import router as health_router
from app.api.pricing import router as pricing_router
from app.core.config import settings
from app.core.container import Container, build_container
from app.core.logging import setup_logging


def create_app(container: Container | None = None) -> FastAPI:
    """App factory. Tests inject a container with fakes; production builds a real one."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        setup_logging(
            settings.LOG_LEVEL,
            secrets=[
                settings.GEMINI_API_KEY,
                settings.AI_SERVICE_API_KEY,
                settings.BACKEND_CALLBACK_API_KEY,
                settings.BACKEND_API_KEY or "",
            ],
        )

        owned = container is None
        app.state.container = container or build_container(settings)

        try:
            yield
        finally:
            if owned:
                await app.state.container.aclose()

    app = FastAPI(
        title="El Hirfawy Chatbot",
        version="2.4.0",
        description="AI Chatbot Service for El Hirfawy Platform",
        lifespan=lifespan,
        docs_url="/docs" if settings.ENABLE_API_DOCS else None,
        redoc_url="/redoc" if settings.ENABLE_API_DOCS else None,
        openapi_url="/openapi.json" if settings.ENABLE_API_DOCS else None,
    )

    app.include_router(health_router)
    app.include_router(chat_router)
    app.include_router(pricing_router)

    return app


app = create_app()