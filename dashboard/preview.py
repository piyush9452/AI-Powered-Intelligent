"""Inventory Update Preview: exact before/after values, then commit."""
from __future__ import annotations

import streamlit as st

from core.matching_engine import REVIEW
from core.pipeline import PipelineError, finalize, preview
from dashboard.state import get_analysis, get_outcome
from dashboard.theme import BRAND, STATUS, empty_state, hero, kpi_cards, section


def render() -> None:
    hero("Inventory Update Preview", "Review every proposed change before anything is written. "
         "Sale Price and MRP are replaced; stock is incremented — never overwritten.",
         ["Step 8 · Preview", "Step 9 · Update", "Step 10 · Generate"])
    a = get_analysis()
    if a is None:
        empty_state("No proposed changes yet", "Run matching first.")
        return

    plan = preview(a)
    df = plan.to_frame()
    pending = sum(r.status == REVIEW for r in a.results)
    price_changes = sum(ch.price_action == "update" for ch in plan.changes)
    mrp_changes = sum(ch.mrp_action == "update" for ch in plan.changes)
    units_added = sum(ch.stock_increment or 0 for ch in plan.changes if ch.stock_action == "update")
    kpi_cards([
        {"label": "Rows to update", "value": sum(ch.has_change for ch in plan.changes), "accent": BRAND, "icon": "↻"},
        {"label": "Price changes", "value": price_changes, "accent": "#0F3D2A", "icon": "₹"},
        {"label": "MRP changes", "value": mrp_changes, "accent": "#0F3D2A", "icon": "🏷"},
        {"label": "Stock units added", "value": f"{units_added:g}", "accent": STATUS["Auto-Matched"], "icon": "＋"},
        {"label": "Not applied (review)", "value": pending, "accent": STATUS[REVIEW], "icon": "!"},
    ])

    if pending:
        st.warning(f"{pending} ambiguous product(s) are still awaiting review and will **not** be applied. "
                   "Resolve them in the Manual Review Center or proceed without them.", icon="⚠️")

    section("Proposed changes", f"batch {plan.batch_id}")
    if df.empty:
        st.info("No matched products — nothing will be updated.")
    else:
        view = df[["Farmer Product", "Catalogue Product", "Variant", "Match Status", "Confidence",
                   "Existing Sale Price", "Updated Sale Price", "Existing MRP", "Updated MRP",
                   "Existing Stock", "Delivered Qty", "Stock Added", "Final Stock", "Warnings"]].copy()
        view["Δ Price"] = view["Updated Sale Price"] - view["Existing Sale Price"]
        money = st.column_config.NumberColumn(format="₹ %.2f")
        st.dataframe(
            view, hide_index=True, width="stretch",
            column_config={
                "Confidence": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f%%"),
                "Existing Sale Price": money, "Updated Sale Price": money, "Existing MRP": money,
                "Updated MRP": money, "Δ Price": st.column_config.NumberColumn(format="%+.2f"),
                "Existing Stock": st.column_config.NumberColumn(format="%g"),
                "Final Stock": st.column_config.NumberColumn(format="%g"),
                "Warnings": st.column_config.TextColumn(width="large"),
            })
        with st.expander("Field-level actions (why a value is or isn't changing)"):
            st.dataframe(df[["Farmer Product", "Catalogue Row", "product_id", "Price Action", "MRP Action",
                             "Stock Action"]], hide_index=True, width="stretch")

    if plan.issues:
        section("Update-time warnings")
        for i in plan.issues:
            st.markdown(f"- **{i.product_name}** — {i.reason}  \n  <span class='muted'>→ {i.recommended_action}</span>",
                        unsafe_allow_html=True)

    section("Commit")
    rp = a.reprocessing
    if rp.status == "blocked":
        st.error(f"Duplicate-processing safeguard: {rp.message}", icon="🛑")
        if not a.config.allow_reprocessing:
            st.caption("Enable *Allow re-processing* under Advanced settings in the sidebar only if you are certain.")
    elif rp.status == "regenerate":
        st.info(rp.message, icon="ℹ️")

    confirm = st.checkbox("I have reviewed the changes above and want to generate the updated catalogue.")
    disabled = not confirm or (rp.blocked and not a.config.allow_reprocessing)
    if st.button("🚀  Apply updates & generate reports", type="primary", disabled=disabled):
        with st.spinner("Applying updates, writing workbook and verifying every cell…"):
            try:
                outcome = finalize(a)
            except PipelineError as exc:
                st.error(str(exc))
                return
        st.session_state["outcome"] = outcome
        if outcome.verified:
            st.success(f"Done — {len(outcome.change_log)} cells updated and verified. "
                       f"Saved to `{outcome.output_path}`. Open **Reports & Downloads**.", icon="✅")
            st.balloons()
        else:
            st.error("The generated workbook failed verification and was not released. See Reports for details.")
    elif get_outcome() is not None:
        st.success("Output already generated for the current decisions — see Reports & Downloads.", icon="✅")
