"""Audit edge cases: price heuristic, sparse parsers, packaged demo data,
SQLite locking/persistence, HTTP retries and 35-store offline parsing."""

import copy
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import pytest
import requests

import ecommerce_sku_intel.cli as cli_module
import ecommerce_sku_intel.extractors as extractors
from ecommerce_sku_intel.cli import _find_mock_dir, load_mock_catalogs
from ecommerce_sku_intel.extractors import (
    DEFAULT_RETRIES,
    StoreConfig,
    fetch_json,
    parse_shopify_products,
    parse_vtex_products,
    parse_wc_products,
    records_to_dataframe,
)
from ecommerce_sku_intel.matcher import build_price_comparison, normalize_price
from ecommerce_sku_intel.storage import SKUIntelStorage

REPO_ROOT = Path(__file__).resolve().parents[1]
PKG_MOCK_DIR = Path(cli_module.__file__).resolve().parent / "data" / "mock_data"

SHOPIFY = StoreConfig("s1", "Shop", "shopify", "https://x.example.com", "USD")
WOO = StoreConfig("w1", "Woo", "woocommerce", "https://y.example.com", "USD")
VTEX = StoreConfig("v1", "Vtex", "vtex", "https://z.example.com", "USD")


# ---------------------------------------------------------------------------
# 1) Packaged demo data (works without repo examples/)
# ---------------------------------------------------------------------------

def test_packaged_mock_data_exists_and_matches_examples():
    assert PKG_MOCK_DIR.is_dir()
    packaged = sorted(p.name for p in PKG_MOCK_DIR.glob("*.json"))
    assert packaged == ["shopify.json", "vtex.json", "woocommerce.json"]
    for name in packaged:
        expected = json.loads((REPO_ROOT / "examples" / "mock_data" / name).read_text(encoding="utf-8"))
        actual = json.loads((PKG_MOCK_DIR / name).read_text(encoding="utf-8"))
        assert actual == expected


def test_packaged_mock_data_declared_in_pyproject():
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "[tool.setuptools.package-data]" in text
    assert 'ecommerce_sku_intel = ["data/mock_data/*.json"]' in text


def test_find_mock_dir_prefers_package_data_without_examples(tmp_path, monkeypatch):
    # Simulate running from a cwd with no examples/ directory.
    monkeypatch.chdir(tmp_path)
    assert _find_mock_dir() == PKG_MOCK_DIR


def test_find_mock_dir_explicit_wins(tmp_path):
    assert _find_mock_dir(str(tmp_path)) == tmp_path


def test_load_mock_catalogs_from_package_data_returns_rows():
    df = load_mock_catalogs(PKG_MOCK_DIR)
    assert len(df) == 12
    assert set(df["store_id"]) == {"demo-shopify", "demo-woo", "demo-vtex"}


# ---------------------------------------------------------------------------
# 2) normalize_price multi-currency edges
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("$1,299.99", 1299.99),
    ("1.299,99", 1299.99),
    ("$1.299,99", 1299.99),
    ("1,299.99", 1299.99),
    ("149.900,00", 149900.0),
    ("$ 149.900", 149900.0),   # Colombian thousands separator
    ("149.900", 149900.0),
    ("$149.900", 149900.0),
    ("149,900", 149900.0),
    ("1,299", 1299.0),         # single sep + 3-digit group -> thousands
    ("1.299.900", 1299900.0),
    ("1,299,900", 1299900.0),
    ("12,34", 12.34),          # single sep, non-3-digit tail -> decimal
    ("999,99", 999.99),
    ("999.99", 999.99),
    ("1299.99", 1299.99),
    ("999", 999.0),
    ("", None),
    ("   ", None),
    ("Agotado", None),
    ("abc", None),
    ("$", None),
    ("0", None),
    ("-5", None),
    (None, None),
])
def test_normalize_price_edges(raw, expected):
    assert normalize_price(raw) == expected


