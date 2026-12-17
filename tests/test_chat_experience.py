"""Professional chat experience: welcome, resume, summary, buttons.

Mock-based (FakeLLM/FakeCategories). Covers the user's two flows:
Flow 2 (chat -> summary -> confirm/edit, stored & resumable) and Flow 1
(manual) producing the SAME summary and the SAME min/max price.
"""

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.container import Container
from app.main import create_app
from app.models.chat import ChatRequest
from app.models.conversation import RequestStatus
from app.services import replies
from tests.conftest import (
    API_HEADERS,
    CALLBACK_HEADERS,
    FakeCategories,
    FakeLLM,
    ext,
    ready_ext,
)
from tests.test_persistence_and_unified_payload import service_on

pytestmark = pytest.mark.anyio

PAINT = dict(
    category_id="cat-painting",
    service_name="دهان حائط داخلي (مصنعية)",
    title="دهان حائط داخلي (مصنعية)",
    description="دهان غرفة النوم",
    description_sufficient=True,
    address="المعادي",
    pricing_service_key="EGP-0106",
    quantity=20,
    complexity="normal",
)


def make_client_for(svc):
    container = Container(
        chat_service=svc,
        categories=FakeCategories(),
        llm=None,
        pricing=svc._pricing,
    )
    client = TestClient(create_app(container))
    client.__enter__()
    return client


@pytest.fixture
def app_client(tmp_path):
    made = []

    def _make(responses):
        client = make_client_for(
            service_on(tmp_path / "chat.db", FakeLLM(responses))
        )
        made.append(client)
        return client

    yield _make

    for client in made:
        client.__exit__(None, None, None)


def post(client, path, body, headers=API_HEADERS):
    return client.post(path, json=body, headers=headers)


# ----------------------------------------------------------- request model


def test_request_needs_exactly_one_of_message_or_action():
    assert ChatRequest(message="hi", user_id="u").action is None
    assert ChatRequest(action="edit", user_id="u").message is None

    with pytest.raises(ValueError):
        ChatRequest(user_id="u")

    with pytest.raises(ValueError):
        ChatRequest(message="hi", action="edit", user_id="u")

    with pytest.raises(ValueError):
        ChatRequest(action="delete", user_id="u")


# ------------------------------------------------------------- welcome


def test_start_creates_conversation_with_automatic_welcome(app_client):
    client = app_client([])

    r = post(client, "/chat/start", {"userId": "u1"})

    assert r.status_code == 200
    body = r.json()

    assert body["reply"] == replies.START_GREETING
    assert "أقدر أساعدك" in body["reply"]
    assert body["status"] == "NEW"
    assert body["resumed"] is False
    assert body["conversationId"]
    assert body["requestReady"] is False
    assert body["requestSummary"] is None
    assert body["confirmRequested"] is False

    # chips built from the categories the backend really has
    assert "محتاج فني سباكة" in body["suggestedReplies"]
    assert 1 <= len(body["suggestedReplies"]) <= 6


def test_welcome_is_stored_as_first_message(app_client):
    client = app_client([])

    cid = post(client, "/chat/start", {"userId": "u1"}).json()["conversationId"]

    snap = client.get(
        f"/conversations/{cid}", params={"userId": "u1"}, headers=API_HEADERS
    ).json()

    assert [m["role"] for m in snap["messages"]] == ["assistant"]
    assert snap["messages"][0]["content"] == replies.START_GREETING


def test_start_works_even_if_backend_is_down(app_client, tmp_path):
    from app.services.categories_service import CategoriesUnavailableError

    svc = service_on(tmp_path / "x.db", FakeLLM([]))
    svc._categories = FakeCategories(error=CategoriesUnavailableError("down"))
    client = make_client_for(svc)

    try:
        r = post(client, "/chat/start", {"userId": "u1"})

        assert r.status_code == 200
        assert r.json()["reply"] == replies.START_GREETING
        assert r.json()["suggestedRepl" "ies"] == []
    finally:
        client.__exit__(None, None, None)


def test_start_requires_auth_and_user(app_client):
    client = app_client([])

    assert client.post("/chat/start", json={"userId": "u"}).status_code == 401
    assert post(client, "/chat/start", {}).status_code == 422
    assert post(client, "/chat/start", {"userId": "  "}).status_code == 422
    assert post(
        client, "/chat/start", {"userId": "u"}, headers=CALLBACK_HEADERS
    ).status_code == 401


def test_start_with_client_conversation_id_uses_it(app_client):
    client = app_client([])

    body = post(
        client, "/chat/start", {"userId": "u1", "conversationId": "my-chat"}
    ).json()

    assert body["conversationId"] == "my-chat"


