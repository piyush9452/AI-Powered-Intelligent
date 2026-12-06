"""Matching engine: layers, context validation, ambiguity and conflicts."""
from __future__ import annotations

import pytest

from config import MatchingConfig
from core.excel_reader import load_catalogue, load_farmer_extract
from core.matching_engine import (AUTO, MANUAL, REJECTED, REVIEW, UNMATCHED, MatchingEngine, ReviewDecisionError,
                                  apply_manual_decision)
from core.normalizer import make_size, normalize_name, parse_sizes_from_text, singularize
from tests.conftest import cat_row, farm_row


def run(make_catalogue, make_farmer, farmer_rows, cfg, extra=None):
    cat = load_catalogue(make_catalogue(extra))
    far = load_farmer_extract(make_farmer(farmer_rows))
    engine = MatchingEngine(cat, cfg)
    return cat, engine, engine.match_all(far)


def matched_id(cat, result):
    return cat.df.at[result.assigned_idx, "product_id"] if result.assigned_idx is not None else None


# ---- normaliser ----------------------------------------------------------- #
def test_normalizer_handles_plural_synonym_and_descriptors():
    assert singularize("leaves") == "leaf"
    assert singularize("tomatoes") == "tomato"
    assert normalize_name("Palak").key == "spinach"
    assert normalize_name("Fresh Organic Tomatoes - Natural").key == "tomato"
    assert normalize_name("Capsicum Yellow").sorted_key == normalize_name("Yellow Capsicum").sorted_key


def test_size_parsing():
    rng = parse_sizes_from_text("950 - 1050 gm")[0]
    assert (rng.dimension, rng.low, rng.high) == ("weight", 950, 1050)
    assert make_size(0.25, "kg").low == 250
    assert make_size(1, "ltr").low == 1000 and make_size(1, "ltr").dimension == "volume"
    assert parse_sizes_from_text("Cauliflower, 1 pc")[0].dimension == "count"


# ---- layers ------------------------------------------------------------- #
def test_exact_match(make_catalogue, make_farmer, cfg):
    cat, _, res = run(make_catalogue, make_farmer, [farm_row("Papaya", "Fruits", 5, "kg", 1)], cfg)
    r = res[0]
    assert r.status == AUTO and r.method == "Exact" and r.confidence >= 95
    assert matched_id(cat, r) == "D1"


def test_case_insensitive_and_punctuation(make_catalogue, make_farmer, cfg):
    cat, _, res = run(make_catalogue, make_farmer, [farm_row("  PAPAYA!! ", "Fruits", 5, "kg", 1)], cfg)
    assert res[0].status == AUTO and matched_id(cat, res[0]) == "D1"


def test_synonym_regional_name(make_catalogue, make_farmer, cfg):
    cat, _, res = run(make_catalogue, make_farmer, [farm_row("Spinach", "Leafy Vegetables", 45, "Bundle", 1)], cfg)
    assert res[0].status == AUTO and matched_id(cat, res[0]) == "B1"


def test_spelling_variation(make_catalogue, make_farmer, cfg):
    cat, _, res = run(make_catalogue, make_farmer, [farm_row("Yelow Capsicum", "Vegetables", 2, "kg", 0.25)], cfg)
    assert res[0].status == AUTO and res[0].method == "Fuzzy"
    assert matched_id(cat, res[0]) == "A1"


def test_reordered_words(make_catalogue, make_farmer, cfg):
    cat, _, res = run(make_catalogue, make_farmer, [farm_row("Capsicum Yellow", "Vegetables", 2, "kg", 0.25)], cfg)
    assert res[0].status == AUTO and res[0].method == "Normalized"
    assert matched_id(cat, res[0]) == "A1"


def test_plural_form(make_catalogue, make_farmer, cfg):
    cat, _, res = run(make_catalogue, make_farmer, [farm_row("Tomatoes", "Vegetables", 3, "kg", 0.5)], cfg)
    assert res[0].status == AUTO and matched_id(cat, res[0]) == "H1"


