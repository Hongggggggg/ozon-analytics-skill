# Ozon Analytics Skill

Codex project skill for read-only Ozon Seller API analytics.

It can collect store traffic, product-page views, cart activity, conversion, orders, revenue, delivery, cancellations, returns, and search-position data. Reports can be returned in chat, written to Excel, or scheduled as a daily local analysis.

## Use

Invoke the project skill:

```text
Use $ozon-analyze-store to analyze my Ozon store.
```

On first use, the skill asks for the Ozon Client ID and API key, validates them through a read-only request, and stores them locally in `.ozon/credentials.json`. That file is ignored by Git.

## Safety

- Read-only Seller API workflow
- No product, price, stock, or order mutations
- API keys are excluded from reports and version control
- SKU variants are aggregated by Ozon `model_id` for merged-product reporting
- Derived detail-view rates are explicitly labeled as approximations, not official CTR
