"""Session-state helpers shared by all dashboard pages."""
from __future__ import annotations

import streamlit as st

from config import MatchingConfig
from core.pipeline import Analysis, Outcome

KEYS = {
    "catalogue_src": None,
    "farmer_src": None,
    "analysis": None,
    "outcome": None,
    "config": None,
    "analysis_config": None,
}


def init_state() -> None:
    for k, v in KEYS.items():
        st.session_state.setdefault(k, v)
    if st.session_state["config"] is None:
        st.session_state["config"] = MatchingConfig()


def get_analysis() -> Analysis | None:
    return st.session_state.get("analysis")


def get_outcome() -> Outcome | None:
    return st.session_state.get("outcome")


def invalidate_outcome() -> None:
    """Any change to matches makes a previously generated output stale."""
    st.session_state["outcome"] = None


def reset_analysis() -> None:
    st.session_state["analysis"] = None
    st.session_state["outcome"] = None


def config_changed() -> bool:
    a = st.session_state.get("analysis_config")
    return a is not None and a != st.session_state["config"].to_dict()


def current_step() -> int:
    """1 upload · 2 analysed · 3 reviewed · 4 generated"""
    a, o = get_analysis(), get_outcome()
    if o is not None:
        return 4
    if a is not None:
        from core.matching_engine import REVIEW
        return 3 if not any(r.status == REVIEW for r in a.results) else 2
    return 1 if (st.session_state.get("catalogue_src") and st.session_state.get("farmer_src")) else 0
