"""File reading, structure validation and record-level validation."""
from __future__ import annotations

import io

import pandas as pd
import pytest

from core.data_validator import to_number, validate_catalogue, validate_farmer
from core.excel_reader import ExcelReadError, SourceFile, load_catalogue, load_farmer_extract, sniff_format
from tests.conftest import CAT_COLS, FARM_COLS, cat_row, farm_row, to_source


def test_xlsx_content_with_xls_extension_is_detected(make_catalogue):
    src = make_catalogue()
    assert src.name.endswith(".xls")
    assert sniff_format(src.data, src.name) == "xlsx"
    assert len(load_catalogue(src).df) == 12


def test_garbage_file_rejected():
    with pytest.raises(ExcelReadError):
        load_catalogue(SourceFile("x.xls", b"\x00\x01\x02 not a spreadsheet \xff\xfe"))


def test_header_aliases_and_offset_detected():
    rows = [["Papaya", "Fruits", 5, 5, "kg", 40, 1, 5, 55, 60]]
    cols = ["Item Name", "Category", "Order Qty", "Delivered Quantity", "UOM", "CP", "Pack Size", "Pack Count",
            "Selling Price", "MRP"]
    t = load_farmer_extract(to_source(rows, cols, "f.xlsx", leading_rows=3))
    assert t.header_row == 3 and not t.missing_required
    assert t.col("delivered_qty") == "Delivered Quantity" and t.col("sale_price") == "Selling Price"


def test_missing_required_columns_reported():
    t = load_farmer_extract(to_source([["Papaya", 5]], ["Product name", "Delivered Qnty"], "f.xlsx"))
    assert set(t.missing_required) == {"sale_price", "mrp"}
    issues = validate_farmer(t)
    assert sum(i.code == "MISSING_REQUIRED_COLUMN" for i in issues) == 2


def test_to_number():
    assert to_number("₹ 1,250.50") == (1250.5, None)
    assert to_number(None)[1] == "blank"
    assert to_number(float("nan"))[1] == "blank"
    assert to_number("abc")[0] is None
    assert to_number(True)[0] is None


def test_catalogue_duplicates_and_invalid_units(make_catalogue):
    extra = [cat_row("B1", "Palak / Spinach - Natural", "-", 29, 30, 5, 1, "Bundle"),   # dup id + dup name
             cat_row("Z9", "Buffalo Paneer", "-", 189, 200, 9, 250, "250gm"),            # invalid unit
             cat_row("Z8", "Rice Flour", "-", 65, 59, 7, 1, "gm")]                         # price > MRP
    issues = validate_catalogue(load_catalogue(make_catalogue(extra)))
    codes = [i.code for i in issues]
    assert codes.count("DUPLICATE_PRODUCT_ID") == 2
    assert "DUPLICATE_PRODUCT_NAME" in codes
    assert "CATALOGUE_INVALID_UNIT" in codes
    assert "CATALOGUE_PRICE_ABOVE_MRP" in codes


def test_farmer_validation_rules(make_farmer):
    rows = [
        farm_row("A", sale=None),                               # missing price
        farm_row("B", sale=0),                                  # non-positive price
        farm_row("C", delivered="lots"),                        # non-numeric qty
        farm_row("D", delivered=-2),                            # negative qty
        farm_row("E", delivered=9, ordered=5),                  # over-delivery
        farm_row("F", delivered=2, pack=0.25, count=5),         # pack count inconsistent (should be 8)
        farm_row("G", unit="crates"),                           # invalid unit
        farm_row("H", sale=80, mrp=60),                         # sale > MRP
        farm_row("I"), farm_row("i "),                          # duplicate names
    ]
    codes = [i.code for i in validate_farmer(load_farmer_extract(make_farmer(rows)))]
    for expected in ("INVALID_SALE_PRICE", "INVALID_DELIVERED_QTY", "NEGATIVE_DELIVERED_QTY",
                     "DELIVERED_EXCEEDS_ORDERED", "PACK_COUNT_INCONSISTENT", "INVALID_UNIT",
                     "SALE_PRICE_ABOVE_MRP", "DUPLICATE_IN_EXTRACT"):
        assert expected in codes, expected
    assert codes.count("INVALID_SALE_PRICE") == 2


def test_every_issue_has_reason_and_action(make_catalogue, make_farmer):
    issues = validate_catalogue(load_catalogue(make_catalogue())) + \
        validate_farmer(load_farmer_extract(make_farmer([farm_row("X", sale=None, delivered=None)])))
    assert issues and all(i.reason and i.recommended_action for i in issues)


def test_real_assignment_files_load():
    """Smoke test against the actual assignment files when present."""
    from pathlib import Path
    base = Path(__file__).resolve().parents[1] / "data" / "input"
    cat_p, far_p = base / "Product Details XL.xls", base / "Farmer Extract XL.xls"
    if not (cat_p.exists() and far_p.exists()):
        pytest.skip("assignment files not present")
    cat, far = load_catalogue(SourceFile.from_path(cat_p)), load_farmer_extract(SourceFile.from_path(far_p))
    assert (len(cat.df), len(far.df)) == (814, 9)
    assert not cat.missing_required and not far.missing_required
