"""Tests for R2 scaled external search (Europe PMC + OpenAlex) and pilot benchmark parity."""

from __future__ import annotations

import asyncio
import csv
import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from cprd_adherence import external_search
from cprd_adherence.classification import CLASSIFIED_BIBLIOGRAPHY_COLUMNS
from cprd_adherence.config import (
    APPROVED_STUDIES_COLUMNS,
    read_csv_records,
    read_json,
    write_csv_records,
    write_jsonl,
)
from cprd_adherence.enricher import ENRICHED_BIBLIOGRAPHY_COLUMNS
from cprd_adherence.linkage import LINKAGE_PAIR_COLUMNS

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
TABLES_DIR = PROJECT_ROOT / "outputs" / "tables"


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in {"true", "1", "yes"}


def _seed_external_workspace(tmp_path: Path) -> tuple[Path, Path]:
    proc = tmp_path / "data" / "processed"
    raw = tmp_path / "data" / "raw"
    proc.mkdir(parents=True, exist_ok=True)
    raw.mkdir(parents=True, exist_ok=True)
    (raw / "epmc" / "fulltext").mkdir(parents=True, exist_ok=True)

    approved = [
        {
            "study_slug": "proto-20-095",
            "detail_url": "https://www.cprd.com/approved-studies/proto-20-095",
            "study_reference_id": "20_095",
            "canonical_base_id": "20_95",
            "study_type": "Protocol",
            "approval_date_iso": "2020-05-01",
            "approval_year": "2020",
            "title": "Machine learning disease trajectories in primary care",
            "lay_summary": "Disease trajectories.",
            "technical_summary": "Cohort study in CPRD Aurum.",
            "health_outcomes": "Heart failure",
            "collaborators_raw": "Prof K Rahimi - Chief Investigator - Oxford",
            "chief_investigator": "Prof K Rahimi",
            "corresponding_applicant": "",
            "investigator_surnames_json": '["rahimi"]',
            "institutions_json": '["University of Oxford"]',
            "linkages": "HES APC",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-22T00:00:00Z",
        },
        {
            "study_slug": "proto-19-055",
            "detail_url": "https://www.cprd.com/approved-studies/proto-19-055",
            "study_reference_id": "19_055",
            "canonical_base_id": "19_55",
            "study_type": "Protocol",
            "approval_date_iso": "2019-03-01",
            "approval_year": "2019",
            "title": "Sepsis risk factors and long term mortality",
            "lay_summary": "Sepsis outcomes.",
            "technical_summary": "Case-control study in CPRD GOLD.",
            "health_outcomes": "Mortality",
            "collaborators_raw": "Prof T van Staa - Chief Investigator - Manchester",
            "chief_investigator": "Prof T van Staa",
            "corresponding_applicant": "",
            "investigator_surnames_json": '["van staa", "staa"]',
            "institutions_json": '["University of Manchester"]',
            "linkages": "HES APC; ONS",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-22T00:00:00Z",
        },
        {
            "study_slug": "proto-18-060-already-linked",
            "detail_url": "https://www.cprd.com/approved-studies/proto-18-060",
            "study_reference_id": "18_060",
            "canonical_base_id": "18_60",
            "study_type": "Protocol",
            "approval_date_iso": "2018-04-01",
            "approval_year": "2018",
            "title": "Stopping ACEI/ARB after acute kidney injury",
            "lay_summary": "AKI study.",
            "technical_summary": "Cohort in CPRD.",
            "health_outcomes": "Heart failure",
            "collaborators_raw": "Dr L Tomlinson - Chief Investigator - LSHTM",
            "chief_investigator": "Dr L Tomlinson",
            "corresponding_applicant": "",
            "investigator_surnames_json": '["tomlinson"]',
            "institutions_json": '["LSHTM"]',
            "linkages": "HES APC",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-22T00:00:00Z",
        },
        {
            "study_slug": "feas-006642",
            "detail_url": "https://www.cprd.com/approved-studies/feas-006642",
            "study_reference_id": "FS_006642",
            "canonical_base_id": "FS_6642",
            "study_type": "Feasibility Study",
            "approval_date_iso": "2025-01-01",
            "approval_year": "2025",
            "title": "Feasibility count study",
            "lay_summary": "Feasibility.",
            "technical_summary": "Count.",
            "health_outcomes": "",
            "collaborators_raw": "",
            "chief_investigator": "",
            "corresponding_applicant": "",
            "investigator_surnames_json": '["patel"]',
            "institutions_json": "[]",
            "linkages": "",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-22T00:00:00Z",
        },
    ]
    write_csv_records(proc / "cprd_approved_studies.csv", approved, APPROVED_STUDIES_COLUMNS)

    bibs = [
        {
            "bibcite_id": "901",
            "detail_url": "https://www.cprd.com/bibcite/reference/901",
            "title": "Stopping renin-angiotensin system blockers after acute kidney injury",
            "publication_year": "2020",
            "journal": "BMC Medicine",
            "issn_isbn": "",
            "pmid": "32723383",
            "doi": "10.1186/s12916-020-01659-x",
            "authors_raw": "L Tomlinson",
            "author_surnames_json": '["tomlinson"]',
            "topics_raw": "",
            "protocol_ids_cprd_native_json": "[]",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-22T00:00:00Z",
            "enriched_source": "epmc_oa",
            "enriched_pmcid": "PMC7389346",
            "enriched_abstract": "Cohort study.",
            "enriched_authors_full": "L Tomlinson",
            "enriched_affiliations_json": '["LSHTM"]',
            "enriched_oa_fulltext_available": "True",
            "enriched_methods_text": "",
            "enriched_ethics_text": "ISAC 18_060",
            "enriched_protocol_ids_json": '["18_060"]',
            "all_extracted_protocol_ids_json": '["18_060"]',
            "enriched_utc": "2026-12-22T00:00:00Z",
        },
        {
            "bibcite_id": "902",
            "detail_url": "https://www.cprd.com/bibcite/reference/902",
            "title": "Sepsis and case fatality rates in England",
            "publication_year": "2024",
            "journal": "Infection",
            "issn_isbn": "",
            "pmid": "38627354",
            "doi": "10.1007/s15010-024-02235-8",
            "authors_raw": "T van Staa",
            "author_surnames_json": '["van staa"]',
            "topics_raw": "",
            "protocol_ids_cprd_native_json": "[]",
            "detail_fetch_status": "ok",
            "extracted_utc": "2026-12-22T00:00:00Z",
            "enriched_source": "pubmed",
            "enriched_pmcid": "PMC11288984",
            "enriched_abstract": "Missed internal protocol 19_055.",
            "enriched_authors_full": "T van Staa",
            "enriched_affiliations_json": '["University of Manchester"]',
            "enriched_oa_fulltext_available": "False",
            "enriched_methods_text": "",
            "enriched_ethics_text": "",
            "enriched_protocol_ids_json": "[]",
            "all_extracted_protocol_ids_json": "[]",
            "enriched_utc": "2026-12-22T00:00:00Z",
        },
    ]
    write_csv_records(proc / "bibliography_enriched.csv", bibs, ENRICHED_BIBLIOGRAPHY_COLUMNS)

    # Only 18_060 is already linked; 20_095 and 19_055 are unmatched Protocols; FS_006642 is Feasibility Study
    pairs = [
        {
            "pair_id": "proto-18-060-already-linked__18_060__901",
            "study_reference_id": "18_060",
            "study_slug": "proto-18-060-already-linked",
            "bibcite_id": "901",
            "match_tier": "Tier 1A",
            "match_confidence": "definite",
            "composite_score": "1.0",
            "title_token_set": "95.0",
            "title_wratio": "95.0",
            "author_surname_overlap": "1",
            "matched_surnames_json": '["tomlinson"]',
            "institution_overlap": "1.0",
            "pub_year": "2020",
            "approval_year": "2018",
            "lag_years": "2",
            "tie_flag": "False",
            "match_rationale": "Exact ID",
        }
    ]
    write_csv_records(proc / "linkage_pairs.csv", pairs, LINKAGE_PAIR_COLUMNS)
    return proc, raw


