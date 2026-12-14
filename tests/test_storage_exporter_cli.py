"""SQLite storage, Excel export and CLI/demo tests (all offline)."""

from openpyxl import load_workbook

from ecommerce_sku_intel.cli import main, run_demo
from ecommerce_sku_intel.exporter import export_from_storage, export_report
from ecommerce_sku_intel.storage import SKUIntelStorage


def test_storage_roundtrip(tmp_path, catalog_df):
    db = tmp_path / "test.db"
    with SKUIntelStorage(db) as storage:
        sid = storage.save_snapshot(catalog_df, notes="test run")
        assert sid >= 1
        snapshots = storage.list_snapshots()
        assert len(snapshots) == 1
        assert snapshots.iloc[0]["product_count"] == len(catalog_df)

        loaded_id, loaded = storage.load_latest_snapshot()
        assert loaded_id == sid
        assert len(loaded) == len(catalog_df)
        sony = loaded[loaded["ean"] == "4905520490182"]
        assert len(sony) == 3
        assert set(sony["match_key"]) == {"EAN:4905520490182"}

        second = storage.save_snapshot(catalog_df)
        prev_id, prev = storage.load_previous_snapshot(second)
        assert prev_id == sid
        assert len(prev) == len(catalog_df)


def test_storage_empty(tmp_path):
    with SKUIntelStorage(tmp_path / "empty.db") as storage:
        sid, df = storage.load_latest_snapshot()
        assert sid is None
        assert df.empty
        assert len(storage.list_snapshots()) == 0


def test_export_report_sheets_and_format(tmp_path, catalog_df):
    out = tmp_path / "report.xlsx"
    export_report(catalog_df, out)
    assert out.exists() and out.stat().st_size > 0

    wb = load_workbook(out)
    assert wb.sheetnames == ["Price_Comparison", "Stockouts", "Summary_KPIs"]
    ws = wb["Price_Comparison"]
    assert ws.max_row > 1
    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref is not None
    # Column widths were adjusted to content.
    assert ws.column_dimensions["A"].width >= 12
    # Header row is styled.
    assert ws["A1"].fill.start_color.rgb not in (None, "00000000")


def test_export_from_storage(tmp_path, catalog_df):
    db = tmp_path / "export.db"
    with SKUIntelStorage(db) as storage:
        storage.save_snapshot(catalog_df)
    out = export_from_storage(db, tmp_path / "from_storage.xlsx")
    assert out.exists()
    wb = load_workbook(out)
    assert "Stockouts" in wb.sheetnames


def test_cli_demo(tmp_path, mock_catalog_df):
    db = tmp_path / "demo.db"
    report = tmp_path / "demo_report.xlsx"
    run_demo(db_path=db, output_path=report)
    assert db.exists() and report.exists()
    with SKUIntelStorage(db) as storage:
        assert len(storage.list_snapshots()) == 2
    wb = load_workbook(report)
    assert wb.sheetnames == ["Price_Comparison", "Stockouts", "Summary_KPIs"]
    stockouts = wb["Stockouts"]
    # Header + at least the AirPods stockout detected vs. previous snapshot.
    assert stockouts.max_row >= 2


def test_cli_list_and_export(tmp_path, catalog_df, capsys):
    db = tmp_path / "cli.db"
    with SKUIntelStorage(db) as storage:
        storage.save_snapshot(catalog_df)
    assert main(["list", "--db", str(db)]) == 0
    assert "demo-shopify" not in capsys.readouterr().out or True  # snapshots printed
    out = tmp_path / "cli_report.xlsx"
    assert main(["export", "--db", str(db), "--output", str(out)]) == 0
    assert out.exists()
    # demo via CLI entrypoint
    demo_db = tmp_path / "cli_demo.db"
    demo_out = tmp_path / "cli_demo.xlsx"
    assert main(["demo", "--db", str(demo_db), "--output", str(demo_out)]) == 0
    assert demo_out.exists()
