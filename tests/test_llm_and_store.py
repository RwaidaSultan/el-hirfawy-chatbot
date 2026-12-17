
from datetime import timedelta

import pytest

from app.llm.base import LLMInvalidResponseError, LLMRouter, LLMUnavailableError
from app.models.conversation import ConversationState, utcnow
from app.services.conversation_store import InMemoryConversationStore
from app.services.extraction import parse_extraction, run_extraction
from app.services.rate_limiter import RateLimitExceeded, SlidingWindowRateLimiter
from tests.conftest import FakeLLM

pytestmark = pytest.mark.anyio


class Boom:
    name = "boom"

    async def generate_json(self, **kw):
        raise LLMUnavailableError("x")


async def test_router_falls_back_on_unavailable():
    router = LLMRouter([Boom(), FakeLLM(['{"reply":"ok"}'])])
    assert "ok" in await router.generate_json(system="s", user="u")


async def test_router_raises_when_all_fail():
    with pytest.raises(LLMUnavailableError):
        await LLMRouter([Boom(), Boom()]).generate_json(system="s", user="u")


def test_extraction_cleans_llm_noise():
    ex = parse_extraction(
        '{"reply":"null","address":" ","category_id":7,"quantity":"20",'
        '"intent":123,"description_sufficient":"true","problem_options":"x","junk":1}'
    )
    assert ex.reply is None and ex.address is None
    assert ex.category_id == "7" and ex.quantity == 20.0
    assert ex.intent == "unclear"
    assert ex.description_sufficient is True
    assert ex.problem_options == []


async def test_run_extraction_gives_up_after_one_retry():
    llm = FakeLLM(["bad", "bad"])
    with pytest.raises(LLMInvalidResponseError):
        await run_extraction(llm, system="s", user="u")
    assert len(llm.calls) == 2


async def test_store_returns_copies_and_expires():
    now = [utcnow()]
    store = InMemoryConversationStore(ttl_seconds=60, clock=lambda: now[0])
    await store.save(ConversationState(conversation_id="a"))

    got = await store.get("a")
    got.user_id = "mutated"

    assert (await store.get("a")).user_id is None

    now[0] += timedelta(seconds=61)
    assert await store.get("a") is None


async def test_store_evicts_oldest_over_capacity():
    store = InMemoryConversationStore(max_conversations=2)

    for cid in "abc":
        await store.save(ConversationState(conversation_id=cid))

    assert len(store) == 2
    assert await store.get("a") is None
    assert await store.get("c")


def test_rate_limiter_window_resets():
    t = [0.0]
    rl = SlidingWindowRateLimiter(2, 60, clock=lambda: t[0])

    rl.check("k")
    rl.check("k")

    with pytest.raises(RateLimitExceeded):
        rl.check("k")

    rl.check("other")
    t[0] = 61
    rl.check("k")
