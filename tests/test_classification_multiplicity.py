"""Tests for R3 publication content-type classification and R4 multiplicity-aware adherence."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from cprd_adherence.adherence import (
    DOMAIN_SET,
    compute_protocol_union_adherence,
)
from cprd_adherence.classification import (
    PUBLICATION_CONTENT_TYPES,
    classify_publication,
)
from cprd_adherence.config import read_csv_records, read_json, read_jsonl

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
TABLES_DIR = PROJECT_ROOT / "outputs" / "tables"

DRIFT_CLASSES = frozenset(
    {
        "aligned_complete",
        "preparatory_or_substudy",
        "true_protocol_drift",
        "unverifiable_insufficient_text",
    }
)
PROTOCOL_DRIFT_STATUSES = frozenset(
    {
        "aligned",
        "partially_aligned_or_substudy",
        "true_protocol_drift",
        "unverifiable",
    }
)


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in {"true", "1", "yes"}


def _unwrap_classification(res: Any) -> dict[str, Any]:
    if isinstance(res, dict):
        return res
    return {
        "publication_content_type": getattr(res, "publication_content_type"),
        "is_results_publication": getattr(res, "is_results_publication"),
        "include_in_linkage": getattr(res, "include_in_linkage"),
    }


# ---------------------------------------------------------------------------
# Unit Tests: classify_publication() (R3 Taxonomy + Disambiguation)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("record", "expected_type", "expected_results", "expected_include"),
    [
        # 1. Original research
        (
            {
                "title": "Statin therapy and cardiovascular mortality in England: a CPRD cohort study",
                "doi": "10.1136/bmj-2023-075001",
                "journal": "BMJ",
                "enriched_abstract": "Methods: Retrospective cohort of 120,450 patients in CPRD Aurum. Results: HR 0.82 (95% CI 0.76 to 0.89).",
                "pub_type": "Journal Article",
            },
            "original_research",
            True,
            True,
        ),
        # 2. HTA / NIHR empirical report via 10.3310/ DOI
        (
            {
                "title": "Clinical and cost-effectiveness of antihypertensive monitoring in primary care",
                "doi": "10.3310/hta25100",
                "journal": "Health Technology Assessment",
                "enriched_abstract": "Methods: Cohort analysis of 45,000 CPRD patients. Results: ICER £12,400 per QALY.",
                "pub_type": "Journal Article",
            },
            "hta_nihr_report",
            True,
            True,
        ),
        # 3. HTA / NIHR bare placeholder lacking study title/content (bibcite_id=7620 pattern)
        (
            {
                "bibcite_id": "7620",
                "title": "Health Technology Assessment",
                "doi": "",
                "journal": "Health Technology Assessment",
                "enriched_abstract": "",
                "pub_type": "",
            },
            "hta_nihr_report",
            True,
            False,
        ),
        # 4. Published protocol
        (
            {
                "title": "Anticoagulant prescribing and bleeding risk in atrial fibrillation: a study protocol",
                "doi": "10.1136/bmjopen-2022-061234",
                "journal": "BMJ Open",
                "enriched_abstract": "Introduction: We describe the protocol for an observational cohort study in CPRD Aurum. Ethics and dissemination: Approved by ISAC.",
                "pub_type": "Study Protocol",
            },
            "published_protocol",
            False,
            False,
        ),
        # 5. Disambiguation: empirical study mentioning "treatment protocol" / "adherence to protocol"
        (
            {
                "title": "Adherence to treatment protocol and survival in acute myeloid leukaemia: a CPRD cohort",
                "doi": "10.1002/pds.5432",
                "journal": "Pharmacoepidemiol Drug Saf",
                "enriched_abstract": "Methods: We included 8,420 patients under a cascade-testing protocol and protocolized monitoring. Results: Adjusted HR 0.74 (95% CI 0.65 to 0.84).",
                "pub_type": "Journal Article",
            },
            "original_research",
            True,
            True,
        ),
        # 6. Preprint (medRxiv 10.1101/)
        (
            {
                "title": "COVID-19 vaccine effectiveness in UK primary care: a cohort study",
                "doi": "10.1101/2021.05.10.21256900",
                "journal": "medRxiv",
                "enriched_abstract": "Background: Preprint evaluating vaccine effectiveness in CPRD.",
                "pub_type": "Preprint",
            },
            "preprint",
            False,
            False,
        ),
        # 7. Letter / Comment / Editorial
        (
            {
                "title": "Re: Statin therapy and muscle symptoms in primary care",
                "doi": "10.1136/bmj.p1234",
                "journal": "BMJ",
                "enriched_abstract": "Authors' reply to correspondence on our earlier CPRD study.",
                "pub_type": "Letter",
            },
            "letter_comment_editorial",
            False,
            False,
        ),
        # 8. Guard against false-positive letter classification on empirical "response" / "letter intervention" RCT
        (
            {
                "title": "A mailed letter intervention to increase bowel screening uptake in primary care: randomised trial",
                "doi": "10.1016/j.ypmed.2021.106500",
                "journal": "Preventive Medicine",
                "enriched_abstract": "Methods: 15,000 adults randomised. Results: Treatment response rate increased by 6.2% (95% CI 4.1% to 8.3%).",
                "pub_type": "Journal Article",
            },
            "original_research",
            True,
            True,
        ),
        # 9. Erratum / Corrigendum
        (
            {
                "title": "Erratum: Clinical Impact and Healthcare Resource Utilization Associated with Early versus Late COPD Diagnosis [Corrigendum]",
                "doi": "10.2147/copd.s286368",
                "journal": "Int J Chron Obstruct Pulmon Dis",
                "enriched_abstract": "This corrects the article published in 2020.",
                "pub_type": "Published Erratum",
            },
            "erratum_corrigendum",
            False,
            False,
        ),
        # 10. Conference poster / abstract supplement
        (
            {
                "title": "Posters",
                "doi": "",
                "journal": "FEBS Open Bio",
                "enriched_abstract": "Poster abstracts from the annual congress.",
                "pub_type": "Meeting Abstract",
            },
            "conference_poster_abstract",
            False,
            False,
        ),
        # 11. OpenAlex type="conference-abstract" (e.g. Value in Health supplement abstract)
        (
            {
                "title": "Real-world persistence of biologic therapies in UK primary care",
                "doi": "10.1016/j.jval.2020.08.656",
                "journal": "Value in Health",
                "enriched_abstract": "Objectives: Evaluate persistence in CPRD.",
                "pub_type": "conference-abstract",
            },
            "conference_poster_abstract",
            False,
            False,
        ),
    ],
)
def test_classify_publication_taxonomy_and_disambiguation(
    record: dict[str, Any],
    expected_type: str,
    expected_results: bool,
    expected_include: bool,
) -> None:
    out = _unwrap_classification(classify_publication(record))
    assert out["publication_content_type"] in PUBLICATION_CONTENT_TYPES
    assert out["publication_content_type"] == expected_type
    assert _parse_bool(out["is_results_publication"]) is expected_results
    assert _parse_bool(out["include_in_linkage"]) is expected_include


# ---------------------------------------------------------------------------
# Unit Tests: compute_protocol_union_adherence() & Drift Classification
# ---------------------------------------------------------------------------


def test_protocol_union_adherence_umbrella_partitioning_and_invariants() -> None:
    # Umbrella protocol 20_095 partitioned across 2 complementary papers:
    # Paper 1 covers outcomes/exposures A (D1-D4 aligned, D5 partially_aligned -> overall partially_aligned, substudy)
    # Paper 2 covers remaining outcomes (D5 aligned, D1 partially_aligned -> overall partially_aligned, substudy)
    # Union across domains achieves aligned on D1-D6 -> union_overall_adherence='aligned', while worst='partially_aligned'
    umbrella_pairs = [
        {
            "pair_id": "p1__20_095__EXT_aaa",
            "study_slug": "p1",
            "study_reference_id": "20_095",
            "adjudicated_d1": "aligned",
            "adjudicated_d2": "aligned",
            "adjudicated_d3": "aligned",
            "adjudicated_d4": "aligned",
            "adjudicated_d5": "partially_aligned",
            "adjudicated_d6": "aligned",
            "adjudicated_overall": "partially_aligned",
            "drift_classification": "preparatory_or_substudy",
            "link_origin": "external_epmc",
        },
        {
            "pair_id": "p2__20_095__EXT_bbb",
            "study_slug": "p2",
            "study_reference_id": "20_095",
            "adjudicated_d1": "partially_aligned",
            "adjudicated_d2": "aligned",
            "adjudicated_d3": "aligned",
            "adjudicated_d4": "aligned",
            "adjudicated_d5": "aligned",
            "adjudicated_d6": "aligned",
            "adjudicated_overall": "partially_aligned",
            "drift_classification": "preparatory_or_substudy",
            "link_origin": "external_epmc",
        },
    ]
    res_umbrella = compute_protocol_union_adherence(umbrella_pairs)
    assert res_umbrella["union_overall_adherence"] == "aligned"
    assert res_umbrella["worst_overall_adherence"] == "partially_aligned"
    assert res_umbrella["protocol_drift_status"] == "partially_aligned_or_substudy"

    # Multi-paper protocol where one paper has a discrepant domain on D5 and another paper covers D5 aligned:
    # union_overall_adherence == 'aligned' (never worse than worst_overall_adherence == 'discrepant')
    split_disc_pairs = [
        {
            "pair_id": "p3__19_100__101",
            "study_slug": "p3",
            "study_reference_id": "19_100",
            "adjudicated_d1": "aligned",
            "adjudicated_d2": "aligned",
            "adjudicated_d3": "aligned",
            "adjudicated_d4": "aligned",
            "adjudicated_d5": "discrepant",
            "adjudicated_d6": "aligned",
            "adjudicated_overall": "discrepant",
            "drift_classification": "preparatory_or_substudy",
            "link_origin": "internal_existing",
        },
        {
            "pair_id": "p3__19_100__102",
            "study_slug": "p3",
            "study_reference_id": "19_100",
            "adjudicated_d1": "aligned",
            "adjudicated_d2": "aligned",
            "adjudicated_d3": "aligned",
            "adjudicated_d4": "aligned",
            "adjudicated_d5": "aligned",
            "adjudicated_d6": "aligned",
            "adjudicated_overall": "aligned",
            "drift_classification": "aligned_complete",
            "link_origin": "internal_existing",
        },
    ]
    res_split = compute_protocol_union_adherence(split_disc_pairs)
    assert res_split["worst_overall_adherence"] == "discrepant"
    assert res_split["union_overall_adherence"] == "aligned"
    assert res_split["protocol_drift_status"] == "partially_aligned_or_substudy"

    # Multi-paper protocol with genuine drift on a shared domain (neither paper aligns D2)
    true_drift_pairs = [
        {
            "pair_id": "p4__18_200__201",
            "study_slug": "p4",
            "study_reference_id": "18_200",
            "adjudicated_d1": "aligned",
            "adjudicated_d2": "discrepant",
            "adjudicated_d3": "aligned",
            "adjudicated_d4": "aligned",
            "adjudicated_d5": "aligned",
            "adjudicated_d6": "aligned",
            "adjudicated_overall": "discrepant",
            "drift_classification": "true_protocol_drift",
            "link_origin": "internal_existing",
        },
        {
            "pair_id": "p4__18_200__202",
            "study_slug": "p4",
            "study_reference_id": "18_200",
            "adjudicated_d1": "aligned",
            "adjudicated_d2": "discrepant",
            "adjudicated_d3": "aligned",
            "adjudicated_d4": "aligned",
            "adjudicated_d5": "aligned",
            "adjudicated_d6": "aligned",
            "adjudicated_overall": "discrepant",
            "drift_classification": "true_protocol_drift",
            "link_origin": "internal_existing",
        },
    ]
    res_drift = compute_protocol_union_adherence(true_drift_pairs)
    assert res_drift["union_overall_adherence"] == "discrepant"
    assert res_drift["worst_overall_adherence"] == "discrepant"
    assert res_drift["protocol_drift_status"] == "true_protocol_drift"

    # Invariant: union discrepancy can never occur without worst_overall_adherence == 'discrepant'
    for result in (res_umbrella, res_split, res_drift):
        if result["union_overall_adherence"] == "discrepant":
            assert result["worst_overall_adherence"] == "discrepant"


# ---------------------------------------------------------------------------
# Real-Artifact Acceptance Checks (Gate 1 Enforced)
# ---------------------------------------------------------------------------


def test_real_bibliography_classified_and_non_results_counts() -> None:
    cls_path = PROCESSED_DIR / "bibliography_classified.csv"
    bib_path = PROCESSED_DIR / "cprd_bibliography.csv"
    assert cls_path.is_file(), f"Missing bibliography_classified.csv: {cls_path}"

    cls_rows = read_csv_records(cls_path)
    bib_rows = read_csv_records(bib_path)
    assert len(cls_rows) == len(bib_rows) == 3824

    counts: dict[str, int] = {}
    for row in cls_rows:
        ctype = row.get("publication_content_type", "").strip()
        assert ctype in PUBLICATION_CONTENT_TYPES, f"Invalid content type {ctype!r}"
        counts[ctype] = counts.get(ctype, 0) + 1

    # R3 requirements: non-results items explicitly tagged
    assert counts.get("original_research", 0) > 3000
    assert counts.get("published_protocol", 0) >= 20
    assert counts.get("preprint", 0) >= 2
    assert counts.get("letter_comment_editorial", 0) >= 5
    assert counts.get("hta_nihr_report", 0) >= 5


def test_real_adherence_reconciled_anti_stubbing_and_drift_classification() -> None:
    reconciled_path = PROCESSED_DIR / "adherence_reconciled.csv"
    review_path = PROCESSED_DIR / "adherence_independent_review.csv"
    disagreements_path = PROCESSED_DIR / "adherence_disagreements.jsonl"
    summary_path = TABLES_DIR / "adherence_summary.json"

    assert reconciled_path.is_file()
    assert review_path.is_file()
    assert summary_path.is_file()

    rec_rows = read_csv_records(reconciled_path)
    assert rec_rows, "adherence_reconciled.csv must not be empty"

    placeholder_re = re.compile(r"^(?:todo|tbd|stub|placeholder|n/a|none|auto|pending)\b", re.IGNORECASE)
    for row in rec_rows:
        ov = row.get("adjudicated_overall", "").strip()
        assert ov in DOMAIN_SET, f"{row['pair_id']}: invalid adjudicated_overall {ov!r}"

        drift = row.get("drift_classification", "").strip()
        assert drift in DRIFT_CLASSES, f"{row['pair_id']}: invalid drift_classification {drift!r}"

        ctype = row.get("publication_content_type", "").strip()
        assert ctype in PUBLICATION_CONTENT_TYPES, f"{row['pair_id']}: invalid publication_content_type {ctype!r}"

        # Consistency between adjudicated_overall and drift_classification
        if ov == "unverifiable":
            assert drift == "unverifiable_insufficient_text"
        elif ov == "aligned":
            assert drift in {"aligned_complete", "preparatory_or_substudy"}
        else:
            assert drift in {"preparatory_or_substudy", "true_protocol_drift"}

        # Anti-stubbing check: every primary_rationale must be non-empty, substantive, and not placeholder
        rationale = (row.get("primary_rationale") or "").strip()
        assert len(rationale) >= 20, f"{row['pair_id']}: suspiciously short primary_rationale={rationale!r}"
        assert not placeholder_re.match(rationale), f"{row['pair_id']}: placeholder rationale={rationale!r}"

    # Zero unresolved disagreements
    assert len(read_jsonl(disagreements_path)) == 0
    summary = read_json(summary_path)
    assert summary["scope"]["unresolved_disagreement_pairs_count"] == 0

    # Blinded independent review: 53 valid baseline (6 Tier 1B collisions + 18_036__8311 dropped) + 30 refresh >= 83
    rev_rows = read_csv_records(review_path)
    assert len(rev_rows) >= 83, f"Expected >= 83 reviewed pairs (53 valid baseline + 30 new), got {len(rev_rows)}"


def test_real_protocol_adherence_summary_parity_and_union_invariant() -> None:
    proto_sum_path = PROCESSED_DIR / "protocol_adherence_summary.csv"
    reconciled_path = PROCESSED_DIR / "adherence_reconciled.csv"
    unified_path = PROCESSED_DIR / "linkage_pairs_unified.csv"

    assert proto_sum_path.is_file(), f"Missing protocol_adherence_summary.csv: {proto_sum_path}"

    proto_rows = read_csv_records(proto_sum_path)
    rec_rows = read_csv_records(reconciled_path)
    unified_rows = read_csv_records(unified_path)

    primary_rec = [
        r
        for r in rec_rows
        if r.get("study_type", "").strip().lower() == "protocol"
        and _parse_bool(r.get("include_in_primary_adherence", True))
    ]
    primary_unified = [
        r
        for r in unified_rows
        if _parse_bool(r.get("include_in_primary_adherence", True))
        and r.get("match_tier") in {"Tier 1A", "Tier 1B", "Tier 2A", "Tier 2B"}
    ]

    expected_proto_keys = {(r["study_slug"], r["study_reference_id"]) for r in primary_rec}
    unified_proto_keys = {(r["study_slug"], r["study_reference_id"]) for r in primary_unified}
    summary_proto_keys = {(r["study_slug"], r["study_reference_id"]) for r in proto_rows}

    assert len(summary_proto_keys) == len(proto_rows), "Duplicate (study_slug, study_reference_id) keys"
    assert summary_proto_keys == expected_proto_keys
    assert summary_proto_keys == unified_proto_keys

    # Union discrepancy rate/count <= worst-pair discrepancy rate/count invariant
    union_disc = sum(1 for r in proto_rows if r["union_overall_adherence"] == "discrepant")
    worst_disc = sum(1 for r in proto_rows if r["worst_overall_adherence"] == "discrepant")
    assert union_disc <= worst_disc
    for r in proto_rows:
        assert r["union_overall_adherence"] in DOMAIN_SET
        assert r["worst_overall_adherence"] in DOMAIN_SET
        assert r["protocol_drift_status"] in PROTOCOL_DRIFT_STATUSES
        if r["union_overall_adherence"] == "discrepant":
            assert r["worst_overall_adherence"] == "discrepant"
