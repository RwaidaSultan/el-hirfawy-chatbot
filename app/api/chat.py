
"""Chat API with separate AI and backend callback authentication."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from app.core.security import (
    verify_ai_api_key,
    verify_backend_callback_key,
)
from app.llm.base import LLMError
from app.models.chat import (
    ChatRequest,
    ChatResponse,
    ChatStartRequest,
    ConversationList,
    ConversationListItem,
    ConversationMessage,
    ConversationSnapshot,
    StatusUpdateRequest,
)
from app.models.conversation import RequestStatus
from app.services.categories_service import CategoriesUnavailableError
from app.services.chat_service import (
    ChatService,
    ConfirmedConversationError,
    ConversationNotFoundError,
    ConversationOwnershipError,
    InvalidStatusTransitionError,
    PayloadVersionMismatchError,
    to_budget_info,
    to_pricing_info,
    to_service_data,
)
from app.services.rate_limiter import RateLimitExceeded
from app.services.request_summary import build_request_summary


router = APIRouter()

logger = logging.getLogger(__name__)


def get_chat_service(request: Request) -> ChatService:
    return request.app.state.container.chat_service


def _error(
    status: int,
    code: str,
    message: str,
    headers: dict | None = None,
) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={
            "code": code,
            "message": message,
        },
        headers=headers,
    )


def _status_value(status: RequestStatus | str) -> str:
    """Return the serialized enum value safely."""
    return status.value if isinstance(status, RequestStatus) else str(status)


# =====================================================================
# CHAT
# =====================================================================

async def _run(call):
    """Run a chat-service call and map domain errors to HTTP errors."""

    try:
        return await call()

    except RateLimitExceeded as exc:
        raise _error(
            429,
            "RATE_LIMITED",
            "Too many messages. Please slow down.",
            {"Retry-After": str(exc.retry_after)},
        )

    except ConversationNotFoundError:
        raise _error(
            404,
            "CONVERSATION_NOT_FOUND",
            "Conversation not found.",
        )

    except ConversationOwnershipError:
        raise _error(
            403,
            "CONVERSATION_FORBIDDEN",
            "This conversation belongs to another user.",
        )

    except ConfirmedConversationError:
        raise _error(
            409,
            "REQUEST_ALREADY_CONFIRMED",
            "الطلب تم تأكيده بالفعل وفي انتظار تسجيله. لا يمكن تعديله حاليًا.",
        )

    except CategoriesUnavailableError:
        raise _error(
            503,
            "CATEGORIES_UNAVAILABLE",
            "الخدمة مش متاحة دلوقتي، جرب كمان شوية.",
        )

    except LLMError:
        raise _error(
            503,
            "AI_UNAVAILABLE",
            "المساعد مش متاح دلوقتي، جرب كمان شوية.",
        )

    except HTTPException:
        raise

    except Exception:
        logger.exception("Chat processing failed")

        raise _error(
            500,
            "INTERNAL_ERROR",
            "An error occurred while processing your message.",
        )


def _to_chat_response(outcome) -> ChatResponse:
    state = outcome.state
    pricing = outcome.pricing

    summary = (
        build_request_summary(
            outcome.payload,
            pricing,
            state.data.category_name,
            # Buttons only while the customer can still decide.
            actions=(
                None
                if state.status == RequestStatus.READY_FOR_REVIEW
                else []
            ),
        )
        if outcome.payload is not None
        else None
    )

    return ChatResponse(
        reply=outcome.reply,
        conversation_id=state.conversation_id,
        message_id=outcome.message_id,
        created_at=outcome.created_at,
        status=state.status,
        service_data=to_service_data(
            state.data,
            pricing,
        ),
        missing_fields=outcome.missing_fields,
        request_ready=outcome.payload is not None,
        emit_ready_event=outcome.emit_ready_event,
        idempotency_key=outcome.idempotency_key,
        request_payload=outcome.payload,
        pricing=to_pricing_info(pricing),
        budget=to_budget_info(
            state.data,
            outcome.budget_comparison,
        ),
        needs_service_choice=state.awaiting_choice,
        service_options=state.service_options,
        request_summary=summary,
        suggested_replies=outcome.suggested_replies,
        confirm_requested=outcome.confirm_requested,
        resumed=outcome.resumed,
    )


@router.post(
    "/chat/start",
    response_model=ChatResponse,
    dependencies=[Depends(verify_ai_api_key)],
)
async def start_chat(
    request: ChatStartRequest,
    service: ChatService = Depends(get_chat_service),
):
    """Open the chat screen.

    New conversation: returns the automatic welcome message (stored as the
    first assistant message) plus tappable `suggestedReplies`.
    Existing `conversationId` (same user): resumes it, nothing is added.
    """

    outcome = await _run(
        lambda: service.start_conversation(
            conversation_id=request.conversation_id,
            user_id=request.user_id,
        )
    )

    return _to_chat_response(outcome)


@router.post(
    "/chat",
    response_model=ChatResponse,
    dependencies=[Depends(verify_ai_api_key)],
)
async def chat(
    request: ChatRequest,
    service: ChatService = Depends(get_chat_service),
):
    """Process one customer turn: free text (`message`) or a button
    (`action`: confirm | edit | cancel)."""

    if request.action is not None:
        outcome = await _run(
            lambda: service.handle_action(
                action=request.action,
                conversation_id=request.conversation_id,
                user_id=request.user_id,
            )
        )
    else:
        outcome = await _run(
            lambda: service.handle_message(
                message=request.message,
                conversation_id=request.conversation_id,
                user_id=request.user_id,
            )
        )

    return _to_chat_response(outcome)


# =====================================================================
# LIST CONVERSATIONS (resume any time)
# =====================================================================

@router.get(
    "/conversations",
    response_model=ConversationList,
    dependencies=[Depends(verify_ai_api_key)],
)
async def list_conversations(
    user_id: str = Query(..., alias="userId", min_length=1, max_length=100),
    limit: int = Query(default=20, ge=1, le=50),
    service: ChatService = Depends(get_chat_service),
):
    """Conversations of one user, newest activity first (no payloads)."""

    user_id = user_id.strip()

    if not user_id:
        raise _error(422, "INVALID_USER_ID", "userId must not be empty.")

    items = await service.list_conversations(user_id, limit)

    return ConversationList(
        conversations=[
            ConversationListItem(
                conversation_id=i.conversation_id,
                status=i.status,
                service_name=i.service_name,
                last_message=i.last_message,
                created_at=i.created_at,
                updated_at=i.updated_at,
            )
            for i in items
        ]
    )


# =====================================================================
# RESTORE CONVERSATION
# =====================================================================

@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationSnapshot,
    dependencies=[Depends(verify_ai_api_key)],
)
async def get_conversation(
    conversation_id: str,
    user_id: str = Query(
        ...,
        alias="userId",
        min_length=1,
        max_length=100,
    ),
    limit: int = Query(
        default=50,
        ge=1,
        le=100,
    ),
    service: ChatService = Depends(get_chat_service),
):
    """Restore a conversation after reconnect or app restart."""

    user_id = user_id.strip()

    if not user_id:
        raise _error(
            422,
            "INVALID_USER_ID",
            "userId must not be empty.",
        )

    try:
        snapshot = await service.snapshot(
            conversation_id,
            user_id,
        )

    except ConversationNotFoundError:
        raise _error(
            404,
            "CONVERSATION_NOT_FOUND",
            "Conversation not found.",
        )

    except ConversationOwnershipError:
        raise _error(
            403,
            "CONVERSATION_FORBIDDEN",
            "This conversation belongs to another user.",
        )

    except CategoriesUnavailableError:
        raise _error(
            503,
            "CATEGORIES_UNAVAILABLE",
            "الخدمة مش متاحة دلوقتي، جرب كمان شوية.",
        )

    state = snapshot["state"]
    pricing = snapshot["pricing"]
    payload = snapshot["payload"]

    return ConversationSnapshot(
        conversation_id=state.conversation_id,
        status=state.status,
        version=state.version,
        service_data=to_service_data(
            state.data,
            pricing,
        ),
        missing_fields=snapshot["missing"],
        request_ready=payload is not None,
        idempotency_key=(
            f"{state.conversation_id}:v{state.version}"
            if payload is not None
            else None
        ),
        request_payload=payload,
        request_summary=(
            build_request_summary(
                payload,
                pricing,
                state.data.category_name,
                actions=(
                    None
                    if state.status == RequestStatus.READY_FOR_REVIEW
                    else []
                ),
            )
            if payload is not None
            else None
        ),
        pricing=to_pricing_info(pricing),
        budget=to_budget_info(
            state.data,
            snapshot["budget"],
        ),
        messages=[
            ConversationMessage(
                message_id=turn.message_id,
                role=turn.role,
                content=turn.content,
                created_at=turn.created_at,
            )
            for turn in state.history[-limit:]
        ],
        created_at=state.created_at,
        updated_at=state.updated_at,
    )


# =====================================================================
# CONVERSATION STATUS CALLBACK
# =====================================================================

@router.post(
    "/conversations/{conversation_id}/status",
    dependencies=[Depends(verify_backend_callback_key)],
)
async def update_status(
    conversation_id: str,
    body: StatusUpdateRequest,
    service: ChatService = Depends(get_chat_service),
):
    """
    Called by the MAIN BACKEND when:
    - Customer confirms the request.
    - Customer cancels the request.
    - The service request has actually been created.

    `idempotencyKey` (optional but recommended for CONFIRMED/SUBMITTED)
    must equal the key of the payload the backend used.
    Repeating the current status is accepted (idempotent 200).
    """

    try:
        # Convert explicitly because Pydantic may return the enum value
        # as a plain string when use_enum_values=True.
        new_status = RequestStatus(body.status)

        state = await service.update_status(
            conversation_id,
            body.user_id,
            new_status,
            idempotency_key=body.idempotency_key,
        )

    except ConversationNotFoundError:
        raise _error(
            404,
            "CONVERSATION_NOT_FOUND",
            "Conversation not found.",
        )

    except ConversationOwnershipError:
        raise _error(
            403,
            "CONVERSATION_FORBIDDEN",
            "This conversation belongs to another user.",
        )

    except PayloadVersionMismatchError as exc:
        # The customer edited the request after the payload the backend
        # used was issued. The backend must re-fetch the conversation and
        # show the new review screen instead of submitting the old one.
        raise HTTPException(
            status_code=409,
            detail={
                "code": "PAYLOAD_VERSION_MISMATCH",
                "message": (
                    "The request changed after this payload version "
                    "was issued."
                ),
                "currentIdempotencyKey": exc.current,
            },
        )

    except InvalidStatusTransitionError as exc:
        raise _error(
            409,
            "INVALID_STATUS_TRANSITION",
            str(exc),
        )

    return JSONResponse(
        content={
            "conversationId": state.conversation_id,
            "status": _status_value(state.status),
        }
    )
