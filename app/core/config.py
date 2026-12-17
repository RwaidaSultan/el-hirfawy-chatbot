
"""Application settings (loaded from environment variables / .env)."""

from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


APP_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = APP_DIR.parent


class Settings(BaseSettings):
    # ---- Secrets (required) -------------------------------------------

    GEMINI_API_KEY: str = Field(min_length=1)
    AI_SERVICE_API_KEY: str = Field(min_length=1)
    BACKEND_CALLBACK_API_KEY: str = Field(min_length=1)

    # Python -> Main Backend (Categories API).
    # Optional for backward compatibility: when unset, the container falls
    # back to AI_SERVICE_API_KEY and logs a warning. Set it to a DEDICATED
    # credential as soon as the Main Backend accepts one.
    BACKEND_API_KEY: str | None = None

    @field_validator(
        "GEMINI_API_KEY",
        "AI_SERVICE_API_KEY",
        "BACKEND_CALLBACK_API_KEY",
    )
    @classmethod
    def validate_secrets(cls, value: str) -> str:
        value = value.strip()

        if not value:
            raise ValueError("API keys must not be empty")

        return value

    @field_validator("BACKEND_API_KEY")
    @classmethod
    def validate_optional_backend_key(
        cls,
        value: str | None,
    ) -> str | None:
        if value is None:
            return None

        value = value.strip()
        return value or None

    @model_validator(mode="after")
    def validate_credentials_are_separate(self):
        """Each authentication direction must use its own credential.

        Re-using AI_SERVICE_API_KEY as the callback key would let any
        holder of the normal key perform privileged status callbacks.
        """
        if self.AI_SERVICE_API_KEY == self.BACKEND_CALLBACK_API_KEY:
            raise ValueError(
                "AI_SERVICE_API_KEY and BACKEND_CALLBACK_API_KEY "
                "must be different values"
            )

        if self.GEMINI_API_KEY in {
            self.AI_SERVICE_API_KEY,
            self.BACKEND_CALLBACK_API_KEY,
        }:
            raise ValueError(
                "GEMINI_API_KEY must differ from the service keys"
            )

        if (
            self.BACKEND_API_KEY
            and self.BACKEND_API_KEY == self.BACKEND_CALLBACK_API_KEY
        ):
            raise ValueError(
                "BACKEND_API_KEY must differ from BACKEND_CALLBACK_API_KEY"
            )

        return self

    # ---- LLM -----------------------------------------------------------

    # Verified against Google's model list (Dec 2026): gemini-3.5-flash-lite
    # is stable and cheap; gemini-3.8-flash is newer/stronger (better for
    # very messy dialect text, higher cost).
    GEMINI_MODEL: str = Field(default="gemini-3.5-flash-lite", min_length=1)

    # Gemini 3.x requires sampling parameters to be omitted: leave unset.
    GEMINI_TEMPERATURE: float | None = Field(default=None, ge=0, le=2)

    # minimal | low | medium | high. Unset = the model's default
    # (Flash-Lite defaults to "minimal"). Raise it if dialect understanding
    # is weak: scripts/evaluate_extraction.py measures the difference.
    GEMINI_THINKING_LEVEL: Literal["minimal", "low", "medium", "high"] | None = None

    LLM_TIMEOUT_SECONDS: float = Field(default=25.0, gt=0)
    LLM_MAX_RETRIES: int = Field(default=1, ge=0)

    # ---- Main backend (categories) ------------------------------------

    BACKEND_BASE_URL: str = Field(
        default="https://el-hirfawy-backend.vercel.app",
        min_length=1,
    )

    CATEGORIES_PATH: str = Field(
        default="/internal/ai/categories",
        min_length=1,
    )

    BACKEND_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0)

    CATEGORIES_TTL_SECONDS: int = Field(default=300, gt=0)
    CATEGORIES_STALE_MAX_SECONDS: int = Field(default=86400, gt=0)

    # ---- Conversations -------------------------------------------------

    # "sqlite" (default): persistent, survives restarts, single process.
    # "memory": volatile, for tests/local experiments only.
    CONVERSATION_STORE: Literal["sqlite", "memory"] = "sqlite"
    CONVERSATION_DB_PATH: str = str(PROJECT_ROOT / "data" / "conversations.db")

    # sqlite: delete conversations idle for this many days (0 = keep forever)
    CONVERSATION_RETENTION_DAYS: int = Field(default=365, ge=0)

    # memory store only
    CONVERSATION_TTL_SECONDS: int = Field(
        default=6 * 3600,
        gt=0,
    )

    MAX_CONVERSATIONS: int = Field(default=10000, gt=0)
    # Stored transcript cap per conversation (the LLM prompt only ever uses
    # the last 10 turns).
    MAX_HISTORY_MESSAGES: int = Field(default=200, gt=0)
    MAX_MESSAGE_CHARS: int = Field(default=1000, gt=0)

    # Python-owned description policy. Gemini may ask for more detail,
    # but it can never make a too-short description "ready", and it can
    # delay readiness for at most MAX_DESCRIPTION_CLARIFICATIONS rounds.
    MIN_DESCRIPTION_CHARS: int = Field(default=8, ge=1)
    MAX_DESCRIPTION_CLARIFICATIONS: int = Field(default=2, ge=0)

    RATE_LIMIT_MESSAGES: int = Field(default=20, gt=0)
    RATE_LIMIT_WINDOW_SECONDS: int = Field(default=60, gt=0)

    # ---- Pricing -------------------------------------------------------

    PRICING_CATALOG_PATH: str = str(
        APP_DIR
        / "data"
        / "source"
        / "data"
        / "pricing_catalog_500_egp.json"
    )

    # A dataset older than this (measured from the catalog's `last_updated`
    # or `created_date`) is flagged `stale=true`, its confidence is capped at
    # LOW and the assumption `pricing_dataset_stale` is added. Prices are
    # still returned: staleness warns, it does not hide the estimate.
    PRICING_STALE_AFTER_DAYS: int = Field(default=90, gt=0)

    # If True, a request is NOT ready until an estimate exists.
    REQUIRE_PRICE_FOR_READY: bool = False

    # ---- Logging / docs ------------------------------------------------

    LOG_LEVEL: str = "INFO"

    # Interactive OpenAPI pages (/docs, /redoc, /openapi.json) are
    # unauthenticated. Keep them off outside local development.
    ENABLE_API_DOCS: bool = False

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