# ------------------------------------------------- resume / stored chat


def test_full_flow2_then_leave_and_resume(app_client):
    client = app_client([ext(
        category_id="cat-plumbing",
        service_name="إصلاح تسريب",
        description="تسريب مياه تحت الحوض",
        description_sufficient=True,
    ), ext(address="المعادي")])

    cid = post(client, "/chat/start", {"userId": "u1"}).json()["conversationId"]

    first = post(client, "/chat",
                 {"message": "عندي تسريب", "conversationId": cid, "userId": "u1"})
    assert first.json()["status"] != "READY_FOR_REVIEW"

    # user leaves the app... comes back later with the same conversationId
    resumed = post(client, "/chat/start",
                   {"conversationId": cid, "userId": "u1"}).json()

    assert resumed["resumed"] is True
    assert resumed["reply"] == replies.RESUME_COLLECTING_REPLY
    assert resumed["serviceData"]["serviceName"] == "إصلاح تسريب"

    # continues the SAME conversation, earlier info is kept
    done = post(client, "/chat",
                {"message": "المعادي", "conversationId": cid, "userId": "u1"}).json()

    assert done["status"] == "READY_FOR_REVIEW"
    assert done["requestPayload"]["description"] == "تسريب مياه تحت الحوض"
    assert done["requestPayload"]["address"] == "المعادي"

    msgs = client.get(
        f"/conversations/{cid}", params={"userId": "u1"}, headers=API_HEADERS
    ).json()["messages"]

    # welcome + 2 user turns + 2 assistant turns, nothing added by resume
    assert [m["role"] for m in msgs] == [
        "assistant", "user", "assistant", "user", "assistant"
    ]


def test_resume_does_not_add_messages_and_keeps_ownership(app_client):
    client = app_client([])
    cid = post(client, "/chat/start", {"userId": "u1"}).json()["conversationId"]

    for _ in range(3):
        post(client, "/chat/start", {"conversationId": cid, "userId": "u1"})

    msgs = client.get(
        f"/conversations/{cid}", params={"userId": "u1"}, headers=API_HEADERS
    ).json()["messages"]
    assert len(msgs) == 1

    other = post(client, "/chat/start", {"conversationId": cid, "userId": "u2"})
    assert other.status_code == 403


def test_resume_of_ready_request_returns_summary_and_buttons(app_client):
    client = app_client([ready_ext()])
    cid = post(client, "/chat/start", {"userId": "u1"}).json()["conversationId"]
    post(client, "/chat", {"message": "x", "conversationId": cid, "userId": "u1"})

    body = post(client, "/chat/start",
                {"conversationId": cid, "userId": "u1"}).json()

    assert body["resumed"] is True
    assert body["reply"] == replies.RESUME_READY_REPLY
    assert body["requestReady"] is True
    assert body["emitReadyEvent"] is False
    assert body["idempotencyKey"] == f"{cid}:v1"
    assert [a["id"] for a in body["requestSummary"]["actions"]] == ["confirm", "edit"]


def test_resume_confirmed_and_finished_requests(app_client):
    client = app_client([ready_ext()])
    cid = post(client, "/chat/start", {"userId": "u1"}).json()["conversationId"]
    post(client, "/chat", {"message": "x", "conversationId": cid, "userId": "u1"})

    post(client, f"/conversations/{cid}/status",
         {"status": "CONFIRMED", "userId": "u1", "idempotencyKey": f"{cid}:v1"},
         headers=CALLBACK_HEADERS)
    confirmed = post(client, "/chat/start",
                     {"conversationId": cid, "userId": "u1"}).json()
    assert confirmed["reply"] == replies.RESUME_CONFIRMED_REPLY
    assert confirmed["requestSummary"] is not None
    assert confirmed["requestSummary"]["actions"] == []   # read-only

    post(client, f"/conversations/{cid}/status",
         {"status": "SUBMITTED", "userId": "u1"}, headers=CALLBACK_HEADERS)
    done = post(client, "/chat/start",
                {"conversationId": cid, "userId": "u1"}).json()
    assert done["reply"] == replies.RESUME_TERMINAL_REPLY
    assert done["requestReady"] is False
    assert done["suggestedReplies"]


# ---------------------------------------------------- Request Summary


