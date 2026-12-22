"""Automated verification tests for the 5-tier linkage cascade and stratified audit scoring."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from cprd_adherence.audit import (
    LINKAGE_AUDIT_SAMPLE_COLUMNS,
    STRATUM_A,
    STRATUM_B,
    STRATUM_C,
    STRATUM_D,
    prepare_audit,
    score_audit,
    wilson_score_interval,
)
from cprd_adherence.config import (
    APPROVED_STUDIES_COLUMNS,
    BIBLIOGRAPHY_COLUMNS,
    read_csv_records,
    read_jsonl,
    write_csv_records,
)
from cprd_adherence.linkage import (
    compute_composite_score,
    execute_linkage_pipeline,
    extract_non_background_protocol_ids,
    institution_overlap,
    is_temporally_compatible,
    outcome_keyword_overlap,
    run_linkage_cascade,
    temporal_plausibility,
)


def _make_approved(
    ref_id: str,
    slug: str,
    title: str,
    approval_year: str,
    surnames: list[str],
    institutions: list[str] | None = None,
    health_outcomes: str = "",
    technical_summary: str = "",
    study_type: str = "Protocol",
) -> dict[str, Any]:
    return {
        "study_slug": slug,
        "detail_url": f"https://www.cprd.com/approved-studies/{slug}",
        "study_reference_id": ref_id,
        "canonical_base_id": "",
        "study_type": study_type,
        "approval_date_iso": f"{approval_year}-06-01" if approval_year else "",
        "approval_year": approval_year,
        "title": title,
        "lay_summary": title,
        "technical_summary": technical_summary or title,
        "health_outcomes": health_outcomes,
        "collaborators_raw": "",
        "chief_investigator": "",
        "corresponding_applicant": "",
        "investigator_surnames_json": json.dumps(surnames),
        "institutions_json": json.dumps(institutions or []),
        "linkages": "HES Admitted Patient Care",
        "detail_fetch_status": "ok",
        "extracted_utc": "2026-12-21T16:50:00Z",
    }


def _make_bib(
    bib_id: int,
    title: str,
    pub_year: str,
    surnames: list[str],
    topics: str = "",
    abstract: str = "",
    affiliations: list[str] | None = None,
    native_ids: list[str] | None = None,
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
        "protocol_ids_cprd_native_json": json.dumps(native_ids or []),
        "detail_fetch_status": "ok",
        "extracted_utc": "2026-12-21T16:50:00Z",
        "enriched_abstract": abstract,
        "enriched_affiliations_json": json.dumps(affiliations or []),
    }


# ---------------------------------------------------------------------------
# Temporal Guard, Institution & Outcome Overlap, Background Citation Exclusion
# ---------------------------------------------------------------------------


def test_temporal_compatibility_and_plausibility() -> None:
    assert is_temporally_compatible(2019, 2021) is False
    assert temporal_plausibility(2019, 2021) == 0.0

    # pub_year == approval_year - 1 and missing pub_year are permitted at 0.5
    assert is_temporally_compatible(2020, 2021) is True
    assert temporal_plausibility(2020, 2021) == 0.5
    assert is_temporally_compatible(None, 2021) is True
    assert temporal_plausibility(None, 2021) == 0.5

    assert temporal_plausibility(2023, 2020) == 1.0
    assert temporal_plausibility(2029, 2020) == 0.5


def test_institution_and_outcome_overlap() -> None:
    assert (
        institution_overlap(
            '["University of Oxford"]',
            '["Nuffield Department of Primary Care Health Sciences, University of Oxford"]',
        )
        == 1.0
    )
    assert institution_overlap('["University of Oxford"]', "[]") == 0.0
    assert (
        outcome_keyword_overlap(
            "Myocardial infarction; ischaemic stroke; mortality",
            "Cohort study assessing myocardial infarction and stroke events",
        )
        >= 3
    )


def test_background_only_protocol_id_excluded() -> None:
    bib = _make_bib(
        501,
        "New diabetes outcomes study",
        "2023",
        ["smith"],
        abstract=(
            "Based on an earlier study (ISAC protocol 16_010), we evaluated new prescriptions. "
            "This study was approved by ISAC protocol 21_000456."
        ),
    )
    ids = extract_non_background_protocol_ids(bib)
    assert "21_000456" in ids
    assert "16_010" not in ids


# ---------------------------------------------------------------------------
# Five-Tier Linkage Cascade Rules
# ---------------------------------------------------------------------------


def test_five_tier_cascade_temporal_rejection_one_to_many_tie_and_tier3() -> None:
    approved = [
        # Tier 1A exact match target + 1-to-many pair partner
        _make_approved(
            "20_101",
            "proto-t1a",
            "Statin therapy and cardiovascular mortality in primary care",
            "2020",
            ["smith", "jones"],
            ["University of Oxford"],
        ),
        # Second protocol cited by the same paper (1-to-many Tier 1 retention)
        _make_approved(
            "21_000456",
            "proto-t1b-partner",
            "Statin adherence sensitivity extension in UK primary care",
            "2021",
            ["smith"],
            ["University of Oxford"],
        ),
        # Temporal rejection target: approved 2022, paper published 2020 (< 2021)
        _make_approved(
            "22_999",
            "proto-future-rejected",
            "Unrelated future protocol citing same ID",
            "2022",
            ["smith"],
        ),
        # Tier 2A target (no ID, high title + author overlap)
        _make_approved(
            "19_200",
            "proto-t2a",
            "Anticoagulant safety and gastrointestinal bleeding in atrial fibrillation",
            "2019",
            ["brown", "white"],
            ["University of Birmingham"],
        ),
        # Tier 2B target (near-exact title, different authors, shared institution/outcomes)
        _make_approved(
            "18_300",
            "proto-t2b",
            "Metformin prescribing and lactic acidosis incidence in type 2 diabetes",
            "2018",
            ["originalauthor"],
            ["University of Manchester"],
            health_outcomes="lactic acidosis; hospitalisation; renal failure",
        ),
        # Tier 3 borderline candidate (0.68 <= composite < 0.85, >= 1 shared surname)
        _make_approved(
            "17_400",
            "proto-t3",
            "Opioid prescribing trends in chronic non-cancer musculoskeletal pain",
            "2017",
            ["green"],
            [],
        ),
        # Two Tier 2A protocols within 0.03 composite score to trigger tie_flag=True
        _make_approved(
            "18_501",
            "proto-tie-older",
            "Proton pump inhibitor use and fracture risk in older adults",
            "2018",
            ["taylor"],
            ["LSHTM"],
        ),
        _make_approved(
            "20_502",
            "proto-tie-closer",
            "Proton pump inhibitor use and fracture risk in older adults",
            "2020",
            ["taylor"],
            ["LSHTM"],
        ),
    ]

    bibs = [
        # Bib 1: cites 20_101 (Tier 1A), 21_456 (Tier 1B zero-pad match to 21_000456), and 22_999 (temporally rejected)
        _make_bib(
            1,
            "Statin therapy and cardiovascular mortality in primary care",
            "2020",
            ["smith"],
            topics="ISAC protocol 20_101; CPRD protocol 21_456; ISAC 22_999",
            affiliations=["University of Oxford"],
        ),
        # Bib 2: Tier 2A match to 19_200
        _make_bib(
            2,
            "Anticoagulant safety and gastrointestinal bleeding in atrial fibrillation: a cohort study",
            "2021",
            ["brown"],
            affiliations=["University of Birmingham"],
        ),
        # Bib 3: Tier 2B match to 18_300 with zero author overlap
        _make_bib(
            3,
            "Metformin prescribing and lactic acidosis incidence in type 2 diabetes",
            "2020",
            ["newauthor"],
            abstract="Evaluated lactic acidosis and renal failure hospitalisation.",
            affiliations=["University of Manchester"],
        ),
        # Bib 4: Tier 3 borderline candidate against 17_400
        _make_bib(
            4,
            "Opioid prescribing trends in chronic pain and long term analgesia",
            "2020",
            ["green"],
        ),
        # Bib 5: Tie within 0.03 between 18_501 (2018) and 20_502 (2020); pub_year=2021 is closer to 2020
        _make_bib(
            5,
            "Proton pump inhibitor use and fracture risk in older adults",
            "2021",
            ["taylor"],
            affiliations=["LSHTM"],
        ),
    ]

    # Sanity-check Tier 3 composite score falls in [0.68, 0.85)
    t3_comp = compute_composite_score(76.0, 1, 1, 0.0, 1.0)
    assert 0.68 <= t3_comp < 0.85

    pairs, tier3, proto_sum, bib_sum = run_linkage_cascade(approved, bibs)

    pair_lookup = {(p["study_reference_id"], p["bibcite_id"]): p for p in pairs}

    # Bib 1 retains BOTH Tier 1A (20_101) and Tier 1B (21_000456) and excludes 22_999 (pub_year 2020 < 2022 - 1)
    assert pair_lookup[("20_101", "1")]["match_tier"] == "Tier 1A"
    assert pair_lookup[("21_000456", "1")]["match_tier"] == "Tier 1B"
    assert ("22_999", "1") not in pair_lookup

    # Tier 2A
    assert pair_lookup[("19_200", "2")]["match_tier"] == "Tier 2A"

    # Tier 2B without author overlap
    t2b = pair_lookup[("18_300", "3")]
    assert t2b["match_tier"] == "Tier 2B"
    assert t2b["author_surname_overlap"] == 0
    assert "no_author_overlap" in t2b["match_rationale"]

    # Tier 3 separated from linkage_pairs and marked unlinked in summaries
    assert all(p["bibcite_id"] != "4" for p in pairs)
    assert any(c["study_reference_id"] == "17_400" and c["bibcite_id"] == "4" and c["match_tier"] == "Tier 3" for c in tier3)
    proto_by_ref = {r["study_reference_id"]: r for r in proto_sum}
    bib_by_id = {r["bibcite_id"]: r for r in bib_sum}
    assert proto_by_ref["17_400"]["is_linked"] is False
    assert bib_by_id["4"]["is_linked"] is False

    # Tie within 0.03 selects closer approval_year (2020 vs 2018 for pub_year=2021) and sets tie_flag=True
    bib5_pairs = [p for p in pairs if p["bibcite_id"] == "5"]
    assert len(bib5_pairs) == 1
    assert bib5_pairs[0]["study_reference_id"] == "20_502"
    assert bib5_pairs[0]["tie_flag"] is True


# ---------------------------------------------------------------------------
# Stratified Audit: prepare-audit & score-audit (Wilson CIs + IPW)
# ---------------------------------------------------------------------------


def test_prepare_and_score_audit_wilson_and_ipw(tmp_path: Path) -> None:
    proc_dir = tmp_path / "data" / "processed"
    tables_dir = tmp_path / "outputs" / "tables"
    proc_dir.mkdir(parents=True, exist_ok=True)
    tables_dir.mkdir(parents=True, exist_ok=True)

    approved = [
        _make_approved("20_001", "s-1", "Statin mortality cohort", "2020", ["smith"]),
        _make_approved("20_002", "s-2", "Aspirin bleeding cohort", "2020", ["jones"]),
        _make_approved("19_003", "s-3", "Metformin renal cohort", "2019", ["brown"]),
        _make_approved("18_004", "s-4", "Insulin fracture cohort", "2018", ["clark"]),
        # Unmatched mature 2015-2022 studies -> Stratum C
        _make_approved("17_005", "s-5", "Unmatched epilepsy cohort", "2017", ["adams"]),
        _make_approved("16_006", "s-6", "Unmatched asthma cohort", "2016", ["baker"]),
    ]
    bibs = [
        _make_bib(1, "Statin mortality cohort", "2022", ["smith"], topics="ISAC 20_001"),
        _make_bib(2, "Aspirin bleeding cohort", "2022", ["jones"], topics="ISAC 20_002"),
        _make_bib(3, "Metformin renal cohort", "2021", ["brown"]),
        _make_bib(4, "Insulin fracture cohort", "2020", ["clark"]),
        # Unmatched >= 2016 -> Stratum D
        _make_bib(5, "Unlinked dermatology study", "2021", ["zhao"]),
        _make_bib(6, "Unlinked ophthalmology study", "2022", ["patel"]),
    ]

    bib_cols = BIBLIOGRAPHY_COLUMNS + ["enriched_abstract", "enriched_affiliations_json"]
    write_csv_records(proc_dir / "cprd_approved_studies.csv", approved, APPROVED_STUDIES_COLUMNS)
    write_csv_records(proc_dir / "bibliography_enriched.csv", bibs, bib_cols)

    pipe_res = execute_linkage_pipeline(
        approved_studies_path=proc_dir / "cprd_approved_studies.csv",
        bibliography_path=proc_dir / "bibliography_enriched.csv",
        output_dir=proc_dir,
    )
    assert pipe_res["linkage_pairs_total"] == 4

    prep = prepare_audit(seed=42, processed_dir=proc_dir)
    assert prep["sample_counts"][STRATUM_A] == 2
    assert prep["sample_counts"][STRATUM_B] == 2
    assert prep["sample_counts"][STRATUM_C] == 2
    assert prep["sample_counts"][STRATUM_D] == 2
    assert prep["total_sampled"] == 8

    packets = read_jsonl(proc_dir / "linkage_audit_packets.jsonl")
    assert len(packets) == 8
    for pkt in packets:
        if pkt["audit_stratum"] in {STRATUM_A, STRATUM_B}:
            # Internal tie-break/tier metadata must not leak into packets
            assert "auto_tier" not in pkt
            assert "composite_score" not in pkt
            assert "tie_flag" not in pkt
            assert "match_rationale" not in pkt
        else:
            assert "top_10_candidates" in pkt

    sample_rows = read_csv_records(proc_dir / "linkage_audit_sample.csv")
    assert len(sample_rows) == 8
    assert all(r["audit_label"] == "" for r in sample_rows)

    # Populate adjudicated audit labels:
    # Stratum A: 2/2 true_match (0% FP); Stratum B: 1 true_match + 1 false_positive (50% FP)
    # Stratum C: 2/2 confirmed_unmatched (0% FN); Stratum D: 1 confirmed_unmatched + 1 missed_match_fn (50% FN)
    b_seen = 0
    d_seen = 0
    for row in sample_rows:
        st = row["audit_stratum"]
        if st == STRATUM_A:
            row["audit_label"] = "true_match"
            row["is_false_positive"] = "False"
            row["is_false_negative"] = "False"
        elif st == STRATUM_B:
            b_seen += 1
            is_fp = b_seen == 1
            row["audit_label"] = "false_positive" if is_fp else "true_match"
            row["is_false_positive"] = str(is_fp)
            row["is_false_negative"] = "False"
        elif st == STRATUM_C:
            row["audit_label"] = "confirmed_unmatched"
            row["is_false_positive"] = "False"
            row["is_false_negative"] = "False"
        elif st == STRATUM_D:
            d_seen += 1
            is_fn = d_seen == 1
            row["audit_label"] = "missed_match_fn" if is_fn else "confirmed_unmatched"
            row["is_false_positive"] = "False"
            row["is_false_negative"] = str(is_fn)

    write_csv_records(proc_dir / "linkage_audit_sample.csv", sample_rows, LINKAGE_AUDIT_SAMPLE_COLUMNS)

    metrics = score_audit(
        seed=42,
        bootstrap_n=200,
        audit_csv_path=proc_dir / "linkage_audit_sample.csv",
        output_path=tables_dir / "linkage_metrics.json",
        processed_dir=proc_dir,
    )
    assert (tables_dir / "linkage_metrics.json").is_file()

    # Check Wilson CIs match wilson_score_interval directly
    st_b = metrics["strata"][STRATUM_B]
    assert st_b["fp_rate"] == pytest.approx(0.5)
    exp_lo, exp_hi = wilson_score_interval(1, 2)
    assert st_b["fp_rate_wilson_ci_95"] == [exp_lo, exp_hi]

    # Check IPW precision & recall
    ipw = metrics["ipw_summary"]
    # N_A=2 (prec=1.0), N_B=2 (prec=0.5) -> IPW precision = 0.75
    assert ipw["overall_precision"] == pytest.approx(0.75)
    assert ipw["overall_fp_rate"] == pytest.approx(0.25)
    assert len(ipw["overall_precision_ci_95"]) == 2
    assert ipw["overall_recall"] is not None
    assert 0.0 < ipw["overall_recall"] < 1.0
    assert len(ipw["overall_recall_ci_95"]) == 2


def test_score_audit_rejects_stratum_ab_paired_id_drift(tmp_path: Path) -> None:
    """Regression test: score_audit must reject Strata A/B rows whose paired_id drifted from linkage_audit_packets.jsonl."""
    proc_dir = tmp_path / "data" / "processed"
    tables_dir = tmp_path / "outputs" / "tables"
    proc_dir.mkdir(parents=True, exist_ok=True)
    tables_dir.mkdir(parents=True, exist_ok=True)

    approved = [
        _make_approved("20_001", "s-1", "Statin mortality cohort", "2020", ["smith"]),
        _make_approved("19_003", "s-3", "Metformin renal cohort", "2019", ["brown"]),
    ]
    bibs = [
        _make_bib(1, "Statin mortality cohort", "2022", ["smith"], topics="ISAC 20_001"),
        _make_bib(2, "Statin secondary paper", "2023", ["smith"], topics="ISAC 20_001"),
        _make_bib(3, "Metformin renal cohort", "2021", ["brown"]),
    ]
    bib_cols = BIBLIOGRAPHY_COLUMNS + ["enriched_abstract", "enriched_affiliations_json"]
    write_csv_records(proc_dir / "cprd_approved_studies.csv", approved, APPROVED_STUDIES_COLUMNS)
    write_csv_records(proc_dir / "bibliography_enriched.csv", bibs, bib_cols)

    execute_linkage_pipeline(
        approved_studies_path=proc_dir / "cprd_approved_studies.csv",
        bibliography_path=proc_dir / "bibliography_enriched.csv",
        output_dir=proc_dir,
    )
    prepare_audit(seed=42, processed_dir=proc_dir)

    sample_rows = read_csv_records(proc_dir / "linkage_audit_sample.csv")
    mutated = False
    for row in sample_rows:
        if row["audit_stratum"] == STRATUM_A and not mutated:
            row["paired_id"] = "999999"  # Drift from sampled packet paired_id
            row["audit_label"] = "true_match"
            row["is_false_positive"] = "False"
            row["is_false_negative"] = "False"
            mutated = True
        else:
            row["audit_label"] = "true_match"
            row["is_false_positive"] = "False"
            row["is_false_negative"] = "False"
    assert mutated
    write_csv_records(proc_dir / "linkage_audit_sample.csv", sample_rows, LINKAGE_AUDIT_SAMPLE_COLUMNS)

    with pytest.raises(ValueError, match="paired_id|packet"):
        score_audit(
            seed=42,
            bootstrap_n=50,
            audit_csv_path=proc_dir / "linkage_audit_sample.csv",
            output_path=tables_dir / "linkage_metrics.json",
            processed_dir=proc_dir,
        )

