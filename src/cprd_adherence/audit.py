"""Stratified linkage audit packet preparation and IPW/Wilson scoring."""

from __future__ import annotations

import math
import os
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import quote_plus

import numpy as np

from cprd_adherence import config as _cfg
from cprd_adherence.linkage import (
    TfidfTitleIndex,
    extract_approved_surnames,
    extract_bibliography_surnames,
    load_sections_by_bibcite,
    match_author_surnames,
    parse_int_year,
    parse_json_list,
)

STRATUM_A = "A_tier1"
STRATUM_B = "B_tier2"
STRATUM_C = "C_unmatched_approved_2015_2022"
STRATUM_D = "D_unmatched_bib_2016_plus"

ALL_STRATA: tuple[str, ...] = (STRATUM_A, STRATUM_B, STRATUM_C, STRATUM_D)

LINKAGE_AUDIT_SAMPLE_COLUMNS: list[str] = [
    "audit_stratum",
    "record_type",
    "record_id",
    "paired_id",
    "auto_tier",
    "audit_label",
    "is_false_positive",
    "is_false_negative",
    "auditor_notes",
]

VALID_AUDIT_LABELS: frozenset[str] = frozenset(
    {
        "true_match",
        "false_positive",
        "missed_match_fn",
        "confirmed_unmatched",
        "indeterminate",
    }
)

Z_95 = 1.959963984540054


def _get_processed_dir() -> Path:
    env_root = os.environ.get("CPRD_PROJECT_ROOT")
    if env_root:
        return Path(env_root).resolve() / "data" / "processed"
    return _cfg.PROCESSED_DIR


def _get_tables_dir() -> Path:
    env_root = os.environ.get("CPRD_PROJECT_ROOT")
    if env_root:
        return Path(env_root).resolve() / "outputs" / "tables"
    return _cfg.TABLES_DIR


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val or "").strip().lower() in {"true", "1", "yes"}


def _parse_bool_optional(val: Any) -> bool | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    cleaned = str(val).strip().lower()
    if not cleaned:
        return None
    if cleaned in {"true", "1", "yes"}:
        return True
    if cleaned in {"false", "0", "no"}:
        return False
    return None


def canonicalize_audit_stratum(raw: str) -> str:
    """Map stratum aliases to canonical stratum identifiers."""
    low = str(raw or "").strip().lower()
    if low in {STRATUM_A.lower(), "a", "stratum_a", "tier1", "tier_1"} or low.startswith("a_") or "tier1" in low:
        return STRATUM_A
    if low in {STRATUM_B.lower(), "b", "stratum_b", "tier2", "tier_2"} or low.startswith("b_") or "tier2" in low:
        return STRATUM_B
    if low in {STRATUM_C.lower(), "c", "stratum_c"} or low.startswith("c_") or "unmatched_approved" in low:
        return STRATUM_C
    if low in {STRATUM_D.lower(), "d", "stratum_d"} or low.startswith("d_") or "unmatched_bib" in low:
        return STRATUM_D
    raise ValueError(f"Unrecognised audit_stratum: {raw!r}")


def wilson_score_interval(
    successes: int,
    total: int,
    z: float = Z_95,
) -> tuple[float | None, float | None]:
    """Compute exact 95% Wilson score confidence interval for a binomial proportion."""
    if total <= 0:
        return None, None
    p = float(successes) / float(total)
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) / total) + (z2 / (4.0 * total * total)))) / denom
    lo = max(0.0, round(center - half, 6))
    hi = min(1.0, round(center + half, 6))
    return lo, hi


def _build_approved_packet_context(rec: dict[str, Any]) -> dict[str, Any]:
    return {
        "study_slug": rec.get("study_slug", ""),
        "study_reference_id": rec.get("study_reference_id", ""),
        "study_type": rec.get("study_type", ""),
        "approval_date_iso": rec.get("approval_date_iso", ""),
        "approval_year": rec.get("approval_year", ""),
        "title": rec.get("title", ""),
        "chief_investigator": rec.get("chief_investigator", ""),
        "corresponding_applicant": rec.get("corresponding_applicant", ""),
        "collaborators_raw": rec.get("collaborators_raw", ""),
        "institutions": parse_json_list(rec.get("institutions_json")),
        "investigator_surnames": extract_approved_surnames(rec),
        "linkages": rec.get("linkages", ""),
        "lay_summary": rec.get("lay_summary", ""),
        "technical_summary": rec.get("technical_summary", ""),
        "health_outcomes": rec.get("health_outcomes", ""),
        "detail_url": rec.get("detail_url", ""),
    }


