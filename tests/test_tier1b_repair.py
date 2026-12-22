"""Tests for R1 Tier 1B zero-padding collision repair and internal protocol ID recovery."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from cprd_adherence.config import read_csv_records
from cprd_adherence.enricher import extract_epmc_fulltext_sections
from cprd_adherence.linkage import run_linkage_cascade
from cprd_adherence.parsers import (
    canonicalize_base_protocol_id,
    extract_protocol_ids,
    protocol_id_digit_format,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
RAW_EPMC_FULLTEXT_DIR = PROJECT_ROOT / "data" / "raw" / "epmc" / "fulltext"


def _make_approved(
    ref_id: str,
    slug: str,
    title: str,
    approval_year: str,
    surnames: list[str],
    institutions: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "study_slug": slug,
        "detail_url": f"https://www.cprd.com/approved-studies/{slug}",
        "study_reference_id": ref_id,
        "canonical_base_id": canonicalize_base_protocol_id(ref_id),
        "study_type": "Protocol",
        "approval_date_iso": f"{approval_year}-06-01" if approval_year else "",
        "approval_year": approval_year,
        "title": title,
        "lay_summary": title,
        "technical_summary": title,
        "health_outcomes": "",
        "collaborators_raw": "",
        "chief_investigator": "",
        "corresponding_applicant": "",
        "investigator_surnames_json": json.dumps(surnames),
        "institutions_json": json.dumps(institutions or []),
        "linkages": "",
        "detail_fetch_status": "ok",
        "extracted_utc": "2026-12-22T00:00:00Z",
    }


def _make_bib(
    bib_id: int,
    title: str,
    pub_year: str,
    surnames: list[str],
    topics: str = "",
    abstract: str = "",
    methods: str = "",
    ethics: str = "",
    affiliations: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "bibcite_id": str(bib_id),
        "detail_url": f"https://www.cprd.com/bibcite/reference/{bib_id}",
        "title": title,
        "publication_year": pub_year,
        "journal": "BMJ Open",
        "issn_isbn": "",
        "pmid": str(30000000 + bib_id),
        "doi": f"10.1136/bmjopen-{bib_id}",
        "authors_raw": "; ".join(surnames),
        "author_surnames_json": json.dumps(surnames),
        "topics_raw": topics,
        "protocol_ids_cprd_native_json": "[]",
        "detail_fetch_status": "ok",
        "extracted_utc": "2026-12-22T00:00:00Z",
        "enriched_abstract": abstract,
        "enriched_methods_text": methods,
        "enriched_ethics_text": ethics,
        "enriched_affiliations_json": json.dumps(affiliations or []),
    }


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in {"true", "1", "yes"}


# ---------------------------------------------------------------------------
# Unit Tests: protocol_id_digit_format()
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_id", "expected"),
    [
        ("20_177R", ("20", 3)),
        ("20_000177", ("20", 6)),
        ("15_0260", ("15", 4)),
        ("15_165RA", ("15", 3)),
        ("16_003RAR", ("16", 3)),
        ("FS_006642", ("FS", 6)),
        ("20-177r", ("20", 3)),
        ("21/000456", ("21", 6)),
        ("fs-006642", ("FS", 6)),
    ],
)
def test_protocol_id_digit_format_valid(raw_id: str, expected: tuple[str, int]) -> None:
    assert protocol_id_digit_format(raw_id) == expected


@pytest.mark.parametrize("bad_id", ["", "   ", "invalid", "20_abc", "20177"])
def test_protocol_id_digit_format_invalid(bad_id: str) -> None:
    assert protocol_id_digit_format(bad_id) is None


# ---------------------------------------------------------------------------
# Unit Tests: Synthetic Tier 1B Rule A & Rule B + Fall-through
# ---------------------------------------------------------------------------


def test_tier1b_rule_a_same_format_and_rule_b_cross_format_and_fallthrough() -> None:
    approved = [
        # 1. Cross-format collision target: 20_000177 (6 digits) vs citation 20_177R (3 digits)
        _make_approved(
            "20_000177",
            "rdg-collision-20-000177",
            "Rheumatoid arthritis biologics safety and joint replacement surgery",
            "2020",
            ["anderson", "clark"],
        ),
        # 2. Genuine Tier 2A match target for the paper that erroneously cited 20_177R
        _make_approved(
            "20_888",
            "true-t2a-target",
            "Anticoagulant therapy and intracranial haemorrhage in older primary care adults",
            "2020",
            ["taylor"],
            ["University of Oxford"],
        ),
        # 3. Same-format valid Tier 1B (Rule A): 15_237 vs 15_237R (both 3 digits, auth=0, t_set >= 35)
        _make_approved(
            "15_237",
            "same-format-valid",
            "Cardiovascular mortality after acute myocardial infarction in primary care",
            "2015",
            ["evans"],
        ),
        # 4. Cross-format corroborated by title >= 80.0 (Rule B): 15_0260 (4 digits) vs 15_260 (3 digits)
        _make_approved(
            "15_0260",
            "cross-format-title-corroborated",
            "Long term proton pump inhibitor therapy and chronic kidney disease progression",
            "2015",
            ["originalauthor"],
        ),
        # 5. Cross-format corroborated by surname >= 1 (Rule B): 18_0009 (4 digits) vs 18_009 (3 digits)
        _make_approved(
            "18_0009",
            "cross-format-author-corroborated",
            "Asthma exacerbation risk following inhaled corticosteroid step down",
            "2018",
            ["patel"],
        ),
    ]

    bibs = [
        # Bib 1: cites 20_177R (3-digit) which shares canonical_base_id 20_177 with 20_000177 (6-digit).
        # Zero author overlap and low title similarity -> MUST reject Tier 1B collision AND fall through to Tier 2A (20_888).
        _make_bib(
            1,
            "Anticoagulant therapy and intracranial haemorrhage in older primary care adults",
            "2022",
            ["taylor"],
            topics="ISAC protocol 20_177R",
            affiliations=["University of Oxford"],
        ),
        # Bib 2: cites 15_237R (3-digit) matching 15_237 (3-digit) -> Rule A accepts even with 0 shared surnames if t_set >= 35
        _make_bib(
            2,
            "Cardiovascular outcomes and mortality after myocardial infarction in England",
            "2018",
            ["differentauthor"],
            topics="ISAC 15_237R",
        ),
        # Bib 3: cites 15_260 (3-digit) matching 15_0260 (4-digit), zero shared surnames but title_token_set >= 80 -> Rule B accepts
        _make_bib(
            3,
            "Long term proton pump inhibitor therapy and chronic kidney disease progression in UK adults",
            "2019",
            ["otherauthor"],
            topics="ISAC 15_260",
        ),
        # Bib 4: cites 18_009 (3-digit) matching 18_0009 (4-digit), t_set < 80 but shared surname 'patel' -> Rule B accepts
        _make_bib(
            4,
            "Airway disease hospitalisations in primary care",
            "2021",
            ["patel"],
            topics="ISAC 18_009",
        ),
        # Bib 5: pure uncorroborated cross-format collision with no Tier 2 fallback -> must produce zero pairs
        _make_bib(
            5,
            "Dermatology eczema prescribing patterns in children",
            "2023",
            ["unmatchedauthor"],
            topics="ISAC 20_177",
        ),
    ]

    pairs, _tier3, _proto_sum, _bib_sum = run_linkage_cascade(approved, bibs)
    by_bib = {str(p["bibcite_id"]): p for p in pairs}

    # Bib 1 rejected cross-format 20_000177 and fell through cleanly to Tier 2A 20_888
    assert "1" in by_bib
    assert by_bib["1"]["study_reference_id"] == "20_888"
    assert by_bib["1"]["match_tier"] == "Tier 2A"
    assert all(
        not (p["bibcite_id"] == "1" and p["study_reference_id"] == "20_000177")
        for p in pairs
    )

    # Bib 2 accepted under Rule A (same format)
    assert by_bib["2"]["study_reference_id"] == "15_237"
    assert by_bib["2"]["match_tier"] == "Tier 1B"

    # Bib 3 accepted under Rule B (cross-format title_token_set >= 80)
    assert by_bib["3"]["study_reference_id"] == "15_0260"
    assert by_bib["3"]["match_tier"] == "Tier 1B"
    assert float(by_bib["3"]["title_token_set"]) >= 80.0

    # Bib 4 accepted under Rule B (cross-format author_surname_overlap >= 1)
    assert by_bib["4"]["study_reference_id"] == "18_0009"
    assert by_bib["4"]["match_tier"] == "Tier 1B"
    assert int(by_bib["4"]["author_surname_overlap"]) >= 1

    # Bib 5 rejected completely
    assert "5" not in by_bib


# ---------------------------------------------------------------------------
# Unit Tests: Internal Recovery (Spelled-Out ISAC/RDG/MHRA + >=180-Char Window + XML Scan)
# ---------------------------------------------------------------------------


def test_extract_protocol_ids_spelled_out_isac_rdg_mhra_and_180_char_window() -> None:
    # Exact PMC7389346 wording (>100 chars between 'Independent Scientific Advisory Committee' and '18_060')
    pmc7389346_text = (
        "Ethical approval was obtained from the London School of Hygiene and Tropical Medicine "
        "ethics committee (15128 /RR/10114) and the Independent Scientific Advisory Committee for "
        "the Medicines and Healthcare products Regulatory Agency (No. 18_060)."
    )
    assert extract_protocol_ids(pmc7389346_text) == ["18_060"]

    # PMC9212140 pattern
    pmc9212140_text = (
        "Approved by Independent Scientific Advisory Committee for MHRA database research "
        "ID number 19_144, protocol attached as a S1 File."
    )
    assert extract_protocol_ids(pmc9212140_text) == ["19_144"]

    # PMC11186192 pattern
    pmc11186192_text = (
        "The study was approved by the MHRA (UK) Independent Scientific Advisory Committee "
        "[18_291], under Sect. 251 (NHS Social Care Act 2006)."
    )
    assert extract_protocol_ids(pmc11186192_text) == ["18_291"]

    # Spelled-out Research Data Governance + long window (>= 150 chars but < 180 chars)
    spacer = " " + ("protocol review administrative details " * 3)
    assert len(spacer) > 100
    rdg_long_text = (
        f"This project was approved by the Research Data Governance committee{spacer}reference 21/000456."
    )
    assert "21_000456" in extract_protocol_ids(rdg_long_text)

    # Exclusion markers must still block REC/IRAS/NIHR/MRC/NCT/ISRCTN/PROSPERO/CRD within widened window
    trap_text = (
        "Approved by Independent Scientific Advisory Committee for MHRA research; "
        "separate approvals were NHS REC 19/1234, IRAS 21/000123, NIHR 22/12345, "
        "MRC 18/0045, NCT 20_9999, ISRCTN 21_8888, PROSPERO 22_7777, CRD 23_6666."
    )
    assert extract_protocol_ids(trap_text) == []


def test_xml_fulltext_scan_recovers_long_sections_and_excludes_ref_list() -> None:
    padding = " ".join(["Cohort inclusion criteria and covariates were extracted."] * 80)
    assert len(padding) > 2500  # Exceeds old 2,000-char CSV truncation

    synthetic_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <article>
      <front>
        <article-meta>
          <funding-group><award-group><award-id>None</award-id></award-group></funding-group>
        </article-meta>
      </front>
      <body>
        <sec sec-type="methods">
          <title>Methods</title>
          <p>{padding}</p>
          <p>The study was approved by the Independent Scientific Advisory Committee for the
          Medicines and Healthcare products Regulatory Agency (No. 18_060).</p>
        </sec>
      </body>
      <back>
        <notes><p>Approved by Research Data Governance committee (reference 21/000456).</p></notes>
        <ack><p>We acknowledge MHRA data provision under ISAC 19_144.</p></ack>
        <ref-list>
          <ref id="CR1"><mixed-citation>Prior study ISAC 16_999 should be excluded from scan.</mixed-citation></ref>
        </ref-list>
      </back>
    </article>
    """
    sections = extract_epmc_fulltext_sections(synthetic_xml)
    combined = "\n".join(sections.values())
    ids = extract_protocol_ids(combined)
    assert "18_060" in ids
    assert "21_000456" in ids
    assert "19_144" in ids
    assert "16_999" not in ids


