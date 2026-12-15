"""Normalization and cross-store matching of catalog products.

The module is deliberately dependency-light (Pandas + stdlib regex/difflib) so
it can be unit-tested fully offline.
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

import pandas as pd

COLUMNS = [
    "store_id",
    "store_name",
    "platform",
    "external_id",
    "title",
    "normalized_title",
    "sku",
    "mpn",
    "ean",
    "brand",
    "price",
    "compare_at_price",
    "currency",
    "in_stock",
    "url",
    "match_key",
    "match_type",
    "match_confidence",
]

_TRUE_STRINGS = {
    "in stock", "instock", "in-stock", "available", "true", "1", "yes",
    "y", "en stock", "disponible", "active",
}
_FALSE_STRINGS = {
    "out of stock", "outofstock", "out-of-stock", "unavailable", "false",
    "0", "no", "n", "agotado", "sin stock", "inactive", "sold out",
}


def strip_accents(text: str) -> str:
    """Remove accents/diacritics from a string."""
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(ch)
    )


def normalize_title(value: object) -> str:
    """Lower-case, accent-free, punctuation-free title for fuzzy matching."""
    if value is None:
        return ""
    text = strip_accents(str(value)).lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _alnum_upper(value: object) -> str:
    if value is None:
        return ""
    return re.sub(r"[^A-Z0-9]", "", strip_accents(str(value)).upper())


def normalize_sku(value: object) -> str:
    """Canonical SKU: upper-case alphanumeric only."""
    return _alnum_upper(value)


def normalize_mpn(value: object) -> str:
    """Canonical manufacturer part number: upper-case alphanumeric only."""
    return _alnum_upper(value)


def normalize_ean(value: object) -> str:
    """Canonical GTIN/EAN: digits only, kept only for valid GTIN lengths."""
    if value is None:
        return ""
    # Floats coming from spreadsheets (e.g. 4905520...) lose precision; only
    # accept integral floats that are safely representable.
    if isinstance(value, float):
        if not value.is_integer():
            return ""
        value = int(value)
    digits = re.sub(r"\D", "", str(value))
    if len(digits) in {8, 12, 13, 14}:
        return digits
    return ""


def normalize_brand(value: object) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", strip_accents(str(value))).strip().lower()


def normalize_currency(value: object, default: str = "") -> str:
    if value is None or str(value).strip() == "":
        return default.upper() if default else ""
    # Symbols must be checked BEFORE stripping non-letters: "$" would become "".
    raw = str(value).strip()
    symbols = {"$": "USD", "€": "EUR", "EUR": "EUR", "COP": "COP"}
    if raw in symbols:
        return symbols[raw]
    text = re.sub(r"[^A-Za-z]", "", raw).upper()
    if text in symbols:
        return symbols[text]
    return text[:3]


def normalize_price(value: object) -> float | None:
    """Parse prices given as numbers or localized strings (``$1.299,99``).

    Deterministic separator heuristic (after stripping currency symbols and
    whitespace):

    * Both ``,`` and ``.`` present: the *last* separator is the decimal
      separator (``$1,299.99`` / ``1.299,99`` -> ``1299.99``).
    * Only one separator kind present and the text fully matches
      ``\\d{1,3}([.,]\\d{3})+`` (e.g. Colombian ``$ 149.900``,
      ``1,299``, ``1.299.900``): separators are *thousands* separators and
      are removed (``149900``, ``1299``, ``1299900``).
    * Otherwise the single separator is decimal (``12,34`` -> ``12.34``,
      ``1299.99`` -> ``1299.99``).

    Empty strings, non-numeric text (e.g. ``"Agotado"``), ``None``/NaN and
    non-positive values yield ``None``. The thousands heuristic is a
    deliberate trade-off: a lone ``1.234`` reads as 1234, not 1.234.
    """
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        price = float(value)
        return price if price > 0 else None
    text = str(value).strip().replace("$", "").replace("€", "").strip()
    text = re.sub(r"\s+", "", text)
    if not text:
        return None
    if "," in text and "." in text:
        # 1.299,99 (EU) or 1,299.99 (US): the last separator is decimal.
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text or "." in text:
        sep = "," if "," in text else "."
        if re.fullmatch(rf"\d{{1,3}}({re.escape(sep)}\d{{3}})+", text):
            text = text.replace(sep, "")
        else:
            text = text.replace(sep, ".")
    try:
        price = float(text)
    except ValueError:
        return None
    return price if price > 0 else None


def normalize_in_stock(value: object) -> bool:
    """Coerce the many platform-specific availability representations to bool."""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value > 0
    text = strip_accents(str(value)).strip().lower()
    if text in _TRUE_STRINGS:
        return True
    if text in _FALSE_STRINGS:
        return False
    return text in _TRUE_STRINGS


def normalize_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Return a copy of ``df`` with canonical columns and normalized values."""
    out = df.copy()
    for col in COLUMNS:
        if col not in out.columns:
            out[col] = ""
    out["title"] = out["title"].fillna("").astype(str).str.strip()
    out["normalized_title"] = out["normalized_title"].fillna("").astype(str)
    # Recompute normalized_title when missing/stale.
    empty = out["normalized_title"].str.strip() == ""
    out.loc[empty, "normalized_title"] = out.loc[empty, "title"].map(normalize_title)
    out["sku"] = out["sku"].map(normalize_sku)
    out["mpn"] = out["mpn"].map(normalize_mpn)
    out["ean"] = out["ean"].map(normalize_ean)
    out["brand"] = out["brand"].map(normalize_brand)
    out["currency"] = out["currency"].map(lambda v: normalize_currency(v))
    out["price"] = out["price"].map(normalize_price)
    out["compare_at_price"] = out["compare_at_price"].map(normalize_price)
    out["in_stock"] = out["in_stock"].map(normalize_in_stock)
    for col in ("store_id", "store_name", "platform", "external_id", "url"):
        out[col] = out[col].fillna("").astype(str).str.strip()
    out["match_key"] = out["match_key"].fillna("").astype(str)
    out["match_type"] = out["match_type"].fillna("").astype(str)
    out["match_confidence"] = pd.to_numeric(out["match_confidence"], errors="coerce")
    return out[COLUMNS + [c for c in out.columns if c not in COLUMNS]].reset_index(drop=True)


