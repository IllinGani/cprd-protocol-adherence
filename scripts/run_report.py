"""CLI entrypoint for Milestone M5 synthesis, figures, reporting, and reconciliation."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from cprd_adherence.reporting import generate_report_bundle


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run CPRD analysis, generate publication figures, build .md/.docx report, and reconcile numbers."
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        default=None,
        help="Optional project root directory override (defaults to CPRD_PROJECT_ROOT or package root).",
    )
    parser.add_argument(
        "--preset",
        choices=("brief", "manuscript"),
        default="brief",
        help="Word layout preset for md_to_academic_docx (default: brief).",
    )
    parser.add_argument(
        "--skip-figures",
        action="store_true",
        default=False,
        help="Skip regenerating figures (requires figures already present for DOCX embedding).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    result = generate_report_bundle(
        project_root=args.project_root,
        preset=args.preset,
        render_figures=not args.skip_figures,
    )
    print(
        f"Report status={result['status']} discrepancies={result['discrepancies']} "
        f"md={result['md_path']} docx={result['docx_path']}"
    )
    if result["status"] != "PASS":
        for err in result["md_verify_numbers"]["errors"] + result["md_verify_numbers"]["warnings"]:
            print(f"[MD NUMERIC] {err}", file=sys.stderr)
        for err in result["docx_verify_numbers"]["errors"] + result["docx_verify_numbers"]["warnings"]:
            print(f"[DOCX NUMERIC] {err}", file=sys.stderr)
        for err in result["md_preflight"]["errors"] + result["md_preflight"]["warnings"]:
            print(f"[MD PREFLIGHT] {err}", file=sys.stderr)
        for err in result["docx_preflight"]["errors"] + result["docx_preflight"]["warnings"]:
            print(f"[DOCX PREFLIGHT] {err}", file=sys.stderr)
        for err in result["docx_integrity"]["errors"]:
            print(f"[DOCX INTEGRITY] {err}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
