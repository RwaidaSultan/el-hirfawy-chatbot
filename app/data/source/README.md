# El Hirfawy Egyptian Pricing Dataset v2 — EGP

This dataset release contains:

- **500 structured service-scope records** across 10 service categories.
- **2,000 synthetic Egyptian-Arabic utterances** for testing and evaluation.
- Five scope variants for each of the 100 base benchmark services.

## Dataset Purpose

The dataset supports service identification, scope classification, indicative labor-price estimation, and chatbot testing for the El Hirfawy platform.

## Pricing Methodology and Limitations

**Important:** This is a benchmark dataset, not an official or fully validated pricing tariff.

- Some price ranges are based on publicly available pricing references.
- Other ranges are estimated benchmarks and have not been independently verified with service providers.
- The five scope variants represent different service conditions and are not 500 independent real-world quotations.
- Prices are indicative estimates and should be validated against actual provider quotations before production use.

## Pricing Scope

- **Currency:** Egyptian Pound (EGP) only.
- **Included:** Labor and basic service costs.
- **Excluded:** Materials, spare parts, and additional costs unless explicitly stated.
- **Final pricing:** Actual prices may vary depending on location, service conditions, scope, and provider assessment.

For detailed field definitions, data-generation methodology, and limitations, see the documentation in the `docs/` directory.