def _build_bib_packet_context(
    rec: dict[str, Any],
    sections_by_bibcite: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    bib_id = str(rec.get("bibcite_id", "")).strip()
    sec = sections_by_bibcite.get(bib_id, {})
    return {
        "bibcite_id": bib_id,
        "title": rec.get("title", ""),
        "publication_year": rec.get("publication_year", ""),
        "journal": rec.get("journal", ""),
        "doi": rec.get("doi", ""),
        "pmid": rec.get("pmid", ""),
        "authors_raw": rec.get("authors_raw", ""),
        "enriched_authors_full": rec.get("enriched_authors_full", ""),
        "author_surnames": extract_bibliography_surnames(rec),
        "enriched_affiliations": parse_json_list(rec.get("enriched_affiliations_json")),
        "topics_raw": rec.get("topics_raw", ""),
        "enriched_abstract": rec.get("enriched_abstract", ""),
        "enriched_methods_text": sec.get("methods_text_full") or rec.get("enriched_methods_text", ""),
        "enriched_ethics_text": sec.get("ethics_text_full") or rec.get("enriched_ethics_text", ""),
        "detail_url": rec.get("detail_url", ""),
    }


def _make_external_search_links_for_protocol(proto: dict[str, Any]) -> dict[str, str]:
    title = str(proto.get("title", "") or "").strip()
    ci = str(proto.get("chief_investigator", "") or "").strip()
    query_terms = " ".join(part for part in (title[:120], ci.split(";")[0].strip(), "CPRD") if part)
    q = quote_plus(query_terms)
    return {
        "pubmed_search_url": f"https://pubmed.ncbi.nlm.nih.gov/?term={q}",
        "epmc_search_url": f"https://europepmc.org/search?query={q}",
    }


def _make_external_search_link_for_bib(bib: dict[str, Any]) -> str:
    title = str(bib.get("title", "") or "").strip()
    q = quote_plus(title[:100])
    return f"https://www.cprd.com/approved-studies?combine={q}"


def prepare_audit(
    seed: int = 42,
    n_tier1: int = 40,
    n_tier2: int = 50,
    n_unmatched_studies: int = 50,
    n_unmatched_bib: int = 50,
    processed_dir: Path | None = None,
    bibliography_path: Path | None = None,
    sections_path: Path | None = None,
    packets_path: Path | None = None,
    sample_csv_path: Path | None = None,
) -> dict[str, Any]:
    """Generate stratified blind audit packets and blank audit CSV template."""
    proc_dir = processed_dir or _get_processed_dir()
    approved_rows = _cfg.read_csv_records(proc_dir / "cprd_approved_studies.csv")
    if bibliography_path is not None:
        bib_path = bibliography_path
    else:
        enriched_default = proc_dir / "bibliography_enriched.csv"
        bib_path = (
            enriched_default
            if enriched_default.exists()
            else (proc_dir / "cprd_bibliography.csv")
        )
    bib_rows = _cfg.read_csv_records(bib_path)
    pairs_rows = _cfg.read_csv_records(proc_dir / "linkage_pairs.csv")
    proto_sum_rows = _cfg.read_csv_records(proc_dir / "protocol_linkage_summary.csv")
    bib_sum_rows = _cfg.read_csv_records(proc_dir / "bibliography_linkage_summary.csv")
    sections_map = load_sections_by_bibcite(sections_path)

    # Lookup indices
    approved_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    approved_by_slug: dict[str, dict[str, Any]] = {}
    for row in approved_rows:
        slug = str(row.get("study_slug", "")).strip()
        ref = str(row.get("study_reference_id", "")).strip()
        approved_by_key[(slug, ref)] = row
        if slug:
            approved_by_slug[slug] = row

    bib_by_id: dict[str, dict[str, Any]] = {
        str(row.get("bibcite_id", "")).strip(): row for row in bib_rows
    }

    # Build deterministic stratum populations
    pop_a = sorted(
        [r for r in pairs_rows if r.get("match_tier") in {"Tier 1A", "Tier 1B"}],
        key=lambda r: str(r.get("pair_id", "")),
    )
    pop_b = sorted(
        [r for r in pairs_rows if r.get("match_tier") in {"Tier 2A", "Tier 2B"}],
        key=lambda r: str(r.get("pair_id", "")),
    )
    pop_c = sorted(
        [
            r
            for r in proto_sum_rows
            if not _parse_bool(r.get("is_linked"))
            and (yr := parse_int_year(r.get("approval_year"))) is not None
            and 2015 <= yr <= 2022
        ],
        key=lambda r: (str(r.get("study_slug", "")), str(r.get("study_reference_id", ""))),
    )
    pop_d = sorted(
        [
            r
            for r in bib_sum_rows
            if not _parse_bool(r.get("is_linked"))
            and (yr := parse_int_year(r.get("publication_year"))) is not None
            and yr >= 2016
        ],
        key=lambda r: (
            (0, int(str(r.get("bibcite_id", "0"))))
            if str(r.get("bibcite_id", "")).isdigit()
            else (1, str(r.get("bibcite_id", "")))
        ),
    )

    rng = random.Random(seed)
    sample_a = rng.sample(pop_a, min(n_tier1, len(pop_a)))
    sample_b = rng.sample(pop_b, min(n_tier2, len(pop_b)))
    sample_c = rng.sample(pop_c, min(n_unmatched_studies, len(pop_c)))
    sample_d = rng.sample(pop_d, min(n_unmatched_bib, len(pop_d)))

    # Precompute TF-IDF indices across ALL years for Stratum C and Stratum D candidate retrieval
    bib_surnames_list = [extract_bibliography_surnames(b) for b in bib_rows]
    proto_surnames_list = [extract_approved_surnames(p) for p in approved_rows]

    bib_tfidf = TfidfTitleIndex([str(b.get("title", "") or "") for b in bib_rows]) if sample_c else None
    proto_tfidf = TfidfTitleIndex([str(p.get("title", "") or "") for p in approved_rows]) if sample_d else None

    c_sim_matrix = (
        bib_tfidf.query_batch(
            [
                str(
                    approved_by_key.get(
                        (str(r["study_slug"]).strip(), str(r["study_reference_id"]).strip()),
                        approved_by_slug.get(str(r["study_slug"]).strip(), {}),
                    ).get("title", "")
                    or ""
                )
                for r in sample_c
            ]
        )
        if (sample_c and bib_tfidf is not None)
        else np.zeros((0, len(bib_rows)), dtype=np.float64)
    )

    d_sim_matrix = (
        proto_tfidf.query_batch(
            [
                str(bib_by_id.get(str(r["bibcite_id"]).strip(), {}).get("title", "") or "")
                for r in sample_d
            ]
        )
        if (sample_d and proto_tfidf is not None)
        else np.zeros((0, len(approved_rows)), dtype=np.float64)
    )

    packets: list[dict[str, Any]] = []
    template_rows: list[dict[str, Any]] = []

    # Stratum A & B packets (deliberately omit auto_tier, composite_score, tie_flag, match_rationale)
    for stratum_name, sampled_pairs in ((STRATUM_A, sample_a), (STRATUM_B, sample_b)):
        for pair in sampled_pairs:
            slug = str(pair.get("study_slug", "")).strip()
            ref_id = str(pair.get("study_reference_id", "")).strip()
            bib_id = str(pair.get("bibcite_id", "")).strip()
            proto_raw = approved_by_key.get((slug, ref_id)) or approved_by_slug.get(slug, {})
            bib_raw = bib_by_id.get(bib_id, {})
            rec_id = ref_id or slug

            packets.append(
                {
                    "audit_stratum": stratum_name,
                    "record_type": "pair",
                    "record_id": rec_id,
                    "paired_id": bib_id,
                    "approved_study": _build_approved_packet_context(proto_raw),
                    "bibliography": _build_bib_packet_context(bib_raw, sections_map),
                }
            )
            template_rows.append(
                {
                    "audit_stratum": stratum_name,
                    "record_type": "pair",
                    "record_id": rec_id,
                    "paired_id": bib_id,
                    "auto_tier": pair.get("match_tier", ""),
                    "audit_label": "",
                    "is_false_positive": "",
                    "is_false_negative": "",
                    "auditor_notes": "",
                }
            )

    # Stratum C packets (unmatched approved studies 2015-2022 + top-10 bibliography candidates)
    for idx, row in enumerate(sample_c):
        slug = str(row.get("study_slug", "")).strip()
        ref_id = str(row.get("study_reference_id", "")).strip()
        proto_raw = approved_by_key.get((slug, ref_id)) or approved_by_slug.get(slug, {})
        proto_surnames = extract_approved_surnames(proto_raw)
        denom = min(3, len(proto_surnames))
        sim_row = c_sim_matrix[idx] if len(bib_rows) > 0 else np.empty(0)

        scored_cands: list[tuple[float, int, float, int]] = []
        for b_idx, b_row in enumerate(bib_rows):
            matched = match_author_surnames(proto_surnames, bib_surnames_list[b_idx])
            surname_norm = min(1.0, len(matched) / denom) if denom > 0 else 0.0
            tfidf_val = float(sim_row[b_idx]) if b_idx < len(sim_row) else 0.0
            rank_score = 0.60 * tfidf_val + 0.40 * surname_norm
            scored_cands.append((rank_score, len(matched), tfidf_val, b_idx))

        scored_cands.sort(key=lambda x: (-x[0], -x[1], -x[2], str(bib_rows[x[3]].get("bibcite_id", ""))))
        top10 = []
        for rank_score, overlap_cnt, tfidf_val, b_idx in scored_cands[:10]:
            cand_bib = bib_rows[b_idx]
            top10.append(
                {
                    "bibcite_id": str(cand_bib.get("bibcite_id", "")),
                    "title": cand_bib.get("title", ""),
                    "publication_year": cand_bib.get("publication_year", ""),
                    "authors_raw": cand_bib.get("authors_raw", ""),
                    "doi": cand_bib.get("doi", ""),
                    "pmid": cand_bib.get("pmid", ""),
                    "topics_raw": cand_bib.get("topics_raw", ""),
                    "enriched_abstract": cand_bib.get("enriched_abstract", ""),
                    "surname_overlap_count": overlap_cnt,
                    "title_tfidf_similarity": round(tfidf_val, 4),
                    "rank_score": round(rank_score, 4),
                }
            )

        rec_id = ref_id or slug
        search_links = _make_external_search_links_for_protocol(proto_raw)
        packets.append(
            {
                "audit_stratum": STRATUM_C,
                "record_type": "approved_study",
                "record_id": rec_id,
                "paired_id": "",
                "approved_study": _build_approved_packet_context(proto_raw),
                "pubmed_search_url": search_links["pubmed_search_url"],
                "epmc_search_url": search_links["epmc_search_url"],
                "top_10_candidates": top10,
            }
        )
        template_rows.append(
            {
                "audit_stratum": STRATUM_C,
                "record_type": "approved_study",
                "record_id": rec_id,
                "paired_id": "",
                "auto_tier": "unmatched",
                "audit_label": "",
                "is_false_positive": "",
                "is_false_negative": "",
                "auditor_notes": "",
            }
        )

    # Stratum D packets (unmatched bibliography >= 2016 + top-10 approved study candidates)
    for idx, row in enumerate(sample_d):
        bib_id = str(row.get("bibcite_id", "")).strip()
        bib_raw = bib_by_id.get(bib_id, {})
        bib_surnames = extract_bibliography_surnames(bib_raw)
        sim_row = d_sim_matrix[idx] if len(approved_rows) > 0 else np.empty(0)

        scored_cands: list[tuple[float, int, float, int]] = []
        for p_idx, p_row in enumerate(approved_rows):
            p_surnames = proto_surnames_list[p_idx]
            matched = match_author_surnames(p_surnames, bib_surnames)
            denom = min(3, len(p_surnames))
            surname_norm = min(1.0, len(matched) / denom) if denom > 0 else 0.0
            tfidf_val = float(sim_row[p_idx]) if p_idx < len(sim_row) else 0.0
            rank_score = 0.60 * tfidf_val + 0.40 * surname_norm
            scored_cands.append((rank_score, len(matched), tfidf_val, p_idx))

        scored_cands.sort(
            key=lambda x: (
                -x[0],
                -x[1],
                -x[2],
                str(approved_rows[x[3]].get("study_reference_id", "")),
            )
        )
        top10 = []
        for rank_score, overlap_cnt, tfidf_val, p_idx in scored_cands[:10]:
            cand_proto = approved_rows[p_idx]
            top10.append(
                {
                    "study_reference_id": cand_proto.get("study_reference_id", ""),
                    "study_slug": cand_proto.get("study_slug", ""),
                    "study_type": cand_proto.get("study_type", ""),
                    "approval_year": cand_proto.get("approval_year", ""),
                    "title": cand_proto.get("title", ""),
                    "chief_investigator": cand_proto.get("chief_investigator", ""),
                    "institutions": parse_json_list(cand_proto.get("institutions_json")),
                    "lay_summary": cand_proto.get("lay_summary", ""),
                    "technical_summary": cand_proto.get("technical_summary", ""),
                    "surname_overlap_count": overlap_cnt,
                    "title_tfidf_similarity": round(tfidf_val, 4),
                    "rank_score": round(rank_score, 4),
                }
            )

        packets.append(
            {
                "audit_stratum": STRATUM_D,
                "record_type": "bibliography",
                "record_id": bib_id,
                "paired_id": "",
                "bibliography": _build_bib_packet_context(bib_raw, sections_map),
                "cprd_approved_studies_search_url": _make_external_search_link_for_bib(bib_raw),
                "top_10_candidates": top10,
            }
        )
        template_rows.append(
            {
                "audit_stratum": STRATUM_D,
                "record_type": "bibliography",
                "record_id": bib_id,
                "paired_id": "",
                "auto_tier": "unmatched",
                "audit_label": "",
                "is_false_positive": "",
                "is_false_negative": "",
                "auditor_notes": "",
            }
        )

    out_packets = packets_path or (proc_dir / "linkage_audit_packets.jsonl")
    out_sample = sample_csv_path or (proc_dir / "linkage_audit_sample.csv")
    _cfg.write_jsonl(out_packets, packets)
    _cfg.write_csv_records(out_sample, template_rows, LINKAGE_AUDIT_SAMPLE_COLUMNS)

    return {
        "seed": seed,
        "population_counts": {
            STRATUM_A: len(pop_a),
            STRATUM_B: len(pop_b),
            STRATUM_C: len(pop_c),
            STRATUM_D: len(pop_d),
        },
        "sample_counts": {
            STRATUM_A: len(sample_a),
            STRATUM_B: len(sample_b),
            STRATUM_C: len(sample_c),
            STRATUM_D: len(sample_d),
        },
        "total_sampled": len(template_rows),
        "outputs": {
            "linkage_audit_packets": str(out_packets),
            "linkage_audit_sample": str(out_sample),
        },
    }


def _extract_outcome_arrays(
    audit_rows: Sequence[dict[str, Any]],
) -> tuple[dict[str, list[int]], dict[str, dict[str, int]]]:
    """Parse audit rows into binary FP/FN arrays per stratum and summary counts."""
    outcomes: dict[str, list[int]] = {s: [] for s in ALL_STRATA}
    counts: dict[str, dict[str, int]] = {
        s: {
            "sample_n": 0,
            "evaluable_n": 0,
            "indeterminate_n": 0,
            "unevaluated_n": 0,
            "positive_error_n": 0,  # fp_count for A/B, fn_count for C/D
            "negative_error_n": 0,  # tp_count for A/B, confirmed_unmatched for C/D
        }
        for s in ALL_STRATA
    }

    for row in audit_rows:
        stratum = canonicalize_audit_stratum(str(row.get("audit_stratum", "")))
        counts[stratum]["sample_n"] += 1
        label = str(row.get("audit_label", "") or "").strip().lower()
        fp_flag = _parse_bool_optional(row.get("is_false_positive"))
        fn_flag = _parse_bool_optional(row.get("is_false_negative"))

        if not label and fp_flag is None and fn_flag is None:
            counts[stratum]["unevaluated_n"] += 1
            continue

        if label and label not in VALID_AUDIT_LABELS:
            raise ValueError(
                f"Invalid audit_label {label!r} for record {row.get('record_id')!r}; "
                f"expected one of {sorted(VALID_AUDIT_LABELS)}"
            )

        if label == "indeterminate":
            counts[stratum]["indeterminate_n"] += 1
            continue

        if stratum in {STRATUM_A, STRATUM_B}:
            if label == "false_positive" or (not label and fp_flag is True):
                err = 1
            elif label == "true_match" or (not label and fp_flag is False):
                err = 0
            else:
                raise ValueError(
                    f"Incompatible label {label!r} for precision stratum {stratum}"
                )
        else:
            if label == "missed_match_fn" or (not label and fn_flag is True):
                err = 1
            elif label == "confirmed_unmatched" or (not label and fn_flag is False):
                err = 0
            else:
                raise ValueError(
                    f"Incompatible label {label!r} for recall stratum {stratum}"
                )

        counts[stratum]["evaluable_n"] += 1
        if err == 1:
            counts[stratum]["positive_error_n"] += 1
        else:
            counts[stratum]["negative_error_n"] += 1
        outcomes[stratum].append(err)

    return outcomes, counts


def _compute_ipw_point_estimates(
    p_a: float | None,
    p_b: float | None,
    fn_c: float | None,
    fn_d: float | None,
    weights: dict[str, int],
) -> dict[str, float | None]:
    n_a = weights["N_A"]
    n_b = weights["N_B"]
    n_c_unmatched = weights["N_C_unmatched"]
    n_d_unmatched = weights["N_D_unmatched"]
    n_p_t1 = weights["N_protocol_2015_2022_matched_t1"]
    n_p_t2 = weights["N_protocol_2015_2022_matched_t2"]
    n_b_t1 = weights["N_bib_2016_plus_matched_t1"]
    n_b_t2 = weights["N_bib_2016_plus_matched_t2"]

    # IPW Overall Precision across Strata A & B
    prec_num = 0.0
    prec_den = 0.0
    if n_a > 0 and p_a is not None:
        prec_num += n_a * p_a
        prec_den += n_a
    if n_b > 0 and p_b is not None:
        prec_num += n_b * p_b
        prec_den += n_b
    overall_precision = (prec_num / prec_den) if prec_den > 0 else None
    overall_fp_rate = (1.0 - overall_precision) if overall_precision is not None else None

    # Effective precision estimates (fall back cleanly if one tier has 0 population)
    eff_pa = p_a if p_a is not None else (p_b if p_b is not None else 1.0)
    eff_pb = p_b if p_b is not None else (p_a if p_a is not None else 1.0)

    # Approved Studies 2015-2022 IPW Recall
    tp_proto = (n_p_t1 * eff_pa) + (n_p_t2 * eff_pb)
    fn_proto = (n_c_unmatched * fn_c) if (n_c_unmatched > 0 and fn_c is not None) else 0.0
    proto_denom = tp_proto + fn_proto
    if (n_p_t1 + n_p_t2 + n_c_unmatched) > 0 and proto_denom > 0 and (fn_c is not None or n_c_unmatched == 0):
        proto_recall: float | None = tp_proto / proto_denom
    else:
        proto_recall = None

    # Bibliography >= 2016 IPW Recall
    tp_bib = (n_b_t1 * eff_pa) + (n_b_t2 * eff_pb)
    fn_bib = (n_d_unmatched * fn_d) if (n_d_unmatched > 0 and fn_d is not None) else 0.0
    bib_denom = tp_bib + fn_bib
    if (n_b_t1 + n_b_t2 + n_d_unmatched) > 0 and bib_denom > 0 and (fn_d is not None or n_d_unmatched == 0):
        bib_recall: float | None = tp_bib / bib_denom
    else:
        bib_recall = None

    # Combined Eligible Cohort IPW Recall
    if proto_recall is not None and bib_recall is not None:
        comb_num = tp_proto + tp_bib
        comb_den = proto_denom + bib_denom
        overall_recall: float | None = (comb_num / comb_den) if comb_den > 0 else None
    elif proto_recall is not None:
        overall_recall = proto_recall
    else:
        overall_recall = bib_recall

    return {
        "overall_precision": overall_precision,
        "overall_fp_rate": overall_fp_rate,
        "approved_studies_2015_2022_recall": proto_recall,
        "bibliography_2016_plus_recall": bib_recall,
        "overall_recall": overall_recall,
    }


def _bootstrap_ci(values: list[float]) -> list[float | None]:
    if not values:
        return [None, None]
    arr = np.asarray(values, dtype=np.float64)
    lo, hi = np.quantile(arr, [0.025, 0.975])
    return [round(float(lo), 6), round(float(hi), 6)]


def _validate_audit_packet_alignment(
    audit_rows: Sequence[dict[str, Any]],
    packets_path: Path,
) -> None:
    """Validate that linkage_audit_sample.csv rows align with linkage_audit_packets.jsonl."""
    packets = _cfg.read_jsonl(packets_path)

    pkt_ab: Counter[tuple[str, str, str, str]] = Counter()
    pkt_cd: Counter[tuple[str, str, str]] = Counter()
    for pkt in packets:
        stratum = canonicalize_audit_stratum(str(pkt.get("audit_stratum", "")))
        rec_type = str(pkt.get("record_type", "") or "").strip()
        rec_id = str(pkt.get("record_id", "") or "").strip()
        paired_id = str(pkt.get("paired_id", "") or "").strip()
        if stratum in {STRATUM_A, STRATUM_B}:
            pkt_ab[(stratum, rec_type, rec_id, paired_id)] += 1
        else:
            pkt_cd[(stratum, rec_type, rec_id)] += 1

    csv_ab: Counter[tuple[str, str, str, str]] = Counter()
    csv_cd: Counter[tuple[str, str, str]] = Counter()
    for row in audit_rows:
        stratum = canonicalize_audit_stratum(str(row.get("audit_stratum", "")))
        rec_type = str(row.get("record_type", "") or "").strip()
        rec_id = str(row.get("record_id", "") or "").strip()
        paired_id = str(row.get("paired_id", "") or "").strip()
        if stratum in {STRATUM_A, STRATUM_B}:
            csv_ab[(stratum, rec_type, rec_id, paired_id)] += 1
        else:
            csv_cd[(stratum, rec_type, rec_id)] += 1

    if csv_ab != pkt_ab:
        unexpected_csv = list((csv_ab - pkt_ab).elements())
        missing_pkt = list((pkt_ab - csv_ab).elements())
        raise ValueError(
            "Linkage audit sample Strata A/B rows do not align with "
            f"{packets_path.name} (paired_id or packet key mismatch): "
            f"unexpected_csv={unexpected_csv[:5]} (total={len(unexpected_csv)}), "
            f"missing_from_csv={missing_pkt[:5]} (total={len(missing_pkt)})"
        )

    if csv_cd != pkt_cd:
        unexpected_csv_cd = list((csv_cd - pkt_cd).elements())
        missing_pkt_cd = list((pkt_cd - csv_cd).elements())
        raise ValueError(
            "Linkage audit sample Strata C/D rows do not align with "
            f"{packets_path.name} (packet key mismatch on audit_stratum/record_type/record_id): "
            f"unexpected_csv={unexpected_csv_cd[:5]} (total={len(unexpected_csv_cd)}), "
            f"missing_from_csv={missing_pkt_cd[:5]} (total={len(missing_pkt_cd)})"
        )


def score_audit(
    seed: int = 42,
    bootstrap_n: int = 2000,
    audit_csv_path: Path | None = None,
    output_path: Path | None = None,
    processed_dir: Path | None = None,
) -> dict[str, Any]:
    """Deterministically score completed linkage_audit_sample.csv and emit linkage_metrics.json."""
    proc_dir = processed_dir or _get_processed_dir()
    audit_path = audit_csv_path or (proc_dir / "linkage_audit_sample.csv")
    out_path = output_path or (_get_tables_dir() / "linkage_metrics.json")

    audit_rows = _cfg.read_csv_records(audit_path)
    packets_path = proc_dir / "linkage_audit_packets.jsonl"
    if packets_path.exists():
        _validate_audit_packet_alignment(audit_rows, packets_path)

    pairs_rows = _cfg.read_csv_records(proc_dir / "linkage_pairs.csv")
    proto_sum_rows = _cfg.read_csv_records(proc_dir / "protocol_linkage_summary.csv")
    bib_sum_rows = _cfg.read_csv_records(proc_dir / "bibliography_linkage_summary.csv")
    tier3_path = proc_dir / "linkage_candidates_tier3.csv"
    tier3_rows = _cfg.read_csv_records(tier3_path) if tier3_path.exists() else []

    outcomes, stratum_counts = _extract_outcome_arrays(audit_rows)
    total_evaluable = sum(c["evaluable_n"] for c in stratum_counts.values())
    if total_evaluable == 0:
        raise ValueError(
            f"No completed evaluable audit rows found in {audit_path}; "
            "complete Phase 2 adjudication before running score-audit."
        )

    # Population sizes for IPW weights
    n_a_pop = sum(1 for r in pairs_rows if r.get("match_tier") in {"Tier 1A", "Tier 1B"})
    n_b_pop = sum(1 for r in pairs_rows if r.get("match_tier") in {"Tier 2A", "Tier 2B"})

    n_p_t1 = 0
    n_p_t2 = 0
    n_c_unmatched = 0
    for r in proto_sum_rows:
        yr = parse_int_year(r.get("approval_year"))
        if yr is None or not (2015 <= yr <= 2022):
            continue
        if _parse_bool(r.get("is_linked")):
            if r.get("best_match_tier") in {"Tier 1A", "Tier 1B"}:
                n_p_t1 += 1
            else:
                n_p_t2 += 1
        else:
            n_c_unmatched += 1

    n_b_t1 = 0
    n_b_t2 = 0
    n_d_unmatched = 0
    for r in bib_sum_rows:
        yr = parse_int_year(r.get("publication_year"))
        if yr is None or yr < 2016:
            continue
        if _parse_bool(r.get("is_linked")):
            if r.get("best_match_tier") in {"Tier 1A", "Tier 1B"}:
                n_b_t1 += 1
            else:
                n_b_t2 += 1
        else:
            n_d_unmatched += 1

    pop_by_stratum = {
        STRATUM_A: n_a_pop,
        STRATUM_B: n_b_pop,
        STRATUM_C: n_c_unmatched,
        STRATUM_D: n_d_unmatched,
    }

    weights = {
        "N_A": n_a_pop,
        "N_B": n_b_pop,
        "N_C_unmatched": n_c_unmatched,
        "N_D_unmatched": n_d_unmatched,
        "N_protocol_2015_2022_matched_t1": n_p_t1,
        "N_protocol_2015_2022_matched_t2": n_p_t2,
        "N_bib_2016_plus_matched_t1": n_b_t1,
        "N_bib_2016_plus_matched_t2": n_b_t2,
    }

    # Stratum-level statistics and 95% Wilson CIs
    strata_report: dict[str, dict[str, Any]] = {}
    for stratum in ALL_STRATA:
        sc = stratum_counts[stratum]
        pop_n = pop_by_stratum[stratum]
        eval_n = sc["evaluable_n"]
        err_n = sc["positive_error_n"]
        ok_n = sc["negative_error_n"]
        err_rate = round(err_n / eval_n, 6) if eval_n > 0 else None
        err_lo, err_hi = wilson_score_interval(err_n, eval_n)
        sampling_weight = round(pop_n / eval_n, 6) if (eval_n > 0 and pop_n > 0) else None

        entry: dict[str, Any] = {
            "population_n": pop_n,
            "sample_n": sc["sample_n"],
            "evaluable_n": eval_n,
            "indeterminate_n": sc["indeterminate_n"],
            "unevaluated_n": sc["unevaluated_n"],
            "sampling_weight": sampling_weight,
        }
        if stratum in {STRATUM_A, STRATUM_B}:
            prec_rate = round(ok_n / eval_n, 6) if eval_n > 0 else None
            prec_lo, prec_hi = wilson_score_interval(ok_n, eval_n)
            entry.update(
                {
                    "tp_count": ok_n,
                    "fp_count": err_n,
                    "fp_rate": err_rate,
                    "fp_rate_wilson_ci_95": [err_lo, err_hi],
                    "precision": prec_rate,
                    "precision_wilson_ci_95": [prec_lo, prec_hi],
                }
            )
        else:
            entry.update(
                {
                    "confirmed_unmatched_count": ok_n,
                    "fn_count": err_n,
                    "fn_rate": err_rate,
                    "fn_rate_wilson_ci_95": [err_lo, err_hi],
                }
            )
        strata_report[stratum] = entry

    # Point estimates for IPW overall precision and recall
    p_a_pt = strata_report[STRATUM_A]["precision"]
    p_b_pt = strata_report[STRATUM_B]["precision"]
    fn_c_pt = strata_report[STRATUM_C]["fn_rate"]
    fn_d_pt = strata_report[STRATUM_D]["fn_rate"]
    ipw_point = _compute_ipw_point_estimates(p_a_pt, p_b_pt, fn_c_pt, fn_d_pt, weights)

    # Stratified bootstrap (seed=42, B=2000)
    rng = np.random.default_rng(seed)
    arr_a = np.asarray(outcomes[STRATUM_A], dtype=np.float64)
    arr_b = np.asarray(outcomes[STRATUM_B], dtype=np.float64)
    arr_c = np.asarray(outcomes[STRATUM_C], dtype=np.float64)
    arr_d = np.asarray(outcomes[STRATUM_D], dtype=np.float64)

    boot_prec: list[float] = []
    boot_fp: list[float] = []
    boot_proto_rec: list[float] = []
    boot_bib_rec: list[float] = []
    boot_overall_rec: list[float] = []

    for _ in range(bootstrap_n):
        p_a_b = (
            1.0 - float(rng.choice(arr_a, size=len(arr_a), replace=True).mean())
            if len(arr_a) > 0
            else None
        )
        p_b_b = (
            1.0 - float(rng.choice(arr_b, size=len(arr_b), replace=True).mean())
            if len(arr_b) > 0
            else None
        )
        fn_c_b = (
            float(rng.choice(arr_c, size=len(arr_c), replace=True).mean())
            if len(arr_c) > 0
            else None
        )
        fn_d_b = (
            float(rng.choice(arr_d, size=len(arr_d), replace=True).mean())
            if len(arr_d) > 0
            else None
        )
        est = _compute_ipw_point_estimates(p_a_b, p_b_b, fn_c_b, fn_d_b, weights)
        if est["overall_precision"] is not None:
            boot_prec.append(est["overall_precision"])
        if est["overall_fp_rate"] is not None:
            boot_fp.append(est["overall_fp_rate"])
        if est["approved_studies_2015_2022_recall"] is not None:
            boot_proto_rec.append(est["approved_studies_2015_2022_recall"])
        if est["bibliography_2016_plus_recall"] is not None:
            boot_bib_rec.append(est["bibliography_2016_plus_recall"])
        if est["overall_recall"] is not None:
            boot_overall_rec.append(est["overall_recall"])

    # Linkage summary counts & temporal breakdown for downstream reporting
    tier_counts: dict[str, int] = defaultdict(int)
    for r in pairs_rows:
        tier_counts[str(r.get("match_tier", ""))] += 1

    proto_strata_counts: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "linked": 0})
    study_type_counts: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "linked": 0})
    for r in proto_sum_rows:
        ts = str(r.get("temporal_stratum", "") or "unknown")
        st = str(r.get("study_type", "") or "Unknown")
        linked = 1 if _parse_bool(r.get("is_linked")) else 0
        proto_strata_counts[ts]["total"] += 1
        proto_strata_counts[ts]["linked"] += linked
        study_type_counts[st]["total"] += 1
        study_type_counts[st]["linked"] += linked

    bib_strata_counts: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "linked": 0})
    for r in bib_sum_rows:
        ts = str(r.get("temporal_stratum", "") or "unknown")
        linked = 1 if _parse_bool(r.get("is_linked")) else 0
        bib_strata_counts[ts]["total"] += 1
        bib_strata_counts[ts]["linked"] += linked

    def _round_opt(val: float | None) -> float | None:
        return None if val is None else round(val, 6)

    metrics: dict[str, Any] = {
        "generated_utc": _cfg.utc_now_iso(),
        "seed": seed,
        "bootstrap_iterations": bootstrap_n,
        "linkage_counts": {
            "approved_studies_total": len(proto_sum_rows),
            "approved_studies_linked": sum(1 for r in proto_sum_rows if _parse_bool(r.get("is_linked"))),
            "bibliography_total": len(bib_sum_rows),
            "bibliography_linked": sum(1 for r in bib_sum_rows if _parse_bool(r.get("is_linked"))),
            "linkage_pairs_total": len(pairs_rows),
            "tier_counts": dict(sorted(tier_counts.items())),
            "tier3_candidates_total": len(tier3_rows),
            "approved_studies_by_temporal_stratum": dict(sorted(proto_strata_counts.items())),
            "approved_studies_by_type": dict(sorted(study_type_counts.items())),
            "bibliography_by_temporal_stratum": dict(sorted(bib_strata_counts.items())),
        },
        "strata": strata_report,
        "ipw_summary": {
            "overall_precision": _round_opt(ipw_point["overall_precision"]),
            "overall_precision_ci_95": _bootstrap_ci(boot_prec),
            "overall_fp_rate": _round_opt(ipw_point["overall_fp_rate"]),
            "overall_fp_rate_ci_95": _bootstrap_ci(boot_fp),
            "approved_studies_2015_2022_recall": _round_opt(ipw_point["approved_studies_2015_2022_recall"]),
            "approved_studies_2015_2022_recall_ci_95": _bootstrap_ci(boot_proto_rec),
            "bibliography_2016_plus_recall": _round_opt(ipw_point["bibliography_2016_plus_recall"]),
            "bibliography_2016_plus_recall_ci_95": _bootstrap_ci(boot_bib_rec),
            "overall_recall": _round_opt(ipw_point["overall_recall"]),
            "overall_recall_ci_95": _bootstrap_ci(boot_overall_rec),
            "population_weights": weights,
        },
    }

    _cfg.write_json(out_path, metrics)
    return metrics