# ---------------------------------------------------------------------------
# Unit Tests: Query Batching, Exact ID Boundary, Background Guard, OA HTML,
# Strict Unverified-Text Rejection, Deduplication, and Strict --resume
# ---------------------------------------------------------------------------


def test_or_batching_queries_for_openalex_and_epmc() -> None:
    ids = [f"20_{i:03d}" for i in range(1, 85)]
    oa_chunks = [
        ids[i : i + external_search.OPENALEX_DEFAULT_BATCH_SIZE]
        for i in range(0, len(ids), external_search.OPENALEX_DEFAULT_BATCH_SIZE)
    ]
    assert 2 <= len(oa_chunks) <= 3  # 38-ID default batches -> 3 batches for 84 IDs
    first_oa_query = external_search.build_openalex_batch_query(oa_chunks[0])
    assert " OR " in first_oa_query
    assert '"20_001"' in first_oa_query
    assert '"20/001"' in first_oa_query
    assert '"20-001"' in first_oa_query
    assert "CPRD" in first_oa_query

    epmc_chunks = [
        ids[i : i + external_search.EPMC_DEFAULT_BATCH_SIZE]
        for i in range(0, len(ids), external_search.EPMC_DEFAULT_BATCH_SIZE)
    ]
    assert len(epmc_chunks) == 6  # 16-ID default batches -> 6 batches for 84 IDs
    first_epmc_query = external_search.build_epmc_batch_query(epmc_chunks[0])
    assert " OR " in first_epmc_query
    assert '"20_001"' in first_epmc_query
    assert '"20/001"' in first_epmc_query
    assert '"20-001"' in first_epmc_query
    assert "ISAC" in first_epmc_query
    assert "Research Data Governance" in first_epmc_query

    # 6-digit RDG IDs must emit separator variants without blindly unpadding to 3-digit
    rdg_variants = external_search.protocol_query_variants("21_000456R")
    assert "21_000456R" in rdg_variants
    assert "21/000456" in rdg_variants
    assert "21_456" not in rdg_variants


