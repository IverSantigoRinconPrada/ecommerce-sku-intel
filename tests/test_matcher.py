"""Normalization, cross-store matching, price gaps and stockout detection."""

import pandas as pd

from ecommerce_sku_intel.matcher import (
    assign_match_keys,
    build_price_comparison,
    compute_summary,
    detect_stockouts,
    normalize_currency,
    normalize_ean,
    normalize_in_stock,
    normalize_price,
    normalize_sku,
    normalize_title,
)


def test_normalize_helpers():
    assert normalize_title("  Sony WH-1000XM5  Auriculares ") == "sony wh 1000xm5 auriculares"
    assert normalize_sku("son-wh1000xm5/blk") == "SONWH1000XM5BLK"
    assert normalize_ean("4905 5204 90182") == "4905520490182"
    assert normalize_ean("123") == ""  # invalid GTIN length
    assert normalize_ean(None) == ""
    assert normalize_price("$1,299.99") == 1299.99
    assert normalize_price("1.299,99") == 1299.99
    assert normalize_price("abc") is None
    assert normalize_price(0) is None
    assert normalize_currency("usd") == "USD"
    assert normalize_in_stock("in stock") is True
    assert normalize_in_stock("Agotado") is False
    assert normalize_in_stock(3) is True
    assert normalize_in_stock(0) is False


def test_assign_match_keys_by_ean(catalog_df):
    matched = assign_match_keys(catalog_df)
    sony_keys = set(matched.loc[matched["ean"] == "4905520490182", "match_key"])
    assert sony_keys == {"EAN:4905520490182"}
    assert len(matched.loc[matched["ean"] == "4905520490182"]) == 3


def test_assign_match_keys_by_sku_when_no_ean(catalog_df):
    matched = assign_match_keys(catalog_df)
    watch = matched[matched["title"].str.contains("Galaxy Watch")]
    # Woo row has no EAN but the same normalized SKU as Shopify, so it joins
    # the cluster; the cluster key then prioritizes the Shopify EAN.
    assert len(watch) == 2
    assert set(watch["match_key"]) == {"EAN:8806095123456"}
    assert (watch["match_type"] == "ean").all()


def test_price_comparison(catalog_df):
    comparison = build_price_comparison(catalog_df)
    assert not comparison.empty
    sony = comparison[comparison["ean"] == "4905520490182"].iloc[0]
    assert sony["store_count"] == 3
    assert sony["min_price"] == 329.0
    assert sony["max_price"] == 349.99
    assert sony["cheapest_store"] == "Demo Woo Store"
    assert sony["price_gap_pct"] > 0
    multi = comparison[comparison["store_count"] > 1]
    assert len(multi) >= 4  # Sony, AirPods, Watch, Logitech


def test_detect_stockouts_without_previous(catalog_df):
    stockouts = detect_stockouts(catalog_df)
    titles = set(stockouts["title"])
    assert any("AirPods" in t for t in titles)       # Shopify variant unavailable
    assert any("Bose" in t for t in titles)          # Woo is_in_stock false
    assert any("Logitech" in t for t in titles)      # VTEX quantity 0
    assert len(stockouts) == 3


def test_detect_stockouts_against_previous(catalog_df):
    previous = catalog_df.copy()
    # Yesterday the Shopify AirPods were in stock; today they are not.
    mask = (previous["sku"] == "APLMTJV3AMA") & (previous["store_id"] == "demo-shopify")
    previous.loc[mask, "in_stock"] = True
    stockouts = detect_stockouts(catalog_df, previous)
    # Only the AirPods newly went out of stock vs. yesterday.
    assert len(stockouts) == 1
    assert "AirPods" in stockouts.iloc[0]["title"]
    assert stockouts.iloc[0]["store_id"] == "demo-shopify"


def test_compute_summary(catalog_df):
    summary = compute_summary(catalog_df)
    assert summary["total_products"] == 12
    assert summary["stores"] == 3
    assert summary["in_stock"] == 9
    assert summary["out_of_stock"] == 3
    assert summary["multi_store_groups"] >= 4
    assert summary["max_price_gap_pct"] > 0


def test_empty_inputs():
    empty = pd.DataFrame()
    assert build_price_comparison(empty).empty
    assert detect_stockouts(empty).empty
    assert compute_summary(empty)["total_products"] == 0
