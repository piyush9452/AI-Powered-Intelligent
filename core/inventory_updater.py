"""
Inventory update planning, application and duplicate-processing protection.

Business rules
--------------
* price      <- Farmer ``Sale Price``           (replace)
* mrp_price  <- Farmer ``MRP``                  (replace)
* stock      <- stock + Farmer ``Delivered Qnty`` (add — never replace)
* every other column is left untouched.

Invalid inputs are *flagged and skipped*, never replaced by invented values.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd

from config import LEDGER_PATH, MatchingConfig
from core.data_validator import (
    CAT_PRICE,
    CAT_QUANTITY,
    CAT_UNIT,
    SEV_ERROR,
    SEV_WARNING,
    SRC_CATALOGUE,
    SRC_FARMER,
    Issue,
    to_number,
)
from core.excel_reader import LoadedTable
from core.matching_engine import APPLY_STATUSES, MatchResult

logger = logging.getLogger(__name__)


@dataclass
class PlannedChange:
    farmer_idx: int
    extract_row: int
    farmer_name: str
    cat_idx: int
    catalogue_row: int
    product_id: str
    catalogue_product: str
    variant: str
    match_status: str
    confidence: float
    method: str
    old_price: float | None
    new_price: float | None
    old_mrp: float | None
    new_mrp: float | None
    old_stock: float | None
    delivered_qty: float | None
    stock_increment: float | None
    new_stock: float | None
    price_action: str = "unchanged"
    mrp_action: str = "unchanged"
    stock_action: str = "unchanged"
    warnings: list[str] = field(default_factory=list)

    @property
    def has_change(self) -> bool:
        return "update" in (self.price_action, self.mrp_action, self.stock_action)


@dataclass
class UpdatePlan:
    batch_id: str
    changes: list[PlannedChange]
    issues: list[Issue]

    def to_frame(self) -> pd.DataFrame:
        rows = []
        for ch in self.changes:
            rows.append({
                "Extract Row": ch.extract_row,
                "Farmer Product": ch.farmer_name,
                "Catalogue Row": ch.catalogue_row,
                "product_id": ch.product_id,
                "Catalogue Product": ch.catalogue_product,
                "Variant": ch.variant,
                "Match Status": ch.match_status,
                "Confidence": ch.confidence,
                "Existing Sale Price": ch.old_price,
                "Updated Sale Price": ch.new_price,
                "Existing MRP": ch.old_mrp,
                "Updated MRP": ch.new_mrp,
                "Existing Stock": ch.old_stock,
                "Delivered Qty": ch.delivered_qty,
                "Stock Added": ch.stock_increment,
                "Final Stock": ch.new_stock,
                "Price Action": ch.price_action,
                "MRP Action": ch.mrp_action,
                "Stock Action": ch.stock_action,
                "Warnings": " | ".join(ch.warnings),
            })
        return pd.DataFrame(rows)


# --------------------------------------------------------------------------- #
# Batch identity & duplicate-processing guard                                 #
# --------------------------------------------------------------------------- #
def compute_batch_id(farmer: LoadedTable) -> str:
    """
    Content fingerprint of a Farmer Extract. Re-saving or renaming the file does not
    change it; changing any product, quantity or price does.
    """
    c = farmer.col
    fields = ["product_name", "delivered_qty", "sale_price", "mrp", "unit", "pack_size"]
    rows = []
    for i in farmer.df.index:
        rows.append([str(farmer.df.at[i, c(f)]) if c(f) else "" for f in fields])
    digest = hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()
    return f"FX-{digest[:12].upper()}"


def _read_ledger(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        logger.error("Processing ledger %s is unreadable; treating as empty.", path)
        return []


@dataclass
class ReprocessingCheck:
    status: str          # "ok" | "regenerate" | "blocked"
    message: str
    previous: dict | None = None

    @property
    def blocked(self) -> bool:
        return self.status == "blocked"


def check_reprocessing(batch_id: str, catalogue: LoadedTable, ledger_path: Path = LEDGER_PATH) -> ReprocessingCheck:
    """
    Decide whether applying ``batch_id`` to ``catalogue`` would double-count stock.

    * The catalogue itself carries the IDs of batches already applied to it (stamped
      into workbook properties by this system)                       -> blocked
    * The ledger shows this batch produced the catalogue being uploaded -> blocked
    * The ledger shows this batch was applied to a *different* catalogue -> blocked
      (requires explicit override)
    * The ledger shows this batch was applied to this *same original* catalogue
      -> "regenerate": producing the same output again is idempotent and safe.
    """
    if batch_id in catalogue.applied_batches:
        return ReprocessingCheck("blocked", f"This catalogue already contains Farmer Extract batch {batch_id}. "
                                            "Applying it again would add the delivered quantities twice.")
    ledger = _read_ledger(ledger_path)
    cat_hash = catalogue.source.sha256
    for entry in reversed(ledger):
        if entry.get("batch_id") != batch_id:
            continue
        if entry.get("output_sha256") == cat_hash:
            return ReprocessingCheck("blocked", f"The uploaded catalogue is the output of batch {batch_id} "
                                                f"(processed {entry.get('timestamp')}).", entry)
        if entry.get("catalogue_sha256") == cat_hash:
            return ReprocessingCheck("regenerate", f"Batch {batch_id} was already applied to this same original "
                                                   f"catalogue on {entry.get('timestamp')}. Re-running regenerates "
                                                   "the identical output from the untouched source — no double counting.",
                                     entry)
        return ReprocessingCheck("blocked", f"Batch {batch_id} was already applied on {entry.get('timestamp')} "
                                            f"to catalogue '{entry.get('catalogue_file')}'. Enable re-processing "
                                            "override only if you are sure stock has not been updated.", entry)
    return ReprocessingCheck("ok", f"Batch {batch_id} has not been processed before.")


def record_processing(batch_id: str, catalogue: LoadedTable, farmer: LoadedTable, output_sha256: str,
                      summary: dict, ledger_path: Path = LEDGER_PATH) -> dict:
    ledger = _read_ledger(ledger_path)
    entry = {
        "batch_id": batch_id,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "farmer_file": farmer.source.name,
        "farmer_sha256": farmer.source.sha256,
        "catalogue_file": catalogue.source.name,
        "catalogue_sha256": catalogue.source.sha256,
        "output_sha256": output_sha256,
        "summary": summary,
    }
    ledger.append(entry)
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = ledger_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(ledger, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(ledger_path)   # atomic on POSIX
    logger.info("Recorded batch %s in ledger", batch_id)
    return entry


# --------------------------------------------------------------------------- #
# Planning                                                                    #
# --------------------------------------------------------------------------- #
def build_update_plan(catalogue: LoadedTable, farmer: LoadedTable, results: list[MatchResult],
                      config: MatchingConfig, batch_id: str | None = None) -> UpdatePlan:
    cdf, fdf = catalogue.df, farmer.df
    cc, fc = catalogue.col, farmer.col
    issues: list[Issue] = []
    changes: list[PlannedChange] = []
    seen_targets: dict[int, str] = {}

    for res in results:
        if res.status not in APPLY_STATUSES or res.assigned_idx is None:
            continue
        ci, fi = res.assigned_idx, res.farmer_idx
        cand = res.assigned
        # Last line of defence against N->1 double updates.
        if ci in seen_targets:
            issues.append(Issue(CAT_QUANTITY, "DUPLICATE_UPDATE_BLOCKED", SEV_ERROR, SRC_FARMER, res.excel_row,
                                res.farmer_name, f"Catalogue row already updated by '{seen_targets[ci]}'.",
                                "Resolve the conflict in Manual Review.",
                                suggested_match=cand.display_name if cand else ""))
            continue
        seen_targets[ci] = res.farmer_name

        old_price, _ = to_number(cdf.at[ci, cc("price")])
        old_mrp, _ = to_number(cdf.at[ci, cc("mrp_price")])
        old_stock, stock_err = to_number(cdf.at[ci, cc("stock")])
        sale, sale_err = to_number(fdf.at[fi, fc("sale_price")])
        mrp, mrp_err = to_number(fdf.at[fi, fc("mrp")])
        delivered, del_err = to_number(fdf.at[fi, fc("delivered_qty")])
        pack_count, pc_err = to_number(fdf.at[fi, fc("pack_count")]) if fc("pack_count") else (None, "column missing")
        pack_size, _ = to_number(fdf.at[fi, fc("pack_size")]) if fc("pack_size") else (None, None)

        ch = PlannedChange(
            farmer_idx=fi, extract_row=res.excel_row, farmer_name=res.farmer_name, cat_idx=ci,
            catalogue_row=catalogue.excel_row(ci), product_id=str(cdf.at[ci, cc("product_id")]) if cc("product_id") else "",
            catalogue_product=cand.display_name if cand else "", variant=cand.variant_label if cand else "",
            match_status=res.status, confidence=res.confidence, method=res.method,
            old_price=old_price, new_price=old_price, old_mrp=old_mrp, new_mrp=old_mrp,
            old_stock=old_stock, delivered_qty=delivered, stock_increment=None, new_stock=old_stock,
        )
        name = res.farmer_name
        suggested = ch.catalogue_product

        # ---- prices ------------------------------------------------------ #
        price_ok = sale is not None and sale > 0
        mrp_ok = mrp is not None and mrp > 0
        if price_ok and mrp_ok and sale > mrp:
            ch.price_action = ch.mrp_action = "skipped: Sale Price > MRP"
            issues.append(Issue(CAT_PRICE, "PRICE_UPDATE_SKIPPED", SEV_ERROR, SRC_FARMER, res.excel_row, name,
                                f"Sale Price {sale:g} exceeds MRP {mrp:g}; neither price was updated.",
                                "Correct the extract and re-run.", suggested, res.confidence, "Sale Price"))
        else:
            if price_ok:
                ch.new_price = sale
                ch.price_action = "update" if sale != old_price else "unchanged (same value)"
            else:
                ch.price_action = f"skipped: Sale Price {sale_err or 'not positive'}"
                issues.append(Issue(CAT_PRICE, "PRICE_UPDATE_SKIPPED", SEV_ERROR, SRC_FARMER, res.excel_row, name,
                                    f"Sale Price is {sale_err or 'not positive'}; existing price kept.",
                                    "Provide a valid Sale Price.", suggested, res.confidence, "Sale Price"))
            if mrp_ok:
                ch.new_mrp = mrp
                ch.mrp_action = "update" if mrp != old_mrp else "unchanged (same value)"
            else:
                ch.mrp_action = f"skipped: MRP {mrp_err or 'not positive'}"
                issues.append(Issue(CAT_PRICE, "MRP_UPDATE_SKIPPED", SEV_ERROR, SRC_FARMER, res.excel_row, name,
                                    f"MRP is {mrp_err or 'not positive'}; existing MRP kept.",
                                    "Provide a valid MRP.", suggested, res.confidence, "MRP"))
            # A valid new price must not end up above the (possibly old) MRP.
            if ch.new_price is not None and ch.new_mrp is not None and ch.new_price > ch.new_mrp:
                ch.new_price, ch.price_action = old_price, "skipped: would exceed MRP"
                issues.append(Issue(CAT_PRICE, "PRICE_EXCEEDS_MRP", SEV_ERROR, SRC_FARMER, res.excel_row, name,
                                    "Updated sale price would exceed MRP; price not updated.",
                                    "Correct the extract prices.", suggested, res.confidence, "Sale Price"))

        # ---- stock ------------------------------------------------------- #
        if config.stock_increment_source == "count_of_pack":
            increment, inc_err, inc_label = pack_count, pc_err, "Count of Pack"
        else:
            increment, inc_err, inc_label = delivered, del_err, "Delivered Qnty"

        if stock_err:
            ch.stock_action = f"skipped: existing stock {stock_err}"
            issues.append(Issue(CAT_QUANTITY, "STOCK_UPDATE_SKIPPED", SEV_ERROR, SRC_CATALOGUE, ch.catalogue_row,
                                suggested, f"Existing stock is {stock_err}; cannot add delivery safely.",
                                "Fix the catalogue stock value.", name, res.confidence, "stock"))
        elif inc_err or increment is None:
            ch.stock_action = f"skipped: {inc_label} {inc_err}"
            issues.append(Issue(CAT_QUANTITY, "STOCK_UPDATE_SKIPPED", SEV_ERROR, SRC_FARMER, res.excel_row, name,
                                f"{inc_label} is {inc_err}; stock not updated.",
                                f"Provide a valid {inc_label}.", suggested, res.confidence, inc_label))
        elif increment < 0:
            ch.stock_action = f"skipped: negative {inc_label}"
            issues.append(Issue(CAT_QUANTITY, "STOCK_UPDATE_SKIPPED", SEV_ERROR, SRC_FARMER, res.excel_row, name,
                                f"{inc_label} is negative ({increment:g}); stock not updated.",
                                "Process returns separately.", suggested, res.confidence, inc_label))
        else:
            ch.stock_increment = increment
            ch.new_stock = old_stock + increment
            ch.stock_action = "update" if increment else "unchanged (zero delivered)"
            if increment != int(increment):
                ch.warnings.append(f"fractional quantity {increment:g} added to stock")
                issues.append(Issue(CAT_UNIT, "FRACTIONAL_STOCK", SEV_WARNING, SRC_FARMER, res.excel_row, name,
                                    f"{inc_label} {increment:g} is fractional; stock becomes {ch.new_stock:g}.",
                                    "Confirm the catalogue tracks stock in the same unit as the extract.",
                                    suggested, res.confidence, inc_label))
            if (config.stock_increment_source == "delivered_qty" and pack_size not in (None, 1.0)
                    and pack_count is not None and pack_count != delivered):
                msg = (f"Delivered Qnty {delivered:g} {res.farmer_unit} = {pack_count:g} packs of "
                       f"{pack_size:g} {res.farmer_unit}; catalogue variant is '{ch.variant}'. "
                       f"Stock was increased by {delivered:g} per the configured rule.")
                ch.warnings.append("unit basis differs (Delivered Qnty vs pack count)")
                issues.append(Issue(CAT_UNIT, "STOCK_UNIT_BASIS", SEV_WARNING, SRC_FARMER, res.excel_row, name, msg,
                                    "If catalogue stock counts packs, switch the stock policy to 'Count of Pack' "
                                    "and regenerate.", suggested, res.confidence, "Delivered Qnty",
                                    f"{delivered:g}"))
        changes.append(ch)

    plan = UpdatePlan(batch_id=batch_id or compute_batch_id(farmer), changes=changes, issues=issues)
    logger.info("Update plan: %d rows, %d with changes, %d issues", len(changes),
                sum(c.has_change for c in changes), len(issues))
    return plan


def apply_plan(catalogue: LoadedTable, plan: UpdatePlan) -> tuple[pd.DataFrame, list[dict]]:
    """Apply the plan to a *copy* of the catalogue. Returns (updated_df, change_log)."""
    df = catalogue.df.copy(deep=True)
    cc = catalogue.col
    log: list[dict] = []
    ts = datetime.now().isoformat(timespec="seconds")
    for ch in plan.changes:
        for field_key, action, old, new in (
            ("price", ch.price_action, ch.old_price, ch.new_price),
            ("mrp_price", ch.mrp_action, ch.old_mrp, ch.new_mrp),
            ("stock", ch.stock_action, ch.old_stock, ch.new_stock),
        ):
            if action != "update":
                continue
            col = cc(field_key)
            original = df.at[ch.cat_idx, col]
            value = new
            if isinstance(original, (int,)) or (field_key == "stock" and float(new).is_integer()):
                value = int(new) if float(new).is_integer() else new
            df.at[ch.cat_idx, col] = value
            log.append({
                "Timestamp": ts, "Batch ID": plan.batch_id, "Catalogue Row": ch.catalogue_row,
                "product_id": ch.product_id, "Product": ch.catalogue_product, "Field": col,
                "Old Value": old, "New Value": value, "Source Extract Row": ch.extract_row,
                "Farmer Product": ch.farmer_name, "Match Status": ch.match_status,
            })
            logger.info("UPDATE row=%s id=%s %s: %s -> %s (batch %s)", ch.catalogue_row, ch.product_id,
                        col, old, value, plan.batch_id)
    return df, log
