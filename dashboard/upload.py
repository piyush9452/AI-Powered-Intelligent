"""Upload & Validate: file intake, structure checks, previews and analysis trigger."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from config import BASE_DIR, CATALOGUE_COLUMNS, FARMER_COLUMNS
from core.data_validator import SEV_ERROR, SEV_WARNING, validate_catalogue, validate_farmer
from core.excel_reader import ExcelReadError, LoadedTable, SourceFile, load_catalogue, load_farmer_extract
from core.pipeline import PipelineError, analyze
from dashboard.state import reset_analysis
from dashboard.theme import empty_state, esc, hero, kpi_cards, section

SAMPLE_DIR = BASE_DIR / "data" / "input"
SAMPLE_CATALOGUE = SAMPLE_DIR / "Product Details XL.xls"
SAMPLE_FARMER = SAMPLE_DIR / "Farmer Extract XL.xls"


@st.cache_data(show_spinner=False)
def _load(kind: str, name: str, data: bytes) -> tuple[LoadedTable | None, str | None]:
    try:
        src = SourceFile(name, data)
        return (load_catalogue(src) if kind == "catalogue" else load_farmer_extract(src)), None
    except ExcelReadError as exc:
        return None, str(exc)


def _structure_card(table: LoadedTable, schema: dict, label: str) -> None:
    rows = []
    for canon in schema:
        mapped = table.column_map.get(canon)
        rows.append({"Expected Field": canon, "Detected Column": mapped or "—",
                     "Status": "✓ mapped" if mapped else
                     ("✕ missing (required)" if canon in table.missing_required else "– optional, not found")})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", height=min(38 * (len(rows) + 1), 420))
    if table.unmapped_columns:
        st.caption("Extra columns kept as-is: " + ", ".join(table.unmapped_columns))


def _file_panel(kind: str, title: str, schema: dict) -> LoadedTable | None:
    key = f"{kind}_src"
    up = st.file_uploader(title, type=["xlsx", "xls", "csv"], key=f"upl_{kind}",
                          help="Format is detected from file content, so mis-named .xls files work.")
    if up is not None:
        src = SourceFile.from_upload(up)
        prev = st.session_state.get(key)
        if prev is None or prev.sha256 != src.sha256:
            st.session_state[key] = src
            reset_analysis()
    src: SourceFile | None = st.session_state.get(key)
    if src is None:
        return None
    table, err = _load(kind, src.name, src.data)
    if err:
        st.error(f"**{src.name}** — {err}")
        return None
    ok = not table.missing_required
    st.markdown(
        f'<div class="card"><h4>{"✅" if ok else "⛔"} {esc(src.name)}</h4>'
        f'<div class="muted">Detected <b>{table.file_format.upper()}</b> · sheet <b>{esc(table.sheet_name)}</b> · '
        f'header row {table.header_row + 1} · <b>{len(table.df):,}</b> rows × <b>{table.df.shape[1]}</b> columns · '
        f'{src.size_kb} KB</div>'
        f'<div style="margin-top:.45rem"><span class="pill">SHA-256 {src.sha256[:12]}…</span>'
        f'<span class="pill">{len(table.column_map)}/{len(schema)} fields mapped</span>'
        + (f'<span class="pill">⚠ already contains batch {", ".join(table.applied_batches)}</span>'
           if table.applied_batches else "") + '</div></div>',
        unsafe_allow_html=True)
    if Path(src.name).suffix.lower() == ".xls" and table.file_format == "xlsx":
        st.info("File is named **.xls** but its content is **XLSX** — handled automatically.", icon="ℹ️")
    if table.missing_required:
        st.error("Missing required columns: " + ", ".join(table.missing_required))
    return table


def render() -> None:
    hero("Upload & Validate", "Bring in the Product Catalogue and the Farmer Extract. Files are read in memory — "
         "originals are never modified.", ["Step 1 · Upload", "Step 2 · Validate", "Step 3 · Preprocess"])

    c1, c2 = st.columns([1, 1], gap="large")
    with c1:
        section("Product Catalogue", "Product Details workbook")
        cat = _file_panel("catalogue", "Upload Product Excel", CATALOGUE_COLUMNS)
    with c2:
        section("Farmer Extract", "Deliveries, Sale Price & MRP")
        far = _file_panel("farmer", "Upload Farmer Extract Excel", FARMER_COLUMNS)

    if SAMPLE_CATALOGUE.exists() and SAMPLE_FARMER.exists() and (cat is None or far is None):
        if st.button("📂  Load the assignment sample files", width="content"):
            st.session_state["catalogue_src"] = SourceFile.from_path(SAMPLE_CATALOGUE)
            st.session_state["farmer_src"] = SourceFile.from_path(SAMPLE_FARMER)
            reset_analysis()
            st.rerun()

    if cat is None and far is None:
        empty_state("No files yet", "Upload both workbooks, or load the sample files to explore the workflow.")
        return

    section("Structure & data quality", "column mapping, previews and record-level checks")
    tabs = st.tabs(["Catalogue · columns", "Catalogue · preview", "Extract · columns", "Extract · preview",
                    "Data issues"])
    with tabs[0]:
        if cat:
            _structure_card(cat, CATALOGUE_COLUMNS, "catalogue")
        else:
            st.caption("Upload the catalogue.")
    with tabs[1]:
        if cat:
            st.dataframe(cat.df.head(200).astype(str).replace({'nan': '', 'None': ''}), width="stretch", height=380)
            st.caption(f"Showing first {min(200, len(cat.df))} of {len(cat.df):,} rows.")
    with tabs[2]:
        if far:
            _structure_card(far, FARMER_COLUMNS, "farmer")
        else:
            st.caption("Upload the farmer extract.")
    with tabs[3]:
        if far:
            st.dataframe(far.df.astype(str).replace({'nan': '', 'None': ''}), width="stretch", height=380)
    with tabs[4]:
        issues = (validate_catalogue(cat) if cat else []) + (validate_farmer(far) if far else [])
        if issues:
            df = pd.DataFrame([i.to_dict() for i in issues])
            kpi_cards([
                {"label": "Errors", "value": int((df.Severity == SEV_ERROR).sum()), "accent": "#DC3C3D", "icon": "✕"},
                {"label": "Warnings", "value": int((df.Severity == SEV_WARNING).sum()), "accent": "#FBB315", "icon": "!"},
                {"label": "Info", "value": int((df.Severity == "Info").sum()), "accent": "#94A3B8", "icon": "i"},
            ])
            st.write("")
            st.dataframe(df[["Severity", "Category", "Source", "Excel Row", "Original Product Name", "Reason",
                             "Recommended Action"]], hide_index=True, width="stretch", height=360)
        else:
            st.success("No data-quality issues found.")

    st.write("")
    ready = cat is not None and far is not None and not cat.missing_required and not far.missing_required
    cfg = st.session_state["config"]
    col_a, col_b = st.columns([1, 3])
    with col_a:
        run = st.button("⚡  Run intelligent matching", type="primary", disabled=not ready, width="stretch")
    with col_b:
        st.caption(f"Semantic layer: **{'on · ' + cfg.semantic_backend if cfg.use_semantic else 'off'}** · "
                   f"thresholds {cfg.auto_match_threshold:g}/{cfg.strong_match_threshold:g}/"
                   f"{cfg.review_threshold:g} · adjust in the sidebar.")
    if run:
        with st.status("Running the matching pipeline…", expanded=True) as status:
            st.write("Validating structure and records…")
            st.write("Normalising names, extracting pack sizes, building alias index…")
            st.write("Scoring exact · normalised · fuzzy · semantic layers…")
            try:
                analysis = analyze(st.session_state["catalogue_src"], st.session_state["farmer_src"], cfg)
            except (PipelineError, ExcelReadError) as exc:
                status.update(label="Pipeline stopped", state="error")
                st.error(str(exc))
                return
            st.write("Contextual validation and conflict detection complete.")
            st.session_state["analysis"] = analysis
            st.session_state["analysis_config"] = cfg.to_dict()
            st.session_state["outcome"] = None
            status.update(label=f"Matching complete — batch {analysis.batch_id}", state="complete", expanded=False)
        st.toast("Matching complete. Open Matching Analysis →", icon="✅")
