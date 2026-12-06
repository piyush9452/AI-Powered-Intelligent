"""Regression test on the real assignment files (skipped when they are not present)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from config import MatchingConfig
from core.excel_reader import SourceFile
from core.matching_engine import AUTO, REVIEW, UNMATCHED
from core.pipeline import analyze, finalize

BASE = Path(__file__).resolve().parents[1] / "data" / "input"
CAT, FAR = BASE / "Product Details XL.xls", BASE / "Farmer Extract XL.xls"
pytestmark = pytest.mark.skipif(not (CAT.exists() and FAR.exists()), reason="assignment files not present")

EXPECTED = {
    "Cauliflower, 1 pc": (UNMATCHED, None),
    "Palak": (AUTO, "Palak / Spinach - Natural"),
    "Yellow Capsicum": (AUTO, "Yellow Capsicum - Natural  › ढाई सौ ग्राम"),
    "Lettuce Green": (UNMATCHED, None),
    "Mint Leaves": (UNMATCHED, None),
    "Raw Banana": (AUTO, "Raw Banana (For Curry) - Natural › एक"),
    "Papaya": (AUTO, "Papaya › 950 - 1050 gm"),
    "Beetroot Ooty": (UNMATCHED, None),
    "Rose Apple": (REVIEW, None),
}


def _check(analysis):
    got = {r.farmer_name: (r.status, r.assigned.display_name if r.assigned else None) for r in analysis.results}
    assert got == EXPECTED


def test_real_files_tfidf(tmp_path):
    a = analyze(SourceFile.from_path(CAT), SourceFile.from_path(FAR), MatchingConfig(semantic_backend="tfidf"),
                ledger_path=tmp_path / "l.json")
    _check(a)
    out = finalize(a, tmp_path, tmp_path / "l.json")
    assert out.verified
    changes = {(c["product_id"], c["Field"]): (c["Old Value"], c["New Value"]) for c in out.change_log}
    assert changes == {
        ("5", "stock"): (990, 1035),
        ("0x4r", "price"): (69, 55), ("0x4r", "mrp_price"): (70, 55), ("0x4r", "stock"): (0, 2),
        ("111", "stock"): (3, 8),
        ("15", "price"): (25, 21), ("15", "stock"): (1, 5),
    }


@pytest.mark.skipif(importlib.util.find_spec("sentence_transformers") is None,
                    reason="sentence-transformers not installed")
def test_real_files_sentence_transformers_agree(tmp_path):
    a = analyze(SourceFile.from_path(CAT), SourceFile.from_path(FAR),
                MatchingConfig(semantic_backend="sentence-transformers"), ledger_path=tmp_path / "l.json")
    if a.engine.semantic.backend != "sentence-transformers":
        pytest.skip("model could not be loaded (offline?)")
    _check(a)
