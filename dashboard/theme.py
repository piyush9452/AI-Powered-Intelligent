"""Visual system for the dashboard: CSS, colour tokens and small HTML components."""
from __future__ import annotations

import html

import streamlit as st

from core.matching_engine import AUTO, MANUAL, REJECTED, REVIEW, SKIPPED, UNMATCHED

# Brand tokens -------------------------------------------------------------
INK = "#0F172A"
INK_2 = "#475569"
INK_3 = "#94A3B8"
SURFACE = "#FFFFFF"
CANVAS = "#F6F8F7"
BORDER = "#E2E8F0"
BRAND = "#15803D"
BRAND_DARK = "#0F3D2A"
BRAND_SOFT = "#DCFCE7"

# Status palette (reserved for state; always paired with a text label)
STATUS = {
    AUTO: "#0AAC23",
    MANUAL: "#00B894",
    REVIEW: "#FBB315",
    SKIPPED: "#F18A59",
    UNMATCHED: "#DC3C3D",
    REJECTED: "#94A3B8",
}
STATUS_ICON = {AUTO: "✓", MANUAL: "✓", REVIEW: "!", SKIPPED: "»", UNMATCHED: "✕", REJECTED: "⊘"}

PLOTLY_LAYOUT = dict(
    font=dict(family="Inter, -apple-system, Segoe UI, sans-serif", color=INK_2, size=12),
    paper_bgcolor="rgba(0,0,0,0)",
    plot_bgcolor="rgba(0,0,0,0)",
    margin=dict(l=8, r=8, t=8, b=8),
    hoverlabel=dict(bgcolor=SURFACE, bordercolor=BORDER, font=dict(color=INK, size=12)),
)

CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');
html, body, [class*="css"], .stMarkdown, .stText, button, input, textarea {{
  font-family: 'Inter', -apple-system, 'Segoe UI', sans-serif !important;
}}
.stApp {{ background: {CANVAS}; }}
.block-container {{ padding-top: 1.6rem; padding-bottom: 3rem; max-width: 1400px; }}
header[data-testid="stHeader"] {{ background: transparent; }}
#MainMenu, footer {{ visibility: hidden; }}