def test_ready_chat_response_has_structured_summary(app_client):
    client = app_client([ext(**PAINT)])

    body = post(client, "/chat",
                {"message": "عايز دهان", "userId": "u1"}).json()
    s = body["requestSummary"]

    assert body["status"] == "READY_FOR_REVIEW"
    assert s["categoryId"] == "cat-painting"
    assert s["categoryName"] == "Painting"
    assert s["serviceName"] == "دهان حائط داخلي (مصنعية)"
    assert s["problem"] == "دهان غرفة النوم"
    assert s["address"] == "المعادي"
    assert s["quantity"] == 20.0
    assert s["quantityLabel"] == "20 متر مربع"
    assert s["complexityLabel"] == "عادي"
    assert (s["minPrice"], s["maxPrice"], s["currency"]) == (400.0, 1200.0, "EGP")
    assert s["priceLabel"].startswith("من ") and " إلى " in s["priceLabel"]
    assert s["confidence"] == "low" and s["confidenceLabel"] == "استرشادي"
    assert s["isEstimateOnly"] is True
    assert s["disclaimer"]
    assert any("الخامات" in n for n in s["notes"])
    assert [(a["id"], a["label"]) for a in s["actions"]] == [
        ("confirm", "تأكيد الطلب"), ("edit", "تعديل البيانات"),
    ]
    # price in summary == price in payload == price in pricing block
    assert body["requestPayload"]["minPrice"] == s["minPrice"] == body["pricing"]["minEgp"]
    assert body["requestPayload"]["maxPrice"] == s["maxPrice"] == body["pricing"]["maxEgp"]


def test_summary_absent_until_ready(app_client):
    client = app_client([ext(category_id="cat-plumbing")])

    body = post(client, "/chat", {"message": "hi", "userId": "u1"}).json()

    assert body["requestSummary"] is None
    assert body["requestReady"] is False


def test_snapshot_has_summary_with_actions_only_while_reviewable(app_client):
    client = app_client([ext(**PAINT)])
    cid = post(client, "/chat", {"message": "x", "conversationId": "s1",
                                 "userId": "u1"}).json()["conversationId"]

    snap = client.get(f"/conversations/{cid}", params={"userId": "u1"},
                      headers=API_HEADERS).json()
    assert [a["id"] for a in snap["requestSummary"]["actions"]] == ["confirm", "edit"]

    post(client, f"/conversations/{cid}/status",
         {"status": "CONFIRMED", "userId": "u1"}, headers=CALLBACK_HEADERS)
    snap = client.get(f"/conversations/{cid}", params={"userId": "u1"},
                      headers=API_HEADERS).json()

    assert snap["requestSummary"]["actions"] == []


# ------------------------------------------------------------- buttons


def _ready(client):
    return post(client, "/chat",
                {"message": "x", "conversationId": "b1", "userId": "u1"}).json()


def test_confirm_button_requests_confirmation_but_never_confirms(app_client):
    client = app_client([ready_ext()])
    first = _ready(client)

    r = post(client, "/chat", {"action": "confirm", "conversationId": "b1",
                               "userId": "u1"}).json()

    assert r["reply"] == replies.CONFIRM_ACK_REPLY
    assert r["confirmRequested"] is True
    assert r["status"] == "READY_FOR_REVIEW"          # Python did NOT confirm
    assert r["idempotencyKey"] == first["idempotencyKey"] == "b1:v1"
    assert r["requestPayload"] == first["requestPayload"]
    assert r["emitReadyEvent"] is False

    # only the Backend callback moves it forward
    assert post(client, "/conversations/b1/status",
                {"status": "CONFIRMED", "userId": "u1",
                 "idempotencyKey": r["idempotencyKey"]},
                headers=CALLBACK_HEADERS).status_code == 200


def test_free_text_confirm_does_not_request_confirmation(app_client):
    client = app_client([ready_ext(), ext(intent="confirm")])
    _ready(client)

    r = post(client, "/chat", {"message": "تمام أكد", "conversationId": "b1",
                               "userId": "u1"}).json()

    assert r["reply"] == replies.REVIEW_CONFIRM_HINT
    assert r["confirmRequested"] is False


def test_confirm_button_before_ready_is_refused(app_client):
    client = app_client([ext(category_id="cat-plumbing")])
    post(client, "/chat", {"message": "hi", "conversationId": "b2", "userId": "u1"})

    r = post(client, "/chat", {"action": "confirm", "conversationId": "b2",
                               "userId": "u1"}).json()

    assert r["confirmRequested"] is False
    assert r["reply"] == replies.CONFIRM_NOT_READY_REPLY
    assert r["requestPayload"] is None


