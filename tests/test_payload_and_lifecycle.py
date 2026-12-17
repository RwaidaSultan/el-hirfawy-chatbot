"""Request payload contract, callback idempotency and readiness policy.

Mock-based: FakeLLM and FakeCategories replace Gemini and the Main Backend.
"""

import pytest

from app.models.chat import PayloadPricing, RequestPayload
from app.models.conversation import ConversationState, RequestStatus
from app.services.chat_service import ChatService
from tests.conftest import (
    API_HEADERS,
    CALLBACK_HEADERS,
    FakeLLM,
    ext,
    ready_ext,
)

pytestmark = pytest.mark.anyio

CONV = "life-1"
AREA_UNITS = {"متر مربع", "متر طولي", "متر"}


async def send(svc, text, conv=CONV, user="u1"):
    return await svc.handle_message(
        message=text,
        conversation_id=conv,
        user_id=user,
    )


def pick(catalog, category_key, *, area):
    return next(
        s
        for s in catalog.services
        if s.category_key.casefold() == category_key.casefold()
        and (s.unit in AREA_UNITS) is area
    )


def painting_base(service_key, **kw):
    return ext(
        category_id="cat-painting",
        service_name="دهان",
        description="دهان صالة المنزل",
        description_sufficient=True,
        address="المعادي",
        pricing_service_key=service_key,
        **kw,
    )


# ======================================================== payload contract


async def test_payload_carries_quantity_complexity_and_pricing(
    make_service, test_catalog
):
    svc_key = pick(test_catalog, "Painting", area=True)

    svc = make_service(
        FakeLLM([
            painting_base(svc_key.key),
            ext(quantity=20, complexity="normal"),
        ]),
        catalog=test_catalog,
    )

    await send(svc, "عايز دهان")
    outcome = await send(svc, "20 متر عادي")

    payload = outcome.payload
    assert payload is not None

    assert payload.quantity == 20.0
    assert payload.complexity == "normal"
    assert payload.currency == "EGP"
    assert payload.min_price is not None and payload.max_price is not None

    meta = payload.pricing
    assert meta is not None
    assert meta.has_estimate is True
    assert meta.service_key == svc_key.key
    assert meta.unit == svc_key.unit
    assert meta.selected_variant == "عادي"
    assert meta.evidence_class in {"published_range", "estimated_benchmark"}
    assert meta.is_estimate_only is True
    assert meta.materials_included is False
    assert meta.dataset_version == "2.0.0"
    assert meta.dataset_date == "2026-12-09"


async def test_flat_service_payload_uses_defaulted_unit_quantity(
    make_service, test_catalog
):
    flat = pick(test_catalog, "Plumbing", area=False)

    svc = make_service(
        FakeLLM([
            ready_ext(pricing_service_key=flat.key),
        ]),
        catalog=test_catalog,
    )

    outcome = await send(svc, "حنفية بتسرب")

    assert outcome.payload is not None
    assert outcome.payload.quantity == 1.0
    assert outcome.payload.complexity is None
    assert outcome.payload.pricing.has_estimate is True


async def test_payload_without_catalog_service_has_null_price_with_metadata(
    make_service,
):
    svc = make_service(FakeLLM([ready_ext()]))

    outcome = await send(svc, "حنفية بتسرب")
    payload = outcome.payload

    assert payload is not None
    assert payload.min_price is None and payload.max_price is None
    assert payload.quantity is None
    assert payload.pricing.has_estimate is False
    assert payload.pricing.status == "NO_PRICING_DATA"


