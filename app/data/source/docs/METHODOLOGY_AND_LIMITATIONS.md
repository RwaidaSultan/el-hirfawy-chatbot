# Methodology, evidence quality, and limitations

## What this dataset is
A structured starter benchmark for the El Hirfawy pricing engine. It contains 500 rows created by taking 100 base service benchmarks (10 per category across 10 categories) and expanding each into five clearly labeled scope/complexity scenarios. Therefore, it is NOT 500 separately observed market prices.

## Evidence classes
1. `published_range`: price range explicitly visible in a public market guide or provider price page.
2. `estimated_benchmark`: a model-derived/expanded indicative range anchored to the relevant category benchmark or public material-cost context. It is not a directly observed quote.

The source registry records URLs and limitations. Public guides are not official tariffs. The Ministry of Housing bulletin is an official material-price reference, not a labor-price source; it must not be misrepresented as evidence for labor rates.

## Price scope
- EGP only.
- Generally labor-only / basic service estimate.
- Materials and spare parts excluded unless a row explicitly says otherwise (current rows exclude them).
- Does not include a universal travel fee, emergency surcharge, VAT, platform fee, or warranty cost.
- Price changes with district, season, quantity, floor/access, brand/model, damage severity, and provider experience.
- City-level differences are not statistically measured in this release.

## Safe production behavior
- Ask for missing dimensions (area, quantity, brand/model, access, symptoms).
- For appliance, AC, hidden plumbing leaks, electrical faults, and other diagnostic work, show inspection/diagnosis fee or `INSPECTION_REQUIRED`; do not promise a final repair amount before diagnosis.
- If no matching service or adequate details exist, return `NEEDS_INFO` or `NO_PRICING_DATA`, never zero and never hallucinate a price.
- Present estimates as ranges with a clear “تقريبي وغير ملزم” label.
- Keep customer budget separate from estimated service price.
- Do not infer a provider's quote from a customer's budget.
- Do not multiply/divide prices by 100. All fields are EGP.
- Before production, collect 3–5 dated, itemized provider quotes per high-volume service in the launch city and refresh prices monthly/quarterly depending on volatility.

## Required validation before calling it a final pricing dataset
1. Choose launch geography (e.g., Cairo/Giza only or all Egypt).
2. Collect timestamped quotes from real providers for each common service.
3. Record labor, materials, parts, travel, and inspection separately.
4. Normalize quote scope and units.
5. Compute robust ranges (e.g., median and percentile bands) from actual quotes.
6. Review outliers and obtain human approval before publishing.