def _title_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def assign_match_keys(df: pd.DataFrame, fuzzy_threshold: float = 0.88) -> pd.DataFrame:
    """Cluster rows that represent the same product across stores.

    Priority: shared EAN > shared MPN > shared normalized SKU > fuzzy title
    (with compatible brand). Sets ``match_key``, ``match_type`` and
    ``match_confidence`` columns.
    """
    out = normalize_dataframe(df)
    if out.empty:
        out["match_key"] = pd.Series(dtype=str)
        out["match_type"] = pd.Series(dtype=str)
        out["match_confidence"] = pd.Series(dtype=float)
        return out

    uf = _UnionFind(len(out))
    confidence: dict[int, float] = {i: 0.5 for i in range(len(out))}

    def union_by(column: str, score: float) -> None:
        groups: dict[str, list[int]] = {}
        for idx, value in enumerate(out[column].tolist()):
            if value:
                groups.setdefault(str(value), []).append(idx)
        for members in groups.values():
            if len(members) > 1:
                for other in members[1:]:
                    uf.union(members[0], other)
                for m in members:
                    confidence[m] = max(confidence[m], score)

    union_by("ean", 1.0)
    union_by("mpn", 0.98)
    union_by("sku", 0.95)

    # Fuzzy title pass (O(n^2) is fine for catalog snapshots of a few 10k rows;
    # exact-key unions above already handled the common cases).
    titles = out["normalized_title"].tolist()
    brands = out["brand"].tolist()
    n = len(out)
    for i in range(n):
        if not titles[i]:
            continue
        for j in range(i + 1, n):
            if uf.find(i) == uf.find(j):
                continue
            if brands[i] and brands[j] and brands[i] != brands[j]:
                continue
            score = _title_similarity(titles[i], titles[j])
            if score >= fuzzy_threshold:
                uf.union(i, j)
                confidence[i] = max(confidence[i], score)
                confidence[j] = max(confidence[j], score)

    clusters: dict[int, list[int]] = {}
    for idx in range(n):
        clusters.setdefault(uf.find(idx), []).append(idx)

    match_keys = [""] * n
    match_types = [""] * n
    for members in clusters.values():
        eans = [out.at[m, "ean"] for m in members if out.at[m, "ean"]]
        mpns = [out.at[m, "mpn"] for m in members if out.at[m, "mpn"]]
        skus = [out.at[m, "sku"] for m in members if out.at[m, "sku"]]
        if eans:
            key, mtype = f"EAN:{eans[0]}", "ean"
        elif mpns:
            key, mtype = f"MPN:{mpns[0]}", "mpn"
        elif skus:
            key, mtype = f"SKU:{skus[0]}", "sku"
        else:
            key = f"TITLE:{out.at[members[0], 'normalized_title']}"
            mtype = "title_fuzzy" if len(members) > 1 else "unmatched"
        for m in members:
            match_keys[m] = key
            match_types[m] = mtype
            if len(members) == 1 and not (eans or mpns or skus):
                confidence[m] = 0.5

    out["match_key"] = match_keys
    out["match_type"] = match_types
    out["match_confidence"] = [round(float(confidence[i]), 4) for i in range(n)]
    return out