async def test_payload_serializes_camel_case_contract(
    make_service, test_catalog
):
    svc_key = pick(test_catalog, "Painting", area=True)

    svc = make_service(
        FakeLLM([
            painting_base(svc_key.key, quantity=4, complexity="normal"),
        ]),
        catalog=test_catalog,
    )

    outcome = await send(svc, "دهان 4 متر")
    dumped = outcome.payload.model_dump(by_alias=True)

    assert set(dumped) == {
        "serviceName", "categoryId", "title", "address", "description",
        "minPrice", "maxPrice", "currency", "quantity", "complexity",
        "pricing",
    }
    assert {
        "status", "confidence", "hasEstimate", "serviceKey", "unit",
        "selectedVariant", "inspectionRequired", "evidenceClass",
        "sourceRef", "priceType", "materialsIncluded",
        "sparePartsIncluded", "stale", "datasetVersion", "datasetDate",
        "isEstimateOnly",
    } == set(dumped["pricing"])


async def test_changing_quantity_creates_new_payload_version(
    make_service, test_catalog
):
    svc_key = pick(test_catalog, "Painting", area=True)

    svc = make_service(
        FakeLLM([
            painting_base(svc_key.key, quantity=20, complexity="normal"),
            ext(quantity=30),
        ]),
        catalog=test_catalog,
    )

    first = await send(svc, "دهان 20 متر")
    second = await send(svc, "خليها 30")

    assert first.emit_ready_event is True
    assert first.idempotency_key == f"{CONV}:v1"

    assert second.emit_ready_event is True
    assert second.idempotency_key == f"{CONV}:v2"
    assert second.payload.quantity == 30.0
    assert second.payload.min_price > first.payload.min_price


def test_stale_flag_alone_never_creates_a_new_version():
    def payload(stale):
        return RequestPayload(
            service_name="s", category_id="c", title="t",
            address="a", description="d",
            pricing=PayloadPricing(
                status="OK", confidence="low", stale=stale,
            ),
        )

    state = ConversationState(conversation_id="c1")

    key1, emit1 = ChatService._register_payload(state, payload(False))
    key2, emit2 = ChatService._register_payload(state, payload(True))

    assert (key1, emit1) == ("c1:v1", True)
    assert (key2, emit2) == ("c1:v1", False)


# =================================================== lost-event recovery


async def test_ready_event_is_announced_once_but_state_stays_recoverable(
    make_service, make_client
):
    svc = make_service(
        FakeLLM([ready_ext(), ext(intent="unclear", reply=None)])
    )
    client = make_client(svc)

    body = {"message": "x", "conversationId": "rec-1", "userId": "u1"}

    first = client.post("/chat", json=body, headers=API_HEADERS).json()
    second = client.post("/chat", json=body, headers=API_HEADERS).json()

    assert first["emitReadyEvent"] is True
    assert first["idempotencyKey"] == "rec-1:v1"

    # Python will NOT repeat the flag: a lost response/socket event can only
    # be recovered by the Main Backend using requestReady + idempotencyKey.
    assert second["emitReadyEvent"] is False
    assert second["requestReady"] is True
    assert second["idempotencyKey"] == "rec-1:v1"

    snap = client.get(
        "/conversations/rec-1",
        params={"userId": "u1"},
        headers=API_HEADERS,
    ).json()

    assert snap["requestReady"] is True
    assert snap["idempotencyKey"] == "rec-1:v1"
    assert snap["requestPayload"] == first["requestPayload"]


# ===================================================== callback idempotency


def _ready_client(make_service, make_client, conv, responses=None):
    svc = make_service(FakeLLM(responses or [ready_ext()]))
    client = make_client(svc)

    created = client.post(
        "/chat",
        json={"message": "x", "conversationId": conv, "userId": "u1"},
        headers=API_HEADERS,
    )
    assert created.status_code == 200
    return client


def callback(client, conv, status, key=None, user="u1"):
    body = {"status": status, "userId": user}
    if key is not None:
        body["idempotencyKey"] = key

    return client.post(
        f"/conversations/{conv}/status",
        json=body,
        headers=CALLBACK_HEADERS,
    )


