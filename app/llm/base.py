"""LLM provider abstraction. The chatbot depends only on this interface."""

import logging
from typing import Protocol

from app.core.logging import log_ctx

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """Base class for LLM failures."""


class LLMUnavailableError(LLMError):
    """Provider unreachable / rate limited / timed out / returned nothing."""


class LLMInvalidResponseError(LLMError):
    """Provider answered, but not with a valid extraction JSON."""


class LLMProvider(Protocol):
    name: str

    async def generate_json(self, *, system: str, user: str) -> str:
        """Return the raw JSON text produced by the model."""
        ...


class LLMRouter:
    """Tries providers in order; falls through only on availability errors."""

    name = "router"

    def __init__(self, providers: list[LLMProvider]):
        if not providers:
            raise ValueError("at least one LLM provider is required")
        self._providers = providers

    async def generate_json(self, *, system: str, user: str) -> str:
        last_error: Exception | None = None
        for provider in self._providers:
            try:
                return await provider.generate_json(system=system, user=user)
            except LLMUnavailableError as exc:
                last_error = exc
                log_ctx(logger, logging.WARNING, "llm provider failed", provider=provider.name)
        raise LLMUnavailableError("all LLM providers failed") from last_error
