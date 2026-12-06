"""Matching Analysis: every extract line, its best match, score, method and evidence."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from core.matching_engine import AUTO, MANUAL, REJECTED, REVIEW, SKIPPED, UNMATCHED
from dashboard.state import get_analysis
from dashboard.theme import STATUS_ICON, confidence_color, empty_state, esc, hero, section, status_badge

METHOD_HELP = {
    "Exact": "Layer 1 — identical after case/whitespace/punctuation normalisation",
    "Normalized": "Layer 2 — identical after synonyms, plurals, descriptors and word order",
    "Fuzzy": "Layer 3 — RapidFuzz token-sort / token-set / WRatio with core-word coverage",
    "Semantic": "Layer 4 — embedding similarity (supporting evidence, never auto-applied alone)",
    "Manual": "Confirmed by a reviewer",
}


def render() -> None:
    hero("Matching Analysis", "Five-layer matching with contextual validation. Every decision is explainable.",
         ["Exact", "Normalized", "Fuzzy", "Semantic", "Context"])
    a = get_analysis()
    if a is None:
        empty_state("Nothing to analyse yet", "Run matching from Upload & Validate.")
        return

    rows = []
    for r in a.results:
        c = r.assigned or r.best
        rows.append({
            "Status": f"{STATUS_ICON.get(r.status, '')} {r.status}",
            "Farmer Product Name": r.farmer_name,
            "Matched Catalogue Product": c.display_name if c else "—",
            "Variant": c.variant_label if c else "",
            "Matching Score": r.confidence,
            "Matching Method": r.method or "—",
            "Product Category": c.category if c else "",
            "Extract Pack": r.farmer_size,
            "Review Action": r.recommended_action,
        })
    df = pd.DataFrame(rows)

    f1, f2 = st.columns([2, 1])
    with f1:
        statuses = [s for s in (AUTO, MANUAL, REVIEW, SKIPPED, UNMATCHED, REJECTED) if any(r.status == s for r in a.results)]
        chosen = st.multiselect("Filter by status", statuses, default=statuses)
    with f2:
        q = st.text_input("Search product", placeholder="e.g. capsicum")
    view = df[df["Status"].str.split(" ", n=1).str[1].isin(chosen)]
    if q:
        view = view[view["Farmer Product Name"].str.contains(q, case=False) |
                    view["Matched Catalogue Product"].str.contains(q, case=False)]

    st.dataframe(
        view, hide_index=True, width="stretch", height=min(60 + 36 * len(view), 520),
        column_config={
            "Matching Score": st.column_config.ProgressColumn("Matching Score", min_value=0, max_value=100,
                                                              format="%.1f%%"),
            "Matching Method": st.column_config.TextColumn("Method", help=" · ".join(f"{k}: {v}" for k, v in METHOD_HELP.items())),
            "Review Action": st.column_config.TextColumn("Review Action", width="large"),
        },
    )
    st.caption("Score bands: ≥ {0:g}% auto · {1:g}–{0:g}% auto only if category + pack size validate · "
               "{2:g}–{1:g}% manual review · < {2:g}% unmatched.".format(
                   a.config.auto_match_threshold, a.config.strong_match_threshold, a.config.review_threshold))

    section("Evidence explorer", "why each product was (or wasn't) matched")
    for r in a.results:
        with st.expander(f"{STATUS_ICON.get(r.status, '')}  {r.farmer_name}  —  {r.status} · {r.confidence:.0f}%"):
            st.markdown(
                f"{status_badge(r.status)} &nbsp; <span class='pill'>category: {esc(r.farmer_category or '—')}</span>"
                f"<span class='pill'>pack: {esc(r.farmer_size or '—')}</span>"
                f"<span class='pill'>extract row {r.excel_row}</span>"
                f"<div class='muted' style='margin:.6rem 0'><b>Reason:</b> {esc('; '.join(r.reasons))}<br>"
                f"<b>Action:</b> {esc(r.recommended_action)}</div>", unsafe_allow_html=True)
            if not r.candidates:
                st.caption("No candidate shared identifying words with this product.")
            for c in r.candidates:
                color = confidence_color(c.confidence, a.config.review_threshold, a.config.strong_match_threshold)
                chosen_mark = " · <b style='color:#15803D'>selected</b>" if c.cat_idx == r.assigned_idx else ""
                st.markdown(
                    f"<div class='cand'><div class='name'>{esc(c.display_name)} "
                    f"<span class='pill'>{esc(c.variant_label)}</span>{chosen_mark}</div>"
                    f"<div class='meta'>Confidence <b>{c.confidence:.1f}%</b> · name {c.name_score:.0f} · "
                    f"semantic {c.semantic_score:.2f} · {esc(c.method)} · category {esc(c.category_check)} · "
                    f"pack size {esc(c.size_check)}</div>"
                    f"<div class='meta'>{esc(' · '.join(c.notes))}</div>"
                    f"<div class='bar'><div style='width:{c.confidence}%;background:{color}'></div></div></div>",
                    unsafe_allow_html=True)
