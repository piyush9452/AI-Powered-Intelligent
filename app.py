"""
SyncIQ — AI-Powered Product & Inventory Synchronization System.

Run:  streamlit run app.py
"""
from __future__ import annotations

import streamlit as st

st.set_page_config(page_title="SyncIQ · Product & Inventory Sync", page_icon="🌿", layout="wide",
                   initial_sidebar_state="expanded")

from config import APP_NAME, APP_TAGLINE, MatchingConfig  # noqa: E402
from core.pipeline import setup_logging  # noqa: E402
from dashboard import manual_review, matching, overview, preview, reports, upload  # noqa: E402
from dashboard.state import config_changed, current_step, get_analysis, init_state  # noqa: E402
from dashboard.theme import inject_css  # noqa: E402

setup_logging()
init_state()
inject_css()

PAGES = {
    "📊  Overview": overview.render,
    "📤  Upload & Validate": upload.render,
    "🧠  Matching Analysis": matching.render,
    "🧑‍⚖️  Manual Review": manual_review.render,
    "🔍  Update Preview": preview.render,
    "📥  Reports & Downloads": reports.render,
}
STEPS = ["Upload files", "Run matching", "Review ambiguous", "Generate & verify"]


def sidebar() -> str:
    with st.sidebar:
        st.markdown(f"<div class='brand'><div class='brand-mark'>S</div><div><div class='brand-name'>{APP_NAME}</div>"
                    f"<div class='brand-sub'>{APP_TAGLINE.split('—')[0]}</div></div></div>", unsafe_allow_html=True)
        default = 1 if get_analysis() is None else 0
        page = st.radio("Navigation", list(PAGES), index=default, label_visibility="collapsed", key="nav")

        step = current_step()
        html = "".join(
            f"<div class='step {'done' if i < step else 'active' if i == step else ''}'>"
            f"<div class='dot'>{'✓' if i < step else i + 1}</div>{s}</div>" for i, s in enumerate(STEPS))
        st.markdown("<hr>", unsafe_allow_html=True)
        st.markdown(f"<div style='font-size:.72rem;letter-spacing:.06em;text-transform:uppercase;opacity:.7'>"
                    f"Workflow</div><div class='stepper'>{html}</div>", unsafe_allow_html=True)
        st.markdown("<hr>", unsafe_allow_html=True)

        cfg: MatchingConfig = st.session_state["config"]
        with st.expander("⚙️  Matching thresholds", expanded=False):
            cfg.auto_match_threshold = st.slider("Auto-match ≥", 80.0, 100.0, cfg.auto_match_threshold, 1.0)
            cfg.strong_match_threshold = st.slider("Strong match ≥ (needs context)", 70.0,
                                                   cfg.auto_match_threshold, min(cfg.strong_match_threshold,
                                                                                  cfg.auto_match_threshold), 1.0)
            cfg.review_threshold = st.slider("Manual review ≥", 40.0, cfg.strong_match_threshold,
                                             min(cfg.review_threshold, cfg.strong_match_threshold), 1.0)
            cfg.ambiguity_margin = st.slider("Ambiguity margin (points)", 0.0, 15.0, cfg.ambiguity_margin, 0.5)
            cfg.size_tolerance = st.slider("Pack-size tolerance", 0.0, 0.2, cfg.size_tolerance, 0.01)
        with st.expander("🧠  Semantic layer", expanded=False):
            cfg.use_semantic = st.toggle("Enable semantic matching", cfg.use_semantic)
            cfg.semantic_backend = st.selectbox(
                "Backend", ["auto", "sentence-transformers", "tfidf"],
                index=["auto", "sentence-transformers", "tfidf"].index(cfg.semantic_backend),
                help="'auto' uses sentence-transformers when installed, otherwise a TF-IDF char n-gram model.")
        with st.expander("📦  Stock policy & safety", expanded=False):
            opts = {"Existing + Delivered Qnty (spec)": "delivered_qty", "Existing + Count of Pack": "count_of_pack"}
            label = next(k for k, v in opts.items() if v == cfg.stock_increment_source)
            cfg.stock_increment_source = opts[st.radio("New stock =", list(opts), index=list(opts).index(label))]
            cfg.allow_reprocessing = st.checkbox("Allow re-processing (override duplicate guard)",
                                                 cfg.allow_reprocessing,
                                                 help="Only if you are certain this extract was never applied.")
        if config_changed():
            st.warning("Settings changed — re-run matching to apply.", icon="🔁")
            if st.button("Re-run matching", width="stretch"):
                from core.pipeline import analyze
                with st.spinner("Re-running…"):
                    st.session_state["analysis"] = analyze(st.session_state["catalogue_src"],
                                                           st.session_state["farmer_src"], cfg)
                    st.session_state["analysis_config"] = cfg.to_dict()
                    st.session_state["outcome"] = None
                st.rerun()
        a = get_analysis()
        if a is not None:
            st.caption(f"Batch `{a.batch_id}`")
    return page


def demo_bootstrap() -> None:
    """`?demo=1` loads the bundled sample files and runs matching — handy for evaluators."""
    if st.query_params.get("demo") != "1" or st.session_state.get("demo_done"):
        return
    from core.excel_reader import SourceFile
    from core.pipeline import analyze
    from dashboard.upload import SAMPLE_CATALOGUE, SAMPLE_FARMER

    if SAMPLE_CATALOGUE.exists() and SAMPLE_FARMER.exists():
        st.session_state["catalogue_src"] = SourceFile.from_path(SAMPLE_CATALOGUE)
        st.session_state["farmer_src"] = SourceFile.from_path(SAMPLE_FARMER)
        with st.spinner("Loading sample files and running matching…"):
            cfg = st.session_state["config"]
            st.session_state["analysis"] = analyze(st.session_state["catalogue_src"],
                                                   st.session_state["farmer_src"], cfg)
            st.session_state["analysis_config"] = cfg.to_dict()
    st.session_state["demo_done"] = True


demo_bootstrap()
page = sidebar()
PAGES[page]()
