"""CLI entrypoint for six-domain protocol adherence rubric and independent review."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from cprd_adherence.adherence import (
    build_protocol_adherence_summary,
    migrate_adjudications_and_clean_review,
    prepare_primary,
    prepare_review,
    reconcile,
    validate_primary,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="CPRD protocol adherence preparation, validation, review sampling, and reconciliation."
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    p_prep = subparsers.add_parser(
        "prepare-primary",
        help="Build primary adherence packets JSONL and blank/merged adherence_scores.csv.",
    )
    p_prep.add_argument(
        "--processed-dir",
        type=Path,
        default=None,
        help="Optional override for data/processed directory.",
    )
    p_prep.add_argument(
        "--raw-epmc-dir",
        type=Path,
        default=None,
        help="Optional override for data/raw/epmc directory.",
    )
    p_prep.add_argument(
        "--raw-external-epmc-dir",
        type=Path,
        default=None,
        help="Optional override for data/raw/external_epmc directory.",
    )
    p_prep.add_argument(
        "--unified-linkage",
        type=Path,
        default=None,
        help="Optional override for linkage_pairs_unified.csv / linkage_pairs.csv.",
    )
    p_prep.add_argument(
        "--external-hits",
        type=Path,
        default=None,
        help="Optional override for external_search_hits.csv.",
    )
    p_prep.add_argument(
        "--overwrite-template",
        action="store_true",
        default=False,
        help="Refresh blank adherence_scores.csv template if uncoded.",
    )
    p_prep.add_argument(
        "--incremental",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Merge existing coded adherence_scores.csv with target linkage table (default: True).",
    )

    p_val = subparsers.add_parser(
        "validate-primary",
        help="Validate adherence_scores.csv against SPEC.md §5.2 and §5.3.",
    )
    p_val.add_argument(
        "--scores",
        type=Path,
        default=None,
        help="Optional path to adherence_scores.csv.",
    )
    p_val.add_argument(
        "--processed-dir",
        type=Path,
        default=None,
        help="Optional override for data/processed directory.",
    )
    p_val.add_argument(
        "--recompute-overall",
        action="store_true",
        default=False,
        help="Recompute overall_adherence and n_evaluable_domains via §5.3 and save.",
    )

    p_mig = subparsers.add_parser(
        "migrate-adjudications",
        help="Migrate valid baseline adjudications to adjudications.csv and clean removed Tier 1B review rows.",
    )
    p_mig.add_argument(
        "--processed-dir",
        type=Path,
        default=None,
        help="Optional override for data/processed directory.",
    )
    p_mig.add_argument(
        "--unified-linkage",
        type=Path,
        default=None,
        help="Optional override for linkage_pairs_unified.csv / linkage_pairs.csv.",
    )
    p_mig.add_argument(
        "--adjudications",
        type=Path,
        default=None,
        help="Optional override for adjudications.csv output path.",
    )
    p_mig.add_argument(
        "--tier1b-audit",
        type=Path,
        default=None,
        help="Optional override for tier1b_collision_audit.csv.",
    )

    p_rev = subparsers.add_parser(
        "prepare-review",
        help="Sample stratified linked Protocol pairs and emit blinded review packets.",
    )
    p_rev.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for deterministic stratified sampling (default: 42).",
    )
    p_rev.add_argument(
        "--n-sample",
        type=int,
        default=60,
        help="Target Protocol review sample size for baseline draw (default: 60).",
    )
    p_rev.add_argument(
        "--processed-dir",
        type=Path,
        default=None,
        help="Optional override for data/processed directory.",
    )
    p_rev.add_argument(
        "--raw-epmc-dir",
        type=Path,
        default=None,
        help="Optional override for data/raw/epmc directory.",
    )
    p_rev.add_argument(
        "--raw-external-epmc-dir",
        type=Path,
        default=None,
        help="Optional override for data/raw/external_epmc directory.",
    )
    p_rev.add_argument(
        "--unified-linkage",
        type=Path,
        default=None,
        help="Optional override for linkage_pairs_unified.csv / linkage_pairs.csv.",
    )
    p_rev.add_argument(
        "--external-hits",
        type=Path,
        default=None,
        help="Optional override for external_search_hits.csv.",
    )
    p_rev.add_argument(
        "--overwrite",
        action="store_true",
        default=False,
        help="Overwrite existing coded adherence_independent_review.csv.",
    )
    p_rev.add_argument(
        "--incremental",
        action="store_true",
        default=False,
        help="Retain valid existing reviewed rows and append stratified refresh sample.",
    )
    p_rev.add_argument(
        "--refresh-n",
        type=int,
        default=30,
        help="Refresh sample size when --incremental is set (default: 30).",
    )

    p_rec = subparsers.add_parser(
        "reconcile",
        help="Merge primary and independent review, compute kappa & R4 multiplicity, and write reconciled outputs.",
    )
    p_rec.add_argument(
        "--adjudications",
        "--adjudicated",
        dest="adjudications",
        type=Path,
        default=None,
        help="Optional CSV containing resolved adjudicated_d1..d6 decisions.",
    )
    p_rec.add_argument(
        "--processed-dir",
        type=Path,
        default=None,
        help="Optional override for data/processed directory.",
    )
    p_rec.add_argument(
        "--tables-dir",
        type=Path,
        default=None,
        help="Optional override for outputs/tables directory.",
    )
    p_rec.add_argument(
        "--unified-linkage",
        type=Path,
        default=None,
        help="Optional override for linkage_pairs_unified.csv / linkage_pairs.csv.",
    )
    p_rec.add_argument(
        "--drift-override",
        type=Path,
        default=None,
        help="Optional CSV containing explicit drift_classification overrides.",
    )

    p_prot = subparsers.add_parser(
        "protocol-summary",
        help="Build R4 protocol_adherence_summary.csv from adherence_reconciled.csv.",
    )
    p_prot.add_argument(
        "--processed-dir",
        type=Path,
        default=None,
        help="Optional override for data/processed directory.",
    )
    p_prot.add_argument(
        "--reconciled",
        type=Path,
        default=None,
        help="Optional override for adherence_reconciled.csv.",
    )
    p_prot.add_argument(
        "--drift-override",
        type=Path,
        default=None,
        help="Optional CSV containing explicit drift_classification overrides.",
    )

    return parser


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.subcommand == "prepare-primary":
        result = prepare_primary(
            processed_dir=args.processed_dir,
            raw_epmc_dir=args.raw_epmc_dir,
            raw_external_epmc_dir=args.raw_external_epmc_dir,
            unified_linkage_path=args.unified_linkage,
            external_hits_path=args.external_hits,
            overwrite_template=args.overwrite_template,
            incremental=args.incremental,
        )
        _print_json(result)
        return 0

    if args.subcommand == "validate-primary":
        result = validate_primary(
            scores_path=args.scores,
            processed_dir=args.processed_dir,
            recompute_overall=args.recompute_overall,
        )
        _print_json(result)
        return 0 if result["valid"] else 1

    if args.subcommand == "migrate-adjudications":
        result = migrate_adjudications_and_clean_review(
            processed_dir=args.processed_dir,
            unified_linkage_path=args.unified_linkage,
            adjudications_path=args.adjudications,
            tier1b_audit_path=args.tier1b_audit,
        )
        _print_json(result)
        return 0

    if args.subcommand == "prepare-review":
        if args.n_sample <= 0:
            parser.error("--n-sample must be a positive integer")
        if args.refresh_n < 0:
            parser.error("--refresh-n must be >= 0")
        result = prepare_review(
            seed=args.seed,
            n_sample=args.n_sample,
            processed_dir=args.processed_dir,
            raw_epmc_dir=args.raw_epmc_dir,
            raw_external_epmc_dir=args.raw_external_epmc_dir,
            unified_linkage_path=args.unified_linkage,
            external_hits_path=args.external_hits,
            overwrite=args.overwrite,
            incremental=args.incremental,
            refresh_n=args.refresh_n,
        )
        _print_json(result)
        return 0

    if args.subcommand == "reconcile":
        result = reconcile(
            adjudications_path=args.adjudications,
            processed_dir=args.processed_dir,
            tables_dir=args.tables_dir,
            unified_linkage_path=args.unified_linkage,
            drift_override_path=args.drift_override,
        )
        _print_json(result)
        return 0

    if args.subcommand == "protocol-summary":
        result = build_protocol_adherence_summary(
            processed_dir=args.processed_dir,
            reconciled_path=args.reconciled,
            drift_override_path=args.drift_override,
            write_output=True,
        )
        _print_json({k: v for k, v in result.items() if k != "rows"})
        return 0

    parser.error(f"Unknown subcommand: {args.subcommand}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
