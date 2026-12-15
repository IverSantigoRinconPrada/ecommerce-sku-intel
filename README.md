# ecommerce-sku-intel

[![CI](https://github.com/IverSantigoRinconPrada/ecommerce-sku-intel/actions/workflows/ci.yml/badge.svg)](https://github.com/IverSantigoRinconPrada/ecommerce-sku-intel/actions/workflows/ci.yml)

> Competitive-intelligence CLI for e-commerce catalogs (Shopify, WooCommerce and VTEX) built with Python, Pandas and SQLite.

`ecommerce-sku-intel` extracts **public** catalogs from competing stores, normalizes
SKUs / MPNs / EANs (GTINs), stores every run as a historical snapshot in SQLite,
matches the same product across stores, and detects **stockouts** and
**price gaps** between competitors. Results are exported as a formatted
executive Excel workbook (`.xlsx`).

![Python](https://img.shields.io/badge/python-3.10%2B-blue) ![License](https://img.shields.io/badge/license-MIT-green) ![Version](https://img.shields.io/badge/version-0.1.0-orange)

## Architecture

```mermaid
flowchart LR
    subgraph Sources["Public store endpoints"]
        SH[Shopify<br/>/products.json]
        WC[WooCommerce<br/>/wp-json/wc/store/v1/products]
        VT[VTEX<br/>/api/catalog_system/pub/products/search]
    end
    subgraph Engine["ecommerce-sku-intel"]
        EX[extractors.py<br/>pagination · retries · timeout]
        MA[matcher.py<br/>normalization + EAN/MPN/SKU/fuzzy matching]
        ST[(storage.py<br/>SQLite snapshots)]
        REP[exporter.py<br/>openpyxl Excel report]
    end
    CLI[cli.py<br/>scan · compare · export · demo]
    Sources -->|JSON| EX --> MA --> ST
    ST --> REP
    ST -->|previous snapshot| REP
    CLI --> EX
    CLI --> ST
    CLI --> REP
    REP --> XLSX[report.xlsx<br/>Price_Comparison · Stockouts · Summary_KPIs]
```

## Features

| Feature | Description |
|---|---|
| Public catalog extraction | Standard unauthenticated endpoints for Shopify, WooCommerce Store API and VTEX, with timeouts, retries with backoff, a clean `User-Agent` and basic pagination |
| Normalization (Pandas/Regex) | Titles (accent/punctuation-insensitive), prices (incl. localized formats and WooCommerce minor units), currency, availability (`in_stock`), SKU, MPN and EAN/GTIN |
| Cross-store matching | Union-find clustering by shared **EAN → MPN → normalized SKU → fuzzy title** (brand-aware) with per-row `match_key`, `match_type` and `match_confidence` |
| Historical snapshots | Every run is persisted in SQLite (`snapshots` + `products`) so runs can be compared over time |
| Price-gap analysis | Per product group: min/max/avg price, absolute and % gap, cheapest/priciest store, in-stock store count |
| Stockout detection | Products that were in stock in the previous snapshot and are out of stock now (falls back to current out-of-stock rows for a first run) |
| Excel executive report | `Price_Comparison`, `Stockouts` and `Summary_KPIs` sheets with frozen header row, filters, styled headers, auto-adjusted column widths and currency/percent number formats |
| Offline demo & tests | Bundled realistic mock catalogs (JSON) — the full `pytest` suite and demo run **without internet** |

## Quick start

### Requirements

- Python 3.10+
- `pandas`, `requests`, `openpyxl` (see `requirements.txt`)

### Installation

```bash
git clone https://github.com/IverSantigoRinconPrada/ecommerce-sku-intel.git
cd ecommerce-sku-intel

python -m venv .venv
# Windows:  .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate

pip install -r requirements.txt
pip install -e .
```

### Offline demo (no network needed)

```bash
python examples/run_demo.py
# or, after `pip install -e .`:
ecommerce-sku-intel demo
```

This loads the mock catalogs in `examples/mock_data/`, saves two snapshots to
`examples/demo.db` and writes `examples/demo_report.xlsx`.

### Scan real stores

Create a `stores.json` config (see `examples/stores_sample.json`):

```json
{
  "stores": [
    {"store_id": "my-shopify-store", "name": "My Shopify Store",
     "platform": "shopify", "base_url": "https://your-store.myshopify.com", "currency": "USD"},
    {"store_id": "my-woo-store", "name": "My WooCommerce Store",
     "platform": "woocommerce", "base_url": "https://www.your-woo-store.com", "currency": "USD"},
    {"store_id": "my-vtex-store", "name": "My VTEX Store",
     "platform": "vtex", "base_url": "https://www.your-vtex-store.com.br", "currency": "USD"}
  ]
}
```

```bash
# 1) Fetch public catalogs and persist a snapshot
ecommerce-sku-intel scan --config stores.json --db sku_intel.db

# 2) Export the executive Excel report (latest vs. previous snapshot)
ecommerce-sku-intel export --db sku_intel.db --output report.xlsx

# 3) Report + top price gaps printed to the terminal
ecommerce-sku-intel compare --db sku_intel.db --output report.xlsx --top 10

# 4) Inspect stored snapshots
ecommerce-sku-intel list --db sku_intel.db
```

Equivalent module form: `python -m ecommerce_sku_intel.cli ...` is not wired;
use the installed `ecommerce-sku-intel` entry point (or `examples/run_demo.py`
for the offline demo).

## Excel report

| Sheet | Contents |
|---|---|
| `Price_Comparison` | One row per matched product group: identifiers, stores, min/max/avg price, price gap (absolute and %), cheapest/priciest store, in-stock stores |
| `Stockouts` | Products newly out of stock vs. the previous snapshot (store, SKU/MPN/EAN, price, URL) |
| `Summary_KPIs` | Total products, stores monitored, in-stock/out-of-stock counts, stock rate, price stats, brand count, matched groups, detected stockouts, max price gap |

## Project structure

```
ecommerce-sku-intel/
├── src/ecommerce_sku_intel/
│   ├── __init__.py      # package version
│   ├── extractors.py    # Shopify/Woo/VTEX public endpoints, parsers, pagination
│   ├── matcher.py       # normalization + cross-store matching + stockouts/KPIs
│   ├── storage.py       # SQLite snapshots/products persistence
│   ├── exporter.py      # formatted Excel reports (openpyxl/pandas)
│   └── cli.py           # scan / export / compare / list / demo commands
├── tests/               # offline pytest suite with mock JSON fixtures
│   └── fixtures/        # shopify.json · woocommerce.json · vtex.json
├── examples/
│   ├── stores_sample.json
│   ├── mock_data/       # catalogs used by the offline demo
│   └── run_demo.py
├── pyproject.toml
├── requirements.txt
└── README.md
```

## Development

```bash
pip install -e ".[dev]"   # installs pytest
python -m pytest -q       # full offline suite (no network)
```

## Notes & limitations

- `v0.1.0` targets **public** catalog endpoints only — no scraping, no login, no anti-bot bypass.
- Price comparison assumes the configured stores share a reporting currency; set
  `currency` per store in the config (WooCommerce/VTEX payloads include their own).
- Matching is exact-key first (EAN/MPN/SKU); fuzzy-title matching uses a
  conservative 0.88 similarity threshold and respects brand mismatches.

## Author & license

© 2026 **Iver Santiago Rincon Prada** — released under the [MIT License](LICENSE).
