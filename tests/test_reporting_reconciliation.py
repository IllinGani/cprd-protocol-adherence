"""End-to-end tests for synthetic report generation, DOCX figures, and numeric reconciliation."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

from cprd_adherence.analysis import compute_analysis_summary
from cprd_adherence.config import (
    APPROVED_STUDIES_COLUMNS,
    BIBLIOGRAPHY_COLUMNS,
    write_csv_records,
    write_json,
)
from cprd_adherence.reporting import (
    generate_report_bundle,
    reconcile_report,
)

LAB_SCRIPTS_DIR = Path(
    "/Users/simple/.gemini/config/plugins/brummie-researcher-lab/skills/word-manuscript-prep/scripts"
)


def _populate_synthetic_workspace(root: Path) -> None:
    """Create a minimal, internally consistent synthetic CPRD project tree."""
    processed = root / "data" / "processed"
    tables = root / "outputs" / "tables"
    processed.mkdir(parents=True, exist_ok=True)
    tables.mkdir(parents=True, exist_ok=True)
    (root / "outputs" / "figures").mkdir(parents=True, exist_ok=True)
    (root / "reports").mkdir(parents=True, exist_ok=True)

    approved_rows: list[dict[str, Any]] = [
        {
            "study_slug": "statin-safety-cohort",
            "detail_url": "https://www.cprd.com/approved-studies/statin-safety-cohort",
            "study_reference_id": "20_101",
            "canonical_base_id": "20_101",
            "study_type": "Protocol",
            "approval_date_iso": "2020-04-10",
            "approval_year": "2020",
            "title": "Statin safety in primary care",
            "lay_summary": "Statin safety cohort.",
            "technical_summary": "Cohort study in CPRD Aurum using Cox regression.",
            "health_outcomes": "All-cause mortality",
            "collaborators_raw": "Prof Jane Smith - Chief Investigator - Accessing Data - University of Oxford",
            "chief_investigator": "Prof Jane Smith",
            "corresponding_applicant": "Prof Jane Smith",
            "investigator_surnames_json": '["smith"]',
            "institutions_json": '["University of Oxford"]',
            "linkages": "HES Admitted Patient Care; ONS Death Registration Data",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
        },
        {
            "study_slug": "metformin-cohort-2018",
            "detail_url": "https://www.cprd.com/approved-studies/metformin-cohort-2018",
            "study_reference_id": "18_202",
            "canonical_base_id": "18_202",
            "study_type": "Protocol",
            "approval_date_iso": "2018-06-15",
            "approval_year": "2018",
            "title": "Metformin outcomes in type 2 diabetes",
            "lay_summary": "Metformin safety.",
            "technical_summary": "Cohort study in CPRD GOLD with propensity score matching.",
            "health_outcomes": "Cardiovascular mortality",
            "collaborators_raw": "Dr Alan Brown - Chief Investigator - Accessing Data - LSHTM",
            "chief_investigator": "Dr Alan Brown",
            "corresponding_applicant": "Dr Alan Brown",
            "investigator_surnames_json": '["brown"]',
            "institutions_json": '["LSHTM"]',
            "linkages": "ONS Death Registration Data",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
        },
        {
            "study_slug": "legacy-2015-study",
            "detail_url": "https://www.cprd.com/approved-studies/legacy-2015-study",
            "study_reference_id": "15_155",
            "canonical_base_id": "15_155",
            "study_type": "Protocol",
            "approval_date_iso": "2015-07-14",
            "approval_year": "2015",
            "title": "Legacy hypertension surveillance",
            "lay_summary": "Hypertension surveillance.",
            "technical_summary": "Descriptive cohort in CPRD GOLD.",
            "health_outcomes": "",
            "collaborators_raw": "Dr Claire Green - Chief Investigator - Accessing Data - University of Manchester",
            "chief_investigator": "Dr Claire Green",
            "corresponding_applicant": "Dr Claire Green",
            "investigator_surnames_json": '["green"]',
            "institutions_json": '["University of Manchester"]',
            "linkages": "",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
        },
        {
            "study_slug": "recent-2025-study",
            "detail_url": "https://www.cprd.com/approved-studies/recent-2025-study",
            "study_reference_id": "25_000303",
            "canonical_base_id": "25_303",
            "study_type": "Protocol",
            "approval_date_iso": "2025-02-01",
            "approval_year": "2025",
            "title": "Recent anticoagulant safety",
            "lay_summary": "Anticoagulant safety.",
            "technical_summary": "Target trial emulation in CPRD Aurum.",
            "health_outcomes": "Major bleeding",
            "collaborators_raw": "Dr Priya Patel - Chief Investigator - Accessing Data - Imperial College London",
            "chief_investigator": "Dr Priya Patel",
            "corresponding_applicant": "Dr Priya Patel",
            "investigator_surnames_json": '["patel"]',
            "institutions_json": '["Imperial College London"]',
            "linkages": "HES Admitted Patient Care",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
        },
        {
            "study_slug": "asthma-feasibility",
            "detail_url": "https://www.cprd.com/approved-studies/asthma-feasibility",
            "study_reference_id": "FS_006642",
            "canonical_base_id": "FS_6642",
            "study_type": "Feasibility Study",
            "approval_date_iso": "2026-05-02",
            "approval_year": "2026",
            "title": "Asthma biologic feasibility assessment",
            "lay_summary": "Feasibility count.",
            "technical_summary": "Feasibility counts in CPRD Aurum.",
            "health_outcomes": "",
            "collaborators_raw": "Dr Priya Patel - Chief Investigator - Accessing Data - Imperial College London",
            "chief_investigator": "Dr Priya Patel",
            "corresponding_applicant": "Dr Priya Patel",
            "investigator_surnames_json": '["patel"]',
            "institutions_json": '["Imperial College London"]',
            "linkages": "HES Outpatient",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
        },
    ]
    write_csv_records(processed / "cprd_approved_studies.csv", approved_rows, APPROVED_STUDIES_COLUMNS)

    bib_rows: list[dict[str, Any]] = [
        {
            "bibcite_id": 1001,
            "detail_url": "https://www.cprd.com/bibcite/reference/1001",
            "title": "Statin safety in primary care: a cohort study",
            "publication_year": "2022",
            "journal": "BMJ",
            "issn_isbn": "0959-8138",
            "pmid": "35001001",
            "doi": "10.1136/bmj-2022-001001",
            "authors_raw": "J. Smith",
            "author_surnames_json": '["smith"]',
            "topics_raw": "protocol 20_101",
            "protocol_ids_cprd_native_json": '["20_101"]',
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
        },
        {
            "bibcite_id": 1002,
            "detail_url": "https://www.cprd.com/bibcite/reference/1002",
            "title": "Metformin outcomes in type 2 diabetes",
            "publication_year": "2020",
            "journal": "Lancet Diabetes Endocrinol",
            "issn_isbn": "2213-8587",
            "pmid": "32001002",
            "doi": "10.1016/S2213-8587(20)00001-1",
            "authors_raw": "A. Brown",
            "author_surnames_json": '["brown"]',
            "topics_raw": "diabetes",
            "protocol_ids_cprd_native_json": "[]",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
        },
        {
            "bibcite_id": 1003,
            "detail_url": "https://www.cprd.com/bibcite/reference/1003",
            "title": "Legacy hypertension surveillance in primary care",
            "publication_year": "2017",
            "journal": "Heart",
            "issn_isbn": "1355-6037",
            "pmid": "28001003",
            "doi": "10.1136/heartjnl-2017-001003",
            "authors_raw": "C. Green",
            "author_surnames_json": '["green"]',
            "topics_raw": "hypertension",
            "protocol_ids_cprd_native_json": "[]",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
        },
        {
            "bibcite_id": 1004,
            "detail_url": "https://www.cprd.com/bibcite/reference/1004",
            "title": "Historical prescribing trends in 2010",
            "publication_year": "2012",
            "journal": "Br J Gen Pract",
            "issn_isbn": "0960-1643",
            "pmid": "",
            "doi": "",
            "authors_raw": "R. Davies",
            "author_surnames_json": '["davies"]',
            "topics_raw": "prescribing",
            "protocol_ids_cprd_native_json": "[]",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
        },
        {
            "bibcite_id": 1005,
            "detail_url": "https://www.cprd.com/bibcite/reference/1005",
            "title": "Asthma biologic feasibility assessment in England",
            "publication_year": "2026",
            "journal": "Thorax",
            "issn_isbn": "0040-6376",
            "pmid": "41001005",
            "doi": "10.1136/thorax-2026-001005",
            "authors_raw": "P. Patel",
            "author_surnames_json": '["patel"]',
            "topics_raw": "FS_006642",
            "protocol_ids_cprd_native_json": '["FS_006642"]',
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
        },
        {
            "bibcite_id": 1006,
            "detail_url": "https://www.cprd.com/bibcite/reference/1006",
            "title": "Unlinked contemporary study on migraine",
            "publication_year": "2023",
            "journal": "Cephalalgia",
            "issn_isbn": "0333-1024",
            "pmid": "37001006",
            "doi": "10.1177/0333102423001006",
            "authors_raw": "L. White",
            "author_surnames_json": '["white"]',
            "topics_raw": "migraine",
            "protocol_ids_cprd_native_json": "[]",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-21T16:50:00Z",
        },
    ]
    write_csv_records(processed / "cprd_bibliography.csv", bib_rows, BIBLIOGRAPHY_COLUMNS)

    enriched_cols = BIBLIOGRAPHY_COLUMNS + [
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
    enriched_rows = []
    for i, b in enumerate(bib_rows):
        has_abs = b["bibcite_id"] != 1004
        has_oa = b["bibcite_id"] in {1001, 1005}
        enriched_rows.append(
            {
                **b,
                "enriched_source": "epmc_oa" if has_oa else ("pubmed" if has_abs else "none"),
                "enriched_pmcid": f"PMC900{i}" if has_oa else "",
                "enriched_abstract": "Cohort study in CPRD evaluating outcomes." if has_abs else "",
                "enriched_authors_full": b["authors_raw"],
                "enriched_affiliations_json": '["University of Oxford"]' if i == 0 else "[]",
                "enriched_oa_fulltext_available": "True" if has_oa else "False",
                "enriched_methods_text": "CPRD Aurum linked with HES and ONS; Cox model fitted." if has_oa else "",
                "enriched_ethics_text": f"Approved under {b['topics_raw']}." if has_oa else "",
                "enriched_protocol_ids_json": b["protocol_ids_cprd_native_json"],
                "all_extracted_protocol_ids_json": b["protocol_ids_cprd_native_json"],
                "enriched_utc": "2026-12-21T16:55:00Z",
            }
        )
    write_csv_records(processed / "bibliography_enriched.csv", enriched_rows, enriched_cols)

    write_json(
        processed / "extraction_manifest.json",
        {
            "run_started_utc": "2026-12-21T16:45:00Z",
            "run_completed_utc": "2026-12-21T16:50:00Z",
            "sources": {
                "bibliography": {
                    "declared_header_total": 6,
                    "unique_detail_urls": 6,
                    "detail_pages_succeeded": 6,
                    "detail_pages_failed_count": 0,
                },
                "approved-studies": {
                    "declared_header_total": 5,
                    "unique_detail_urls": 5,
                    "detail_pages_succeeded": 5,
                    "detail_pages_failed_count": 0,
                },
            },
        },
    )
    write_json(
        processed / "enrichment_manifest.json",
        {
            "run_started_utc": "2026-12-21T16:51:00Z",
            "run_completed_utc": "2026-12-21T16:55:00Z",
            "total_records": 6,
            "with_abstract_count": 5,
            "with_oa_fulltext_count": 2,
            "fallback_rejected_count": 0,
        },
    )

    pair_cols = [
        "pair_id",
        "study_reference_id",
        "study_slug",
        "bibcite_id",
        "match_tier",
        "match_confidence",
        "composite_score",
        "title_token_set",
        "title_wratio",
        "author_surname_overlap",
        "matched_surnames_json",
        "institution_overlap",
        "pub_year",
        "approval_year",
        "lag_years",
        "tie_flag",
        "match_rationale",
    ]
    pairs = [
        {
            "pair_id": "20_101__1001",
            "study_reference_id": "20_101",
            "study_slug": "statin-safety-cohort",
            "bibcite_id": "1001",
            "match_tier": "Tier 1A",
            "match_confidence": "definite",
            "composite_score": "1.0000",
            "title_token_set": "95.0",
            "title_wratio": "92.0",
            "author_surname_overlap": "1",
            "matched_surnames_json": '["smith"]',
            "institution_overlap": "1.0",
            "pub_year": "2022",
            "approval_year": "2020",
            "lag_years": "2",
            "tie_flag": "False",
            "match_rationale": "Exact ISAC ID match 20_101",
        },
        {
            "pair_id": "18_202__1002",
            "study_reference_id": "18_202",
            "study_slug": "metformin-cohort-2018",
            "bibcite_id": "1002",
            "match_tier": "Tier 2A",
            "match_confidence": "probable",
            "composite_score": "0.9100",
            "title_token_set": "100.0",
            "title_wratio": "100.0",
            "author_surname_overlap": "1",
            "matched_surnames_json": '["brown"]',
            "institution_overlap": "0.0",
            "pub_year": "2020",
            "approval_year": "2018",
            "lag_years": "2",
            "tie_flag": "False",
            "match_rationale": "High title and author overlap",
        },
        {
            "pair_id": "15_155__1003",
            "study_reference_id": "15_155",
            "study_slug": "legacy-2015-study",
            "bibcite_id": "1003",
            "match_tier": "Tier 2A",
            "match_confidence": "probable",
            "composite_score": "0.8800",
            "title_token_set": "92.0",
            "title_wratio": "90.0",
            "author_surname_overlap": "1",
            "matched_surnames_json": '["green"]',
            "institution_overlap": "0.0",
            "pub_year": "2017",
            "approval_year": "2015",
            "lag_years": "2",
            "tie_flag": "False",
            "match_rationale": "Title and author overlap",
        },
        {
            "pair_id": "FS_006642__1005",
            "study_reference_id": "FS_006642",
            "study_slug": "asthma-feasibility",
            "bibcite_id": "1005",
            "match_tier": "Tier 1A",
            "match_confidence": "definite",
            "composite_score": "1.0000",
            "title_token_set": "96.0",
            "title_wratio": "94.0",
            "author_surname_overlap": "1",
            "matched_surnames_json": '["patel"]',
            "institution_overlap": "0.0",
            "pub_year": "2026",
            "approval_year": "2026",
            "lag_years": "0",
            "tie_flag": "False",
            "match_rationale": "Exact feasibility ID match FS_006642",
        },
    ]
    write_csv_records(processed / "linkage_pairs.csv", pairs, pair_cols)
    write_csv_records(processed / "linkage_candidates_tier3.csv", [], pair_cols)

    proto_sum_cols = [
        "study_slug",
        "study_reference_id",
        "study_type",
        "approval_year",
        "is_linked",
        "n_linked_publications",
        "best_match_tier",
        "linked_bibcite_ids_json",
        "min_lag_years",
        "temporal_stratum",
    ]
    proto_sum = [
        {
            "study_slug": "statin-safety-cohort",
            "study_reference_id": "20_101",
            "study_type": "Protocol",
            "approval_year": "2020",
            "is_linked": "True",
            "n_linked_publications": "1",
            "best_match_tier": "Tier 1A",
            "linked_bibcite_ids_json": "[1001]",
            "min_lag_years": "2",
            "temporal_stratum": "2015_2021",
        },
        {
            "study_slug": "metformin-cohort-2018",
            "study_reference_id": "18_202",
            "study_type": "Protocol",
            "approval_year": "2018",
            "is_linked": "True",
            "n_linked_publications": "1",
            "best_match_tier": "Tier 2A",
            "linked_bibcite_ids_json": "[1002]",
            "min_lag_years": "2",
            "temporal_stratum": "2015_2021",
        },
        {
            "study_slug": "legacy-2015-study",
            "study_reference_id": "15_155",
            "study_type": "Protocol",
            "approval_year": "2015",
            "is_linked": "True",
            "n_linked_publications": "1",
            "best_match_tier": "Tier 2A",
            "linked_bibcite_ids_json": "[1003]",
            "min_lag_years": "2",
            "temporal_stratum": "2015_2021",
        },
        {
            "study_slug": "recent-2025-study",
            "study_reference_id": "25_000303",
            "study_type": "Protocol",
            "approval_year": "2025",
            "is_linked": "False",
            "n_linked_publications": "0",
            "best_match_tier": "",
            "linked_bibcite_ids_json": "[]",
            "min_lag_years": "",
            "temporal_stratum": "2025_2026",
        },
        {
            "study_slug": "asthma-feasibility",
            "study_reference_id": "FS_006642",
            "study_type": "Feasibility Study",
            "approval_year": "2026",
            "is_linked": "True",
            "n_linked_publications": "1",
            "best_match_tier": "Tier 1A",
            "linked_bibcite_ids_json": "[1005]",
            "min_lag_years": "0",
            "temporal_stratum": "2025_2026",
        },
    ]
    write_csv_records(processed / "protocol_linkage_summary.csv", proto_sum, proto_sum_cols)

    bib_sum_cols = [
        "bibcite_id",
        "publication_year",
        "is_linked",
        "n_linked_protocols",
        "best_match_tier",
        "linked_study_ref_ids_json",
        "temporal_stratum",
    ]
    bib_sum = [
        {"bibcite_id": "1001", "publication_year": "2022", "is_linked": "True", "n_linked_protocols": "1", "best_match_tier": "Tier 1A", "linked_study_ref_ids_json": '["20_101"]', "temporal_stratum": "2015_2024"},
        {"bibcite_id": "1002", "publication_year": "2020", "is_linked": "True", "n_linked_protocols": "1", "best_match_tier": "Tier 2A", "linked_study_ref_ids_json": '["18_202"]', "temporal_stratum": "2015_2024"},
        {"bibcite_id": "1003", "publication_year": "2017", "is_linked": "True", "n_linked_protocols": "1", "best_match_tier": "Tier 2A", "linked_study_ref_ids_json": '["15_155"]', "temporal_stratum": "2015_2024"},
        {"bibcite_id": "1004", "publication_year": "2012", "is_linked": "False", "n_linked_protocols": "0", "best_match_tier": "", "linked_study_ref_ids_json": "[]", "temporal_stratum": "pre_2015"},
        {"bibcite_id": "1005", "publication_year": "2026", "is_linked": "True", "n_linked_protocols": "1", "best_match_tier": "Tier 1A", "linked_study_ref_ids_json": '["FS_006642"]', "temporal_stratum": "2025_2027"},
        {"bibcite_id": "1006", "publication_year": "2023", "is_linked": "False", "n_linked_protocols": "0", "best_match_tier": "", "linked_study_ref_ids_json": "[]", "temporal_stratum": "2015_2024"},
    ]
    write_csv_records(processed / "bibliography_linkage_summary.csv", bib_sum, bib_sum_cols)

    write_json(
        tables / "linkage_metrics.json",
        {
            "generated_utc": "2026-12-21T16:56:00Z",
            "seed": 42,
            "bootstrap_iterations": 200,
            "strata": {
                "A_tier1": {
                    "population_n": 2,
                    "sample_n": 2,
                    "evaluable_n": 2,
                    "fp_count": 0,
                    "fp_rate": 0.0,
                    "fp_rate_wilson_ci_95": [0.0, 0.6576],
                    "precision": 1.0,
                    "precision_wilson_ci_95": [0.3424, 1.0],
                },
                "B_tier2": {
                    "population_n": 2,
                    "sample_n": 2,
                    "evaluable_n": 2,
                    "fp_count": 0,
                    "fp_rate": 0.0,
                    "fp_rate_wilson_ci_95": [0.0, 0.6576],
                    "precision": 1.0,
                    "precision_wilson_ci_95": [0.3424, 1.0],
                },
                "C_unmatched_approved_2015_2022": {
                    "population_n": 0,
                    "sample_n": 1,
                    "evaluable_n": 1,
                    "fn_count": 0,
                    "fn_rate": 0.0,
                    "fn_rate_wilson_ci_95": [0.0, 0.7935],
                },
                "D_unmatched_bib_2016_plus": {
                    "population_n": 1,
                    "sample_n": 1,
                    "evaluable_n": 1,
                    "fn_count": 0,
                    "fn_rate": 0.0,
                    "fn_rate_wilson_ci_95": [0.0, 0.7935],
                },
            },
            "ipw_summary": {
                "overall_precision": 1.0,
                "overall_precision_ci_95": [0.6, 1.0],
                "overall_fp_rate": 0.0,
                "overall_fp_rate_ci_95": [0.0, 0.4],
                "approved_studies_2015_2022_recall": 1.0,
                "approved_studies_2015_2022_recall_ci_95": [0.55, 1.0],
                "bibliography_2016_plus_recall": 1.0,
                "bibliography_2016_plus_recall_ci_95": [0.55, 1.0],
                "overall_recall": 1.0,
                "overall_recall_ci_95": [0.55, 1.0],
            },
        },
    )

    adh_cols = [
        "pair_id",
        "study_reference_id",
        "study_slug",
        "bibcite_id",
        "study_type",
        "match_tier",
        "evidence_depth",
        "d1_data_linkages",
        "d2_design_population",
        "d3_exposure",
        "d4_comparator",
        "d4_single_arm_flag",
        "d5_outcomes",
        "d6_methods",
        "overall_adherence",
        "n_evaluable_domains",
        "primary_rationale",
    ]
    adh_rows = [
        {
            "pair_id": "20_101__1001",
            "study_reference_id": "20_101",
            "study_slug": "statin-safety-cohort",
            "bibcite_id": "1001",
            "study_type": "Protocol",
            "match_tier": "Tier 1A",
            "evidence_depth": "full_text_oa",
            "d1_data_linkages": "aligned",
            "d2_design_population": "aligned",
            "d3_exposure": "aligned",
            "d4_comparator": "aligned",
            "d4_single_arm_flag": "False",
            "d5_outcomes": "aligned",
            "d6_methods": "aligned",
            "overall_adherence": "aligned",
            "n_evaluable_domains": "6",
            "primary_rationale": "All 6 domains aligned.",
        },
        {
            "pair_id": "18_202__1002",
            "study_reference_id": "18_202",
            "study_slug": "metformin-cohort-2018",
            "bibcite_id": "1002",
            "study_type": "Protocol",
            "match_tier": "Tier 2A",
            "evidence_depth": "abstract_only",
            "d1_data_linkages": "aligned",
            "d2_design_population": "partially_aligned",
            "d3_exposure": "aligned",
            "d4_comparator": "unverifiable",
            "d5_outcomes": "aligned",
            "d6_methods": "unverifiable",
            "d4_single_arm_flag": "False",
            "overall_adherence": "partially_aligned",
            "n_evaluable_domains": "4",
            "primary_rationale": "Narrowed age range in D2.",
        },
        {
            "pair_id": "15_155__1003",
            "study_reference_id": "15_155",
            "study_slug": "legacy-2015-study",
            "bibcite_id": "1003",
            "study_type": "Protocol",
            "match_tier": "Tier 2A",
            "evidence_depth": "abstract_only",
            "d1_data_linkages": "aligned",
            "d2_design_population": "discrepant",
            "d3_exposure": "aligned",
            "d4_comparator": "unverifiable",
            "d4_single_arm_flag": "False",
            "d5_outcomes": "unverifiable",
            "d6_methods": "unverifiable",
            "overall_adherence": "discrepant",
            "n_evaluable_domains": "3",
            "primary_rationale": "Design discrepancy in D2; 2015 protocol missing outcomes.",
        },
        {
            "pair_id": "FS_006642__1005",
            "study_reference_id": "FS_006642",
            "study_slug": "asthma-feasibility",
            "bibcite_id": "1005",
            "study_type": "Feasibility Study",
            "match_tier": "Tier 1A",
            "evidence_depth": "full_text_oa",
            "d1_data_linkages": "aligned",
            "d2_design_population": "aligned",
            "d3_exposure": "aligned",
            "d4_comparator": "aligned",
            "d4_single_arm_flag": "True",
            "d5_outcomes": "unverifiable",
            "d6_methods": "aligned",
            "overall_adherence": "aligned",
            "n_evaluable_domains": "5",
            "primary_rationale": "Exploratory feasibility subset.",
        },
    ]
    write_csv_records(processed / "adherence_scores.csv", adh_rows, adh_cols)

    rec_cols = adh_cols + [
        "reviewer_d1",
        "reviewer_d2",
        "reviewer_d3",
        "reviewer_d4",
        "reviewer_d5",
        "reviewer_d6",
        "reviewer_overall",
        "domain_agreement_count",
        "overall_agreement_flag",
        "adjudicated_d1",
        "adjudicated_d2",
        "adjudicated_d3",
        "adjudicated_d4",
        "adjudicated_d5",
        "adjudicated_d6",
        "adjudicated_overall",
        "adjudication_notes",
    ]
    rec_rows = []
    for r in adh_rows[:3]:
        rec_rows.append(
            {
                **r,
                "reviewer_d1": r["d1_data_linkages"],
                "reviewer_d2": r["d2_design_population"],
                "reviewer_d3": r["d3_exposure"],
                "reviewer_d4": r["d4_comparator"],
                "reviewer_d5": r["d5_outcomes"],
                "reviewer_d6": r["d6_methods"],
                "reviewer_overall": r["overall_adherence"],
                "domain_agreement_count": "6",
                "overall_agreement_flag": "True",
                "adjudicated_d1": r["d1_data_linkages"],
                "adjudicated_d2": r["d2_design_population"],
                "adjudicated_d3": r["d3_exposure"],
                "adjudicated_d4": r["d4_comparator"],
                "adjudicated_d5": r["d5_outcomes"],
                "adjudicated_d6": r["d6_methods"],
                "adjudicated_overall": r["overall_adherence"],
                "adjudication_notes": "Consensus",
            }
        )
    write_csv_records(processed / "adherence_reconciled.csv", rec_rows, rec_cols)

    write_json(
        tables / "adherence_summary.json",
        {
            "generated_utc": "2026-12-21T16:57:00Z",
            "scope": {
                "total_linked_pairs": 4,
                "protocol_pairs_count": 3,
                "feasibility_study_pairs_count": 1,
                "reviewed_pairs_count": 3,
            },
            "inter_rater_agreement": {
                "n_reviewed": 3,
                "overall_adherence": {
                    "percent_agreement": 100.0,
                    "unweighted_kappa": 1.0,
                    "quadratic_weighted_kappa": 1.0,
                },
                "domains": {
                    "d1": {"percent_agreement": 100.0, "unweighted_kappa": 1.0, "quadratic_weighted_kappa": 1.0},
                    "d2": {"percent_agreement": 100.0, "unweighted_kappa": 1.0, "quadratic_weighted_kappa": 1.0},
                    "d3": {"percent_agreement": 100.0, "unweighted_kappa": 1.0, "quadratic_weighted_kappa": 1.0},
                    "d4": {"percent_agreement": 100.0, "unweighted_kappa": 1.0, "quadratic_weighted_kappa": 1.0},
                    "d5": {"percent_agreement": 100.0, "unweighted_kappa": 1.0, "quadratic_weighted_kappa": 1.0},
                    "d6": {"percent_agreement": 100.0, "unweighted_kappa": 1.0, "quadratic_weighted_kappa": 1.0},
                },
            },
        },
    )


def test_end_to_end_synthetic_report_and_reconciliation_pass(tmp_path: Path) -> None:
    _populate_synthetic_workspace(tmp_path)

    reconcile_result = generate_report_bundle(
        project_root=tmp_path,
        preset="brief",
        render_figures=True,
    )
    assert reconcile_result["status"] == "PASS"
    assert reconcile_result["discrepancies"] == 0

    evidence_path = tmp_path / "outputs" / "tables" / "evidence_matrix.json"
    md_path = tmp_path / "reports" / "cprd_feasibility_report.md"
    docx_path = tmp_path / "reports" / "cprd_feasibility_report.docx"
    recon_json_path = tmp_path / "reports" / "reconciliation_check.json"
    figures_dir = tmp_path / "outputs" / "figures"

    assert evidence_path.is_file()
    assert md_path.is_file()
    assert docx_path.is_file()
    assert recon_json_path.is_file()

    # Check locked_metrics presence in evidence_matrix.json
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    locked = evidence.get("locked_metrics")
    assert isinstance(locked, list)
    assert len(locked) > 0
    assert all(isinstance(m, dict) and "label" in m and "value" in m for m in locked)

    # Check dual PNG + SVG figures generated
    for stem in (
        "fig1_temporal_coverage",
        "fig2_linkage_funnel",
        "fig3_adherence_breakdown",
    ):
        assert (figures_dir / f"{stem}.png").is_file()
        assert (figures_dir / f"{stem}.svg").is_file()

    # Check DOCX archive integrity and embedded media figures
    with zipfile.ZipFile(docx_path, "r") as zf:
        assert zf.testzip() is None
        assert any(name.startswith("word/media/") for name in zf.namelist())

    # Independently run verify_numbers.py --strict-results --strict and preflight_check.py
    if str(LAB_SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(LAB_SCRIPTS_DIR))
    import preflight_check
    import verify_numbers

    vn_exit = verify_numbers.main(
        [str(md_path), "--evidence", str(evidence_path), "--strict-results", "--strict"]
    )
    assert vn_exit == 0

    pf_exit = preflight_check.main([str(md_path), "--no-library-check", "--strict"])
    assert pf_exit == 0


def test_reconciliation_detects_numeric_drift_and_ungrounded_results(tmp_path: Path) -> None:
    _populate_synthetic_workspace(tmp_path)
    generate_report_bundle(project_root=tmp_path, preset="brief", render_figures=True)

    md_path = tmp_path / "reports" / "cprd_feasibility_report.md"
    docx_path = tmp_path / "reports" / "cprd_feasibility_report.docx"
    evidence_path = tmp_path / "outputs" / "tables" / "evidence_matrix.json"
    figures_dir = tmp_path / "outputs" / "figures"

    original_md = md_path.read_text(encoding="utf-8")

    # Inject an ungrounded fabricated statistic into the Findings/Results section
    mutated_md = original_md.replace(
        "## Limitations",
        "In an additional fabricated sensitivity check, 99.87% of 8,765 records drifted.\n\n## Limitations",
        1,
    )
    if mutated_md == original_md:
        mutated_md = original_md + "\n\n### Results: Drift Probe\n\nObserved 99.87% across 8,765 records.\n"

    bad_md_path = tmp_path / "reports" / "drifted_report.md"
    bad_md_path.write_text(mutated_md, encoding="utf-8")

    bad_recon = reconcile_report(
        md_path=bad_md_path,
        docx_path=docx_path,
        evidence_path=evidence_path,
        figures_dir=figures_dir,
    )
    assert bad_recon["status"] == "FAIL"
    assert bad_recon["discrepancies"] > 0


def test_fallback_rejected_count_resolves_from_nested_epmc_manifest(tmp_path: Path) -> None:
    _populate_synthetic_workspace(tmp_path)

    manifest_path = tmp_path / "data" / "processed" / "enrichment_manifest.json"
    write_json(
        manifest_path,
        {
            "run_started_utc": "2026-12-21T16:51:00Z",
            "run_completed_utc": "2026-12-21T16:55:00Z",
            "total_records": 6,
            "with_abstract_count": 5,
            "with_oa_fulltext_count": 2,
            "epmc_title_year_fallback": {"accepted": 1, "rejected": 2},
        },
    )

    summary = compute_analysis_summary(tmp_path)
    assert summary["enrichment"]["fallback_rejected_count"] == 2

    reconcile_result = generate_report_bundle(
        project_root=tmp_path,
        preset="brief",
        render_figures=True,
    )
    assert reconcile_result["status"] == "PASS"
    assert reconcile_result["discrepancies"] == 0

    evidence = json.loads(
        (tmp_path / "outputs" / "tables" / "evidence_matrix.json").read_text(encoding="utf-8")
    )
    assert evidence["enrichment"]["fallback_rejected_count"] == 2

    locked_map = {item["label"]: item["value"] for item in evidence["locked_metrics"]}
    assert locked_map["Title-year fallback candidates rejected"] == "2"

    md_text = (tmp_path / "reports" / "cprd_feasibility_report.md").read_text(encoding="utf-8")
    assert "2 uncertain title-year fallback candidates" in md_text
