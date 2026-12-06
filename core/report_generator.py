"""
Report building, professional Excel output and post-write verification.

The "Updated Products" sheet is produced by editing *the original worksheet in
place* (for XLSX sources): only the price / mrp_price / stock cells of matched rows
are touched, so every other value, its cell type, column order, row order and the
original formatting are preserved byte-for-byte in meaning.
"""
from __future__ import annotations

import io
import logging
import re
import warnings
from dataclasses import dataclass
from datetime import datetime

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.formatting.rule import CellIsRule, DataBarRule, FormulaRule
from openpyxl.packaging.custom import StringProperty
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from config import MatchingConfig
from core.data_validator import (
    CAT_AMBIGUOUS,
    CAT_DUPLICATE,
    CAT_NOT_IN_EXTRACT,
    CAT_PRICE,
    CAT_QUANTITY,
    CAT_UNIT,
    CAT_UNMATCHED,
    CAT_VALIDATION,
    SEV_ERROR,
    SEV_INFO,
    SEV_WARNING,
    SRC_CATALOGUE,
    SRC_FARMER,
    Issue,
    catalogue_display_name,
)
from core.excel_reader import LoadedTable
from core.inventory_updater import UpdatePlan
from core.matching_engine import AUTO, MANUAL, REJECTED, REVIEW, SKIPPED, UNMATCHED, MatchResult

logger = logging.getLogger(__name__)

# Palette (matches the dashboard)
GREEN_DARK = "0F5132"
GREEN = "16A34A"
GREEN_LIGHT = "DCFCE7"
AMBER_LIGHT = "FEF3C7"
RED_LIGHT = "FEE2E2"
TEAL_LIGHT = "CCFBF1"
GREY_LIGHT = "F1F5F9"
HEADER_FONT = Font(bold=True, color="FFFFFF", name="Calibri", size=11)
HEADER_FILL = PatternFill("solid", fgColor=GREEN_DARK)
UPDATED_FILL = PatternFill("solid", fgColor=GREEN_LIGHT)
THIN = Side(style="thin", color="D1D5DB")

REQUIRED_SHEETS = ["Updated Products", "Matched Products", "Unmatched Products", "Manual Review",
                   "Processing Summary", "Validation Errors"]
EXTRA_SHEETS = ["Matching Analysis", "Not In Farmer Extract", "Change Log"]

# Individually downloadable reports: (key in build_reports output, title, description)
REPORT_CATALOG = [
    ("matched", "Matched Products Report", "Every extract line matched to a catalogue row, with method & evidence."),
    ("updated", "Updated Products Report", "Rows whose price, MRP or stock changed — before and after."),
    ("unmatched", "Unmatched Products Report", "Extract products with no reliable catalogue match."),
    ("not_in_extract", "Catalogue Products Missing From Extract", "Catalogue rows with no delivery in this batch."),
    ("review", "Ambiguous Matches Report", "Items requiring a decision, with all suggestions."),
    ("duplicates", "Duplicate Products Report", "Duplicate IDs, item codes and names in either file."),
    ("invalid_prices", "Missing / Invalid Prices", "Blank, non-numeric, non-positive or above-MRP prices."),
    ("invalid_quantities", "Missing / Invalid Quantities", "Delivered quantity and stock problems."),
    ("invalid_units", "Invalid Units / Inconsistent Variants", "Unit, pack-size and variant problems."),
    ("validation_errors", "Error & Validation Report", "All exceptions in one place."),
    ("change_log", "Change Log", "Cell-level audit trail."),
    ("summary", "Processing Summary", "Batch metadata, counts, thresholds and verification."),
]

STATUS_COLORS = {AUTO: GREEN_LIGHT, MANUAL: TEAL_LIGHT, REVIEW: AMBER_LIGHT, SKIPPED: AMBER_LIGHT,
                 UNMATCHED: RED_LIGHT, REJECTED: GREY_LIGHT}


