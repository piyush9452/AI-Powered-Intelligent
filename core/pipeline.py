"""
End-to-end orchestration, shared by the Streamlit dashboard and the CLI.

    analyze()  : steps 1-6   (load, validate, preprocess, match, score, classify)
    review     : step 7      (apply_manual_decision on analysis.results)
    preview()  : step 8      (build the update plan without writing anything)
    finalize() : steps 9-11  (apply, generate workbook + reports, verify, record batch)
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pandas as pd

from config import LEDGER_PATH, LOG_PATH, OUTPUT_DIR, OUTPUT_FILENAME, REVIEW_LOG_PATH, MatchingConfig
from core.data_validator import Issue, validate_catalogue, validate_farmer
from core.excel_reader import LoadedTable, SourceFile, load_catalogue, load_farmer_extract
from core.inventory_updater import (
    ReprocessingCheck,
    UpdatePlan,
    apply_plan,
    build_update_plan,
    check_reprocessing,
    compute_batch_id,
    record_processing,
)
from core.matching_engine import AUTO, MANUAL, REJECTED, REVIEW, SKIPPED, UNMATCHED, MatchingEngine, MatchResult
from core.report_generator import Check, build_reports, verify_workbook, write_output_workbook

logger = logging.getLogger("sync")


def setup_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    if any(getattr(h, "_sync_handler", False) for h in root.handlers):
        return
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s")
    fh = RotatingFileHandler(LOG_PATH, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    fh._sync_handler = True  # type: ignore[attr-defined]
    root.addHandler(fh)
    root.setLevel(level)
    for noisy in ("sentence_transformers", "transformers", "httpx", "urllib3", "filelock", "huggingface_hub"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


class PipelineError(Exception):
    pass


@dataclass
class Analysis:
    catalogue: LoadedTable
    farmer: LoadedTable
    config: MatchingConfig
    engine: MatchingEngine
    results: list[MatchResult]
    validation_issues: list[Issue]
    batch_id: str
    reprocessing: ReprocessingCheck
    review_log: list[dict] = field(default_factory=list)
    started_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def counts(self) -> dict[str, int]:
        return {s: sum(r.status == s for r in self.results) for s in (AUTO, MANUAL, REVIEW, SKIPPED, UNMATCHED, REJECTED)}


@dataclass
class Outcome:
    plan: UpdatePlan
    updated_df: pd.DataFrame
    change_log: list[dict]
    reports: dict[str, pd.DataFrame]
    summary: dict
    workbook: bytes
    checks: list[Check]
    output_path: Path | None = None

    @property
    def verified(self) -> bool:
        return all(c.passed for c in self.checks)


def load_inputs(catalogue_src: SourceFile, farmer_src: SourceFile) -> tuple[LoadedTable, LoadedTable]:
    return load_catalogue(catalogue_src), load_farmer_extract(farmer_src)


def analyze(catalogue_src: SourceFile, farmer_src: SourceFile, config: MatchingConfig,
            ledger_path: Path = LEDGER_PATH, engine: MatchingEngine | None = None) -> Analysis:
    """Steps 1-6. Raises PipelineError if required structure is missing."""
    catalogue, farmer = load_inputs(catalogue_src, farmer_src)
    issues = validate_catalogue(catalogue) + validate_farmer(farmer)
    if catalogue.missing_required or farmer.missing_required:
        raise PipelineError(
            "Required columns missing — catalogue: "
            f"{catalogue.missing_required or 'OK'}; farmer extract: {farmer.missing_required or 'OK'}")
    if engine is None:
        engine = MatchingEngine(catalogue, config)
    results = engine.match_all(farmer)
    batch_id = compute_batch_id(farmer)
    check = check_reprocessing(batch_id, catalogue, ledger_path)
    logger.info("Analysis done: batch=%s reprocessing=%s counts=%s", batch_id, check.status,
                {r.status for r in results})
    return Analysis(catalogue, farmer, config, engine, results, issues, batch_id, check)


def preview(analysis: Analysis) -> UpdatePlan:
    """Step 8 — compute proposed changes without writing anything."""
    return build_update_plan(analysis.catalogue, analysis.farmer, analysis.results, analysis.config,
                             analysis.batch_id)


def build_summary(analysis: Analysis, plan: UpdatePlan, change_log: list[dict], checks: list[Check] | None = None) -> dict:
    counts = analysis.counts()
    cat, far = analysis.catalogue, analysis.farmer
    updated_rows = sum(ch.has_change for ch in plan.changes)
    all_issues = analysis.validation_issues + plan.issues
    summary = {
        "Batch ID": analysis.batch_id,
        "Processed At": datetime.now().isoformat(timespec="seconds"),
        "Product Catalogue File": f"{cat.source.name} (sheet '{cat.sheet_name}', {cat.file_format.upper()})",
        "Farmer Extract File": f"{far.source.name} (sheet '{far.sheet_name}', {far.file_format.upper()})",
        "Catalogue SHA-256": cat.source.sha256,
        "Farmer Extract SHA-256": far.source.sha256,
        "Total Catalogue Products": len(cat.df),
        "Total Farmer Extract Products": len(far.df),
        "Auto-Matched": counts[AUTO],
        "Manually Confirmed": counts[MANUAL],
        "Successfully Matched (total)": counts[AUTO] + counts[MANUAL],
        "Products Updated": updated_rows,
        "Cells Changed": len(change_log),
        "Needs Review (not applied)": counts[REVIEW] + counts[SKIPPED],
        "Rejected by Reviewer": counts[REJECTED],
        "Unmatched": counts[UNMATCHED],
        "Catalogue Products Not In Extract": len(cat.df) - (counts[AUTO] + counts[MANUAL]),
        "Validation Errors": sum(i.severity == "Error" for i in all_issues),
        "Validation Warnings": sum(i.severity == "Warning" for i in all_issues),
        "Re-processing Check": f"{analysis.reprocessing.status.upper()} — {analysis.reprocessing.message}",
        "Semantic Backend": analysis.engine.semantic_status,
        "Thresholds (auto / strong / review)": f"{analysis.config.auto_match_threshold:g} / "
                                               f"{analysis.config.strong_match_threshold:g} / "
                                               f"{analysis.config.review_threshold:g}",
        "Stock Policy": ("New Stock = Existing Stock + Delivered Qnty"
                         if analysis.config.stock_increment_source == "delivered_qty"
                         else "New Stock = Existing Stock + Count of Pack"),
    }
    if checks is not None:
        summary["Output Verification"] = ("PASSED — " if all(c.passed for c in checks) else "FAILED — ") + \
            "; ".join(f"{c.name}: {'✓' if c.passed else '✗'}" for c in checks)
    return summary


def finalize(analysis: Analysis, output_dir: Path = OUTPUT_DIR, ledger_path: Path = LEDGER_PATH,
             write_files: bool = True) -> Outcome:
    """Steps 9-11. Refuses to run if the batch would be double-applied."""
    if analysis.reprocessing.blocked and not analysis.config.allow_reprocessing:
        raise PipelineError(analysis.reprocessing.message)
    if analysis.reprocessing.blocked:
        logger.warning("Re-processing override in effect for batch %s", analysis.batch_id)

    plan = preview(analysis)
    updated_df, change_log = apply_plan(analysis.catalogue, plan)
    summary = build_summary(analysis, plan, change_log)
    reports = build_reports(analysis.catalogue, analysis.farmer, analysis.results, plan,
                            analysis.validation_issues, change_log, analysis.review_log, summary)
    workbook = write_output_workbook(analysis.catalogue, updated_df, plan, reports, summary)
    checks = verify_workbook(workbook, analysis.catalogue, plan)
    summary = build_summary(analysis, plan, change_log, checks)
    reports["summary"] = pd.DataFrame([{"Metric": k, "Value": v} for k, v in summary.items()])
    # Re-write so the Processing Summary sheet includes the verification verdict, then re-verify.
    workbook = write_output_workbook(analysis.catalogue, updated_df, plan, reports, summary)
    checks = verify_workbook(workbook, analysis.catalogue, plan)

    outcome = Outcome(plan, updated_df, change_log, reports, summary, workbook, checks)
    if not outcome.verified:
        logger.error("Output verification FAILED: %s", [c for c in checks if not c.passed])
        return outcome   # never written / recorded

    if write_files:
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / OUTPUT_FILENAME
        src_paths = {Path(analysis.catalogue.source.name).name, Path(analysis.farmer.source.name).name}
        if path.name in src_paths:   # never overwrite a source file
            path = output_dir / f"Updated_Product_Catalogue_{analysis.batch_id}.xlsx"
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(workbook)
        tmp.replace(path)
        outcome.output_path = path
        output_sha = hashlib.sha256(workbook).hexdigest()
        if analysis.reprocessing.status != "regenerate":
            record_processing(analysis.batch_id, analysis.catalogue, analysis.farmer, output_sha,
                              {k: v for k, v in summary.items() if isinstance(v, (int, str))}, ledger_path)
        logger.info("Wrote %s (%d bytes)", path, len(workbook))
    return outcome


def persist_review_log(records: list[dict], path: Path = REVIEW_LOG_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
