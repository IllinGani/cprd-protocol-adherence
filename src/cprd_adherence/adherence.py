"""Six-domain protocol adherence rubric, blinded review sampling, and reconciliation."""

from __future__ import annotations

import json
import random
import re
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

from cprd_adherence import config
from cprd_adherence.config import (
    read_csv_records,
    read_jsonl,
    utc_now_iso,
    write_csv_records,
    write_json,
    write_jsonl,
)

DOMAIN_VALUES: tuple[str, ...] = (
    "aligned",
    "partially_aligned",
    "discrepant",
    "unverifiable",
)
DOMAIN_SET: frozenset[str] = frozenset(DOMAIN_VALUES)

EVALUABLE_VALUES: tuple[str, ...] = (
    "aligned",
    "partially_aligned",
    "discrepant",
)
EVALUABLE_SET: frozenset[str] = frozenset(EVALUABLE_VALUES)

ORDINAL_SCORE_MAP: dict[str, int] = {
    "aligned": 2,
    "partially_aligned": 1,
    "discrepant": 0,
}

EVIDENCE_DEPTH_VALUES: tuple[str, ...] = (
    "full_text_oa",
    "abstract_only",
    "metadata_only",
)

ACCEPTED_MATCH_TIERS: frozenset[str] = frozenset(
    {"Tier 1A", "Tier 1B", "Tier 2A", "Tier 2B"}
)

DOMAIN_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("d1", "d1_data_linkages", "reviewer_d1", "adjudicated_d1"),
    ("d2", "d2_design_population", "reviewer_d2", "adjudicated_d2"),
    ("d3", "d3_exposure", "reviewer_d3", "adjudicated_d3"),
    ("d4", "d4_comparator", "reviewer_d4", "adjudicated_d4"),
    ("d5", "d5_outcomes", "reviewer_d5", "adjudicated_d5"),
    ("d6", "d6_methods", "reviewer_d6", "adjudicated_d6"),
)

ADHERENCE_SCORES_COLUMNS: list[str] = [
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

ADHERENCE_REVIEW_COLUMNS: list[str] = [
    "pair_id",
    "study_reference_id",
    "study_slug",
    "bibcite_id",
    "study_type",
    "evidence_depth",
    "reviewer_d1",
    "reviewer_d2",
    "reviewer_d3",
    "reviewer_d4",
    "reviewer_d4_single_arm_flag",
    "reviewer_d5",
    "reviewer_d6",
    "reviewer_overall",
    "reviewer_rationale",
]

ADHERENCE_RECONCILED_COLUMNS: list[str] = ADHERENCE_SCORES_COLUMNS + [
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

ADHERENCE_RECONCILED_R4_EXTRA_COLUMNS: list[str] = [
    "link_origin",
    "external_pub_id",
    "publication_content_type",
    "is_results_publication",
    "include_in_primary_adherence",
    "multiplicity_group_size",
    "drift_classification",
    "drift_rationale",
]

ADHERENCE_RECONCILED_EXTENDED_COLUMNS: list[str] = (
    ADHERENCE_RECONCILED_COLUMNS + ADHERENCE_RECONCILED_R4_EXTRA_COLUMNS
)

ADJUDICATIONS_COLUMNS: list[str] = [
    "pair_id",
    "adjudicated_d1",
    "adjudicated_d2",
    "adjudicated_d3",
    "adjudicated_d4",
    "adjudicated_d5",
    "adjudicated_d6",
    "adjudicated_overall",
    "adjudication_notes",
]

DRIFT_CLASSIFICATION_VALUES: tuple[str, ...] = (
    "aligned_complete",
    "preparatory_or_substudy",
    "true_protocol_drift",
    "unverifiable_insufficient_text",
)
DRIFT_CLASSIFICATION_SET: frozenset[str] = frozenset(DRIFT_CLASSIFICATION_VALUES)

PROTOCOL_DRIFT_STATUS_VALUES: tuple[str, ...] = (
    "aligned",
    "partially_aligned_or_substudy",
    "true_protocol_drift",
    "unverifiable",
)

PROTOCOL_ADHERENCE_SUMMARY_COLUMNS: list[str] = [
    "study_slug",
    "study_reference_id",
    "approval_year",
    "temporal_stratum",
    "n_linked_original_research",
    "link_origins_json",
    "linked_pub_ids_json",
    "union_d1",
    "union_d2",
    "union_d3",
    "union_d4",
    "union_d5",
    "union_d6",
    "union_n_evaluable_domains",
    "union_overall_adherence",
    "worst_overall_adherence",
    "has_preparatory_substudy",
    "has_true_protocol_drift",
    "protocol_drift_status",
    "multiplicity_notes",
]

NEW_LINK_ORIGINS: frozenset[str] = frozenset(
    {
        "internal_recovered",
        "external_epmc",
        "external_openalex",
        "external_epmc_openalex",
    }
)

# Structural cue patterns (SPEC.md §5.2 & §5.4)
_DATA_SOURCE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("cprd_gold", re.compile(r"\bcprd\s+gold\b|\bgold\s+database\b", re.IGNORECASE)),
    ("cprd_aurum", re.compile(r"\bcprd\s+aurum\b|\baurum\s+database\b", re.IGNORECASE)),
    ("cprd_generic", re.compile(r"\bcprd\b|\bclinical practice research datalink\b", re.IGNORECASE)),
    ("hes_apc", re.compile(r"\bhes\s*(?:apc|admitted patient care)\b", re.IGNORECASE)),
    ("hes_ae", re.compile(r"\bhes\s*(?:a&e|ae|accident and emergency)\b", re.IGNORECASE)),
    ("hes_outpatient", re.compile(r"\bhes\s*outpatient\b", re.IGNORECASE)),
    ("hes_generic", re.compile(r"\bhospital episode statistics\b|\bhes\b", re.IGNORECASE)),
    ("ons_death", re.compile(r"\bons\b|\boffice for national statistics\b|\bdeath registr", re.IGNORECASE)),
    ("imd", re.compile(r"\bimd\b|\bindex of multiple deprivation\b|\btownsend\b", re.IGNORECASE)),
    ("cancer_registry", re.compile(r"\bcancer registr|\bncras\b|\bnhsd cancer\b", re.IGNORECASE)),
    ("mental_health", re.compile(r"\bmhlds\b|\bmhsds\b|\bmental health services data", re.IGNORECASE)),
    ("pregnancy_mother_baby", re.compile(r"\bmother[- ]baby\b|\bpregnancy register\b", re.IGNORECASE)),
    ("sgss_covid", re.compile(r"\bsgss\b|\bsecond generation surveillance\b", re.IGNORECASE)),
)

_DESIGN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("retrospective_cohort", re.compile(r"\bretrospective\s+cohort\b", re.IGNORECASE)),
    ("prospective_cohort", re.compile(r"\bprospective\s+cohort\b", re.IGNORECASE)),
    ("cohort", re.compile(r"\bcohort\b", re.IGNORECASE)),
    ("nested_case_control", re.compile(r"\bnested\s+case[- ]control\b", re.IGNORECASE)),
    ("case_control", re.compile(r"\bcase[- ]control\b", re.IGNORECASE)),
    ("sccs", re.compile(r"\bself[- ]controlled\s+case\s+series\b|\bsccs\b", re.IGNORECASE)),
    ("cross_sectional", re.compile(r"\bcross[- ]sectional\b", re.IGNORECASE)),
    ("target_trial", re.compile(r"\btarget\s+trial\b|\bemulat(?:ed|ion)\s+trial\b", re.IGNORECASE)),
    ("prediction_validation", re.compile(r"\bprediction\s+model\b|\bprognostic\s+model\b|\bexternal\s+validation\b|\brisk\s+score\b", re.IGNORECASE)),
    ("descriptive_incidence_prevalence", re.compile(r"\bincidence\b|\bprevalence\b|\bdescriptive\b|\btrends?\b", re.IGNORECASE)),
    ("rct_or_survey", re.compile(r"\brandomi[sz]ed\s+controlled\s+trial\b|\bquestionnaire\s+survey\b", re.IGNORECASE)),
)

_METHOD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("cox_ph", re.compile(r"\bcox\b|\bproportional\s+hazards\b", re.IGNORECASE)),
    ("logistic_regression", re.compile(r"\blogistic\s+regression\b", re.IGNORECASE)),
    ("poisson_negbin", re.compile(r"\bpoisson\b|\bnegative\s+binomial\b", re.IGNORECASE)),
    ("linear_mixed", re.compile(r"\blinear\s+regression\b|\bmixed[- ]effects\b|\bmultilevel\b", re.IGNORECASE)),
    ("propensity_score", re.compile(r"\bpropensity\s+score\b|\biptw\b|\binverse\s+probability\b", re.IGNORECASE)),
    ("matching", re.compile(r"\bmatched\b|\bmatching\b", re.IGNORECASE)),
    ("competing_risk", re.compile(r"\bfine[- ]gray\b|\bcompeting\s+risk", re.IGNORECASE)),
    ("kaplan_meier", re.compile(r"\bkaplan[- ]meier\b", re.IGNORECASE)),
    ("multiple_imputation", re.compile(r"\bmultiple\s+imputation\b|\bmice\b", re.IGNORECASE)),
    ("instrumental_variable", re.compile(r"\binstrumental\s+variable\b", re.IGNORECASE)),
    ("machine_learning", re.compile(r"\bmachine\s+learning\b|\brandom\s+forest\b|\bxgboost\b|\bneural\s+network\b|\bclustering\b", re.IGNORECASE)),
    ("splines_gam", re.compile(r"\bspline\b|\brestricted\s+cubic\b|\bgam\b", re.IGNORECASE)),
)

_COMPARATOR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("active_comparator", re.compile(r"\bactive\s+comparator\b", re.IGNORECASE)),
    ("unexposed_control", re.compile(r"\bunexposed\b|\bcontrol\s+group\b|\bmatched\s+controls?\b|\breference\s+group\b|\bnon[- ]users?\b", re.IGNORECASE)),
    ("comparison_vs", re.compile(r"\bcomparator\b|\bcompared\s+(?:with|to)\b|\bversus\b", re.IGNORECASE)),
    ("single_arm_descriptive", re.compile(r"\bsingle[- ]arm\b|\bno\s+comparator\b|\bwithout\s+(?:a\s+)?comparator\b|\bdescriptive\s+study\b", re.IGNORECASE)),
)

_STOPWORDS: frozenset[str] = frozenset(
    {
        "about", "above", "after", "against", "among", "analysis", "and", "are",
        "associated", "association", "based", "between", "both", "clinical",
        "cohort", "compared", "cprd", "data", "database", "determine", "during",
        "effect", "electronic", "evaluate", "examine", "explore", "factors",
        "follow", "from", "general", "have", "health", "healthcare", "impact",
        "included", "including", "index", "into", "investigate", "linked",
        "measure", "measured", "medical", "methods", "more", "most", "national",
        "objective", "observational", "outcome", "outcomes", "patient",
        "patients", "people", "period", "population", "practice", "primary",
        "protocol", "records", "related", "research", "results", "retrospective",
        "risk", "routine", "secondary", "should", "study", "that", "their",
        "them", "then", "there", "these", "they", "this", "those", "through",
        "time", "united", "using", "were", "what", "when", "where", "which",
        "while", "with", "within", "year", "years",
    }
)


def _resolve_dirs(
    processed_dir: Path | None = None,
    raw_epmc_dir: Path | None = None,
    tables_dir: Path | None = None,
    raw_external_epmc_dir: Path | None = None,
) -> tuple[Path, Path, Path]:
    return (
        processed_dir if processed_dir is not None else config.PROCESSED_DIR,
        raw_epmc_dir if raw_epmc_dir is not None else config.RAW_EPMC_DIR,
        tables_dir if tables_dir is not None else config.TABLES_DIR,
    )


def _resolve_external_epmc_dir(
    raw_epmc_dir: Path | None = None,
    raw_external_epmc_dir: Path | None = None,
) -> Path:
    if raw_external_epmc_dir is not None:
        return raw_external_epmc_dir
    if raw_epmc_dir is not None:
        return raw_epmc_dir.parent / "external_epmc"
    return config.RAW_DIR / "external_epmc"


def _resolve_linkage_path(
    proc_dir: Path,
    unified_linkage_path: Path | None = None,
) -> Path:
    if unified_linkage_path is not None:
        if not unified_linkage_path.exists():
            raise FileNotFoundError(
                f"Specified linkage CSV not found: {unified_linkage_path}"
            )
        return unified_linkage_path
    unified = proc_dir / "linkage_pairs_unified.csv"
    if unified.exists():
        return unified
    return proc_dir / "linkage_pairs.csv"


def _load_external_lookups(
    proc_dir: Path,
    ext_epmc_dir: Path,
    external_hits_path: Path | None = None,
) -> tuple[
    dict[tuple[str, str], dict[str, str]],
    dict[str, dict[str, str]],
    dict[str, dict[str, Any]],
    dict[str, dict[str, Any]],
    dict[str, dict[str, Any]],
]:
    """Load external_search_hits.csv and external_epmc/extracted_sections.jsonl lookups."""
    hits_file = (
        external_hits_path
        if external_hits_path is not None
        else proc_dir / "external_search_hits.csv"
    )
    hits_by_ref_pub: dict[tuple[str, str], dict[str, str]] = {}
    hits_by_pub: dict[str, dict[str, str]] = {}
    if hits_file.exists():
        for h in read_csv_records(hits_file):
            ext_id = str(h.get("external_pub_id", "") or "").strip()
            ref_id = str(h.get("study_reference_id", "") or "").strip()
            if ext_id:
                if ref_id and (ref_id, ext_id) not in hits_by_ref_pub:
                    hits_by_ref_pub[(ref_id, ext_id)] = h
                if ext_id not in hits_by_pub:
                    hits_by_pub[ext_id] = h

    ext_sec_path = ext_epmc_dir / "extracted_sections.jsonl"
    sec_by_ext_id: dict[str, dict[str, Any]] = {}
    sec_by_pmcid: dict[str, dict[str, Any]] = {}
    sec_by_doi: dict[str, dict[str, Any]] = {}
    if ext_sec_path.exists():
        for rec in read_jsonl(ext_sec_path):
            ext_id = str(rec.get("external_pub_id", "") or "").strip()
            pmcid = str(rec.get("pmcid", "") or "").strip().upper()
            doi = str(rec.get("doi", "") or "").strip().lower()
            if ext_id:
                sec_by_ext_id[ext_id] = rec
            if pmcid:
                sec_by_pmcid[pmcid] = rec
            if doi:
                sec_by_doi[doi] = rec

    return hits_by_ref_pub, hits_by_pub, sec_by_ext_id, sec_by_pmcid, sec_by_doi