@pytest.mark.parametrize(
    ("pmcid", "expected_id"),
    [
        ("PMC7389346", "18_060"),
        ("PMC9212140", "19_144"),
        ("PMC11186192", "18_291"),
    ],
)
def test_cached_xmls_recover_missed_internal_ids(pmcid: str, expected_id: str) -> None:
    xml_path = RAW_EPMC_FULLTEXT_DIR / f"{pmcid}.xml"
    assert xml_path.is_file(), f"Expected cached XML at {xml_path}"
    sections = extract_epmc_fulltext_sections(xml_path.read_text(encoding="utf-8"))
    combined = "\n".join(sections.values())
    assert expected_id in extract_protocol_ids(combined)


# ---------------------------------------------------------------------------
# Real-Artifact Acceptance Checks (Gate 1 Enforced)
# ---------------------------------------------------------------------------


def test_real_tier1b_collision_audit_and_cleaned_linkage_invariants() -> None:
    audit_path = PROCESSED_DIR / "tier1b_collision_audit.csv"
    pairs_path = PROCESSED_DIR / "linkage_pairs.csv"
    unified_path = PROCESSED_DIR / "linkage_pairs_unified.csv"

    assert audit_path.is_file(), f"Missing R1 audit artifact: {audit_path}"
    assert pairs_path.is_file(), f"Missing cleaned linkage_pairs.csv: {pairs_path}"
    assert unified_path.is_file(), f"Missing linkage_pairs_unified.csv: {unified_path}"

    audit_rows = read_csv_records(audit_path)
    required_cols = {
        "pair_id",
        "extracted_cid",
        "study_reference_id",
        "extracted_digit_len",
        "protocol_digit_len",
        "same_format_flag",
        "author_surname_overlap",
        "title_token_set",
        "previous_n_discrepant",
        "disposition",
        "audit_notes",
    }
    assert audit_rows, "tier1b_collision_audit.csv must not be empty"
    assert required_cols.issubset(audit_rows[0].keys())

    # All 62 previously flagged pairs must be explicitly accounted for (59 removed + 3 same-format valid)
    removed_rows = [
        r for r in audit_rows if r["disposition"] == "removed_cross_format_collision"
    ]
    retained_same_valid = [
        r for r in audit_rows if r["disposition"] == "retained_same_format_valid"
    ]
    flagged_rows = [
        r for r in audit_rows if str(r.get("previous_n_discrepant", "")).strip() not in {"", "0", "1", "2", "3", "4"}
        and int(float(r["previous_n_discrepant"])) >= 5
    ]
    assert len(removed_rows) == 59, f"Expected 59 removed collisions, got {len(removed_rows)}"
    assert len(retained_same_valid) >= 3
    assert len(flagged_rows) == 62, f"Expected all 62 flagged pairs audited, got {len(flagged_rows)}"

    # Known 3 same-format valid pairs retained
    retained_refs = {r["study_reference_id"] for r in retained_same_valid}
    for ref in ("15_246", "18_159", "20_014"):
        assert ref in retained_refs

    # Known 20_177R / 20_000177 collision pairs removed
    removed_pair_ids = {r["pair_id"] for r in removed_rows}
    assert any("20_000177" in pid for pid in removed_pair_ids)

    # Automated invariant on 100% of Tier 1B pairs in linkage_pairs.csv and linkage_pairs_unified.csv
    for dataset_path in (pairs_path, unified_path):
        rows = read_csv_records(dataset_path)
        tier1b_rows = [r for r in rows if r.get("match_tier") == "Tier 1B"]
        assert tier1b_rows, f"Expected Tier 1B rows in {dataset_path.name}"

        for row in tier1b_rows:
            assert row["pair_id"] not in removed_pair_ids, (
                f"Removed collision pair_id leaked into {dataset_path.name}: {row['pair_id']}"
            )
            fmt_proto = protocol_id_digit_format(row["study_reference_id"])
            # Also verify using extracted_cid if present in rationale or format parity
            auth_ov = int(float(row["author_surname_overlap"] or 0))
            t_set = float(row["title_token_set"] or 0.0)
            # Check audit table or direct format parity
            matching_audit = [a for a in audit_rows if a["pair_id"] == row["pair_id"]]
            if matching_audit:
                same_fmt = _parse_bool(matching_audit[0]["same_format_flag"])
            else:
                # Reconstruct from match_rationale "(cid <-> proto, base=...)" when present
                same_fmt = True
                rationale = row.get("match_rationale", "")
                if "<->" in rationale:
                    cid_part = rationale.split("<->", 1)[0].split("(")[-1].strip()
                    fmt_cid = protocol_id_digit_format(cid_part)
                    same_fmt = (fmt_cid is not None and fmt_proto is not None and fmt_cid == fmt_proto)
            assert same_fmt or auth_ov >= 1 or t_set >= 80.0, (
                f"Uncorroborated cross-format Tier 1B pair in {dataset_path.name}: {row['pair_id']}"
            )

    # Verify all 3 missed internal links recovered in both linkage_pairs.csv and linkage_pairs_unified.csv
    for dataset_path in (pairs_path, unified_path):
        linked_refs = {r["study_reference_id"] for r in read_csv_records(dataset_path)}
        for recovered_ref in ("19_144", "18_291", "18_060"):
            assert recovered_ref in linked_refs, (
                f"Expected recovered internal protocol {recovered_ref} in {dataset_path.name}"
            )
