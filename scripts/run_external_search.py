"""CLI entrypoint for scaled checkpointed Europe PMC + OpenAlex external search."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from cprd_adherence.external_search import (
    EPMC_DEFAULT_BATCH_SIZE,
    OPENALEX_DEFAULT_BATCH_SIZE,
    resolve_search_paths,
    run_scaled_external_search,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run OR-batched, checkpointed Europe PMC + OpenAlex external search "
            "for unmatched CPRD protocols and build unified linkage pairs."
        )
    )
    parser.add_argument(
        "--resume",
        action=argparse.BooleanOptionalAction,
        default=True,
        help=(
            "Resume from external_search_status.jsonl and raw API/XML/HTML caches "
            "(skips a protocol only when both epmc_status=='ok' and openalex_status=='ok')."
        ),
    )
    parser.add_argument(
        "--pilot-check",
        action="store_true",
        help="Run specifically against the 50 protocols in outputs/tables/pilot_external_epmc_50.csv.",
    )
    parser.add_argument(
        "--pilot-csv",
        type=Path,
        default=None,
        help="Optional override path for pilot benchmark CSV.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional maximum number of target protocols to evaluate.",
    )
    parser.add_argument(
        "--epmc-batch-size",
        type=int,
        default=EPMC_DEFAULT_BATCH_SIZE,
        help=f"Protocols per Europe PMC OR-batch query (default: {EPMC_DEFAULT_BATCH_SIZE}).",
    )
    parser.add_argument(
        "--openalex-batch-size",
        type=int,
        default=OPENALEX_DEFAULT_BATCH_SIZE,
        help=f"Protocols per OpenAlex OR-batch query (default: {OPENALEX_DEFAULT_BATCH_SIZE}).",
    )
    parser.add_argument(
        "--skip-epmc",
        action="store_true",
        help="Skip Europe PMC network queries (diagnostic / OpenAlex-only mode).",
    )
    parser.add_argument(
        "--skip-openalex",
        action="store_true",
        help="Skip OpenAlex network queries (diagnostic / EPMC-only mode).",
    )
    parser.add_argument(
        "--build-unified-only",
        action="store_true",
        help="Rebuild external_search_hits.csv, linkage_pairs_unified.csv, and audit JSON from local caches only.",
    )
    parser.add_argument(
        "--disambiguate-unverified",
        action="store_true",
        help="Run single-protocol OpenAlex disambiguation checks for flagged api_fulltext_index_unverified_text hits.",
    )
    parser.add_argument(
        "--max-disambiguate-calls",
        type=int,
        default=44,
        help="Max single-protocol OpenAlex calls during --disambiguate-unverified (default: 44).",
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        default=None,
        help="Optional project root override.",
    )
    parser.add_argument(
        "--processed-dir",
        type=Path,
        default=None,
        help="Optional processed data directory override.",
    )
    parser.add_argument(
        "--tables-dir",
        type=Path,
        default=None,
        help="Optional output tables directory override.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.limit is not None and args.limit <= 0:
        parser.error("--limit must be a positive integer")
    if args.epmc_batch_size <= 0:
        parser.error("--epmc-batch-size must be a positive integer")
    if args.openalex_batch_size <= 0:
        parser.error("--openalex-batch-size must be a positive integer")

    paths = resolve_search_paths(
        project_root=args.project_root,
        processed_dir=args.processed_dir,
        tables_dir=args.tables_dir,
    )
    summary = asyncio.run(
        run_scaled_external_search(
            paths=paths,
            resume=args.resume,
            pilot_check=args.pilot_check,
            pilot_csv_path=args.pilot_csv,
            limit=args.limit,
            epmc_batch_size=args.epmc_batch_size,
            openalex_batch_size=args.openalex_batch_size,
            skip_epmc=args.skip_epmc,
            skip_openalex=args.skip_openalex,
            build_unified_only=args.build_unified_only,
            disambiguate_unverified=args.disambiguate_unverified,
            max_disambiguate_calls=args.max_disambiguate_calls,
        )
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