# --------------------------------------------------------------------------- #
# Report data frames                                                          #
# --------------------------------------------------------------------------- #
def match_issues(results: list[MatchResult]) -> list[Issue]:
    """Exceptions arising from matching (unmatched, ambiguous, rejected, variant problems)."""
    issues = []
    for r in results:
        best = r.best
        suggestion = f"{best.display_name} [{best.variant_label}]" if best else ""
        conf = best.confidence if best else None
        reason = "; ".join(r.reasons)
        if r.status == UNMATCHED:
            issues.append(Issue(CAT_UNMATCHED, r.review_code or "NO_MATCH", SEV_ERROR, SRC_FARMER, r.excel_row,
                                r.farmer_name, reason, r.recommended_action, suggestion, conf))
        elif r.status in (REVIEW, SKIPPED):
            cat = CAT_UNIT if r.review_code == "VARIANT_MISMATCH" else CAT_AMBIGUOUS
            issues.append(Issue(cat, r.review_code or "NEEDS_REVIEW", SEV_WARNING, SRC_FARMER, r.excel_row,
                                r.farmer_name, reason + ("" if r.status == REVIEW else " (review skipped)"),
                                r.recommended_action, suggestion, conf))
            if cat == CAT_UNIT:   # variant problems are also ambiguous matches
                issues.append(Issue(CAT_AMBIGUOUS, r.review_code, SEV_WARNING, SRC_FARMER, r.excel_row,
                                    r.farmer_name, reason, r.recommended_action, suggestion, conf))
        elif r.status == REJECTED:
            issues.append(Issue(CAT_UNMATCHED, "REJECTED_BY_REVIEWER", SEV_WARNING, SRC_FARMER, r.excel_row,
                                r.farmer_name, f"Suggested match rejected by {r.decided_by}.",
                                "Add the product to the catalogue or map it manually.", suggestion, conf))
    return issues


def _candidates_text(r: MatchResult, n: int = 3) -> str:
    return " || ".join(f"{c.display_name} [{c.variant_label}] {c.confidence:.0f}%" for c in r.candidates[:n])


