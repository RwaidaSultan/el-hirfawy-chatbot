"""Credential separation, container wiring, docs exposure, log redaction."""

import json
import logging

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.core.container import Container, build_container
from app.core.logging import JsonFormatter
from app.main import create_app
from tests.conftest import API_HEADERS, FakeCategories, FakeLLM

pytestmark = pytest.mark.anyio

GOOD = dict(
    GEMINI_API_KEY="gemini-secret-aaaaaaaa",
    AI_SERVICE_API_KEY="service-secret-bbbbbbbb",
    BACKEND_CALLBACK_API_KEY="callback-secret-cccccccc",
)


def make_settings(**overrides) -> Settings:
    return Settings(_env_file=None, **{**GOOD, **overrides})


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    """Containers must never write a database inside the project tree."""
    monkeypatch.setenv("CONVERSATION_DB_PATH", str(tmp_path / "conv.db"))


# ------------------------------------------------------------ settings


def test_valid_settings_defaults():
    s = make_settings()

    assert s.BACKEND_API_KEY is None
    assert s.ENABLE_API_DOCS is False
    assert s.PRICING_STALE_AFTER_DAYS == 90
    assert s.MIN_DESCRIPTION_CHARS == 8
    assert s.MAX_DESCRIPTION_CLARIFICATIONS == 2


def test_service_and_callback_keys_must_differ():
    with pytest.raises(ValidationError, match="must be different"):
        make_settings(AI_SERVICE_API_KEY="same-key-value-0000",
                      BACKEND_CALLBACK_API_KEY="same-key-value-0000")


@pytest.mark.parametrize(
    "field", ["AI_SERVICE_API_KEY", "BACKEND_CALLBACK_API_KEY"]
)
def test_gemini_key_must_differ_from_service_keys(field):
    with pytest.raises(ValidationError, match="GEMINI_API_KEY must differ"):
        make_settings(**{field: GOOD["GEMINI_API_KEY"]})


def test_backend_api_key_must_not_equal_callback_key():
    with pytest.raises(ValidationError, match="BACKEND_API_KEY must differ"):
        make_settings(BACKEND_API_KEY=GOOD["BACKEND_CALLBACK_API_KEY"])


def test_blank_backend_api_key_means_unset():
    assert make_settings(BACKEND_API_KEY="   ").BACKEND_API_KEY is None
    assert make_settings(BACKEND_API_KEY="dedicated-key-1").BACKEND_API_KEY == "dedicated-key-1"


@pytest.mark.parametrize(
    "field", ["GEMINI_API_KEY", "AI_SERVICE_API_KEY", "BACKEND_CALLBACK_API_KEY"]
)
def test_required_secrets_cannot_be_blank(field):
    with pytest.raises(ValidationError):
        make_settings(**{field: "   "})


@pytest.mark.parametrize(
    "missing",
    ["GEMINI_API_KEY", "AI_SERVICE_API_KEY", "BACKEND_CALLBACK_API_KEY"],
)
def test_missing_required_secret_fails_startup(monkeypatch, missing):
    # conftest exports all three as environment variables; remove one.
    monkeypatch.delenv(missing)

    kwargs = {k: v for k, v in GOOD.items() if k != missing}

    with pytest.raises(ValidationError):
        Settings(_env_file=None, **kwargs)


# ------------------------------------------------------------ container


async def test_container_uses_dedicated_backend_key():
    s = make_settings(BACKEND_API_KEY="dedicated-backend-key")
    container = build_container(s)

    try:
        assert container.categories._api_key == "dedicated-backend-key"
        assert container.categories._api_key != s.AI_SERVICE_API_KEY
    finally:
        await container.aclose()


async def test_container_falls_back_with_warning_when_key_missing(caplog):
    s = make_settings()

    with caplog.at_level(logging.WARNING, logger="app.core.container"):
        container = build_container(s)

    try:
        assert container.categories._api_key == s.AI_SERVICE_API_KEY
        assert any(
            "BACKEND_API_KEY is not set" in r.getMessage()
            for r in caplog.records
        )
    finally:
        await container.aclose()


async def test_container_wires_stale_limit_and_active_catalog():
    s = make_settings(PRICING_STALE_AFTER_DAYS=30)
    container = build_container(s)

    try:
        assert container.pricing.stale_after_days == 30
        assert container.pricing.catalog.version == "2.0.0"
        assert container.pricing.catalog.currency == "EGP"
        assert len(container.pricing.catalog.services) == 100
    finally:
        await container.aclose()


def test_default_catalog_path_is_the_active_egp_dataset():
    assert settings.PRICING_CATALOG_PATH.endswith("pricing_catalog_500_egp.json")


# --------------------------------------------------------- docs exposure


def _client():
    container = Container(
        chat_service=None, categories=FakeCategories(), llm=FakeLLM([])
    )
    return TestClient(create_app(container))


def test_openapi_docs_are_hidden_by_default():
    with _client() as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == 404

        # Health stays public for load balancers.
        assert client.get("/health").status_code == 200


