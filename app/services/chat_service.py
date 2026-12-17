
"""Conversation orchestrator.

Division of responsibility:
  LLM     -> understands Egyptian Arabic, extracts INPUTS, proposes a reply.
  Python  -> validates everything, owns state, price, readiness and lifecycle.

All monetary values are EGP. Gemini never calculates prices.
"""

import hashlib
import json
import logging
import math
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from app.core.config import Settings
from app.core.logging import log_ctx
from app.llm.base import LLMProvider
from app.models.chat import (
    BudgetInfo,
    PayloadPricing,
    PricingInfo,
    RequestPayload,
    ServiceData,
)
from app.models.conversation import (
    ALLOWED_TRANSITIONS,
    TERMINAL_STATUSES,
    ChatTurn,
    ConversationState,
    RequestData,
    RequestStatus,
    Source,
    utcnow,
)
from app.services import replies
from app.services.categories_service import (
    CategoriesService,
    CategoriesUnavailableError,
)
from app.services.conversation_store import ConversationStore
from app.services.extraction import LLMExtraction, run_extraction
from app.services.pricing.catalog import category_names_from_backend
from app.services.pricing.engine import (
    PricingEngine,
    PricingResult,
)
from app.services.pricing.money import (
    compare_budget,
    normalize_budget,
)
from app.services.prompting import SYSTEM_PROMPT, build_user_prompt
from app.services.rate_limiter import SlidingWindowRateLimiter


logger = logging.getLogger(__name__)

MAX_SERVICE_NAME = 120
MAX_TITLE = 80
MAX_ADDRESS = 300
MAX_DESCRIPTION = 1000


class ConversationOwnershipError(Exception):
    """Conversation belongs to a different user."""


class ConfirmedConversationError(Exception):
    """A confirmed request cannot be modified by chat messages."""


class ConversationNotFoundError(Exception):
    pass


class InvalidStatusTransitionError(Exception):
    pass


class PayloadVersionMismatchError(Exception):
    """The callback refers to a payload version that is no longer current."""

    def __init__(self, provided: str, current: str):
        super().__init__(f"{provided} != {current}")
        self.provided = provided
        self.current = current


@dataclass
class ChatOutcome:
    reply: str
    state: ConversationState
    message_id: str
    created_at: datetime
    missing_fields: list[str]
    pricing: PricingResult
    budget_comparison: str
    payload: RequestPayload | None = None
    emit_ready_event: bool = False
    idempotency_key: str | None = None

    confirm_requested: bool = False
    resumed: bool = False
    suggested_replies: list[str] = field(default_factory=list)


ACTION_LABELS = {
    "confirm": "تأكيد الطلب",
    "edit": "تعديل البيانات",
    "cancel": "إلغاء الطلب",
}


def _clip(value: str | None, limit: int) -> str | None:
    if value is None:
        return None

    value = " ".join(value.split())
    return value[:limit] if value else None


def _decimal_to_float(value: Decimal | None) -> float | None:
    if value is None:
        return None

    return float(value)