def build_reports(catalogue: LoadedTable, farmer: LoadedTable, results: list[MatchResult], plan: UpdatePlan,
                  validation_issues: list[Issue], change_log: list[dict], review_log: list[dict],
                  summary: dict) -> dict[str, pd.DataFrame]:
    analysis_rows, matched_rows, review_rows, unmatched_rows = [], [], [], []
    for r in results:
        a = r.assigned or r.best
        base = {
            "Extract Row": r.excel_row,
            "Farmer Product Name": r.farmer_name,
            "Farmer Category": r.farmer_category,
            "Pack Size": r.farmer_size,
            "Matched Catalogue Product": (a.display_name if a and r.status in (AUTO, MANUAL) else ""),
            "Best Suggestion": (f"{a.display_name} [{a.variant_label}]" if a else ""),
            "Catalogue Category": a.category if a else "",
            "Matching Score": r.confidence,
            "Matching Method": r.method,
            "Matching Status": r.status,
            "Review Code": r.review_code,
            "Reason": "; ".join(r.reasons),
            "Review Action": r.recommended_action,
        }
        analysis_rows.append(base)
        if r.status in (AUTO, MANUAL) and r.assigned:
            matched_rows.append({
                "Extract Row": r.excel_row, "Farmer Product Name": r.farmer_name,
                "Catalogue Row": catalogue.excel_row(r.assigned.cat_idx),
                "product_id": r.assigned.product_id,
                "Matched Catalogue Product": r.assigned.display_name, "Variant": r.assigned.variant_label,
                "Catalogue Category": r.assigned.category, "Matching Score": r.confidence,
                "Matching Method": r.method, "Matching Status": r.status, "Decided By": r.decided_by,
                "Category Check": r.assigned.category_check, "Pack Size Check": r.assigned.size_check,
                "Evidence": "; ".join(r.assigned.notes),
            })
        elif r.status in (REVIEW, SKIPPED):
            review_rows.append({
                "Extract Row": r.excel_row, "Original Product Name": r.farmer_name,
                "Suggested Matching Product": f"{r.best.display_name} [{r.best.variant_label}]" if r.best else "",
                "Confidence Score": r.best.confidence if r.best else None,
                "Other Candidates": _candidates_text(r, 4),
                "Review Code": r.review_code, "Status": r.status,
                "Reason": "; ".join(r.reasons), "Recommended Action": r.recommended_action,
            })
        elif r.status in (UNMATCHED, REJECTED):
            unmatched_rows.append({
                "Extract Row": r.excel_row, "Original Product Name": r.farmer_name,
                "Farmer Category": r.farmer_category, "Pack Size": r.farmer_size,
                "Suggested Matching Product": f"{r.best.display_name} [{r.best.variant_label}]" if r.best else "",
                "Confidence Score": r.best.confidence if r.best else None, "Status": r.status,
                "Reason": "; ".join(r.reasons), "Recommended Action": r.recommended_action,
            })

    # Catalogue rows that received nothing from this extract
    touched = {r.assigned_idx for r in results if r.status in (AUTO, MANUAL)}
    cc, cdf = catalogue.col, catalogue.df
    missing_rows = []
    for i in cdf.index:
        if i in touched:
            continue
        missing_rows.append({
            "Catalogue Row": catalogue.excel_row(i),
            "product_id": cdf.at[i, cc("product_id")] if cc("product_id") else "",
            "Original Product Name": catalogue_display_name(catalogue, i),
            "Variant": f"{cdf.at[i, cc('quantity')] if cc('quantity') else ''} {cdf.at[i, cc('unit')] if cc('unit') else ''}".strip(),
            "Category": cdf.at[i, cc("Category")] if cc("Category") else "",
            "Current Stock": cdf.at[i, cc("stock")],
            "Suggested Matching Product": "", "Confidence Score": None,
            "Reason": "No line for this product in the Farmer Extract.",
            "Recommended Action": "None — price, MRP and stock left unchanged.",
        })

    all_issues = validation_issues + plan.issues + match_issues(results)
    issues_df = pd.DataFrame([i.to_dict() for i in all_issues]) if all_issues else pd.DataFrame(
        columns=list(Issue("", "", "", "", None, "", "", "").to_dict().keys()))
    sev_order = {SEV_ERROR: 0, SEV_WARNING: 1, SEV_INFO: 2}
    if not issues_df.empty:
        issues_df = issues_df.sort_values(by=["Severity", "Category", "Excel Row"],
                                          key=lambda s: s.map(sev_order) if s.name == "Severity" else s,
                                          na_position="last").reset_index(drop=True)

    def by_cat(cat: str) -> pd.DataFrame:
        return issues_df[issues_df["Category"] == cat].reset_index(drop=True) if not issues_df.empty else issues_df

    plan_df = plan.to_frame()
    updated_df = plan_df[plan_df.apply(lambda r: "update" in (r["Price Action"], r["MRP Action"], r["Stock Action"]),
                                       axis=1)] if not plan_df.empty else plan_df

    return {
        "summary": pd.DataFrame([{"Metric": k, "Value": v} for k, v in summary.items()]),
        "analysis": pd.DataFrame(analysis_rows),
        "matched": pd.DataFrame(matched_rows),
        "plan": plan_df,
        "updated": updated_df.reset_index(drop=True),
        "unmatched": pd.DataFrame(unmatched_rows),
        "review": pd.DataFrame(review_rows),
        "not_in_extract": pd.DataFrame(missing_rows),
        "ambiguous": by_cat(CAT_AMBIGUOUS),
        "duplicates": by_cat(CAT_DUPLICATE),
        "invalid_prices": by_cat(CAT_PRICE),
        "invalid_quantities": by_cat(CAT_QUANTITY),
        "invalid_units": by_cat(CAT_UNIT),
        "validation_errors": issues_df,
        "change_log": pd.DataFrame(change_log),
        "review_log": pd.DataFrame(review_log),
    }


