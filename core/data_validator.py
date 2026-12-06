"""
Structural and record-level validation for both input files.

Every problem becomes an :class:`Issue` — nothing is silently discarded. Issues
carry the fields required by the exception reports: original product name,
suggested match, confidence, reason and recommended action.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

import pandas as pd

from core.excel_reader import LoadedTable
from core.normalizer import basic_clean, canonical_unit

# Report categories (one downloadable report each)
CAT_UNMATCHED = "Unmatched Farmer Product"
CAT_NOT_IN_EXTRACT = "Catalogue Product Not In Extract"
CAT_AMBIGUOUS = "Ambiguous Match"
CAT_DUPLICATE = "Duplicate Product"
CAT_PRICE = "Missing / Invalid Price"
CAT_QUANTITY = "Missing / Invalid Quantity"
CAT_UNIT = "Invalid Unit / Inconsistent Variant"
CAT_VALIDATION = "Data Validation Error"

SEV_ERROR, SEV_WARNING, SEV_INFO = "Error", "Warning", "Info"
SRC_FARMER, SRC_CATALOGUE, SRC_SYSTEM = "Farmer Extract", "Product Catalogue", "System"


@dataclass
class Issue:
    category: str
    code: str
    severity: str
    source: str
    row: int | None
    product_name: str
    reason: str
    recommended_action: str
    suggested_match: str = ""
    confidence: float | None = None
    field: str = ""
    value: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        return {
            "Category": d["category"],
            "Code": d["code"],
            "Severity": d["severity"],
            "Source": d["source"],
            "Excel Row": d["row"],
            "Original Product Name": d["product_name"],
            "Suggested Match": d["suggested_match"],
            "Confidence": d["confidence"],
            "Field": d["field"],
            "Value": d["value"],
            "Reason": d["reason"],
            "Recommended Action": d["recommended_action"],
        }


def to_number(value: object) -> tuple[float | None, str | None]:
    """Parse a numeric cell. Returns (number, None) or (None, problem description)."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None, "blank"
    if isinstance(value, bool):
        return None, f"boolean value '{value}'"
    if isinstance(value, (int, float)):
        return float(value), None
    s = str(value).strip()
    if not s or s.lower() in {"nan", "none", "null", "-", "na", "n/a"}:
        return None, "blank"
    s = re.sub(r"[₹$,\s]|rs\.?|inr", "", s, flags=re.I)
    try:
        return float(s), None
    except ValueError:
        return None, f"non-numeric value '{value}'"


def _fmt(v: object) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v)


# --------------------------------------------------------------------------- #
# Structure                                                                   #
# --------------------------------------------------------------------------- #
def validate_structure(table: LoadedTable, label: str) -> list[Issue]:
    issues: list[Issue] = []
    src = SRC_CATALOGUE if label == "catalogue" else SRC_FARMER
    for col in table.missing_required:
        issues.append(Issue(CAT_VALIDATION, "MISSING_REQUIRED_COLUMN", SEV_ERROR, src, None,
                            "", f"Required column '{col}' was not found in sheet '{table.sheet_name}'.",
                            "Add the column (or rename the existing header) and re-upload.", field=col))
    for col in table.missing_recommended:
        issues.append(Issue(CAT_VALIDATION, "MISSING_OPTIONAL_COLUMN", SEV_WARNING, src, None,
                            "", f"Recommended column '{col}' not found; contextual validation is weaker.",
                            "Add the column for more reliable matching.", field=col))
    if table.df.empty:
        issues.append(Issue(CAT_VALIDATION, "EMPTY_FILE", SEV_ERROR, src, None, "",
                            "The sheet contains a header but no data rows.", "Upload a file with data."))
    if len(table.sheet_names) > 1:
        issues.append(Issue(CAT_VALIDATION, "MULTIPLE_SHEETS", SEV_INFO, src, None, "",
                            f"Workbook has {len(table.sheet_names)} sheets; using '{table.sheet_name}' "
                            f"(best header match).", "Confirm the correct sheet was selected."))
    return issues