def test_confirm_and_submit_with_matching_key(make_service, make_client):
    client = _ready_client(make_service, make_client, "cb-1")

    assert callback(client, "cb-1", "CONFIRMED", "cb-1:v1").status_code == 200

    response = callback(client, "cb-1", "SUBMITTED", "cb-1:v1")

    assert response.status_code == 200
    assert response.json() == {"conversationId": "cb-1", "status": "SUBMITTED"}


def test_mismatched_key_is_rejected_with_current_key(
    make_service, make_client
):
    client = _ready_client(make_service, make_client, "cb-2")

    response = callback(client, "cb-2", "CONFIRMED", "cb-2:v99")

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "PAYLOAD_VERSION_MISMATCH"
    assert detail["currentIdempotencyKey"] == "cb-2:v1"

    # State untouched: still reviewable.
    snap = client.get(
        "/conversations/cb-2",
        params={"userId": "u1"},
        headers=API_HEADERS,
    ).json()
    assert snap["status"] == "READY_FOR_REVIEW"


def test_customer_edit_after_ready_invalidates_old_confirmation(
    make_service, make_client
):
    client = _ready_client(
        make_service,
        make_client,
        "cb-3",
        responses=[ready_ext(), ext(address="المهندسين")],
    )

    # Customer edits the address after request:ready for v1 was sent.
    edit = client.post(
        "/chat",
        json={"message": "غيّر العنوان", "conversationId": "cb-3", "userId": "u1"},
        headers=API_HEADERS,
    ).json()

    assert edit["idempotencyKey"] == "cb-3:v2"
    assert edit["emitReadyEvent"] is True

    stale = callback(client, "cb-3", "CONFIRMED", "cb-3:v1")
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "PAYLOAD_VERSION_MISMATCH"
    assert stale.json()["detail"]["currentIdempotencyKey"] == "cb-3:v2"

    assert callback(client, "cb-3", "CONFIRMED", "cb-3:v2").status_code == 200


def test_duplicate_callbacks_are_idempotent(make_service, make_client):
    client = _ready_client(make_service, make_client, "cb-4")

    for _ in range(3):
        assert callback(client, "cb-4", "CONFIRMED", "cb-4:v1").status_code == 200

    for _ in range(3):
        assert callback(client, "cb-4", "SUBMITTED", "cb-4:v1").status_code == 200

    snap = client.get(
        "/conversations/cb-4",
        params={"userId": "u1"},
        headers=API_HEADERS,
    ).json()
    assert snap["status"] == "SUBMITTED"


def test_duplicate_callback_without_key_stays_supported(
    make_service, make_client
):
    client = _ready_client(make_service, make_client, "cb-5")

    assert callback(client, "cb-5", "CONFIRMED").status_code == 200
    assert callback(client, "cb-5", "CONFIRMED").status_code == 200


def test_submitted_is_final_even_with_matching_key(make_service, make_client):
    client = _ready_client(make_service, make_client, "cb-6")

    callback(client, "cb-6", "CONFIRMED")
    callback(client, "cb-6", "SUBMITTED")

    assert callback(client, "cb-6", "CANCELLED").status_code == 409
    assert callback(client, "cb-6", "CONFIRMED", "cb-6:v1").status_code == 409


def test_direct_submit_still_rejected_even_with_correct_key(
    make_service, make_client
):
    """CONFIRMED is mandatory: it locks the payload during creation."""
    client = _ready_client(make_service, make_client, "cb-7")

    response = callback(client, "cb-7", "SUBMITTED", "cb-7:v1")

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "INVALID_STATUS_TRANSITION"


def test_cancel_after_confirm_when_creation_failed(make_service, make_client):
    client = _ready_client(make_service, make_client, "cb-8")

    callback(client, "cb-8", "CONFIRMED", "cb-8:v1")

    assert callback(client, "cb-8", "CANCELLED").status_code == 200


def test_callback_unknown_conversation_is_404(make_service, make_client):
    client = _ready_client(make_service, make_client, "cb-9")

    assert callback(client, "does-not-exist", "CONFIRMED").status_code == 404