# --------------------------------------------------------------------------- #
# Excel styling helpers                                                       #
# --------------------------------------------------------------------------- #
def _style_header(ws: Worksheet, header_row: int, ncols: int) -> None:
    for col in range(1, ncols + 1):
        cell = ws.cell(row=header_row, column=col)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = Border(bottom=THIN)
    ws.row_dimensions[header_row].height = 30


def _autosize(ws: Worksheet, header_row: int = 1, max_width: int = 60, sample: int = 400) -> None:
    for col_cells in ws.iter_cols(min_row=header_row, max_row=min(ws.max_row, header_row + sample)):
        letter = get_column_letter(col_cells[0].column)
        longest = max((len(str(c.value)) for c in col_cells if c.value is not None), default=8)
        ws.column_dimensions[letter].width = max(10, min(max_width, longest + 3))


def _finish_table(ws: Worksheet, header_row: int = 1) -> None:
    ncols, nrows = ws.max_column, ws.max_row
    _style_header(ws, header_row, ncols)
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    if nrows > header_row:
        ws.auto_filter.ref = f"A{header_row}:{get_column_letter(ncols)}{nrows}"
    _autosize(ws, header_row)


def _col_index(ws: Worksheet, header_row: int, name: str) -> int | None:
    for cell in ws[header_row]:
        if cell.value is not None and str(cell.value).strip() == name:
            return cell.column
    return None


def _number_formats(ws: Worksheet, header_row: int, money: list[str], qty: list[str], pct: list[str]) -> None:
    for names, fmt in ((money, "#,##0.00"), (qty, "#,##0.##"), (pct, '0.0"%"')):
        for name in names:
            idx = _col_index(ws, header_row, name)
            if idx is None:
                continue
            for row in ws.iter_rows(min_row=header_row + 1, min_col=idx, max_col=idx):
                for cell in row:
                    if isinstance(cell.value, (int, float)):
                        cell.number_format = fmt


def _status_formatting(ws: Worksheet, header_row: int, column_name: str) -> None:
    idx = _col_index(ws, header_row, column_name)
    if idx is None or ws.max_row <= header_row:
        return
    letter = get_column_letter(idx)
    rng = f"{letter}{header_row + 1}:{letter}{ws.max_row}"
    for status, color in {**STATUS_COLORS, "Error": RED_LIGHT, "Warning": AMBER_LIGHT, "Info": GREY_LIGHT}.items():
        ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=[f'"{status}"'],
                                                      fill=PatternFill("solid", fgColor=color)))


def _confidence_formatting(ws: Worksheet, header_row: int, column_name: str) -> None:
    idx = _col_index(ws, header_row, column_name)
    if idx is None or ws.max_row <= header_row:
        return
    letter = get_column_letter(idx)
    rng = f"{letter}{header_row + 1}:{letter}{ws.max_row}"
    ws.conditional_formatting.add(rng, DataBarRule(start_type="num", start_value=0, end_type="num",
                                                   end_value=100, color="22C55E"))


def _write_df(wb: Workbook, title: str, df: pd.DataFrame, note: str | None = None) -> Worksheet:
    ws = wb.create_sheet(title=re.sub(r"[\\/?*\[\]:]", "-", title)[:31])
    start = 1
    if note:
        ws.cell(row=1, column=1, value=note).font = Font(italic=True, color="475569")
        start = 3
    if df is None or df.empty:
        ws.cell(row=start, column=1, value="(no records)")
        ws.cell(row=start, column=1).font = Font(italic=True, color="64748B")
        return ws
    for j, col in enumerate(df.columns, start=1):
        ws.cell(row=start, column=j, value=str(col))
    for i, row in enumerate(df.itertuples(index=False), start=start + 1):
        for j, val in enumerate(row, start=1):
            if val is None or (isinstance(val, float) and pd.isna(val)):
                continue
            if hasattr(val, "item"):   # numpy scalar -> python
                val = val.item()
            ws.cell(row=i, column=j, value=val)
    _finish_table(ws, start)
    _number_formats(ws, start,
                    money=["Existing Sale Price", "Updated Sale Price", "Existing MRP", "Updated MRP"],
                    qty=["Existing Stock", "Delivered Qty", "Stock Added", "Final Stock", "Current Stock"],
                    pct=["Matching Score", "Confidence Score", "Confidence"])
    for status_col in ("Matching Status", "Status", "Match Status", "Severity"):
        _status_formatting(ws, start, status_col)
    for conf_col in ("Matching Score", "Confidence Score", "Confidence"):
        _confidence_formatting(ws, start, conf_col)
    return ws


