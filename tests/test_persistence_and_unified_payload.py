"""Persistent conversations (SQLite) and the unified Request Payload.

Mock-based (FakeLLM / FakeCategories). "Restart" = a brand-new store and
ChatService opened on the same database file.
"""

import sqlite3
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.container import Container
from app.main import create_app
from app.models.conversation import (
    ConversationState,
    RequestStatus,
    utcnow,
)
from app.services.chat_service import ChatService
from app.services.pricing.catalog import load_catalog
from app.services.pricing.engine import PricingEngine
from app.services.rate_limiter import SlidingWindowRateLimiter
from app.services.sqlite_store import SQLiteConversationStore
from tests.conftest import (
    API_HEADERS,
    CALLBACK_HEADERS,
    REAL_CATALOG,
    FakeCategories,
    FakeLLM,
    ext,
    ready_ext,
)

pytestmark = pytest.mark.anyio


def service_on(db_path, llm):
    """A fully new ChatService + store bound to an existing DB file."""
    return ChatService(
        llm=llm,
        categories=FakeCategories(),
        pricing=PricingEngine(load_catalog(REAL_CATALOG)),
        store=SQLiteConversationStore(db_path),
        rate_limiter=SlidingWindowRateLimiter(1000, 60),
        settings=settings,
    )


async def send(svc, text, conv="p1", user="u1"):
    return await svc.handle_message(
        message=text, conversation_id=conv, user_id=user
    )


# ------------------------------------------------------------- the store


async def test_roundtrip_and_overwrite(tmp_path):
    store = SQLiteConversationStore(tmp_path / "c.db")
    state = ConversationState(conversation_id="a", user_id="u1")
    state.data.service_name = "سباكة"

    await store.save(state)
    loaded = await store.get("a")

    assert loaded.user_id == "u1"
    assert loaded.data.service_name == "سباكة"
    assert loaded is not state

    state.status = RequestStatus.CANCELLED
    await store.save(state)

    assert (await store.get("a")).status == RequestStatus.CANCELLED
    assert len(store) == 1
    assert await store.get("missing") is None


async def test_data_survives_reopening_the_file(tmp_path):
    path = tmp_path / "c.db"
    first = SQLiteConversationStore(path)
    await first.save(ConversationState(conversation_id="a", user_id="u1"))
    first.close()

    second = SQLiteConversationStore(path)

    assert (await second.get("a")).conversation_id == "a"


async def test_creates_missing_parent_directory(tmp_path):
    store = SQLiteConversationStore(tmp_path / "nested" / "dir" / "c.db")
    await store.save(ConversationState(conversation_id="a"))

    assert (tmp_path / "nested" / "dir" / "c.db").exists()


async def test_list_for_user_is_scoped_and_newest_first(tmp_path):
    store = SQLiteConversationStore(tmp_path / "c.db")

    for cid, user in (("a", "u1"), ("b", "u2"), ("c", "u1")):
        await store.save(ConversationState(conversation_id=cid, user_id=user))

    mine = await store.list_for_user("u1")

    assert [m.conversation_id for m in mine] == ["c", "a"]
    assert await store.list_for_user("nobody") == []
    assert len(await store.list_for_user("u1", limit=1)) == 1


async def test_retention_purges_old_conversations(tmp_path):
    now = utcnow()
    clock = {"t": now}
    store = SQLiteConversationStore(
        tmp_path / "c.db", retention_days=30, clock=lambda: clock["t"]
    )

    await store.save(ConversationState(conversation_id="old", user_id="u"))
    clock["t"] = now + timedelta(days=31)
    await store.save(ConversationState(conversation_id="new", user_id="u"))

    assert await store.get("old") is None
    assert (await store.get("new")) is not None
    assert [m.conversation_id for m in await store.list_for_user("u")] == ["new"]


async def test_zero_retention_keeps_everything(tmp_path):
    now = utcnow()
    clock = {"t": now}
    store = SQLiteConversationStore(
        tmp_path / "c.db", retention_days=0, clock=lambda: clock["t"]
    )
    await store.save(ConversationState(conversation_id="a", user_id="u"))
    clock["t"] = now + timedelta(days=5000)

    assert await store.get("a") is not None


