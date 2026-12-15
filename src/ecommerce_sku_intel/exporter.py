"""Formatted Excel (.xlsx) reporting with pandas + openpyxl."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .matcher import build_price_comparison, compute_summary, detect_stockouts, summary_to_dataframe
from .storage import SKUIntelStorage

PRICE_COLUMNS = {"min_price", "max_price", "avg_price", "price_gap", "price", "compare_at_price", "avg_price"}
PCT_COLUMNS = {"price_gap_pct", "stock_rate_pct"}
CURRENCY_FMT = '"$"#,##0.00'
PCT_FMT = '0.00"%"'
HEADER_FILL = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
HEADER_FONT = Font(bold=True, color="FFFFFF")


def _format_workbook(path: Path) -> None:
    from openpyxl import load_workbook

    wb = load_workbook(path)
    for ws in wb.worksheets:
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.freeze_panes = "A2"
        if ws.max_column > 0 and ws.max_row > 1:
            ws.auto_filter.ref = ws.dimensions
        headers = [c.value for c in ws[1]]
        for cell in ws[1]:
            cell.fill = HEADER_FILL
            cell.font = HEADER_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for col_idx, header in enumerate(headers, start=1):
            letter = get_column_letter(col_idx)
            max_len = len(str(header or ""))
            for row in ws.iter_rows(min_row=2, min_col=col_idx, max_col=col_idx, max_row=min(ws.max_row, 200)):
                cell = row[0]
                if cell.value is not None:
                    max_len = max(max_len, len(str(cell.value)))
                    if header in PRICE_COLUMNS and isinstance(cell.value, (int, float)):
                        cell.number_format = CURRENCY_FMT
                    elif header in PCT_COLUMNS and isinstance(cell.value, (int, float)):
                        cell.number_format = PCT_FMT
            ws.column_dimensions[letter].width = min(50, max(12, max_len + 2))
        ws.row_dimensions[1].height = 30
    wb.save(path)


def export_report(
    current: pd.DataFrame,
    output_path: str | Path,
    previous: pd.DataFrame | None = None,
) -> Path:
    """Write the executive workbook: Price_Comparison, Stockouts, Summary_KPIs."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    comparison = build_price_comparison(current)
    stockouts = detect_stockouts(current, previous)
    summary = summary_to_dataframe(compute_summary(current, previous))

    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        comparison.to_excel(writer, sheet_name="Price_Comparison", index=False)
        stockouts.to_excel(writer, sheet_name="Stockouts", index=False)
        summary.to_excel(writer, sheet_name="Summary_KPIs", index=False)

    _format_workbook(output_path)
    return output_path


def export_from_storage(
    db_path: str | Path,
    output_path: str | Path,
    snapshot_id: int | None = None,
) -> Path:
    """Load the latest snapshot (+ its predecessor) from SQLite and export."""
    with SKUIntelStorage(db_path) as storage:
        if snapshot_id is None:
            snapshot_id, current = storage.load_latest_snapshot()
        else:
            current = storage.load_snapshot(snapshot_id)
        _, previous = (None, pd.DataFrame())
        if snapshot_id is not None:
            _, previous = storage.load_previous_snapshot(snapshot_id)
            if previous.empty:
                previous = None
    return export_report(current, output_path, previous=previous)
