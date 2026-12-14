---
name: ecommerce-sku-intel
description: Compare public product catalogs across Shopify, WooCommerce and VTEX. Use for cross-store SKU/EAN/MPN matching, price-gap reports, stockout detection and Excel executive summaries, with SQLite snapshots for history.
---

# ecommerce-sku-intel — Agent Skill

`ecommerce-sku-intel` is a Python CLI for **public** catalog extraction and
cross-store price/SKU intelligence. It never logs in or bypasses anti-bot
protections.

## When to use

- A user wants to compare prices or stock of the same products across Shopify,
  WooCommerce and/or VTEX stores.
- A user asks for a stockout report, the cheapest or priciest store per
  SKU/EAN/MPN, or an executive Excel report from competitor catalogs.

## Commands

```bash
pip install -e .
ecommerce-sku-intel demo                       # offline: mock catalogs -> DB + report
ecommerce-sku-intel scan --config stores.json --db sku_intel.db
ecommerce-sku-intel compare --db sku_intel.db --output report.xlsx --top 10
ecommerce-sku-intel export --db sku_intel.db --output report.xlsx
ecommerce-sku-intel list --db sku_intel.db
```

`stores.json` example:

```json
{
  "stores": [
    {
      "store_id": "my-shopify-store",
      "name": "My Shopify Store",
      "platform": "shopify",
      "base_url": "https://your-store.myshopify.com",
      "currency": "USD"
    }
  ]
}
```

Supported `platform` values: `shopify`, `woocommerce`, `vtex`.

## Output

- SQLite snapshots (`snapshots` + `products`) for historical comparison.
- Excel report sheets: `Price_Comparison`, `Stockouts`, `Summary_KPIs`.
- Matching order: EAN, then MPN, then normalized SKU, then conservative
  brand-aware fuzzy title. Results include `match_key`, `match_type` and
  `match_confidence`.

## Limits

- Public catalog endpoints only; no authentication, CAPTCHA handling or
  anti-bot bypass.
- Price comparison assumes the configured stores share a reporting currency.