async def test_corrupt_row_is_ignored_not_fatal(tmp_path):
    path = tmp_path / "c.db"
    store = SQLiteConversationStore(path)
    await store.save(ConversationState(conversation_id="a", user_id="u"))

    raw = sqlite3.connect(path)
    raw.execute("UPDATE conversations SET state_json = '{broken'")
    raw.commit()
    raw.close()

    assert await store.get("a") is None
    assert await store.list_for_user("u") == []


async def test_same_conversation_shares_one_lock(tmp_path):
    store = SQLiteConversationStore(tmp_path / "c.db")

    async with store.lock("a") as _:
        pass

    lock1 = store.lock("a")
    assert store.lock("a") is lock1
    assert store.lock("b") is not lock1


# -------------------------------------------- restart / resume behaviour


async def test_conversation_resumes_after_restart_with_context(tmp_path):
    path = tmp_path / "c.db"

    first = service_on(
        path, FakeLLM([ext(category_id="cat-plumbing",
                           service_name="تسريب",
                           description="تسريب مياه تحت الحوض",
                           description_sufficient=True)])
    )
    out1 = await send(first, "عندي تسريب")
    assert "address" in out1.missing_fields

    # --- process restarts: new store, new service, same file ---
    second = service_on(path, FakeLLM([ext(address="المعادي")]))
    out2 = await send(second, "المعادي")

    assert out2.state.status == RequestStatus.READY_FOR_REVIEW
    assert out2.payload.service_name == "تسريب"      # earlier info kept
    assert out2.payload.address == "المعادي"
    assert len(out2.state.history) == 4                # full transcript kept


async def test_idempotency_survives_restart(tmp_path):
    path = tmp_path / "c.db"

    first = service_on(path, FakeLLM([ready_ext()]))
    out1 = await send(first, "x")
    assert (out1.emit_ready_event, out1.idempotency_key) == (True, "p1:v1")

    second = service_on(path, FakeLLM([ext(intent="unclear", reply=None)]))
    out2 = await send(second, "تمام")

    # Same payload, same key, and it is NOT announced a second time.
    assert (out2.emit_ready_event, out2.idempotency_key) == (False, "p1:v1")


async def test_ownership_survives_restart(tmp_path):
    path = tmp_path / "c.db"
    await send(service_on(path, FakeLLM([ready_ext()])), "x", user="u1")

    from app.services.chat_service import ConversationOwnershipError

    reopened = service_on(path, FakeLLM([ext()]))

    with pytest.raises(ConversationOwnershipError):
        await send(reopened, "hi", user="intruder")


async def test_callback_lifecycle_works_after_restart(tmp_path):
    path = tmp_path / "c.db"
    await send(service_on(path, FakeLLM([ready_ext()])), "x")

    reopened = service_on(path, FakeLLM([]))
    state = await reopened.update_status(
        "p1", "u1", RequestStatus.CONFIRMED, idempotency_key="p1:v1"
    )

    assert state.status == RequestStatus.CONFIRMED

    snap = await reopened.snapshot("p1", "u1")
    assert snap["payload"] is not None


async def test_long_transcript_is_stored_fully(tmp_path):
    svc = service_on(tmp_path / "c.db", FakeLLM([ext() for _ in range(40)]))

    for i in range(40):
        out = await send(svc, f"m{i}")

    assert len(out.state.history) == 80
    reopened = service_on(tmp_path / "c.db", FakeLLM([]))
    assert len((await reopened.get_state("p1", "u1")).history) == 80


# ------------------------------------------------------ list endpoint


def _client(svc):
    cats = FakeCategories()
    container = Container(chat_service=svc, categories=cats, llm=None,
                          pricing=svc._pricing)
    c = TestClient(create_app(container))
    c.__enter__()
    return c