def build_price_comparison(df: pd.DataFrame) -> pd.DataFrame:
    """One row per matched product group with cross-store price stats."""
    columns = [
        "match_key", "match_type", "title", "brand", "ean", "mpn", "sku",
        "currency", "store_count", "stores", "min_price", "max_price",
        "avg_price", "price_gap", "price_gap_pct", "cheapest_store",
        "priciest_store", "in_stock_stores", "any_in_stock",
    ]
    if df is None or df.empty:
        return pd.DataFrame(columns=columns)
    matched = assign_match_keys(df)

    rows: list[dict] = []
    for key, group in matched.groupby("match_key", sort=True):
        priced = group.dropna(subset=["price"])
        if priced.empty:
            min_p = max_p = avg_p = gap = gap_pct = None
            cheapest = priciest = ""
        else:
            min_p = float(priced["price"].min())
            max_p = float(priced["price"].max())
            avg_p = float(priced["price"].mean())
            gap = round(max_p - min_p, 2)
            gap_pct = round(((max_p - min_p) / min_p * 100) if min_p else 0.0, 2)
            cheapest = str(priced.loc[priced["price"].idxmin(), "store_name"])
            priciest = str(priced.loc[priced["price"].idxmax(), "store_name"])
        first = group.iloc[0]
        rows.append({
            "match_key": key,
            "match_type": first["match_type"],
            "title": first["title"],
            "brand": first["brand"],
            "ean": next((v for v in group["ean"] if v), ""),
            "mpn": next((v for v in group["mpn"] if v), ""),
            "sku": next((v for v in group["sku"] if v), ""),
            "currency": next((v for v in group["currency"] if v), ""),
            "store_count": int(group["store_id"].nunique()) if "store_id" in group else len(group),
            "stores": "; ".join(sorted(set(group["store_name"].astype(str)))),
            "min_price": min_p,
            "max_price": max_p,
            "avg_price": round(avg_p, 2) if avg_p is not None else None,
            "price_gap": gap,
            "price_gap_pct": gap_pct,
            "cheapest_store": cheapest,
            "priciest_store": priciest,
            "in_stock_stores": int(group["in_stock"].sum()),
            "any_in_stock": bool(group["in_stock"].any()),
        })
    result = pd.DataFrame(rows, columns=columns)
    if not result.empty:
        result = result.sort_values(
            ["price_gap_pct", "store_count"], ascending=[False, False]
        ).reset_index(drop=True)
    return result