def test_openapi_docs_can_be_enabled_for_development(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_API_DOCS", True)

    with _client() as client:
        assert client.get("/openapi.json").status_code == 200
        assert client.get("/docs").status_code == 200


def test_health_ready_exposes_no_secrets():
    with _client() as client:
        text = client.get("/health/ready").text + client.get("/health").text

    for secret in GOOD.values():
        assert secret not in text
    assert settings.AI_SERVICE_API_KEY not in text


# ------------------------------------------------- authentication directions


def test_each_direction_uses_its_own_header(make_service, make_client):
    client = make_client(make_service(FakeLLM([])))

    body = {"status": "CANCELLED", "userId": "u"}

    # Normal service key cannot do privileged callbacks...
    assert client.post(
        "/conversations/x/status", json=body, headers=API_HEADERS
    ).status_code == 401

    # ...and the callback key cannot call normal endpoints.
    assert client.post(
        "/chat",
        json={"message": "hi", "userId": "u"},
        headers={"x-backend-callback-key": settings.BACKEND_CALLBACK_API_KEY},
    ).status_code == 401


def test_empty_and_whitespace_keys_are_rejected(make_service, make_client):
    client = make_client(make_service(FakeLLM([])))
    body = {"message": "hi", "userId": "u"}

    for value in ("", " ", "Bearer x"):
        assert client.post(
            "/chat", json=body, headers={"x-api-key": value}
        ).status_code == 401


# --------------------------------------------------------------- logging


def test_log_formatter_redacts_all_configured_secrets():
    secrets = [
        "gemini-secret-aaaaaaaa",
        "service-secret-bbbbbbbb",
        "callback-secret-cccccccc",
        "dedicated-backend-key",
    ]
    fmt = JsonFormatter(secrets)

    for secret in secrets:
        record = logging.LogRecord(
            "t", logging.ERROR, __file__, 1,
            f"failed calling backend with {secret}", None, None,
        )
        line = fmt.format(record)

        assert secret not in line
        assert "***" in line
        json.loads(line)  # still valid JSON


def test_main_registers_backend_api_key_for_redaction(monkeypatch):
    captured = {}

    def fake_setup(level, secrets=None):
        captured["secrets"] = secrets

    import app.main as main_module

    monkeypatch.setattr(main_module, "setup_logging", fake_setup)
    monkeypatch.setattr(settings, "BACKEND_API_KEY", "dedicated-backend-key")

    with _client():
        pass

    assert "dedicated-backend-key" in captured["secrets"]
    assert settings.GEMINI_API_KEY in captured["secrets"]


# ------------------------------------------------- conversation store wiring


def test_default_store_is_persistent_sqlite():
    s = make_settings()

    assert s.CONVERSATION_STORE == "sqlite"
    assert s.CONVERSATION_RETENTION_DAYS == 365
    assert s.MAX_HISTORY_MESSAGES == 200


async def test_container_builds_sqlite_store_and_closes_it(tmp_path):
    from app.services.sqlite_store import SQLiteConversationStore

    path = tmp_path / "x" / "c.db"
    container = build_container(make_settings(CONVERSATION_DB_PATH=str(path)))

    assert isinstance(container.store, SQLiteConversationStore)
    assert path.exists()

    await container.aclose()

    import sqlite3

    with pytest.raises(sqlite3.ProgrammingError):
        container.store._conn.execute("SELECT 1")


async def test_container_memory_store_warns(caplog):
    from app.services.conversation_store import InMemoryConversationStore

    with caplog.at_level(logging.WARNING, logger="app.core.container"):
        container = build_container(make_settings(CONVERSATION_STORE="memory"))

    try:
        assert isinstance(container.store, InMemoryConversationStore)
        assert any("lost on restart" in r.getMessage() for r in caplog.records)
    finally:
        await container.aclose()


def test_invalid_store_name_is_rejected():
    with pytest.raises(ValidationError):
        make_settings(CONVERSATION_STORE="redis")


def test_gemini_defaults_are_valid_for_gemini_3():
    s = make_settings()

    assert s.GEMINI_MODEL == "gemini-3.5-flash-lite"
    assert s.GEMINI_TEMPERATURE is None
    assert s.GEMINI_THINKING_LEVEL is None

    assert make_settings(GEMINI_THINKING_LEVEL="medium").GEMINI_THINKING_LEVEL == "medium"
    with pytest.raises(ValidationError):
        make_settings(GEMINI_THINKING_LEVEL="extreme")
    with pytest.raises(ValidationError):
        make_settings(GEMINI_TEMPERATURE=5)


async def test_container_passes_gemini_options_to_provider():
    container = build_container(
        make_settings(GEMINI_THINKING_LEVEL="low", GEMINI_MODEL="gemini-3.8-flash")
    )

    try:
        provider = container.llm._providers[0]
        assert provider._model == "gemini-3.8-flash"
        assert provider._thinking_level == "low"
        assert provider._temperature is None
    finally:
        await container.aclose()
