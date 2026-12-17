
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


PROJECT_ROOT = Path(__file__).resolve().parents[3]

DEFAULT_CATALOG_PATH = (
    PROJECT_ROOT
    / "app"
    / "data"
    / "source"
    / "data"
    / "pricing_catalog_500_egp.json"
)


class PricingVariant(BaseModel):
    model_config = ConfigDict(extra="ignore")

    service_id: str
    scope_variant: str
    unit: str

    min_price_egp: float = Field(ge=0)
    max_price_egp: float = Field(ge=0)

    price_type: str
    materials_included: bool = False
    spare_parts_included: bool = False

    evidence_class: str
    source_ref: str | None = None
    source_date_context: str | None = None
    geographic_scope: str | None = None
    price_validity: str | None = None
    confidence: str

    required_clarifications: str | None = None
    inspection_required: bool = False
    scope_note: str | None = None
    record_origin: str | None = None

    @model_validator(mode="after")
    def validate_price_range(self):
        if self.max_price_egp < self.min_price_egp:
            raise ValueError(
                "max_price_egp cannot be lower than min_price_egp"
            )
        return self


class PricingService(BaseModel):
    model_config = ConfigDict(extra="ignore")

    key: str
    category_key: str
    category_ar: str
    name_ar: str
    unit: str
    variants: list[PricingVariant]


class PricingCatalog(BaseModel):
    model_config = ConfigDict(extra="ignore")

    dataset_name: str
    version: str
    currency: str = "EGP"
    categories: list[str]
    services: list[PricingService]

    # Date the price data was produced/refreshed. Used for stale detection.
    # None means the dataset does not declare a usable date.
    data_date: date | None = None

    @model_validator(mode="after")
    def validate_catalog(self):
        if self.currency != "EGP":
            raise ValueError(
                "Only EGP pricing catalogs are supported"
            )

        keys = [service.key for service in self.services]

        if len(keys) != len(set(keys)):
            raise ValueError(
                "Duplicate pricing service keys"
            )

        for service in self.services:
            if not service.variants:
                raise ValueError(
                    f"Service {service.key} has no pricing variants"
                )

        return self

    def get_service(
        self,
        service_key: str | None,
    ) -> PricingService | None:
        if not service_key:
            return None

        return next(
            (
                service
                for service in self.services
                if service.key == service_key
            ),
            None,
        )

    def services_for_prompt(self) -> list[dict[str, str]]:
        """
        Give Gemini service identifiers and names only.
        Never expose prices or source pricing values in the prompt.
        """
        return [
            {
                "key": service.key,
                "category": service.category_key,
                "category_ar": service.category_ar,
                "name": service.name_ar,
                "unit": service.unit,
            }
            for service in self.services
        ]


def _normalize_text(value: Any) -> str:
    text = str(value or "").strip().lower()
    return re.sub(r"\s+", " ", text)


def category_names_from_backend(
    category: dict[str, Any] | None,
) -> list[str]:
    """
    Extract available category names from one backend category object.

    Category IDs remain owned by the main backend.
    The pricing catalog uses category names only to validate
    that a selected pricing service belongs to the chosen category.
    """
    if not isinstance(category, dict):
        return []

    possible_fields = (
        "name",
        "nameEn",
        "nameAr",
        "name_en",
        "name_ar",
        "categoryName",
        "category_name",
        "title",
        "label",
    )

    names: list[str] = []
    seen: set[str] = set()

    for field_name in possible_fields:
        value = category.get(field_name)

        if not isinstance(value, str):
            continue

        value = value.strip()
        normalized = _normalize_text(value)

        if value and normalized not in seen:
            names.append(value)
            seen.add(normalized)

    return names


def _parse_dataset_date(raw: dict[str, Any]) -> date | None:
    """Return the dataset's freshness date.

    `last_updated` wins over `created_date` when both are valid ISO dates
    (YYYY-MM-DD). Invalid or missing values yield None, which the pricing
    engine treats as "freshness cannot be verified".
    """
    for field_name in ("last_updated", "created_date"):
        value = raw.get(field_name)

        if not isinstance(value, str):
            continue

        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            continue

    return None


