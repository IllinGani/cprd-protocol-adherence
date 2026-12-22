"""CLI entrypoint for live CPRD Bibliography and Approved Studies extraction."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections import Counter
from typing import Any

from cprd_adherence.config import (
    APPROVED_STUDIES_COLUMNS,
    BIBLIOGRAPHY_COLUMNS,
    PROCESSED_DIR,
    ensure_directories,
    read_json,
    utc_now_iso,
    write_csv_records,
    write_json,
)
from cprd_adherence.scraper import CPRDScraper, extract_source


def _check_uniqueness(
    rows: list[dict[str, Any]],
    key_field: str,
) -> dict[str, Any]:
    """Verify key uniqueness and report any duplicates or empty keys."""
    values = [str(r.get(key_field, "")).strip() for r in rows]
    empty_count = sum(1 for v in values if not v)
    non_empty = [v for v in values if v]
    counts = Counter(non_empty)
    duplicates = {k: c for k, c in counts.items() if c > 1}
    return {
        "field": key_field,
        "total_rows": len(rows),
        "non_empty_count": len(non_empty),
        "empty_count": empty_count,
        "unique_count": len(counts),
        "duplicate_count": len(duplicates),
        "duplicate_values": duplicates,
        "is_unique": len(duplicates) == 0 and empty_count == 0,
    }


async def _run(args: argparse.Namespace) -> int:
    ensure_directories()
    run_started_utc = utc_now_iso()
    manifest_path = PROCESSED_DIR / "extraction_manifest.json"
    existing_manifest: dict[str, Any] = (
        read_json(manifest_path) if manifest_path.exists() else {}
    )
    sources_manifest: dict[str, Any] = dict(existing_manifest.get("sources", {}))

    target_sources = (
        ["bibliography", "approved-studies"]
        if args.source == "all"
        else [args.source]
    )

    async with CPRDScraper(headless=not args.headed) as scraper:
        for src in target_sources:
            rows, stats = await extract_source(
                scraper,
                src,
                resume=args.resume,
                limit=args.limit,
            )
            if src == "bibliography":
                out_csv = PROCESSED_DIR / "cprd_bibliography.csv"
                written = write_csv_records(out_csv, rows, BIBLIOGRAPHY_COLUMNS)
                stats["output_csv"] = str(out_csv)
                stats["rows_written"] = written
                stats["uniqueness_checks"] = {
                    "bibcite_id": _check_uniqueness(rows, "bibcite_id"),
                    "detail_url": _check_uniqueness(rows, "detail_url"),
                }
            else:
                out_csv = PROCESSED_DIR / "cprd_approved_studies.csv"
                written = write_csv_records(out_csv, rows, APPROVED_STUDIES_COLUMNS)
                stats["output_csv"] = str(out_csv)
                stats["rows_written"] = written
                stats["uniqueness_checks"] = {
                    "study_reference_id": _check_uniqueness(rows, "study_reference_id"),
                    "study_slug": _check_uniqueness(rows, "study_slug"),
                }
            sources_manifest[src] = stats

    manifest = {
        "run_started_utc": run_started_utc,
        "run_completed_utc": utc_now_iso(),
        "cli_args": {
            "source": args.source,
            "resume": args.resume,
            "limit": args.limit,
        },
        "sources": sources_manifest,
    }
    write_json(manifest_path, manifest)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extract CPRD Bibliography and Approved Studies records via Camoucat."
    )
    parser.add_argument(
        "--source",
        choices=["all", "bibliography", "approved-studies"],
        default="all",
        help="Which CPRD portal to extract (default: all).",
    )
    parser.add_argument(
        "--resume",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Resume from checkpoint and cached HTML (use --no-resume for fresh run).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional max records per source (for bounded smoke runs).",
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        default=False,
        help="Run Camoucat in headed mode instead of headless.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit <= 0:
        parser.error("--limit must be a positive integer")
    return asyncio.run(_run(args))


if __name__ == "__main__":
    sys.exit(main())
