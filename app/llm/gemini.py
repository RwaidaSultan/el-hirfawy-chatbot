"""Gemini provider (google-genai, native async client)."""

import asyncio
import logging

from google import genai
from google.genai import errors, types

from app.core.logging import log_ctx
from app.llm.base import LLMUnavailableError

logger = logging.getLogger(__name__)

TRANSIENT_CODES = {408, 429, 500, 502, 503, 504}


class GeminiProvider:
    name = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout: float = 25.0,
        max_retries: int = 1,
        temperature: float | None = None,
        thinking_level: str | None = None,
    ):
        """
        temperature: None (default) = NOT sent. Gemini 3.x models (including
            gemini-3.5-flash-lite) require sampling parameters to be omitted.
        thinking_level: None = model default. One of minimal|low|medium|high.
        """
        self._client = genai.Client(api_key=api_key)
        self._model = model
        self._timeout = timeout
        self._max_retries = max_retries
        self._temperature = temperature
        self._thinking_level = thinking_level

    def _config(self, system: str) -> types.GenerateContentConfig:
        kwargs: dict = {
            "system_instruction": system,
            "response_mime_type": "application/json",
        }

        if self._temperature is not None:
            kwargs["temperature"] = self._temperature

        if self._thinking_level:
            kwargs["thinking_config"] = types.ThinkingConfig(
                thinking_level=self._thinking_level.upper()
            )

        return types.GenerateContentConfig(**kwargs)

    async def generate_json(self, *, system: str, user: str) -> str:
        attempt = 0
        while True:
            try:
                response = await asyncio.wait_for(
                    self._client.aio.models.generate_content(
                        model=self._model,
                        contents=user,
                        config=self._config(system),
                    ),
                    timeout=self._timeout,
                )
                text = response.text
                if not text or not text.strip():
                    raise LLMUnavailableError("gemini returned an empty response")
                return text

            except LLMUnavailableError:
                raise
            except asyncio.TimeoutError:
                transient, reason = True, "timeout"
            except errors.APIError as exc:
                code = getattr(exc, "code", None)
                transient, reason = code in TRANSIENT_CODES, f"api_error_{code}"

                # Make the real cause visible in the server log (wrong model
                # name, invalid key, quota, unsupported parameter...).
                log_ctx(
                    logger,
                    logging.ERROR if not transient else logging.WARNING,
                    "gemini api error",
                    code=code,
                    model=self._model,
                    detail=str(getattr(exc, "message", exc))[:300],
                )
            except Exception as exc:  # network errors, SDK errors...
                # One concise line (full traceback only at DEBUG): a network
                # outage must not flood the log with page-long stack traces.
                log_ctx(
                    logger,
                    logging.ERROR,
                    "unexpected gemini error",
                    error_type=type(exc).__name__,
                    detail=str(exc)[:200],
                    model=self._model,
                )
                logger.debug("gemini error traceback", exc_info=True)
                transient, reason = False, "unexpected_error"

            if transient and attempt < self._max_retries:
                attempt += 1
                log_ctx(logger, logging.WARNING, "gemini transient failure, retrying",
                        reason=reason, attempt=attempt)
                await asyncio.sleep(0.5 * attempt)
                continue

            raise LLMUnavailableError(f"gemini failed: {reason}")
