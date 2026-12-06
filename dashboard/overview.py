"""Overview: KPIs and the big picture of the current batch."""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core.data_validator import SEV_ERROR
from core.matching_engine import AUTO, MANUAL, REJECTED, REVIEW, SKIPPED, UNMATCHED
from core.pipeline import preview
from dashboard.state import get_analysis, get_outcome
from dashboard.theme import (BORDER, BRAND, INK, INK_2, PLOTLY_LAYOUT, STATUS, STATUS_ICON, empty_state, hero,
                             kpi_cards, section)


SHORT = {AUTO: "Auto", MANUAL: "Manual", REVIEW: "Review", SKIPPED: "Skipped", UNMATCHED: "Unmatched",
         REJECTED: "Rejected"}


def _status_chart(counts: dict[str, int]) -> go.Figure:
    order = [s for s in (AUTO, MANUAL, REVIEW, SKIPPED, REJECTED, UNMATCHED) if counts.get(s)]
    fig = go.Figure(go.Pie(
        labels=[f"{STATUS_ICON[s]} {s}" for s in order], values=[counts[s] for s in order], hole=.68,
        marker=dict(colors=[STATUS[s] for s in order], line=dict(color="#FFFFFF", width=2)),
        sort=False, textinfo="value", textfont=dict(color="#FFFFFF", size=13),
        hovertemplate="%{label}<br><b>%{value}</b> products (%{percent})<extra></extra>",
    ))
    total = sum(counts.values())
    fig.update_layout(**PLOTLY_LAYOUT, height=290, showlegend=True,
                      legend=dict(orientation="v", x=1.0, y=.5, font=dict(size=12, color=INK_2)),
                      annotations=[dict(text=f"<b style='font-size:26px;color:{INK}'>{total}</b><br>"
                                              f"<span style='color:{INK_2}'>extract lines</span>",
                                         showarrow=False, x=.5, y=.5)])
    return fig


def _confidence_chart(results, cfg) -> go.Figure:
    rows = sorted(results, key=lambda r: r.confidence)
    fig = go.Figure(go.Bar(
        x=[r.confidence for r in rows], y=[r.farmer_name for r in rows], orientation="h",
        marker=dict(color=[STATUS[r.status] for r in rows], line=dict(color="#FFFFFF", width=2),
                    cornerradius=4),
        text=[f"{r.confidence:.0f}%  {STATUS_ICON[r.status]} {SHORT.get(r.status, r.status)}" for r in rows], textposition="outside",
        textfont=dict(color=INK_2, size=11), cliponaxis=False,
        customdata=[(r.best.display_name if r.best else "—", r.method or "—") for r in rows],
        hovertemplate="<b>%{y}</b><br>Score %{x:.1f}%<br>Best: %{customdata[0]}<br>Method: %{customdata[1]}"
                      "<extra></extra>",
    ))
    for x, label in ((cfg.review_threshold, "review"), (cfg.strong_match_threshold, "strong"),
                     (cfg.auto_match_threshold, "auto")):
        fig.add_vline(x=x, line=dict(color="#CBD5E1", width=1, dash="dot"),
                      annotation=dict(text=label, font=dict(size=10, color=INK_2), yanchor="bottom"),
                      annotation_position="top")
    fig.update_layout(**PLOTLY_LAYOUT, height=max(260, 34 * len(rows) + 60), bargap=.35,
                      xaxis=dict(range=[0, 104], showgrid=True, gridcolor="#EEF2F7", zeroline=False,
                                 ticksuffix="%", tickvals=[0, 25, 50, 70, 85, 100]),
                      yaxis=dict(showgrid=False, tickfont=dict(color=INK, size=12)))
    fig.update_layout(margin=dict(l=8, r=110, t=26, b=8))
    return fig


def _issues_chart(issue_df: pd.DataFrame) -> go.Figure:
    agg = issue_df.groupby("Category").size().sort_values()
    fig = go.Figure(go.Bar(
        x=agg.values, y=agg.index, orientation="h",
        marker=dict(color=BRAND, line=dict(color="#FFFFFF", width=2), cornerradius=4),
        text=agg.values, textposition="outside", textfont=dict(color=INK_2), cliponaxis=False,
        hovertemplate="%{y}: <b>%{x}</b><extra></extra>",
    ))
    fig.update_layout(**PLOTLY_LAYOUT, height=max(220, 34 * len(agg) + 40), bargap=.4,
                      xaxis=dict(showgrid=True, gridcolor="#EEF2F7", zeroline=False),
                      yaxis=dict(tickfont=dict(color=INK, size=12)))
    return fig


