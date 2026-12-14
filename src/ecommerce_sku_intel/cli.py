"""Command-line interface.

Commands:
    scan     Fetch public catalogs for stores in a JSON config, persist a snapshot.
    export   Build the Excel executive report from the latest snapshot in SQLite.
    compare  Same report, plus the largest price gaps printed to stdout.
    list     List stored snapshots.
    demo     Fully offline demo from bundled mock catalogs (no network).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

from .extractors import StoreConfig, extract_all, load_store_config, records_to_dataframe
from .exporter import export_from_storage, export_report
from .matcher import build_price_comparison, normalize_dataframe
from .storage import SKUIntelStorage


def _find_mock_dir(explicit: str | None = None) -> Path:
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    candidates.append(Path(__file__).resolve().parent / "data" / "mock_data")
    candidates.append(Path("examples/mock_data"))
    candidates.append(Path(__file__).resolve().parents[2] / "examples" / "mock_data")
    candidates.append(Path(__file__).resolve().parents[1] / "mock_data")
    for cand in candidates:
        if cand.is_dir():
            return cand
    raise FileNotFoundError(f"Mock data dir not found (tried: {candidates})")


def load_mock_catalogs(mock_dir: str | Path) -> pd.DataFrame:
    """Load the bundled offline mock catalogs (Shopify/Woo/VTEX JSON files)."""
    from .extractors import parse_shopify_products, parse_vtex_products, parse_wc_products

    mock_dir = Path(mock_dir)
    stores = {
        "shopify": StoreConfig("demo-shopify", "Demo Shopify Store", "shopify", "https://demo-shopify.example.com", "USD"),
        "woocommerce": StoreConfig("demo-woo", "Demo Woo Store", "woocommerce", "https://demo-woo.example.com", "USD"),
        "vtex": StoreConfig("demo-vtex", "Demo VTEX Store", "vtex", "https://demo-vtex.example.com", "USD"),
    }
    parsers = {"shopify": parse_shopify_products, "woocommerce": parse_wc_products, "vtex": parse_vtex_products}
    records = []
    for platform, store in stores.items():
        path = mock_dir / f"{platform}.json"
        if not path.exists():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        records.extend(parsers[platform](payload, store))
    return records_to_dataframe(records)


def _make_previous_snapshot(current: pd.DataFrame) -> pd.DataFrame:
    """Derive a plausible 'yesterday' catalog so the demo shows stockouts.

    The AirPods row that is out of stock today was in stock yesterday, and
    yesterday's headphone price was lower.
    """
    prev = current.copy()
    mask_airpods = prev["sku"].eq("APLMTJV3AMA") & prev["store_id"].eq("demo-shopify")
    prev.loc[mask_airpods, "in_stock"] = True
    mask_sony = prev["ean"].eq("4905520490182")
    prev.loc[mask_sony, "price"] = prev.loc[mask_sony, "price"].fillna(349.99) - 20.0
    return normalize_dataframe(prev)


def run_demo(db_path: str | Path = "examples/demo.db",
             output_path: str | Path = "examples/demo_report.xlsx",
             mock_dir: str | Path | None = None) -> Path:
    """Offline end-to-end demo: two snapshots + Excel report. Returns report path."""
    current = load_mock_catalogs(_find_mock_dir(str(mock_dir) if mock_dir else None))
    previous = _make_previous_snapshot(current)
    with SKUIntelStorage(db_path) as storage:
        storage.save_snapshot(previous, notes="demo: previous day (derived)")
        storage.save_snapshot(current, notes="demo: today (mock catalogs)")
    report = export_from_storage(db_path, output_path)
    print(f"Demo snapshots saved to {db_path}")
    print(f"Excel report written to {report}")
    return Path(report)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ecommerce-sku-intel",
        description="Competitive intelligence for Shopify / WooCommerce / VTEX catalogs.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="Fetch stores and save a SQLite snapshot")
    p_scan.add_argument("--config", required=True, help="Path to stores JSON config")
    p_scan.add_argument("--db", default="sku_intel.db", help="SQLite database path")
    p_scan.add_argument("--timeout", type=float, default=15)
    p_scan.add_argument("--retries", type=int, default=3)

    p_export = sub.add_parser("export", help="Export Excel report from SQLite")
    p_export.add_argument("--db", default="sku_intel.db")
    p_export.add_argument("--output", default="report.xlsx")
    p_export.add_argument("--snapshot-id", type=int, default=None)

    p_compare = sub.add_parser("compare", help="Export report and print top price gaps")
    p_compare.add_argument("--db", default="sku_intel.db")
    p_compare.add_argument("--output", default="report.xlsx")
    p_compare.add_argument("--snapshot-id", type=int, default=None)
    p_compare.add_argument("--top", type=int, default=10)

    p_list = sub.add_parser("list", help="List snapshots in the database")
    p_list.add_argument("--db", default="sku_intel.db")

    p_demo = sub.add_parser("demo", help="Run the offline demo with mock catalogs")
    p_demo.add_argument("--db", default="examples/demo.db")
    p_demo.add_argument("--output", default="examples/demo_report.xlsx")
    p_demo.add_argument("--mock-dir", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command == "scan":
        stores = load_store_config(args.config)
        print(f"Scanning {len(stores)} store(s)...")
        df = extract_all(stores, timeout=args.timeout, retries=args.retries)
        with SKUIntelStorage(args.db) as storage:
            sid = storage.save_snapshot(df, notes=f"scan from {args.config}")
        print(f"Saved snapshot {sid}: {len(df)} products from {df['store_id'].nunique() if not df.empty else 0} stores -> {args.db}")
        return 0

    if args.command == "export":
        path = export_from_storage(args.db, args.output, snapshot_id=args.snapshot_id)
        print(f"Report written to {path}")
        return 0

    if args.command == "compare":
        path = export_from_storage(args.db, args.output, snapshot_id=args.snapshot_id)
        print(f"Report written to {path}")
        with SKUIntelStorage(args.db) as storage:
            sid, current = storage.load_latest_snapshot() if args.snapshot_id is None else (
                args.snapshot_id, storage.load_snapshot(args.snapshot_id))
            _ = sid
        comparison = build_price_comparison(current)
        if not comparison.empty:
            print("\nTop price gaps:")
            print(comparison.head(args.top)[["match_key", "title", "price_gap_pct", "cheapest_store", "priciest_store"]].to_string(index=False))
        return 0

    if args.command == "list":
        with SKUIntelStorage(args.db) as storage:
            df = storage.list_snapshots()
        print(df.to_string(index=False) if not df.empty else "(no snapshots yet)")
        return 0

    if args.command == "demo":
        run_demo(db_path=args.db, output_path=args.output, mock_dir=args.mock_dir)
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