# --------------------------------------------------------------------------- #
# Workbook                                                                    #
# --------------------------------------------------------------------------- #
def _set_custom_prop(wb: Workbook, name: str, value: str) -> None:
    props = wb.custom_doc_props
    for p in list(props.props):
        if p.name == name:
            props.props.remove(p)
    props.append(StringProperty(name=name, value=value))


def _updated_products_sheet(catalogue: LoadedTable, updated_df: pd.DataFrame, plan: UpdatePlan) -> tuple[Workbook, Worksheet]:
    """Open the original workbook and edit only the changed cells; fall back to a fresh sheet."""
    header_row_xl = catalogue.header_row + 1
    if catalogue.file_format == "xlsx":
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wb = load_workbook(io.BytesIO(catalogue.source.data))
        ws = wb[catalogue.sheet_name]
        for other in [s for s in wb.sheetnames if s != catalogue.sheet_name]:
            del wb[other]
        ws.title = "Updated Products"
    else:   # legacy XLS / CSV: rebuild the sheet from the data frame, same columns & order
        wb = Workbook()
        ws = wb.active
        ws.title = "Updated Products"
        header_row_xl = 1
        for j, col in enumerate(catalogue.df.columns, start=1):
            ws.cell(row=1, column=j, value=col)
        for i, row in enumerate(catalogue.df.itertuples(index=False), start=2):
            for j, val in enumerate(row, start=1):
                if not (val is None or (isinstance(val, float) and pd.isna(val))):
                    ws.cell(row=i, column=j, value=val)

    cc = catalogue.col
    col_pos = {f: _col_index(ws, header_row_xl, cc(f)) for f in ("price", "mrp_price", "stock")}
    for ch in plan.changes:
        excel_row = catalogue.excel_row(ch.cat_idx) if catalogue.file_format == "xlsx" else ch.cat_idx + 2
        for f, action, old in (("price", ch.price_action, ch.old_price), ("mrp_price", ch.mrp_action, ch.old_mrp),
                               ("stock", ch.stock_action, ch.old_stock)):
            if action != "update" or col_pos[f] is None:
                continue
            new_val = updated_df.at[ch.cat_idx, cc(f)]
            if hasattr(new_val, "item"):
                new_val = new_val.item()
            cell = ws.cell(row=excel_row, column=col_pos[f])
            cell.value = new_val
            cell.fill = UPDATED_FILL
            cell.font = Font(bold=True, color=GREEN_DARK)
            cell.comment = Comment(f"Updated by batch {plan.batch_id}\n{old:g} → {new_val:g}\n"
                                   f"Source: '{ch.farmer_name}' (extract row {ch.extract_row})", "SyncIQ",
                                   width=260, height=90)

    _style_header(ws, header_row_xl, ws.max_column)
    ws.freeze_panes = ws.cell(row=header_row_xl + 1, column=1)
    ws.auto_filter.ref = f"A{header_row_xl}:{get_column_letter(ws.max_column)}{ws.max_row}"
    for f, fmt in (("price", "#,##0.00"), ("mrp_price", "#,##0.00"), ("stock", "#,##0.##")):
        if col_pos[f]:
            for row in ws.iter_rows(min_row=header_row_xl + 1, min_col=col_pos[f], max_col=col_pos[f]):
                for cell in row:
                    if isinstance(cell.value, (int, float)):
                        cell.number_format = fmt
    _autosize(ws, header_row_xl)
    return wb, ws