class ChatService:
    def __init__(
        self,
        *,
        llm: LLMProvider,
        categories: CategoriesService,
        pricing: PricingEngine,
        store: ConversationStore,
        rate_limiter: SlidingWindowRateLimiter,
        settings: Settings,
    ):
        self._llm = llm
        self._categories = categories
        self._pricing = pricing
        self._store = store
        self._limiter = rate_limiter
        self._settings = settings

    # ================================================================ public

    async def handle_message(
        self,
        *,
        message: str,
        conversation_id: str | None,
        user_id: str | None,
    ) -> ChatOutcome:
        conversation_id = conversation_id or str(uuid.uuid4())

        self._limiter.check(user_id or conversation_id)

        async with self._store.lock(conversation_id):
            state = await self._store.get(conversation_id)

            if state is None:
                state = ConversationState(
                    conversation_id=conversation_id,
                    user_id=user_id,
                )

            self._check_owner(state, user_id)

            # A confirmed request is locked. Only the main backend may
            # move it to SUBMITTED or CANCELLED through the callback.
            if state.status == RequestStatus.CONFIRMED:
                raise ConfirmedConversationError(
                    "A confirmed request cannot be modified."
                )

            # A submitted or cancelled request is never mutated.
            # A new message starts a new request.
            if state.status in TERMINAL_STATUSES:
                self._reset_request(state)

            categories = await self._categories.get()
            cats = {
                str(category["id"]): category
                for category in categories
            }

            self._drop_unknown_category(state.data, cats)
            self._drop_mismatched_pricing_service(state.data, cats)

            current_pricing = self._estimate(state.data, cats)

            hint_inputs = [
                item
                for item in current_pricing.missing_inputs
                if (
                    self._settings.REQUIRE_PRICE_FOR_READY
                    or item not in state.data.pricing_inputs_asked
                )
            ]

            prompt = build_user_prompt(
                message=message,
                state=state,
                categories=categories,
                pricing_services=self._pricing.catalog.services_for_prompt(),
                pricing_missing_inputs=hint_inputs,
                history_limit=min(
                    10,
                    self._settings.MAX_HISTORY_MESSAGES,
                ),
            )

            extraction = await run_extraction(
                self._llm,
                system=SYSTEM_PROMPT,
                user=prompt,
            )

            previous_status = state.status

            outcome = self._apply(
                state,
                extraction,
                cats,
                previous_status,
                asked_pricing_inputs=hint_inputs,
            )

            self._append_history(state, message, outcome)

            await self._store.save(state)

        log_ctx(
            logger,
            logging.INFO,
            "message handled",
            conversation_id=conversation_id,
            status=state.status.value,
            intent=extraction.intent,
            ready=outcome.payload is not None,
            emit=outcome.emit_ready_event,
            pricing=outcome.pricing.status.value,
        )

        return outcome

    # ----------------------------------------------------- start / resume

    async def start_conversation(
        self,
        *,
        conversation_id: str | None,
        user_id: str | None,
    ) -> ChatOutcome:
        """Open the chat screen.

        New conversation: create it, store the welcome message as the first
        assistant turn and return it. Existing conversation (same
        conversationId, same owner): resume it without adding messages.
        """
        conversation_id = conversation_id or str(uuid.uuid4())

        self._limiter.check(user_id or conversation_id)

        async with self._store.lock(conversation_id):
            state = await self._store.get(conversation_id)
            resumed = state is not None

            if state is None:
                state = ConversationState(
                    conversation_id=conversation_id,
                    user_id=user_id,
                )

            previous_owner = state.user_id
            self._check_owner(state, user_id)

            # Greeting must work even if the main backend is down.
            try:
                categories = await self._categories.get()
            except CategoriesUnavailableError:
                categories = []

            cats = {str(c["id"]): c for c in categories}

            now = utcnow()
            message_id = str(uuid.uuid4())

            payload = None
            key = None
            suggested: list[str] = []

            if cats:
                self._drop_unknown_category(state.data, cats)
                self._drop_mismatched_pricing_service(state.data, cats)

            pricing = self._estimate(state.data, cats)
            missing = self._missing_fields(state, pricing)

            if not resumed:
                reply = replies.START_GREETING
                suggested = self._quick_replies(categories)

            elif state.status == RequestStatus.READY_FOR_REVIEW:
                reply = replies.RESUME_READY_REPLY

                if cats and not missing:
                    payload = self.build_payload(state.data, pricing)
                    key = f"{state.conversation_id}:v{state.version}"

            elif state.status == RequestStatus.CONFIRMED:
                reply = replies.RESUME_CONFIRMED_REPLY

                # Show the (read-only) summary of what was confirmed.
                if cats and not missing:
                    payload = self.build_payload(state.data, pricing)
                    key = f"{state.conversation_id}:v{state.version}"

            elif state.status in TERMINAL_STATUSES:
                reply = replies.RESUME_TERMINAL_REPLY
                suggested = self._quick_replies(categories)

            else:
                reply = replies.RESUME_COLLECTING_REPLY

            outcome = ChatOutcome(
                reply=reply,
                state=state,
                message_id=message_id,
                created_at=now,
                missing_fields=missing,
                pricing=pricing,
                budget_comparison=self._budget_comparison(
                    state.data,
                    pricing,
                ),
                payload=payload,
                emit_ready_event=False,
                idempotency_key=key,
                resumed=resumed,
                suggested_replies=suggested,
            )

            if not resumed:
                state.history.append(
                    ChatTurn(
                        message_id=message_id,
                        role="assistant",
                        content=reply,
                        created_at=now,
                    )
                )
                await self._store.save(state)

            elif state.user_id != previous_owner:
                await self._store.save(state)

        log_ctx(
            logger,
            logging.INFO,
            "conversation started",
            conversation_id=conversation_id,
            status=state.status.value,
            resumed=resumed,
        )

        return outcome

    def _quick_replies(self, categories: list[dict]) -> list[str]:
        """Tappable starters built from the categories the backend really has."""
        names: list[str] = []

        for category in categories:
            backend_names = category_names_from_backend(category)

            for service in self._pricing.catalog.services:
                if self._pricing.service_in_category(service, backend_names):
                    if service.category_ar not in names:
                        names.append(service.category_ar)
                    break

        return [f"محتاج فني {name}" for name in names[:6]]

    # --------------------------------------------------------- buttons

    async def handle_action(
        self,
        *,
        action: str,
        conversation_id: str | None,
        user_id: str | None,
    ) -> ChatOutcome:
        """A button pressed on the Request Summary: confirm | edit | cancel.

        Python NEVER confirms by itself. `confirm` only sets
        `confirm_requested`; the Main Backend then performs its own
        confirmation (callback CONFIRMED) and creates the real request.
        """
        if not conversation_id:
            raise ConversationNotFoundError("missing conversationId")

        self._limiter.check(user_id or conversation_id)

        async with self._store.lock(conversation_id):
            state = await self._store.get(conversation_id)

            if state is None:
                raise ConversationNotFoundError(conversation_id)

            self._check_owner(state, user_id)

            categories = await self._categories.get()
            cats = {str(c["id"]): c for c in categories}

            self._drop_unknown_category(state.data, cats)
            self._drop_mismatched_pricing_service(state.data, cats)

            pricing = self._estimate(state.data, cats)
            missing = self._missing_fields(state, pricing)

            status = state.status
            payload = None
            key = None
            confirm_requested = False
            suggested: list[str] = []

            ready = (
                status == RequestStatus.READY_FOR_REVIEW and not missing
            )

            if ready:
                payload = self.build_payload(state.data, pricing)
                key = f"{state.conversation_id}:v{state.version}"

            if status == RequestStatus.CONFIRMED:
                if action != "confirm":
                    raise ConfirmedConversationError(
                        "A confirmed request cannot be modified."
                    )

                reply = replies.ALREADY_CONFIRMED_REPLY

            elif status in TERMINAL_STATUSES:
                reply = replies.NO_ACTIVE_REQUEST_REPLY
                payload = key = None

            elif action == "cancel":
                state.status = RequestStatus.CANCELLED
                state.awaiting_choice = False
                state.service_options = []
                state.payload_hash = None
                state.last_emitted_key = None
                reply = replies.CANCEL_REPLY
                payload = key = None

            elif action == "confirm":
                if ready:
                    confirm_requested = True
                    reply = replies.CONFIRM_ACK_REPLY
                else:
                    reply = replies.CONFIRM_NOT_READY_REPLY

            else:  # edit
                reply = replies.EDIT_PROMPT_REPLY
                suggested = list(replies.EDIT_QUICK_REPLIES)

            outcome = ChatOutcome(
                reply=reply,
                state=state,
                message_id=str(uuid.uuid4()),
                created_at=utcnow(),
                missing_fields=missing,
                pricing=pricing,
                budget_comparison=self._budget_comparison(
                    state.data,
                    pricing,
                ),
                payload=payload,
                emit_ready_event=False,
                idempotency_key=key,
                confirm_requested=confirm_requested,
                suggested_replies=suggested,
            )

            self._append_history(state, ACTION_LABELS[action], outcome)
            await self._store.save(state)

        log_ctx(
            logger,
            logging.INFO,
            "action handled",
            conversation_id=conversation_id,
            status=state.status.value,
            action=action,
            confirm_requested=confirm_requested,
        )

        return outcome

    async def get_state(
        self,
        conversation_id: str,
        user_id: str | None,
    ) -> ConversationState:
        """Get a conversation safely and persist first-time owner binding."""

        async with self._store.lock(conversation_id):
            state = await self._store.get(conversation_id)

            if state is None:
                raise ConversationNotFoundError(conversation_id)

            previous_owner = state.user_id
            self._check_owner(state, user_id)

            # The store returns a deep copy. Persist the owner binding
            # so it is not lost when this method returns.
            if state.user_id != previous_owner:
                await self._store.save(state)

            return state

    async def snapshot(
        self,
        conversation_id: str,
        user_id: str | None,
    ) -> dict:
        """Everything needed to restore a conversation screen."""

        async with self._store.lock(conversation_id):
            state = await self._store.get(conversation_id)

            if state is None:
                raise ConversationNotFoundError(conversation_id)

            previous_owner = state.user_id
            self._check_owner(state, user_id)

            if state.user_id != previous_owner:
                await self._store.save(state)

        categories = await self._categories.get()
        cats = {
            str(category["id"]): category
            for category in categories
        }

        self._drop_unknown_category(state.data, cats)
        self._drop_mismatched_pricing_service(state.data, cats)

        pricing = self._estimate(state.data, cats)
        missing = self._missing_fields(state, pricing)

        # Keep the payload available after customer confirmation.
        # Main Backend needs it to create the service request.
        payload_available = state.status in {
            RequestStatus.READY_FOR_REVIEW,
            RequestStatus.CONFIRMED,
        }

        return {
            "state": state,
            "pricing": pricing,
            "missing": missing,
            "payload": (
                self.build_payload(state.data, pricing)
                if payload_available and not missing
                else None
            ),
            "budget": self._budget_comparison(state.data, pricing),
        }

    async def list_conversations(
        self,
        user_id: str,
        limit: int = 20,
    ):
        """Conversations of ONE user, most recently active first."""
        return await self._store.list_for_user(user_id, limit)

    async def update_status(
        self,
        conversation_id: str,
        user_id: str | None,
        new_status: RequestStatus,
        idempotency_key: str | None = None,
    ) -> ConversationState:
        async with self._store.lock(conversation_id):
            state = await self._store.get(conversation_id)

            if state is None:
                raise ConversationNotFoundError(conversation_id)

            previous_owner = state.user_id
            self._check_owner(state, user_id)
            owner_was_bound = state.user_id != previous_owner

            # Confirmation/submission must refer to the payload version the
            # Main Backend actually used. The customer may have edited the
            # request after `request:ready` was sent.
            if (
                idempotency_key is not None
                and new_status
                in {RequestStatus.CONFIRMED, RequestStatus.SUBMITTED}
            ):
                current_key = f"{state.conversation_id}:v{state.version}"

                if idempotency_key != current_key:
                    raise PayloadVersionMismatchError(
                        idempotency_key,
                        current_key,
                    )

            if new_status == state.status:
                if owner_was_bound:
                    await self._store.save(state)

                return state

            if new_status not in ALLOWED_TRANSITIONS[state.status]:
                raise InvalidStatusTransitionError(
                    f"{state.status} -> {new_status}"
                )

            state.status = new_status
            await self._store.save(state)

        log_ctx(
            logger,
            logging.INFO,
            "status updated",
            conversation_id=conversation_id,
            status=new_status.value,
        )

        return state

    # ============================================================== internals

    @staticmethod
    def _check_owner(
        state: ConversationState,
        user_id: str | None,
    ) -> None:
        if state.user_id is None:
            if user_id:
                state.user_id = user_id
            return

        if user_id != state.user_id:
            raise ConversationOwnershipError(state.conversation_id)

    @staticmethod
    def _reset_request(state: ConversationState) -> None:
        """Start a new request without deleting conversation history."""

        state.data = RequestData()
        state.status = RequestStatus.NEW
        state.awaiting_choice = False
        state.service_options = []
        state.payload_hash = None
        state.last_emitted_key = None

        # Keep version monotonic so old idempotency keys are not reused.

    @staticmethod
    def _reset_for_problem_selection(state: ConversationState) -> None:
        """Start a fresh request, preserving only the customer's address.

        A multiple-problems message means the customer must choose which
        independent request to work on first.

        Budget and all service-specific information belong to the previous
        request and must not leak into the newly selected request.
        """

        old_data = state.data

        address = (
            old_data.address
            if old_data.provenance.get("address") == Source.CUSTOMER.value
            else None
        )

        provenance = {}

        if address:
            provenance["address"] = Source.CUSTOMER.value

        # Do not preserve the previous budget, even if customer-provided.
        # It belongs to the previous service request.
        state.data = RequestData(
            address=address,
            provenance=provenance,
        )

        state.status = RequestStatus.NEEDS_CLARIFICATION
        state.payload_hash = None
        state.last_emitted_key = None

        # Keep the version monotonic. The next ready payload will receive
        # a new version even if its content matches an older request.

    @staticmethod
    def _drop_unknown_category(
        data: RequestData,
        cats: dict[str, dict],
    ) -> None:
        """Remove stale category/service selections no longer in backend."""

        if not data.category_id or data.category_id in cats:
            return

        data.category_id = None
        data.category_name = None

        data.service_name = None
        data.title = None
        data.pricing_service_key = None
        data.quantity = None
        data.complexity = None
        data.pricing_inputs_asked = []
        data.description_sufficient = False
        data.description_clarifications = 0

        for field_name in (
            "category_id",
            "category_name",
            "service_name",
            "title",
            "pricing_service_key",
            "quantity",
            "complexity",
        ):
            data.provenance.pop(field_name, None)

    @staticmethod
    def _normalize_category_name(value: str | None) -> str:
        if not value:
            return ""

        return " ".join(str(value).strip().casefold().split())

    def _service_matches_category(
        self,
        service_key: str,
        category_id: str | None,
        cats: dict[str, dict],
    ) -> bool:
        """Return True only when a pricing service belongs to the backend category."""

        if not category_id:
            return False

        backend_category = cats.get(category_id)

        if not backend_category:
            return False

        service = self._pricing.catalog.get_service(service_key)

        if service is None:
            return False

        backend_names = {
            self._normalize_category_name(name)
            for name in category_names_from_backend(backend_category)
        }

        service_names = {
            self._normalize_category_name(service.category_key),
            self._normalize_category_name(service.category_ar),
        }

        backend_names.discard("")
        service_names.discard("")

        return bool(backend_names.intersection(service_names))

    def _drop_mismatched_pricing_service(
        self,
        data: RequestData,
        cats: dict[str, dict],
    ) -> None:
        """Clear a stored pricing service if it no longer matches the category."""

        if not data.pricing_service_key:
            return

        if self._service_matches_category(
            data.pricing_service_key,
            data.category_id,
            cats,
        ):
            return

        data.pricing_service_key = None
        data.quantity = None
        data.complexity = None
        data.pricing_inputs_asked = []

        for field_name in (
            "pricing_service_key",
            "quantity",
            "complexity",
        ):
            data.provenance.pop(field_name, None)

    def _estimate(
        self,
        data: RequestData,
        cats: dict[str, dict],
    ) -> PricingResult:
        category = cats.get(data.category_id or "")

        names = (
            category_names_from_backend(category)
            if category
            else []
        )

        return self._pricing.estimate(
            backend_category_names=names,
            service_key=data.pricing_service_key,
            quantity=data.quantity,
            complexity=data.complexity,
        )

    @staticmethod
    def _budget_comparison(
        data: RequestData,
        pricing: PricingResult,
    ) -> str:
        return compare_budget(
            pricing.min_egp,
            pricing.max_egp,
            data.budget_min_egp,
            data.budget_max_egp,
        )

    # ---------------------------------------------------------------- apply

    def _apply(
        self,
        state: ConversationState,
        ex: LLMExtraction,
        cats: dict[str, dict],
        previous_status: RequestStatus,
        asked_pricing_inputs: list[str] | None = None,
    ) -> ChatOutcome:
        data = state.data
        asked_pricing_inputs = asked_pricing_inputs or []

        message_id = str(uuid.uuid4())
        now = utcnow()

        def finish(
            reply: str,
            *,
            pricing: PricingResult | None = None,
            payload: RequestPayload | None = None,
            emit: bool = False,
            key: str | None = None,
            missing: list[str] | None = None,
        ) -> ChatOutcome:
            current_pricing = pricing or self._estimate(data, cats)

            return ChatOutcome(
                reply=reply,
                state=state,
                message_id=message_id,
                created_at=now,
                missing_fields=(
                    missing
                    if missing is not None
                    else self._missing_fields(state, current_pricing)
                ),
                pricing=current_pricing,
                budget_comparison=self._budget_comparison(
                    data,
                    current_pricing,
                ),
                payload=payload,
                emit_ready_event=emit,
                idempotency_key=key,
            )

        # ---- cancel ------------------------------------------------------

        if ex.intent == "cancel" and self._has_data(data):
            state.status = RequestStatus.CANCELLED
            state.awaiting_choice = False
            state.service_options = []

            return finish(
                replies.CANCEL_REPLY,
                missing=[],
            )

        # ---- restart -----------------------------------------------------

        if ex.intent == "restart":
            self._reset_request(state)
            data = state.data

            if not self._extraction_has_info(ex):
                return finish(
                    replies.RESTART_REPLY,
                    missing=[],
                )

        # ---- several problems -------------------------------------------

        if (
            ex.intent == "multiple_problems"
            and len(ex.problem_options) >= 2
        ):
            # A new choice means a new service request. Do not carry
            # service-specific fields from the previously prepared request.
            self._reset_for_problem_selection(state)

            # Refresh the local reference because state.data was replaced.
            data = state.data

            state.awaiting_choice = True
            state.service_options = ex.problem_options[:4]

            reply = replies.guard_reply(ex.reply, [])

            if reply == replies.GENERIC_REPLY:
                reply = replies.choice_question(state.service_options)

            return finish(
                reply,
                missing=["category_id", "service_name", "description"],
            )

        # ---- normal path -------------------------------------------------

        state.awaiting_choice = False
        state.service_options = []

        self._merge(data, ex, cats)

        pricing = self._estimate(data, cats)

        # Optional pricing inputs may be requested from the customer,
        # but they must not block request readiness.
        if not self._settings.REQUIRE_PRICE_FOR_READY:
            for input_name in asked_pricing_inputs:
                if (
                    input_name in pricing.missing_inputs
                    and input_name not in data.pricing_inputs_asked
                ):
                    data.pricing_inputs_asked.append(input_name)

        missing = self._missing_fields(state, pricing)

        state.status = self._compute_status(state, missing)

        # Leaving READY because the customer changed information
        # invalidates the old payload.
        if (
            previous_status == RequestStatus.READY_FOR_REVIEW
            and state.status != RequestStatus.READY_FOR_REVIEW
        ):
            state.payload_hash = None
            state.last_emitted_key = None

        # ---- READY_FOR_REVIEW -------------------------------------------

        if state.status == RequestStatus.READY_FOR_REVIEW:
            payload = self.build_payload(data, pricing)

            key, emit = self._register_payload(
                state,
                payload,
            )

            comparison = self._budget_comparison(data, pricing)

            if emit:
                reply = replies.build_review_reply(
                    data,
                    pricing,
                    comparison,
                )
            elif ex.intent == "confirm":
                reply = replies.REVIEW_CONFIRM_HINT
            else:
                reply = (
                    replies.guard_reply(ex.reply, [])
                    if ex.reply
                    else replies.REVIEW_REMINDER
                )

                if reply == replies.GENERIC_REPLY:
                    reply = replies.REVIEW_REMINDER

            return finish(
                reply,
                pricing=pricing,
                payload=payload,
                emit=emit,
                key=key,
                missing=[],
            )

        # ---- still collecting -------------------------------------------

        if (
            state.status == RequestStatus.NEW
            and ex.intent == "greeting"
            and not ex.reply
        ):
            return finish(
                replies.GREETING_REPLY,
                pricing=pricing,
                missing=missing,
            )

        reply = replies.guard_reply(
            ex.reply,
            missing,
        )

        return finish(
            reply,
            pricing=pricing,
            missing=missing,
        )

    # ---------------------------------------------------------------- merge

    def _merge(
        self,
        data: RequestData,
        ex: LLMExtraction,
        cats: dict[str, dict],
    ) -> None:
        prov = data.provenance

        inferred = {
            field.strip().lower()
            for field in ex.inferred_fields
        }

        new_cat = (
            ex.category_id
            if ex.category_id and ex.category_id in cats
            else None
        )

        effective_category_id = new_cat or data.category_id

        candidate_service_key = (
            ex.pricing_service_key
            if (
                ex.pricing_service_key
                and self._service_matches_category(
                    ex.pricing_service_key,
                    effective_category_id,
                    cats,
                )
            )
            else None
        )

        category_changed = bool(
            new_cat
            and data.category_id
            and new_cat != data.category_id
        )

        service_changed = bool(
            candidate_service_key
            and data.pricing_service_key
            and candidate_service_key != data.pricing_service_key
        )

        if category_changed:
            data.service_name = None
            data.title = None
            data.description = None
            data.description_sufficient = False
            data.description_clarifications = 0

            data.pricing_service_key = None
            data.quantity = None
            data.complexity = None

            data.pricing_inputs_asked = []

            for field_name in (
                "service_name",
                "title",
                "description",
                "description_sufficient",
                "pricing_service_key",
                "quantity",
                "complexity",
            ):
                prov.pop(field_name, None)

        elif service_changed:
            data.quantity = None
            data.complexity = None
            data.pricing_inputs_asked = []

            prov.pop("quantity", None)
            prov.pop("complexity", None)

        if new_cat:
            data.category_id = new_cat
            data.category_name = cats[new_cat].get("name")

            prov["category_id"] = Source.AI_INFERRED.value
            prov["category_name"] = Source.BACKEND.value

        previous_description = data.description

        for attr, limit in (
            ("service_name", MAX_SERVICE_NAME),
            ("title", MAX_TITLE),
            ("description", MAX_DESCRIPTION),
        ):
            value = _clip(
                getattr(ex, attr),
                limit,
            )

            if value:
                setattr(data, attr, value)

                if attr in inferred or attr == "title":
                    source = Source.AI_INFERRED
                else:
                    source = Source.CUSTOMER

                prov[attr] = source.value

        # Address is accepted only when the customer stated it.
        address = _clip(
            ex.address,
            MAX_ADDRESS,
        )

        if address and "address" not in inferred:
            data.address = address
            prov["address"] = Source.CUSTOMER.value

        if data.description != previous_description:
            data.description_sufficient = bool(
                ex.description_sufficient
            )
        elif ex.description_sufficient is not None:
            data.description_sufficient = ex.description_sufficient

        data.description_sufficient = (
            data.description_sufficient
            and bool(data.description)
        )

        self._apply_description_policy(data, ex)

        # Pricing inputs only; never accept prices from Gemini.

        if candidate_service_key:
            data.pricing_service_key = candidate_service_key
            prov["pricing_service_key"] = Source.AI_INFERRED.value

        if (
            ex.quantity is not None
            and math.isfinite(ex.quantity)
            and ex.quantity > 0
        ):
            data.quantity = ex.quantity
            prov["quantity"] = (
                Source.AI_INFERRED.value
                if "quantity" in inferred
                else Source.CUSTOMER.value
            )

        if ex.complexity:
            data.complexity = ex.complexity

            prov["complexity"] = (
                Source.AI_INFERRED.value
                if "complexity" in inferred
                else Source.CUSTOMER.value
            )

        # Customer budget in EGP.

        if (
            ex.budget_min_egp is not None
            or ex.budget_max_egp is not None
        ):
            low, high = normalize_budget(
                ex.budget_min_egp,
                ex.budget_max_egp,
            )

            if low is not None or high is not None:
                data.budget_min_egp = _decimal_to_float(low)
                data.budget_max_egp = _decimal_to_float(high)

                prov["budget"] = Source.CUSTOMER.value

        if not data.title and data.service_name:
            data.title = _clip(
                data.service_name,
                MAX_TITLE,
            )

            prov["title"] = Source.SYSTEM.value

    def _apply_description_policy(
        self,
        data: RequestData,
        ex: LLMExtraction,
    ) -> None:
        """Python, not Gemini, has the final word on description readiness.

        - A description below the deterministic floor is never sufficient,
          whatever Gemini says.
        - Gemini may ask for more detail, but only
          MAX_DESCRIPTION_CLARIFICATIONS times per request. After that a
          description that meets the floor is accepted.
        """
        if not data.description:
            data.description_sufficient = False
            return

        text = " ".join(data.description.split())
        meets_floor = (
            len(text) >= self._settings.MIN_DESCRIPTION_CHARS
            and len(text.split()) >= 2
        )

        if not meets_floor:
            data.description_sufficient = False
            return

        if data.description_sufficient:
            return

        if ex.description_sufficient is False:
            data.description_clarifications += 1

        if (
            data.description_clarifications
            > self._settings.MAX_DESCRIPTION_CLARIFICATIONS
        ):
            data.description_sufficient = True
            data.provenance["description_sufficient"] = Source.SYSTEM.value

    # --------------------------------------------------------- readiness/status

    @staticmethod
    def _has_data(data: RequestData) -> bool:
        return any(
            [
                data.category_id,
                data.service_name,
                data.description,
                data.address,
            ]
        )

    @staticmethod
    def _extraction_has_info(ex: LLMExtraction) -> bool:
        return any(
            [
                ex.category_id,
                ex.service_name,
                ex.description,
                ex.address,
            ]
        )

    def _missing_fields(
        self,
        state: ConversationState,
        pricing: PricingResult,
    ) -> list[str]:
        data = state.data
        missing: list[str] = []

        if not data.category_id:
            missing.append("category_id")

        if not data.service_name:
            missing.append("service_name")

        if not data.description or not data.description_sufficient:
            missing.append("description")

        if not data.address:
            missing.append("address")

        if self._settings.REQUIRE_PRICE_FOR_READY:
            if not pricing.has_estimate:
                missing.append("price_estimate")

                for input_name in pricing.missing_inputs:
                    missing.append(
                        f"pricing_input:{input_name}"
                    )

        return missing

    @staticmethod
    def _compute_status(
        state: ConversationState,
        missing: list[str],
    ) -> RequestStatus:
        data = state.data

        if not missing:
            return RequestStatus.READY_FOR_REVIEW

        if not (
            data.category_id
            or data.service_name
            or data.description
            or data.address
        ):
            return RequestStatus.NEW

        if (
            not data.category_id
            and (data.description or data.service_name)
        ):
            return RequestStatus.NEEDS_CLARIFICATION

        return RequestStatus.COLLECTING_INFORMATION

    # --------------------------------------------------------------- payload

    @staticmethod
    def build_payload(
        data: RequestData,
        pricing: PricingResult,
    ) -> RequestPayload:
        has_estimate = pricing.has_estimate

        # Prefer the quantity the estimate was actually calculated with.
        quantity = (
            _decimal_to_float(pricing.quantity)
            if has_estimate and pricing.quantity is not None
            else data.quantity
        )

        return RequestPayload(
            service_name=data.service_name or "",
            category_id=data.category_id or "",
            title=data.title or data.service_name or "",
            address=data.address or "",
            description=data.description or "",
            min_price=(
                _decimal_to_float(pricing.min_egp)
                if has_estimate
                else None
            ),
            max_price=(
                _decimal_to_float(pricing.max_egp)
                if has_estimate
                else None
            ),
            currency="EGP",
            quantity=quantity,
            complexity=data.complexity,
            pricing=PayloadPricing(
                status=pricing.status.value,
                confidence=pricing.confidence.value,
                has_estimate=has_estimate,
                service_key=pricing.service_key,
                unit=pricing.unit,
                selected_variant=pricing.selected_variant,
                inspection_required=pricing.inspection_required,
                evidence_class=pricing.evidence_class,
                source_ref=pricing.source_ref,
                price_type=pricing.price_type,
                materials_included=pricing.materials_included,
                spare_parts_included=pricing.spare_parts_included,
                stale=pricing.stale,
                dataset_version=pricing.dataset_version,
                dataset_date=pricing.dataset_date,
                is_estimate_only=True,
            ),
        )

    @staticmethod
    def _register_payload(
        state: ConversationState,
        payload: RequestPayload,
    ) -> tuple[str, bool]:
        """A given payload version is announced exactly once."""

        digest = hashlib.sha256(
            json.dumps(
                # `stale` depends on the wall clock, not on the customer's
                # request, so it must not create a new payload version.
                payload.model_dump(
                    by_alias=True,
                    exclude={"pricing": {"stale"}},
                ),
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()

        if digest != state.payload_hash:
            state.payload_hash = digest
            state.version += 1

        key = f"{state.conversation_id}:v{state.version}"

        emit = state.last_emitted_key != key

        if emit:
            state.last_emitted_key = key

        return key, emit

    # --------------------------------------------------------------- history

    def _append_history(
        self,
        state: ConversationState,
        message: str,
        outcome: ChatOutcome,
    ) -> None:
        now = utcnow()

        state.history.append(
            ChatTurn(
                message_id=str(uuid.uuid4()),
                role="user",
                content=message,
                created_at=now,
            )
        )

        state.history.append(
            ChatTurn(
                message_id=outcome.message_id,
                role="assistant",
                content=outcome.reply,
                created_at=outcome.created_at,
            )
        )

        state.history = state.history[
            -self._settings.MAX_HISTORY_MESSAGES:
        ]


# ------------------------------------------------------------ response mapping

def to_service_data(
    data: RequestData,
    pricing: PricingResult,
) -> ServiceData:
    return ServiceData(
        service_name=data.service_name,
        category_id=data.category_id,
        category_name=data.category_name,
        address=data.address,
        description=data.description,
        min_price=(
            _decimal_to_float(pricing.min_egp)
            if pricing.has_estimate
            else None
        ),
        max_price=(
            _decimal_to_float(pricing.max_egp)
            if pricing.has_estimate
            else None
        ),
        currency="EGP",
    )


def to_pricing_info(p: PricingResult) -> PricingInfo:
    return PricingInfo(
        status=p.status.value,
        confidence=p.confidence.value,
        has_estimate=p.has_estimate,
        min_egp=_decimal_to_float(p.min_egp),
        max_egp=_decimal_to_float(p.max_egp),
        currency="EGP",
        service_key=p.service_key,
        service_name=p.service_name,
        category_key=p.category_key,
        unit=p.unit,
        quantity=_decimal_to_float(p.quantity),
        selected_variant=p.selected_variant,
        inspection_required=p.inspection_required,
        source_ref=p.source_ref,
        source_date_context=p.source_date_context,
        evidence_class=p.evidence_class,
        geographic_scope=p.geographic_scope,
        price_validity=p.price_validity,
        record_origin=p.record_origin,
        price_type=p.price_type,
        materials_included=p.materials_included,
        spare_parts_included=p.spare_parts_included,
        required_clarifications=p.required_clarifications,
        scope_note=p.scope_note,
        stale=p.stale,
        data_age_days=p.data_age_days,
        dataset_version=p.dataset_version,
        dataset_date=p.dataset_date,
        missing_inputs=p.missing_inputs,
        assumptions=p.assumptions,
        is_estimate_only=True,
    )


def to_budget_info(
    data: RequestData,
    comparison: str,
) -> BudgetInfo | None:
    if (
        data.budget_min_egp is None
        and data.budget_max_egp is None
    ):
        return None

    return BudgetInfo(
        min_egp=data.budget_min_egp,
        max_egp=data.budget_max_egp,
        currency="EGP",
        comparison=comparison,
    )