def test_exact_id_boundary_regex_and_non_background_guard() -> None:
    # 20_095 must match 20_095, 20/095, 20-095, and must NOT match 20_0950 or 20_000095 or 120_095
    assert external_search.verify_protocol_id_in_text(
        "Approved by ISAC (protocol 20/095).", "20_095", "20_95"
    )[:2] == (True, True)
    assert external_search.verify_protocol_id_in_text(
        "Reference 20-095 was granted by CPRD.", "20_095", "20_95"
    )[:2] == (True, True)

    assert external_search._match_id_with_exclusion_guard(
        "Approved by ISAC 20_0950.", "20_095"
    ) == (False, False, "")
    assert external_search._match_id_with_exclusion_guard(
        "Approved by RDG 20_000095.", "20_095"
    ) == (False, False, "")
    assert external_search._match_id_with_exclusion_guard(
        "Study 120_095 used CPRD.", "20_095"
    ) == (False, False, "")
    assert external_search.verify_protocol_id_in_text(
        "Approved by ISAC 20_0950.", "20_095", "20_95"
    )[:2] == (False, False)

    # Cross-format 20_000095 vs 20_095 without surname/title corroboration must be rejected
    proto = external_search._prepare_target_protocol(
        {
            "study_slug": "proto-20-095",
            "study_reference_id": "20_095",
            "canonical_base_id": "20_95",
            "study_type": "Protocol",
            "approval_year": "2020",
            "title": "Machine learning disease trajectories in primary care",
            "investigator_surnames_json": '["rahimi"]',
        }
    )
    cross_collision_work = {
        "source_api": "epmc",
        "title": "Unrelated paediatric asthma prescriptions",
        "pub_year": 2022,
        "authors_full": ["Z Nobody"],
        "abstract": "Approved by RDG 20_000095.",
        "pub_types": ["Journal Article"],
    }
    ev_cross = external_search.evaluate_protocol_work_candidate(proto, cross_collision_work)
    assert ev_cross is not None
    assert ev_cross["is_cross_format"] is True
    assert ev_cross["corroboration_passed"] is False
    assert ev_cross["include_in_linkage"] is False
    assert "cross_format_collision_uncorroborated" in ev_cross["exclusion_reason"]

    # Non-background guard: background-only occurrence rejected, approval occurrence accepted
    bg_only = "Based on an earlier study (ISAC 20_095), we designed a new trial."
    assert external_search.verify_protocol_id_in_text(bg_only, "20_095", "20_95")[:2] == (True, False)

    primary_ok = (
        "Based on an earlier study (ISAC 16_010), we extended the cohort. "
        "This study was approved under ISAC 20_095."
    )
    assert external_search.verify_protocol_id_in_text(primary_ok, "20_095", "20_95")[:2] == (True, True)


