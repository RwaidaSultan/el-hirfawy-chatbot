
from app.llm.base import LLMInvalidResponseError, LLMUnavailableError
from app.services.categories_service import CategoriesUnavailableError
from tests.conftest import (
    API_HEADERS,
    CALLBACK_HEADERS,
    FakeCategories,
    FakeLLM,
    ext,
    ready_ext,
)


def post(client, body, headers=API_HEADERS):
    return client.post("/chat", json=body, headers=headers)


def get_snapshot(client, conversation_id, user_id="u1"):
    return client.get(
        f"/conversations/{conversation_id}",
        params={"userId": user_id},
        headers=API_HEADERS,
    )


def test_auth_required(make_service, make_client):
    client = make_client(make_service(FakeLLM([ext()])))

    valid_body = {
        "message": "x",
        "userId": "u1",
    }

    assert post(
        client,
        valid_body,
        headers={},
    ).status_code == 401

    assert post(
        client,
        valid_body,
        headers={"x-api-key": "wrong"},
    ).status_code == 401

    assert client.get(
        "/conversations/x",
        headers={},
    ).status_code == 401

    assert post(
        client,
        valid_body,
    ).status_code == 200


def test_user_id_is_required(make_service, make_client):
    client = make_client(make_service(FakeLLM([ext()])))

    # Missing userId must be rejected.
    response = post(
        client,
        {"message": "x"},
    )

    assert response.status_code == 422

    # Empty userId must be rejected.
    response = post(
        client,
        {
            "message": "x",
            "userId": "",
        },
    )

    assert response.status_code == 422

    # Whitespace-only userId must be rejected.
    response = post(
        client,
        {
            "message": "x",
            "userId": "   ",
        },
    )

    assert response.status_code == 422


def test_health_is_public(make_service, make_client):
    client = make_client(make_service(FakeLLM()))

    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/health/ready").json()["status"] == "ready"
    assert client.get("/").status_code == 200


def test_readiness_degraded_when_categories_down(
    make_service,
    make_client,
):
    cats = FakeCategories(
        error=CategoriesUnavailableError("x")
    )

    client = make_client(
        make_service(FakeLLM(), categories=cats),
        categories=cats,
    )

    assert client.get("/health/ready").status_code == 503


def test_ready_response_contract(make_service, make_client):
    client = make_client(
        make_service(FakeLLM([ready_ext()]))
    )

    response = post(
        client,
        {
            "message": "x",
            "conversationId": "c1",
            "userId": "u1",
        },
    )

    assert response.status_code == 200

    body = response.json()

    assert body["conversationId"] == "c1"
    assert body["status"] == "READY_FOR_REVIEW"

    assert body["requestReady"] is True
    assert body["emitReadyEvent"] is True
    assert body["idempotencyKey"] == "c1:v1"

    payload = body["requestPayload"]

    assert payload is not None
    assert payload["serviceName"]
    assert payload["categoryId"] == "cat-plumbing"
    assert payload["title"]
    assert payload["address"]
    assert payload["description"]
    assert payload["currency"] == "EGP"

    assert body["serviceData"]["categoryName"] == "Plumbing"
    assert body["pricing"]["status"] == "NO_PRICING_DATA"

    assert (
        body["createdAt"].endswith("Z")
        or "+00:00" in body["createdAt"]
    )

    for field in (
        "needsServiceChoice",
        "serviceOptions",
        "requestReady",
    ):
        assert field in body


def test_ready_response_includes_catalog_estimate(
    make_service,
    make_client,
    test_catalog,
):
    plumbing_services = [
        service
        for service in test_catalog.services
        if service.category_key.casefold() == "plumbing"
        and service.unit not in {
            "متر مربع",
            "متر طولي",
            "متر",
        }
    ]

    assert plumbing_services, (
        "Expected a non-area Plumbing catalog service"
    )

    service = plumbing_services[0]

    client = make_client(
        make_service(
            FakeLLM([
                ready_ext(
                    pricing_service_key=service.key,
                    quantity=1,
                    complexity="normal",
                )
            ]),
            catalog=test_catalog,
        )
    )

    response = post(
        client,
        {
            "message": "محتاج سباك",
            "conversationId": "price-c1",
            "userId": "u1",
        },
    )

    assert response.status_code == 200

    body = response.json()

    assert body["status"] == "READY_FOR_REVIEW"
    assert body["requestReady"] is True

    payload = body["requestPayload"]
    pricing = body["pricing"]

    assert payload is not None
    assert pricing["hasEstimate"] is True

    assert payload["minPrice"] is not None
    assert payload["maxPrice"] is not None

    assert payload["minPrice"] > 0
    assert payload["maxPrice"] >= payload["minPrice"]
    assert payload["currency"] == "EGP"

    assert pricing["minEgp"] == payload["minPrice"]
    assert pricing["maxEgp"] == payload["maxPrice"]


