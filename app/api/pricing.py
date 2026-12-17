"""Manual pricing API (Flow 1). Protected by x-api-key.

Python only validates and calculates here. The Main Backend owns the
Request Summary screen flow and the creation of the real Service Request.
"""

import logging
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.core.security import verify_ai_api_key
from app.models.pricing import (
    ComplexityOption,
    PricingEstimateRequest,
    PricingEstimateResponse,
    PricingServiceItem,
    PricingServicesResponse,
)
from app.models.conversation import RequestData
from app.services.chat_service import ChatService
from app.services.categories_service import (
    CategoriesService,
    CategoriesUnavailableError,
)
from app.services.pricing.catalog import category_names_from_backend
from app.services.request_summary import build_request_summary
from app.services.pricing.engine import PricingEngine


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/pricing",
    tags=["Pricing"],
    dependencies=[Depends(verify_ai_api_key)],
)


def get_pricing_engine(request: Request) -> PricingEngine:
    pricing = getattr(request.app.state.container, "pricing", None)

    if pricing is None:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "PRICING_UNAVAILABLE",
                "message": "Pricing engine is not initialized.",
            },
        )

    return pricing


def get_categories_service(request: Request) -> CategoriesService:
    return request.app.state.container.categories


def _as_float(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value)


async def _resolve_backend_category(
    categories_service: CategoriesService,
    category_id: str,
) -> tuple[dict, list[str]]:
    """Return the backend category and its names, or raise an HTTP error.

    Category IDs are owned by the Main Backend: an unknown ID is rejected.
    """
    try:
        backend_categories = await categories_service.get()

    except CategoriesUnavailableError:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "CATEGORIES_UNAVAILABLE",
                "message": "تعذر التحقق من التصنيف حاليًا. حاول مرة أخرى.",
            },
        )

    selected = next(
        (
            category
            for category in backend_categories
            if str(category.get("id", category.get("_id", "")))
            == category_id
        ),
        None,
    )

    if selected is None:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "INVALID_CATEGORY",
                "message": "The selected category does not exist.",
            },
        )

    names = category_names_from_backend(selected)

    if not names:
        logger.error(
            "Backend category has no recognized name fields: "
            "category_id=%s",
            category_id,
        )
        raise HTTPException(
            status_code=503,
            detail={
                "code": "INVALID_CATEGORY_DATA",
                "message": "The backend category data is incomplete.",
            },
        )

    return selected, names


def _build_response(
    result,
    category_id: str,
) -> PricingEstimateResponse:
    return PricingEstimateResponse(
        status=result.status.value,
        currency="EGP",
        has_estimate=result.has_estimate,
        min_egp=_as_float(result.min_egp),
        max_egp=_as_float(result.max_egp),
        service_key=result.service_key,
        service_name=result.service_name,
        category_id=category_id,
        category_key=result.category_key,
        unit=result.unit,
        quantity=_as_float(result.quantity),
        selected_variant=result.selected_variant,
        confidence=result.confidence.value,
        inspection_required=result.inspection_required,
        source_ref=result.source_ref,
        source_date_context=result.source_date_context,
        evidence_class=result.evidence_class,
        geographic_scope=result.geographic_scope,
        price_validity=result.price_validity,
        record_origin=result.record_origin,
        price_type=result.price_type,
        materials_included=result.materials_included,
        spare_parts_included=result.spare_parts_included,
        required_clarifications=result.required_clarifications,
        scope_note=result.scope_note,
        stale=result.stale,
        data_age_days=result.data_age_days,
        dataset_version=result.dataset_version,
        dataset_date=result.dataset_date,
        missing_inputs=result.missing_inputs,
        assumptions=result.assumptions,
        is_estimate_only=True,
    )


@router.get(
    "/services",
    response_model=PricingServicesResponse,
)
async def list_pricing_services(
    category_id: str = Query(
        ...,
        alias="categoryId",
        min_length=1,
        max_length=128,
    ),
    pricing: PricingEngine = Depends(get_pricing_engine),
    categories_service: CategoriesService = Depends(
        get_categories_service
    ),
):
    """List the pricing-catalog services of one backend category.

    Lets the Main Backend / Flutter build the Service picker for the manual
    flow. Contains NO prices. Use the returned `serviceKey` (and one of the
    `complexityOptions[].key`) in POST /pricing/estimate.
    """
    _, names = await _resolve_backend_category(
        categories_service,
        category_id.strip(),
    )

    items = [
        PricingServiceItem(
            service_key=service.key,
            service_name=service.name_ar,
            category_key=service.category_key,
            category_name_ar=service.category_ar,
            unit=service.unit,
            quantity_required=service.unit in pricing.AREA_UNITS,
            complexity_options=[
                ComplexityOption(**option)
                for option in pricing.complexity_options(service)
            ],
        )
        for service in pricing.catalog.services
        if pricing.service_in_category(service, names)
    ]

    return PricingServicesResponse(
        category_id=category_id.strip(),
        currency="EGP",
        dataset_version=pricing.catalog.version,
        services=items,
    )


@router.post(
    "/estimate",
    response_model=PricingEstimateResponse,
)
async def estimate_manual_request(
    body: PricingEstimateRequest,
    pricing: PricingEngine = Depends(get_pricing_engine),
    categories_service: CategoriesService = Depends(
        get_categories_service
    ),
):
    """
    Estimate a manually created service request.

    This endpoint does not call Gemini.
    It uses the same pricing catalog and engine as the chatbot.

    Hard validation failures (unknown category/service, service that does
    not belong to the category) return HTTP 422. Missing or unusable
    pricing inputs (quantity/complexity) return HTTP 200 with
    status=NEEDS_INFO and `hasEstimate=false`: the caller must correct the
    input and call again, and must never show a price in that case.
    """

    # 1-2. Authoritative category from the main backend.
    selected_category, category_names = await _resolve_backend_category(
        categories_service,
        body.category_id,
    )

    # 3. Service must exist in the pricing catalog.
    service = pricing.catalog.get_service(body.service_key)

    if service is None:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "UNKNOWN_PRICING_SERVICE",
                "message": (
                    "The selected service is not in the pricing catalog."
                ),
            },
        )

    # 4. Service must belong to the selected category.
    if not pricing.service_in_category(service, category_names):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "SERVICE_CATEGORY_MISMATCH",
                "message": (
                    "The selected service does not belong to this category."
                ),
            },
        )

    # 5. Shared deterministic engine (same one the chatbot uses).
    try:
        result = pricing.estimate(
            backend_category_names=category_names,
            service_key=body.service_key,
            quantity=body.quantity,
            complexity=body.complexity,
        )

    except Exception:
        logger.exception(
            "Manual pricing estimate failed: service_key=%s",
            body.service_key,
        )
        raise HTTPException(
            status_code=500,
            detail={
                "code": "PRICING_ERROR",
                "message": (
                    "An error occurred while calculating the estimate."
                ),
            },
        )

    response = _build_response(result, body.category_id)

    # Unified Request Payload: same builder/shape as Flow 2.
    if body.address and body.description and result.has_estimate:
        data = RequestData(
            service_name=service.name_ar,
            title=service.name_ar,
            category_id=body.category_id,
            address=body.address,
            description=body.description,
            quantity=body.quantity,
            complexity=pricing.canonical_complexity(body.complexity),
        )
        response.request_payload = ChatService.build_payload(data, result)
        response.request_summary = build_request_summary(
            response.request_payload,
            result,
            selected_category.get("name"),
        )

    return response
