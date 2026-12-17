
"""Categories from the main backend: validated, cached, and resilient.

- Category IDs always come from the main backend.
- Fresh cache is used for CATEGORIES_TTL_SECONDS.
- Transient failures may use stale cache within CATEGORIES_STALE_MAX_SECONDS.
- Authentication, configuration, and invalid-data errors never use stale cache.
- Concurrent refreshes are deduplicated using a single-flight lock.
"""

import asyncio
import logging
import time
from copy import deepcopy

import httpx

from app.core.logging import log_ctx

logger = logging.getLogger(__name__)


class CategoriesUnavailableError(Exception):
    """Categories could not be loaded and no usable cache exists."""


class _FetchError(Exception):
    def __init__(self, message: str, retryable: bool):
        super().__init__(message)
        self.retryable = retryable


class CategoriesService:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        url: str,
        api_key: str,
        ttl_seconds: int = 300,
        stale_max_seconds: int = 86400,
        retries: int = 2,
        backoff_seconds: float = 0.4,
        timeout: float = 10.0,
        clock=time.monotonic,
    ):
        self._client = client
        self._url = url
        self._api_key = api_key
        self._ttl = max(0, ttl_seconds)
        self._stale_max = max(0, stale_max_seconds)
        self._retries = max(0, retries)
        self._backoff = max(0.0, backoff_seconds)
        self._timeout = max(0.1, timeout)
        self._clock = clock

        self._cache: list[dict] | None = None
        self._fetched_at: float = 0.0
        self._lock = asyncio.Lock()

    # ---------------------------------------------------------
    # Public methods
    # ---------------------------------------------------------

    async def get(self) -> list[dict]:
        if self._is_fresh():
            return deepcopy(self._cache)

        async with self._lock:
            # Another request may have refreshed the cache while
            # this request was waiting for the lock.
            if self._is_fresh():
                return deepcopy(self._cache)

            try:
                categories = await self._fetch_with_retry()

            except _FetchError as exc:
                # Stale cache is permitted only for transient failures.
                if (
                    exc.retryable
                    and self._cache is not None
                    and self._age() <= self._stale_max
                ):
                    log_ctx(
                        logger,
                        logging.WARNING,
                        "categories refresh failed; serving stale cache",
                        age_seconds=int(self._age()),
                        reason=str(exc),
                    )
                    return deepcopy(self._cache)

                log_ctx(
                    logger,
                    logging.ERROR,
                    "categories unavailable",
                    reason=str(exc),
                    retryable=exc.retryable,
                    has_cache=self._cache is not None,
                )
                raise CategoriesUnavailableError(str(exc)) from exc

            self._cache = deepcopy(categories)
            self._fetched_at = self._clock()

            log_ctx(
                logger,
                logging.INFO,
                "categories cache refreshed",
                count=len(self._cache),
            )

            return deepcopy(self._cache)

    def status(self) -> dict:
        return {
            "cached": self._cache is not None,
            "count": len(self._cache or []),
            "age_seconds": (
                int(self._age()) if self._cache is not None else None
            ),
            "fresh": self._is_fresh(),
        }

    # ---------------------------------------------------------
    # Cache helpers
    # ---------------------------------------------------------

    def _age(self) -> float:
        return max(0.0, self._clock() - self._fetched_at)

    def _is_fresh(self) -> bool:
        return (
            self._cache is not None
            and self._age() < self._ttl
        )

    # ---------------------------------------------------------
    # HTTP retry
    # ---------------------------------------------------------

    async def _fetch_with_retry(self) -> list[dict]:
        last_error: _FetchError | None = None

        for attempt in range(self._retries + 1):
            try:
                return await self._fetch_once()

            except _FetchError as exc:
                last_error = exc

                if not exc.retryable or attempt >= self._retries:
                    break

                delay = self._backoff * (attempt + 1)

                log_ctx(
                    logger,
                    logging.WARNING,
                    "retrying categories request",
                    attempt=attempt + 1,
                    max_retries=self._retries,
                    delay_seconds=delay,
                    reason=str(exc),
                )

                await asyncio.sleep(delay)

        assert last_error is not None
        raise last_error

    async def _fetch_once(self) -> list[dict]:
        try:
            response = await self._client.get(
                self._url,
                headers={"x-api-key": self._api_key},
                timeout=self._timeout,
            )

        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise _FetchError(
                f"network error: {type(exc).__name__}",
                retryable=True,
            ) from exc

        status = response.status_code

        if status in (401, 403):
            raise _FetchError(
                f"backend rejected API key ({status})",
                retryable=False,
            )

        if status == 429 or status >= 500:
            raise _FetchError(
                f"temporary backend error ({status})",
                retryable=True,
            )

        if status >= 400:
            raise _FetchError(
                f"backend returned client error ({status})",
                retryable=False,
            )

        try:
            body = response.json()

        except ValueError as exc:
            raise _FetchError(
                "backend returned invalid JSON",
                retryable=False,
            ) from exc

        return self._validate(body)

    # ---------------------------------------------------------
    # Payload validation
    # ---------------------------------------------------------

    @staticmethod
    def _validate(body) -> list[dict]:
        if not isinstance(body, dict) or body.get("success") is not True:
            raise _FetchError(
                "backend reported failure",
                retryable=False,
            )

        data = body.get("data")

        if not isinstance(data, list):
            raise _FetchError(
                "categories payload is not a list",
                retryable=False,
            )

        valid: list[dict] = []
        seen: set[str] = set()

        for item in data:
            if not isinstance(item, dict):
                log_ctx(
                    logger,
                    logging.WARNING,
                    "dropping malformed category",
                )
                continue

            category_id = item.get("id", item.get("_id"))

            if category_id in (None, ""):
                log_ctx(
                    logger,
                    logging.WARNING,
                    "dropping category without ID",
                )
                continue

            category_id = str(category_id).strip()

            if not category_id or category_id in seen:
                continue

            normalized_item = deepcopy(item)
            normalized_item["id"] = category_id

            seen.add(category_id)
            valid.append(normalized_item)

        if not valid:
            raise _FetchError(
                "no valid categories returned",
                retryable=False,
            )

        return valid
