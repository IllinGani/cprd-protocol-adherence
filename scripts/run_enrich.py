"""CLI entrypoint for external literature enrichment (PubMed, Europe PMC, CrossRef)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from cprd_adherence.enricher import enrich_bibliography


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Enrich CPRD Bibliography records via PubMed, Europe PMC, and CrossRef."
    )
    parser.add_argument(
        "--resume",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Resume using cached PubMed XML, Europe PMC JSON/XML, and CrossRef JSON (use --no-resume to refetch).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional max bibliography records to process (for bounded smoke runs).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit <= 0:
        parser.error("--limit must be a positive integer")

    _, stats = asyncio.run(
        enrich_bibliography(resume=args.resume, limit=args.limit)
    )
    print(
        json.dumps(
            {
                "total_input_records": stats["total_input_records"],
                "rows_written": stats["rows_written"],
                "sections_jsonl_rows_written": stats["sections_jsonl_rows_written"],
                "coverage": stats["coverage"],
                "enrichment_source_counts": stats["enrichment_source_counts"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
