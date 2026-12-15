"""Regression tests for two silent bugs (no traceback, corrupted output):

1. exporter._format_workbook measured/formatted only column A on every
   iteration because iter_rows lacked min_col=col_idx.
2. matcher.normalize_currency stripped "$" before checking the symbol map.
"""

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from ecommerce_sku_intel.exporter import CURRENCY_FMT, PCT_FMT, export_report
from ecommerce_sku_intel.matcher import normalize_currency


def test_normalize_currency_symbol_checked_before_cleaning():
    assert normalize_currency("$") == "USD"
    assert normalize_currency(" $ ") == "USD"
    assert normalize_currency("€") == "EUR"
    assert normalize_currency("EUR") == "EUR"
    assert normalize_currency("cop") == "COP"
    assert normalize_currency("usd") == "USD"
    assert normalize_currency("") == ""


def test_exporter_formats_each_column_with_its_own_values(tmp_path, catalog_df):
    out = export_report(catalog_df, tmp_path / "report.xlsx")
    wb = load_workbook(out)
    ws = wb["Price_Comparison"]
    headers = {cell.value: cell.column for cell in ws[1]}

    def first_numeric_cell(header):
        col = headers[header]
        for row in range(2, ws.max_row + 1):
            cell = ws.cell(row=row, column=col)
            if isinstance(cell.value, (int, float)):
                return cell
        raise AssertionError(f"no numeric cell found in column {header}")

    assert first_numeric_cell("min_price").number_format == CURRENCY_FMT
    assert first_numeric_cell("max_price").number_format == CURRENCY_FMT
    assert first_numeric_cell("price_gap").number_format == CURRENCY_FMT
    assert first_numeric_cell("price_gap_pct").number_format == PCT_FMT
    # Non-price columns must NOT get currency formatting.
    title_cell = ws.cell(row=2, column=headers["title"])
    assert title_cell.number_format == "General"

    # Widths are computed from each column's OWN content: the long product
    # titles need a much wider column than the short price values.
    title_width = ws.column_dimensions[get_column_letter(headers["title"])].width
    price_width = ws.column_dimensions[get_column_letter(headers["min_price"])].width
    assert title_width is not None and price_width is not None
    assert title_width > price_width