def detect_stockouts(
    current: pd.DataFrame,
    previous: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Detect stockouts.

    With ``previous``: products in stock before and out of stock now
    (matched jointly so keys are comparable). Without it: every currently
    out-of-stock row.
    """
    cols = [
        "store_id", "store_name", "platform", "title", "sku", "mpn", "ean",
        "brand", "price", "currency", "url", "match_key",
    ]
    if current is None or current.empty:
        return pd.DataFrame(columns=cols)
    if previous is None or previous.empty:
        cur = assign_match_keys(current)
        out = cur[~cur["in_stock"]]
        return out[cols].reset_index(drop=True) if not out.empty else pd.DataFrame(columns=cols)

    prev = normalize_dataframe(previous)
    cur = normalize_dataframe(current)
    combined = pd.concat([prev.assign(_split="prev"), cur.assign(_split="cur")], ignore_index=True)
    # Keep the split marker aside: assign_match_keys would treat it as an extra column.
    split = combined["_split"].copy()
    matched = assign_match_keys(combined.drop(columns=["_split"]))
    matched["_split"] = split.values
    # A stockout is per store: the same store had this product in stock before.
    prev_in_stock = matched.loc[
        (matched["_split"] == "prev") & (matched["in_stock"]), ["store_id", "match_key"]
    ]
    in_stock_before = set(map(tuple, prev_in_stock.to_numpy()))
    cur_rows = matched[(matched["_split"] == "cur") & (~matched["in_stock"])]
    out = cur_rows[
        cur_rows.apply(lambda r: (r["store_id"], r["match_key"]) in in_stock_before, axis=1)
    ]
    return out[cols].reset_index(drop=True) if not out.empty else pd.DataFrame(columns=cols)


def compute_summary(
    current: pd.DataFrame,
    previous: pd.DataFrame | None = None,
) -> dict:
    """Executive KPIs for a snapshot (optionally vs. a previous snapshot)."""
    if current is None or current.empty:
        return {
            "total_products": 0, "stores": 0, "in_stock": 0, "out_of_stock": 0,
            "stock_rate_pct": 0.0, "avg_price": None, "min_price": None,
            "max_price": None, "brands": 0, "matched_groups": 0,
            "multi_store_groups": 0, "stockouts": 0, "max_price_gap_pct": 0.0,
        }
    cur = assign_match_keys(current)
    comparison = build_price_comparison(cur)
    stockouts = detect_stockouts(cur, previous)
    priced = cur.dropna(subset=["price"])
    total = len(cur)
    in_stock = int(cur["in_stock"].sum())
    return {
        "total_products": total,
        "stores": int(cur["store_id"].nunique()),
        "in_stock": in_stock,
        "out_of_stock": total - in_stock,
        "stock_rate_pct": round(in_stock / total * 100, 2) if total else 0.0,
        "avg_price": round(float(priced["price"].mean()), 2) if not priced.empty else None,
        "min_price": round(float(priced["price"].min()), 2) if not priced.empty else None,
        "max_price": round(float(priced["price"].max()), 2) if not priced.empty else None,
        "brands": int(cur.loc[cur["brand"] != "", "brand"].nunique()),
        "matched_groups": int((comparison["store_count"] > 1).sum()) if not comparison.empty else 0,
        "multi_store_groups": int((comparison["store_count"] > 1).sum()) if not comparison.empty else 0,
        "stockouts": int(len(stockouts)),
        "max_price_gap_pct": float(comparison["price_gap_pct"].max()) if not comparison.empty and comparison["price_gap_pct"].notna().any() else 0.0,
    }


def summary_to_dataframe(summary: dict) -> pd.DataFrame:
    """Render a KPI dict as a two-column DataFrame for Excel export."""
    labels = {
        "total_products": "Total products",
        "stores": "Stores monitored",
        "in_stock": "In stock",
        "out_of_stock": "Out of stock",
        "stock_rate_pct": "Stock rate (%)",
        "avg_price": "Average price",
        "min_price": "Minimum price",
        "max_price": "Maximum price",
        "brands": "Brands",
        "matched_groups": "Products matched across stores",
        "multi_store_groups": "Multi-store product groups",
        "stockouts": "Detected stockouts",
        "max_price_gap_pct": "Max price gap (%)",
    }
    return pd.DataFrame(
        [{"metric": labels.get(k, k), "value": v} for k, v in summary.items()]
    )
