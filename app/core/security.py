"""Service-to-service authentication."""

import hmac

from fastapi import Header, HTTPException

from app.core.config import settings


def _verify_key(provided: str | None, expected: str) -> None:
    """Compare API keys safely using constant-time comparison."""

    if (
        not expected
        or not provided
        or not hmac.compare_digest(
            provided.encode("utf-8"),
            expected.encode("utf-8"),
        )
    ):
        raise HTTPException(
            status_code=401,
            detail={
                "code": "INVALID_API_KEY",
                "message": "Invalid API Key",
            },
        )


def verify_ai_api_key(
    x_api_key: str | None = Header(
        default=None,
        alias="x-api-key",
    ),
) -> None:
    """Authenticate requests to the AI service endpoints."""

    _verify_key(
        x_api_key,
        settings.AI_SERVICE_API_KEY,
    )


def verify_backend_callback_key(
    x_backend_callback_key: str | None = Header(
        default=None,
        alias="x-backend-callback-key",
    ),
) -> None:
    """Authenticate status callbacks from the main backend only."""

    _verify_key(
        x_backend_callback_key,
        settings.BACKEND_CALLBACK_API_KEY,
    )