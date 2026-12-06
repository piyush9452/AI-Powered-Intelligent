"""
Multi-layer product matching engine.

Layer 1  Exact match (case / whitespace / punctuation insensitive)
Layer 2  Normalised match (synonyms, plurals, abbreviations, descriptors, word order)
Layer 3  Fuzzy match (RapidFuzz token-sort, token-set, WRatio) gated by core-token coverage
Layer 4  Semantic similarity (sentence-transformers or TF-IDF fallback) — supporting evidence
Layer 5  Contextual validation (category family, unit dimension, pack size, colour variant,
         parent/child variant selection) + conflict detection (ambiguity, 1→N, N→1)

The engine works at two levels that mirror the catalogue structure:
*product family* (``parent_product_name``) is matched by name, then the correct
*variant row* (child product: quantity + unit) is chosen by pack size.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
from rapidfuzz import fuzz, process

from config import CATEGORY_GROUPS, INACTIVE_CATEGORIES, MatchingConfig
from core.data_validator import catalogue_display_name, to_number
from core.excel_reader import LoadedTable
from core.normalizer import (
    NormalizedName,
    SizeSpec,
    basic_clean,
    make_size,
    name_aliases,
    normalize_name,
    parse_sizes_from_text,
)
from core.semantic_matcher import SemanticMatcher

logger = logging.getLogger(__name__)

# Final statuses
AUTO = "Auto-Matched"
REVIEW = "Needs Review"
UNMATCHED = "Unmatched"
MANUAL = "Manually Confirmed"
REJECTED = "Rejected"
SKIPPED = "Skipped"

APPLY_STATUSES = {AUTO, MANUAL}

# Methods
M_EXACT = "Exact"
M_NORMALIZED = "Normalized"
M_FUZZY = "Fuzzy"
M_SEMANTIC = "Semantic"
M_MANUAL = "Manual"


# --------------------------------------------------------------------------- #
# Data structures                                                             #
# --------------------------------------------------------------------------- #
@dataclass
class CatalogueEntry:
    idx: int
    product_id: str
    display_name: str
    parent: str
    child: str
    family_key: str
    aliases: list[NormalizedName]
    all_tokens: frozenset[str]
    colors: frozenset[str]
    sizes: list[SizeSpec]
    category: str
    sub_category: str
    unit_raw: str
    variant_label: str


@dataclass
class Candidate:
    cat_idx: int
    product_id: str
    display_name: str
    variant_label: str
    category: str
    name_score: float
    semantic_score: float
    confidence: float
    method: str
    category_check: str
    size_check: str
    notes: list[str] = field(default_factory=list)

    @property
    def context_validated(self) -> bool:
        return self.category_check in ("exact", "compatible") and self.size_check == "match"


@dataclass
class MatchResult:
    farmer_idx: int
    excel_row: int
    farmer_name: str
    farmer_category: str
    farmer_unit: str
    farmer_size: str
    status: str
    confidence: float
    method: str
    candidates: list[Candidate]
    reasons: list[str] = field(default_factory=list)
    recommended_action: str = ""
    review_code: str = ""
    assigned_idx: int | None = None
    decided_by: str = "engine"
    size_spec: SizeSpec | None = None

    @property
    def best(self) -> Candidate | None:
        return self.candidates[0] if self.candidates else None

    @property
    def assigned(self) -> Candidate | None:
        if self.assigned_idx is None:
            return None
        for c in self.candidates:
            if c.cat_idx == self.assigned_idx:
                return c
        return None


# --------------------------------------------------------------------------- #
# Helpers                                                                     #
# --------------------------------------------------------------------------- #
def category_groups(*labels: str) -> set[str]:
    text = " ".join(basic_clean(lbl) for lbl in labels if lbl)
    found = set()
    for group, keywords in CATEGORY_GROUPS.items():
        if any(re.search(rf"\b{re.escape(k)}", text) for k in keywords):
            found.add(group)
    return found


def compare_category(farmer_cat: str, cat: str, sub: str) -> str:
    """exact | compatible | mismatch | inactive | unknown"""
    f = basic_clean(farmer_cat)
    if not f:
        return "unknown"
    if basic_clean(cat) in INACTIVE_CATEGORIES and basic_clean(sub) in INACTIVE_CATEGORIES | {""}:
        return "inactive"
    if f in {basic_clean(cat), basic_clean(sub)} or fuzz.token_sort_ratio(f, basic_clean(sub)) >= 90:
        return "exact"
    fg, cg = category_groups(farmer_cat), category_groups(cat, sub)
    if not fg or not cg:
        return "unknown"
    return "compatible" if fg & cg else "mismatch"


def compare_sizes(farmer: SizeSpec | None, catalogue: list[SizeSpec], tol: float) -> tuple[str, str]:
    """Return (status, explanation). status: match | mismatch | incompatible | unknown."""
    if farmer is None or not catalogue:
        return "unknown", "pack size could not be determined"
    same_dim = [s for s in catalogue if s.dimension == farmer.dimension]
    if not same_dim:
        dims = ", ".join(sorted({s.label for s in catalogue}))
        return "incompatible", f"unit incompatible: extract {farmer.label} vs catalogue {dims}"
    for s in same_dim:
        if s.contains(farmer, tol):
            return "match", f"pack size {farmer.label} ≈ {s.label}"
    return "mismatch", f"pack size {farmer.label} ≠ {', '.join(s.label for s in same_dim)}"


def _token_covered(tok: str, pool: frozenset[str], cutoff: float) -> bool:
    if tok in pool:
        return True
    return any(fuzz.ratio(tok, p) >= cutoff for p in pool if abs(len(p) - len(tok)) <= 3)


# --------------------------------------------------------------------------- #
# Engine                                                                      #
# --------------------------------------------------------------------------- #
class MatchingEngine:
    def __init__(self, catalogue: LoadedTable, config: MatchingConfig):
        self.table = catalogue
        self.cfg = config
        self.entries: list[CatalogueEntry] = self._index_catalogue()
        # Flattened alias list for vectorised fuzzy scoring
        self.alias_keys: list[str] = []
        self.alias_owner: list[int] = []        # position in self.entries
        self.entry_aliases: dict[int, list[int]] = {}
        for pos, e in enumerate(self.entries):
            for a in e.aliases:
                self.entry_aliases.setdefault(pos, []).append(len(self.alias_keys))
                self.alias_keys.append(a.key)
                self.alias_owner.append(pos)
        self.semantic: SemanticMatcher | None = None
        if config.use_semantic:
            self.semantic = SemanticMatcher(config.semantic_backend, config.semantic_model)
        self.semantic_status = self.semantic.status_message if self.semantic else "Disabled"

    # -- catalogue indexing ------------------------------------------------- #
    def _index_catalogue(self) -> list[CatalogueEntry]:
        t, df = self.table, self.table.df
        c = t.col
        get = lambda i, f: ("" if not c(f) or df.at[i, c(f)] is None or str(df.at[i, c(f)]) == "nan"
                            else str(df.at[i, c(f)]).strip())
        entries = []
        for i in df.index:
            parent, child = get(i, "parent_product_name"), get(i, "child_product_name")
            if not parent:
                continue
            sizes: list[SizeSpec] = []
            primary = make_size(df.at[i, c("quantity")] if c("quantity") else None,
                                df.at[i, c("unit")] if c("unit") else None, "quantity+unit")
            if primary:
                sizes.append(primary)
            sizes.extend(parse_sizes_from_text(child, "child name"))
            aliases = name_aliases(parent)
            child_norm = normalize_name(child)
            tokens = frozenset().union(*(a.tokens for a in aliases)) if aliases else frozenset()
            qty, unit = get(i, "quantity"), get(i, "unit")
            try:
                qty = f"{float(qty):g}"
            except ValueError:
                pass
            entries.append(CatalogueEntry(
                idx=i,
                product_id=get(i, "product_id"),
                display_name=catalogue_display_name(t, i),
                parent=parent,
                child=child,
                family_key=basic_clean(parent),
                aliases=aliases,
                all_tokens=tokens,
                colors=frozenset().union(*(a.colors for a in aliases), child_norm.colors) if aliases else child_norm.colors,
                sizes=sizes,
                category=get(i, "Category"),
                sub_category=get(i, "Sub-category"),
                unit_raw=unit,
                variant_label=f"{qty} {unit}".strip(),
            ))
        return entries

    # -- scoring ------------------------------------------------------------- #
    def _name_score(self, fn: NormalizedName, entry: CatalogueEntry, sem: float) -> tuple[float, str, list[str]]:
        """Best name score of a farmer name against all aliases of one catalogue product."""
        cfg = self.cfg
        best, method, notes = 0.0, M_FUZZY, []
        for a in entry.aliases:
            if fn.clean and fn.clean == a.clean:
                return 100.0, M_EXACT, ["exact name match"]
            if fn.tokens and (fn.key == a.key or fn.sorted_key == a.sorted_key):
                if best < 97:
                    best, method, notes = 97.0, M_NORMALIZED, [f"normalized names equal ('{a.key}')"]
                continue
            ts = fuzz.token_sort_ratio(fn.key, a.key)
            tset = fuzz.token_set_ratio(fn.key, a.key)
            wr = fuzz.WRatio(fn.key, a.key)
            fuzzy = 0.4 * ts + 0.3 * tset + 0.3 * wr
            core = fn.core or frozenset(fn.tokens)
            covered = sum(_token_covered(t, a.core | a.modifiers, cfg.token_match_cutoff) for t in core)
            coverage = covered / len(core) if core else 0.0
            # Unmatched identifying words on the catalogue side ("Kanji ... Drink" vs "Beetroot").
            extra = len(a.core - core) / max(len(a.core), 1)
            if coverage == 0:
                lexical = min(fuzzy, 50.0)
            else:
                lexical = fuzzy * (0.6 + 0.4 * coverage) * (1 - 0.15 * extra)
            score = lexical
            m = M_FUZZY
            if sem > 0:
                if coverage > 0:
                    blended = 0.7 * lexical + 0.3 * sem * 100
                    if blended > score:
                        score, m = blended, M_SEMANTIC if sem * 100 > lexical else M_FUZZY
                else:
                    sem_only = min(sem * 100, cfg.semantic_only_cap)
                    if sem_only > score:
                        score, m = sem_only, M_SEMANTIC
            if score > best:
                best, method = score, m
                notes = [f"fuzzy ts={ts:.0f} set={tset:.0f} w={wr:.0f}, core coverage {coverage:.0%}"
                         + (f", semantic {sem:.2f}" if sem > 0 else "")]
        return best, method, notes

    def match_all(self, farmer: LoadedTable) -> list[MatchResult]:
        df, c = farmer.df, farmer.col
        names = [str(df.at[i, c("product_name")]).strip() if df.at[i, c("product_name")] is not None else ""
                 for i in df.index]
        names = ["" if n.lower() == "nan" else n for n in names]
        norm = [normalize_name(n) for n in names]

        # Layer 3 pre-screen: vectorised fuzzy against every alias, keep top-K families.
        sem_matrix = None
        if self.semantic and self.alias_keys:
            sem_matrix = self.semantic.similarity([n.key or n.clean for n in norm], self.alias_keys)
        prescreen = process.cdist([n.key for n in norm], self.alias_keys,
                                  scorer=fuzz.WRatio, workers=-1) if self.alias_keys else None

        results: list[MatchResult] = []
        for r, i in enumerate(df.index):
            results.append(self._match_one(farmer, i, names[r], norm[r],
                                           prescreen[r] if prescreen is not None else None,
                                           sem_matrix[r] if sem_matrix is not None else None))
        self._detect_conflicts(results, farmer)
        logger.info("Matching complete: %s", {s: sum(r.status == s for r in results) for s in (AUTO, REVIEW, UNMATCHED)})
        return results

    def _match_one(self, farmer: LoadedTable, i: int, name: str, fn: NormalizedName,
                   prescreen_row, sem_row) -> MatchResult:
        cfg, df, c = self.cfg, farmer.df, farmer.col
        cat = "" if not c("category") else str(df.at[i, c("category")] or "")
        unit = "" if not c("unit") else str(df.at[i, c("unit")] or "")
        pack, _ = to_number(df.at[i, c("pack_size")]) if c("pack_size") else (None, None)
        fsize = make_size(pack if pack else 1.0, unit, "extract") if unit else None
        name_sizes = parse_sizes_from_text(name, "extract name")
        if name_sizes and (fsize is None or fsize.dimension != name_sizes[0].dimension):
            fsize = fsize or name_sizes[0]
        result = MatchResult(
            farmer_idx=i, excel_row=farmer.excel_row(i), farmer_name=name, farmer_category=cat,
            farmer_unit=unit, farmer_size=fsize.label if fsize else "", status=UNMATCHED,
            confidence=0.0, method="", candidates=[], size_spec=fsize,
        )
        if not fn.tokens:
            result.reasons.append("product name is blank or contains no identifying words")
            result.recommended_action = "Fix the product name in the Farmer Extract."
            result.review_code = "BLANK_NAME"
            return result

        # Candidate families: top fuzzy aliases + top semantic aliases + exact-token hits.
        shortlist: set[int] = set()
        if prescreen_row is not None:
            for j in np.argsort(-prescreen_row)[:40]:
                shortlist.add(self.alias_owner[j])
        if sem_row is not None:
            for j in np.argsort(-sem_row)[:15]:
                shortlist.add(self.alias_owner[j])
        for pos, e in enumerate(self.entries):
            if fn.core & e.all_tokens:
                shortlist.add(pos)

        cands: list[Candidate] = []
        for pos in shortlist:
            e = self.entries[pos]
            sem = 0.0
            if sem_row is not None:
                alias_pos = self.entry_aliases.get(pos, [])
                sem = float(max(sem_row[k] for k in alias_pos)) if alias_pos else 0.0
            name_score, method, notes = self._name_score(fn, e, sem)
            if name_score < 40:
                continue
            conf = name_score
            # ---- Layer 5: contextual validation --------------------------- #
            cat_check = compare_category(cat, e.category, e.sub_category)
            if cat_check == "exact":
                conf = min(100.0, conf + 2)
                notes.append("category ✓")
            elif cat_check == "compatible":
                notes.append("category family ✓")
            elif cat_check == "mismatch":
                conf -= cfg.category_mismatch_penalty
                notes.append(f"category mismatch ('{cat}' vs '{e.category} / {e.sub_category}')")
            elif cat_check == "inactive":
                conf -= cfg.inactive_category_penalty
                notes.append(f"catalogue category '{e.category}' looks inactive")

            if fn.colors and e.colors and not (fn.colors & e.colors):
                conf -= cfg.color_conflict_penalty
                notes.append(f"colour variant conflict ({'/'.join(fn.colors)} vs {'/'.join(e.colors)})")

            size_check, size_note = compare_sizes(fsize, e.sizes, cfg.size_tolerance)
            notes.append(size_note)
            if size_check == "incompatible":
                conf = min(conf, cfg.review_threshold - 10)      # never matchable
            elif size_check == "mismatch":
                conf = min(conf, cfg.strong_match_threshold - 1)  # at best: manual review
            cands.append(Candidate(
                cat_idx=e.idx, product_id=e.product_id, display_name=e.display_name,
                variant_label=e.variant_label, category=f"{e.category} / {e.sub_category}".strip(" /"),
                name_score=round(name_score, 1), semantic_score=round(sem, 3),
                confidence=round(max(0.0, min(conf, 100.0)), 1), method=method,
                category_check=cat_check, size_check=size_check, notes=notes,
            ))

        cands.sort(key=lambda x: (-x.confidence, -x.name_score, x.cat_idx))
        result.candidates = cands[: cfg.max_candidates]
        self._classify(result, cands)
        return result

    # -- classification ------------------------------------------------------ #
    def _classify(self, res: MatchResult, cands: list[Candidate]) -> None:
        cfg = self.cfg
        if not cands or cands[0].confidence < cfg.review_threshold:
            res.status, res.confidence = UNMATCHED, cands[0].confidence if cands else 0.0
            res.method = cands[0].method if cands else ""
            best = cands[0] if cands else None
            if best and best.size_check == "incompatible":
                res.reasons.append(f"closest name '{best.display_name}' rejected — {best.notes[-1]}")
            elif best:
                res.reasons.append(f"best candidate '{best.display_name}' scored {best.confidence:.0f}% "
                                   f"(below {cfg.review_threshold:.0f}%)")
            else:
                res.reasons.append("no catalogue product shares identifying words with this name")
            res.recommended_action = "Add the product to the catalogue, or map it manually if it exists under another name."
            res.review_code = "NO_MATCH"
            return

        best = cands[0]
        res.confidence, res.method = best.confidence, best.method
        if best.size_check == "mismatch" and best.name_score >= cfg.strong_match_threshold:
            # The product exists but not in this pack size: never push the delivery onto
            # a different variant (e.g. a 250 g delivery onto the 500 g SKU).
            family = [x for x in cands if x.size_check == "mismatch" and x.name_score >= best.name_score - 1]
            res.status = REVIEW
            res.review_code = "VARIANT_MISMATCH"
            res.reasons.append(
                f"product found but no variant matches the delivered pack size {res.farmer_size or '(unknown)'}; "
                f"available: {', '.join(sorted({x.variant_label for x in family}))}"
            )
            res.recommended_action = ("Create the missing catalogue variant, or confirm a variant manually with a "
                                      "pack-size override if the delivery was re-packed.")
            return
        rivals = [x for x in cands[1:] if x.confidence >= cfg.review_threshold
                  and best.confidence - x.confidence <= cfg.ambiguity_margin]

        if rivals:
            same_family = all(basic_clean(self.table.df.at[x.cat_idx, self.table.col("parent_product_name")])
                              == basic_clean(self.table.df.at[best.cat_idx, self.table.col("parent_product_name")])
                              for x in rivals)
            res.status = REVIEW
            res.review_code = "ONE_TO_MANY" if same_family else "MULTIPLE_CANDIDATES"
            res.reasons.append(
                f"{len(rivals) + 1} catalogue rows score within {cfg.ambiguity_margin:.0f} points: "
                + "; ".join(f"{x.display_name} [{x.variant_label}] {x.confidence:.0f}%" for x in [best, *rivals])
            )
            res.recommended_action = "Select the correct catalogue variant in the Manual Review Center."
            return

        if best.confidence >= cfg.auto_match_threshold and best.size_check in ("match", "unknown") \
                and best.category_check != "mismatch":
            res.status, res.assigned_idx = AUTO, best.cat_idx
            res.reasons.append("high-confidence match" + ("" if best.size_check == "match"
                                                         else " (pack size not verifiable)"))
            res.recommended_action = "None — will be updated automatically."
            return
        if best.confidence >= cfg.strong_match_threshold and best.context_validated:
            res.status, res.assigned_idx = AUTO, best.cat_idx
            res.reasons.append("strong match, validated by category and pack size")
            res.recommended_action = "None — will be updated automatically."
            return

        res.status = REVIEW
        if best.confidence >= cfg.strong_match_threshold:
            res.review_code = "CONTEXT_UNVERIFIED"
            res.reasons.append("strong name match but category/pack size could not be fully validated")
            res.recommended_action = "Verify the suggested product and confirm."
        else:
            res.review_code = "LOW_CONFIDENCE"
            res.reasons.append(f"moderate similarity ({best.confidence:.0f}%)")
            res.recommended_action = "Verify the suggestion; confirm or reject."

    # -- conflicts ----------------------------------------------------------- #
    def _detect_conflicts(self, results: list[MatchResult], farmer: LoadedTable) -> None:
        # Duplicate farmer lines (same normalised name) must never both update stock.
        by_name: dict[str, list[MatchResult]] = {}
        for r in results:
            if r.farmer_name:
                by_name.setdefault(basic_clean(r.farmer_name), []).append(r)
        for group in by_name.values():
            if len(group) > 1:
                for r in group:
                    if r.status == AUTO:
                        r.status, r.assigned_idx = REVIEW, None
                    r.review_code = "DUPLICATE_IN_EXTRACT"
                    r.reasons.append(f"product appears {len(group)} times in the extract")
                    r.recommended_action = "Consolidate duplicate lines or confirm each one manually."

        # Many-to-one: several extract rows auto-assigned to the same catalogue row.
        by_target: dict[int, list[MatchResult]] = {}
        for r in results:
            if r.status == AUTO and r.assigned_idx is not None:
                by_target.setdefault(r.assigned_idx, []).append(r)
        for target, group in by_target.items():
            if len(group) > 1:
                names = ", ".join(f"'{g.farmer_name}'" for g in group)
                for r in group:
                    r.status, r.assigned_idx = REVIEW, None
                    r.review_code = "MANY_TO_ONE"
                    r.reasons.append(f"catalogue row also claimed by {names}")
                    r.recommended_action = "Decide which extract line belongs to this catalogue product."


# --------------------------------------------------------------------------- #
# Manual review                                                               #
# --------------------------------------------------------------------------- #
class ReviewDecisionError(ValueError):
    pass


def apply_manual_decision(results: list[MatchResult], farmer_idx: int, action: str,
                          cat_idx: int | None = None, engine: MatchingEngine | None = None,
                          allow_size_override: bool = False, note: str = "", user: str = "reviewer") -> dict:
    """
    Validate and apply a reviewer decision. Returns an audit-log record.

    action: "confirm" (requires cat_idx) | "reject" | "skip"
    """
    target = next((r for r in results if r.farmer_idx == farmer_idx), None)
    if target is None:
        raise ReviewDecisionError(f"Unknown extract row {farmer_idx}.")
    if action not in {"confirm", "reject", "skip"}:
        raise ReviewDecisionError(f"Unknown action '{action}'.")

    if action == "confirm":
        if cat_idx is None:
            raise ReviewDecisionError("A catalogue product must be selected to confirm a match.")
        clash = next((r for r in results if r is not target and r.assigned_idx == cat_idx
                      and r.status in APPLY_STATUSES), None)
        if clash:
            raise ReviewDecisionError(
                f"That catalogue product is already assigned to '{clash.farmer_name}'. "
                "Reject that match first to avoid a duplicate update.")
        cand = next((c for c in target.candidates if c.cat_idx == cat_idx), None)
        if cand is None and engine is not None:
            entry = next((e for e in engine.entries if e.idx == cat_idx), None)
            if entry is None:
                raise ReviewDecisionError(f"Catalogue row {cat_idx} does not exist.")
            size_check, size_note = compare_sizes(target.size_spec, entry.sizes, engine.cfg.size_tolerance)
            cat_check = compare_category(target.farmer_category, entry.category, entry.sub_category)
            cand = Candidate(entry.idx, entry.product_id, entry.display_name, entry.variant_label,
                             f"{entry.category} / {entry.sub_category}", 0.0, 0.0, 0.0, M_MANUAL,
                             cat_check, size_check, ["selected manually from full catalogue", size_note])
            target.candidates.append(cand)
        if cand is None:
            raise ReviewDecisionError(f"Catalogue row {cat_idx} is not a candidate for this product.")
        if cand.size_check in ("mismatch", "incompatible") and not allow_size_override:
            raise ReviewDecisionError(
                f"Pack size conflict: {cand.notes[-1]}. Tick 'override pack-size check' to confirm anyway.")
        target.status, target.assigned_idx, target.decided_by = MANUAL, cat_idx, user
        target.method = M_MANUAL
        target.confidence = cand.confidence
    elif action == "reject":
        target.status, target.assigned_idx, target.decided_by = REJECTED, None, user
    else:
        target.status, target.assigned_idx, target.decided_by = SKIPPED, None, user

    record = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "user": user,
        "extract_row": target.excel_row,
        "farmer_product": target.farmer_name,
        "action": action,
        "catalogue_row_index": cat_idx,
        "catalogue_product": target.assigned.display_name if target.assigned else "",
        "size_override": bool(allow_size_override and action == "confirm"),
        "note": note,
    }
    logger.info("Manual decision: %s", record)
    return record