def render() -> None:
    a = get_analysis()
    o = get_outcome()
    chips = []
    if a:
        chips = [f"Batch {a.batch_id}", f"Semantic: {a.engine.semantic_status}",
                 f"Duplicate guard: {a.reprocessing.status}"]
    hero("Inventory Sync Overview",
         "Intelligent matching of farmer deliveries to the product catalogue — prices, MRP and stock in one "
         "verified pass.", chips)
    if a is None:
        empty_state("No batch analysed yet", "Go to Upload & Validate to load the two workbooks and run matching.")
        return

    counts = a.counts()
    plan = o.plan if o else preview(a)
    updated = sum(ch.has_change for ch in plan.changes)
    issues = a.validation_issues + plan.issues
    errors = sum(i.severity == SEV_ERROR for i in issues)
    matched = counts[AUTO] + counts[MANUAL]
    n_far = len(a.farmer.df)
    kpi_cards([
        {"label": "Catalogue products", "value": f"{len(a.catalogue.df):,}", "sub": f"sheet '{a.catalogue.sheet_name}'",
         "accent": "#0F3D2A", "icon": "📦"},
        {"label": "Farmer extract lines", "value": n_far, "sub": a.farmer.source.name, "accent": "#0F3D2A", "icon": "🚜"},
        {"label": "Matched", "value": matched, "sub": f"{matched / n_far:.0%} · {counts[MANUAL]} manual" if n_far else "",
         "accent": STATUS[AUTO], "icon": "✓"},
        {"label": "Products updated", "value": updated, "sub": "generated" if o else "pending commit",
         "accent": BRAND, "icon": "↻"},
        {"label": "Unmatched", "value": counts[UNMATCHED] + counts[REJECTED], "sub": "never force-matched",
         "accent": STATUS[UNMATCHED], "icon": "✕"},
        {"label": "Ambiguous", "value": counts[REVIEW] + counts[SKIPPED], "sub": "awaiting review",
         "accent": STATUS[REVIEW], "icon": "!"},
        {"label": "Validation errors", "value": errors, "sub": f"{len(issues)} issues total",
         "accent": "#F18A59", "icon": "⚠"},
    ])

    c1, c2 = st.columns([1, 1.45], gap="large")
    with c1:
        section("Match outcome", "share of extract lines")
        st.plotly_chart(_status_chart(counts), width="stretch", config={"displayModeBar": False})
    with c2:
        section("Confidence by product", "dotted lines = thresholds")
        st.plotly_chart(_confidence_chart(a.results, a.config), width="stretch", config={"displayModeBar": False})

    c3, c4 = st.columns([1.2, 1], gap="large")
    with c3:
        section("Issues by type", "across both files and the update plan")
        if issues:
            st.plotly_chart(_issues_chart(pd.DataFrame([i.to_dict() for i in issues])), width="stretch",
                            config={"displayModeBar": False})
        else:
            st.success("No issues detected.")
    with c4:
        section("Batch status")
        rp = a.reprocessing
        icon = {"ok": "🟢", "regenerate": "🟡", "blocked": "🔴"}[rp.status]
        out_line = (f"Output verified ✓ — {len(o.change_log)} cells changed"
                    if o and o.verified else ("Output not yet generated" if not o else "Output failed verification"))
        st.markdown(
            f'<div class="card"><h4>{icon} Duplicate-processing guard: {rp.status.upper()}</h4>'
            f'<div class="muted">{rp.message}</div>'
            f'<hr style="border:none;border-top:1px solid {BORDER};margin:.8rem 0">'
            f'<h4>📄 {out_line}</h4>'
            f'<div class="muted">Stock policy: <b>{"Existing + Delivered Qnty" if a.config.stock_increment_source == "delivered_qty" else "Existing + Count of Pack"}</b>'
            f' · Thresholds {a.config.auto_match_threshold:g} / {a.config.strong_match_threshold:g} / '
            f'{a.config.review_threshold:g}</div></div>', unsafe_allow_html=True)
