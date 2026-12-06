"""Shared fixtures: build small, fully controlled workbooks in memory."""
from __future__ import annotations

import io
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import MatchingConfig  # noqa: E402
from core.excel_reader import SourceFile  # noqa: E402

CAT_COLS = ["product_id", "parent_product_name", "child_product_name", "item_code", "price", "mrp_price",
            "stock", "quantity", "unit", "type", "Category", "Sub-category", "Brand", "Status"]
FARM_COLS = ["Product name", "Product Category", "Ordered Quantity", "Delivered Qnty", "Unit", "Cost Price",
             "Pack Size", "Count of Pack", "Sale Price", "MRP"]


def cat_row(pid, parent, child="-", price=50.0, mrp=50.0, stock=10, qty=1.0, unit="Piece",
            category="Veggies & Fruits", sub="Vegetables", brand="Farm", item=None):
    return [pid, parent, child, item or f"IC{pid}", price, mrp, stock, qty, unit, "child_product",
            category, sub, brand, "Enabled"]


def farm_row(name, category="Vegetables", delivered=5.0, unit="Piece", pack=1.0, count=None,
             sale=40, mrp=45, ordered=None):
    return [name, category, ordered if ordered is not None else delivered, delivered, unit, 20, pack,
            count if count is not None else (delivered / pack if isinstance(delivered, (int, float)) and pack else None),
            sale, mrp]


def to_source(rows, cols, name, sheet="Sheet1", leading_rows=0, blank_after=None) -> SourceFile:
    df = pd.DataFrame(rows, columns=cols)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        df.to_excel(xw, sheet_name=sheet, index=False, startrow=leading_rows)
    data = buf.getvalue()
    if blank_after is not None:   # insert a blank row in the middle of the data
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data))
        wb[sheet].insert_rows(leading_rows + 2 + blank_after + 1)
        out = io.BytesIO()
        wb.save(out)
        data = out.getvalue()
    return SourceFile(name, data)


@pytest.fixture
def cfg() -> MatchingConfig:
    return MatchingConfig(semantic_backend="tfidf")


@pytest.fixture
def catalogue_rows():
    return [
        cat_row("A1", "Yellow Capsicum - Natural", "250 gm", 69, 70, 0, 250, "gm", sub="Salads"),
        cat_row("A2", "Yellow Capsicum - Natural", "450-550 gm", 125, 130, 2, 500, "gm", sub="Salads"),
        cat_row("A3", "Red Capsicum - Natural", "250 gm", 65, 65, 0, 250, "gm", sub="Salads"),
        cat_row("B1", "Palak / Spinach - Natural", "-", 29, 30, 990, 1, "Bundle", sub="Leafy Vegetables"),
        cat_row("C1", "Raw Banana (For Curry) - Natural", "1 pc", 25, 25, 1, 1, "Piece"),
        cat_row("D1", "Papaya", "950 - 1050 gm", 55, 55, 3, 1, "Piece", sub="Fruits"),
        cat_row("E1", "Rose Apple/Panneer - Natural", "500 gm", 145, 150, 0, 500, "gm", sub="Fruits"),
        cat_row("E2", "Rose Apple/Panneer - Natural", "1 kg", 279, 300, 10, 1, "kg", sub="Fruits"),
        cat_row("F1", "Kanji Traditional Drink (Beetroot) - Natural", "250 ml", 99, 130, 5, 250, "ml",
                category="Ready to Eat", sub="Drinks"),
        cat_row("G1", "Desi Cow A2 Milk", "Half Liter", 60, 60, 100, 500, "ml", category="A2 Milk", sub="Fresh A2 Milk"),
        cat_row("G2", "Desi Cow A2 Milk", "One Liter", 120, 120, 100, 1, "ltr", category="A2 Milk", sub="Fresh A2 Milk"),
        cat_row("H1", "Tomato - Natural", "500 gm", 30, 32, 7, 500, "gm"),
    ]


@pytest.fixture
def make_catalogue(catalogue_rows):
    def _make(extra=None, **kw):
        return to_source(catalogue_rows + (extra or []), CAT_COLS, "Product Details XL.xls", "Products", **kw)
    return _make


@pytest.fixture
def make_farmer():
    def _make(rows, **kw):
        return to_source(rows, FARM_COLS, "Farmer Extract XL.xls", "Product Orders", **kw)
    return _make
