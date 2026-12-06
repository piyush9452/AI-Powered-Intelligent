"""Manual Review Center: resolve ambiguous matches with validated, logged decisions."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from core.matching_engine import (MANUAL, REJECTED, REVIEW, SKIPPED, UNMATCHED, ReviewDecisionError,
                                  apply_manual_decision)
from core.pipeline import persist_review_log
from dashboard.state import get_analysis, invalidate_outcome
from dashboard.theme import confidence_color, empty_state, esc, hero, kpi_cards, section, status_badge, STATUS

SEARCH_SENTINEL = "__search__"


def _decide(a, r, action: str, cat_idx: int | None, override: bool, note: str) -> None:
    try:
        rec = apply_manual_decision(a.results, r.farmer_idx, action, cat_idx, a.engine, override, note,
                                    st.session_state.get("reviewer", "reviewer") or "reviewer")
    except ReviewDecisionError as exc:
        st.session_state["review_error"] = (r.farmer_idx, str(exc))
        return
    a.review_log.append(rec)
    persist_review_log([rec])
    invalidate_outcome()
    st.session_state.pop("review_error", None)
    st.toast(f"{action.title()} · {r.farmer_name}", icon="📝")


def _review_card(a, r, catalogue_options: dict[str, int]) -> None:
    cfg = a.config
    st.markdown(
        f"<div class='card' style='margin-bottom:.6rem'><div style='display:flex;justify-content:space-between;"
        f"align-items:center'><h4>{esc(r.farmer_name)}</h4>{status_badge(r.status)}</div>"
        f"<span class='pill'>category {esc(r.farmer_category or '—')}</span>"
        f"<span class='pill'>pack {esc(r.farmer_size or '—')}</span>"
        f"<span class='pill'>{esc(r.review_code or '—')}</span><span class='pill'>extract row {r.excel_row}</span>"
        f"<div class='muted' style='margin-top:.5rem'>{esc('; '.join(r.reasons))}</div>"
        f"<div class='muted'><b>Recommended:</b> {esc(r.recommended_action)}</div></div>",
        unsafe_allow_html=True)

    labels: dict[str, int | str] = {}
    for c in r.candidates:
        flag = " ⚠ pack-size conflict" if c.size_check in ("mismatch", "incompatible") else ""
        labels[f"{c.display_name}  [{c.variant_label}]  —  {c.confidence:.0f}%{flag}"] = c.cat_idx
    labels["🔎  Search the full catalogue…"] = SEARCH_SENTINEL

    left, right = st.columns([1.5, 1], gap="large")
    with left:
        for c in r.candidates[:4]:
            color = confidence_color(c.confidence, cfg.review_threshold, cfg.strong_match_threshold)
            st.markdown(
                f"<div class='cand'><div class='name'>{esc(c.display_name)} <span class='pill'>{esc(c.variant_label)}</span>"
                f"<span class='pill'>row {a.catalogue.excel_row(c.cat_idx)}</span></div>"
                f"<div class='meta'>{c.confidence:.1f}% · {esc(c.method)} · category {esc(c.category_check)} · "
                f"pack {esc(c.size_check)} — {esc(c.notes[-1] if c.notes else '')}</div>"
                f"<div class='bar'><div style='width:{c.confidence}%;background:{color}'></div></div></div>",
                unsafe_allow_html=True)
    with right:
        key = f"rv_{r.farmer_idx}"
        choice = st.radio("Select the correct catalogue product", list(labels), key=f"{key}_choice",
                          label_visibility="visible")
        cat_idx = labels[choice]
        if cat_idx == SEARCH_SENTINEL:
            pick = st.selectbox("Catalogue product", list(catalogue_options), index=None,
                                placeholder="Type to search 800+ products…", key=f"{key}_search")
            cat_idx = catalogue_options.get(pick) if pick else None
        override = st.checkbox("Override pack-size check (I confirm the delivery maps to this variant)",
                               key=f"{key}_override")
        note = st.text_input("Reviewer note (optional)", key=f"{key}_note")
        b1, b2, b3 = st.columns(3)
        if b1.button("✓ Confirm", key=f"{key}_ok", type="primary", width="stretch"):
            _decide(a, r, "confirm", cat_idx if isinstance(cat_idx, int) else None, override, note)
            st.rerun()
        if b2.button("✕ Reject", key=f"{key}_rej", width="stretch"):
            _decide(a, r, "reject", None, False, note)
            st.rerun()
        if b3.button("» Skip", key=f"{key}_skip", width="stretch"):
            _decide(a, r, "skip", None, False, note)
            st.rerun()
        err = st.session_state.get("review_error")
        if err and err[0] == r.farmer_idx:
            st.error(err[1])


def render() -> None:
    hero("Manual Review Center", "Ambiguous matches are never applied automatically. Confirm, reject or skip — "
         "every decision is validated and written to an audit log.")
    a = get_analysis()
    if a is None:
        empty_state("Nothing to review", "Run matching first.")
        return

    st.session_state.setdefault("reviewer", "reviewer")
    pending = [r for r in a.results if r.status in (REVIEW, SKIPPED)]
    unmatched = [r for r in a.results if r.status in (UNMATCHED, REJECTED)]
    decided = [r for r in a.results if r.decided_by != "engine"]
    kpi_cards([
        {"label": "Awaiting review", "value": len(pending), "accent": STATUS[REVIEW], "icon": "!"},
        {"label": "Decisions logged", "value": len(a.review_log), "accent": STATUS[MANUAL], "icon": "📝"},
        {"label": "Unmatched (mappable)", "value": len(unmatched), "accent": STATUS[UNMATCHED], "icon": "✕"},
    ])
    c1, c2 = st.columns([1, 2])
    with c1:
        st.text_input("Reviewer name", key="reviewer")
    with c2:
        include_unmatched = st.toggle("Also map unmatched products manually", value=False,
                                      help="Use when you know a product exists under a different name.")

    catalogue_options = {f"{e.display_name}  [{e.variant_label}]  · row {a.catalogue.excel_row(e.idx)}": e.idx
                         for e in a.engine.entries}
    queue = pending + (unmatched if include_unmatched else [])
    section("Review queue", f"{len(queue)} item(s)")
    if not queue:
        st.success("All caught up — no ambiguous matches pending. Continue to Update Preview.")
    for r in queue:
        _review_card(a, r, catalogue_options)
        st.write("")

    if decided:
        section("Decisions", "reopen to change your mind")
        for r in decided:
            col_a, col_b = st.columns([5, 1])
            target = r.assigned.display_name if r.assigned else "—"
            col_a.markdown(f"{status_badge(r.status)} &nbsp; **{esc(r.farmer_name)}** → {esc(target)} "
                           f"<span class='muted'>by {esc(r.decided_by)}</span>", unsafe_allow_html=True)
            if col_b.button("Reopen", key=f"reopen_{r.farmer_idx}", width="stretch"):
                r.status, r.assigned_idx, r.decided_by = REVIEW, None, "engine"
                rec = {"timestamp": pd.Timestamp.now().isoformat(timespec="seconds"),
                       "user": st.session_state.get("reviewer"), "extract_row": r.excel_row,
                       "farmer_product": r.farmer_name, "action": "reopen", "catalogue_row_index": None,
                       "catalogue_product": "", "size_override": False, "note": ""}
                a.review_log.append(rec)
                persist_review_log([rec])
                invalidate_outcome()
                st.rerun()

    if a.review_log:
        section("Audit log", "persisted to output/manual_review_log.jsonl")
        st.dataframe(pd.DataFrame(a.review_log), hide_index=True, width="stretch")