def test_list_endpoint_is_scoped_authenticated_and_has_no_payload(tmp_path):
    svc = service_on(
        tmp_path / "c.db",
        FakeLLM([ready_ext(), ext(), ext()]),
    )
    client = _client(svc)

    try:
        for conv, user in (("c1", "u1"), ("c2", "u1"), ("c3", "u2")):
            r = client.post(
                "/chat",
                json={"message": "hi there", "conversationId": conv,
                      "userId": user},
                headers=API_HEADERS,
            )
            assert r.status_code == 200

        assert client.get("/conversations", params={"userId": "u1"}).status_code == 401
        assert client.get("/conversations", headers=API_HEADERS).status_code == 422
        assert client.get(
            "/conversations", params={"userId": " "}, headers=API_HEADERS
        ).status_code == 422
        assert client.get(
            "/conversations", params={"userId": "u1"}, headers=CALLBACK_HEADERS
        ).status_code == 401

        body = client.get(
            "/conversations", params={"userId": "u1"}, headers=API_HEADERS
        ).json()

        ids = [c["conversationId"] for c in body["conversations"]]
        assert ids == ["c2", "c1"]                    # newest first, only u1
        assert "requestPayload" not in body["conversations"][0]
        assert body["conversations"][1]["status"] == "READY_FOR_REVIEW"
        assert body["conversations"][1]["lastMessage"]
        assert client.get(
            "/conversations",
            params={"userId": "u1", "limit": 0},
            headers=API_HEADERS,
        ).status_code == 422
    finally:
        client.__exit__(None, None, None)


def test_in_memory_store_also_lists(make_service, make_client):
    client = make_client(make_service(FakeLLM([ready_ext()])))
    client.post(
        "/chat",
        json={"message": "x", "conversationId": "m1", "userId": "u1"},
        headers=API_HEADERS,
    )

    body = client.get(
        "/conversations", params={"userId": "u1"}, headers=API_HEADERS
    ).json()

    assert [c["conversationId"] for c in body["conversations"]] == ["m1"]


# ------------------------------------------------- unified Request Payload


async def test_flow1_and_flow2_build_the_same_payload(tmp_path):
    """Same service, quantity, complexity, address, description => identical
    requestPayload from the manual endpoint and from the chatbot."""
    svc = service_on(
        tmp_path / "c.db",
        FakeLLM([ext(
            category_id="cat-painting",
            service_name="دهان حائط داخلي (مصنعية)",
            title="دهان حائط داخلي (مصنعية)",
            description="دهان غرفة النوم",
            description_sufficient=True,
            address="المعادي",
            pricing_service_key="EGP-0106",
            quantity=20,
            complexity="normal",
        )]),
    )
    out = await send(svc, "x")
    flow2 = out.payload.model_dump(by_alias=True)

    client = _client(svc)
    try:
        flow1 = client.post(
            "/pricing/estimate",
            json={
                "categoryId": "cat-painting",
                "serviceKey": "EGP-0106",
                "quantity": 20,
                "complexity": "عادي",       # Arabic label -> canonical key
                "address": "المعادي",
                "description": "دهان غرفة النوم",
            },
            headers=API_HEADERS,
        ).json()["requestPayload"]
    finally:
        client.__exit__(None, None, None)

    assert flow1 == flow2
    assert flow1["complexity"] == "normal"
    assert flow1["currency"] == "EGP"


def test_flow1_payload_absent_without_address_or_estimate(tmp_path):
    svc = service_on(tmp_path / "c.db", FakeLLM([]))
    client = _client(svc)

    try:
        no_form = client.post(
            "/pricing/estimate",
            json={"categoryId": "cat-painting", "serviceKey": "EGP-0106",
                  "quantity": 5, "complexity": "normal"},
            headers=API_HEADERS,
        ).json()
        needs_info = client.post(
            "/pricing/estimate",
            json={"categoryId": "cat-painting", "serviceKey": "EGP-0106",
                  "address": "x", "description": "y y"},   # no quantity
            headers=API_HEADERS,
        ).json()
    finally:
        client.__exit__(None, None, None)

    assert no_form["hasEstimate"] is True and no_form["requestPayload"] is None
    assert needs_info["status"] == "NEEDS_INFO"
    assert needs_info["requestPayload"] is None


def test_canonical_complexity_vocabulary():
    eng = PricingEngine(load_catalog(REAL_CATALOG))

    assert eng.canonical_complexity("easy") == "low"
    assert eng.canonical_complexity("  HARD ") == "high"
    assert eng.canonical_complexity("موسع / أكثر من بند") == "expanded"
    assert eng.canonical_complexity("normal") == "normal"
    assert eng.canonical_complexity("nonsense") is None
    assert eng.canonical_complexity(None) is None