def test_callback_wrong_owner_is_403_and_does_not_change_state(
    make_service, make_client
):
    client = _ready_client(make_service, make_client, "cb-10")

    assert callback(client, "cb-10", "CONFIRMED", user="intruder").status_code == 403

    snap = client.get(
        "/conversations/cb-10",
        params={"userId": "u1"},
        headers=API_HEADERS,
    ).json()
    assert snap["status"] == "READY_FOR_REVIEW"


def test_confirmed_payload_is_still_available_for_backend(
    make_service, make_client
):
    client = _ready_client(make_service, make_client, "cb-11")

    callback(client, "cb-11", "CONFIRMED", "cb-11:v1")

    snap = client.get(
        "/conversations/cb-11",
        params={"userId": "u1"},
        headers=API_HEADERS,
    ).json()

    assert snap["status"] == "CONFIRMED"
    assert snap["idempotencyKey"] == "cb-11:v1"
    assert snap["requestPayload"]["currency"] == "EGP"


def test_chat_after_confirm_is_rejected_until_backend_finishes(
    make_service, make_client
):
    client = _ready_client(make_service, make_client, "cb-12")

    callback(client, "cb-12", "CONFIRMED")

    response = client.post(
        "/chat",
        json={"message": "غيّر", "conversationId": "cb-12", "userId": "u1"},
        headers=API_HEADERS,
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "REQUEST_ALREADY_CONFIRMED"


# ============================================ readiness is owned by Python


async def test_llm_cannot_make_one_word_description_ready(make_service):
    svc = make_service(
        FakeLLM([
            ext(
                category_id="cat-plumbing",
                service_name="سباكة",
                description="تسريب",
                description_sufficient=True,
                address="العباسية",
            )
        ])
    )

    outcome = await send(svc, "تسريب")

    assert outcome.payload is None
    assert outcome.state.status != RequestStatus.READY_FOR_REVIEW
    assert "description" in outcome.missing_fields


async def test_llm_can_delay_readiness_only_a_bounded_number_of_times(
    make_service,
):
    insufficient = ext(
        category_id="cat-plumbing",
        service_name="إصلاح تسريب",
        description="تسريب مياه تحت الحوض",
        description_sufficient=False,
        address="العباسية",
    )

    svc = make_service(FakeLLM([insufficient] * 3))

    first = await send(svc, "1")
    second = await send(svc, "2")
    third = await send(svc, "3")

    assert first.payload is None
    assert second.payload is None

    # Python accepts the (long enough) description on the third request
    # even though the LLM keeps saying "insufficient".
    assert third.payload is not None
    assert third.state.status == RequestStatus.READY_FOR_REVIEW
    assert third.state.data.provenance["description_sufficient"] == "system"


async def test_clarification_budget_is_configurable(make_service):
    insufficient = ext(
        category_id="cat-plumbing",
        service_name="إصلاح تسريب",
        description="تسريب مياه تحت الحوض",
        description_sufficient=False,
        address="العباسية",
    )

    svc = make_service(
        FakeLLM([insufficient]),
        MAX_DESCRIPTION_CLARIFICATIONS=0,
    )

    outcome = await send(svc, "1")

    assert outcome.payload is not None


async def test_changing_category_resets_clarification_budget(make_service):
    insufficient = dict(
        service_name="إصلاح تسريب",
        description="تسريب مياه تحت الحوض",
        description_sufficient=False,
        address="العباسية",
    )

    svc = make_service(
        FakeLLM([
            ext(category_id="cat-plumbing", **insufficient),
            ext(category_id="cat-plumbing", **insufficient),
            ext(category_id="cat-electrical", **insufficient),
        ])
    )

    await send(svc, "1")
    await send(svc, "2")
    third = await send(svc, "3")

    assert third.state.data.description_clarifications <= 1
    assert third.payload is None
