# Ozon analytics metrics

Use `POST /v1/analytics/data` with the `sku` dimension, then enrich rows through `POST /v3/product/info/list`. Aggregate variants locally by `model_info.model_id` so one merged card remains one product in the summary.

## Metric groups

| Group | API metrics | Meaning |
|---|---|---|
| Traffic | `hits_view_search`, `hits_view_pdp`, `hits_view`, `session_view_search`, `session_view_pdp`, `session_view` | Search/category impressions, detail views, total views, and their session counts |
| Cart | `hits_tocart_search`, `hits_tocart_pdp`, `hits_tocart`, `conv_tocart_search`, `conv_tocart_pdp`, `conv_tocart` | Cart additions and Ozon conversion percentages |
| Sales | `ordered_units`, `revenue`, `delivered_units` | Ordered units, ordered revenue, and delivered units |
| After-sales | `returns`, `cancellations` | Returned and cancelled units |
| Ranking | `position_search` | Average search position; lower is better |

`position_category` is intentionally excluded because current API responses can omit it even when requested.

## Derived values

- Approximate detail-view rate: `hits_view_pdp / hits_view_search * 100`.
- Approximate detail-session rate: `session_view_pdp / session_view_search * 100`.
- Fallback total cart conversion: `hits_tocart / session_view * 100`.

These are not advertising CTR. Detail visits may come from recommendations, favorites, and direct links, and repeated views may inflate hit-based ratios.

## Access and reporting

- API keys and the Seller API itself do not imply per-request billing.
- Ozon can restrict traffic, conversion, ranking, query depth, or history by subscription and account. Do not promise a specific Premium tier.
- When a metric returns 401/403/validation failure or is silently omitted, report it as unavailable for the current account and retain the remaining metrics.
- Base reports remain useful with `ordered_units` and `revenue` when extended funnel metrics are unavailable.

## Output conventions

- Use complete natural days by default; exclude today because analytics may still be settling.
- Display counts as integers, revenue with two decimals, rates with two decimals and `%`, and search position with two decimals.
- Show the query period, generation timestamp, requested metrics, unavailable metrics, and API warnings in every file report.