def test_oa_html_extraction_and_unverified_text_strict_rejection() -> None:
    sample_html = """
    <html><head><title>Paper Title</title></head>
    <body>
      <main>
        <section id="methods"><h2>Methods</h2>
          <p>We conducted a retrospective cohort study in CPRD Aurum linked to HES Admitted Patient Care
          and ONS death registration data across England between 2015 and 2023. Cox proportional hazards
          models with inverse probability weighting were fitted for all-cause mortality.</p>
        </section>
        <section id="ethics"><h2>Ethics approval</h2>
          <p>The study protocol (20_095) was approved by the Independent Scientific Advisory Committee
          for MHRA database research.</p>
        </section>
        <section class="references"><h2>References</h2>
          <p>1. Earlier study using ISAC 15_999.</p>
        </section>
      </main>
    </body></html>
    """
    extracted = external_search.extract_html_texts_for_search(sample_html)
    assert "CPRD Aurum" in extracted["methods_text_full"]
    assert "20_095" in extracted["ethics_text_full"]
    assert "15_999" not in extracted["full_non_ref_text"]
    assert external_search.verify_protocol_id_in_text(
        extracted["full_non_ref_text"], "20_095", "20_95"
    )[:2] == (True, True)

    # Unverified-text strict rejection: requires BOTH author_surname_overlap >= 1 AND title_token_set >= 60.0
    proto = external_search._prepare_target_protocol(
        {
            "study_slug": "proto-20-095",
            "study_reference_id": "20_095",
            "canonical_base_id": "20_95",
            "study_type": "Protocol",
            "approval_year": "2020",
            "title": "Machine learning disease trajectories in primary care",
            "investigator_surnames_json": '["rahimi"]',
        }
    )
    no_author_work = {
        "source_api": "openalex",
        "title": "Machine learning disease trajectories in primary care",
        "pub_year": 2023,
        "authors_full": ["Z Nobody"],
        "abstract": "",
        "pub_types": ["article"],
    }
    ev_no_auth = external_search.evaluate_protocol_work_candidate(
        proto, no_author_work, is_single_proto_query=True
    )
    assert ev_no_auth is not None
    assert ev_no_auth["id_match_context"] == "api_fulltext_index_unverified_text"
    assert ev_no_auth["corroboration_passed"] is False
    assert ev_no_auth["include_in_linkage"] is False

    low_title_work = {
        "source_api": "openalex",
        "title": "Completely unrelated eczema clinic audit",
        "pub_year": 2023,
        "authors_full": ["Kazem Rahimi"],
        "abstract": "",
        "pub_types": ["article"],
    }
    ev_low_title = external_search.evaluate_protocol_work_candidate(
        proto, low_title_work, is_single_proto_query=True
    )
    assert ev_low_title is not None
    assert ev_low_title["id_match_context"] == "api_fulltext_index_unverified_text"
    assert ev_low_title["corroboration_passed"] is False
    assert ev_low_title["include_in_linkage"] is False

    corroborated_work = {
        "source_api": "openalex",
        "title": "Machine learning disease trajectories in UK primary care adults",
        "pub_year": 2023,
        "authors_full": ["Kazem Rahimi"],
        "abstract": "",
        "pub_types": ["article"],
    }
    ev_ok = external_search.evaluate_protocol_work_candidate(
        proto, corroborated_work, is_single_proto_query=True
    )
    assert ev_ok is not None
    assert ev_ok["id_match_context"] == "api_fulltext_index_unverified_text"
    assert ev_ok["author_surname_overlap"] >= 1
    assert ev_ok["title_token_set"] >= 60.0
    assert ev_ok["corroboration_passed"] is True
    assert ev_ok["include_in_linkage"] is True


def test_internal_vs_external_deduplication_and_strict_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_external_workspace(tmp_path)
    paths = external_search.resolve_search_paths(project_root=tmp_path)

    # Pre-seed checkpoint: 20_095 has ok/ok (must be skipped on --resume),
    # whereas 19_055 has openalex_status='error' (must be retried on --resume).
    write_jsonl(
        paths.status_jsonl,
        [
            {
                "study_reference_id": "19_055",
                "study_slug": "proto-19-055",
                "approval_year": "2019",
                "epmc_status": "ok",
                "epmc_raw_count": 1,
                "openalex_status": "error",
                "openalex_raw_count": 0,
                "validated_hit_count": 0,
                "validated_external_original_count": 0,
                "recovered_internal_count": 0,
                "searched_utc": "2026-12-22T00:00:00Z",
            },
            {
                "study_reference_id": "20_095",
                "study_slug": "proto-20-095",
                "approval_year": "2020",
                "epmc_status": "ok",
                "epmc_raw_count": 1,
                "openalex_status": "ok",
                "openalex_raw_count": 1,
                "validated_hit_count": 1,
                "validated_external_original_count": 1,
                "recovered_internal_count": 0,
                "searched_utc": "2026-12-22T00:00:00Z",
            },
        ],
    )

    latest = external_search.load_latest_checkpoints(paths.status_jsonl)
    assert latest[("proto-20-095", "20_095")]["openalex_status"] == "ok"
    assert latest[("proto-19-055", "19_055")]["openalex_status"] == "error"

    queried_urls: list[str] = []

    def resume_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        queried_urls.append(url)
        if "api.openalex.org/works" in url:
            return httpx.Response(200, json={"meta": {"count": 0, "next_cursor": None}, "results": []})
        return httpx.Response(404)

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        external_search.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(
            transport=httpx.MockTransport(resume_handler), **kwargs
        ),
    )
    asyncio.run(external_search.run_scaled_external_search(paths=paths, resume=True))

    # 19_055 had epmc_status='ok' & openalex_status='error': only OpenAlex should be queried, not EPMC and not 20_095
    assert len(queried_urls) == 1
    assert "api.openalex.org/works" in queried_urls[0]
    assert "19_055" in queried_urls[0]
    assert "20_095" not in queried_urls[0]

    # Deduplication against internal bibliography by DOI, PMID, PMCID, and title+year
    bib_index = external_search._build_internal_bib_index(paths)
    assert (
        external_search.match_work_against_cprd_bibliography(
            {
                "doi": "10.1007/S15010-024-02235-8",
                "pmid": "",
                "pmcid": "",
                "title": "Different punctuation",
                "pub_year": 2024,
            },
            bib_index,
        )
        == "902"
    )
    assert (
        external_search.match_work_against_cprd_bibliography(
            {
                "doi": "",
                "pmid": "",
                "pmcid": "",
                "title": "Sepsis and case fatality rates in England",
                "pub_year": 2025,
            },
            bib_index,
        )
        == "902"
    )
    assert (
        external_search.match_work_against_cprd_bibliography(
            {
                "doi": "10.1038/s43587-026-01085-3",
                "pmid": "41748957",
                "pmcid": "PMC13004679",
                "title": "Subtyping Alzheimer's disease using longitudinal electronic health records",
                "pub_year": 2026,
            },
            bib_index,
        )
        == ""
    )

    k1 = external_search._work_identity_key(
        {
            "doi": "10.1038/s43587-026-01085-3",
            "pmid": "41748957",
            "pmcid": "PMC13004679",
            "title": "Subtyping Alzheimer's disease",
        }
    )
    k2 = external_search._work_identity_key(
        {
            "doi": "https://doi.org/10.1038/S43587-026-01085-3",
            "pmid": "41748957",
            "pmcid": "PMC13004679",
            "title": "Subtyping Alzheimer's disease",
        }
    )
    ext_id_1 = f"EXT_{external_search._sha1_hex(k1)[:10]}"
    ext_id_2 = f"EXT_{external_search._sha1_hex(k2)[:10]}"
    assert re.fullmatch(r"EXT_[0-9a-f]{10}", ext_id_1)
    assert ext_id_1 == ext_id_2