def test_not_ready_has_no_payload(make_service, make_client):
    client = make_client(
        make_service(
            FakeLLM([
                ext(
                    category_id="cat-plumbing",
                    service_name="سباك",
                )
            ])
        )
    )

    response = post(
        client,
        {
            "message": "x",
            "userId": "u1",
        },
    )

    assert response.status_code == 200

    body = response.json()

    assert body["requestReady"] is False
    assert body["requestPayload"] is None
    assert "address" in body["missingFields"]
    assert body["conversationId"]


def test_input_validation(make_service, make_client):
    client = make_client(make_service(FakeLLM()))

    assert post(
        client,
        {
            "message": "",
            "userId": "u1",
        },
    ).status_code == 422

    assert post(
        client,
        {
            "message": "x" * 5000,
            "userId": "u1",
        },
    ).status_code == 422

    assert post(
        client,
        {
            "userId": "u1",
        },
    ).status_code == 422


def test_error_mapping_without_leaking_details(
    make_service,
    make_client,
):
    for exc, code, name in [
        (
            LLMUnavailableError("secret-detail"),
            503,
            "AI_UNAVAILABLE",
        ),
        (
            LLMInvalidResponseError("secret-detail"),
            503,
            "AI_UNAVAILABLE",
        ),
    ]:
        client = make_client(
            make_service(FakeLLM([exc]))
        )

        response = post(
            client,
            {
                "message": "x",
                "userId": "u1",
            },
        )

        assert response.status_code == code
        assert response.json()["detail"]["code"] == name
        assert "secret-detail" not in response.text

    cats = FakeCategories(
        error=CategoriesUnavailableError("x")
    )

    response = post(
        make_client(
            make_service(FakeLLM(), categories=cats)
        ),
        {
            "message": "x",
            "userId": "u1",
        },
    )

    assert response.status_code == 503

    assert (
        response.json()["detail"]["code"]
        == "CATEGORIES_UNAVAILABLE"
    )

    response = post(
        make_client(
            make_service(
                FakeLLM([RuntimeError("boom-internal")])
            )
        ),
        {
            "message": "x",
            "userId": "u1",
        },
    )

    assert response.status_code == 500
    assert "boom-internal" not in response.text


def test_rate_limit_and_ownership(make_service, make_client):
    client = make_client(
        make_service(
            FakeLLM([ext(), ext(), ext()]),
            limit=2,
        )
    )

    assert post(
        client,
        {
            "message": "1",
            "conversationId": "c",
            "userId": "a",
        },
    ).status_code == 200

    assert post(
        client,
        {
            "message": "2",
            "conversationId": "c",
            "userId": "b",
        },
    ).status_code == 403

    assert post(
        client,
        {
            "message": "3",
            "conversationId": "c",
            "userId": "a",
        },
    ).status_code == 200

    response = post(
        client,
        {
            "message": "4",
            "conversationId": "c",
            "userId": "a",
        },
    )

    assert response.status_code == 429
    assert "Retry-After" in response.headers


def test_snapshot_requires_user_id(make_service, make_client):
    client = make_client(
        make_service(FakeLLM())
    )

    response = client.get(
        "/conversations/unknown",
        headers=API_HEADERS,
    )

    assert response.status_code == 422


def test_snapshot_rejects_empty_user_id(
    make_service,
    make_client,
):
    client = make_client(
        make_service(FakeLLM())
    )

    response = client.get(
        "/conversations/unknown",
        params={"userId": "   "},
        headers=API_HEADERS,
    )

    assert response.status_code == 422