# ---- context ------------------------------------------------------------ #
def test_pack_size_selects_correct_variant(make_catalogue, make_farmer, cfg):
    cat, _, res = run(make_catalogue, make_farmer, [farm_row("Yellow Capsicum", "Vegetables", 2, "kg", 0.5)], cfg)
    assert matched_id(cat, res[0]) == "A2"   # 500 g, not the 250 g variant


def test_colour_variant_not_confused(make_catalogue, make_farmer, cfg):
    cat, _, res = run(make_catalogue, make_farmer, [farm_row("Red Capsicum", "Vegetables", 1, "kg", 0.25)], cfg)
    assert matched_id(cat, res[0]) == "A3"
    yellow = [c for c in res[0].candidates if cat.df.at[c.cat_idx, "product_id"] == "A1"]
    assert not yellow or yellow[0].confidence < cfg.review_threshold


def test_different_pack_size_is_not_auto_matched(make_catalogue, make_farmer, cfg):
    """Delivered 250 g packs; catalogue only has 500 g and 1 kg -> manual review, never auto."""
    _, _, res = run(make_catalogue, make_farmer, [farm_row("Rose Apple", "Fruits", 2, "kg", 0.25)], cfg)
    assert res[0].status == REVIEW and res[0].review_code == "VARIANT_MISMATCH"
    assert res[0].assigned_idx is None


def test_500ml_does_not_match_1_litre(make_catalogue, make_farmer, cfg):
    cat, _, res = run(make_catalogue, make_farmer, [farm_row("Desi Cow A2 Milk", "A2 Milk", 10, "ml", 500)], cfg)
    assert res[0].status == AUTO and matched_id(cat, res[0]) == "G1"
    cat, _, res = run(make_catalogue, make_farmer, [farm_row("Desi Cow A2 Milk", "A2 Milk", 10, "ltr", 1)], cfg)
    assert matched_id(cat, res[0]) == "G2"


def test_unit_dimension_mismatch_rejected(make_catalogue, make_farmer, cfg):
    """'Beetroot' (kg, vegetable) must not match a beetroot *drink* sold in ml."""
    _, _, res = run(make_catalogue, make_farmer, [farm_row("Beetroot Ooty", "Vegetables", 1.5, "kg", 0.5)], cfg)
    assert res[0].status == UNMATCHED


def test_range_in_child_name_validates_weight(make_catalogue, make_farmer, cfg):
    """Catalogue Papaya is '1 Piece' but the child name says 950-1050 gm; 1 kg delivery fits."""
    cat, _, res = run(make_catalogue, make_farmer, [farm_row("Papaya", "Fruits", 5, "kg", 1)], cfg)
    assert res[0].best.size_check == "match"


# ---- unmatched / ambiguity / conflicts ---------------------------------- #
def test_unmatched_product(make_catalogue, make_farmer, cfg):
    for name in ("Cauliflower, 1 pc", "Lettuce Green", "Mint Leaves"):
        _, _, res = run(make_catalogue, make_farmer, [farm_row(name, "Vegetables", 2, "Piece", 1)], cfg)
        assert res[0].status == UNMATCHED, name
        assert res[0].reasons and res[0].recommended_action


def test_ambiguous_duplicate_catalogue_rows(make_catalogue, make_farmer, cfg):
    dup = [cat_row("H2", "Tomato - Natural", "500 gm", 31, 32, 4, 500, "gm")]
    _, _, res = run(make_catalogue, make_farmer, [farm_row("Tomato", "Vegetables", 3, "kg", 0.5)], cfg, extra=dup)
    assert res[0].status == REVIEW and res[0].review_code in ("ONE_TO_MANY", "MULTIPLE_CANDIDATES")
    assert res[0].assigned_idx is None