def _build_external_bib_and_section(
    pair: dict[str, str],
    hit: dict[str, str],
    ext_sec: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Construct normalized bib_row and section_row dicts for an external publication."""
    methods_full = str(ext_sec.get("methods_text_full", "") or "").strip()
    results_full = str(ext_sec.get("results_text_full", "") or "").strip()
    ethics_full = str(ext_sec.get("ethics_text_full", "") or "").strip()
    abstract_txt = (
        str(ext_sec.get("enriched_abstract", "") or "").strip()
        or str(ext_sec.get("abstract", "") or "").strip()
        or str(hit.get("enriched_abstract", "") or "").strip()
        or str(hit.get("abstract", "") or "").strip()
        or str(pair.get("abstract", "") or "").strip()
    )
    has_oa_full = bool(methods_full or results_full)
    bib_like: dict[str, Any] = {
        "bibcite_id": "",
        "external_pub_id": str(
            pair.get("external_pub_id", "") or hit.get("external_pub_id", "") or ""
        ).strip(),
        "title": (
            str(hit.get("title", "") or "").strip()
            or str(pair.get("pub_title", "") or "").strip()
            or str(ext_sec.get("title", "") or "").strip()
        ),
        "publication_year": (
            str(hit.get("pub_year", "") or "").strip()
            or str(pair.get("pub_year", "") or "").strip()
        ),
        "journal": (
            str(hit.get("journal", "") or "").strip()
            or str(pair.get("journal", "") or "").strip()
        ),
        "pmid": (
            str(hit.get("pmid", "") or "").strip()
            or str(pair.get("pmid", "") or "").strip()
            or str(ext_sec.get("pmid", "") or "").strip()
        ),
        "doi": (
            str(hit.get("doi", "") or "").strip()
            or str(pair.get("doi", "") or "").strip()
            or str(ext_sec.get("doi", "") or "").strip()
        ),
        "authors_raw": str(hit.get("authors_raw", "") or "").strip(),
        "topics_raw": "",
        "enriched_source": (
            str(ext_sec.get("source_format", "") or "").strip()
            or str(hit.get("source_apis", "") or "").strip()
            or str(pair.get("link_origin", "") or "").strip()
            or "external"
        ),
        "enriched_pmcid": (
            str(hit.get("pmcid", "") or "").strip()
            or str(pair.get("pmcid", "") or "").strip()
            or str(ext_sec.get("pmcid", "") or "").strip()
        ),
        "enriched_oa_fulltext_available": "True" if has_oa_full else "False",
        "enriched_abstract": abstract_txt,
        "enriched_methods_text": methods_full[:4000] if methods_full else "",
        "enriched_ethics_text": ethics_full[:2000] if ethics_full else "",
    }
    section_like: dict[str, Any] = {
        "external_pub_id": bib_like["external_pub_id"],
        "methods_text_full": methods_full,
        "results_text_full": results_full,
        "ethics_text_full": ethics_full,
    }
    return bib_like, section_like


def _resolve_pair_classification_flags(
    pair: dict[str, str],
    study_type: str,
    bib_classified_by_id: dict[str, dict[str, str]] | None = None,
    hit: dict[str, str] | None = None,
) -> tuple[str, str, bool, bool]:
    """Resolve (link_origin, publication_content_type, is_results_publication, include_in_primary_adherence)."""
    bibcite_id = str(pair.get("bibcite_id", "") or "").strip()
    external_pub_id = str(pair.get("external_pub_id", "") or "").strip()

    link_origin = str(pair.get("link_origin", "") or "").strip()
    if not link_origin:
        link_origin = "external_epmc" if (external_pub_id and not bibcite_id) else "internal_existing"

    content_type = str(pair.get("publication_content_type", "") or "").strip()
    if not content_type and bibcite_id and bib_classified_by_id and bibcite_id in bib_classified_by_id:
        content_type = str(
            bib_classified_by_id[bibcite_id].get("publication_content_type", "") or ""
        ).strip()
    if not content_type and hit:
        content_type = str(hit.get("publication_content_type", "") or "").strip()
    if not content_type:
        content_type = "original_research"

    is_res_raw = pair.get("is_results_publication", "")
    is_res: bool | None = None
    if str(is_res_raw).strip():
        try:
            is_res = parse_bool_flag(is_res_raw, allow_blank=True)
        except ValueError:
            is_res = None
    if is_res is None and bibcite_id and bib_classified_by_id and bibcite_id in bib_classified_by_id:
        raw_bc = bib_classified_by_id[bibcite_id].get("is_results_publication", "")
        if str(raw_bc).strip():
            try:
                is_res = parse_bool_flag(raw_bc, allow_blank=True)
            except ValueError:
                is_res = None
    if is_res is None and hit and str(hit.get("is_results_publication", "")).strip():
        try:
            is_res = parse_bool_flag(hit.get("is_results_publication", ""), allow_blank=True)
        except ValueError:
            is_res = None
    if is_res is None:
        is_res = content_type in {"original_research", "hta_nihr_report"}

    inc_raw = pair.get("include_in_primary_adherence", "")
    inc_primary: bool | None = None
    if str(inc_raw).strip():
        try:
            inc_primary = parse_bool_flag(inc_raw, allow_blank=True)
        except ValueError:
            inc_primary = None
    if inc_primary is None:
        inc_primary = bool(is_res) and (study_type.strip().lower() == "protocol")

    return link_origin, content_type, bool(is_res), bool(inc_primary)


def parse_bool_flag(value: Any, *, allow_blank: bool = False) -> bool | None:
    """Parse boolean flag strictly from bool or CSV string."""
    if isinstance(value, bool):
        return value
    if value is None:
        if allow_blank:
            return None
        raise ValueError("Boolean flag cannot be None")
    cleaned = str(value).strip().lower()
    if not cleaned:
        if allow_blank:
            return None
        raise ValueError("Boolean flag cannot be blank")
    if cleaned in {"true", "1", "yes", "y"}:
        return True
    if cleaned in {"false", "0", "no", "n"}:
        return False
    raise ValueError(f"Invalid boolean flag value: {value!r}")


def validate_domain_value(value: Any, field_name: str = "domain") -> str:
    """Validate and return a strict 4-class domain rating."""
    cleaned = str(value or "").strip()
    if cleaned not in DOMAIN_SET:
        raise ValueError(
            f"Invalid {field_name} rating {cleaned!r}; "
            f"must be one of {sorted(DOMAIN_SET)}"
        )
    return cleaned


def compute_overall_adherence(
    d1: str,
    d2: str,
    d3: str,
    d4: str,
    d5: str,
    d6: str,
) -> tuple[str, int]:
    """Derive deterministic overall adherence and evaluable count per SPEC.md §5.3.

    Strict precedence:
    1. If any domain == 'discrepant' -> ('discrepant', n_evaluable)
    2. Elif n_evaluable < 2 -> ('unverifiable', n_evaluable)
    3. Elif any domain == 'partially_aligned' -> ('partially_aligned', n_evaluable)
    4. Else -> ('aligned', n_evaluable)
    """
    domains = [
        validate_domain_value(val, f"d{idx}")
        for idx, val in enumerate((d1, d2, d3, d4, d5, d6), start=1)
    ]
    n_evaluable = sum(1 for d in domains if d != "unverifiable")

    if any(d == "discrepant" for d in domains):
        return ("discrepant", n_evaluable)
    if n_evaluable < 2:
        return ("unverifiable", n_evaluable)
    if any(d == "partially_aligned" for d in domains):
        return ("partially_aligned", n_evaluable)
    return ("aligned", n_evaluable)


def determine_evidence_depth(
    bib_row: dict[str, Any],
    section_row: dict[str, Any] | None = None,
) -> str:
    """Determine publication evidence depth (`full_text_oa`, `abstract_only`, `metadata_only`)."""
    sec = section_row or {}
    methods_full = str(sec.get("methods_text_full", "") or "").strip()
    results_full = str(sec.get("results_text_full", "") or "").strip()
    oa_flag_raw = bib_row.get("enriched_oa_fulltext_available", "")
    oa_flag = False
    if str(oa_flag_raw).strip():
        try:
            oa_flag = bool(parse_bool_flag(oa_flag_raw, allow_blank=True))
        except ValueError:
            oa_flag = False
    methods_preview = str(bib_row.get("enriched_methods_text", "") or "").strip()

    if methods_full or results_full or (oa_flag and methods_preview):
        return "full_text_oa"

    abstract = str(bib_row.get("enriched_abstract", "") or "").strip()
    if abstract:
        return "abstract_only"
    return "metadata_only"


def _match_patterns(
    text: str,
    patterns: tuple[tuple[str, re.Pattern[str]], ...],
) -> list[str]:
    if not text:
        return []
    return [label for label, pat in patterns if pat.search(text)]


def _extract_keywords(text: str) -> set[str]:
    tokens = re.findall(r"[a-zA-Z]{4,}", text.lower())
    return {t for t in tokens if t not in _STOPWORDS}


def extract_structural_cues(
    approved_row: dict[str, Any],
    bib_row: dict[str, Any],
    section_row: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract deterministic structural cues for primary coding assistance."""
    sec = section_row or {}
    evidence_depth = determine_evidence_depth(bib_row, sec)

    linkages_raw = str(approved_row.get("linkages", "") or "").strip()
    protocol_linkages = [
        item.strip() for item in linkages_raw.split(";") if item.strip()
    ]
    health_outcomes = str(approved_row.get("health_outcomes", "") or "").strip()
    health_outcomes_present = bool(health_outcomes)

    proto_text = "\n".join(
        str(approved_row.get(k, "") or "")
        for k in ("title", "lay_summary", "technical_summary", "health_outcomes", "linkages")
    )
    pub_methods = (
        str(sec.get("methods_text_full", "") or "").strip()
        or str(bib_row.get("enriched_methods_text", "") or "").strip()
    )
    pub_results = str(sec.get("results_text_full", "") or "").strip()
    pub_text = "\n".join(
        [
            str(bib_row.get("title", "") or ""),
            str(bib_row.get("enriched_abstract", "") or ""),
            pub_methods,
            pub_results,
            str(bib_row.get("topics_raw", "") or ""),
        ]
    )

    proto_db = _match_patterns(proto_text, _DATA_SOURCE_PATTERNS)
    pub_db = _match_patterns(pub_text, _DATA_SOURCE_PATTERNS)
    shared_db = [x for x in proto_db if x in set(pub_db)]

    proto_design = _match_patterns(proto_text, _DESIGN_PATTERNS)
    pub_design = _match_patterns(pub_text, _DESIGN_PATTERNS)
    shared_design = [x for x in proto_design if x in set(pub_design)]

    proto_methods = _match_patterns(
        str(approved_row.get("technical_summary", "") or ""), _METHOD_PATTERNS
    )
    pub_methods_toks = _match_patterns(
        f"{bib_row.get('enriched_abstract', '')}\n{pub_methods}", _METHOD_PATTERNS
    )
    shared_methods = [x for x in proto_methods if x in set(pub_methods_toks)]

    proto_comp = _match_patterns(proto_text, _COMPARATOR_PATTERNS)
    pub_comp = _match_patterns(pub_text, _COMPARATOR_PATTERNS)

    outcome_basis = health_outcomes or str(approved_row.get("technical_summary", "") or "")
    shared_outcome_kw = sorted(
        _extract_keywords(outcome_basis) & _extract_keywords(pub_text)
    )

    return {
        "evidence_depth": evidence_depth,
        "health_outcomes_present": health_outcomes_present,
        "health_outcomes_missing": not health_outcomes_present,
        "protocol_linkages": protocol_linkages,
        "protocol_db_mentions": proto_db,
        "publication_db_mentions": pub_db,
        "shared_db_mentions": shared_db,
        "protocol_design_tokens": proto_design,
        "publication_design_tokens": pub_design,
        "shared_design_tokens": shared_design,
        "protocol_method_tokens": proto_methods,
        "publication_method_tokens": pub_methods_toks,
        "shared_method_tokens": shared_methods,
        "protocol_comparator_cues": proto_comp,
        "publication_comparator_cues": pub_comp,
        "outcome_keyword_overlap_count": len(shared_outcome_kw),
        "shared_outcome_keywords": shared_outcome_kw[:30],
    }


def _index_approved_studies(
    rows: list[dict[str, str]],
) -> tuple[
    dict[tuple[str, str], dict[str, str]],
    dict[str, dict[str, str]],
    dict[str, dict[str, str]],
]:
    by_pair_key: dict[tuple[str, str], dict[str, str]] = {}
    by_slug: dict[str, dict[str, str]] = {}
    by_ref: dict[str, dict[str, str]] = {}
    for row in rows:
        ref = str(row.get("study_reference_id", "")).strip()
        slug = str(row.get("study_slug", "")).strip()
        if ref or slug:
            by_pair_key[(ref, slug)] = row
        if slug:
            by_slug[slug] = row
        if ref and ref not in by_ref:
            by_ref[ref] = row
    return by_pair_key, by_slug, by_ref


def _lookup_approved(
    pair: dict[str, str],
    by_pair_key: dict[tuple[str, str], dict[str, str]],
    by_slug: dict[str, dict[str, str]],
    by_ref: dict[str, dict[str, str]],
) -> dict[str, str]:
    ref = str(pair.get("study_reference_id", "")).strip()
    slug = str(pair.get("study_slug", "")).strip()
    if (ref, slug) in by_pair_key:
        return by_pair_key[(ref, slug)]
    if slug and slug in by_slug:
        return by_slug[slug]
    if ref and ref in by_ref:
        return by_ref[ref]
    return {}


def _is_row_coded(row: dict[str, str], domain_cols: Sequence[str]) -> bool:
    return any(str(row.get(col, "")).strip() != "" for col in domain_cols)


def validate_primary(
    scores_path: Path | None = None,
    *,
    processed_dir: Path | None = None,
    recompute_overall: bool = False,
) -> dict[str, Any]:
    """Validate `adherence_scores.csv` against SPEC.md §5.2 and §5.3."""
    proc_dir, _, _ = _resolve_dirs(processed_dir=processed_dir)
    path = scores_path if scores_path is not None else proc_dir / "adherence_scores.csv"
    if not path.exists():
        raise FileNotFoundError(f"Primary adherence scores CSV not found: {path}")

    rows = read_csv_records(path)
    domain_cols = [spec[1] for spec in DOMAIN_SPECS]

    errors: list[str] = []
    coded_rows = 0
    blank_rows = 0
    recomputed_count = 0
    seen_pair_ids: set[str] = set()

    for idx, row in enumerate(rows, start=1):
        pair_id = str(row.get("pair_id", "")).strip() or f"row_{idx}"
        if pair_id in seen_pair_ids:
            errors.append(f"Duplicate pair_id in adherence_scores.csv: {pair_id}")
        seen_pair_ids.add(pair_id)

        depth = str(row.get("evidence_depth", "")).strip()
        if depth and depth not in EVIDENCE_DEPTH_VALUES:
            errors.append(f"{pair_id}: invalid evidence_depth {depth!r}")

        tier = str(row.get("match_tier", "")).strip()
        if tier and tier not in ACCEPTED_MATCH_TIERS:
            errors.append(f"{pair_id}: unaccepted match_tier {tier!r}")

        if not _is_row_coded(row, domain_cols):
            blank_rows += 1
            if str(row.get("overall_adherence", "")).strip():
                errors.append(
                    f"{pair_id}: overall_adherence populated while D1-D6 are blank"
                )
            continue

        coded_rows += 1
        try:
            d_vals = [
                validate_domain_value(row.get(col, ""), col) for col in domain_cols
            ]
        except ValueError as exc:
            errors.append(f"{pair_id}: {exc}")
            continue

        try:
            parse_bool_flag(row.get("d4_single_arm_flag", ""), allow_blank=False)
        except ValueError as exc:
            errors.append(f"{pair_id}: d4_single_arm_flag invalid ({exc})")

        expected_overall, expected_eval = compute_overall_adherence(*d_vals)
        stored_overall = str(row.get("overall_adherence", "")).strip()
        stored_eval_raw = str(row.get("n_evaluable_domains", "")).strip()

        if recompute_overall:
            if (
                stored_overall != expected_overall
                or stored_eval_raw != str(expected_eval)
            ):
                recomputed_count += 1
            row["overall_adherence"] = expected_overall
            row["n_evaluable_domains"] = str(expected_eval)
        else:
            if stored_overall != expected_overall:
                errors.append(
                    f"{pair_id}: overall_adherence={stored_overall!r} does not match "
                    f"SPEC §5.3 computed={expected_overall!r}"
                )
            if stored_eval_raw != str(expected_eval):
                errors.append(
                    f"{pair_id}: n_evaluable_domains={stored_eval_raw!r} does not match "
                    f"computed={expected_eval}"
                )

    if recompute_overall and not errors:
        write_csv_records(path, rows, ADHERENCE_SCORES_COLUMNS)

    return {
        "valid": len(errors) == 0,
        "scores_path": str(path),
        "total_rows": len(rows),
        "coded_rows": coded_rows,
        "blank_rows": blank_rows,
        "recomputed_rows": recomputed_count,
        "errors": errors,
    }


def prepare_primary(
    *,
    processed_dir: Path | None = None,
    raw_epmc_dir: Path | None = None,
    raw_external_epmc_dir: Path | None = None,
    unified_linkage_path: Path | None = None,
    external_hits_path: Path | None = None,
    overwrite_template: bool = False,
    incremental: bool = True,
) -> dict[str, Any]:
    """Prepare primary adherence packets JSONL and blank/merged `adherence_scores.csv`."""
    proc_dir, epmc_dir, _ = _resolve_dirs(
        processed_dir=processed_dir,
        raw_epmc_dir=raw_epmc_dir,
    )
    ext_epmc_dir = _resolve_external_epmc_dir(
        raw_epmc_dir=raw_epmc_dir,
        raw_external_epmc_dir=raw_external_epmc_dir,
    )

    linkage_path = _resolve_linkage_path(proc_dir, unified_linkage_path)
    approved_path = proc_dir / "cprd_approved_studies.csv"
    bib_path = proc_dir / "bibliography_enriched.csv"
    bib_classified_path = proc_dir / "bibliography_classified.csv"
    sections_path = epmc_dir / "extracted_sections.jsonl"

    linkage_rows = read_csv_records(linkage_path)
    approved_rows = read_csv_records(approved_path)
    bib_rows = read_csv_records(bib_path) if bib_path.exists() else []
    sections_list = read_jsonl(sections_path)

    bib_classified_by_id: dict[str, dict[str, str]] = {}
    if bib_classified_path.exists():
        for row in read_csv_records(bib_classified_path):
            bid = str(row.get("bibcite_id", "")).strip()
            if bid:
                bib_classified_by_id[bid] = row

    (
        hits_by_ref_pub,
        hits_by_pub,
        ext_sec_by_id,
        ext_sec_by_pmcid,
        ext_sec_by_doi,
    ) = _load_external_lookups(
        proc_dir,
        ext_epmc_dir,
        external_hits_path=external_hits_path,
    )

    by_pair_key, by_slug, by_ref = _index_approved_studies(approved_rows)
    bib_by_id = {
        str(row.get("bibcite_id", "")).strip(): row
        for row in bib_rows
        if str(row.get("bibcite_id", "")).strip()
    }
    sections_by_id = {
        str(rec.get("bibcite_id", "")).strip(): rec
        for rec in sections_list
        if str(rec.get("bibcite_id", "")).strip()
    }

    accepted_pairs = [
        row
        for row in linkage_rows
        if str(row.get("match_tier", "")).strip() in ACCEPTED_MATCH_TIERS
    ]

    packets: list[dict[str, Any]] = []
    template_rows: list[dict[str, str]] = []
    depth_counts: Counter[str] = Counter()
    study_type_counts: Counter[str] = Counter()
    origin_counts: Counter[str] = Counter()
    missing_outcomes_count = 0
    internal_pairs_count = 0
    external_pairs_count = 0

    for idx, pair in enumerate(accepted_pairs, start=1):
        study_ref = str(pair.get("study_reference_id", "")).strip()
        study_slug = str(pair.get("study_slug", "")).strip()
        bibcite_id = str(pair.get("bibcite_id", "")).strip()
        external_pub_id = str(pair.get("external_pub_id", "") or "").strip()
        pub_key = bibcite_id or external_pub_id
        pair_id = str(pair.get("pair_id", "")).strip() or f"{study_ref}__{pub_key}__{idx}"
        match_tier = str(pair.get("match_tier", "")).strip()

        approved = _lookup_approved(pair, by_pair_key, by_slug, by_ref)
        is_external = (not bibcite_id) and bool(external_pub_id)
        hit: dict[str, str] = {}

        if is_external:
            external_pairs_count += 1
            hit = (
                hits_by_ref_pub.get((study_ref, external_pub_id))
                or hits_by_pub.get(external_pub_id)
                or {}
            )
            pmcid_key = (
                str(hit.get("pmcid", "") or pair.get("pmcid", "") or "").strip().upper()
            )
            doi_key = (
                str(hit.get("doi", "") or pair.get("doi", "") or "").strip().lower()
            )
            ext_sec = (
                ext_sec_by_id.get(external_pub_id)
                or (ext_sec_by_pmcid.get(pmcid_key) if pmcid_key else None)
                or (ext_sec_by_doi.get(doi_key) if doi_key else None)
                or {}
            )
            bib, section = _build_external_bib_and_section(pair, hit, ext_sec)
        else:
            internal_pairs_count += 1
            bib = bib_by_id.get(bibcite_id, {})
            section = sections_by_id.get(bibcite_id, {})

        study_type = str(approved.get("study_type", "") or pair.get("study_type", "")).strip()
        link_origin, content_type, is_results_pub, include_primary = (
            _resolve_pair_classification_flags(
                pair,
                study_type,
                bib_classified_by_id=bib_classified_by_id,
                hit=hit,
            )
        )
        origin_counts[link_origin] += 1

        cues = extract_structural_cues(approved, bib, section)
        evidence_depth = cues["evidence_depth"]

        depth_counts[evidence_depth] += 1
        study_type_counts[study_type or "Unknown"] += 1
        if cues["health_outcomes_missing"]:
            missing_outcomes_count += 1

        methods_text_full = (
            str(section.get("methods_text_full", "") or "").strip()
            or str(bib.get("enriched_methods_text", "") or "").strip()
        )
        results_text_full = str(section.get("results_text_full", "") or "").strip()
        ethics_text_full = (
            str(section.get("ethics_text_full", "") or "").strip()
            or str(bib.get("enriched_ethics_text", "") or "").strip()
        )

        packets.append(
            {
                "pair_id": pair_id,
                "study_reference_id": study_ref,
                "canonical_base_id": str(approved.get("canonical_base_id", "") or "").strip(),
                "study_slug": study_slug,
                "bibcite_id": bibcite_id,
                "external_pub_id": external_pub_id,
                "link_origin": link_origin,
                "publication_content_type": content_type,
                "is_results_publication": is_results_pub,
                "include_in_primary_adherence": include_primary,
                "study_type": study_type,
                "match_tier": match_tier,
                "match_confidence": str(pair.get("match_confidence", "") or "").strip(),
                "composite_score": str(pair.get("composite_score", "") or "").strip(),
                "approval_year": str(
                    approved.get("approval_year", "") or pair.get("approval_year", "")
                ).strip(),
                "publication_year": str(
                    bib.get("publication_year", "") or pair.get("pub_year", "")
                ).strip(),
                "evidence_depth": evidence_depth,
                "protocol": {
                    "title": str(approved.get("title", "") or ""),
                    "study_type": study_type,
                    "approval_date_iso": str(approved.get("approval_date_iso", "") or ""),
                    "approval_year": str(approved.get("approval_year", "") or ""),
                    "lay_summary": str(approved.get("lay_summary", "") or ""),
                    "technical_summary": str(approved.get("technical_summary", "") or ""),
                    "health_outcomes": str(approved.get("health_outcomes", "") or ""),
                    "linkages": str(approved.get("linkages", "") or ""),
                    "chief_investigator": str(approved.get("chief_investigator", "") or ""),
                    "institutions_json": str(approved.get("institutions_json", "") or ""),
                },
                "publication": {
                    "bibcite_id": bibcite_id,
                    "external_pub_id": external_pub_id,
                    "title": str(bib.get("title", "") or ""),
                    "publication_year": str(bib.get("publication_year", "") or ""),
                    "journal": str(bib.get("journal", "") or ""),
                    "pmid": str(bib.get("pmid", "") or ""),
                    "doi": str(bib.get("doi", "") or ""),
                    "authors_raw": str(bib.get("authors_raw", "") or ""),
                    "topics_raw": str(bib.get("topics_raw", "") or ""),
                    "enriched_source": str(bib.get("enriched_source", "") or ""),
                    "enriched_pmcid": str(bib.get("enriched_pmcid", "") or ""),
                    "enriched_oa_fulltext_available": str(
                        bib.get("enriched_oa_fulltext_available", "") or ""
                    ),
                    "enriched_abstract": str(bib.get("enriched_abstract", "") or ""),
                    "enriched_methods_text": str(bib.get("enriched_methods_text", "") or ""),
                    "methods_text_full": methods_text_full,
                    "results_text_full": results_text_full,
                    "ethics_text_full": ethics_text_full,
                },
                "structural_cues": cues,
            }
        )

        template_rows.append(
            {
                "pair_id": pair_id,
                "study_reference_id": study_ref,
                "study_slug": study_slug,
                "bibcite_id": bibcite_id,
                "study_type": study_type,
                "match_tier": match_tier,
                "evidence_depth": evidence_depth,
                "d1_data_linkages": "",
                "d2_design_population": "",
                "d3_exposure": "",
                "d4_comparator": "",
                "d4_single_arm_flag": "",
                "d5_outcomes": "",
                "d6_methods": "",
                "overall_adherence": "",
                "n_evaluable_domains": "",
                "primary_rationale": "",
            }
        )

    packets_path = proc_dir / "adherence_primary_packets.jsonl"
    write_jsonl(packets_path, packets)

    scores_path = proc_dir / "adherence_scores.csv"
    domain_cols = [spec[1] for spec in DOMAIN_SPECS]
    scores_action = "created_template"
    validation_summary: dict[str, Any] | None = None
    retained_coded_count = 0
    retained_blank_count = 0
    appended_blank_count = 0
    dropped_pair_ids: list[str] = []

    if scores_path.exists():
        existing_rows = read_csv_records(scores_path)
        has_coded = any(_is_row_coded(r, domain_cols) for r in existing_rows)

        if incremental:
            existing_by_id: dict[str, dict[str, str]] = {}
            for row in existing_rows:
                pid = str(row.get("pair_id", "")).strip()
                if pid:
                    existing_by_id[pid] = row

            target_ids = {t["pair_id"] for t in template_rows}
            dropped_pair_ids = [pid for pid in existing_by_id if pid not in target_ids]

            merged_rows: list[dict[str, str]] = []
            for tmpl in template_rows:
                pid = tmpl["pair_id"]
                if pid in existing_by_id and not (overwrite_template and not has_coded):
                    prev = {
                        col: str(existing_by_id[pid].get(col, "") or "")
                        for col in ADHERENCE_SCORES_COLUMNS
                    }
                    # Preserve existing coded scores & rationales verbatim; fill blank metadata if needed
                    if not prev["study_type"]:
                        prev["study_type"] = tmpl["study_type"]
                    if not prev["match_tier"]:
                        prev["match_tier"] = tmpl["match_tier"]
                    if not prev["evidence_depth"]:
                        prev["evidence_depth"] = tmpl["evidence_depth"]
                    if _is_row_coded(prev, domain_cols):
                        retained_coded_count += 1
                    else:
                        retained_blank_count += 1
                    merged_rows.append(prev)
                else:
                    appended_blank_count += 1
                    merged_rows.append(tmpl)

            if has_coded:
                if dropped_pair_ids or appended_blank_count > 0:
                    write_csv_records(scores_path, merged_rows, ADHERENCE_SCORES_COLUMNS)
                    scores_action = "incremental_merged"
                else:
                    scores_action = "validated_existing_coded"

                validation_summary = validate_primary(
                    scores_path,
                    processed_dir=proc_dir,
                    recompute_overall=False,
                )
                if not validation_summary["valid"]:
                    raise ValueError(
                        "Existing coded adherence_scores.csv failed SPEC §5.3 validation: "
                        + "; ".join(validation_summary["errors"][:5])
                    )
            elif overwrite_template or dropped_pair_ids or appended_blank_count > 0 or len(existing_rows) != len(template_rows):
                write_csv_records(scores_path, merged_rows, ADHERENCE_SCORES_COLUMNS)
                scores_action = "refreshed_blank_template"
            else:
                scores_action = "kept_existing_blank_template"
        else:
            if has_coded:
                validation_summary = validate_primary(
                    scores_path,
                    processed_dir=proc_dir,
                    recompute_overall=False,
                )
                if not validation_summary["valid"]:
                    raise ValueError(
                        "Existing coded adherence_scores.csv failed SPEC §5.3 validation: "
                        + "; ".join(validation_summary["errors"][:5])
                    )
                scores_action = "validated_existing_coded"
            elif overwrite_template or len(existing_rows) != len(template_rows):
                write_csv_records(scores_path, template_rows, ADHERENCE_SCORES_COLUMNS)
                scores_action = "refreshed_blank_template"
            else:
                scores_action = "kept_existing_blank_template"
    else:
        write_csv_records(scores_path, template_rows, ADHERENCE_SCORES_COLUMNS)
        appended_blank_count = len(template_rows)

    return {
        "generated_utc": utc_now_iso(),
        "linkage_path": str(linkage_path),
        "packets_path": str(packets_path),
        "scores_path": str(scores_path),
        "scores_action": scores_action,
        "total_linkage_rows": len(linkage_rows),
        "accepted_pairs_count": len(accepted_pairs),
        "excluded_tier_count": len(linkage_rows) - len(accepted_pairs),
        "internal_pairs_count": internal_pairs_count,
        "external_pairs_count": external_pairs_count,
        "link_origin_counts": dict(origin_counts),
        "retained_coded_count": retained_coded_count,
        "retained_blank_count": retained_blank_count,
        "appended_blank_count": appended_blank_count,
        "dropped_pairs_count": len(dropped_pair_ids),
        "dropped_pair_ids": dropped_pair_ids,
        "evidence_depth_counts": dict(depth_counts),
        "study_type_counts": dict(study_type_counts),
        "health_outcomes_missing_count": missing_outcomes_count,
        "validation": validation_summary,
    }


def _allocate_review_quotas(
    protocol_rows: list[dict[str, str]],
    n_sample: int,
) -> dict[str, int]:
    """Allocate stratified quotas oversampling `discrepant` and `partially_aligned`."""
    class_order = ("discrepant", "partially_aligned", "aligned", "unverifiable")
    target_weights = {
        "discrepant": 0.30,
        "partially_aligned": 0.30,
        "aligned": 0.25,
        "unverifiable": 0.15,
    }
    available = {
        cls: sum(
            1
            for r in protocol_rows
            if str(r.get("overall_adherence", "")).strip() == cls
        )
        for cls in class_order
    }
    quotas = {
        cls: min(available[cls], int(round(n_sample * target_weights[cls])))
        for cls in class_order
    }

    # Adjust total to match n_sample exactly while preserving oversampling priority
    while sum(quotas.values()) > n_sample:
        # Trim from lowest-priority class with >0 quota
        for cls in reversed(class_order):
            if quotas[cls] > 0 and sum(quotas.values()) > n_sample:
                quotas[cls] -= 1

    while sum(quotas.values()) < n_sample:
        added = False
        for cls in class_order:
            if quotas[cls] < available[cls]:
                quotas[cls] += 1
                added = True
                if sum(quotas.values()) >= n_sample:
                    break
        if not added:
            break

    return quotas


def _sample_class_balanced_by_depth(
    rows_in_class: list[dict[str, str]],
    quota: int,
    rng: random.Random,
    prefer_oa_on_odd: bool,
) -> list[dict[str, str]]:
    """Sample `quota` rows from a class balancing `full_text_oa` vs `abstract_only`."""
    if quota <= 0 or not rows_in_class:
        return []
    if len(rows_in_class) <= quota:
        return sorted(rows_in_class, key=lambda r: str(r.get("pair_id", "")))

    by_depth: dict[str, list[dict[str, str]]] = {
        "full_text_oa": [],
        "abstract_only": [],
        "metadata_only": [],
    }
    for row in sorted(rows_in_class, key=lambda r: str(r.get("pair_id", ""))):
        depth = str(row.get("evidence_depth", "")).strip()
        if depth not in by_depth:
            depth = "metadata_only"
        by_depth[depth].append(row)

    for depth_list in by_depth.values():
        rng.shuffle(depth_list)

    oa_avail = len(by_depth["full_text_oa"])
    abs_avail = len(by_depth["abstract_only"])

    half = quota // 2
    remainder = quota % 2
    if prefer_oa_on_odd:
        oa_target = half + remainder
        abs_target = half
    else:
        oa_target = half
        abs_target = half + remainder

    n_oa = min(oa_avail, oa_target)
    n_abs = min(abs_avail, abs_target)

    shortfall = quota - (n_oa + n_abs)
    if shortfall > 0:
        extra_oa = min(oa_avail - n_oa, shortfall)
        n_oa += extra_oa
        shortfall -= extra_oa
    if shortfall > 0:
        extra_abs = min(abs_avail - n_abs, shortfall)
        n_abs += extra_abs
        shortfall -= extra_abs

    n_meta = min(len(by_depth["metadata_only"]), shortfall)

    picked = (
        by_depth["full_text_oa"][:n_oa]
        + by_depth["abstract_only"][:n_abs]
        + by_depth["metadata_only"][:n_meta]
    )
    return picked


def migrate_adjudications_and_clean_review(
    *,
    processed_dir: Path | None = None,
    unified_linkage_path: Path | None = None,
    adjudications_path: Path | None = None,
    tier1b_audit_path: Path | None = None,
) -> dict[str, Any]:
    """Extract valid baseline adjudications into `adjudications.csv` and drop removed Tier 1B rows from review."""
    proc_dir, _, _ = _resolve_dirs(processed_dir=processed_dir)
    linkage_path = _resolve_linkage_path(proc_dir, unified_linkage_path)
    linkage_rows = read_csv_records(linkage_path)
    valid_pair_ids = {
        str(r.get("pair_id", "")).strip()
        for r in linkage_rows
        if str(r.get("match_tier", "")).strip() in ACCEPTED_MATCH_TIERS
        and str(r.get("pair_id", "")).strip()
    }

    audit_path = (
        tier1b_audit_path
        if tier1b_audit_path is not None
        else proc_dir / "tier1b_collision_audit.csv"
    )
    removed_collision_ids: set[str] = set()
    if audit_path.exists():
        for row in read_csv_records(audit_path):
            if str(row.get("disposition", "")).strip() == "removed_cross_format_collision":
                pid = str(row.get("pair_id", "")).strip()
                if pid:
                    removed_collision_ids.add(pid)

    valid_pair_ids -= removed_collision_ids

    adj_out_path = (
        adjudications_path
        if adjudications_path is not None
        else proc_dir / "adjudications.csv"
    )
    reconciled_path = proc_dir / "adherence_reconciled.csv"
    review_csv_path = proc_dir / "adherence_independent_review.csv"
    review_packets_path = proc_dir / "adherence_review_packets.jsonl"

    adj_by_id: dict[str, dict[str, str]] = {}
    dropped_adj_ids: list[str] = []

    if adj_out_path.exists():
        for row in read_csv_records(adj_out_path):
            pid = str(row.get("pair_id", "")).strip()
            if not pid:
                continue
            if pid in valid_pair_ids:
                adj_by_id[pid] = {
                    col: str(row.get(col, "") or "") for col in ADJUDICATIONS_COLUMNS
                }
            else:
                dropped_adj_ids.append(pid)

    migrated_from_reconciled = 0
    if reconciled_path.exists():
        for row in read_csv_records(reconciled_path):
            pid = str(row.get("pair_id", "")).strip()
            if not pid:
                continue
            notes = str(row.get("adjudication_notes", "") or "").strip()
            ov_flag = str(row.get("overall_agreement_flag", "") or "").strip()
            dom_cnt = str(row.get("domain_agreement_count", "") or "").strip()
            is_disagreement_adj = (
                ov_flag == "False"
                or (dom_cnt != "" and dom_cnt != "6")
                or notes not in {"", "consensus", "not_sampled_primary_retained", "unresolved_disagreement"}
            )
            if not is_disagreement_adj:
                continue

            adj_domains = [str(row.get(spec[3], "") or "").strip() for spec in DOMAIN_SPECS]
            if not all(val in DOMAIN_SET for val in adj_domains):
                continue

            if pid not in valid_pair_ids:
                if pid not in dropped_adj_ids:
                    dropped_adj_ids.append(pid)
                continue

            if pid not in adj_by_id:
                computed_ov, _ = compute_overall_adherence(*adj_domains)
                adj_by_id[pid] = {
                    "pair_id": pid,
                    "adjudicated_d1": adj_domains[0],
                    "adjudicated_d2": adj_domains[1],
                    "adjudicated_d3": adj_domains[2],
                    "adjudicated_d4": adj_domains[3],
                    "adjudicated_d5": adj_domains[4],
                    "adjudicated_d6": adj_domains[5],
                    "adjudicated_overall": str(row.get("adjudicated_overall", "") or "").strip()
                    or computed_ov,
                    "adjudication_notes": notes or "adjudicated",
                }
                migrated_from_reconciled += 1

    adj_rows_out = [adj_by_id[pid] for pid in sorted(adj_by_id)]
    write_csv_records(adj_out_path, adj_rows_out, ADJUDICATIONS_COLUMNS)

    retained_review_rows: list[dict[str, str]] = []
    dropped_review_ids: list[str] = []
    if review_csv_path.exists():
        for row in read_csv_records(review_csv_path):
            pid = str(row.get("pair_id", "")).strip()
            if pid in valid_pair_ids:
                retained_review_rows.append(
                    {col: str(row.get(col, "") or "") for col in ADHERENCE_REVIEW_COLUMNS}
                )
            elif pid:
                dropped_review_ids.append(pid)
        write_csv_records(review_csv_path, retained_review_rows, ADHERENCE_REVIEW_COLUMNS)

    if review_packets_path.exists():
        retained_pkts = [
            pkt
            for pkt in read_jsonl(review_packets_path)
            if str(pkt.get("pair_id", "")).strip() in valid_pair_ids
        ]
        write_jsonl(review_packets_path, retained_pkts)

    return {
        "generated_utc": utc_now_iso(),
        "linkage_path": str(linkage_path),
        "adjudications_path": str(adj_out_path),
        "valid_adjudications_count": len(adj_rows_out),
        "migrated_from_reconciled_count": migrated_from_reconciled,
        "dropped_adjudications_count": len(dropped_adj_ids),
        "dropped_adjudication_pair_ids": sorted(dropped_adj_ids),
        "review_csv_path": str(review_csv_path),
        "retained_review_count": len(retained_review_rows),
        "dropped_review_count": len(dropped_review_ids),
        "dropped_review_pair_ids": sorted(dropped_review_ids),
    }


def prepare_review(
    seed: int = 42,
    n_sample: int = 60,
    *,
    processed_dir: Path | None = None,
    raw_epmc_dir: Path | None = None,
    raw_external_epmc_dir: Path | None = None,
    unified_linkage_path: Path | None = None,
    external_hits_path: Path | None = None,
    overwrite: bool = False,
    incremental: bool = False,
    refresh_n: int = 30,
) -> dict[str, Any]:
    """Create blinded stratified review sample (`n=60` baseline or incremental `+refresh_n`)."""
    proc_dir, epmc_dir, _ = _resolve_dirs(
        processed_dir=processed_dir,
        raw_epmc_dir=raw_epmc_dir,
    )
    ext_epmc_dir = _resolve_external_epmc_dir(
        raw_epmc_dir=raw_epmc_dir,
        raw_external_epmc_dir=raw_external_epmc_dir,
    )
    scores_path = proc_dir / "adherence_scores.csv"
    packets_path = proc_dir / "adherence_primary_packets.jsonl"
    review_packets_path = proc_dir / "adherence_review_packets.jsonl"
    review_csv_path = proc_dir / "adherence_independent_review.csv"
    review_manifest_path = proc_dir / "adherence_review_manifest.json"

    existing_review_rows: list[dict[str, str]] = []
    if review_csv_path.exists():
        existing_review_rows = read_csv_records(review_csv_path)
        rev_cols = [spec[2] for spec in DOMAIN_SPECS]
        if not overwrite and not incremental:
            if any(_is_row_coded(r, rev_cols) for r in existing_review_rows):
                raise FileExistsError(
                    f"Coded independent review already exists at {review_csv_path}; "
                    "pass overwrite=True or incremental=True."
                )

    validation = validate_primary(scores_path, processed_dir=proc_dir)
    if not validation["valid"]:
        raise ValueError(
            "Primary adherence_scores.csv failed validation: "
            + "; ".join(validation["errors"][:5])
        )
    if validation["blank_rows"] > 0:
        raise ValueError(
            f"Cannot prepare review while {validation['blank_rows']} primary rows "
            "remain uncoded in adherence_scores.csv."
        )

    score_rows = read_csv_records(scores_path)
    protocol_rows = [
        r
        for r in score_rows
        if str(r.get("study_type", "")).strip().lower() == "protocol"
    ]
    if not protocol_rows:
        raise ValueError("No linked Protocol pairs found in adherence_scores.csv.")

    # Resolve link_origin and include_in_primary_adherence metadata
    pair_meta_by_id: dict[str, dict[str, Any]] = {}
    if packets_path.exists():
        for pkt in read_jsonl(packets_path):
            pid = str(pkt.get("pair_id", "")).strip()
            if pid:
                pair_meta_by_id[pid] = {
                    "link_origin": str(pkt.get("link_origin", "") or "").strip() or "internal_existing",
                    "external_pub_id": str(pkt.get("external_pub_id", "") or "").strip(),
                    "include_in_primary_adherence": bool(
                        pkt.get("include_in_primary_adherence", True)
                    ),
                }
    else:
        linkage_path = _resolve_linkage_path(proc_dir, unified_linkage_path)
        if linkage_path.exists():
            for lrow in read_csv_records(linkage_path):
                pid = str(lrow.get("pair_id", "")).strip()
                if pid:
                    lo, _, _, inc = _resolve_pair_classification_flags(
                        lrow,
                        "Protocol",
                    )
                    pair_meta_by_id[pid] = {
                        "link_origin": lo,
                        "external_pub_id": str(lrow.get("external_pub_id", "") or "").strip(),
                        "include_in_primary_adherence": inc,
                    }

    # Build raw text lookup (prefer primary packets, fallback to source CSVs/JSONL)
    raw_by_pair_id: dict[str, tuple[dict[str, str], dict[str, str]]] = {}
    if packets_path.exists():
        for pkt in read_jsonl(packets_path):
            pid = str(pkt.get("pair_id", "")).strip()
            proto = pkt.get("protocol", {}) or {}
            pub = pkt.get("publication", {}) or {}
            raw_by_pair_id[pid] = (
                {
                    "title": str(proto.get("title", "") or ""),
                    "lay_summary": str(proto.get("lay_summary", "") or ""),
                    "technical_summary": str(proto.get("technical_summary", "") or ""),
                    "health_outcomes": str(proto.get("health_outcomes", "") or ""),
                    "linkages": str(proto.get("linkages", "") or ""),
                },
                {
                    "title": str(pub.get("title", "") or ""),
                    "enriched_abstract": str(pub.get("enriched_abstract", "") or ""),
                    "methods_text_full": str(
                        pub.get("methods_text_full", "")
                        or pub.get("enriched_methods_text", "")
                        or ""
                    ),
                    "topics_raw": str(pub.get("topics_raw", "") or ""),
                },
            )
    else:
        approved_rows = read_csv_records(proc_dir / "cprd_approved_studies.csv")
        bib_rows = read_csv_records(proc_dir / "bibliography_enriched.csv")
        sec_rows = read_jsonl(epmc_dir / "extracted_sections.jsonl")
        (
            hits_by_ref_pub,
            hits_by_pub,
            ext_sec_by_id,
            ext_sec_by_pmcid,
            ext_sec_by_doi,
        ) = _load_external_lookups(
            proc_dir,
            ext_epmc_dir,
            external_hits_path=external_hits_path,
        )
        by_pair_key, by_slug, by_ref = _index_approved_studies(approved_rows)
        bib_by_id = {str(r.get("bibcite_id", "")).strip(): r for r in bib_rows}
        sec_by_id = {str(r.get("bibcite_id", "")).strip(): r for r in sec_rows}
        for row in protocol_rows:
            pid = str(row.get("pair_id", "")).strip()
            app = _lookup_approved(row, by_pair_key, by_slug, by_ref)
            bid = str(row.get("bibcite_id", "")).strip()
            meta = pair_meta_by_id.get(pid, {})
            ext_id = str(meta.get("external_pub_id", "") or "").strip()
            if bid:
                bib = bib_by_id.get(bid, {})
                sec = sec_by_id.get(bid, {})
            elif ext_id:
                ref_id = str(row.get("study_reference_id", "")).strip()
                hit = hits_by_ref_pub.get((ref_id, ext_id)) or hits_by_pub.get(ext_id) or {}
                ext_sec = ext_sec_by_id.get(ext_id, {})
                bib, sec = _build_external_bib_and_section({"external_pub_id": ext_id}, hit, ext_sec)
            else:
                bib, sec = {}, {}
            raw_by_pair_id[pid] = (
                {
                    "title": str(app.get("title", "") or ""),
                    "lay_summary": str(app.get("lay_summary", "") or ""),
                    "technical_summary": str(app.get("technical_summary", "") or ""),
                    "health_outcomes": str(app.get("health_outcomes", "") or ""),
                    "linkages": str(app.get("linkages", "") or ""),
                },
                {
                    "title": str(bib.get("title", "") or ""),
                    "enriched_abstract": str(bib.get("enriched_abstract", "") or ""),
                    "methods_text_full": str(
                        sec.get("methods_text_full", "")
                        or bib.get("enriched_methods_text", "")
                        or ""
                    ),
                    "topics_raw": str(bib.get("topics_raw", "") or ""),
                },
            )

    protocol_by_id = {str(r.get("pair_id", "")).strip(): r for r in protocol_rows}
    rng = random.Random(seed)

    retained_existing_rows: list[dict[str, str]] = []
    retained_ids: set[str] = set()
    baseline_cohort_ids: list[str] = []
    refresh_cohort_ids: list[str] = []
    prior_cohorts: dict[str, str] = {}
    if review_manifest_path.exists():
        try:
            prev_manifest = json.loads(review_manifest_path.read_text(encoding="utf-8"))
            for pid in prev_manifest.get("baseline_pair_ids", []):
                prior_cohorts[str(pid)] = "baseline"
            for pid in prev_manifest.get("refresh_pair_ids", []):
                prior_cohorts[str(pid)] = "refresh"
        except (OSError, ValueError):
            pass

    if incremental and not overwrite and existing_review_rows:
        for row in existing_review_rows:
            pid = str(row.get("pair_id", "")).strip()
            if pid and pid in protocol_by_id:
                retained_existing_rows.append(
                    {col: str(row.get(col, "") or "") for col in ADHERENCE_REVIEW_COLUMNS}
                )
                retained_ids.add(pid)
                cohort_tag = prior_cohorts.get(pid)
                if cohort_tag is None:
                    meta = pair_meta_by_id.get(pid, {})
                    lo = str(meta.get("link_origin", "internal_existing"))
                    cohort_tag = "refresh" if lo in NEW_LINK_ORIGINS else "baseline"
                if cohort_tag == "refresh":
                    refresh_cohort_ids.append(pid)
                else:
                    baseline_cohort_ids.append(pid)

        # Eligible pool for refresh sample: newly added include_in_primary_adherence == True pairs
        unreviewed_primary_results = [
            r
            for r in protocol_rows
            if str(r.get("pair_id", "")).strip() not in retained_ids
            and pair_meta_by_id.get(str(r.get("pair_id", "")).strip(), {}).get(
                "include_in_primary_adherence", True
            )
        ]
        newly_added_pool = [
            r
            for r in unreviewed_primary_results
            if (
                pair_meta_by_id.get(str(r.get("pair_id", "")).strip(), {}).get(
                    "link_origin", ""
                )
                in NEW_LINK_ORIGINS
                or bool(
                    pair_meta_by_id.get(str(r.get("pair_id", "")).strip(), {}).get(
                        "external_pub_id", ""
                    )
                )
            )
        ]
        candidate_pool = newly_added_pool if newly_added_pool else unreviewed_primary_results

        if refresh_n <= 0 or not candidate_pool:
            newly_sampled: list[dict[str, str]] = []
        elif len(candidate_pool) <= refresh_n:
            newly_sampled = sorted(candidate_pool, key=lambda r: str(r.get("pair_id", "")))
        else:
            quotas = _allocate_review_quotas(candidate_pool, refresh_n)
            sampled_list: list[dict[str, str]] = []
            for idx, cls in enumerate(
                ("discrepant", "partially_aligned", "aligned", "unverifiable")
            ):
                cls_rows = [
                    r
                    for r in candidate_pool
                    if str(r.get("overall_adherence", "")).strip() == cls
                ]
                sampled_list.extend(
                    _sample_class_balanced_by_depth(
                        cls_rows,
                        quotas[cls],
                        rng,
                        prefer_oa_on_odd=(idx % 2 == 0),
                    )
                )
            newly_sampled = sorted(sampled_list, key=lambda r: str(r.get("pair_id", "")))

        for row in newly_sampled:
            refresh_cohort_ids.append(str(row.get("pair_id", "")).strip())

        all_selected_rows = [
            protocol_by_id[str(r.get("pair_id", "")).strip()] for r in retained_existing_rows
        ] + newly_sampled
        retained_by_id = {
            str(r.get("pair_id", "")).strip(): r for r in retained_existing_rows
        }
        eligible_count = len(
            [
                r
                for r in protocol_rows
                if pair_meta_by_id.get(str(r.get("pair_id", "")).strip(), {}).get(
                    "include_in_primary_adherence", True
                )
            ]
        )
    else:
        eligible_rows = [
            r
            for r in protocol_rows
            if pair_meta_by_id.get(str(r.get("pair_id", "")).strip(), {}).get(
                "include_in_primary_adherence", True
            )
        ] or protocol_rows
        eligible_count = len(eligible_rows)
        if len(eligible_rows) <= n_sample:
            sampled = sorted(eligible_rows, key=lambda r: str(r.get("pair_id", "")))
        else:
            quotas = _allocate_review_quotas(eligible_rows, n_sample)
            sampled_list = []
            for idx, cls in enumerate(
                ("discrepant", "partially_aligned", "aligned", "unverifiable")
            ):
                cls_rows = [
                    r
                    for r in eligible_rows
                    if str(r.get("overall_adherence", "")).strip() == cls
                ]
                sampled_list.extend(
                    _sample_class_balanced_by_depth(
                        cls_rows,
                        quotas[cls],
                        rng,
                        prefer_oa_on_odd=(idx % 2 == 0),
                    )
                )
            sampled = sorted(sampled_list, key=lambda r: str(r.get("pair_id", "")))
        all_selected_rows = sampled
        newly_sampled = sampled
        retained_by_id = {}
        baseline_cohort_ids = [str(r.get("pair_id", "")).strip() for r in sampled]

    # Strict allowlist: ZERO primary domain scores, overall labels, match_tier, cues, or rationales!
    review_packets: list[dict[str, Any]] = []
    review_csv_rows: list[dict[str, str]] = []
    sampled_overall_counts: Counter[str] = Counter()
    sampled_depth_counts: Counter[str] = Counter()
    new_sampled_overall_counts: Counter[str] = Counter()
    new_sampled_depth_counts: Counter[str] = Counter()

    new_ids_set = {str(r.get("pair_id", "")).strip() for r in newly_sampled}

    for row in all_selected_rows:
        pair_id = str(row.get("pair_id", "")).strip()
        proto_raw, pub_raw = raw_by_pair_id.get(
            pair_id,
            (
                {
                    "title": "",
                    "lay_summary": "",
                    "technical_summary": "",
                    "health_outcomes": "",
                    "linkages": "",
                },
                {
                    "title": "",
                    "enriched_abstract": "",
                    "methods_text_full": "",
                    "topics_raw": "",
                },
            ),
        )
        sampled_overall_counts[str(row.get("overall_adherence", "")).strip()] += 1
        sampled_depth_counts[str(row.get("evidence_depth", "")).strip()] += 1
        if pair_id in new_ids_set:
            new_sampled_overall_counts[str(row.get("overall_adherence", "")).strip()] += 1
            new_sampled_depth_counts[str(row.get("evidence_depth", "")).strip()] += 1

        review_packets.append(
            {
                "pair_id": pair_id,
                "study_reference_id": str(row.get("study_reference_id", "")).strip(),
                "study_slug": str(row.get("study_slug", "")).strip(),
                "bibcite_id": str(row.get("bibcite_id", "")).strip(),
                "study_type": str(row.get("study_type", "")).strip(),
                "evidence_depth": str(row.get("evidence_depth", "")).strip(),
                "protocol": proto_raw,
                "publication": pub_raw,
            }
        )

        if pair_id in retained_by_id:
            review_csv_rows.append(retained_by_id[pair_id])
        else:
            review_csv_rows.append(
                {
                    "pair_id": pair_id,
                    "study_reference_id": str(row.get("study_reference_id", "")).strip(),
                    "study_slug": str(row.get("study_slug", "")).strip(),
                    "bibcite_id": str(row.get("bibcite_id", "")).strip(),
                    "study_type": str(row.get("study_type", "")).strip(),
                    "evidence_depth": str(row.get("evidence_depth", "")).strip(),
                    "reviewer_d1": "",
                    "reviewer_d2": "",
                    "reviewer_d3": "",
                    "reviewer_d4": "",
                    "reviewer_d4_single_arm_flag": "",
                    "reviewer_d5": "",
                    "reviewer_d6": "",
                    "reviewer_overall": "",
                    "reviewer_rationale": "",
                }
            )

    write_jsonl(review_packets_path, review_packets)
    write_csv_records(review_csv_path, review_csv_rows, ADHERENCE_REVIEW_COLUMNS)
    write_json(
        review_manifest_path,
        {
            "generated_utc": utc_now_iso(),
            "seed": seed,
            "incremental": incremental,
            "baseline_pair_ids": sorted(set(baseline_cohort_ids)),
            "refresh_pair_ids": sorted(set(refresh_cohort_ids)),
        },
    )

    return {
        "generated_utc": utc_now_iso(),
        "seed": seed,
        "incremental": incremental,
        "requested_sample": refresh_n if (incremental and retained_existing_rows) else n_sample,
        "eligible_protocol_pairs": eligible_count,
        "retained_review_count": len(retained_existing_rows),
        "new_sampled_count": len(newly_sampled),
        "sampled_count": len(review_csv_rows),
        "sampled_overall_strata_counts": dict(sampled_overall_counts),
        "sampled_evidence_depth_counts": dict(sampled_depth_counts),
        "new_sampled_overall_strata_counts": dict(new_sampled_overall_counts),
        "new_sampled_evidence_depth_counts": dict(new_sampled_depth_counts),
        "review_packets_path": str(review_packets_path),
        "review_csv_path": str(review_csv_path),
        "review_manifest_path": str(review_manifest_path),
    }


def compute_cohens_kappa(
    y1: Sequence[str],
    y2: Sequence[str],
    labels: Sequence[str] = DOMAIN_VALUES,
) -> dict[str, Any]:
    """Compute unweighted Cohen's kappa and exact agreement across categorical labels."""
    if len(y1) != len(y2):
        raise ValueError("Rating sequences must have identical length")
    n = len(y1)
    if n == 0:
        return {
            "n_pairs": 0,
            "n_agree": 0,
            "percent_agreement": None,
            "kappa": None,
            "zero_variance": False,
            "confusion_matrix": {},
        }

    label_list = list(labels)
    matrix: dict[str, dict[str, int]] = {
        a: {b: 0 for b in label_list} for a in label_list
    }
    n_agree = 0
    for a, b in zip(y1, y2):
        if a == b:
            n_agree += 1
        if a in matrix and b in matrix[a]:
            matrix[a][b] += 1

    p_o = n_agree / n
    counts_1 = Counter(y1)
    counts_2 = Counter(y2)
    p_e = sum((counts_1[lbl] / n) * (counts_2[lbl] / n) for lbl in label_list)

    denom = 1.0 - p_e
    if abs(denom) < 1e-12:
        kappa = 1.0 if p_o >= 1.0 - 1e-12 else 0.0
        zero_var = True
    else:
        kappa = (p_o - p_e) / denom
        zero_var = False

    return {
        "n_pairs": n,
        "n_agree": n_agree,
        "percent_agreement": round(100.0 * p_o, 4),
        "kappa": round(kappa, 6),
        "zero_variance": zero_var,
        "confusion_matrix": matrix,
    }


def compute_quadratic_weighted_kappa(
    y1: Sequence[str],
    y2: Sequence[str],
) -> dict[str, Any]:
    """Compute quadratic-weighted kappa across evaluable ordinal classes (2 > 1 > 0)."""
    if len(y1) != len(y2):
        raise ValueError("Rating sequences must have identical length")

    paired_eval = [
        (ORDINAL_SCORE_MAP[a], ORDINAL_SCORE_MAP[b])
        for a, b in zip(y1, y2)
        if a in EVALUABLE_SET and b in EVALUABLE_SET
    ]
    n_eval = len(paired_eval)
    if n_eval == 0:
        return {
            "n_both_evaluable": 0,
            "weighted_kappa": None,
            "zero_variance": False,
        }

    k_levels = 3  # 0=discrepant, 1=partially_aligned, 2=aligned
    obs = [[0] * k_levels for _ in range(k_levels)]
    row_totals = [0] * k_levels
    col_totals = [0] * k_levels
    for i, j in paired_eval:
        obs[i][j] += 1
        row_totals[i] += 1
        col_totals[j] += 1

    d_obs = 0.0
    d_exp = 0.0
    denom_scale = float((k_levels - 1) ** 2)
    for i in range(k_levels):
        for j in range(k_levels):
            w = ((i - j) ** 2) / denom_scale
            d_obs += w * (obs[i][j] / n_eval)
            expected_prop = (row_totals[i] / n_eval) * (col_totals[j] / n_eval)
            d_exp += w * expected_prop

    if abs(d_exp) < 1e-12:
        qwk = 1.0 if abs(d_obs) < 1e-12 else 0.0
        zero_var = True
    else:
        qwk = 1.0 - (d_obs / d_exp)
        zero_var = False

    return {
        "n_both_evaluable": n_eval,
        "weighted_kappa": round(qwk, 6),
        "zero_variance": zero_var,
    }


_SUBSTUDY_PATTERN = re.compile(
    r"\b(?:"
    r"sub[- ]?stud(?:y|ies)|sub[- ]?cohort|"
    r"validation\s+(?:study|sub[- ]?study|cohort|analysis|exercise)|"
    r"outcome[- ]validation|external\s+validation|internal\s+validation|"
    r"positive\s+predictive\s+value|\bppv\b|"
    r"codelist|code\s+list|clinical[- ]coding\s+validity|"
    r"phenotype\s+development|phenotyping|algorithm\s+development|"
    r"feasibility\s+(?:study|analysis|assessment)|"
    r"pilot\s+(?:study|analysis)|"
    r"methodolog(?:y|ical)\s+(?:study|paper|component)|"
    r"staged\s+(?:publication|analysis|sub[- ]?cohort)|"
    r"(?:first|second|third)[- ]stage\s+(?:objective|cohort|analysis)|"
    r"study\s+[1234]\s+of\s+protocol|aim\s+[1234]|phase\s+[1234]|"
    r"remaining\s+(?:two\s+)?outcomes?|subset\s+of\s+(?:outcomes?|objectives?|exposures?)|"
    r"delay[- ]lag\s+component|benchmarking|companion\s+paper"
    r")\b",
    re.IGNORECASE,
)

_CONTRADICTION_PATTERN = re.compile(
    r"\b(?:"
    r"contradicts?|substitut(?:e|ed|ing|ion)|replaces?|replaced|"
    r"completely\s+different|unrelated\s+(?:study|condition|disease)|"
    r"different\s+disease|swapped\s+(?:primary|exposure|comparator)|"
    r"instead\s+of\s+planned"
    r")\b",
    re.IGNORECASE,
)

_DOMAIN_RANK: dict[str, int] = {
    "aligned": 3,
    "partially_aligned": 2,
    "discrepant": 1,
    "unverifiable": 0,
}

_WORST_OVERALL_RANK: dict[str, int] = {
    "discrepant": 3,
    "partially_aligned": 2,
    "aligned": 1,
    "unverifiable": 0,
}


def _temporal_stratum_from_year(year_raw: Any) -> str:
    s = str(year_raw or "").strip()
    if not s:
        return "year_missing"
    try:
        yr = int(float(s))
    except ValueError:
        return "year_missing"
    if yr <= 2021:
        return "2015_2021"
    if yr <= 2024:
        return "2022_2024"
    return "2025_2026"


def _effective_domain_rating(row: dict[str, str], spec: tuple[str, str, str, str]) -> str:
    adj = str(row.get(spec[3], "") or "").strip()
    if adj in DOMAIN_SET:
        return adj
    prim = str(row.get(spec[1], "") or "").strip()
    return prim if prim in DOMAIN_SET else "unverifiable"


def _effective_overall_rating(row: dict[str, str]) -> str:
    adj = str(row.get("adjudicated_overall", "") or "").strip()
    if adj in DOMAIN_SET:
        return adj
    prim = str(row.get("overall_adherence", "") or "").strip()
    return prim if prim in DOMAIN_SET else "unverifiable"


def classify_pair_drift(
    row: dict[str, str],
    *,
    group_rows: Sequence[dict[str, str]] | None = None,
    pub_title: str = "",
    override_row: dict[str, str] | None = None,
) -> tuple[str, str]:
    """Classify a reconciled pair into a mutually exclusive R4 `drift_classification`.

    Precedence (SPEC §2 R4.3):
    1. Explicit coder/adjudicator override (`drift_override.csv` or coded `drift_classification`).
    2. `adjudicated_overall == 'aligned'` -> `aligned_complete`.
    3. `adjudicated_overall == 'unverifiable'` (or unresolved) -> `unverifiable_insufficient_text`.
    4. `partially_aligned` or `discrepant` -> `preparatory_or_substudy` vs `true_protocol_drift`.
    """
    override_cls = ""
    override_rat = ""
    if override_row is not None:
        override_cls = str(override_row.get("drift_classification", "") or "").strip()
        override_rat = str(override_row.get("drift_rationale", "") or "").strip()
    elif str(row.get("drift_classification", "") or "").strip():
        override_cls = str(row.get("drift_classification", "") or "").strip()
        override_rat = str(row.get("drift_rationale", "") or "").strip()

    if override_cls:
        if override_cls not in DRIFT_CLASSIFICATION_SET:
            raise ValueError(
                f"{row.get('pair_id', '')}: invalid drift_classification {override_cls!r}; "
                f"must be one of {sorted(DRIFT_CLASSIFICATION_SET)}"
            )
        return (
            override_cls,
            override_rat or f"Explicit coder/adjudicator classification: {override_cls}.",
        )

    eff_overall = _effective_overall_rating(row)
    if eff_overall == "aligned":
        return (
            "aligned_complete",
            "All evaluable domains aligned with approved protocol.",
        )
    if eff_overall == "unverifiable":
        return (
            "unverifiable_insufficient_text",
            "Insufficient publication text (<2 evaluable domains and no discrepant domain).",
        )

    siblings = list(group_rows) if group_rows else [row]
    group_size = len(siblings)
    pair_id = str(row.get("pair_id", "") or "").strip()

    eff_domains = [_effective_domain_rating(row, spec) for spec in DOMAIN_SPECS]
    n_discrepant = sum(1 for val in eff_domains if val == "discrepant")
    d2_val = eff_domains[1]

    has_complementary_sibling = False
    if group_size >= 2:
        for idx, spec in enumerate(DOMAIN_SPECS):
            my_rank = _DOMAIN_RANK.get(eff_domains[idx], 0)
            if eff_domains[idx] in {"partially_aligned", "discrepant"}:
                for sib in siblings:
                    if str(sib.get("pair_id", "") or "").strip() == pair_id:
                        continue
                    sib_val = _effective_domain_rating(sib, spec)
                    if _DOMAIN_RANK.get(sib_val, 0) > my_rank and sib_val in {"aligned", "partially_aligned"}:
                        has_complementary_sibling = True
                        break
            if has_complementary_sibling:
                break

    text_blob = " ".join(
        [
            str(row.get("primary_rationale", "") or ""),
            str(row.get("adjudication_notes", "") or ""),
            pub_title,
        ]
    )
    has_substudy_cue = bool(_SUBSTUDY_PATTERN.search(text_blob))
    has_contradiction_cue = bool(_CONTRADICTION_PATTERN.search(text_blob))

    if eff_overall == "discrepant":
        if has_substudy_cue:
            return (
                "preparatory_or_substudy",
                "Discrepant domains reflect a preparatory, validation, methodological, or narrow-scope sub-study rather than core protocol drift.",
            )
        if (
            group_size >= 2
            and has_complementary_sibling
            and not has_contradiction_cue
            and n_discrepant <= 2
            and d2_val != "discrepant"
        ):
            return (
                "preparatory_or_substudy",
                "Umbrella-partitioned multi-paper protocol where complementary domains are covered by sibling linked publication(s).",
            )
        return (
            "true_protocol_drift",
            "Core domain discrepancy (design, population, exposure, comparator, or outcome) not explained by preparatory sub-study or multi-paper partitioning.",
        )

    # eff_overall == "partially_aligned" (zero discrepant domains; unless overridden above)
    if has_substudy_cue:
        return (
            "preparatory_or_substudy",
            "Partial alignment reflects a preparatory, validation, staged, or narrow-scope sub-study covering a subset of protocol objectives.",
        )
    if group_size >= 2:
        return (
            "preparatory_or_substudy",
            "Umbrella-partitioned multi-paper protocol or narrow-scope partial alignment across sibling publications without core discrepancy.",
        )
    return (
        "preparatory_or_substudy",
        "Standalone partial scope narrowing or secondary omission without core domain discrepancy.",
    )


def _domain_union(ratings: Sequence[str]) -> str:
    if any(r == "aligned" for r in ratings):
        return "aligned"
    if any(r == "partially_aligned" for r in ratings):
        return "partially_aligned"
    if any(r == "discrepant" for r in ratings):
        return "discrepant"
    return "unverifiable"


def _worst_overall(ratings: Sequence[str]) -> str:
    best_rank = -1
    worst = "unverifiable"
    for r in ratings:
        rank = _WORST_OVERALL_RANK.get(r, 0)
        if rank > best_rank:
            best_rank = rank
            worst = r if r in DOMAIN_SET else "unverifiable"
    return worst


def _multiplicity_bucket(n_papers: int) -> str:
    if n_papers <= 1:
        return "1"
    if n_papers == 2:
        return "2"
    if n_papers == 3:
        return "3"
    if n_papers == 4:
        return "4"
    return "5+"


def _best_evidence_depth(rows: Sequence[dict[str, str]]) -> str:
    depths = {str(r.get("evidence_depth", "") or "").strip() for r in rows}
    if "full_text_oa" in depths:
        return "full_text_oa"
    if "abstract_only" in depths:
        return "abstract_only"
    return "metadata_only"


def compute_protocol_union_adherence(
    pair_rows: Sequence[dict[str, Any]],
    *,
    overrides_by_id: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Compute protocol-level domain union, worst-pair overall, and drift status for one protocol group."""
    grp = list(pair_rows)
    if not grp:
        raise ValueError("pair_rows must be non-empty")

    union_domains = [
        _domain_union([_effective_domain_rating(r, spec) for r in grp])
        for spec in DOMAIN_SPECS
    ]
    union_overall, union_n_eval = compute_overall_adherence(*union_domains)
    pair_overalls = [_effective_overall_rating(r) for r in grp]
    worst_overall = _worst_overall(pair_overalls)

    ov_map = overrides_by_id or {}
    pair_drifts: list[str] = []
    for r in grp:
        pid = str(r.get("pair_id", "") or "").strip()
        existing_dc = str(r.get("drift_classification", "") or "").strip()
        if existing_dc in DRIFT_CLASSIFICATION_SET and pid not in ov_map:
            pair_drifts.append(existing_dc)
        else:
            dc, _ = classify_pair_drift(
                r,
                group_rows=grp,
                override_row=ov_map.get(pid),
            )
            pair_drifts.append(dc)

    has_prep = any(dc == "preparatory_or_substudy" for dc in pair_drifts)
    has_true_drift = any(dc == "true_protocol_drift" for dc in pair_drifts)

    if has_true_drift:
        proto_drift_status = "true_protocol_drift"
    elif (
        has_prep
        or any(ov == "partially_aligned" for ov in pair_overalls)
        or union_overall == "partially_aligned"
    ):
        proto_drift_status = "partially_aligned_or_substudy"
    elif union_overall == "aligned" and not has_true_drift and not has_prep:
        proto_drift_status = "aligned"
    else:
        proto_drift_status = "unverifiable"

    return {
        "n_linked_original_research": len(grp),
        "union_d1": union_domains[0],
        "union_d2": union_domains[1],
        "union_d3": union_domains[2],
        "union_d4": union_domains[3],
        "union_d5": union_domains[4],
        "union_d6": union_domains[5],
        "union_n_evaluable_domains": union_n_eval,
        "union_overall_adherence": union_overall,
        "worst_overall_adherence": worst_overall,
        "has_preparatory_substudy": has_prep,
        "has_true_protocol_drift": has_true_drift,
        "protocol_drift_status": proto_drift_status,
        "pair_drifts": pair_drifts,
    }


def build_protocol_adherence_summary(
    reconciled_rows: Sequence[dict[str, str]] | None = None,
    *,
    processed_dir: Path | None = None,
    reconciled_path: Path | None = None,
    drift_override_path: Path | None = None,
    write_output: bool = True,
) -> dict[str, Any]:
    """Compute protocol-level union adherence, worst-pair adherence, and drift status (SPEC §2 R4 & §3.3)."""
    proc_dir, _, _ = _resolve_dirs(processed_dir=processed_dir)
    rec_file = (
        reconciled_path
        if reconciled_path is not None
        else proc_dir / "adherence_reconciled.csv"
    )
    rows_all = (
        list(reconciled_rows)
        if reconciled_rows is not None
        else read_csv_records(rec_file)
    )

    approved_path = proc_dir / "cprd_approved_studies.csv"
    approved_rows = read_csv_records(approved_path) if approved_path.exists() else []
    by_pair_key, by_slug, by_ref = _index_approved_studies(approved_rows)

    overrides_by_id: dict[str, dict[str, str]] = {}
    ov_path = (
        drift_override_path
        if drift_override_path is not None
        else proc_dir / "drift_override.csv"
    )
    if ov_path.exists():
        for ov_row in read_csv_records(ov_path):
            pid = str(ov_row.get("pair_id", "")).strip()
            if pid:
                overrides_by_id[pid] = ov_row

    # Filter strictly to Protocol pairs included in primary adherence
    results_protocol_rows: list[dict[str, str]] = []
    for row in rows_all:
        stype = str(row.get("study_type", "") or "").strip().lower()
        if stype != "protocol":
            continue
        inc_raw = row.get("include_in_primary_adherence", "")
        if str(inc_raw).strip():
            try:
                if not parse_bool_flag(inc_raw, allow_blank=True):
                    continue
            except ValueError:
                pass
        else:
            is_res_raw = row.get("is_results_publication", "")
            if str(is_res_raw).strip():
                try:
                    if not parse_bool_flag(is_res_raw, allow_blank=True):
                        continue
                except ValueError:
                    pass
        results_protocol_rows.append(row)

    grouped: dict[tuple[str, str], list[dict[str, str]]] = {}
    for row in results_protocol_rows:
        slug = str(row.get("study_slug", "") or "").strip()
        ref = str(row.get("study_reference_id", "") or "").strip()
        grouped.setdefault((slug, ref), []).append(row)

    summary_rows: list[dict[str, str]] = []
    multiplicity_dist: Counter[str] = Counter()
    union_counts: Counter[str] = Counter()
    worst_counts: Counter[str] = Counter()
    drift_status_counts: Counter[str] = Counter()
    union_domain_counts: dict[str, Counter[str]] = {
        spec[0]: Counter() for spec in DOMAIN_SPECS
    }
    by_mult_bucket: dict[str, list[dict[str, str]]] = {
        b: [] for b in ("1", "2", "3", "4", "5+")
    }
    by_best_depth: dict[str, list[dict[str, str]]] = {
        d: [] for d in EVIDENCE_DEPTH_VALUES
    }

    for (slug, ref) in sorted(grouped.keys()):
        grp = grouped[(slug, ref)]
        n_papers = len(grp)
        app = _lookup_approved(
            {"study_slug": slug, "study_reference_id": ref},
            by_pair_key,
            by_slug,
            by_ref,
        )
        approval_year = str(app.get("approval_year", "") or "").strip()
        temporal_stratum = _temporal_stratum_from_year(approval_year)

        link_origins = sorted(
            {
                str(r.get("link_origin", "") or "").strip() or "internal_existing"
                for r in grp
            }
        )
        pub_ids = [
            str(r.get("bibcite_id", "") or "").strip()
            or str(r.get("external_pub_id", "") or "").strip()
            for r in grp
        ]

        union_res = compute_protocol_union_adherence(grp, overrides_by_id=overrides_by_id)
        union_domains = [
            union_res["union_d1"],
            union_res["union_d2"],
            union_res["union_d3"],
            union_res["union_d4"],
            union_res["union_d5"],
            union_res["union_d6"],
        ]
        union_n_eval = union_res["union_n_evaluable_domains"]
        union_overall = union_res["union_overall_adherence"]
        worst_overall = union_res["worst_overall_adherence"]
        has_prep = union_res["has_preparatory_substudy"]
        has_true_drift = union_res["has_true_protocol_drift"]
        proto_drift_status = union_res["protocol_drift_status"]

        notes_parts: list[str] = []
        if n_papers == 1:
            notes_parts.append("Single results publication.")
        else:
            notes_parts.append(f"{n_papers} linked results publications.")
            if union_overall != worst_overall:
                notes_parts.append(
                    f"Union improves overall adherence from {worst_overall} to {union_overall}."
                )
        if has_prep:
            notes_parts.append("Includes preparatory/sub-study or partitioned paper(s).")
        if has_true_drift:
            notes_parts.append("Includes >=1 paper with true protocol drift.")

        out_row = {
            "study_slug": slug,
            "study_reference_id": ref,
            "approval_year": approval_year,
            "temporal_stratum": temporal_stratum,
            "n_linked_original_research": str(n_papers),
            "link_origins_json": json.dumps(link_origins),
            "linked_pub_ids_json": json.dumps(pub_ids),
            "union_d1": union_domains[0],
            "union_d2": union_domains[1],
            "union_d3": union_domains[2],
            "union_d4": union_domains[3],
            "union_d5": union_domains[4],
            "union_d6": union_domains[5],
            "union_n_evaluable_domains": str(union_n_eval),
            "union_overall_adherence": union_overall,
            "worst_overall_adherence": worst_overall,
            "has_preparatory_substudy": str(has_prep),
            "has_true_protocol_drift": str(has_true_drift),
            "protocol_drift_status": proto_drift_status,
            "multiplicity_notes": " ".join(notes_parts),
        }
        summary_rows.append(out_row)

        bucket = _multiplicity_bucket(n_papers)
        multiplicity_dist[bucket] += 1
        union_counts[union_overall] += 1
        worst_counts[worst_overall] += 1
        drift_status_counts[proto_drift_status] += 1
        for spec, val in zip(DOMAIN_SPECS, union_domains):
            union_domain_counts[spec[0]][val] += 1
        by_mult_bucket[bucket].append(out_row)
        by_best_depth[_best_evidence_depth(grp)].append(out_row)

    out_path = proc_dir / "protocol_adherence_summary.csv"
    if write_output:
        write_csv_records(out_path, summary_rows, PROTOCOL_ADHERENCE_SUMMARY_COLUMNS)

    def _agg_proto_rows(sub_rows: Sequence[dict[str, str]]) -> dict[str, Any]:
        denom = len(sub_rows)
        u_c = Counter(r["union_overall_adherence"] for r in sub_rows)
        w_c = Counter(r["worst_overall_adherence"] for r in sub_rows)
        d_c = Counter(r["protocol_drift_status"] for r in sub_rows)
        return {
            "denominator": denom,
            "union_overall_counts": {k: u_c.get(k, 0) for k in DOMAIN_VALUES},
            "union_overall_percentages": {
                k: (round(100.0 * u_c.get(k, 0) / denom, 2) if denom > 0 else 0.0)
                for k in DOMAIN_VALUES
            },
            "worst_overall_counts": {k: w_c.get(k, 0) for k in DOMAIN_VALUES},
            "worst_overall_percentages": {
                k: (round(100.0 * w_c.get(k, 0) / denom, 2) if denom > 0 else 0.0)
                for k in DOMAIN_VALUES
            },
            "protocol_drift_status_counts": {
                k: d_c.get(k, 0) for k in PROTOCOL_DRIFT_STATUS_VALUES
            },
            "protocol_drift_status_percentages": {
                k: (round(100.0 * d_c.get(k, 0) / denom, 2) if denom > 0 else 0.0)
                for k in PROTOCOL_DRIFT_STATUS_VALUES
            },
        }

    denom_total = len(summary_rows)
    multi_2plus_rows = [
        r for r in summary_rows if int(r["n_linked_original_research"]) >= 2
    ]
    strat_mult = {
        b: _agg_proto_rows(by_mult_bucket[b]) for b in ("1", "2", "3", "4", "5+")
    }
    strat_mult["2+"] = _agg_proto_rows(multi_2plus_rows)

    protocol_level_stats = {
        "denominator": denom_total,
        "multi_paper_protocols_count": len(multi_2plus_rows),
        "multiplicity_group_distribution": {
            b: multiplicity_dist.get(b, 0) for b in ("1", "2", "3", "4", "5+")
        },
        **_agg_proto_rows(summary_rows),
        "union_domain_counts": {
            spec[0]: {k: union_domain_counts[spec[0]].get(k, 0) for k in DOMAIN_VALUES}
            for spec in DOMAIN_SPECS
        },
        "union_domain_percentages": {
            spec[0]: {
                k: (
                    round(100.0 * union_domain_counts[spec[0]].get(k, 0) / denom_total, 2)
                    if denom_total > 0
                    else 0.0
                )
                for k in DOMAIN_VALUES
            }
            for spec in DOMAIN_SPECS
        },
        "stratified_by_multiplicity_group_size": strat_mult,
        "stratified_by_evidence_depth": {
            d: _agg_proto_rows(by_best_depth[d]) for d in EVIDENCE_DEPTH_VALUES
        },
    }

    return {
        "summary_path": str(out_path),
        "rows": summary_rows,
        "protocol_level": protocol_level_stats,
    }


def _compute_agreement_block(
    primary_domains: dict[str, list[str]],
    reviewer_domains: dict[str, list[str]],
    primary_overall: list[str],
    reviewer_overall: list[str],
    domain_agree_counts: list[int],
) -> dict[str, Any]:
    domain_agreement: dict[str, Any] = {}
    for short_name, p_col, _, _ in DOMAIN_SPECS:
        y1 = primary_domains[short_name]
        y2 = reviewer_domains[short_name]
        unweighted = compute_cohens_kappa(y1, y2, labels=DOMAIN_VALUES)
        weighted = compute_quadratic_weighted_kappa(y1, y2)
        domain_agreement[short_name] = {
            "domain_column": p_col,
            "n_pairs": unweighted["n_pairs"],
            "n_agree": unweighted["n_agree"],
            "percent_agreement": unweighted["percent_agreement"],
            "unweighted_kappa": unweighted["kappa"],
            "unweighted_zero_variance": unweighted["zero_variance"],
            "quadratic_weighted_kappa": weighted["weighted_kappa"],
            "n_both_evaluable": weighted["n_both_evaluable"],
            "weighted_zero_variance": weighted["zero_variance"],
            "confusion_matrix_4class": unweighted["confusion_matrix"],
        }

    overall_unweighted = compute_cohens_kappa(
        primary_overall,
        reviewer_overall,
        labels=DOMAIN_VALUES,
    )
    overall_weighted = compute_quadratic_weighted_kappa(
        primary_overall,
        reviewer_overall,
    )
    overall_agreement_stats = {
        "n_pairs": overall_unweighted["n_pairs"],
        "n_agree": overall_unweighted["n_agree"],
        "percent_agreement": overall_unweighted["percent_agreement"],
        "unweighted_kappa": overall_unweighted["kappa"],
        "unweighted_zero_variance": overall_unweighted["zero_variance"],
        "quadratic_weighted_kappa": overall_weighted["weighted_kappa"],
        "n_both_evaluable": overall_weighted["n_both_evaluable"],
        "weighted_zero_variance": overall_weighted["zero_variance"],
        "confusion_matrix_4class": overall_unweighted["confusion_matrix"],
    }

    return {
        "n_reviewed": len(primary_overall),
        "mean_domain_agreement_count": (
            round(sum(domain_agree_counts) / len(domain_agree_counts), 4)
            if domain_agree_counts
            else None
        ),
        "overall_adherence": overall_agreement_stats,
        "domains": domain_agreement,
    }


def _summarize_pair_sensitivity_block(rows: list[dict[str, str]]) -> dict[str, Any]:
    base = _summarize_adherence_subset(rows, use_adjudicated=True)
    denom = len(rows)
    drift_counts = Counter(
        str(r.get("drift_classification", "") or "").strip() or "unverifiable_insufficient_text"
        for r in rows
    )
    unadj_disc = base["overall_counts"].get("discrepant", 0)
    drift_adj_disc = drift_counts.get("true_protocol_drift", 0)
    return {
        **base,
        "drift_classification_counts": {
            k: drift_counts.get(k, 0) for k in DRIFT_CLASSIFICATION_VALUES
        },
        "drift_classification_percentages": {
            k: (round(100.0 * drift_counts.get(k, 0) / denom, 2) if denom > 0 else 0.0)
            for k in DRIFT_CLASSIFICATION_VALUES
        },
        "unadjusted_discrepant_count": unadj_disc,
        "unadjusted_discrepant_pct": round(100.0 * unadj_disc / denom, 2) if denom > 0 else 0.0,
        "drift_adjusted_discrepant_count": drift_adj_disc,
        "drift_adjusted_discrepant_pct": round(100.0 * drift_adj_disc / denom, 2) if denom > 0 else 0.0,
    }


def _summarize_adherence_subset(
    rows: list[dict[str, str]],
    *,
    use_adjudicated: bool = True,
) -> dict[str, Any]:
    """Compute adherence distribution counts & percentages for a subset of rows."""
    n_total = len(rows)
    depth_counts: Counter[str] = Counter()
    overall_counts: Counter[str] = Counter()
    domain_counts: dict[str, Counter[str]] = {
        spec[0]: Counter() for spec in DOMAIN_SPECS
    }
    stratified_depth: dict[str, dict[str, Any]] = {}

    d4_single_arm_count = 0
    for row in rows:
        depth = str(row.get("evidence_depth", "")).strip() or "unknown"
        depth_counts[depth] += 1

        if use_adjudicated:
            ov = str(row.get("adjudicated_overall", "")).strip() or "unresolved"
        else:
            ov = str(row.get("overall_adherence", "")).strip() or "uncoded"
        overall_counts[ov] += 1

        for short_name, p_col, _, a_col in DOMAIN_SPECS:
            col = a_col if use_adjudicated else p_col
            val = str(row.get(col, "")).strip() or "unresolved"
            domain_counts[short_name][val] += 1

        flag_raw = row.get("d4_single_arm_flag", "")
        if str(flag_raw).strip():
            try:
                if parse_bool_flag(flag_raw, allow_blank=True):
                    d4_single_arm_count += 1
            except ValueError:
                pass

    def _pct_map(counts: Counter[str], denom: int) -> dict[str, float]:
        out = {
            val: (round(100.0 * counts.get(val, 0) / denom, 2) if denom > 0 else 0.0)
            for val in DOMAIN_VALUES
        }
        if denom > 0 and counts.get("unresolved", 0) > 0:
            out["unresolved"] = round(100.0 * counts["unresolved"] / denom, 2)
        return out

    for depth in EVIDENCE_DEPTH_VALUES:
        sub = [r for r in rows if str(r.get("evidence_depth", "")).strip() == depth]
        sub_ov: Counter[str] = Counter()
        sub_dom: dict[str, dict[str, int]] = {
            spec[0]: {val: 0 for val in DOMAIN_VALUES} for spec in DOMAIN_SPECS
        }
        for r in sub:
            ov = (
                str(r.get("adjudicated_overall", "")).strip()
                if use_adjudicated
                else str(r.get("overall_adherence", "")).strip()
            ) or "unresolved"
            sub_ov[ov] += 1
            for short_name, p_col, _, a_col in DOMAIN_SPECS:
                col = a_col if use_adjudicated else p_col
                val = str(r.get(col, "")).strip()
                if val in sub_dom[short_name]:
                    sub_dom[short_name][val] += 1
        stratified_depth[depth] = {
            "denominator": len(sub),
            "overall_counts": {val: sub_ov.get(val, 0) for val in DOMAIN_VALUES},
            "overall_percentages": {
                val: (round(100.0 * sub_ov.get(val, 0) / len(sub), 2) if sub else 0.0)
                for val in DOMAIN_VALUES
            },
            "domain_counts": sub_dom,
        }

    return {
        "denominator": n_total,
        "by_evidence_depth": {d: depth_counts.get(d, 0) for d in EVIDENCE_DEPTH_VALUES},
        "overall_counts": {
            val: overall_counts.get(val, 0)
            for val in DOMAIN_VALUES
            if overall_counts.get(val, 0) >= 0
        }
        | (
            {"unresolved": overall_counts["unresolved"]}
            if overall_counts.get("unresolved", 0) > 0
            else {}
        ),
        "overall_percentages": _pct_map(overall_counts, n_total),
        "domain_counts": {
            short_name: {
                val: domain_counts[short_name].get(val, 0) for val in DOMAIN_VALUES
            }
            for short_name, _, _, _ in DOMAIN_SPECS
        },
        "domain_percentages": {
            short_name: {
                val: (
                    round(100.0 * domain_counts[short_name].get(val, 0) / n_total, 2)
                    if n_total > 0
                    else 0.0
                )
                for val in DOMAIN_VALUES
            }
            for short_name, _, _, _ in DOMAIN_SPECS
        },
        "stratified_by_evidence_depth": stratified_depth,
        "d4_single_arm_count": d4_single_arm_count,
    }


def reconcile(
    adjudications_path: Path | None = None,
    *,
    processed_dir: Path | None = None,
    tables_dir: Path | None = None,
    unified_linkage_path: Path | None = None,
    drift_override_path: Path | None = None,
) -> dict[str, Any]:
    """Deterministically merge primary & independent review, compute kappa & R4 multiplicity, and reconcile."""
    proc_dir, _, tbl_dir = _resolve_dirs(
        processed_dir=processed_dir,
        tables_dir=tables_dir,
    )
    scores_path = proc_dir / "adherence_scores.csv"
    review_path = proc_dir / "adherence_independent_review.csv"
    packets_path = proc_dir / "adherence_primary_packets.jsonl"
    review_manifest_path = proc_dir / "adherence_review_manifest.json"
    disagreements_path = proc_dir / "adherence_disagreements.jsonl"
    reconciled_path = proc_dir / "adherence_reconciled.csv"
    summary_path = tbl_dir / "adherence_summary.json"

    primary_validation = validate_primary(scores_path, processed_dir=proc_dir)
    if not primary_validation["valid"]:
        raise ValueError(
            "Primary adherence_scores.csv failed validation: "
            + "; ".join(primary_validation["errors"][:5])
        )
    if primary_validation["blank_rows"] > 0:
        raise ValueError("Primary adherence_scores.csv contains uncoded rows.")

    if not review_path.exists():
        raise FileNotFoundError(f"Independent review CSV not found: {review_path}")

    primary_rows = read_csv_records(scores_path)
    review_rows = read_csv_records(review_path)

    # Validate independent review rows strictly against §5.2 & §5.3
    review_by_id: dict[str, dict[str, str]] = {}
    review_errors: list[str] = []
    for idx, r_row in enumerate(review_rows, start=1):
        pid = str(r_row.get("pair_id", "")).strip() or f"review_row_{idx}"
        if pid in review_by_id:
            review_errors.append(f"Duplicate pair_id in independent review: {pid}")
        try:
            r_vals = [
                validate_domain_value(r_row.get(spec[2], ""), spec[2])
                for spec in DOMAIN_SPECS
            ]
            parse_bool_flag(
                r_row.get("reviewer_d4_single_arm_flag", ""), allow_blank=False
            )
            expected_ov, _ = compute_overall_adherence(*r_vals)
            stored_ov = str(r_row.get("reviewer_overall", "")).strip()
            if stored_ov != expected_ov:
                review_errors.append(
                    f"{pid}: reviewer_overall={stored_ov!r} != computed={expected_ov!r}"
                )
        except ValueError as exc:
            review_errors.append(f"{pid}: {exc}")
        review_by_id[pid] = r_row

    if review_errors:
        raise ValueError(
            "Independent review CSV failed validation: " + "; ".join(review_errors[:5])
        )

    primary_ids = {str(r.get("pair_id", "")).strip() for r in primary_rows}
    unknown_review_ids = set(review_by_id.keys()) - primary_ids
    if unknown_review_ids:
        raise ValueError(
            f"Independent review references unknown pair_ids: {sorted(unknown_review_ids)[:5]}"
        )

    # Optional adjudications CSV (explicit path or default data/processed/adjudications.csv)
    adj_by_id: dict[str, dict[str, str]] = {}
    resolved_adj_path = adjudications_path
    if resolved_adj_path is not None:
        if not resolved_adj_path.exists():
            raise FileNotFoundError(f"Adjudications CSV not found: {resolved_adj_path}")
    elif (proc_dir / "adjudications.csv").exists():
        resolved_adj_path = proc_dir / "adjudications.csv"

    if resolved_adj_path is not None:
        for a_row in read_csv_records(resolved_adj_path):
            pid = str(a_row.get("pair_id", "")).strip()
            if pid:
                adj_by_id[pid] = a_row

    # Optional drift_override.csv
    drift_overrides_by_id: dict[str, dict[str, str]] = {}
    ov_path = (
        drift_override_path
        if drift_override_path is not None
        else proc_dir / "drift_override.csv"
    )
    if ov_path.exists():
        for ov_row in read_csv_records(ov_path):
            pid = str(ov_row.get("pair_id", "")).strip()
            if pid:
                drift_overrides_by_id[pid] = ov_row

    # Linkage & packet metadata for R2/R4 enrichment
    linkage_by_id: dict[str, dict[str, str]] = {}
    linkage_path = _resolve_linkage_path(proc_dir, unified_linkage_path)
    if linkage_path.exists():
        for lrow in read_csv_records(linkage_path):
            pid = str(lrow.get("pair_id", "")).strip()
            if pid:
                linkage_by_id[pid] = lrow

    bib_classified_by_id: dict[str, dict[str, str]] = {}
    bib_cls_path = proc_dir / "bibliography_classified.csv"
    if bib_cls_path.exists():
        for row in read_csv_records(bib_cls_path):
            bid = str(row.get("bibcite_id", "")).strip()
            if bid:
                bib_classified_by_id[bid] = row

    packets_by_id: dict[str, dict[str, Any]] = {}
    if packets_path.exists():
        for pkt in read_jsonl(packets_path):
            pid = str(pkt.get("pair_id", "")).strip()
            if pid:
                packets_by_id[pid] = pkt

    # Review cohort attribution (baseline vs refresh)
    review_cohort_by_id: dict[str, str] = {}
    if review_manifest_path.exists():
        try:
            rev_manifest = json.loads(review_manifest_path.read_text(encoding="utf-8"))
            for pid in rev_manifest.get("baseline_pair_ids", []):
                review_cohort_by_id[str(pid)] = "baseline"
            for pid in rev_manifest.get("refresh_pair_ids", []):
                review_cohort_by_id[str(pid)] = "refresh"
        except (OSError, ValueError):
            pass

    reconciled_rows: list[dict[str, str]] = []
    disagreement_packets: list[dict[str, Any]] = []

    # Paired arrays for agreement & kappa across all reviewed pairs + cohorts
    def _empty_kappa_buffers() -> tuple[
        dict[str, list[str]],
        dict[str, list[str]],
        list[str],
        list[str],
        list[int],
    ]:
        return (
            {s[0]: [] for s in DOMAIN_SPECS},
            {s[0]: [] for s in DOMAIN_SPECS},
            [],
            [],
            [],
        )

    reviewed_primary_domains, reviewed_reviewer_domains, reviewed_primary_overall, reviewed_reviewer_overall, domain_agree_counts = _empty_kappa_buffers()
    cohort_buffers: dict[str, tuple[dict[str, list[str]], dict[str, list[str]], list[str], list[str], list[int]]] = {
        "baseline": _empty_kappa_buffers(),
        "refresh": _empty_kappa_buffers(),
    }

    consensus_count = 0
    disagreement_count = 0
    resolved_adj_count = 0
    unresolved_count = 0

    for p_row in primary_rows:
        pid = str(p_row.get("pair_id", "")).strip()
        out_row: dict[str, str] = {col: str(p_row.get(col, "") or "") for col in ADHERENCE_SCORES_COLUMNS}

        lrow = linkage_by_id.get(pid, {})
        pkt = packets_by_id.get(pid, {})
        stype = str(out_row.get("study_type", "") or "").strip()

        if pkt and "link_origin" in pkt:
            link_origin = str(pkt.get("link_origin", "") or "").strip() or "internal_existing"
            ext_pub_id = str(pkt.get("external_pub_id", "") or "").strip()
            content_type = str(pkt.get("publication_content_type", "") or "").strip() or "original_research"
            is_res_pub = bool(pkt.get("is_results_publication", True))
            inc_primary = bool(
                pkt.get(
                    "include_in_primary_adherence",
                    is_res_pub and stype.lower() == "protocol",
                )
            )
        else:
            link_origin, content_type, is_res_pub, inc_primary = (
                _resolve_pair_classification_flags(
                    lrow
                    or {
                        "bibcite_id": out_row.get("bibcite_id", ""),
                        "external_pub_id": "",
                    },
                    stype,
                    bib_classified_by_id=bib_classified_by_id,
                )
            )
            ext_pub_id = str(lrow.get("external_pub_id", "") or "").strip()

        out_row["link_origin"] = link_origin
        out_row["external_pub_id"] = ext_pub_id
        out_row["publication_content_type"] = content_type
        out_row["is_results_publication"] = str(is_res_pub)
        out_row["include_in_primary_adherence"] = str(inc_primary)

        r_row = review_by_id.get(pid)
        if r_row is None:
            for _, p_col, r_col, a_col in DOMAIN_SPECS:
                out_row[r_col] = ""
                out_row[a_col] = str(p_row.get(p_col, "")).strip()
            out_row["reviewer_overall"] = ""
            out_row["domain_agreement_count"] = ""
            out_row["overall_agreement_flag"] = ""
            adj_ov, _ = compute_overall_adherence(
                *(out_row[spec[3]] for spec in DOMAIN_SPECS)
            )
            out_row["adjudicated_overall"] = adj_ov
            out_row["adjudication_notes"] = "not_sampled_primary_retained"
            reconciled_rows.append(out_row)
            continue

        cohort_key = review_cohort_by_id.get(pid)
        if cohort_key not in ("baseline", "refresh"):
            cohort_key = "refresh" if link_origin in NEW_LINK_ORIGINS else "baseline"
        c_pdom, c_rdom, c_pov, c_rov, c_agree = cohort_buffers[cohort_key]

        # Record paired ratings for kappa
        n_dom_agree = 0
        discordant_domains: list[str] = []
        for short_name, p_col, r_col, _ in DOMAIN_SPECS:
            p_val = str(p_row.get(p_col, "")).strip()
            r_val = str(r_row.get(r_col, "")).strip()
            out_row[r_col] = r_val
            reviewed_primary_domains[short_name].append(p_val)
            reviewed_reviewer_domains[short_name].append(r_val)
            c_pdom[short_name].append(p_val)
            c_rdom[short_name].append(r_val)
            if p_val == r_val:
                n_dom_agree += 1
            else:
                discordant_domains.append(short_name)

        p_ov = str(p_row.get("overall_adherence", "")).strip()
        r_ov = str(r_row.get("reviewer_overall", "")).strip()
        out_row["reviewer_overall"] = r_ov
        reviewed_primary_overall.append(p_ov)
        reviewed_reviewer_overall.append(r_ov)
        c_pov.append(p_ov)
        c_rov.append(r_ov)

        ov_agree = p_ov == r_ov
        out_row["domain_agreement_count"] = str(n_dom_agree)
        out_row["overall_agreement_flag"] = str(ov_agree)
        domain_agree_counts.append(n_dom_agree)
        c_agree.append(n_dom_agree)

        has_disagreement = bool(discordant_domains) or (not ov_agree)
        if not has_disagreement:
            consensus_count += 1
            for _, p_col, _, a_col in DOMAIN_SPECS:
                out_row[a_col] = str(p_row.get(p_col, "")).strip()
            adj_ov, _ = compute_overall_adherence(
                *(out_row[spec[3]] for spec in DOMAIN_SPECS)
            )
            out_row["adjudicated_overall"] = adj_ov
            out_row["adjudication_notes"] = "consensus"
            if pid in adj_by_id and str(adj_by_id[pid].get("adjudication_notes", "")).strip():
                out_row["adjudication_notes"] = str(
                    adj_by_id[pid]["adjudication_notes"]
                ).strip()
        else:
            disagreement_count += 1
            a_row = adj_by_id.get(pid)
            adj_raw_vals = (
                [str(a_row.get(spec[3], "")).strip() for spec in DOMAIN_SPECS]
                if a_row is not None
                else []
            )
            if a_row is not None and any(v != "" for v in adj_raw_vals):
                adj_vals = [
                    validate_domain_value(val, spec[3])
                    for spec, val in zip(DOMAIN_SPECS, adj_raw_vals)
                ]
                computed_adj_ov, _ = compute_overall_adherence(*adj_vals)
                supplied_adj_ov = str(a_row.get("adjudicated_overall", "")).strip()
                if supplied_adj_ov and supplied_adj_ov != computed_adj_ov:
                    raise ValueError(
                        f"{pid}: adjudicated_overall={supplied_adj_ov!r} violates "
                        f"SPEC §5.3 computed={computed_adj_ov!r}"
                    )
                for spec, val in zip(DOMAIN_SPECS, adj_vals):
                    out_row[spec[3]] = val
                out_row["adjudicated_overall"] = computed_adj_ov
                out_row["adjudication_notes"] = (
                    str(a_row.get("adjudication_notes", "")).strip() or "adjudicated"
                )
                resolved_adj_count += 1
            else:
                # Default agreed domains; leave discordant domains unresolved
                for short_name, p_col, r_col, a_col in DOMAIN_SPECS:
                    p_val = str(p_row.get(p_col, "")).strip()
                    r_val = str(r_row.get(r_col, "")).strip()
                    out_row[a_col] = p_val if p_val == r_val else ""
                out_row["adjudicated_overall"] = ""
                out_row["adjudication_notes"] = "unresolved_disagreement"
                unresolved_count += 1

                disagreement_packets.append(
                    {
                        "pair_id": pid,
                        "study_reference_id": out_row["study_reference_id"],
                        "bibcite_id": out_row["bibcite_id"],
                        "external_pub_id": out_row["external_pub_id"],
                        "link_origin": out_row["link_origin"],
                        "study_type": out_row["study_type"],
                        "evidence_depth": out_row["evidence_depth"],
                        "discordant_domains": discordant_domains,
                        "overall_agreement_flag": ov_agree,
                        "primary_scores": {
                            spec[0]: out_row[spec[1]] for spec in DOMAIN_SPECS
                        }
                        | {
                            "overall_adherence": p_ov,
                            "primary_rationale": out_row["primary_rationale"],
                        },
                        "reviewer_scores": {
                            spec[0]: out_row[spec[2]] for spec in DOMAIN_SPECS
                        }
                        | {
                            "reviewer_overall": r_ov,
                            "reviewer_rationale": str(
                                r_row.get("reviewer_rationale", "") or ""
                            ),
                        },
                        "protocol": pkt.get("protocol", {}),
                        "publication": pkt.get("publication", {}),
                    }
                )

        reconciled_rows.append(out_row)

    # Populate R4 multiplicity_group_size and drift_classification across all reconciled rows
    results_groups: dict[tuple[str, str], list[dict[str, str]]] = {}
    for out_row in reconciled_rows:
        if (
            str(out_row.get("study_type", "")).strip().lower() == "protocol"
            and out_row.get("include_in_primary_adherence") == "True"
        ):
            key = (
                str(out_row.get("study_slug", "")).strip(),
                str(out_row.get("study_reference_id", "")).strip(),
            )
            results_groups.setdefault(key, []).append(out_row)

    for out_row in reconciled_rows:
        pid = str(out_row.get("pair_id", "")).strip()
        key = (
            str(out_row.get("study_slug", "")).strip(),
            str(out_row.get("study_reference_id", "")).strip(),
        )
        grp = results_groups.get(key)
        if out_row.get("include_in_primary_adherence") == "True" and grp:
            out_row["multiplicity_group_size"] = str(len(grp))
        else:
            out_row["multiplicity_group_size"] = "0" if out_row.get("include_in_primary_adherence") == "False" else "1"

        pub_title = str(
            (packets_by_id.get(pid, {}).get("publication") or {}).get("title", "")
            or linkage_by_id.get(pid, {}).get("pub_title", "")
            or ""
        )
        override_row = drift_overrides_by_id.get(pid) or adj_by_id.get(pid)
        if override_row is not None and not str(override_row.get("drift_classification", "") or "").strip():
            override_row = None

        drift_cls, drift_rat = classify_pair_drift(
            out_row,
            group_rows=grp or [out_row],
            pub_title=pub_title,
            override_row=override_row,
        )
        out_row["drift_classification"] = drift_cls
        out_row["drift_rationale"] = drift_rat

    write_csv_records(
        reconciled_path,
        reconciled_rows,
        ADHERENCE_RECONCILED_EXTENDED_COLUMNS,
    )
    write_jsonl(disagreements_path, disagreement_packets)

    # Build R4 protocol_adherence_summary.csv
    proto_summary_res = build_protocol_adherence_summary(
        reconciled_rows,
        processed_dir=proc_dir,
        drift_override_path=ov_path if ov_path.exists() else None,
        write_output=True,
    )

    # Inter-rater agreement & kappa metrics (overall + baseline/refresh cohorts)
    overall_ira = _compute_agreement_block(
        reviewed_primary_domains,
        reviewed_reviewer_domains,
        reviewed_primary_overall,
        reviewed_reviewer_overall,
        domain_agree_counts,
    )
    baseline_ira = _compute_agreement_block(*cohort_buffers["baseline"])
    refresh_ira = _compute_agreement_block(*cohort_buffers["refresh"])

    # Separate Protocol vs Feasibility Study and Results-only vs All-linked subsets
    protocol_all_reconciled = [
        r
        for r in reconciled_rows
        if str(r.get("study_type", "")).strip().lower() == "protocol"
    ]
    results_protocol_reconciled = [
        r
        for r in protocol_all_reconciled
        if r.get("include_in_primary_adherence") == "True"
    ]
    non_results_protocol_reconciled = [
        r
        for r in protocol_all_reconciled
        if r.get("include_in_primary_adherence") != "True"
    ]
    feasibility_reconciled = [
        r
        for r in reconciled_rows
        if str(r.get("study_type", "")).strip().lower() != "protocol"
    ]

    internal_results_reconciled = [
        r
        for r in results_protocol_reconciled
        if str(r.get("link_origin", "")).startswith("internal")
    ]
    external_results_reconciled = [
        r
        for r in results_protocol_reconciled
        if str(r.get("link_origin", "")).startswith("external")
    ]
    internal_existing_count = sum(
        1 for r in results_protocol_reconciled if r.get("link_origin") == "internal_existing"
    )
    internal_recovered_count = sum(
        1 for r in results_protocol_reconciled if r.get("link_origin") == "internal_recovered"
    )

    protocol_summary = _summarize_adherence_subset(
        results_protocol_reconciled, use_adjudicated=True
    )
    protocol_summary["primary_before_adjudication"] = _summarize_adherence_subset(
        results_protocol_reconciled, use_adjudicated=False
    )

    feasibility_summary = _summarize_adherence_subset(
        feasibility_reconciled, use_adjudicated=True
    )

    summary_payload: dict[str, Any] = {
        "generated_utc": utc_now_iso(),
        "reconciled_csv": str(reconciled_path),
        "protocol_summary_csv": proto_summary_res["summary_path"],
        "disagreements_jsonl": str(disagreements_path),
        "scope": {
            "total_linked_pairs": len(reconciled_rows),
            "protocol_pairs_count": len(protocol_all_reconciled),
            "results_protocol_pairs_count": len(results_protocol_reconciled),
            "non_results_protocol_pairs_count": len(non_results_protocol_reconciled),
            "feasibility_study_pairs_count": len(feasibility_reconciled),
            "unique_results_protocols_count": proto_summary_res["protocol_level"]["denominator"],
            "multi_paper_protocols_count": proto_summary_res["protocol_level"]["multi_paper_protocols_count"],
            "internal_existing_pairs_count": internal_existing_count,
            "internal_recovered_pairs_count": internal_recovered_count,
            "external_pairs_count": len(external_results_reconciled),
            "reviewed_pairs_count": len(reviewed_primary_overall),
            "consensus_pairs_count": consensus_count,
            "disagreement_pairs_count": disagreement_count,
            "resolved_adjudicated_pairs_count": resolved_adj_count,
            "unresolved_disagreement_pairs_count": unresolved_count,
        },
        "protocol_adherence": protocol_summary,
        "protocol_adherence_all_linked_items": _summarize_adherence_subset(
            protocol_all_reconciled, use_adjudicated=True
        ),
        "feasibility_study_adherence": feasibility_summary,
        "pair_level_sensitivity": {
            "results_only": _summarize_pair_sensitivity_block(results_protocol_reconciled),
            "all_linked_including_non_results": _summarize_pair_sensitivity_block(protocol_all_reconciled),
            "internal_results": _summarize_pair_sensitivity_block(internal_results_reconciled),
            "external_results": _summarize_pair_sensitivity_block(external_results_reconciled),
        },
        "protocol_level": proto_summary_res["protocol_level"],
        "inter_rater_agreement": {
            **overall_ira,
            "cohorts": {
                "baseline": baseline_ira,
                "refresh": refresh_ira,
            },
        },
    }

    write_json(summary_path, summary_payload)
    return summary_payload
