"""CLI entrypoint for R3 publication content-type classification."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cprd_adherence.classification import execute_classification_pipeline
from cprd_adherence.config import read_csv_records


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Classify CPRD bibliography publications into R3 content types."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=None,
        help="Input bibliography CSV (default: data/processed/bibliography_enriched.csv).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output classified CSV (default: data/processed/bibliography_classified.csv).",
    )
    parser.add_argument(
        "--pubmed-dir",
        type=Path,
        default=None,
        help="Cached PubMed XML/idconv directory (default: data/raw/pubmed).",
    )
    parser.add_argument(
        "--epmc-search-dir",
        type=Path,
        default=None,
        help="Cached Europe PMC search JSON directory (default: data/raw/epmc/search).",
    )
    parser.add_argument(
        "--audit",
        action="store_true",
        help="Print every flagged non-results and HTA/NIHR item for manual verification.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    summary = execute_classification_pipeline(
        input_csv=args.input,
        output_csv=args.output,
        pubmed_dir=args.pubmed_dir,
        epmc_search_dir=args.epmc_search_dir,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))

    if args.audit:
        out_path = Path(summary["output_csv"])
        rows = read_csv_records(out_path)
        print("\n--- Non-original-research audit ---")
        for row in rows:
            ctype = row["publication_content_type"]
            if ctype != "original_research":
                print(
                    f"[{ctype}] bibcite_id={row['bibcite_id']} | "
                    f"is_results={row['is_results_publication']} | "
                    f"include={row['include_in_linkage']} | "
                    f"journal={row['resolved_journal']} | "
                    f"title={row['title'][:100]}"
                )
    return 0


if __name__ == "__main__":
    sys.exit(main())