def test_duplicate_lines_in_extract_not_auto_applied(make_catalogue, make_farmer, cfg):
    rows = [farm_row("Papaya", "Fruits", 5, "kg", 1), farm_row("papaya", "Fruits", 3, "kg", 1)]
    _, _, res = run(make_catalogue, make_farmer, rows, cfg)
    assert all(r.status == REVIEW and r.review_code == "DUPLICATE_IN_EXTRACT" for r in res)


def test_many_to_one_conflict(make_catalogue, make_farmer, cfg):
    rows = [farm_row("Papaya", "Fruits", 5, "kg", 1), farm_row("Papaya Fruit", "Fruits", 3, "kg", 1)]
    _, _, res = run(make_catalogue, make_farmer, rows, cfg)
    auto_targets = [r.assigned_idx for r in res if r.status == AUTO]
    assert len(auto_targets) == len(set(auto_targets))   # never two extract rows -> one catalogue row


def test_synonym_lexicon_works_without_semantic_layer(make_catalogue, make_farmer):
    _, _, res = run(make_catalogue, make_farmer, [farm_row("Papita", "Fruits", 5, "kg", 1)],
                    MatchingConfig(semantic_backend="tfidf", use_semantic=False))
    assert res[0].status == AUTO   # "papita" -> "papaya" via the configurable lexicon


def test_semantic_only_evidence_is_capped(make_catalogue, cfg):
    """Even a near-perfect embedding score cannot auto-match without a shared identifying word."""
    cat = load_catalogue(make_catalogue())
    engine = MatchingEngine(cat, MatchingConfig(semantic_backend="tfidf", semantic_only_cap=80))
    tomato = next(e for e in engine.entries if e.product_id == "H1")
    score, method, _ = engine._name_score(normalize_name("Cauliflower"), tomato, sem=0.99)
    assert score <= 80 and method == "Semantic"


def test_thresholds_are_configurable(make_catalogue, make_farmer):
    strict = MatchingConfig(semantic_backend="tfidf", auto_match_threshold=100, strong_match_threshold=100,
                            review_threshold=99)
    _, _, res = run(make_catalogue, make_farmer, [farm_row("Yelow Capsicum", "Vegetables", 2, "kg", 0.25)], strict)
    assert res[0].status != AUTO


# ---- manual review ------------------------------------------------------ #
def test_manual_review_requires_override_for_size_conflict(make_catalogue, make_farmer, cfg):
    cat, engine, res = run(make_catalogue, make_farmer, [farm_row("Rose Apple", "Fruits", 2, "kg", 0.25)], cfg)
    target = res[0].candidates[0].cat_idx
    with pytest.raises(ReviewDecisionError):
        apply_manual_decision(res, res[0].farmer_idx, "confirm", target, engine)
    rec = apply_manual_decision(res, res[0].farmer_idx, "confirm", target, engine, allow_size_override=True,
                                note="re-packed", user="qa")
    assert res[0].status == MANUAL and rec["size_override"] and rec["user"] == "qa"


def test_manual_review_blocks_double_assignment(make_catalogue, make_farmer, cfg):
    rows = [farm_row("Papaya", "Fruits", 5, "kg", 1), farm_row("Rose Apple", "Fruits", 2, "kg", 0.25)]
    cat, engine, res = run(make_catalogue, make_farmer, rows, cfg)
    papaya_idx = res[0].assigned_idx
    with pytest.raises(ReviewDecisionError, match="already assigned"):
        apply_manual_decision(res, res[1].farmer_idx, "confirm", papaya_idx, engine, allow_size_override=True)


def test_manual_reject_and_skip(make_catalogue, make_farmer, cfg):
    _, engine, res = run(make_catalogue, make_farmer, [farm_row("Rose Apple", "Fruits", 2, "kg", 0.25)], cfg)
    apply_manual_decision(res, res[0].farmer_idx, "reject", engine=engine)
    assert res[0].status == REJECTED and res[0].assigned_idx is None
    with pytest.raises(ReviewDecisionError):
        apply_manual_decision(res, res[0].farmer_idx, "approve", engine=engine)
