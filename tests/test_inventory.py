"""Inventory updates, data preservation, output workbook and duplicate-processing guard."""
from __future__ import annotations

import io

import pandas as pd
import pytest

from config import MatchingConfig
from core.excel_reader import SourceFile, load_catalogue
from core.inventory_updater import apply_plan, build_update_plan, check_reprocessing
from core.pipeline import PipelineError, analyze, finalize
from tests.conftest import farm_row


def _pipeline(make_catalogue, make_farmer, rows, tmp_path, cfg=None, catalogue=None):
    cfg = cfg or MatchingConfig(semantic_backend="tfidf")
    return analyze(catalogue or make_catalogue(), make_farmer(rows), cfg, ledger_path=tmp_path / "ledger.json")


def _row(df, pid):
    return df[df["product_id"] == pid].iloc[0]


def test_stock_is_added_not_replaced(make_catalogue, make_farmer, tmp_path):
    a = _pipeline(make_catalogue, make_farmer, [farm_row("Palak", "Leafy Vegetables", 45, "Bundle", 1, sale=29, mrp=30)],
                  tmp_path)
    plan = build_update_plan(a.catalogue, a.farmer, a.results, a.config)
    updated, log = apply_plan(a.catalogue, plan)
    assert _row(updated, "B1")["stock"] == 990 + 45
    assert any(entry["Field"] == "stock" and entry["Old Value"] == 990 for entry in log)


def test_price_and_mrp_replaced(make_catalogue, make_farmer, tmp_path):
    a = _pipeline(make_catalogue, make_farmer, [farm_row("Yellow Capsicum", "Vegetables", 2, "kg", 0.25,
                                                         sale=55, mrp=55)], tmp_path)
    updated, _ = apply_plan(a.catalogue, build_update_plan(a.catalogue, a.farmer, a.results, a.config))
    row = _row(updated, "A1")
    assert (row["price"], row["mrp_price"], row["stock"]) == (55, 55, 2)
    assert _row(updated, "A2")["price"] == 125   # sibling variant untouched


def test_unrelated_fields_and_rows_preserved(make_catalogue, make_farmer, tmp_path):
    a = _pipeline(make_catalogue, make_farmer, [farm_row("Papaya", "Fruits", 5, "kg", 1, sale=50, mrp=55)], tmp_path)
    updated, _ = apply_plan(a.catalogue, build_update_plan(a.catalogue, a.farmer, a.results, a.config))
    before, after = a.catalogue.df, updated
    assert list(before.columns) == list(after.columns)
    assert list(before["product_id"]) == list(after["product_id"])
    changed = (before.astype(str) != after.astype(str))
    assert set(before.columns[changed.any()]) <= {"price", "stock"}
    assert changed.values.sum() == 2   # price 55->50 and stock 3->8; MRP equal so unchanged


def test_missing_price_is_flagged_not_invented(make_catalogue, make_farmer, tmp_path):
    a = _pipeline(make_catalogue, make_farmer, [farm_row("Papaya", "Fruits", 5, "kg", 1, sale=None, mrp="abc")],
                  tmp_path)
    plan = build_update_plan(a.catalogue, a.farmer, a.results, a.config)
    ch = plan.changes[0]
    assert ch.price_action.startswith("skipped") and ch.mrp_action.startswith("skipped")
    assert ch.new_price == ch.old_price == 55
    assert ch.stock_action == "update"   # stock is independent of price problems
    codes = {i.code for i in a.validation_issues}
    assert {"INVALID_SALE_PRICE", "INVALID_MRP"} <= codes


def test_sale_price_above_mrp_skips_prices(make_catalogue, make_farmer, tmp_path):
    a = _pipeline(make_catalogue, make_farmer, [farm_row("Papaya", "Fruits", 5, "kg", 1, sale=70, mrp=60)], tmp_path)
    ch = build_update_plan(a.catalogue, a.farmer, a.results, a.config).changes[0]
    assert "Sale Price > MRP" in ch.price_action and ch.new_price == 55


def test_missing_and_negative_quantities_skip_stock(make_catalogue, make_farmer, tmp_path):
    rows = [farm_row("Papaya", "Fruits", None, "kg", 1, count=5), farm_row("Palak", "Leafy Vegetables", -3, "Bundle", 1)]
    a = _pipeline(make_catalogue, make_farmer, rows, tmp_path)
    plan = build_update_plan(a.catalogue, a.farmer, a.results, a.config)
    actions = {c.farmer_name: c.stock_action for c in plan.changes}
    assert actions["Papaya"].startswith("skipped") and actions["Palak"].startswith("skipped")
    assert all(c.new_stock == c.old_stock for c in plan.changes)
    codes = {i.code for i in a.validation_issues}
    assert {"INVALID_DELIVERED_QTY", "NEGATIVE_DELIVERED_QTY"} <= codes


def test_count_of_pack_policy(make_catalogue, make_farmer, tmp_path):
    cfg = MatchingConfig(semantic_backend="tfidf", stock_increment_source="count_of_pack")
    a = _pipeline(make_catalogue, make_farmer, [farm_row("Yellow Capsicum", "Vegetables", 2, "kg", 0.25)], tmp_path, cfg)
    ch = build_update_plan(a.catalogue, a.farmer, a.results, a.config).changes[0]
    assert ch.stock_increment == 8 and ch.new_stock == 8


def test_unit_basis_warning_with_default_policy(make_catalogue, make_farmer, tmp_path):
    a = _pipeline(make_catalogue, make_farmer, [farm_row("Yellow Capsicum", "Vegetables", 2, "kg", 0.25)], tmp_path)
    plan = build_update_plan(a.catalogue, a.farmer, a.results, a.config)
    assert any(i.code == "STOCK_UNIT_BASIS" for i in plan.issues)


