"""CLI entrypoint for CPRD linkage cascade, audit packet preparation, and audit scoring."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cprd_adherence.audit import prepare_audit, score_audit
from cprd_adherence.linkage import execute_linkage_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="CPRD Approved Studies <-> Bibliography linkage and stratified audit CLI."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Subcommand: link
    link_p = subparsers.add_parser(
        "link",
        help="Run the 5-tier linkage cascade and write linkage CSV summaries.",
    )
    link_p.add_argument(
        "--approved-studies",
        type=Path,
        default=None,
        help="Path to cprd_approved_studies.csv (default: data/processed/cprd_approved_studies.csv).",
    )
    link_p.add_argument(
        "--bibliography",
        type=Path,
        default=None,
        help="Path to bibliography_enriched.csv or cprd_bibliography.csv.",
    )
    link_p.add_argument(
        "--sections",
        type=Path,
        default=None,
        help="Path to extracted_sections.jsonl (default: data/raw/epmc/extracted_sections.jsonl).",
    )
    link_p.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory for linkage CSV files (default: data/processed).",
    )
    link_p.add_argument(
        "--baseline-reconciled",
        type=Path,
        default=None,
        help="Optional path to baseline adherence_reconciled.csv for Tier 1B audit history.",
    )

    # Subcommand: prepare-audit
    prep_p = subparsers.add_parser(
        "prepare-audit",
        help="Draw stratified sample (n=190) and emit blinded audit packets and blank CSV template.",
    )
    prep_p.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for deterministic stratified sampling (default: 42).",
    )
    prep_p.add_argument("--n-tier1", type=int, default=40, help="Target sample for Stratum A (Tier 1).")
    prep_p.add_argument("--n-tier2", type=int, default=50, help="Target sample for Stratum B (Tier 2).")
    prep_p.add_argument(
        "--n-unmatched-studies",
        type=int,
        default=50,
        help="Target sample for Stratum C (unmatched approved studies 2015-2022).",
    )
    prep_p.add_argument(
        "--n-unmatched-bib",
        type=int,
        default=50,
        help="Target sample for Stratum D (unmatched bibliography >= 2016).",
    )
    prep_p.add_argument(
        "--processed-dir",
        type=Path,
        default=None,
        help="Processed data directory (default: data/processed).",
    )
    prep_p.add_argument(
        "--bibliography",
        type=Path,
        default=None,
        help="Optional explicit path to bibliography CSV.",
    )
    prep_p.add_argument(
        "--sections",
        type=Path,
        default=None,
        help="Optional path to extracted_sections.jsonl.",
    )
    prep_p.add_argument(
        "--packets-out",
        type=Path,
        default=None,
        help="Output path for linkage_audit_packets.jsonl.",
    )
    prep_p.add_argument(
        "--sample-out",
        type=Path,
        default=None,
        help="Output path for linkage_audit_sample.csv.",
    )

    # Subcommand: score-audit
    score_p = subparsers.add_parser(
        "score-audit",
        help="Deterministically compute Wilson CIs and IPW precision/recall from completed audit CSV.",
    )
    score_p.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Bootstrap RNG seed (default: 42).",
    )
    score_p.add_argument(
        "--bootstrap-n",
        type=int,
        default=2000,
        help="Number of stratified bootstrap resamples (default: 2000).",
    )
    score_p.add_argument(
        "--processed-dir",
        type=Path,
        default=None,
        help="Processed data directory (default: data/processed).",
    )
    score_p.add_argument(
        "--audit-csv",
        type=Path,
        default=None,
        help="Path to completed linkage_audit_sample.csv.",
    )
    score_p.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output JSON path (default: outputs/tables/linkage_metrics.json).",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "link":
        summary = execute_linkage_pipeline(
            approved_studies_path=args.approved_studies,
            bibliography_path=args.bibliography,
            sections_path=args.sections,
            output_dir=args.output_dir,
            baseline_reconciled_path=args.baseline_reconciled,
        )
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    if args.command == "prepare-audit":
        summary = prepare_audit(
            seed=args.seed,
            n_tier1=args.n_tier1,
            n_tier2=args.n_tier2,
            n_unmatched_studies=args.n_unmatched_studies,
            n_unmatched_bib=args.n_unmatched_bib,
            processed_dir=args.processed_dir,
            bibliography_path=args.bibliography,
            sections_path=args.sections,
            packets_path=args.packets_out,
            sample_csv_path=args.sample_out,
        )
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    if args.command == "score-audit":
        if args.bootstrap_n <= 0:
            parser.error("--bootstrap-n must be a positive integer")
        metrics = score_audit(
            seed=args.seed,
            bootstrap_n=args.bootstrap_n,
            audit_csv_path=args.audit_csv,
            output_path=args.output,
            processed_dir=args.processed_dir,
        )
        print(json.dumps(metrics, indent=2, ensure_ascii=False))
        return 0

    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
