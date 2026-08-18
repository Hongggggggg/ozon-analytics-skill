---
name: ozon-analyze-store
description: Analyze an Ozon Seller store through read-only API calls, including impressions, product-page views, cart activity, conversion, orders, revenue, delivery, cancellation, returns, and search position. Use when Codex must collect or reuse Ozon Client ID and API key, choose store metrics and date ranges, compare merged products with SKU variants, create a chat or Excel report, diagnose Premium metric access, or optionally schedule a recurring daily Ozon analysis.
---

# Ozon store analysis

Use the bundled script for API access and calculations. Never improvise metric names or expose credentials.

## Required reference

Read [metrics.md](references/metrics.md) before selecting metrics, interpreting ratios, or describing Premium access.

## Workflow

1. Resolve the project root from the active workspace. Do not use the skill folder as the project root.
2. Look for `<project>/.ozon/credentials.json`.
   - If it is missing, ask for Client ID and API key before asking analysis questions.
   - Save only after a successful read-only validation with `credentials`.
   - Enter the API key through the script's hidden prompt; never put it in a shell command, report, or chat recap.
   - If validation fails, report the sanitized API error and do not save the key.
3. Ask the analysis choices before calling the analytics endpoint:
   - metrics: traffic, cart/conversion, sales, after-sales, ranking, or all;
   - period: yesterday, last 7 complete days, last 30 complete days, or custom dates;
   - grain: merged products, SKU variants, or both; recommend both;
   - output: chat, Excel, or both;
   - recurring analysis: none or daily.
4. If the user chooses daily analysis, also ask for local run time, timezone, output mode, and comparison mode. Do not create a schedule until those are known.
5. Run `analyze` once. Prefer one request containing all selected metrics; the script isolates unavailable metrics only when the API rejects or omits them.
6. Present unavailable metrics and access warnings explicitly. Keep accessible results instead of failing the whole report.
7. For chat output, return the store overview, strongest and weakest products, important anomalies, and the generated report link if any.
8. For daily analysis, create a scheduled task only after explicit user consent. Make its prompt invoke `$ozon-analyze-store` in the same project, analyze the previous complete day, compare it with the preceding day and trailing seven days, and use the chosen output. Local scheduled tasks require the computer on, the desktop app running, and the project available.

## Interpretation rules

- Treat variants sharing an Ozon `model_id` as one merged product. Keep SKU detail available even when the user asks for merged products only.
- Call `hits_view_search` search/category impressions, not unique people.
- Ozon Seller API does not expose a dedicated general `clicks` metric. Label `hits_view_pdp / hits_view_search` as an approximate detail-view rate, never official CTR.
- Recompute aggregate conversion rates from aggregate numerators and denominators. Do not average SKU percentages.
- Treat lower `position_search` as better. Aggregate it using impression-weighted averages.
- Do not infer causality from low-volume data. Show denominators with percentage findings.
- Never call product, price, stock, order mutation, archive, or delete endpoints from this skill.

## Commands

Use the bundled Python runtime if system `python` is unavailable.

```powershell
python scripts/ozon_analytics.py --project-root <project> credentials --client-id <id>
python scripts/ozon_analytics.py --project-root <project> check-access
python scripts/ozon_analytics.py --project-root <project> analyze --date-from YYYY-MM-DD --date-to YYYY-MM-DD --metrics all --grain both --output both --compare both
```

The `credentials` command prompts for the API key without echo. The `analyze` command writes sanitized runtime data under `.ozon/runtime/` and Excel reports under `reports/<date>/`.

