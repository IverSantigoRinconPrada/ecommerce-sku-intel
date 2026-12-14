"""Offline demo: load mock catalogs, save two snapshots, export Excel report.

Run from the project root:
    python examples/run_demo.py
Outputs:
    examples/demo.db            (SQLite, two snapshots)
    examples/demo_report.xlsx   (Price_Comparison / Stockouts / Summary_KPIs)
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ecommerce_sku_intel.cli import run_demo  # noqa: E402

if __name__ == "__main__":
    run_demo(
        db_path=ROOT / "examples" / "demo.db",
        output_path=ROOT / "examples" / "demo_report.xlsx",
        mock_dir=ROOT / "examples" / "mock_data",
    )