def test_edit_button_prompts_and_next_message_updates_summary_and_price(app_client):
    client = app_client([
        ext(**PAINT),
        ext(quantity=30),
    ])
    first = post(client, "/chat", {"message": "x", "conversationId": "e1",
                                   "userId": "u1"}).json()
    assert first["requestSummary"]["maxPrice"] == 1200.0

    edit = post(client, "/chat", {"action": "edit", "conversationId": "e1",
                                  "userId": "u1"}).json()
    assert edit["reply"] == replies.EDIT_PROMPT_REPLY
    assert edit["suggestedReplies"] == replies.EDIT_QUICK_REPLIES
    assert edit["status"] == "READY_FOR_REVIEW"
    assert edit["confirmRequested"] is False
    assert edit["requestSummary"] is not None          # screen stays visible

    changed = post(client, "/chat", {"message": "خليها 30 متر",
                                     "conversationId": "e1", "userId": "u1"}).json()

    assert changed["idempotencyKey"] == "e1:v2"
    assert changed["emitReadyEvent"] is True
    assert changed["requestSummary"]["quantity"] == 30.0
    assert (changed["requestSummary"]["minPrice"],
            changed["requestSummary"]["maxPrice"]) == (600.0, 1800.0)


def test_cancel_button_cancels_and_is_stored(app_client):
    client = app_client([ready_ext()])
    _ready(client)

    r = post(client, "/chat", {"action": "cancel", "conversationId": "b1",
                               "userId": "u1"}).json()

    assert r["status"] == "CANCELLED"
    assert r["reply"] == replies.CANCEL_REPLY
    assert r["requestPayload"] is None and r["requestSummary"] is None

    again = post(client, "/chat", {"action": "confirm", "conversationId": "b1",
                                   "userId": "u1"}).json()
    assert again["reply"] == replies.NO_ACTIVE_REQUEST_REPLY
    assert again["confirmRequested"] is False


def test_buttons_after_backend_confirmed(app_client):
    client = app_client([ready_ext()])
    _ready(client)
    post(client, "/conversations/b1/status",
         {"status": "CONFIRMED", "userId": "u1"}, headers=CALLBACK_HEADERS)

    ok = post(client, "/chat", {"action": "confirm", "conversationId": "b1",
                                "userId": "u1"}).json()
    assert ok["reply"] == replies.ALREADY_CONFIRMED_REPLY
    assert ok["confirmRequested"] is False

    for action in ("edit", "cancel"):
        r = post(client, "/chat", {"action": action, "conversationId": "b1",
                                   "userId": "u1"})
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "REQUEST_ALREADY_CONFIRMED"


def test_action_errors(app_client):
    client = app_client([ready_ext()])
    _ready(client)

    missing = post(client, "/chat", {"action": "edit", "conversationId": "nope",
                                     "userId": "u1"})
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "CONVERSATION_NOT_FOUND"

    assert post(client, "/chat", {"action": "edit", "userId": "u1"}).status_code == 404
    assert post(client, "/chat", {"action": "edit", "conversationId": "b1",
                                  "userId": "intruder"}).status_code == 403
    assert post(client, "/chat", {"action": "explode", "conversationId": "b1",
                                  "userId": "u1"}).status_code == 422
    assert post(client, "/chat", {"conversationId": "b1", "userId": "u1"}).status_code == 422
    assert post(client, "/chat", {"message": "a", "action": "edit",
                                  "conversationId": "b1", "userId": "u1"}).status_code == 422


def test_actions_are_stored_in_the_transcript(app_client):
    client = app_client([ready_ext()])
    _ready(client)
    post(client, "/chat", {"action": "edit", "conversationId": "b1", "userId": "u1"})

    msgs = client.get("/conversations/b1", params={"userId": "u1"},
                      headers=API_HEADERS).json()["messages"]

    assert msgs[-2]["content"] == "تعديل البيانات"
    assert msgs[-1]["content"] == replies.EDIT_PROMPT_REPLY


# ----------------------------------- Flow 1 == Flow 2 (same summary & price)


def test_flow1_and_flow2_show_identical_summary_and_price(app_client):
    client = app_client([ext(**PAINT)])

    flow2 = post(client, "/chat", {"message": "x", "userId": "u1"}).json()

    flow1 = post(client, "/pricing/estimate", {
        "categoryId": "cat-painting",
        "serviceKey": "EGP-0106",
        "quantity": 20,
        "complexity": "normal",
        "address": "المعادي",
        "description": "دهان غرفة النوم",
    }).json()

    assert flow1["requestSummary"] == flow2["requestSummary"]
    assert flow1["requestPayload"] == flow2["requestPayload"]
    assert (flow1["minEgp"], flow1["maxEgp"]) == (
        flow2["requestSummary"]["minPrice"], flow2["requestSummary"]["maxPrice"]
    ) == (400.0, 1200.0)