def test_normalize_price_numeric_and_bool():
    assert normalize_price(149900) == 149900.0
    assert normalize_price(149.9) == 149.9
    assert normalize_price(0) is None
    assert normalize_price(float("nan")) is None
    assert normalize_price(True) is None  # bool is not a price


# ---------------------------------------------------------------------------
# 3) Sparse-payload parser robustness
# ---------------------------------------------------------------------------

def test_shopify_sparse_payloads_do_not_crash():
    assert parse_shopify_products({}, SHOPIFY) == []
    assert parse_shopify_products({"products": None}, SHOPIFY) == []
    assert parse_shopify_products(None, SHOPIFY) == []
    assert parse_shopify_products({"products": [None]}, SHOPIFY) == []

    records = parse_shopify_products({"products": [{}]}, SHOPIFY)
    assert len(records) == 1 and records[0]["title"] == ""

    records = parse_shopify_products(
        {"products": [{"title": None, "handle": None, "vendor": None,
                       "variants": [{"sku": None, "barcode": None, "price": None, "id": None}]}]},
        SHOPIFY,
    )
    assert len(records) == 1
    assert records[0]["title"] == "" and records[0]["sku"] == ""
    assert "None" not in records[0]["url"] and "None" not in records[0]["external_id"]

    records = parse_shopify_products(
        {"products": [{"title": "X", "variants": [None]}]}, SHOPIFY,
    )
    assert len(records) == 1 and records[0]["title"] == "X"

    df = records_to_dataframe(parse_shopify_products(
        {"products": [{"title": "X", "variants": [{"sku": "A", "price": "Agotado"}]}]}, SHOPIFY,
    ))
    assert len(df) == 1 and pd.isna(df.iloc[0]["price"])


def test_wc_sparse_payloads_do_not_crash():
    assert parse_wc_products(None, WOO) == []
    assert parse_wc_products([None], WOO) == []
    assert len(parse_wc_products([{}], WOO)) == 1

    records = parse_wc_products(
        [{"name": None, "sku": None, "price": None, "id": None,
          "currency_minor_unit": None, "attributes": None}], WOO,
    )
    assert records[0]["title"] == "" and records[0]["sku"] == ""
    assert "None" not in records[0]["external_id"]

    # Invalid minor-unit falls back to 2 instead of raising ValueError.
    records = parse_wc_products(
        [{"name": "X", "price": "32900", "currency_minor_unit": "bad"}], WOO,
    )
    assert records[0]["price"] == 329.0

    records = parse_wc_products(
        [{"name": "X", "attributes": [None, {"name": "EAN", "options": "4905520490182"}]}], WOO,
    )
    assert records[0]["ean"] == "4905520490182"


def test_vtex_sparse_payloads_do_not_crash():
    assert parse_vtex_products(None, VTEX) == []
    assert parse_vtex_products([None], VTEX) == []
    assert len(parse_vtex_products([{}], VTEX)) == 1

    records = parse_vtex_products(
        [{"productName": None, "items": [{"itemId": None, "ean": None,
                                          "sellers": None, "referenceId": None}],
          "linkText": None}], VTEX,
    )
    assert records[0]["title"] == "" and records[0]["in_stock"] is False

    records = parse_vtex_products(
        [{"items": [{"sellers": [None]}]}, {"items": [None]}], VTEX,
    )
    assert len(records) == 2

    # Non-numeric AvailableQuantity must not crash int().
    records = parse_vtex_products(
        [{"productName": "X", "items": [{"sellers": [{"commertialOffer": {
            "AvailableQuantity": "many", "Price": 10}}]}]}], VTEX,
    )
    assert records[0]["in_stock"] is False

    # referenceId list without a matching KeyName must not leak str(list) into mpn.
    records = parse_vtex_products(
        [{"productName": "X", "items": [{"referenceId": [{"KeyName": "Other", "Value": "Z"}], "sellers": []}]}], VTEX,
    )
    assert records[0]["mpn"] == ""

    df = records_to_dataframe(records)
    assert len(df) == 1


# ---------------------------------------------------------------------------
# 4) SQLite busy-timeout / persistence
# ---------------------------------------------------------------------------