/* Sidebar */
section[data-testid="stSidebar"] {{ background: {BRAND_DARK}; border-right: none; }}
section[data-testid="stSidebar"] * {{ color: #E2E8F0; }}
section[data-testid="stSidebar"] .stRadio label p {{ font-size: 0.93rem; font-weight: 500; }}
section[data-testid="stSidebar"] [data-baseweb="select"] * {{ color: {INK}; }}
section[data-testid="stSidebar"] div[data-testid="stExpander"] {{ background: rgba(255,255,255,.06);
  border:1px solid rgba(255,255,255,.14); }}
section[data-testid="stSidebar"] div[data-testid="stExpander"] summary:hover {{ background: rgba(255,255,255,.06); }}
section[data-testid="stSidebar"] code {{ background: rgba(255,255,255,.12); color:#BBF7D0 !important; }}
section[data-testid="stSidebar"] [data-baseweb="select"] > div {{ background:#fff; }}
section[data-testid="stSidebar"] hr {{ border-color: rgba(255,255,255,0.12); }}
.brand {{ display:flex; align-items:center; gap:.65rem; margin:.2rem 0 1.2rem 0; }}
.brand-mark {{ width:38px; height:38px; border-radius:11px; display:grid; place-items:center;
  background: linear-gradient(135deg, #22C55E, #15803D); color:#fff !important; font-weight:800; font-size:1.05rem;
  box-shadow: 0 6px 18px rgba(34,197,94,.35); }}
.brand-name {{ font-weight:800; font-size:1.15rem; letter-spacing:-.02em; color:#fff !important; }}
.brand-sub {{ font-size:.72rem; color:#A7F3D0 !important; letter-spacing:.04em; text-transform:uppercase; }}

/* Stepper */
.stepper {{ display:flex; flex-direction:column; gap:.35rem; margin:.4rem 0 .8rem 0; }}
.step {{ display:flex; align-items:center; gap:.55rem; font-size:.8rem; color:#CBD5E1 !important; }}
.step .dot {{ width:20px; height:20px; border-radius:50%; display:grid; place-items:center; font-size:.68rem;
  border:1.5px solid rgba(255,255,255,.25); color:#CBD5E1 !important; flex:none; }}
.step.done .dot {{ background:#22C55E; border-color:#22C55E; color:#04210F !important; font-weight:700; }}
.step.active .dot {{ border-color:#4ADE80; color:#4ADE80 !important; }}
.step.active {{ color:#fff !important; font-weight:600; }}

/* Hero */
.hero {{ background: linear-gradient(120deg, {BRAND_DARK} 0%, #14532D 55%, #166534 100%);
  border-radius: 18px; padding: 1.6rem 1.8rem; color: #fff; margin-bottom: 1.3rem; position: relative; overflow:hidden;
  animation: fadeUp .45s ease both; }}
.hero:after {{ content:""; position:absolute; right:-60px; top:-60px; width:240px; height:240px; border-radius:50%;
  background: radial-gradient(circle, rgba(74,222,128,.35), rgba(74,222,128,0) 70%); }}
.hero h1 {{ color:#fff; font-size:1.65rem; font-weight:800; letter-spacing:-.025em; margin:0 0 .25rem 0; padding:0; }}
.hero p {{ color:#BBF7D0; margin:0; font-size:.95rem; }}
.hero .chip {{ display:inline-block; margin-top:.8rem; margin-right:.4rem; padding:.22rem .65rem; border-radius:999px;
  background: rgba(255,255,255,.12); border:1px solid rgba(255,255,255,.18); font-size:.75rem; color:#ECFDF5; }}

/* Section title */
.section-title {{ display:flex; align-items:baseline; justify-content:space-between; margin: 1.2rem 0 .6rem 0; }}
.section-title .t {{ font-size:1.05rem; font-weight:700; color:{INK}; letter-spacing:-.01em; }}
.section-title span {{ font-size:.8rem; color:{INK_3}; }}

/* KPI cards */
.kpi-grid {{ display:grid; grid-template-columns: repeat(auto-fit, minmax(165px, 1fr)); gap: .85rem; }}
.kpi {{ background:{SURFACE}; border:1px solid {BORDER}; border-radius:14px; padding:1rem 1.1rem;
  box-shadow: 0 1px 2px rgba(15,23,42,.04); transition: transform .15s ease, box-shadow .15s ease;
  animation: fadeUp .5s ease both; position:relative; overflow:hidden; }}
.kpi:hover {{ transform: translateY(-2px); box-shadow: 0 10px 24px rgba(15,23,42,.08); }}
.kpi:before {{ content:""; position:absolute; left:0; top:0; bottom:0; width:4px; background: var(--accent, {BRAND}); }}
.kpi .label {{ font-size:.75rem; color:{INK_2}; font-weight:600; text-transform:uppercase; letter-spacing:.05em; }}
.kpi .value {{ font-size:1.9rem; font-weight:800; color:{INK}; letter-spacing:-.03em; line-height:1.15; margin-top:.25rem; }}
.kpi .sub {{ font-size:.78rem; color:{INK_3}; margin-top:.15rem; }}
.kpi .icon {{ position:absolute; right:.9rem; top:.85rem; font-size:1.05rem; opacity:.85; }}

/* Generic card */
.card {{ background:{SURFACE}; border:1px solid {BORDER}; border-radius:14px; padding:1.1rem 1.2rem;
  box-shadow: 0 1px 2px rgba(15,23,42,.04); animation: fadeUp .5s ease both; }}
.card h4 {{ margin:0 0 .2rem 0; font-size:.95rem; color:{INK}; font-weight:700; }}
.muted {{ color:{INK_2}; font-size:.85rem; }}

/* Badges */
.badge {{ display:inline-flex; align-items:center; gap:.3rem; padding:.18rem .6rem; border-radius:999px;
  font-size:.74rem; font-weight:600; border:1px solid transparent; white-space:nowrap; }}
.pill {{ display:inline-block; padding:.12rem .5rem; border-radius:6px; font-size:.72rem; background:{CANVAS};
  border:1px solid {BORDER}; color:{INK_2}; margin-right:.25rem; }}

/* Review candidate */
.cand {{ border:1px solid {BORDER}; border-radius:12px; padding:.7rem .9rem; margin-bottom:.5rem; background:{SURFACE}; }}
.cand .name {{ font-weight:600; color:{INK}; font-size:.9rem; }}
.cand .meta {{ font-size:.78rem; color:{INK_2}; margin-top:.15rem; }}
.bar {{ height:6px; background:#EEF2F7; border-radius:4px; overflow:hidden; margin-top:.45rem; }}
.bar > div {{ height:100%; border-radius:4px; }}

/* Check list */
.check {{ display:flex; gap:.6rem; align-items:flex-start; padding:.45rem 0; border-bottom:1px dashed {BORDER}; font-size:.86rem; }}
.check:last-child {{ border-bottom:none; }}
.check .ok {{ color:#15803D; font-weight:800; }} .check .bad {{ color:#DC2626; font-weight:800; }}

/* Streamlit widgets polish */
div[data-testid="stDataFrame"] {{ border:1px solid {BORDER}; border-radius:12px; overflow:hidden; background:{SURFACE}; }}
.stButton > button, .stDownloadButton > button {{ border-radius:10px; font-weight:600; border:1px solid {BORDER};
  transition: all .15s ease; }}
.stButton > button[kind="primary"], .stDownloadButton > button[kind="primary"] {{ background:{BRAND}; border-color:{BRAND}; color:#fff; }}
.stButton > button:hover {{ transform: translateY(-1px); box-shadow: 0 6px 16px rgba(21,128,61,.18); }}
div[data-testid="stFileUploader"] section {{ border-radius:12px; border:1.5px dashed #A7F3D0; background:#F0FDF4; }}
div[data-testid="stExpander"] {{ border:1px solid {BORDER}; border-radius:12px; background:{SURFACE}; }}
.stTabs [data-baseweb="tab-list"] {{ gap:.25rem; }}
.stTabs [data-baseweb="tab"] {{ border-radius:8px 8px 0 0; padding:.45rem .9rem; font-weight:600; }}

@keyframes fadeUp {{ from {{ opacity:0; transform: translateY(6px); }} to {{ opacity:1; transform:none; }} }}
</style>
"""


def inject_css() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def esc(text: object) -> str:
    return html.escape("" if text is None else str(text))


def hero(title: str, subtitle: str, chips: list[str] | None = None) -> None:
    chip_html = "".join(f'<span class="chip">{esc(c)}</span>' for c in (chips or []))
    st.markdown(f'<div class="hero"><h1>{esc(title)}</h1><p>{esc(subtitle)}</p>{chip_html}</div>',
                unsafe_allow_html=True)


def section(title: str, hint: str = "") -> None:
    st.markdown(f'<div class="section-title"><div class="t">{esc(title)}</div><span>{esc(hint)}</span></div>',
                unsafe_allow_html=True)


def kpi_cards(items: list[dict]) -> None:
    """items: {label, value, sub?, accent?, icon?}"""
    cards = []
    for k in items:
        cards.append(
            f'<div class="kpi" style="--accent:{k.get("accent", BRAND)}">'
            f'<div class="icon">{esc(k.get("icon", ""))}</div>'
            f'<div class="label">{esc(k["label"])}</div>'
            f'<div class="value">{esc(k["value"])}</div>'
            f'<div class="sub">{esc(k.get("sub", ""))}</div></div>'
        )
    st.markdown(f'<div class="kpi-grid">{"".join(cards)}</div>', unsafe_allow_html=True)


def status_badge(status: str) -> str:
    color = STATUS.get(status, INK_3)
    return (f'<span class="badge" style="background:{color}1F;border-color:{color}66;color:{INK}">'
            f'<span style="color:{color}">{STATUS_ICON.get(status, "•")}</span>{esc(status)}</span>')


def confidence_color(score: float, review: float = 70, strong: float = 85) -> str:
    if score >= strong:
        return STATUS[AUTO]
    if score >= review:
        return STATUS[REVIEW]
    return STATUS[UNMATCHED]


def empty_state(message: str, hint: str = "") -> None:
    st.markdown(
        f'<div class="card" style="text-align:center;padding:2.4rem 1rem">'
        f'<div style="font-size:2rem">🌿</div><h4 style="margin-top:.4rem">{esc(message)}</h4>'
        f'<div class="muted">{esc(hint)}</div></div>', unsafe_allow_html=True)
