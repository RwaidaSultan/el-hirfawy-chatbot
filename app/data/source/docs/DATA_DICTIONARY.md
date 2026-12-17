# Data Dictionary — EGP Dataset v2

## Pricing file
`service_pricing_500_egp.csv` contains 500 service-scope records, not 500 independent field quotations.
- `service_id`: unique row ID.
- `category_id`: matches the El Hirfawy category slug; map to backend Mongo IDs in the integration layer.
- `service_name_ar`: Arabic service label.
- `service_scope_variant`: scenario scope band.
- `unit`: unit of estimation.
- `min_price_egp`, `max_price_egp`: indicative EGP range; never convert to piastres.
- `materials_included`, `spare_parts_included`: both false; price basis is labor/basic service estimate.
- `evidence_class`: `published_range` means directly anchored to a published public range; `estimated_benchmark` means derived/expanded estimate needing provider validation.
- `source_ref`: source key in `source_registry.csv`.
- `geographic_scope`: currently Egypt-general, not city-calibrated.
- `confidence`: confidence in the evidence, not guarantee of final customer price.
- `inspection_required`: whether inspection is expected before quote.
- `record_origin`: distinguishes source anchored records from expanded scenarios.

## Utterances file
`synthetic_arabic_utterances_2000.csv` contains generated Arabic-Egyptian test examples. They are synthetic, not real customer messages and not market evidence. Use for intent/slot testing only.

## Currency
All numeric prices are Egyptian Pounds (EGP). No piastres. No x100 conversion. Null/unknown price must stay null; never replace it with zero.