def test_snapshot_restore_and_status_flow(
    make_service,
    make_client,
):
    client = make_client(
        make_service(FakeLLM([ready_ext()]))
    )

    created = post(
        client,
        {
            "message": "x",
            "conversationId": "c9",
            "userId": "u1",
        },
    )

    assert created.status_code == 200

    snap_response = get_snapshot(client, "c9")

    assert snap_response.status_code == 200

    snap = snap_response.json()

    assert snap["requestReady"] is True
    assert snap["requestPayload"] is not None
    assert snap["requestPayload"]["address"]
    assert snap["idempotencyKey"] == "c9:v1"

    assert [
        message["role"]
        for message in snap["messages"]
    ] == ["user", "assistant"]

    assert client.get(
        "/conversations/c9",
        params={"userId": "evil"},
        headers=API_HEADERS,
    ).status_code == 403

    # Existing route, but no conversation with this ID.
    # A valid userId is required to reach the not-found check.
    assert client.get(
        "/conversations/nope",
        params={"userId": "u1"},
        headers=API_HEADERS,
    ).status_code == 404

    url = "/conversations/c9/status"

    response = client.post(
        url,
        json={
            "status": "CONFIRMED",
            "userId": "u1",
        },
        headers=CALLBACK_HEADERS,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "CONFIRMED"

    # CONFIRMED: the Main Backend still needs the request payload.
    confirmed_snap = get_snapshot(
        client,
        "c9",
    ).json()

    assert confirmed_snap["status"] == "CONFIRMED"
    assert confirmed_snap["requestReady"] is True
    assert confirmed_snap["requestPayload"] is not None
    assert (
        confirmed_snap["requestPayload"]["categoryId"]
        == "cat-plumbing"
    )
    assert confirmed_snap["idempotencyKey"] == "c9:v1"

    response = client.post(
        url,
        json={
            "status": "SUBMITTED",
            "userId": "u1",
        },
        headers=CALLBACK_HEADERS,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "SUBMITTED"

    # SUBMITTED: the Main Backend has already created the request.
    submitted_snap = get_snapshot(
        client,
        "c9",
    ).json()

    assert submitted_snap["status"] == "SUBMITTED"
    assert submitted_snap["requestReady"] is False
    assert submitted_snap["requestPayload"] is None
    assert submitted_snap["idempotencyKey"] is None

    bad = client.post(
        url,
        json={
            "status": "CANCELLED",
            "userId": "u1",
        },
        headers=CALLBACK_HEADERS,
    )

    assert bad.status_code == 409

    invalid = client.post(
        url,
        json={
            "status": "BOGUS",
            "userId": "u1",
        },
        headers=CALLBACK_HEADERS,
    )

    assert invalid.status_code == 422


def test_direct_ready_to_submitted_is_rejected(
    make_service,
    make_client,
):
    client = make_client(
        make_service(FakeLLM([ready_ext()]))
    )

    created = post(
        client,
        {
            "message": "x",
            "conversationId": "direct-submit-c1",
            "userId": "u1",
        },
    )

    assert created.status_code == 200
    assert created.json()["status"] == "READY_FOR_REVIEW"

    response = client.post(
        "/conversations/direct-submit-c1/status",
        json={
            "status": "SUBMITTED",
            "userId": "u1",
        },
        headers=CALLBACK_HEADERS,
    )

    assert response.status_code == 409

    # Rejected transition must not destroy or hide the prepared payload.
    snapshot = get_snapshot(
        client,
        "direct-submit-c1",
    ).json()

    assert snapshot["status"] == "READY_FOR_REVIEW"
    assert snapshot["requestReady"] is True
    assert snapshot["requestPayload"] is not None
    assert snapshot["idempotencyKey"] == "direct-submit-c1:v1"


def test_callback_endpoint_rejects_ai_service_key(
    make_service,
    make_client,
):
    client = make_client(
        make_service(FakeLLM([ready_ext()]))
    )

    post(
        client,
        {
            "message": "x",
            "conversationId": "callback-auth-c1",
            "userId": "u1",
        },
    )

    response = client.post(
        "/conversations/callback-auth-c1/status",
        json={
            "status": "CONFIRMED",
            "userId": "u1",
        },
        headers=API_HEADERS,
    )

    assert response.status_code == 401


def test_callback_endpoint_requires_callback_key(
    make_service,
    make_client,
):
    client = make_client(
        make_service(FakeLLM([ready_ext()]))
    )

    post(
        client,
        {
            "message": "x",
            "conversationId": "callback-no-key-c1",
            "userId": "u1",
        },
    )

    response = client.post(
        "/conversations/callback-no-key-c1/status",
        json={
            "status": "CONFIRMED",
            "userId": "u1",
        },
    )

    assert response.status_code == 401


def test_callback_key_cannot_access_chat_or_snapshot(
    make_service,
    make_client,
):
    client = make_client(
        make_service(FakeLLM())
    )

    assert client.post(
        "/chat",
        json={
            "message": "hello",
            "userId": "u1",
        },
        headers=CALLBACK_HEADERS,
    ).status_code == 401

    assert client.get(
        "/conversations/unknown",
        params={"userId": "u1"},
        headers=CALLBACK_HEADERS,
    ).status_code == 401


def test_non_ascii_key_does_not_crash_comparison():
    import pytest
    from fastapi import HTTPException

    from app.core.security import (
        verify_ai_api_key,
        verify_backend_callback_key,
    )

    with pytest.raises(HTTPException) as exc:
        verify_ai_api_key("مفتاح")

    assert exc.value.status_code == 401

    assert (
        verify_ai_api_key("test-service-key-0000")
        is None
    )

    with pytest.raises(HTTPException) as exc:
        verify_backend_callback_key("مفتاح")

    assert exc.value.status_code == 401

    assert (
        verify_backend_callback_key(
            "test-backend-callback-key-0000"
        )
        is None
    )