# --------------------------------------------------------------------------- #
# Catalogue                                                                   #
# --------------------------------------------------------------------------- #
def catalogue_display_name(table: LoadedTable, idx: int) -> str:
    df = table.df
    parent = _fmt(df.at[idx, table.col("parent_product_name")]) if table.col("parent_product_name") else ""
    child_col = table.col("child_product_name")
    child = _fmt(df.at[idx, child_col]).strip() if child_col else ""
    if child and child not in {"-", ""}:
        return f"{parent} › {child}"
    return parent


def validate_catalogue(table: LoadedTable) -> list[Issue]:
    issues = validate_structure(table, "catalogue")
    if table.missing_required:
        return issues
    df = table.df
    c = table.col
    name = lambda i: catalogue_display_name(table, i)

    # Duplicate identifiers -------------------------------------------------
    for field, label in (("product_id", "product_id"), ("item_code", "item_code")):
        col = c(field)
        if not col:
            continue
        values = df[col].map(lambda v: _fmt(v).strip())
        dup_mask = values.duplicated(keep=False) & (values != "")
        for val, grp in df[dup_mask].groupby(values[dup_mask]):
            rows = list(grp.index)
            for i in rows:
                others = ", ".join(f"row {table.excel_row(j)}" for j in rows if j != i)
                issues.append(Issue(CAT_DUPLICATE, f"DUPLICATE_{label.upper()}", SEV_WARNING, SRC_CATALOGUE,
                                    table.excel_row(i), name(i),
                                    f"{label} '{val}' is shared with {others}.",
                                    "Updates are applied by row, so this is safe here; de-duplicate the "
                                    f"{label} in the source system.", suggested_match="; ".join(name(j) for j in rows if j != i),
                                    field=label, value=str(val)))

    # Duplicate product names (parent + child) -----------------------------
    # Unicode-aware key: Hindi child names ("आधा किलो") must stay distinct.
    ukey = lambda v: " ".join(_fmt(v).casefold().split())
    key = df[c("parent_product_name")].map(ukey)
    if c("child_product_name"):
        key = key + " | " + df[c("child_product_name")].map(ukey)
    if c("quantity") and c("unit"):
        key = key + " | " + df[c("quantity")].map(_fmt) + df[c("unit")].map(_fmt)
    dup = key.duplicated(keep=False)
    for _, grp in df[dup].groupby(key[dup]):
        rows = list(grp.index)
        for i in rows:
            others = ", ".join(str(table.excel_row(j)) for j in rows if j != i)
            issues.append(Issue(CAT_DUPLICATE, "DUPLICATE_PRODUCT_NAME", SEV_WARNING, SRC_CATALOGUE,
                                table.excel_row(i), name(i),
                                f"Same product name and variant also appears at row(s) {others}.",
                                "A farmer product matching this name will be routed to manual review "
                                "instead of updating several rows.", field="parent_product_name"))

    # Row-level checks -------------------------------------------------------
    for i in df.index:
        price, perr = to_number(df.at[i, c("price")])
        mrp, merr = to_number(df.at[i, c("mrp_price")])
        if perr or (price is not None and price <= 0):
            issues.append(Issue(CAT_PRICE, "CATALOGUE_INVALID_PRICE", SEV_WARNING, SRC_CATALOGUE, table.excel_row(i),
                                name(i), f"Existing price is {perr or 'non-positive'}.",
                                "Correct the catalogue price.", field="price", value=_fmt(df.at[i, c('price')])))
        if merr or (mrp is not None and mrp <= 0):
            issues.append(Issue(CAT_PRICE, "CATALOGUE_INVALID_MRP", SEV_WARNING, SRC_CATALOGUE, table.excel_row(i),
                                name(i), f"Existing MRP is {merr or 'non-positive'}.",
                                "Correct the catalogue MRP.", field="mrp_price", value=_fmt(df.at[i, c('mrp_price')])))
        if price is not None and mrp is not None and price > mrp:
            issues.append(Issue(CAT_PRICE, "CATALOGUE_PRICE_ABOVE_MRP", SEV_WARNING, SRC_CATALOGUE,
                                table.excel_row(i), name(i),
                                f"Existing sale price {price:g} exceeds MRP {mrp:g}.",
                                "Review pricing; selling above MRP is not permitted.",
                                field="price", value=f"{price:g} > {mrp:g}"))
        stock, serr = to_number(df.at[i, c("stock")])
        if serr and serr != "blank":
            issues.append(Issue(CAT_QUANTITY, "CATALOGUE_INVALID_STOCK", SEV_ERROR, SRC_CATALOGUE, table.excel_row(i),
                                name(i), f"Existing stock is {serr}.", "Fix stock before syncing; row will not be updated.",
                                field="stock", value=_fmt(df.at[i, c('stock')])))
        elif serr == "blank":
            issues.append(Issue(CAT_QUANTITY, "CATALOGUE_BLANK_STOCK", SEV_WARNING, SRC_CATALOGUE, table.excel_row(i),
                                name(i), "Existing stock is blank.", "Confirm opening stock; blank is not assumed to be 0.",
                                field="stock"))
        elif stock is not None and stock < 0:
            issues.append(Issue(CAT_QUANTITY, "CATALOGUE_NEGATIVE_STOCK", SEV_ERROR, SRC_CATALOGUE, table.excel_row(i),
                                name(i), f"Existing stock is negative ({stock:g}).", "Investigate the stock ledger.",
                                field="stock", value=f"{stock:g}"))
        if c("unit"):
            raw_unit = df.at[i, c("unit")]
            if _fmt(raw_unit).strip() and canonical_unit(raw_unit) is None:
                issues.append(Issue(CAT_UNIT, "CATALOGUE_INVALID_UNIT", SEV_WARNING, SRC_CATALOGUE, table.excel_row(i),
                                    name(i), f"Unit '{raw_unit}' is not a recognised unit of measure.",
                                    "Use a standard unit (gm, kg, ml, ltr, Piece, Bundle) and keep the size in 'quantity'.",
                                    field="unit", value=_fmt(raw_unit)))
        for field in ("Brand", "Category"):
            col = c(field)
            if col and not _fmt(df.at[i, col]).strip():
                issues.append(Issue(CAT_VALIDATION, f"MISSING_{field.upper()}", SEV_INFO, SRC_CATALOGUE,
                                    table.excel_row(i), name(i), f"{field} is blank.", f"Fill in the {field}.",
                                    field=field))
    return issues