def test_end_to_end_mocked_external_search_pipeline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_external_workspace(tmp_path)
    paths = external_search.resolve_search_paths(project_root=tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "europepmc/webservices/rest/search" in url:
            return httpx.Response(
                200,
                json={
                    "hitCount": 2,
                    "resultList": {
                        "result": [
                            {
                                "pmid": "41748957",
                                "pmcid": "PMC13004679",
                                "doi": "10.1038/s43587-026-01085-3",
                                "pubYear": "2026",
                                "title": "Subtyping Alzheimer's disease trajectories in electronic health records",
                                "journalInfo": {"journal": {"title": "Nature Aging"}},
                                "authorString": "K Rahimi, J Smith",
                                "abstractText": "Disease trajectories cohort in CPRD Aurum approved under ISAC 20_095.",
                                "isOpenAccess": "N",
                                "pubTypeList": {"pubType": ["Journal Article"]},
                            },
                            {
                                "pmid": "38627354",
                                "pmcid": "PMC11288984",
                                "doi": "10.1007/s15010-024-02235-8",
                                "pubYear": "2024",
                                "title": "Sepsis and case fatality rates in England",
                                "journalInfo": {"journal": {"title": "Infection"}},
                                "authorString": "T van Staa",
                                "abstractText": "Approved under ISAC 19_055.",
                                "isOpenAccess": "N",
                                "pubTypeList": {"pubType": ["Journal Article"]},
                            },
                        ]
                    },
                },
            )
        if "api.openalex.org/works" in url:
            return httpx.Response(
                200,
                json={
                    "meta": {"count": 2, "next_cursor": None},
                    "results": [
                        {
                            "id": "https://openalex.org/W999999",
                            "doi": "https://doi.org/10.1038/s43587-026-01085-3",
                            "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/41748957"},
                            "publication_year": 2026,
                            "title": "Subtyping Alzheimer's disease trajectories in electronic health records",
                            "type": "article",
                            "primary_location": {"source": {"display_name": "Nature Aging"}},
                            "authorships": [{"author": {"display_name": "Kazem Rahimi"}}],
                            "abstract_inverted_index": {
                                "Approved": [0],
                                "under": [1],
                                "ISAC": [2],
                                "20_095": [3],
                                "in": [4],
                                "CPRD.": [5],
                            },
                        },
                        {
                            # Paywalled unverified text hit with 0 surname overlap -> MUST be rejected
                            "id": "https://openalex.org/W888888",
                            "doi": "https://doi.org/10.1000/paywalled-fp",
                            "publication_year": 2023,
                            "title": "Completely unrelated dermatology case report",
                            "type": "article",
                            "has_fulltext": True,
                            "primary_location": {"source": {"display_name": "Skin J"}},
                            "authorships": [{"author": {"display_name": "Z Nobody"}}],
                            "abstract_inverted_index": None,
                        },
                    ],
                },
            )
        return httpx.Response(404)

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        external_search.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(
            transport=httpx.MockTransport(handler), **kwargs
        ),
    )

    summary = asyncio.run(
        external_search.run_scaled_external_search(
            paths=paths,
            resume=False,
        )
    )
    assert summary["targets_evaluated"] == 2  # 20_095 and 19_055 (excludes 18_060 linked and FS_006642 feasibility)

    status_rows = external_search.read_jsonl(paths.status_jsonl)
    assert {r["study_reference_id"] for r in status_rows} == {"20_095", "19_055"}
    assert all(r["epmc_status"] == "ok" and r["openalex_status"] == "ok" for r in status_rows)

    hits = read_csv_records(paths.hits_csv)
    ext_hits = [
        h
        for h in hits
        if h["study_reference_id"] == "20_095" and _parse_bool(h["include_in_linkage"])
    ]
    assert len(ext_hits) == 1
    assert ext_hits[0]["source_apis"] == "epmc+openalex"
    assert not _parse_bool(ext_hits[0]["in_cprd_bibliography"])
    assert ext_hits[0]["external_pub_id"].startswith("EXT_")

    int_hits = [
        h
        for h in hits
        if h["study_reference_id"] == "19_055" and _parse_bool(h["include_in_linkage"])
    ]
    assert len(int_hits) == 1
    assert _parse_bool(int_hits[0]["in_cprd_bibliography"])
    assert int_hits[0]["matched_bibcite_id"] == "902"

    assert not any(
        "paywalled-fp" in (h.get("doi") or "") and _parse_bool(h["include_in_linkage"])
        for h in hits
    )

    unified = read_csv_records(paths.unified_pairs_csv)
    origins = {r["study_reference_id"]: r["link_origin"] for r in unified}
    assert origins["18_060"] == "internal_existing"
    assert origins["19_055"] == "internal_recovered"
    assert origins["20_095"].startswith("external_")


