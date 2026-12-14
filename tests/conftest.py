"""Shared offline fixtures built from realistic mock JSON payloads."""

import json
from pathlib import Path

import pandas as pd
import pytest

from ecommerce_sku_intel.cli import load_mock_catalogs
from ecommerce_sku_intel.extractors import (
    StoreConfig,
    parse_shopify_products,
    parse_vtex_products,
    parse_wc_products,
    records_to_dataframe,
)

FIXTURES = Path(__file__).parent / "fixtures"
STORES = {
    "shopify": StoreConfig("demo-shopify", "Demo Shopify Store", "shopify", "https://demo-shopify.example.com", "USD"),
    "woocommerce": StoreConfig("demo-woo", "Demo Woo Store", "woocommerce", "https://demo-woo.example.com", "USD"),
    "vtex": StoreConfig("demo-vtex", "Demo VTEX Store", "vtex", "https://demo-vtex.example.com", "USD"),
}


def _load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def shopify_payload():
    return _load("shopify.json")


@pytest.fixture(scope="session")
def woo_payload():
    return _load("woocommerce.json")


@pytest.fixture(scope="session")
def vtex_payload():
    return _load("vtex.json")


@pytest.fixture(scope="session")
def stores():
    return STORES


@pytest.fixture(scope="session")
def catalog_df() -> pd.DataFrame:
    """Combined normalized catalog from the three mock platform payloads."""
    records = []
    records += parse_shopify_products(_load("shopify.json"), STORES["shopify"])
    records += parse_wc_products(_load("woocommerce.json"), STORES["woocommerce"])
    records += parse_vtex_products(_load("vtex.json"), STORES["vtex"])
    return records_to_dataframe(records)


@pytest.fixture(scope="session")
def mock_catalog_df() -> pd.DataFrame:
    """Same catalog loaded through the CLI demo loader (examples/mock_data/)."""
    examples_mock = Path(__file__).resolve().parents[1] / "examples" / "mock_data"
    if examples_mock.is_dir():
        return load_mock_catalogs(examples_mock)
    return catalog_df_fallback()


def catalog_df_fallback() -> pd.DataFrame:  # pragma: no cover
    records = []
    records += parse_shopify_products(_load("shopify.json"), STORES["shopify"])
    records += parse_wc_products(_load("woocommerce.json"), STORES["woocommerce"])
    records += parse_vtex_products(_load("vtex.json"), STORES["vtex"])
    return records_to_dataframe(records)