def test_sqlite_busy_timeout_pragma(tmp_path):
    with SKUIntelStorage(tmp_path / "t.db") as storage:
        value = storage._conn.execute("PRAGMA busy_timeout").fetchone()[0]
    assert value == 30000


def test_sqlite_close_reopen_persistence(tmp_path, catalog_df):
    db = tmp_path / "persist.db"
    with SKUIntelStorage(db) as storage:
        sid = storage.save_snapshot(catalog_df, notes="persist-check")
    with SKUIntelStorage(db) as storage:
        loaded_id, loaded = storage.load_latest_snapshot()
        assert loaded_id == sid
        assert len(loaded) == len(catalog_df)
        assert len(storage.list_snapshots()) == 1
        sony = loaded[loaded["ean"] == "4905520490182"]
        assert len(sony) == 3


# ---------------------------------------------------------------------------
# 5) HTTP retries (429 then success, max 3 attempts by default)
# ---------------------------------------------------------------------------

class _FakeResponse:
    def __init__(self, payload=None, fail=False):
        self._payload = payload if payload is not None else {"ok": True}
        self._fail = fail

    def raise_for_status(self):
        if self._fail:
            raise requests.HTTPError("429 Client Error: Too Many Requests")

    def json(self):
        return self._payload


class _FakeSession:
    def __init__(self, outcomes):
        self._outcomes = list(outcomes)
        self.calls = 0

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls += 1
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def close(self):
        pass


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(extractors.time, "sleep", lambda _seconds: None)


def test_fetch_json_retries_after_429(no_sleep):
    session = _FakeSession([_FakeResponse(fail=True), _FakeResponse({"ok": 1})])
    assert fetch_json("https://x.example.com/p", session=session) == {"ok": 1}
    assert session.calls == 2


def test_fetch_json_retries_when_get_raises_http_error(no_sleep):
    session = _FakeSession([requests.HTTPError("429"), _FakeResponse({"ok": 2})])
    assert fetch_json("https://x.example.com/p", session=session) == {"ok": 2}
    assert session.calls == 2


def test_fetch_json_default_max_three_attempts(no_sleep):
    assert DEFAULT_RETRIES == 3
    session = _FakeSession([_FakeResponse(fail=True)] * 10)
    with pytest.raises(RuntimeError):
        fetch_json("https://x.example.com/p", session=session)
    assert session.calls == 3


def test_fetch_json_retries_one_attempt(no_sleep):
    session = _FakeSession([_FakeResponse(fail=True)] * 5)
    with pytest.raises(RuntimeError):
        fetch_json("https://x.example.com/p", session=session, retries=1)
    assert session.calls == 1


# ---------------------------------------------------------------------------
# 6) Parallel multi-store: 35 stores offline
# ---------------------------------------------------------------------------

def _load_fixture(name):
    return json.loads((Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8"))


def test_thirtyfive_stores_parse_and_normalize_offline():
    parsers = {
        "shopify": (parse_shopify_products, _load_fixture("shopify.json")),
        "woocommerce": (parse_wc_products, _load_fixture("woocommerce.json")),
        "vtex": (parse_vtex_products, _load_fixture("vtex.json")),
    }
    platforms = ["shopify", "woocommerce", "vtex"]

    def build(i):
        platform = platforms[i % 3]
        parser, payload = parsers[platform]
        store = StoreConfig(f"store-{i:02d}", f"Store {i:02d}", platform,
                            f"https://store{i}.example.com", "USD")
        return parser(copy.deepcopy(payload), store)

    with ThreadPoolExecutor(max_workers=8) as pool:
        batches = list(pool.map(build, range(35)))
    records = [record for batch in batches for record in batch]

    df = records_to_dataframe(records)
    assert len(df) >= 35
    assert df["store_id"].nunique() == 35
    assert len(records) == len(df)

    comparison = build_price_comparison(df)
    assert not comparison.empty
    assert comparison["store_count"].max() == 35