def write_output_workbook(catalogue: LoadedTable, updated_df: pd.DataFrame, plan: UpdatePlan,
                          reports: dict[str, pd.DataFrame], summary: dict) -> bytes:
    wb, _ = _updated_products_sheet(catalogue, updated_df, plan)

    _write_df(wb, "Matched Products", reports["matched"],
              "Farmer Extract products matched to a catalogue row (automatically or by a reviewer).")
    unmatched = reports["unmatched"]
    _write_df(wb, "Unmatched Products", unmatched,
              "Farmer Extract products with no reliable catalogue match. Nothing was updated for these.")
    _write_df(wb, "Manual Review", reports["review"],
              "Ambiguous matches awaiting a decision. These rows were NOT applied.")
    if not reports["review_log"].empty:
        ws = wb["Manual Review"]
        start = ws.max_row + 3
        ws.cell(row=start, column=1, value="Manual decision log").font = Font(bold=True, size=12, color=GREEN_DARK)
        log = reports["review_log"]
        for j, col in enumerate(log.columns, start=1):
            ws.cell(row=start + 1, column=j, value=str(col))
        _style_header(ws, start + 1, len(log.columns))
        for i, row in enumerate(log.itertuples(index=False), start=start + 2):
            for j, val in enumerate(row, start=1):
                ws.cell(row=i, column=j, value=None if pd.isna(val) else val)

    ws = wb.create_sheet("Processing Summary")
    ws.cell(row=1, column=1, value="Product Catalogue Synchronization — Processing Summary").font = Font(
        bold=True, size=14, color=GREEN_DARK)
    ws.cell(row=2, column=1, value=f"Generated {datetime.now():%d %b %Y %H:%M}").font = Font(italic=True, color="64748B")
    ws.cell(row=4, column=1, value="Metric")
    ws.cell(row=4, column=2, value="Value")
    for i, (k, v) in enumerate(summary.items(), start=5):
        ws.cell(row=i, column=1, value=k).font = Font(bold=True)
        ws.cell(row=i, column=2, value=v if not isinstance(v, (list, dict)) else str(v))
    _style_header(ws, 4, 2)
    ws.column_dimensions["A"].width = 42
    ws.column_dimensions["B"].width = 90
    ws.freeze_panes = "A5"

    _write_df(wb, "Validation Errors", reports["validation_errors"],
              "Every exception found in either file or during matching / updating.")
    _write_df(wb, "Matching Analysis", reports["analysis"], "Matching outcome for every Farmer Extract line.")
    _write_df(wb, "Not In Farmer Extract", reports["not_in_extract"],
              "Catalogue products with no corresponding line in this Farmer Extract (left unchanged).")
    _write_df(wb, "Change Log", reports["change_log"], "Cell-level audit trail of every value changed.")

    applied = list(dict.fromkeys([*catalogue.applied_batches, plan.batch_id]))
    _set_custom_prop(wb, "SyncAppliedBatches", ",".join(applied))
    _set_custom_prop(wb, "SyncLastBatch", plan.batch_id)
    _set_custom_prop(wb, "SyncTimestamp", datetime.now().isoformat(timespec="seconds"))
    wb.properties.title = "Updated Product Catalogue"
    wb.properties.creator = "SyncIQ Product Sync System"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# Verification                                                                #
# --------------------------------------------------------------------------- #
@dataclass
class Check:
    name: str
    passed: bool
    detail: str


def _same(a: object, b: object) -> bool:
    a_na = a is None or (isinstance(a, float) and pd.isna(a))
    b_na = b is None or (isinstance(b, float) and pd.isna(b))
    if a_na or b_na:
        return a_na and b_na
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 1e-9
    return str(a) == str(b)