def test_unmatched_and_review_rows_never_updated(make_catalogue, make_farmer, tmp_path):
    rows = [farm_row("Cauliflower", "Vegetables", 4, "Piece", 1), farm_row("Rose Apple", "Fruits", 2, "kg", 0.25)]
    a = _pipeline(make_catalogue, make_farmer, rows, tmp_path)
    assert build_update_plan(a.catalogue, a.farmer, a.results, a.config).changes == []


# ---- output workbook ---------------------------------------------------- #
def test_output_workbook_verified_and_complete(make_catalogue, make_farmer, tmp_path):
    a = _pipeline(make_catalogue, make_farmer, [farm_row("Papaya", "Fruits", 5, "kg", 1, sale=50, mrp=55)], tmp_path)
    out = finalize(a, output_dir=tmp_path, ledger_path=tmp_path / "ledger.json")
    assert out.verified, [c for c in out.checks if not c.passed]
    sheets = pd.read_excel(io.BytesIO(out.workbook), sheet_name=None)
    for s in ("Updated Products", "Matched Products", "Unmatched Products", "Manual Review",
              "Processing Summary", "Validation Errors"):
        assert s in sheets
    assert _row(sheets["Updated Products"], "D1")["stock"] == 8
    assert (tmp_path / "Updated_Product_Catalogue.xlsx").exists()


def test_source_bytes_never_modified(make_catalogue, make_farmer, tmp_path):
    src = make_catalogue()
    original = bytes(src.data)
    a = _pipeline(make_catalogue, make_farmer, [farm_row("Papaya", "Fruits", 5, "kg", 1)], tmp_path, catalogue=src)
    finalize(a, output_dir=tmp_path, ledger_path=tmp_path / "ledger.json")
    assert src.data == original


def test_blank_rows_and_header_offset_written_to_correct_cells(make_catalogue, make_farmer, tmp_path):
    src = make_catalogue(leading_rows=2, blank_after=3)
    a = _pipeline(make_catalogue, make_farmer, [farm_row("Papaya", "Fruits", 5, "kg", 1, sale=50, mrp=55)],
                  tmp_path, catalogue=src)
    assert a.catalogue.header_row == 2
    out = finalize(a, output_dir=tmp_path, ledger_path=tmp_path / "ledger.json")
    assert out.verified, [c for c in out.checks if not c.passed]


# ---- duplicate processing ---------------------------------------------- #
def test_same_extract_cannot_be_applied_twice(make_catalogue, make_farmer, tmp_path):
    ledger = tmp_path / "ledger.json"
    rows = [farm_row("Papaya", "Fruits", 5, "kg", 1)]
    a = _pipeline(make_catalogue, make_farmer, rows, tmp_path)
    out = finalize(a, output_dir=tmp_path, ledger_path=ledger)
    # Feed the updated workbook back in as the catalogue: must be blocked.
    updated_src = SourceFile("Updated_Product_Catalogue.xlsx", out.workbook)
    again = analyze(updated_src, make_farmer(rows), a.config, ledger_path=ledger)
    assert again.reprocessing.blocked
    with pytest.raises(PipelineError):
        finalize(again, output_dir=tmp_path / "x", ledger_path=ledger)


def test_ledger_blocks_even_without_workbook_stamp(make_catalogue, make_farmer, tmp_path):
    ledger = tmp_path / "ledger.json"
    rows = [farm_row("Papaya", "Fruits", 5, "kg", 1)]
    finalize(_pipeline(make_catalogue, make_farmer, rows, tmp_path), output_dir=tmp_path, ledger_path=ledger)
    other_catalogue = make_catalogue(extra=[])   # same rows, but pretend a different file
    other = SourceFile("other.xlsx", other_catalogue.data + b"")
    cat = load_catalogue(SourceFile("re-saved.xlsx", _resave(other.data)))
    from core.inventory_updater import compute_batch_id
    from core.excel_reader import load_farmer_extract
    batch = compute_batch_id(load_farmer_extract(make_farmer(rows)))
    assert check_reprocessing(batch, cat, ledger).blocked


def test_rerun_on_untouched_source_is_idempotent(make_catalogue, make_farmer, tmp_path):
    ledger = tmp_path / "ledger.json"
    rows = [farm_row("Papaya", "Fruits", 5, "kg", 1)]
    src = make_catalogue()
    first = finalize(_pipeline(make_catalogue, make_farmer, rows, tmp_path, catalogue=src), tmp_path, ledger)
    second_a = _pipeline(make_catalogue, make_farmer, rows, tmp_path, catalogue=src)
    assert second_a.reprocessing.status == "regenerate"
    second = finalize(second_a, tmp_path / "b", ledger)
    assert _row(second.updated_df, "D1")["stock"] == _row(first.updated_df, "D1")["stock"] == 8


def test_override_allows_reprocessing(make_catalogue, make_farmer, tmp_path):
    ledger = tmp_path / "ledger.json"
    rows = [farm_row("Papaya", "Fruits", 5, "kg", 1)]
    out = finalize(_pipeline(make_catalogue, make_farmer, rows, tmp_path), tmp_path, ledger)
    cfg = MatchingConfig(semantic_backend="tfidf", allow_reprocessing=True)
    again = analyze(SourceFile("u.xlsx", out.workbook), make_farmer(rows), cfg, ledger_path=ledger)
    assert again.reprocessing.blocked
    assert finalize(again, tmp_path / "c", ledger).verified


def _resave(data: bytes) -> bytes:
    """Simulate a user re-saving the original file (different bytes, no sync stamp)."""
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data))
    wb.properties.creator = "someone else"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