# --------------------------------------------------------------------------- #
# Farmer extract                                                              #
# --------------------------------------------------------------------------- #
def validate_farmer(table: LoadedTable) -> list[Issue]:
    issues = validate_structure(table, "farmer")
    if table.missing_required:
        return issues
    df, c = table.df, table.col

    names = df[c("product_name")].map(lambda v: _fmt(v).strip())
    for i in df.index:
        n = names[i]
        row = table.excel_row(i)
        if not n:
            issues.append(Issue(CAT_VALIDATION, "BLANK_PRODUCT_NAME", SEV_ERROR, SRC_FARMER, row, "(blank)",
                                "Product name is blank; the row cannot be matched.",
                                "Fill in the product name and re-run."))
        sale, serr = to_number(df.at[i, c("sale_price")])
        mrp, merr = to_number(df.at[i, c("mrp")])
        if serr or (sale is not None and sale <= 0):
            issues.append(Issue(CAT_PRICE, "INVALID_SALE_PRICE", SEV_ERROR, SRC_FARMER, row, n,
                                f"Sale Price is {serr or 'zero/negative'}.",
                                "Price will NOT be updated for this product. Correct the Sale Price in the extract.",
                                field="Sale Price", value=_fmt(df.at[i, c('sale_price')])))
        if merr or (mrp is not None and mrp <= 0):
            issues.append(Issue(CAT_PRICE, "INVALID_MRP", SEV_ERROR, SRC_FARMER, row, n,
                                f"MRP is {merr or 'zero/negative'}.",
                                "MRP will NOT be updated for this product. Correct the MRP in the extract.",
                                field="MRP", value=_fmt(df.at[i, c('mrp')])))
        if sale is not None and mrp is not None and sale > 0 and mrp > 0 and sale > mrp:
            issues.append(Issue(CAT_PRICE, "SALE_PRICE_ABOVE_MRP", SEV_ERROR, SRC_FARMER, row, n,
                                f"Sale Price {sale:g} exceeds MRP {mrp:g}.",
                                "Prices will NOT be updated for this product until corrected.",
                                field="Sale Price", value=f"{sale:g} > {mrp:g}"))

        delivered, derr = to_number(df.at[i, c("delivered_qty")])
        if derr:
            issues.append(Issue(CAT_QUANTITY, "INVALID_DELIVERED_QTY", SEV_ERROR, SRC_FARMER, row, n,
                                f"Delivered Qnty is {derr}.",
                                "Stock will NOT be updated. Enter the delivered quantity (0 if nothing was delivered).",
                                field="Delivered Qnty", value=_fmt(df.at[i, c('delivered_qty')])))
        elif delivered is not None and delivered < 0:
            issues.append(Issue(CAT_QUANTITY, "NEGATIVE_DELIVERED_QTY", SEV_ERROR, SRC_FARMER, row, n,
                                f"Delivered Qnty is negative ({delivered:g}).",
                                "Stock will NOT be updated. Returns must be processed separately.",
                                field="Delivered Qnty", value=f"{delivered:g}"))
        elif delivered == 0:
            issues.append(Issue(CAT_QUANTITY, "ZERO_DELIVERED_QTY", SEV_INFO, SRC_FARMER, row, n,
                                "Delivered Qnty is 0; stock will not change.", "No action needed unless unexpected.",
                                field="Delivered Qnty", value="0"))
        if c("ordered_qty") and delivered is not None:
            ordered, oerr = to_number(df.at[i, c("ordered_qty")])
            if ordered is not None and delivered > ordered:
                issues.append(Issue(CAT_QUANTITY, "DELIVERED_EXCEEDS_ORDERED", SEV_WARNING, SRC_FARMER, row, n,
                                    f"Delivered {delivered:g} exceeds ordered {ordered:g}.",
                                    "Verify the delivery note.", field="Delivered Qnty", value=f"{delivered:g}"))
        if c("pack_size") and c("pack_count") and delivered:
            ps, _ = to_number(df.at[i, c("pack_size")])
            pc, _ = to_number(df.at[i, c("pack_count")])
            if ps and pc is not None and abs(delivered / ps - pc) > 0.01:
                issues.append(Issue(CAT_QUANTITY, "PACK_COUNT_INCONSISTENT", SEV_WARNING, SRC_FARMER, row, n,
                                    f"Delivered {delivered:g} / pack size {ps:g} = {delivered / ps:g}, "
                                    f"but Count of Pack is {pc:g}.", "Verify pack count.",
                                    field="Count of Pack", value=f"{pc:g}"))
        if c("unit"):
            raw_unit = df.at[i, c("unit")]
            if not _fmt(raw_unit).strip():
                issues.append(Issue(CAT_UNIT, "MISSING_UNIT", SEV_WARNING, SRC_FARMER, row, n,
                                    "Unit is blank; pack-size validation is not possible.",
                                    "Fill in the unit.", field="Unit"))
            elif canonical_unit(raw_unit) is None:
                issues.append(Issue(CAT_UNIT, "INVALID_UNIT", SEV_WARNING, SRC_FARMER, row, n,
                                    f"Unit '{raw_unit}' is not recognised.",
                                    "Use a standard unit (kg, gm, ml, ltr, Piece, Bundle).", field="Unit",
                                    value=_fmt(raw_unit)))

    # Duplicate names within the extract (after Layer-1 normalisation)
    keys = names.map(basic_clean)
    dup = keys.duplicated(keep=False) & (keys != "")
    for _, grp in df[dup].groupby(keys[dup]):
        rows = list(grp.index)
        for i in rows:
            issues.append(Issue(CAT_DUPLICATE, "DUPLICATE_IN_EXTRACT", SEV_ERROR, SRC_FARMER, table.excel_row(i),
                                names[i], "The same product appears more than once in the Farmer Extract.",
                                "Rows are routed to manual review so the delivery is not applied twice. "
                                "Consolidate the lines in the extract.",
                                suggested_match=", ".join(f"row {table.excel_row(j)}" for j in rows if j != i)))
    return issues
