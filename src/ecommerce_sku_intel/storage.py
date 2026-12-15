"""SQLite persistence for catalog snapshots.

Schema:
    snapshots(id, run_at, store_count, product_count, notes)
    products(id, snapshot_id FK, store fields..., match_key, match_type, raw_json)
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from .matcher import COLUMNS, assign_match_keys, normalize_dataframe

_PRODUCT_COLUMNS = [
    "store_id", "store_name", "platform", "external_id", "title",
    "normalized_title", "sku", "mpn", "ean", "brand", "price",
    "compare_at_price", "currency", "in_stock", "url", "match_key",
    "match_type", "match_confidence",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at TEXT NOT NULL,
    store_count INTEGER NOT NULL DEFAULT 0,
    product_count INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id) ON DELETE CASCADE,
    store_id TEXT NOT NULL DEFAULT '',
    store_name TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL DEFAULT '',
    external_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    normalized_title TEXT NOT NULL DEFAULT '',
    sku TEXT NOT NULL DEFAULT '',
    mpn TEXT NOT NULL DEFAULT '',
    ean TEXT NOT NULL DEFAULT '',
    brand TEXT NOT NULL DEFAULT '',
    price REAL,
    compare_at_price REAL,
    currency TEXT NOT NULL DEFAULT '',
    in_stock INTEGER NOT NULL DEFAULT 0,
    url TEXT NOT NULL DEFAULT '',
    match_key TEXT NOT NULL DEFAULT '',
    match_type TEXT NOT NULL DEFAULT '',
    match_confidence REAL,
    raw_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_products_snapshot ON products(snapshot_id);
CREATE INDEX IF NOT EXISTS idx_products_ean ON products(ean);
CREATE INDEX IF NOT EXISTS idx_products_sku ON products(sku);
"""


class SKUIntelStorage:
    """Thin SQLite wrapper: one row per product per snapshot run."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        if self.db_path.parent and str(self.db_path.parent) != "":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), timeout=30)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA busy_timeout = 30000")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "SKUIntelStorage":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- writes -----------------------------------------------------------
    def save_snapshot(self, df: pd.DataFrame, notes: str = "") -> int:
        """Persist a normalized catalog as a new snapshot; return its id."""
        data = assign_match_keys(df) if df is not None and not df.empty else normalize_dataframe(
            pd.DataFrame(columns=COLUMNS)
        )
        run_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        store_count = int(data["store_id"].nunique()) if not data.empty else 0
        cursor = self._conn.execute(
            "INSERT INTO snapshots (run_at, store_count, product_count, notes) VALUES (?, ?, ?, ?)",
            (run_at, store_count, int(len(data)), notes),
        )
        snapshot_id = int(cursor.lastrowid)
        rows = []
        for _, row in data.iterrows():
            raw = {c: (None if pd.isna(row.get(c)) else row.get(c)) for c in _PRODUCT_COLUMNS if c in data.columns}
            rows.append((
                snapshot_id,
                str(row.get("store_id") or ""), str(row.get("store_name") or ""),
                str(row.get("platform") or ""), str(row.get("external_id") or ""),
                str(row.get("title") or ""), str(row.get("normalized_title") or ""),
                str(row.get("sku") or ""), str(row.get("mpn") or ""),
                str(row.get("ean") or ""), str(row.get("brand") or ""),
                None if pd.isna(row.get("price")) else float(row["price"]),
                None if pd.isna(row.get("compare_at_price")) else float(row["compare_at_price"]),
                str(row.get("currency") or ""),
                1 if row.get("in_stock") else 0,
                str(row.get("url") or ""), str(row.get("match_key") or ""),
                str(row.get("match_type") or ""),
                None if pd.isna(row.get("match_confidence")) else float(row["match_confidence"]),
                json.dumps(raw, default=str, ensure_ascii=False),
            ))
        self._conn.executemany(
            f"INSERT INTO products (snapshot_id, {', '.join(_PRODUCT_COLUMNS)}, raw_json) "
            f"VALUES ({', '.join(['?'] * (len(_PRODUCT_COLUMNS) + 2))})",
            rows,
        )
        self._conn.commit()
        return snapshot_id

    # -- reads ------------------------------------------------------------
    def list_snapshots(self) -> pd.DataFrame:
        return pd.read_sql_query(
            "SELECT * FROM snapshots ORDER BY id", self._conn
        )

    def load_snapshot(self, snapshot_id: int) -> pd.DataFrame:
        df = pd.read_sql_query(
            "SELECT * FROM products WHERE snapshot_id = ? ORDER BY id",
            self._conn, params=(int(snapshot_id),),
        )
        return self._finalize(df)

    def load_latest_snapshot(self) -> tuple[int | None, pd.DataFrame]:
        row = self._conn.execute("SELECT MAX(id) AS id FROM snapshots").fetchone()
        if row is None or row["id"] is None:
            return None, pd.DataFrame(columns=COLUMNS)
        sid = int(row["id"])
        return sid, self.load_snapshot(sid)

    def load_previous_snapshot(self, snapshot_id: int) -> tuple[int | None, pd.DataFrame]:
        row = self._conn.execute(
            "SELECT MAX(id) AS id FROM snapshots WHERE id < ?", (int(snapshot_id),)
        ).fetchone()
        if row is None or row["id"] is None:
            return None, pd.DataFrame(columns=COLUMNS)
        sid = int(row["id"])
        return sid, self.load_snapshot(sid)

    @staticmethod
    def _finalize(df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return normalize_dataframe(pd.DataFrame(columns=COLUMNS))
        df = df.copy()
        if "in_stock" in df:
            df["in_stock"] = df["in_stock"].astype(bool)
        return normalize_dataframe(df)
