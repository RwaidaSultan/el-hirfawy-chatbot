"""GeminiProvider against a FAKE google-genai client (no network, no real key).

These prove error handling only. They do NOT prove the real Gemini API,
the configured model name, or Egyptian-Arabic extraction quality.
"""

import asyncio
from types import SimpleNamespace

import pytest
from google.genai import errors

from app.llm import gemini as gemini_module
from app.llm.base import LLMUnavailableError

pytestmark = pytest.mark.anyio


class FakeModels:
    def __init__(self, behaviours):
        self.behaviours = list(behaviours)
        self.calls = 0
        self.last_kwargs = None

    async def generate_content(self, **kwargs):
        self.calls += 1
        self.last_kwargs = kwargs
        behaviour = self.behaviours.pop(0)

        if callable(behaviour):
            return await behaviour()
        if isinstance(behaviour, Exception):
            raise behaviour
        return SimpleNamespace(text=behaviour)


@pytest.fixture
def make_provider(monkeypatch):
    def _make(behaviours, *, timeout=5.0, max_retries=1):
        models = FakeModels(behaviours)
        fake_client = SimpleNamespace(aio=SimpleNamespace(models=models))

        monkeypatch.setattr(
            gemini_module.genai, "Client", lambda api_key: fake_client
        )

        async def no_sleep(_):
            return None

        monkeypatch.setattr(gemini_module.asyncio, "sleep", no_sleep)

        provider = gemini_module.GeminiProvider(
            api_key="k" * 20,
            model="test-model",
            timeout=timeout,
            max_retries=max_retries,
        )
        return provider, models

    return _make


async def test_success_returns_text_and_requests_json(make_provider):
    provider, models = make_provider(['{"intent": "greeting"}'])

    assert await provider.generate_json(system="s", user="u") == '{"intent": "greeting"}'
    assert models.calls == 1
    assert models.last_kwargs["model"] == "test-model"
    assert models.last_kwargs["contents"] == "u"
    assert models.last_kwargs["config"].response_mime_type == "application/json"


@pytest.mark.parametrize("text", [None, "", "   \n"])
async def test_empty_response_is_unavailable(make_provider, text):
    provider, models = make_provider([text])

    with pytest.raises(LLMUnavailableError):
        await provider.generate_json(system="s", user="u")

    assert models.calls == 1  # empty answers are not retried


async def test_transient_error_is_retried_then_succeeds(make_provider):
    overloaded = errors.ServerError(503, {"error": {"message": "busy"}})
    provider, models = make_provider([overloaded, '{"ok": true}'])

    assert await provider.generate_json(system="s", user="u") == '{"ok": true}'
    assert models.calls == 2


async def test_transient_error_gives_up_after_max_retries(make_provider):
    err = errors.ServerError(503, {"error": {"message": "busy"}})
    provider, models = make_provider([err, err, err], max_retries=1)

    with pytest.raises(LLMUnavailableError, match="api_error_503"):
        await provider.generate_json(system="s", user="u")

    assert models.calls == 2


async def test_rate_limit_is_treated_as_transient(make_provider):
    err = errors.ClientError(429, {"error": {"message": "quota"}})
    provider, models = make_provider([err, '{"ok": 1}'])

    assert await provider.generate_json(system="s", user="u") == '{"ok": 1}'
    assert models.calls == 2


async def test_permanent_client_error_is_not_retried(make_provider):
    err = errors.ClientError(400, {"error": {"message": "bad request"}})
    provider, models = make_provider([err, '{"never": "used"}'])

    with pytest.raises(LLMUnavailableError, match="api_error_400"):
        await provider.generate_json(system="s", user="u")

    assert models.calls == 1


async def test_invalid_api_key_is_not_retried(make_provider):
    err = errors.ClientError(403, {"error": {"message": "key invalid"}})
    provider, models = make_provider([err])

    with pytest.raises(LLMUnavailableError):
        await provider.generate_json(system="s", user="u")

    assert models.calls == 1


async def test_timeout_is_unavailable(make_provider):
    async def slow():
        # Never completes; asyncio.sleep is patched out in this module.
        await asyncio.Event().wait()
        return SimpleNamespace(text="{}")

    provider, models = make_provider([slow], timeout=0.05, max_retries=0)

    with pytest.raises(LLMUnavailableError, match="timeout"):
        await provider.generate_json(system="s", user="u")


async def test_unexpected_sdk_exception_is_unavailable_not_crash(make_provider):
    provider, models = make_provider([RuntimeError("boom")])

    with pytest.raises(LLMUnavailableError, match="unexpected_error"):
        await provider.generate_json(system="s", user="u")

    assert models.calls == 1


async def test_error_message_never_contains_the_api_key(make_provider):
    err = errors.ClientError(401, {"error": {"message": "key k" * 5}})
    provider, _ = make_provider([err])

    with pytest.raises(LLMUnavailableError) as exc:
        await provider.generate_json(system="s", user="u")

    assert "k" * 20 not in str(exc.value)


# ---------------------------------------------------- request parameters


async def test_no_sampling_parameters_are_sent_by_default(make_provider):
    """Gemini 3.x (e.g. 3.5 Flash-Lite) rejects temperature/top_p/top_k."""
    provider, models = make_provider(["{}"])

    await provider.generate_json(system="s", user="u")

    config = models.last_kwargs["config"]
    assert config.temperature is None
    assert config.top_p is None and config.top_k is None
    assert config.thinking_config is None
    assert config.system_instruction == "s"


async def test_temperature_and_thinking_level_are_opt_in(
    make_provider, monkeypatch
):
    provider, models = make_provider(["{}"])
    provider._temperature = 0.3
    provider._thinking_level = "low"

    await provider.generate_json(system="s", user="u")

    config = models.last_kwargs["config"]
    assert config.temperature == 0.3
    assert config.thinking_config.thinking_level.value == "LOW"


async def test_api_error_cause_is_logged(make_provider, caplog):
    import logging

    err = errors.ClientError(
        404, {"error": {"message": "models/typo is not found"}}
    )
    provider, _ = make_provider([err])

    with caplog.at_level(logging.ERROR, logger="app.llm.gemini"):
        with pytest.raises(LLMUnavailableError):
            await provider.generate_json(system="s", user="u")

    assert any("gemini api error" in r.getMessage() for r in caplog.records)
