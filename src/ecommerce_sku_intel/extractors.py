"""Public-catalog extractors for Shopify, WooCommerce and VTEX stores.

Only public/standard endpoints are used (no scraping, no auth):

* Shopify:      ``GET /products.json?limit=250&page=N``
* WooCommerce:  ``GET /wp-json/wc/store/v1/products?per_page=100&page=N``
* VTEX:         ``GET /api/catalog_system/pub/products/search?_from=A&_to=B``

Each parser is a pure function (payload dict/list -> list of raw product
dicts) so it can be tested offline. ``fetch_store_products`` adds timeouts,
retries with backoff and basic pagination on top.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import pandas as pd
import requests

from .matcher import normalize_dataframe

USER_AGENT = "ecommerce-sku-intel/0.1.0 (+https://github.com/)"
DEFAULT_TIMEOUT = 15
DEFAULT_RETRIES = 3

SUPPORTED_PLATFORMS = {"shopify", "woocommerce", "vtex"}


@dataclass
class StoreConfig:
    """Configuration of a single monitored store."""

    store_id: str
    name: str
    platform: str
    base_url: str
    currency: str = ""

    def __post_init__(self) -> None:
        self.platform = self.platform.strip().lower()
        if self.platform == "woo":
            self.platform = "woocommerce"
        if self.platform not in SUPPORTED_PLATFORMS:
            raise ValueError(f"Unsupported platform: {self.platform!r}")
        self.base_url = self.base_url.rstrip("/")
        if not self.store_id:
            self.store_id = re.sub(r"[^a-z0-9]+", "-", self.name.lower()).strip("-")
        if not self.name:
            self.name = self.store_id

    @classmethod
    def from_dict(cls, data: dict) -> "StoreConfig":
        return cls(
            store_id=str(data.get("store_id") or data.get("id") or ""),
            name=str(data.get("name") or data.get("store_name") or ""),
            platform=str(data.get("platform", "")),
            base_url=str(data.get("base_url") or data.get("url") or ""),
            currency=str(data.get("currency") or ""),
        )

    def to_dict(self) -> dict:
        return {
            "store_id": self.store_id,
            "name": self.name,
            "platform": self.platform,
            "base_url": self.base_url,
            "currency": self.currency,
        }


def load_store_config(path: str) -> list[StoreConfig]:
    """Load a ``{\"stores\": [...]}`` JSON config file."""
    import json

    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    stores = data.get("stores", data) if isinstance(data, dict) else data
    return [StoreConfig.from_dict(s) for s in stores]


def _base_record(store: StoreConfig, **extra) -> dict:
    record = {
        "store_id": store.store_id,
        "store_name": store.name,
        "platform": store.platform,
        "external_id": "",
        "title": "",
        "sku": "",
        "mpn": "",
        "ean": "",
        "brand": "",
        "price": None,
        "compare_at_price": None,
        "currency": store.currency,
        "in_stock": False,
        "url": "",
    }
    record.update(extra)
    return record


def fetch_json(url: str, params: dict | None = None, session=None,
               timeout: float = DEFAULT_TIMEOUT, retries: int = DEFAULT_RETRIES):
    """GET ``url`` as JSON with timeout, retries and exponential backoff."""
    owns_session = session is None
    session = session or requests.Session()
    try:
        last_exc: Exception | None = None
        for attempt in range(max(1, retries)):
            try:
                response = session.get(
                    url,
                    params=params,
                    timeout=timeout,
                    headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                )
                response.raise_for_status()
                return response.json()
            except (requests.RequestException, ValueError) as exc:
                last_exc = exc
                if attempt < retries - 1:
                    time.sleep(0.5 * (2 ** attempt))
        raise RuntimeError(f"Failed to fetch {url}: {last_exc}") from last_exc
    finally:
        if owns_session:
            session.close()


# ---------------------------------------------------------------------------
# Parsers (pure functions, offline-testable)
# ---------------------------------------------------------------------------

def parse_shopify_products(payload: dict, store: StoreConfig) -> list[dict]:
    """Flatten a Shopify ``/products.json`` payload (one row per variant)."""
    records = []
    products = payload.get("products", []) if isinstance(payload, dict) else payload
    for product in products or []:
        if not isinstance(product, dict):
            continue
        variants = product.get("variants") or [{}]
        for variant in variants:
            if not isinstance(variant, dict):
                variant = {}
            records.append(_base_record(
                store,
                external_id=str(variant.get("id") or product.get("id") or ""),
                title=product.get("title") or "",
                sku=variant.get("sku") or "",
                mpn=variant.get("mpn") or "",  # Shopify public API exposes no MPN; barcode is the GTIN
                ean=variant.get("barcode") or "",
                brand=product.get("vendor") or "",
                price=variant.get("price"),
                compare_at_price=variant.get("compare_at_price"),
                in_stock=bool(variant.get("available", False)),
                url=f"{store.base_url}/products/{product.get('handle') or ''}".rstrip("/"),
            ))
    return records


def _woo_attribute(attrs, names) -> str:
    for attr in attrs or []:
        if not isinstance(attr, dict):
            continue
        attr_name = str(attr.get("name") or "").strip().lower()
        if attr_name in names:
            options = attr.get("options") or []
            if isinstance(options, str):
                return options
            return str(options[0]) if options else str(attr.get("value", "") or "")
    return ""


def parse_wc_products(payload, store: StoreConfig) -> list[dict]:
    """Flatten a WooCommerce Store API payload.

    Note: the Store API returns ``price`` in minor currency units
    (``currency_minor_unit``), e.g. ``"32900"`` with minor unit 2 -> 329.00.
    """
    records = []
    for product in payload or []:
        if not isinstance(product, dict):
            continue
        try:
            minor = int(product.get("currency_minor_unit", 2) or 2)
        except (TypeError, ValueError):
            minor = 2
        if not 0 <= minor <= 6:
            minor = 2

        def money(value):
            if value is None or value == "":
                return None
            try:
                return float(value) / (10 ** minor)
            except (TypeError, ValueError):
                return value

        attrs = product.get("attributes") or []
        ean = _woo_attribute(attrs, {"ean", "gtin", "upc", "barcode"})
        mpn = _woo_attribute(attrs, {"mpn", "manufacturer part number", "ref"})
        brand = _woo_attribute(attrs, {"brand", "marca"}) or str(product.get("brand", "") or "")
        records.append(_base_record(
            store,
            external_id=str(product.get("id") or ""),
            title=product.get("name") or "",
            sku=product.get("sku") or "",
            mpn=mpn or product.get("sku") or "",
            ean=ean,
            brand=brand,
            price=money(product.get("price")),
            compare_at_price=money(product.get("regular_price") or product.get("compare_at_price")),
            currency=str(product.get("currency_code") or store.currency),
            in_stock=bool(product.get("is_in_stock", product.get("stock_status") == "instock")),
            url=str(product.get("permalink") or ""),
        ))
    return records


def _vtex_first_seller(item: dict) -> dict:
    if not isinstance(item, dict):
        return {}
    sellers = item.get("sellers") or []
    offers = []
    for seller in sellers:
        if not isinstance(seller, dict):
            offers.append({})
            continue
        offers.append(seller.get("commertialOffer") or seller.get("commercialOffer") or {})
    priced = [
        o for o in offers
        if isinstance(o, dict) and o.get("AvailableQuantity", 0) and o.get("Price")
    ]
    chosen = (priced or offers or [{}])[0]
    return chosen if isinstance(chosen, dict) else {}


def parse_vtex_products(payload, store: StoreConfig) -> list[dict]:
    """Flatten a VTEX catalog search payload (one row per SKU/item)."""
    records = []
    for product in payload or []:
        if not isinstance(product, dict):
            continue
        items = product.get("items") or [{}]
        for item in items:
            if not isinstance(item, dict):
                item = {}
            offer = _vtex_first_seller(item)
            ean = str(item.get("ean") or "")
            mpn = str(product.get("productReferenceCode") or "")
            ref_ids = item.get("referenceId")
            if not mpn and isinstance(ref_ids, str):
                mpn = ref_ids
            if isinstance(ref_ids, dict):
                ref_ids = [ref_ids]
            if isinstance(ref_ids, list):
                for ref in ref_ids:
                    if not isinstance(ref, dict):
                        continue
                    if str(ref.get("KeyName") or "").lower() in {"refid", "mpn", "reference"}:
                        mpn = str(ref.get("Value") or mpn)
                        break
            try:
                quantity = int(offer.get("AvailableQuantity", 0) or 0)
            except (TypeError, ValueError):
                quantity = 0
            records.append(_base_record(
                store,
                external_id=str(item.get("itemId") or product.get("productId") or ""),
                title=product.get("productName") or "",
                sku=str(item.get("itemId") or ""),
                mpn=mpn,
                ean=ean,
                brand=product.get("brand") or "",
                price=offer.get("Price"),
                compare_at_price=offer.get("ListPrice"),
                in_stock=quantity > 0,
                url=f"{store.base_url}/{product.get('linkText')}".rstrip("/") if product.get("linkText") else store.base_url,
            ))
    return records


PARSERS = {
    "shopify": parse_shopify_products,
    "woocommerce": parse_wc_products,
    "vtex": parse_vtex_products,
}


# ---------------------------------------------------------------------------
# Network fetchers with pagination
# ---------------------------------------------------------------------------

def fetch_store_products(
    store: StoreConfig,
    session=None,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = DEFAULT_RETRIES,
    max_pages: int = 1000,
) -> list[dict]:
    """Fetch every product of one store through its public endpoint."""
    records: list[dict] = []
    if store.platform == "shopify":
        page = 1
        while page <= max_pages:
            payload = fetch_json(
                f"{store.base_url}/products.json",
                params={"limit": 250, "page": page},
                session=session, timeout=timeout, retries=retries,
            )
            batch = parse_shopify_products(payload, store)
            records.extend(batch)
            if len(batch) < 250:
                break
            page += 1
    elif store.platform == "woocommerce":
        page = 1
        while page <= max_pages:
            payload = fetch_json(
                f"{store.base_url}/wp-json/wc/store/v1/products",
                params={"per_page": 100, "page": page},
                session=session, timeout=timeout, retries=retries,
            )
            batch = parse_wc_products(payload, store)
            records.extend(batch)
            if len(batch) < 100:
                break
            page += 1
    elif store.platform == "vtex":
        start, step = 0, 50
        while start // step <= max_pages:
            payload = fetch_json(
                f"{store.base_url}/api/catalog_system/pub/products/search",
                params={"_from": start, "_to": start + step - 1},
                session=session, timeout=timeout, retries=retries,
            )
            batch = parse_vtex_products(payload, store)
            records.extend(batch)
            if len(batch) < step:
                break
            start += step
    return records


def extract_all(
    stores: list[StoreConfig],
    session=None,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = DEFAULT_RETRIES,
) -> pd.DataFrame:
    """Fetch all stores and return a normalized DataFrame."""
    all_records: list[dict] = []
    for store in stores:
        all_records.extend(
            fetch_store_products(store, session=session, timeout=timeout, retries=retries)
        )
    return normalize_dataframe(pd.DataFrame(all_records))


def records_to_dataframe(records: list[dict]) -> pd.DataFrame:
    """Normalize raw parser records into the canonical DataFrame shape."""
    return normalize_dataframe(pd.DataFrame(records))
