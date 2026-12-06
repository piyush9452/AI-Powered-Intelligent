"""
Command-line runner (headless alternative to the dashboard).

Examples
--------
    python run_sync.py --catalogue "data/input/Product Details XL.xls" \
                       --farmer "data/input/Farmer Extract XL.xls"

    # Apply reviewer decisions recorded in a JSON file:
    #   [{"extract_row": 10, "action": "reject"},
    #    {"extract_row": 4, "action": "confirm", "catalogue_row": 517, "override_size": true}]
    python run_sync.py ... --decisions decisions.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from config import OUTPUT_DIR, MatchingConfig
from core.excel_reader import ExcelReadError, SourceFile
from core.matching_engine import ReviewDecisionError, apply_manual_decision
from core.pipeline import PipelineError, analyze, finalize, persist_review_log, setup_logging


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="AI-powered product & inventory synchronization")
    p.add_argument("--catalogue", required=True, help="Product Details workbook")
    p.add_argument("--farmer", required=True, help="Farmer Extract workbook")
    p.add_argument("--output-dir", default=str(OUTPUT_DIR))
    p.add_argument("--decisions", help="JSON file with manual review decisions")
    p.add_argument("--backend", default="auto", choices=["auto", "sentence-transformers", "tfidf"])
    p.add_argument("--no-semantic", action="store_true", help="disable Layer 4")
    p.add_argument("--stock-source", default="delivered_qty", choices=["delivered_qty", "count_of_pack"])
    p.add_argument("--auto-threshold", type=float, default=95.0)
    p.add_argument("--strong-threshold", type=float, default=85.0)
    p.add_argument("--review-threshold", type=float, default=70.0)
    p.add_argument("--allow-reprocessing", action="store_true",
                   help="override the duplicate-processing safeguard (dangerous)")
    args = p.parse_args(argv)

    setup_logging()
    cfg = MatchingConfig(
        auto_match_threshold=args.auto_threshold, strong_match_threshold=args.strong_threshold,
        review_threshold=args.review_threshold, use_semantic=not args.no_semantic,
        semantic_backend=args.backend, stock_increment_source=args.stock_source,
        allow_reprocessing=args.allow_reprocessing,
    )
    try:
        analysis = analyze(SourceFile.from_path(args.catalogue), SourceFile.from_path(args.farmer), cfg)
    except (ExcelReadError, PipelineError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(f"\nBatch {analysis.batch_id} | semantic: {analysis.engine.semantic_status}")
    print(f"Re-processing check: {analysis.reprocessing.status} — {analysis.reprocessing.message}\n")

    if args.decisions:
        by_row = {r.excel_row: r for r in analysis.results}
        for d in json.loads(Path(args.decisions).read_text()):
            r = by_row.get(int(d["extract_row"]))
            if r is None:
                print(f"  ! decision for unknown extract row {d['extract_row']} ignored")
                continue
            cat_idx = None
            if d.get("catalogue_row") is not None:
                rows = analysis.catalogue.row_numbers
                cat_idx = rows.index(int(d["catalogue_row"])) if int(d["catalogue_row"]) in rows else -1
            try:
                rec = apply_manual_decision(analysis.results, r.farmer_idx, d["action"], cat_idx,
                                            analysis.engine, bool(d.get("override_size")), d.get("note", ""),
                                            d.get("user", "cli"))
                analysis.review_log.append(rec)
            except ReviewDecisionError as exc:
                print(f"  ! decision for row {d['extract_row']} rejected: {exc}")
        persist_review_log(analysis.review_log)

    w = max(len(r.farmer_name) for r in analysis.results) + 2
    for r in analysis.results:
        tgt = r.assigned or r.best
        tgt_s = f"{tgt.display_name} [{tgt.variant_label}]" if tgt else "-"
        print(f"  {r.farmer_name:<{w}} {r.status:<19} {r.confidence:5.1f}%  {r.method:<10} -> {tgt_s}")
        if r.status not in ("Auto-Matched", "Manually Confirmed"):
            print(f"  {'':<{w}} reason: {'; '.join(r.reasons)}")

    try:
        out = finalize(analysis, Path(args.output_dir))
    except PipelineError as exc:
        print(f"\nBLOCKED: {exc}", file=sys.stderr)
        return 3

    print("\nVerification:")
    for c in out.checks:
        print(f"  [{'PASS' if c.passed else 'FAIL'}] {c.name}: {c.detail}")
    if not out.verified:
        print("\nOutput failed verification and was NOT written.", file=sys.stderr)
        return 4
    reports_dir = Path(args.output_dir) / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    from core.report_generator import REPORT_CATALOG as REPORTS, dataframe_to_xlsx
    for key, title, desc in REPORTS:
        df = out.reports.get(key)
        if df is not None:
            (reports_dir / f"{title.replace(' / ', ' & ').replace(' ', '_')}.xlsx").write_bytes(
                dataframe_to_xlsx(df, title[:31], desc))
    print(f"\nUpdated rows: {sum(ch.has_change for ch in out.plan.changes)} | cells changed: {len(out.change_log)}")
    print(f"Reports: {reports_dir} ({len(REPORTS)} files)")
    print(f"Output: {out.output_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
