"""Reports & Downloads: verified workbook, individual reports and processing summary."""
from __future__ import annotations

import io
import json
import zipfile

import streamlit as st

from config import BASE_DIR, OUTPUT_FILENAME
from core.report_generator import REPORT_CATALOG as REPORTS, dataframe_to_xlsx
from dashboard.state import get_analysis, get_outcome
from dashboard.theme import empty_state, esc, hero, section



def _rel(path) -> str:
    try:
        return str(path.relative_to(BASE_DIR))
    except (ValueError, AttributeError):
        return str(path)


def render() -> None:
    hero("Reports & Downloads", "The workbook is re-opened and verified cell-by-cell before it can be downloaded.",
         ["Step 10 · Generate", "Step 11 · Summary"])
    a, o = get_analysis(), get_outcome()
    if a is None:
        empty_state("No batch yet", "Upload files and run matching.")
        return
    if o is None:
        empty_state("Output not generated yet", "Review the changes in Update Preview and click Apply.")
        return

    section("Output verification", "a release gate — failed checks block the download")
    checks_html = "".join(
        f"<div class='check'><span class='{'ok' if c.passed else 'bad'}'>{'✓' if c.passed else '✕'}</span>"
        f"<div><b>{esc(c.name)}</b><div class='muted'>{esc(c.detail)}</div></div></div>" for c in o.checks)
    st.markdown(f"<div class='card'>{checks_html}</div>", unsafe_allow_html=True)

    if not o.verified:
        st.error("Verification failed — the workbook is withheld. Check output/sync.log for details.")
        return

    section("Primary deliverable")
    c1, c2 = st.columns([1.3, 1])
    with c1:
        st.markdown(
            f"<div class='card'><h4>📗 {OUTPUT_FILENAME}</h4><div class='muted'>Updated Products · Matched Products · "
            f"Unmatched Products · Manual Review · Processing Summary · Validation Errors · Matching Analysis · "
            f"Not In Farmer Extract · Change Log<br>Saved to <code>{esc(_rel(o.output_path))}</code></div></div>",
            unsafe_allow_html=True)
    with c2:
        st.download_button("⬇  Download Updated Product Catalogue", o.workbook, file_name=OUTPUT_FILENAME,
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           type="primary", width="stretch")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(OUTPUT_FILENAME, o.workbook)
            for key, title, desc in REPORTS:
                df = o.reports.get(key)
                if df is not None:
                    zf.writestr(f"reports/{title.replace(' / ', '_').replace(' ', '_')}.xlsx",
                                dataframe_to_xlsx(df, title[:31], desc))
            zf.writestr("reports/processing_summary.json", json.dumps(o.summary, indent=2, default=str))
        st.download_button("⬇  Download everything (.zip)", buf.getvalue(),
                           file_name=f"sync_{a.batch_id}.zip", mime="application/zip", width="stretch")

    section("Individual reports")
    cols = st.columns(3, gap="medium")
    for n, (key, title, desc) in enumerate(REPORTS):
        df = o.reports.get(key)
        rows = 0 if df is None else len(df)
        with cols[n % 3]:
            st.markdown(f"<div class='card' style='min-height:118px'><h4>{esc(title)}</h4>"
                        f"<div class='muted'>{esc(desc)}</div><span class='pill' style='margin-top:.4rem'>"
                        f"{rows:,} rows</span></div>", unsafe_allow_html=True)
            d1, d2 = st.columns(2)
            d1.download_button("XLSX", dataframe_to_xlsx(df, title[:31], desc) if df is not None else b"",
                               file_name=f"{key}.xlsx", key=f"x_{key}", width="stretch", disabled=df is None)
            d2.download_button("CSV", (df.to_csv(index=False).encode("utf-8-sig") if df is not None else b""),
                               file_name=f"{key}.csv", key=f"c_{key}", width="stretch", disabled=df is None)
            st.write("")

    section("Processing summary")
    st.dataframe(o.reports["summary"].astype(str), hide_index=True, width="stretch", height=640)
    with st.expander("Preview a report"):
        pick = st.selectbox("Report", [t for _, t, _ in REPORTS])
        key = next(k for k, t, _ in REPORTS if t == pick)
        st.dataframe(o.reports[key], hide_index=True, width="stretch")
