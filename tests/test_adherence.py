"""Automated verification tests for the 6-domain adherence rubric, blinded review, and kappa reconciliation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from cprd_adherence.adherence import (
    ADHERENCE_REVIEW_COLUMNS,
    ADHERENCE_SCORES_COLUMNS,
    DOMAIN_VALUES,
    compute_cohens_kappa,
    compute_overall_adherence,
    compute_quadratic_weighted_kappa,
    determine_evidence_depth,
    prepare_primary,
    prepare_review,
    reconcile,
    validate_domain_value,
    validate_primary,
)
from cprd_adherence.config import (
    APPROVED_STUDIES_COLUMNS,
    BIBLIOGRAPHY_COLUMNS,
    read_csv_records,
    read_jsonl,
    write_csv_records,
    write_jsonl,
)
from cprd_adherence.linkage import LINKAGE_PAIR_COLUMNS


# ---------------------------------------------------------------------------
# D1-D6 Enum Validation & SPEC §5.3 Overall Adherence Precedence
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("val", DOMAIN_VALUES)
def test_validate_domain_value_accepts_strict_enum(val: str) -> None:
    assert validate_domain_value(val, "d1") == val


@pytest.mark.parametrize("bad_val", ["", "partial", "ALIGNED", "yes", "na", "unknown"])
def test_validate_domain_value_rejects_invalid_enum(bad_val: str) -> None:
    with pytest.raises(ValueError, match="Invalid"):
        validate_domain_value(bad_val, "d1")


@pytest.mark.parametrize(
    ("domains", "expected_overall", "expected_eval"),
    [
        # Precedence 1: discrepant overrides even when n_evaluable == 1
        (
            ("unverifiable", "discrepant", "unverifiable", "unverifiable", "unverifiable", "unverifiable"),
            "discrepant",
            1,
        ),
        # Discrepant overrides partially_aligned and aligned
        (
            ("aligned", "partially_aligned", "discrepant", "aligned", "aligned", "aligned"),
            "discrepant",
            6,
        ),
        # Precedence 2: n_evaluable < 2 without discrepant -> unverifiable
        (
            ("aligned", "unverifiable", "unverifiable", "unverifiable", "unverifiable", "unverifiable"),
            "unverifiable",
            1,
        ),
        (
            ("partially_aligned", "unverifiable", "unverifiable", "unverifiable", "unverifiable", "unverifiable"),
            "unverifiable",
            1,
        ),
        (
            ("unverifiable", "unverifiable", "unverifiable", "unverifiable", "unverifiable", "unverifiable"),
            "unverifiable",
            0,
        ),
        # Precedence 3: any partially_aligned with n_evaluable >= 2 -> partially_aligned
        (
            ("aligned", "partially_aligned", "unverifiable", "unverifiable", "unverifiable", "unverifiable"),
            "partially_aligned",
            2,
        ),
        # Precedence 4: all evaluable aligned with n_evaluable >= 2 -> aligned
        (
            ("aligned", "aligned", "unverifiable", "unverifiable", "unverifiable", "unverifiable"),
            "aligned",
            2,
        ),
        (
            ("aligned", "aligned", "aligned", "aligned", "aligned", "aligned"),
            "aligned",
            6,
        ),
    ],
)
def test_compute_overall_adherence_precedence(
    domains: tuple[str, str, str, str, str, str],
    expected_overall: str,
    expected_eval: int,
) -> None:
    overall, n_eval = compute_overall_adherence(*domains)
    assert overall == expected_overall
    assert n_eval == expected_eval


def test_determine_evidence_depth_levels() -> None:
    assert (
        determine_evidence_depth(
            {"enriched_abstract": "Abs", "enriched_oa_fulltext_available": "True"},
            {"methods_text_full": "Cox PH"},
        )
        == "full_text_oa"
    )
    assert (
        determine_evidence_depth(
            {"enriched_abstract": "Abs", "enriched_oa_fulltext_available": "False"},
            {},
        )
        == "abstract_only"
    )
    assert determine_evidence_depth({"enriched_abstract": ""}, {}) == "metadata_only"


# ---------------------------------------------------------------------------
# Cohen's Kappa (Unweighted & Quadratic-Weighted)
# ---------------------------------------------------------------------------


def test_kappa_unweighted_and_quadratic_weighted() -> None:
    y1 = ["aligned", "aligned", "partially_aligned", "discrepant", "unverifiable"]
    y2 = ["aligned", "partially_aligned", "partially_aligned", "discrepant", "unverifiable"]

    unw = compute_cohens_kappa(y1, y2)
    assert unw["n_pairs"] == 5
    assert unw["n_agree"] == 4
    assert unw["percent_agreement"] == pytest.approx(80.0)
    assert 0.5 < unw["kappa"] < 1.0

    # Quadratic-weighted kappa operates strictly on pairs where both are evaluable (excluding unverifiable)
    qwk = compute_quadratic_weighted_kappa(y1, y2)
    assert qwk["n_both_evaluable"] == 4
    assert 0.7 < qwk["weighted_kappa"] < 1.0

    # Perfect agreement
    perf = compute_cohens_kappa(["aligned", "discrepant"], ["aligned", "discrepant"])
    assert perf["kappa"] == pytest.approx(1.0)
    perf_qwk = compute_quadratic_weighted_kappa(["aligned", "discrepant"], ["aligned", "discrepant"])
    assert perf_qwk["weighted_kappa"] == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# End-to-End Stage A/B/C: prepare-primary -> prepare-review -> reconcile
# ---------------------------------------------------------------------------


def _seed_adherence_inputs(tmp_path: Path) -> tuple[Path, Path, Path]:
    proc_dir = tmp_path / "data" / "processed"
    epmc_dir = tmp_path / "data" / "raw" / "epmc"
    tables_dir = tmp_path / "outputs" / "tables"
    proc_dir.mkdir(parents=True, exist_ok=True)
    epmc_dir.mkdir(parents=True, exist_ok=True)
    tables_dir.mkdir(parents=True, exist_ok=True)

    approved = [
        {
            "study_slug": "proto-1",
            "detail_url": "https://www.cprd.com/approved-studies/proto-1",
            "study_reference_id": "20_001",
            "canonical_base_id": "20_1",
            "study_type": "Protocol",
            "approval_date_iso": "2020-01-10",
            "approval_year": "2020",
            "title": "Statin cohort",
            "lay_summary": "Lay statin cohort",
            "technical_summary": "Retrospective cohort in CPRD Aurum using Cox regression and active comparator.",
            "health_outcomes": "All-cause mortality",
            "collaborators_raw": "Prof A Smith - Chief Investigator - Accessing Data - Oxford",
            "chief_investigator": "Prof A Smith",
            "corresponding_applicant": "",
            "investigator_surnames_json": '["smith"]',
            "institutions_json": '["University of Oxford"]',
            "linkages": "HES Admitted Patient Care; ONS Death Registration Data",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
        },
        {
            "study_slug": "proto-2",
            "detail_url": "https://www.cprd.com/approved-studies/proto-2",
            "study_reference_id": "20_002",
            "canonical_base_id": "20_2",
            "study_type": "Protocol",
            "approval_date_iso": "2020-02-10",
            "approval_year": "2020",
            "title": "Metformin descriptive study",
            "lay_summary": "Lay metformin",
            "technical_summary": "Single-arm descriptive study in CPRD GOLD with no comparator.",
            "health_outcomes": "HbA1c reduction",
            "collaborators_raw": "Dr B Jones - Chief Investigator - Accessing Data - Birmingham",
            "chief_investigator": "Dr B Jones",
            "corresponding_applicant": "",
            "investigator_surnames_json": '["jones"]',
            "institutions_json": '["University of Birmingham"]',
            "linkages": "",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
        },
        {
            "study_slug": "proto-3",
            "detail_url": "https://www.cprd.com/approved-studies/proto-3",
            "study_reference_id": "15_003",
            "canonical_base_id": "15_3",
            "study_type": "Protocol",
            "approval_date_iso": "2015-05-10",
            "approval_year": "2015",
            "title": "Legacy hypertension study",
            "lay_summary": "Lay hypertension",
            "technical_summary": "Cohort study in CPRD GOLD.",
            "health_outcomes": "",
            "collaborators_raw": "Dr C Brown - Chief Investigator - Accessing Data - LSHTM",
            "chief_investigator": "Dr C Brown",
            "corresponding_applicant": "",
            "investigator_surnames_json": '["brown"]',
            "institutions_json": '["LSHTM"]',
            "linkages": "ONS Death Registration Data",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
        },
        {
            "study_slug": "feas-4",
            "detail_url": "https://www.cprd.com/approved-studies/feas-4",
            "study_reference_id": "FS_004",
            "canonical_base_id": "FS_4",
            "study_type": "Feasibility Study",
            "approval_date_iso": "2025-03-10",
            "approval_year": "2025",
            "title": "Asthma feasibility count",
            "lay_summary": "Feasibility count",
            "technical_summary": "Descriptive count in CPRD Aurum.",
            "health_outcomes": "",
            "collaborators_raw": "Dr D Patel - Chief Investigator - Accessing Data - Imperial",
            "chief_investigator": "Dr D Patel",
            "corresponding_applicant": "",
            "investigator_surnames_json": '["patel"]',
            "institutions_json": '["Imperial College London"]',
            "linkages": "",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
        },
    ]
    write_csv_records(proc_dir / "cprd_approved_studies.csv", approved, APPROVED_STUDIES_COLUMNS)

    bib_cols = BIBLIOGRAPHY_COLUMNS + [
        "enriched_source",
        "enriched_pmcid",
        "enriched_abstract",
        "enriched_authors_full",
        "enriched_affiliations_json",
        "enriched_oa_fulltext_available",
        "enriched_methods_text",
        "enriched_ethics_text",
        "enriched_protocol_ids_json",
        "all_extracted_protocol_ids_json",
        "enriched_utc",
    ]
    bib_rows = [
        {
            "bibcite_id": "101",
            "detail_url": "https://www.cprd.com/bibcite/reference/101",
            "title": "Statin cohort paper",
            "publication_year": "2022",
            "journal": "BMJ",
            "issn_isbn": "",
            "pmid": "111",
            "doi": "10.1/1",
            "authors_raw": "A Smith",
            "author_surnames_json": '["smith"]',
            "topics_raw": "20_001",
            "protocol_ids_cprd_native_json": '["20_001"]',
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
            "enriched_source": "epmc_oa",
            "enriched_pmcid": "PMC101",
            "enriched_abstract": "Retrospective cohort in CPRD Aurum using Cox regression.",
            "enriched_authors_full": "A Smith",
            "enriched_affiliations_json": '["University of Oxford"]',
            "enriched_oa_fulltext_available": "True",
            "enriched_methods_text": "CPRD Aurum linked with HES and ONS; active comparator Cox model.",
            "enriched_ethics_text": "ISAC 20_001",
            "enriched_protocol_ids_json": '["20_001"]',
            "all_extracted_protocol_ids_json": '["20_001"]',
            "enriched_utc": "2026-12-21T16:55:00Z",
        },
        {
            "bibcite_id": "102",
            "detail_url": "https://www.cprd.com/bibcite/reference/102",
            "title": "Metformin descriptive paper",
            "publication_year": "2022",
            "journal": "BMJ Open",
            "issn_isbn": "",
            "pmid": "112",
            "doi": "10.1/2",
            "authors_raw": "B Jones",
            "author_surnames_json": '["jones"]',
            "topics_raw": "20_002",
            "protocol_ids_cprd_native_json": '["20_002"]',
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
            "enriched_source": "pubmed",
            "enriched_pmcid": "",
            "enriched_abstract": "Single-arm descriptive study in CPRD GOLD evaluating HbA1c reduction.",
            "enriched_authors_full": "B Jones",
            "enriched_affiliations_json": '["University of Birmingham"]',
            "enriched_oa_fulltext_available": "False",
            "enriched_methods_text": "",
            "enriched_ethics_text": "",
            "enriched_protocol_ids_json": '["20_002"]',
            "all_extracted_protocol_ids_json": '["20_002"]',
            "enriched_utc": "2026-12-21T16:55:00Z",
        },
        {
            "bibcite_id": "103",
            "detail_url": "https://www.cprd.com/bibcite/reference/103",
            "title": "Randomised trial of antihypertensives",
            "publication_year": "2017",
            "journal": "Heart",
            "issn_isbn": "",
            "pmid": "113",
            "doi": "10.1/3",
            "authors_raw": "C Brown",
            "author_surnames_json": '["brown"]',
            "topics_raw": "15_003",
            "protocol_ids_cprd_native_json": '["15_003"]',
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
            "enriched_source": "none",
            "enriched_pmcid": "",
            "enriched_abstract": "",
            "enriched_authors_full": "C Brown",
            "enriched_affiliations_json": "[]",
            "enriched_oa_fulltext_available": "False",
            "enriched_methods_text": "",
            "enriched_ethics_text": "",
            "enriched_protocol_ids_json": '["15_003"]',
            "all_extracted_protocol_ids_json": '["15_003"]',
            "enriched_utc": "2026-12-21T16:55:00Z",
        },
        {
            "bibcite_id": "104",
            "detail_url": "https://www.cprd.com/bibcite/reference/104",
            "title": "Asthma feasibility count paper",
            "publication_year": "2026",
            "journal": "Thorax",
            "issn_isbn": "",
            "pmid": "114",
            "doi": "10.1/4",
            "authors_raw": "D Patel",
            "author_surnames_json": '["patel"]',
            "topics_raw": "FS_004",
            "protocol_ids_cprd_native_json": '["FS_004"]',
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
            "enriched_source": "pubmed",
            "enriched_pmcid": "",
            "enriched_abstract": "Descriptive count of asthma patients in CPRD Aurum.",
            "enriched_authors_full": "D Patel",
            "enriched_affiliations_json": '["Imperial College London"]',
            "enriched_oa_fulltext_available": "False",
            "enriched_methods_text": "",
            "enriched_ethics_text": "",
            "enriched_protocol_ids_json": '["FS_004"]',
            "all_extracted_protocol_ids_json": '["FS_004"]',
            "enriched_utc": "2026-12-21T16:55:00Z",
        },
    ]
    write_csv_records(proc_dir / "bibliography_enriched.csv", bib_rows, bib_cols)

    write_jsonl(
        epmc_dir / "extracted_sections.jsonl",
        [
            {
                "bibcite_id": "101",
                "methods_text_full": "CPRD Aurum linked with HES Admitted Patient Care and ONS Death Registration Data.",
                "results_text_full": "HR 0.85 (0.79 to 0.92).",
                "ethics_text_full": "Approved under ISAC 20_001.",
            }
        ],
    )

    pairs = [
        {
            "pair_id": "proto-1__20_001__101",
            "study_reference_id": "20_001",
            "study_slug": "proto-1",
            "bibcite_id": "101",
            "match_tier": "Tier 1A",
            "match_confidence": "definite",
            "composite_score": "1.0",
            "title_token_set": "95.0",
            "title_wratio": "92.0",
            "author_surname_overlap": "1",
            "matched_surnames_json": '["smith"]',
            "institution_overlap": "1.0",
            "pub_year": "2022",
            "approval_year": "2020",
            "lag_years": "2",
            "tie_flag": "False",
            "match_rationale": "Exact ID",
        },
        {
            "pair_id": "proto-2__20_002__102",
            "study_reference_id": "20_002",
            "study_slug": "proto-2",
            "bibcite_id": "102",
            "match_tier": "Tier 1A",
            "match_confidence": "definite",
            "composite_score": "1.0",
            "title_token_set": "95.0",
            "title_wratio": "92.0",
            "author_surname_overlap": "1",
            "matched_surnames_json": '["jones"]',
            "institution_overlap": "1.0",
            "pub_year": "2022",
            "approval_year": "2020",
            "lag_years": "2",
            "tie_flag": "False",
            "match_rationale": "Exact ID",
        },
        {
            "pair_id": "proto-3__15_003__103",
            "study_reference_id": "15_003",
            "study_slug": "proto-3",
            "bibcite_id": "103",
            "match_tier": "Tier 1A",
            "match_confidence": "definite",
            "composite_score": "1.0",
            "title_token_set": "50.0",
            "title_wratio": "50.0",
            "author_surname_overlap": "1",
            "matched_surnames_json": '["brown"]',
            "institution_overlap": "0.0",
            "pub_year": "2017",
            "approval_year": "2015",
            "lag_years": "2",
            "tie_flag": "False",
            "match_rationale": "Exact ID",
        },
        {
            "pair_id": "feas-4__FS_004__104",
            "study_reference_id": "FS_004",
            "study_slug": "feas-4",
            "bibcite_id": "104",
            "match_tier": "Tier 1A",
            "match_confidence": "definite",
            "composite_score": "1.0",
            "title_token_set": "95.0",
            "title_wratio": "95.0",
            "author_surname_overlap": "1",
            "matched_surnames_json": '["patel"]',
            "institution_overlap": "1.0",
            "pub_year": "2026",
            "approval_year": "2025",
            "lag_years": "1",
            "tie_flag": "False",
            "match_rationale": "Exact FS ID",
        },
        # Tier 3 row should be excluded from adherence evaluation
        {
            "pair_id": "tier3__excluded",
            "study_reference_id": "20_001",
            "study_slug": "proto-1",
            "bibcite_id": "999",
            "match_tier": "Tier 3",
            "match_confidence": "candidate_unlinked",
            "composite_score": "0.75",
            "title_token_set": "75.0",
            "title_wratio": "75.0",
            "author_surname_overlap": "1",
            "matched_surnames_json": '["smith"]',
            "institution_overlap": "0.0",
            "pub_year": "2022",
            "approval_year": "2020",
            "lag_years": "2",
            "tie_flag": "False",
            "match_rationale": "Borderline",
        },
    ]
    write_csv_records(proc_dir / "linkage_pairs.csv", pairs, LINKAGE_PAIR_COLUMNS)
    return proc_dir, epmc_dir, tables_dir


def test_adherence_full_pipeline_blinding_single_arm_kappa_and_separation(tmp_path: Path) -> None:
    proc_dir, epmc_dir, tables_dir = _seed_adherence_inputs(tmp_path)

    # Stage A: prepare-primary
    prep_res = prepare_primary(processed_dir=proc_dir, raw_epmc_dir=epmc_dir)
    assert prep_res["accepted_pairs_count"] == 4
    assert prep_res["excluded_tier_count"] == 1
    assert prep_res["health_outcomes_missing_count"] == 2

    # Populate primary scores including d4_single_arm_flag=True and a metadata_only discrepant row (n_evaluable == 1)
    scores_path = proc_dir / "adherence_scores.csv"
    score_rows = read_csv_records(scores_path)
    assert len(score_rows) == 4

    coding_by_id: dict[str, dict[str, str]] = {
        "proto-1__20_001__101": {
            "d1_data_linkages": "aligned",
            "d2_design_population": "aligned",
            "d3_exposure": "aligned",
            "d4_comparator": "aligned",
            "d4_single_arm_flag": "False",
            "d5_outcomes": "aligned",
            "d6_methods": "aligned",
            "overall_adherence": "aligned",
            "n_evaluable_domains": "6",
            "primary_rationale": "Full-text OA confirms all 6 domains.",
        },
        "proto-2__20_002__102": {
            "d1_data_linkages": "aligned",
            "d2_design_population": "partially_aligned",
            "d3_exposure": "aligned",
            "d4_comparator": "aligned",
            "d4_single_arm_flag": "True",
            "d5_outcomes": "aligned",
            "d6_methods": "unverifiable",
            "overall_adherence": "partially_aligned",
            "n_evaluable_domains": "5",
            "primary_rationale": "Both protocol and abstract are single-arm descriptive; D2 narrowed.",
        },
        "proto-3__15_003__103": {
            "d1_data_linkages": "unverifiable",
            "d2_design_population": "discrepant",
            "d3_exposure": "unverifiable",
            "d4_comparator": "unverifiable",
            "d4_single_arm_flag": "False",
            "d5_outcomes": "unverifiable",
            "d6_methods": "unverifiable",
            "overall_adherence": "discrepant",
            "n_evaluable_domains": "1",
            "primary_rationale": "Metadata-only title specifies RCT contradicting EHR cohort protocol.",
        },
        "feas-4__FS_004__104": {
            "d1_data_linkages": "aligned",
            "d2_design_population": "aligned",
            "d3_exposure": "aligned",
            "d4_comparator": "aligned",
            "d4_single_arm_flag": "True",
            "d5_outcomes": "unverifiable",
            "d6_methods": "unverifiable",
            "overall_adherence": "aligned",
            "n_evaluable_domains": "4",
            "primary_rationale": "Exploratory feasibility study aligned.",
        },
    }
    for row in score_rows:
        row.update(coding_by_id[row["pair_id"]])
    write_csv_records(scores_path, score_rows, ADHERENCE_SCORES_COLUMNS)

    val_res = validate_primary(scores_path, processed_dir=proc_dir)
    assert val_res["valid"] is True
    assert val_res["coded_rows"] == 4

    # Stage B: prepare-review must sample ONLY Protocol pairs and completely strip primary columns
    rev_res = prepare_review(seed=42, n_sample=60, processed_dir=proc_dir, raw_epmc_dir=epmc_dir)
    assert rev_res["eligible_protocol_pairs"] == 3
    assert rev_res["sampled_count"] == 3

    review_packets = read_jsonl(proc_dir / "adherence_review_packets.jsonl")
    assert len(review_packets) == 3
    forbidden_primary_keys = {
        "d1_data_linkages",
        "d2_design_population",
        "d3_exposure",
        "d4_comparator",
        "d4_single_arm_flag",
        "d5_outcomes",
        "d6_methods",
        "overall_adherence",
        "primary_rationale",
        "structural_cues",
        "match_tier",
    }
    for pkt in review_packets:
        assert pkt["study_type"] == "Protocol"
        assert forbidden_primary_keys.isdisjoint(pkt.keys())
        assert set(pkt["protocol"].keys()) == {
            "title",
            "lay_summary",
            "technical_summary",
            "health_outcomes",
            "linkages",
        }
        assert set(pkt["publication"].keys()) == {
            "title",
            "enriched_abstract",
            "methods_text_full",
            "topics_raw",
        }

    review_csv_rows = read_csv_records(proc_dir / "adherence_independent_review.csv")
    assert all(r["study_type"] == "Protocol" for r in review_csv_rows)
    assert all(r["reviewer_overall"] == "" for r in review_csv_rows)

    # Fill independent review with 1 domain disagreement on proto-2
    for r in review_csv_rows:
        pid = r["pair_id"]
        src = coding_by_id[pid]
        r["reviewer_d1"] = src["d1_data_linkages"]
        r["reviewer_d2"] = "aligned" if pid == "proto-2__20_002__102" else src["d2_design_population"]
        r["reviewer_d3"] = src["d3_exposure"]
        r["reviewer_d4"] = src["d4_comparator"]
        r["reviewer_d4_single_arm_flag"] = src["d4_single_arm_flag"]
        r["reviewer_d5"] = src["d5_outcomes"]
        r["reviewer_d6"] = src["d6_methods"]
        r["reviewer_overall"] = "aligned" if pid == "proto-2__20_002__102" else src["overall_adherence"]
        r["reviewer_rationale"] = "Independent review complete."
    write_csv_records(
        proc_dir / "adherence_independent_review.csv",
        review_csv_rows,
        ADHERENCE_REVIEW_COLUMNS,
    )

    # Provide adjudication for the disagreement
    adj_path = proc_dir / "adjudications.csv"
    write_csv_records(
        adj_path,
        [
            {
                "pair_id": "proto-2__20_002__102",
                "adjudicated_d1": "aligned",
                "adjudicated_d2": "partially_aligned",
                "adjudicated_d3": "aligned",
                "adjudicated_d4": "aligned",
                "adjudicated_d5": "aligned",
                "adjudicated_d6": "unverifiable",
                "adjudicated_overall": "partially_aligned",
                "adjudication_notes": "Consensus after checking age restriction.",
            }
        ],
        [
            "pair_id",
            "adjudicated_d1",
            "adjudicated_d2",
            "adjudicated_d3",
            "adjudicated_d4",
            "adjudicated_d5",
            "adjudicated_d6",
            "adjudicated_overall",
            "adjudication_notes",
        ],
    )

    # Stage C: reconcile
    summary = reconcile(
        adjudications_path=adj_path,
        processed_dir=proc_dir,
        tables_dir=tables_dir,
    )
    assert summary["scope"]["protocol_pairs_count"] == 3
    assert summary["scope"]["feasibility_study_pairs_count"] == 1
    assert summary["scope"]["reviewed_pairs_count"] == 3
    assert summary["scope"]["consensus_pairs_count"] == 2
    assert summary["scope"]["disagreement_pairs_count"] == 1
    assert summary["scope"]["resolved_adjudicated_pairs_count"] == 1
    assert summary["scope"]["unresolved_disagreement_pairs_count"] == 0

    # Verify Protocol vs Feasibility Study separation
    proto_sum = summary["protocol_adherence"]
    feas_sum = summary["feasibility_study_adherence"]
    assert proto_sum["denominator"] == 3
    assert proto_sum["overall_counts"]["aligned"] == 1
    assert proto_sum["overall_counts"]["partially_aligned"] == 1
    assert proto_sum["overall_counts"]["discrepant"] == 1
    assert proto_sum["d4_single_arm_count"] == 1

    assert feas_sum["denominator"] == 1
    assert feas_sum["overall_counts"]["aligned"] == 1
    assert feas_sum["d4_single_arm_count"] == 1

    # Verify unweighted and quadratic-weighted kappa present for overall and D1-D6
    ira = summary["inter_rater_agreement"]
    assert ira["overall_adherence"]["unweighted_kappa"] is not None
    assert ira["overall_adherence"]["quadratic_weighted_kappa"] is not None
    for d_key in ("d1", "d2", "d3", "d4", "d5", "d6"):
        assert ira["domains"][d_key]["unweighted_kappa"] is not None
        assert "quadratic_weighted_kappa" in ira["domains"][d_key]


def test_validate_primary_rejects_invalid_enum_and_overall_mismatch(tmp_path: Path) -> None:
    scores_path = tmp_path / "bad_scores.csv"
    write_csv_records(
        scores_path,
        [
            {
                "pair_id": "bad_1",
                "study_reference_id": "20_001",
                "study_slug": "proto-1",
                "bibcite_id": "101",
                "study_type": "Protocol",
                "match_tier": "Tier 1A",
                "evidence_depth": "abstract_only",
                "d1_data_linkages": "aligned",
                "d2_design_population": "invalid_enum",
                "d3_exposure": "aligned",
                "d4_comparator": "aligned",
                "d4_single_arm_flag": "False",
                "d5_outcomes": "aligned",
                "d6_methods": "aligned",
                "overall_adherence": "aligned",
                "n_evaluable_domains": "6",
                "primary_rationale": "Bad enum",
            },
            {
                "pair_id": "bad_2",
                "study_reference_id": "20_002",
                "study_slug": "proto-2",
                "bibcite_id": "102",
                "study_type": "Protocol",
                "match_tier": "Tier 1A",
                "evidence_depth": "metadata_only",
                "d1_data_linkages": "unverifiable",
                "d2_design_population": "discrepant",
                "d3_exposure": "unverifiable",
                "d4_comparator": "unverifiable",
                "d4_single_arm_flag": "False",
                "d5_outcomes": "unverifiable",
                "d6_methods": "unverifiable",
                "overall_adherence": "unverifiable",  # Violates §5.3: discrepant overrides n_evaluable==1
                "n_evaluable_domains": "1",
                "primary_rationale": "Wrong overall precedence",
            },
        ],
        ADHERENCE_SCORES_COLUMNS,
    )
    res = validate_primary(scores_path, processed_dir=tmp_path)
    assert res["valid"] is False
    assert len(res["errors"]) >= 2