def test_dissertation_excluded_and_internal_recovered_inherits_bibliography_classified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gate 2 regression: OpenAlex dissertations excluded; internal_recovered inherits bibliography_classified."""
    proto = external_search._prepare_target_protocol(
        {
            "study_slug": "proto-20-095",
            "study_reference_id": "20_095",
            "canonical_base_id": "20_95",
            "study_type": "Protocol",
            "approval_year": "2020",
            "title": "Machine learning disease trajectories in primary care",
            "investigator_surnames_json": '["rahimi"]',
        }
    )
    dissertation_work = {
        "source_api": "openalex",
        "title": "Machine learning disease trajectories in primary care: PhD dissertation",
        "pub_year": 2023,
        "journal": "University of Oxford Thesis Repository",
        "authors_full": ["Kazem Rahimi"],
        "abstract": "Approved under CPRD ISAC protocol 20_095.",
        "pub_types": ["dissertation"],
    }
    ev_diss = external_search.evaluate_protocol_work_candidate(proto, dissertation_work)
    assert ev_diss is not None
    assert _parse_bool(ev_diss["include_in_linkage"]) is False

    # Seed workspace where bibcite_id=10487 is classified as letter_comment_editorial in bibliography_classified.csv
    proc, _raw = _seed_external_workspace(tmp_path)
    classified_rows = []
    for row in read_csv_records(proc / "bibliography_enriched.csv"):
        classified_rows.append(
            {
                **row,
                "resolved_journal": row.get("journal", ""),
                "resolved_pub_types_json": '["Journal Article"]',
                "publication_content_type": "original_research",
                "is_results_publication": "True",
                "include_in_linkage": "True",
                "classification_rationale": "Original article",
            }
        )
    # Add bibcite_id=10487 (letter_comment_editorial) matching unmatched protocol 19_055 via EPMC hit
    letter_row = {
        "bibcite_id": "10487",
        "detail_url": "https://www.cprd.com/bibcite/reference/10487",
        "title": "Sepsis and case fatality rates in England",
        "publication_year": "2024",
        "journal": "BMJ",
        "issn_isbn": "",
        "pmid": "39910487",
        "doi": "10.1136/bmj.q10487",
        "authors_raw": "T van Staa",
        "author_surnames_json": '["van staa"]',
        "topics_raw": "",
        "protocol_ids_cprd_native_json": "[]",
        "detail_fetch_status": "ok",
        "extracted_utc": "2026-12-22T00:00:00Z",
        "enriched_source": "pubmed",
        "enriched_pmcid": "",
        "enriched_abstract": "Correspondence regarding sepsis study 19_055.",
        "enriched_authors_full": "T van Staa",
        "enriched_affiliations_json": '["University of Manchester"]',
        "enriched_oa_fulltext_available": "False",
        "enriched_methods_text": "",
        "enriched_ethics_text": "",
        "enriched_protocol_ids_json": "[]",
        "all_extracted_protocol_ids_json": "[]",
        "enriched_utc": "2026-12-22T00:00:00Z",
        "resolved_journal": "BMJ",
        "resolved_pub_types_json": '["Letter"]',
        "publication_content_type": "letter_comment_editorial",
        "is_results_publication": "False",
        "include_in_linkage": "False",
        "classification_rationale": "PubMed Letter",
    }
    classified_rows.append(letter_row)
    write_csv_records(proc / "bibliography_classified.csv", classified_rows, CLASSIFIED_BIBLIOGRAPHY_COLUMNS)
    # Also ensure bibliography_enriched.csv has 10487 for _build_internal_bib_index
    enriched_rows = read_csv_records(proc / "bibliography_enriched.csv") + [letter_row]
    write_csv_records(proc / "bibliography_enriched.csv", enriched_rows, ENRICHED_BIBLIOGRAPHY_COLUMNS)

    paths = external_search.resolve_search_paths(project_root=tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "europepmc/webservices/rest/search" in url:
            return httpx.Response(
                200,
                json={
                    "hitCount": 1,
                    "resultList": {
                        "result": [
                            {
                                "pmid": "39910487",
                                "doi": "10.1136/bmj.q10487",
                                "pubYear": "2024",
                                # Deliberately neutral title & Journal Article pubType to prove bibliography_classified.csv overrides
                                "title": "Sepsis and case fatality rates in England",
                                "journalInfo": {"journal": {"title": "BMJ"}},
                                "authorString": "T van Staa",
                                "abstractText": "Discussion of CPRD ISAC protocol 19_055.",
                                "isOpenAccess": "N",
                                "pubTypeList": {"pubType": ["Journal Article"]},
                            }
                        ]
                    },
                },
            )
        if "api.openalex.org/works" in url:
            return httpx.Response(200, json={"meta": {"count": 0, "next_cursor": None}, "results": []})
        return httpx.Response(404)

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        external_search.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    asyncio.run(external_search.run_scaled_external_search(paths=paths, resume=False))

    hits = read_csv_records(paths.hits_csv)
    matched_10487 = [h for h in hits if h.get("matched_bibcite_id") == "10487"]
    assert len(matched_10487) == 1
    assert matched_10487[0]["publication_content_type"] == "letter_comment_editorial"
    assert _parse_bool(matched_10487[0]["is_results_publication"]) is False
    assert _parse_bool(matched_10487[0]["include_in_linkage"]) is False

    unified = read_csv_records(paths.unified_pairs_csv)
    unified_10487 = [u for u in unified if u.get("bibcite_id") == "10487"]
    assert all(
        u["publication_content_type"] != "original_research"
        and not _parse_bool(u["include_in_primary_adherence"])
        for u in unified_10487
    )


# ---------------------------------------------------------------------------
# Real-Artifact Acceptance Checks (Gate 1 Enforced)
# ---------------------------------------------------------------------------


def test_real_external_search_status_coverage_and_hits_schema() -> None:
    approved_path = PROCESSED_DIR / "cprd_approved_studies.csv"
    pairs_path = PROCESSED_DIR / "linkage_pairs.csv"
    status_path = PROCESSED_DIR / "external_search_status.jsonl"
    hits_path = PROCESSED_DIR / "external_search_hits.csv"
    unified_path = PROCESSED_DIR / "linkage_pairs_unified.csv"

    assert status_path.is_file(), f"Missing external_search_status.jsonl: {status_path}"
    assert hits_path.is_file(), f"Missing external_search_hits.csv: {hits_path}"
    assert unified_path.is_file(), f"Missing linkage_pairs_unified.csv: {unified_path}"

    approved_rows = read_csv_records(approved_path)
    internal_pairs = read_csv_records(pairs_path)
    linked_keys = {
        (r["study_slug"].strip(), r["study_reference_id"].strip())
        for r in internal_pairs
    }
    expected_unmatched_protocols = {
        (r["study_slug"].strip(), r["study_reference_id"].strip())
        for r in approved_rows
        if r.get("study_type", "").strip() == "Protocol"
        and (r["study_slug"].strip(), r["study_reference_id"].strip()) not in linked_keys
    }

    status_rows = external_search.read_jsonl(status_path)
    latest_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for rec in status_rows:
        latest_by_key[(rec["study_slug"].strip(), rec["study_reference_id"].strip())] = rec

    missing = expected_unmatched_protocols - set(latest_by_key.keys())
    assert not missing, f"{len(missing)} unmatched protocols missing from external_search_status.jsonl"

    failed = [
        k
        for k in expected_unmatched_protocols
        if latest_by_key[k].get("epmc_status") != "ok"
        or latest_by_key[k].get("openalex_status") != "ok"
    ]
    assert not failed, f"{len(failed)} protocols did not finish with ok/ok status: {failed[:5]}"

    hits = read_csv_records(hits_path)
    assert hits, "external_search_hits.csv must not be empty"
    required_hit_cols = {
        "hit_id",
        "study_reference_id",
        "study_slug",
        "source_apis",
        "in_cprd_bibliography",
        "external_pub_id",
        "id_match_context",
        "evidence_depth",
        "corroboration_passed",
        "publication_content_type",
        "is_results_publication",
        "include_in_linkage",
        "exclusion_reason",
    }
    assert required_hit_cols.issubset(hits[0].keys())

    # External non-results hits must have include_in_linkage == False and must NOT leak into linkage_pairs_unified
    excluded_ext_ids = {
        h["external_pub_id"]
        for h in hits
        if not _parse_bool(h["include_in_linkage"]) and h.get("external_pub_id")
    }
    unified = read_csv_records(unified_path)
    for row in unified:
        if row.get("external_pub_id"):
            assert row["external_pub_id"] not in excluded_ext_ids, (
                f"Excluded external hit {row['external_pub_id']} leaked into linkage_pairs_unified.csv"
            )
        if row.get("link_origin", "").startswith("external_"):
            assert _parse_bool(row["is_results_publication"]), (
                f"Non-results external hit in linkage_pairs_unified.csv: {row['pair_id']}"
            )


def test_real_pilot_50_benchmark_reproduction_and_stratified_audit() -> None:
    pilot_path = TABLES_DIR / "pilot_external_epmc_50.csv"
    hits_path = PROCESSED_DIR / "external_search_hits.csv"
    pairs_path = PROCESSED_DIR / "linkage_pairs.csv"
    unified_path = PROCESSED_DIR / "linkage_pairs_unified.csv"
    audit_json_path = TABLES_DIR / "external_verification_audit.json"

    assert pilot_path.is_file()
    assert audit_json_path.is_file(), f"Missing external verification audit: {audit_json_path}"

    with pilot_path.open("r", encoding="utf-8-sig", newline="") as handle:
        pilot_rows = [dict(row) for row in csv.DictReader(handle)]
    internal_pairs = read_csv_records(pairs_path)
    unified_pairs = read_csv_records(unified_path)
    hits = read_csv_records(hits_path)

    internal_refs = {r["study_reference_id"] for r in internal_pairs}
    unified_refs = {r["study_reference_id"] for r in unified_pairs}
    unified_ext_pmids = {r.get("pmid", "").strip() for r in unified_pairs if r.get("pmid")}
    unified_ext_pmcids = {r.get("pmcid", "").strip() for r in unified_pairs if r.get("pmcid")}

    # 1. All 3/50 recovered internal links present in cleaned internal linkage_pairs.csv
    for ref in ("19_144", "18_291", "18_060"):
        assert ref in internal_refs, f"Pilot recovered internal protocol {ref} missing in linkage_pairs.csv"

    # 2. All 7/50 validated external original research protocols represented in unified linkage
    pilot_7_refs = {"20_095", "19_055", "18_291", "20_000191", "19_235", "21_000438", "19_115"}
    for ref in pilot_7_refs:
        assert ref in unified_refs, f"Pilot external protocol {ref} missing in linkage_pairs_unified.csv"

    # 3. Both non-research pilot hits (17_118 erratum PMC7585275, 17_043 poster PMC9260650) excluded from unified linkage
    assert "PMC7585275" not in unified_ext_pmcids
    assert "33116472" not in unified_ext_pmids
    assert "PMC9260650" not in unified_ext_pmcids

    hits_by_pmcid = {h.get("pmcid", "").strip(): h for h in hits if h.get("pmcid")}
    if "PMC7585275" in hits_by_pmcid:
        assert hits_by_pmcid["PMC7585275"]["publication_content_type"] == "erratum_corrigendum"
        assert not _parse_bool(hits_by_pmcid["PMC7585275"]["include_in_linkage"])
    if "PMC9260650" in hits_by_pmcid:
        assert hits_by_pmcid["PMC9260650"]["publication_content_type"] == "conference_poster_abstract"
        assert not _parse_bool(hits_by_pmcid["PMC9260650"]["include_in_linkage"])

    # Verify pilot benchmark original research hits are accounted for (included or explicitly audited if background-only)
    pilot_research_hits = [
        r
        for r in pilot_rows
        if r["protocol_id"] in pilot_7_refs and r["in_cprd_bibliography"] == "No"
    ]
    assert len(pilot_research_hits) == 12
    for pr in pilot_research_hits:
        pmcid = pr["pmcid"].strip()
        pmid = pr["pmid"].strip()
        in_unified = (pmcid in unified_ext_pmcids) or (pmid in unified_ext_pmids)
        in_hits = pmcid in hits_by_pmcid or any(h.get("pmid", "").strip() == pmid for h in hits)
        assert in_unified or in_hits, (
            f"Pilot hit {pr['protocol_id']} ({pmcid}/{pmid}) completely absent from hits and unified linkage"
        )

    # 4. External stratified verification audit (n >= 40)
    audit_data = read_json(audit_json_path)
    sample_n = (
        audit_data.get("stratified_sample_n")
        or audit_data.get("sample_size")
        or audit_data.get("n_sampled")
        or len(
            audit_data.get(
                "stratified_sample",
                audit_data.get("sampled_records", audit_data.get("records", [])),
            )
        )
    )
    assert int(sample_n) >= 40, f"Expected n >= 40 in external_verification_audit.json, got {sample_n}"