def verify_workbook(data: bytes, catalogue: LoadedTable, plan: UpdatePlan) -> list[Check]:
    """Re-open the generated workbook and prove it is correct before release."""
    checks: list[Check] = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = load_workbook(io.BytesIO(data), read_only=True)
        sheets = wb.sheetnames
        missing = [s for s in REQUIRED_SHEETS if s not in sheets]
        checks.append(Check("Required sheets present", not missing,
                            "all 6 present" if not missing else f"missing: {missing}"))
        props = {p.name: p.value for p in wb.custom_doc_props.props}
        checks.append(Check("Batch stamp written", plan.batch_id in str(props.get("SyncAppliedBatches", "")),
                            f"SyncAppliedBatches={props.get('SyncAppliedBatches')}"))
        wb.close()
        out = pd.read_excel(io.BytesIO(data), sheet_name="Updated Products", header=None, dtype=object,
                            engine="openpyxl")

    hdr = catalogue.header_row if catalogue.file_format == "xlsx" else 0
    out_headers = [str(h).strip() for h in out.iloc[hdr].tolist()]
    orig_cols = list(catalogue.df.columns)
    checks.append(Check("Column names & order preserved", out_headers[: len(orig_cols)] == orig_cols,
                        f"{len(orig_cols)} columns"))
    if catalogue.file_format == "xlsx":
        rows = [catalogue.excel_row(i) - 1 for i in catalogue.df.index]
    else:
        rows = [i + 1 for i in catalogue.df.index]
    body = out.iloc[rows].reset_index(drop=True)
    body.columns = out_headers[: body.shape[1]]
    checks.append(Check("Row count & order preserved", len(body) == len(catalogue.df),
                        f"{len(body)} of {len(catalogue.df)} rows"))

    cc = catalogue.col
    expected: dict[tuple[int, str], object] = {}
    for ch in plan.changes:
        if ch.price_action == "update":
            expected[(ch.cat_idx, cc("price"))] = ch.new_price
        if ch.mrp_action == "update":
            expected[(ch.cat_idx, cc("mrp_price"))] = ch.new_mrp
        if ch.stock_action == "update":
            expected[(ch.cat_idx, cc("stock"))] = ch.new_stock

    wrong_updates, unexpected_changes = [], []
    for i in catalogue.df.index:
        for col in orig_cols:
            got = body.at[i, col] if col in body.columns else None
            if (i, col) in expected:
                if not _same(got, expected[(i, col)]):
                    wrong_updates.append(f"row {catalogue.excel_row(i)} {col}: {got} != {expected[(i, col)]}")
            elif not _same(got, catalogue.df.at[i, col]):
                unexpected_changes.append(f"row {catalogue.excel_row(i)} {col}: {catalogue.df.at[i, col]!r} -> {got!r}")
    checks.append(Check("Updated values correct", not wrong_updates,
                        f"{len(expected)} cells verified" if not wrong_updates else "; ".join(wrong_updates[:5])))
    checks.append(Check("All other cells unchanged", not unexpected_changes,
                        f"{len(catalogue.df) * len(orig_cols) - len(expected):,} cells identical to source"
                        if not unexpected_changes else "; ".join(unexpected_changes[:5])))
    if cc("product_id"):
        ids_ok = all(_same(body.at[i, cc("product_id")], catalogue.df.at[i, cc("product_id")])
                     for i in catalogue.df.index)
        checks.append(Check("Product IDs preserved", ids_ok, "every product_id identical"))
    stock_ok = all(not (isinstance(body.at[i, cc("stock")], (int, float)) and body.at[i, cc("stock")] < 0)
                   for i in catalogue.df.index)
    checks.append(Check("No negative stock", stock_ok, "all stock values ≥ 0" if stock_ok else "negative stock found"))
    for c in checks:
        logger.info("VERIFY %-32s %s  %s", c.name, "PASS" if c.passed else "FAIL", c.detail)
    return checks


def dataframe_to_xlsx(df: pd.DataFrame, sheet: str = "Report", note: str | None = None) -> bytes:
    """Stand-alone formatted XLSX for an individual report download."""
    wb = Workbook()
    wb.remove(wb.active)
    _write_df(wb, sheet, df, note)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
