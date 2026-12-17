
import httpx
import pytest

from app.services.categories_service import (
    CategoriesService,
    CategoriesUnavailableError,
)

pytestmark = pytest.mark.anyio

GOOD = {
    "success": True,
    "data": [
        {"id": 1, "name": "Plumbing"},
        {"id": "2", "name": "Painting"},
    ],
}


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def make(handler, clock=None, **kw):
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler)
    )

    return CategoriesService(
        client,
        url="http://backend/internal/ai/categories",
        api_key="k",
        backoff_seconds=0,
        clock=clock or Clock(),
        **kw,
    )


async def test_valid_response_is_cached_and_sends_api_key():
    seen = []

    def handler(req):
        seen.append(req.headers.get("x-api-key"))
        return httpx.Response(200, json=GOOD)

    svc = make(handler)

    assert len(await svc.get()) == 2
    await svc.get()

    assert seen == ["k"]


async def test_ttl_expiry_refetches():
    clock, calls = Clock(), []

    svc = make(
        lambda r: (
            calls.append(1),
            httpx.Response(200, json=GOOD),
        )[1],
        clock,
        ttl_seconds=300,
    )

    await svc.get()
    clock.t = 301
    await svc.get()

    assert len(calls) == 2


async def test_retries_transient_errors():
    attempts = []

    def handler(req):
        attempts.append(1)

        if len(attempts) < 2:
            return httpx.Response(503)

        return httpx.Response(200, json=GOOD)

    assert len(await make(handler).get()) == 2
    assert len(attempts) == 2


async def test_retries_timeouts():
    attempts = []

    def handler(req):
        attempts.append(1)

        if len(attempts) < 2:
            raise httpx.ConnectTimeout("t")

        return httpx.Response(200, json=GOOD)

    assert len(await make(handler).get()) == 2
    assert len(attempts) == 2


async def test_invalid_api_key_is_not_retried():
    attempts = []

    svc = make(
        lambda r: (
            attempts.append(1),
            httpx.Response(401),
        )[1]
    )

    with pytest.raises(CategoriesUnavailableError):
        await svc.get()

    assert len(attempts) == 1


async def test_stale_cache_served_when_backend_down():
    clock = Clock()
    state = {"down": False}

    def handler(req):
        if state["down"]:
            return httpx.Response(500)

        return httpx.Response(200, json=GOOD)

    svc = make(
        handler,
        clock,
        ttl_seconds=10,
        stale_max_seconds=1000,
    )

    await svc.get()

    state["down"] = True
    clock.t = 50

    # Three attempts: initial request + two retries.
    assert len(await svc.get()) == 2

    clock.t = 5000

    with pytest.raises(CategoriesUnavailableError):
        await svc.get()


async def test_no_cache_and_backend_down():
    with pytest.raises(CategoriesUnavailableError):
        await make(
            lambda r: httpx.Response(500)
        ).get()


@pytest.mark.parametrize(
    "body",
    [
        {"success": False},
        {"success": True, "data": "x"},
        {"success": True, "data": []},
        {"success": True, "data": [{"name": "no id"}]},
        ["not", "a", "dict"],
    ],
)
async def test_malformed_payloads_rejected(body):
    with pytest.raises(CategoriesUnavailableError):
        await make(
            lambda r: httpx.Response(200, json=body)
        ).get()


async def test_malformed_items_dropped_and_duplicates_removed():
    body = {
        "success": True,
        "data": [
            {"id": 1},
            {"name": "bad"},
            {"id": 1},
            "junk",
        ],
    }

    result = await make(
        lambda r: httpx.Response(200, json=body)
    ).get()

    # Category IDs are normalized to strings.
    assert result == [{"id": "1"}]


async def test_invalid_json_body():
    with pytest.raises(CategoriesUnavailableError):
        await make(
            lambda r: httpx.Response(200, text="<html>")
        ).get()
