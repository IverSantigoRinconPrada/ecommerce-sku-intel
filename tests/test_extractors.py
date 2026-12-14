"""Offline parser tests for Shopify / WooCommerce / VTEX payloads."""

from ecommerce_sku_intel.extractors import (
    StoreConfig,
    parse_shopify_products,
    parse_vtex_products,
    parse_wc_products,
    records_to_dataframe,
)


def test_parse_shopify_flattens_variants(shopify_payload, stores):
    records = parse_shopify_products(shopify_payload, stores["shopify"])
    assert len(records) == 4
    sony = next(r for r in records if "Sony" in r["title"])
    assert sony["sku"] == "SON-WH1000XM5-BLK"
    assert float(sony["price"]) == 349.99
    assert sony["in_stock"] is True
    assert sony["url"].endswith("/products/sony-wh-1000xm5")
    airpods = next(r for r in records if "AirPods" in r["title"])
    assert airpods["in_stock"] is False  # variant.available == false


def test_parse_wc_converts_minor_units_and_attributes(woo_payload, stores):
    records = parse_wc_products(woo_payload, stores["woocommerce"])
    assert len(records) == 4
    sony = next(r for r in records if "Sony" in r["name"] if "name" in r) if False else \
        next(r for r in records if "Sony" in r["title"])
    assert sony["price"] == 329.00  # "32900" minor units / 100
    assert sony["ean"] == "4905520490182"
    assert sony["mpn"] == "WH-1000XM5"
    assert sony["in_stock"] is True
    bose = next(r for r in records if "Bose" in r["title"])
    assert bose["in_stock"] is False


def test_parse_vtex_uses_seller_offer(vtex_payload, stores):
    records = parse_vtex_products(vtex_payload, stores["vtex"])
    assert len(records) == 4
    sony = next(r for r in records if "Sony" in r["title"])
    assert sony["price"] == 339.0
    assert sony["ean"] == "4905520490182"
    assert sony["in_stock"] is True
    logitech = next(r for r in records if "Logitech" in r["title"])
    assert logitech["in_stock"] is False  # AvailableQuantity == 0


def test_records_to_dataframe_normalizes(catalog_df):
    df = catalog_df
    assert len(df) == 12  # 4 products x 3 stores (some single-store)
    sony_woo = df[(df["store_id"] == "demo-woo") & (df["ean"] == "4905520490182")].iloc[0]
    assert sony_woo["mpn"] == "WH1000XM5"  # dashes stripped
    assert sony_woo["price"] == 329.0
    watch_woo = df[df["store_id"] == "demo-woo"]
    watch = watch_woo[watch_woo["title"].str.contains("Galaxy Watch")].iloc[0]
    assert watch["sku"] == "SAMGW644MMBLK"  # spaces stripped like Shopify dashes


def test_store_config_validation():
    cfg = StoreConfig("", "My Store", "WooCommerce", "https://example.com/")
    assert cfg.platform == "woocommerce"
    assert cfg.store_id == "my-store"
    assert cfg.base_url == "https://example.com"
    try:
        StoreConfig("x", "X", "magento", "https://example.com")
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("unsupported platform must raise ValueError")