def _build_catalog(raw: dict[str, Any]) -> PricingCatalog:
    if raw.get("currency") != "EGP":
        raise ValueError(
            "Pricing dataset currency must be EGP"
        )

    records = raw.get("records")

    if not isinstance(records, list) or not records:
        raise ValueError(
            "Pricing dataset must contain a non-empty records list"
        )

    grouped: dict[
        tuple[str, str, str],
        list[dict[str, Any]],
    ] = defaultdict(list)

    for record in records:
        if not isinstance(record, dict):
            raise ValueError(
                "Every pricing record must be a JSON object"
            )

        required = (
            "service_id",
            "category_id",
            "category_ar",
            "service_name_ar",
            "unit",
            "min_price_egp",
            "max_price_egp",
            "service_scope_variant",
            "confidence",
        )

        missing = [
            key
            for key in required
            if key not in record
        ]

        if missing:
            raise ValueError(
                f"Pricing record is missing required fields: {missing}"
            )

        if record.get("currency", "EGP") != "EGP":
            raise ValueError(
                f"Record {record.get('service_id')} "
                "has unsupported currency"
            )

        group_key = (
            str(record["category_id"]),
            str(record["service_name_ar"]),
            str(record["unit"]),
        )

        grouped[group_key].append(record)

    services: list[PricingService] = []

    for (category_key, name_ar, unit), items in grouped.items():
        items = sorted(
            items,
            key=lambda item: str(item["service_id"]),
        )

        variants = [
            PricingVariant(
                service_id=str(item["service_id"]),
                scope_variant=str(item["service_scope_variant"]),
                unit=str(item["unit"]),
                min_price_egp=item["min_price_egp"],
                max_price_egp=item["max_price_egp"],
                price_type=str(item.get("price_type", "")),
                materials_included=bool(
                    item.get("materials_included", False)
                ),
                spare_parts_included=bool(
                    item.get("spare_parts_included", False)
                ),
                evidence_class=str(
                    item.get("evidence_class", "unknown")
                ),
                source_ref=item.get("source_ref"),
                source_date_context=item.get("source_date_context"),
                geographic_scope=item.get("geographic_scope"),
                price_validity=item.get("price_validity"),
                confidence=str(
                    item.get("confidence", "low_to_medium")
                ),
                required_clarifications=item.get(
                    "required_clarifications"
                ),
                inspection_required=bool(
                    item.get("inspection_required", False)
                ),
                scope_note=item.get("scope_note"),
                record_origin=item.get("record_origin"),
            )
            for item in items
        ]

        # The first service ID identifies the base service.
        service_key = str(items[0]["service_id"])

        services.append(
            PricingService(
                key=service_key,
                category_key=category_key,
                category_ar=str(items[0]["category_ar"]),
                name_ar=name_ar,
                unit=unit,
                variants=variants,
            )
        )

    services.sort(
        key=lambda service: service.key
    )

    return PricingCatalog(
        dataset_name=str(
            raw.get(
                "dataset_name",
                "El Hirfawy Pricing",
            )
        ),
        version=str(raw.get("version", "unknown")),
        currency="EGP",
        categories=[
            str(category)
            for category in raw.get("categories", [])
        ],
        services=services,
        data_date=_parse_dataset_date(raw),
    )


def load_catalog(
    path: str | Path | None = None,
) -> PricingCatalog:
    """Load and validate the EGP pricing dataset."""
    catalog_path = (
        Path(path)
        if path
        else DEFAULT_CATALOG_PATH
    )

    if not catalog_path.is_absolute():
        catalog_path = PROJECT_ROOT / catalog_path

    if not catalog_path.exists():
        raise FileNotFoundError(
            f"Pricing catalog not found: {catalog_path}"
        )

    try:
        raw = json.loads(
            catalog_path.read_text(encoding="utf-8")
        )
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Invalid pricing catalog JSON: {exc}"
        ) from exc

    if not isinstance(raw, dict):
        raise ValueError(
            "Pricing catalog root must be a JSON object"
        )

    return _build_catalog(raw)

