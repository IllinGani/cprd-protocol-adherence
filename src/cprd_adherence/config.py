"""Configuration, paths, and safe I/O helpers for CPRD adherence pipeline."""

from __future__ import annotations

import csv
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence


def configure_csv_limits() -> int:
    """Increase csv.field_size_limit safely up to 10 MiB for large text columns."""
    target = min(sys.maxsize, 10 * 1024 * 1024)
    while target > 131072:
        try:
            csv.field_size_limit(target)
            return target
        except OverflowError:
            target //= 2
    csv.field_size_limit(target)
    return target


CSV_FIELD_SIZE_LIMIT = configure_csv_limits()

PROJECT_ROOT = Path(
    os.environ.get("CPRD_PROJECT_ROOT", Path(__file__).resolve().parents[2])
).resolve()

DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
RAW_CPRD_HTML_DIR = RAW_DIR / "cprd_html"
RAW_PUBMED_DIR = RAW_DIR / "pubmed"
RAW_EPMC_DIR = RAW_DIR / "epmc"
PROCESSED_DIR = DATA_DIR / "processed"

OUTPUTS_DIR = PROJECT_ROOT / "outputs"
FIGURES_DIR = OUTPUTS_DIR / "figures"
TABLES_DIR = OUTPUTS_DIR / "tables"
REPORTS_DIR = PROJECT_ROOT / "reports"

CPRD_BASE_URL = "https://www.cprd.com"
BIBLIOGRAPHY_URL = f"{CPRD_BASE_URL}/bibliography"
APPROVED_STUDIES_URL = f"{CPRD_BASE_URL}/approved-studies"

ITEMS_PER_PAGE = 50
LISTING_DELAY_RANGE = (0.35, 0.60)
DETAIL_CONCURRENCY = 5
DETAIL_BATCH_PAUSE_RANGE = (0.20, 0.40)
MAX_URL_RETRIES = 4
BACKOFF_SECONDS = (3.0, 8.0, 20.0)
CHALLENGE_WAIT_TIMEOUT_MS = 20000
SESSION_RECYCLE_EVERY = 450

BIBLIOGRAPHY_COLUMNS: list[str] = [
    "bibcite_id",
    "detail_url",
    "title",
    "publication_year",
    "journal",
    "issn_isbn",
    "pmid",
    "doi",
    "authors_raw",
    "author_surnames_json",
    "topics_raw",
    "protocol_ids_cprd_native_json",
    "detail_fetch_status",
    "extracted_utc",
]

APPROVED_STUDIES_COLUMNS: list[str] = [
    "study_slug",
    "detail_url",
    "study_reference_id",
    "canonical_base_id",
    "study_type",
    "approval_date_iso",
    "approval_year",
    "title",
    "lay_summary",
    "technical_summary",
    "health_outcomes",
    "collaborators_raw",
    "chief_investigator",
    "corresponding_applicant",
    "investigator_surnames_json",
    "institutions_json",
    "linkages",
    "detail_fetch_status",
    "extracted_utc",
]


def ensure_directories() -> None:
    """Create standard workspace directories if missing."""
    for path in (
        RAW_CPRD_HTML_DIR / "bibliography" / "listings",
        RAW_CPRD_HTML_DIR / "bibliography" / "details",
        RAW_CPRD_HTML_DIR / "approved-studies" / "listings",
        RAW_CPRD_HTML_DIR / "approved-studies" / "details",
        RAW_PUBMED_DIR,
        RAW_EPMC_DIR,
        PROCESSED_DIR,
        FIGURES_DIR,
        TABLES_DIR,
        REPORTS_DIR,
    ):
        path.mkdir(parents=True, exist_ok=True)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_csv_records(path: Path) -> list[dict[str, str]]:
    """Read a UTF-8 CSV file into a list of dicts with safe field-size limit."""
    configure_csv_limits()
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return [dict(row) for row in reader]


def write_csv_records(
    path: Path,
    rows: Iterable[dict[str, Any]],
    fieldnames: Sequence[str],
) -> int:
    """Write rows atomically to a UTF-8 CSV file and return row count."""
    configure_csv_limits()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    count = 0
    with tmp_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            clean = {
                col: ("" if row.get(col) is None else str(row.get(col)))
                for col in fieldnames
            }
            writer.writerow(clean)
            count += 1
    tmp_path.replace(path)
    return count


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Read a JSONL file into a list of dicts."""
    if not path.exists():
        return []
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if stripped:
                records.append(json.loads(stripped))
    return records


def append_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> int:
    """Append records to a JSONL file and flush immediately."""
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("a", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            count += 1
        handle.flush()
    return count


def write_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> int:
    """Write records atomically to a JSONL file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    count = 0
    with tmp_path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            count += 1
    tmp_path.replace(path)
    return count


def read_json(path: Path) -> Any:
    """Read a UTF-8 JSON file."""
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: Path, data: Any) -> None:
    """Write UTF-8 JSON atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    with tmp_path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    tmp_path.replace(path)
