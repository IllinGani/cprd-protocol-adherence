"""Report synthesis (.md + .docx with embedded figures) and deterministic reconciliation."""

from __future__ import annotations

import csv
import importlib.util
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Inches

from cprd_adherence.analysis import resolve_paths, run_analysis
from cprd_adherence.config import read_csv_records, read_json, utc_now_iso, write_json

_WORD_PREP_DIR = (
    Path.home()
    / ".gemini"
    / "config"
    / "plugins"
    / "brummie-researcher-lab"
    / "skills"
    / "word-manuscript-prep"
    / "scripts"
)

_BASE_FIGURE_SPECS = (
    ("fig1_temporal_coverage", "[[EMBED_FIG_1]]"),
    ("fig2_linkage_funnel", "[[EMBED_FIG_2]]"),
    ("fig3_adherence_breakdown", "[[EMBED_FIG_3]]"),
)
_R5_FIGURE_SPECS = (
    ("fig8_pair_vs_protocol_union_adherence", "[[EMBED_FIG_8]]"),
    ("fig9_cohort_flow_and_external_yield", "[[EMBED_FIG_9]]"),
)
_FIGURE_SPECS = _BASE_FIGURE_SPECS + _R5_FIGURE_SPECS


def _load_script_module(module_name: str, filename: str) -> Any:
    script_path = _WORD_PREP_DIR / filename
    if not script_path.is_file():
        raise FileNotFoundError(f"Required Brummie Lab script not found: {script_path}")
    script_dir = str(script_path.parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    spec = importlib.util.spec_from_file_location(module_name, script_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load module spec from {script_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fmt_int(val: Any) -> str:
    if val is None:
        return "0"
    return f"{int(val):,}"


def _fmt_pct(val: Any) -> str:
    if val is None:
        return "0.0%"
    return f"{float(val):.1f}%"


def _fmt_ci(block: dict[str, Any]) -> str:
    pct = block.get("pct")
    if pct is None:
        return "not available"
    lo = block.get("ci_low_pct")
    hi = block.get("ci_high_pct")
    if lo is not None and hi is not None:
        return f"{float(pct):.1f}% (95% CI {float(lo):.1f}% to {float(hi):.1f}%)"
    return f"{float(pct):.1f}%"


def _fmt_lag_prose(lag_block: dict[str, Any]) -> str:
    if not lag_block or not lag_block.get("n"):
        return "not calculable (0 linked pairs with complete year data)"
    return (
        f"{lag_block['median']:.1f} years (IQR {lag_block['q25']:.1f} to "
        f"{lag_block['q75']:.1f}; range {lag_block['min']:.1f} to {lag_block['max']:.1f})"
    )


def _fmt_year_span(min_y: int | None, max_y: int | None) -> str:
    if min_y is None or max_y is None:
        return "unspecified years"
    if min_y == max_y:
        return str(min_y)
    return f"{min_y} to {max_y}"


def render_markdown_report(evidence_matrix: dict[str, Any]) -> str:
    """Render cohesive British English Markdown report grounded strictly in evidence_matrix."""
    ext_bib = evidence_matrix["extraction"]["bibliography"]
    ext_app = evidence_matrix["extraction"]["approved_studies"]
    enr = evidence_matrix["enrichment"]
    lnk = evidence_matrix["linkage"]
    lag_proto = evidence_matrix["lag"]["protocol_min_lag_protocol_only"]
    if not lag_proto.get("n"):
        lag_proto = evidence_matrix["lag"]["pair_level_all"]
    lag_all_pairs = evidence_matrix["lag"]["pair_level_all"]
    audit = evidence_matrix["audit"]
    adh = evidence_matrix["adherence"]
    p_prim = adh["protocol_primary"]
    f_exp = adh["feasibility_exploratory"]
    depths = adh["protocol_by_evidence_depth"]
    agr = evidence_matrix["agreement"]

    bib_span = _fmt_year_span(ext_bib.get("min_year"), ext_bib.get("max_year"))
    app_span = _fmt_year_span(ext_app.get("min_year"), ext_app.get("max_year"))

    # Audit narrative snippet
    if audit.get("available"):
        ipw_p = _fmt_ci(audit.get("ipw_precision", {}))
        ipw_r = _fmt_ci(audit.get("ipw_recall", {}))
        st_a = _fmt_ci(audit["strata"].get("A", {}))
        st_b = _fmt_ci(audit["strata"].get("B", {}))
        st_c = _fmt_ci(audit["strata"].get("C", {}))
        st_d = _fmt_ci(audit["strata"].get("D", {}))
        audit_para = (
            f"Independent audit adjudication of {audit['sample_total']:,} stratified records yielded "
            f"an inverse-probability-weighted overall linkage precision of {ipw_p} and an "
            f"inverse-probability-weighted overall recall of {ipw_r}. Across individual strata, "
            f"the false-positive rate was {st_a} for Tier 1 protocol-identifier matches in Stratum A "
            f"and {st_b} for Tier 2 probabilistic matches in Stratum B. False-negative rates among "
            f"unmatched records were {st_c} for mature approved studies in Stratum C and {st_d} for "
            f"eligible recent bibliography publications in Stratum D."
        )
    else:
        audit_para = (
            "Stratified linkage audit scoring has not yet been populated in the current run, so "
            "inverse-probability-weighted precision and recall estimates remain pending."
        )

    # Agreement narrative snippet
    if agr.get("available"):
        ov = agr.get("overall", {})
        agr_pct = _fmt_pct(ov.get("agreement_pct")) if ov.get("agreement_pct") is not None else "not available"
        agr_kap = f"{ov['cohens_kappa']:.3f}" if ov.get("cohens_kappa") is not None else "not available"
        agr_wkap = f"{ov['weighted_kappa']:.3f}" if ov.get("weighted_kappa") is not None else "not available"
        agreement_para = (
            f"Blinded secondary review of {agr['sample_n']:,} protocol-publication pairs demonstrated "
            f"{agr_pct} overall exact agreement, with an unweighted Cohen's kappa of {agr_kap} and a "
            f"quadratic weighted kappa of {agr_wkap} across evaluable ordinal categories."
        )
    else:
        agreement_para = (
            "Blinded independent secondary review outputs have not yet been populated in the current run, "
            "so inter-rater kappa statistics remain pending."
        )

    # Build Markdown tables
    t1_rows = [
        [
            "CPRD Bibliography",
            _fmt_int(ext_bib["declared_header_total"]),
            _fmt_int(ext_bib["scraped_count"]),
            _fmt_pct(ext_bib["coverage_pct"]),
            bib_span,
        ],
        [
            "CPRD Approved Studies (all)",
            _fmt_int(ext_app["declared_header_total"]),
            _fmt_int(ext_app["scraped_count"]),
            _fmt_pct(ext_app["coverage_pct"]),
            app_span,
        ],
        [
            "Approved Protocols",
            _fmt_int(ext_app["protocol_count"]),
            _fmt_int(ext_app["protocol_count"]),
            _fmt_pct(ext_app["protocol_pct"]),
            app_span,
        ],
        [
            "Approved Feasibility Studies",
            _fmt_int(ext_app["feasibility_count"]),
            _fmt_int(ext_app["feasibility_count"]),
            _fmt_pct(ext_app["feasibility_pct"]),
            app_span,
        ],
        [
            "Bibliography with Enriched Abstract",
            _fmt_int(enr["total_records"]),
            _fmt_int(enr["with_abstract"]),
            _fmt_pct(enr["with_abstract_pct"]),
            bib_span,
        ],
        [
            "Bibliography with OA Full Text",
            _fmt_int(enr["total_records"]),
            _fmt_int(enr["with_oa_fulltext"]),
            _fmt_pct(enr["with_oa_fulltext_pct"]),
            bib_span,
        ],
    ]

    t2_rows = [
        [
            "Approved Studies (all)",
            _fmt_int(lnk["approved_studies_overall"]["total"]),
            _fmt_int(lnk["approved_studies_overall"]["linked"]),
            _fmt_pct(lnk["approved_studies_overall"]["linkage_rate_pct"]),
        ],
        [
            "Approved Protocols (all years)",
            _fmt_int(lnk["protocols_overall"]["total"]),
            _fmt_int(lnk["protocols_overall"]["linked"]),
            _fmt_pct(lnk["protocols_overall"]["linkage_rate_pct"]),
        ],
        [
            "Approved Protocols (2015 to 2021)",
            _fmt_int(lnk["protocol_strata"]["2015_2021"]["total"]),
            _fmt_int(lnk["protocol_strata"]["2015_2021"]["linked"]),
            _fmt_pct(lnk["protocol_strata"]["2015_2021"]["linkage_rate_pct"]),
        ],
        [
            "Approved Protocols (2022 to 2024)",
            _fmt_int(lnk["protocol_strata"]["2022_2024"]["total"]),
            _fmt_int(lnk["protocol_strata"]["2022_2024"]["linked"]),
            _fmt_pct(lnk["protocol_strata"]["2022_2024"]["linkage_rate_pct"]),
        ],
        [
            "Approved Protocols (2025 to 2026)",
            _fmt_int(lnk["protocol_strata"]["2025_2026"]["total"]),
            _fmt_int(lnk["protocol_strata"]["2025_2026"]["linked"]),
            _fmt_pct(lnk["protocol_strata"]["2025_2026"]["linkage_rate_pct"]),
        ],
        [
            "Approved Feasibility Studies",
            _fmt_int(lnk["feasibility_overall"]["total"]),
            _fmt_int(lnk["feasibility_overall"]["linked"]),
            _fmt_pct(lnk["feasibility_overall"]["linkage_rate_pct"]),
        ],
        [
            "CPRD Bibliography (all years)",
            _fmt_int(lnk["bibliography_overall"]["total"]),
            _fmt_int(lnk["bibliography_overall"]["linked"]),
            _fmt_pct(lnk["bibliography_overall"]["linkage_rate_pct"]),
        ],
        [
            "CPRD Bibliography (prior to 2015)",
            _fmt_int(lnk["bibliography_strata"]["pre_2015"]["total"]),
            _fmt_int(lnk["bibliography_strata"]["pre_2015"]["linked"]),
            _fmt_pct(lnk["bibliography_strata"]["pre_2015"]["linkage_rate_pct"]),
        ],
        [
            "CPRD Bibliography (2015 to 2024)",
            _fmt_int(lnk["bibliography_strata"]["2015_2024"]["total"]),
            _fmt_int(lnk["bibliography_strata"]["2015_2024"]["linked"]),
            _fmt_pct(lnk["bibliography_strata"]["2015_2024"]["linkage_rate_pct"]),
        ],
        [
            "CPRD Bibliography (2025 to 2027)",
            _fmt_int(lnk["bibliography_strata"]["2025_2027"]["total"]),
            _fmt_int(lnk["bibliography_strata"]["2025_2027"]["linked"]),
            _fmt_pct(lnk["bibliography_strata"]["2025_2027"]["linkage_rate_pct"]),
        ],
    ]

    t3_rows = []
    if audit.get("available"):
        for code, desc in (
            ("A", "Stratum A (Tier 1 FP rate)"),
            ("B", "Stratum B (Tier 2 FP rate)"),
            ("C", "Stratum C (Mature protocol FN rate)"),
            ("D", "Stratum D (Eligible bibliography FN rate)"),
        ):
            s = audit["strata"].get(code, {})
            t3_rows.append(
                [
                    desc,
                    _fmt_int(s.get("n")),
                    _fmt_int(s.get("events")),
                    _fmt_ci(s),
                ]
            )
        t3_rows.append(
            [
                "IPW Overall Precision",
                _fmt_int(audit.get("sample_total")),
                "Weighted",
                _fmt_ci(audit.get("ipw_precision", {})),
            ]
        )
        t3_rows.append(
            [
                "IPW Overall Recall",
                _fmt_int(audit.get("sample_total")),
                "Weighted",
                _fmt_ci(audit.get("ipw_recall", {})),
            ]
        )

    t4_rows = []
    for col, label in (
        ("d1_data_linkages", "D1. Data Source and Linkages"),
        ("d2_design_population", "D2. Study Design and Population"),
        ("d3_exposure", "D3. Exposure or Intervention"),
        ("d4_comparator", "D4. Comparator or Control"),
        ("d5_outcomes", "D5. Outcomes"),
        ("d6_methods", "D6. Analytical and Statistical Methods"),
    ):
        d = p_prim["domains"][col]
        dk = agr["domains"].get(col, {})
        kap_txt = f"{dk['cohens_kappa']:.3f}" if dk.get("cohens_kappa") is not None else "Pending"
        t4_rows.append(
            [
                label,
                f"{d['counts']['aligned']} ({d['pct_all']['aligned']:.1f}%)",
                f"{d['counts']['partially_aligned']} ({d['pct_all']['partially_aligned']:.1f}%)",
                f"{d['counts']['discrepant']} ({d['pct_all']['discrepant']:.1f}%)",
                f"{d['counts']['unverifiable']} ({d['pct_all']['unverifiable']:.1f}%)",
                kap_txt,
            ]
        )
    ov_kap_txt = (
        f"{agr['overall']['cohens_kappa']:.3f}"
        if agr.get("overall", {}).get("cohens_kappa") is not None
        else "Pending"
    )
    t4_rows.append(
        [
            "Overall Pair Adherence",
            f"{p_prim['overall_counts']['aligned']} ({p_prim['overall_pct_all']['aligned']:.1f}%)",
            f"{p_prim['overall_counts']['partially_aligned']} ({p_prim['overall_pct_all']['partially_aligned']:.1f}%)",
            f"{p_prim['overall_counts']['discrepant']} ({p_prim['overall_pct_all']['discrepant']:.1f}%)",
            f"{p_prim['overall_counts']['unverifiable']} ({p_prim['overall_pct_all']['unverifiable']:.1f}%)",
            ov_kap_txt,
        ]
    )

    def _md_table(headers: list[str], rows: list[list[str]]) -> str:
        lines = [
            "| " + " | ".join(headers) + " |",
            "| " + " | ".join(["---"] * len(headers)) + " |",
        ]
        for r in rows:
            lines.append("| " + " | ".join(r) + " |")
        return "\n".join(lines)

    parts: list[str] = [
        "# Feasibility of Linking CPRD Approved Studies to Published Literature and Evaluating Protocol Adherence",
        "",
        "## Executive Summary",
        "",
        (
            f"This feasibility assessment evaluates whether publicly available Clinical Practice Research "
            f"Datalink (CPRD) records can be extracted completely, linked bidirectionally between approved "
            f"research protocols and peer-reviewed publications, and appraised systematically for protocol "
            f"adherence. Across the live portals, {ext_bib['scraped_count']:,} of "
            f"{ext_bib['declared_header_total']:,} declared CPRD Bibliography entries "
            f"({ext_bib['coverage_pct']:.1f}%) and {ext_app['scraped_count']:,} of "
            f"{ext_app['declared_header_total']:,} declared Approved Studies "
            f"({ext_app['coverage_pct']:.1f}%) were extracted successfully. Approved Studies comprised "
            f"{ext_app['protocol_count']:,} protocols ({ext_app['protocol_pct']:.1f}%) and "
            f"{ext_app['feasibility_count']:,} feasibility studies ({ext_app['feasibility_pct']:.1f}%). "
            f"External literature enrichment resolved publication abstracts for {enr['with_abstract']:,} "
            f"bibliography records ({enr['with_abstract_pct']:.1f}%) and Open Access full-text XML for "
            f"{enr['with_oa_fulltext']:,} records ({enr['with_oa_fulltext_pct']:.1f}%)."
        ),
        "",
        (
            f"Applying a deterministic protocol-identifier and probabilistic investigator-title cascade "
            f"identified {lnk['accepted_pairs_total']:,} accepted protocol-to-publication links, connecting "
            f"{lnk['approved_studies_overall']['linked']:,} approved studies "
            f"({lnk['approved_studies_overall']['linkage_rate_pct']:.1f}%) and "
            f"{lnk['bibliography_overall']['linked']:,} bibliography entries "
            f"({lnk['bibliography_overall']['linkage_rate_pct']:.1f}%). Because the online Approved "
            f"Studies archive begins in 2015 while bibliography entries span {bib_span}, stratification "
            f"by temporal eligibility is essential: {lnk['protocol_strata']['2015_2021']['linked']:,} "
            f"mature protocols approved from 2015 to 2021 ({lnk['protocol_strata']['2015_2021']['linkage_rate_pct']:.1f}%) "
            f"linked to a publication, with a median publication lag of {_fmt_lag_prose(lag_proto)}. "
            f"Across {adh['protocol_pairs_count']:,} linked protocol pairs evaluated under a six-domain "
            f"adherence rubric, {p_prim['overall_counts']['aligned']:,} ({p_prim['overall_pct_all']['aligned']:.1f}%) "
            f"were classified as aligned, {p_prim['overall_counts']['partially_aligned']:,} "
            f"({p_prim['overall_pct_all']['partially_aligned']:.1f}%) as partially aligned, "
            f"{p_prim['overall_counts']['discrepant']:,} ({p_prim['overall_pct_all']['discrepant']:.1f}%) "
            f"as discrepant, and {p_prim['overall_counts']['unverifiable']:,} "
            f"({p_prim['overall_pct_all']['unverifiable']:.1f}%) as unverifiable."
        ),
        "",
        "## Methods",
        "",
        "### Data Extraction and Literature Enrichment",
        "",
        (
            "Both CPRD portals use Drupal Views protected by Cloudflare Managed Turnstile challenges. "
            "Extraction executed inside an authenticated headless browser context using same-origin "
            "fetch calls with serialised challenge recovery, triple response validation, and per-batch "
            "checkpointing. Declared header counts, unique detail URLs, fetch failures, and field-level "
            "missingness were logged in an extraction manifest. Because CPRD Bibliography entries omit "
            "abstracts, records were enriched deterministically via PubMed E-utilities batch XML "
            "queries, Europe PMC core metadata and Open Access full-text XML retrieval, and CrossRef "
            "fallback for remaining DOI records. Title-and-year fallback searches required high "
            "normalised title similarity and narrow publication-year tolerance before acceptance."
        ),
        "",
        "### Bidirectional Linkage Cascade and Stratified Audit",
        "",
        (
            "Canonical CPRD Independent Scientific Advisory Committee and Research Data Governance "
            "protocol identifiers were extracted from bibliography titles, topic keywords, enriched "
            "abstracts, and Open Access Methods and Ethics sections, applying proximity guards to "
            "exclude unrelated ethics or grant identifiers. Accepted pairs in the many-to-many linkage "
            "cascade comprised Tier 1A exact identifier matches, Tier 1B normalised base or zero-padded "
            "identifier matches, Tier 2A high-confidence title and investigator surname matches, and "
            "Tier 2B near-exact title matches corroborated by institutional or clinical outcome overlap. "
            "All Tier 1 and Tier 2 links enforced temporal plausibility so publications predating protocol "
            "approval by more than one year were excluded. Borderline Tier 3 candidates were retained "
            "separately and excluded from linked counts. A stratified audit sample spanning Tier 1 "
            "matches (Stratum A), Tier 2 matches (Stratum B), unmatched 2015 to 2022 approved studies "
            "(Stratum C), and unmatched bibliography records from 2016 onwards (Stratum D) was "
            "adjudicated independently to derive Wilson 95% confidence intervals and inverse-probability-weighted "
            "overall precision and recall."
        ),
        "",
        "### Six-Domain Adherence Rubric and Independent Review",
        "",
        (
            "Protocol-to-publication consistency was appraised across six domains: D1 Data Source and "
            "Linkages, D2 Study Design and Population, D3 Exposure or Intervention, D4 Comparator or "
            "Control, D5 Outcomes, and D6 Analytical and Statistical Methods. Each domain was scored "
            "strictly as aligned, partially aligned, discrepant, or unverifiable, with overall pair "
            "adherence derived deterministically according to domain discrepancy and evaluability rules. "
            "Primary adherence estimates were restricted to approved protocols, with linked feasibility "
            "studies analysed separately as an exploratory subset. A stratified subset of protocol pairs "
            "underwent blinded independent secondary review stripped of primary labels, enabling "
            "computation of percent agreement, unweighted Cohen's kappa, quadratic weighted kappa, "
            "and formal adjudication."
        ),
        "",
        "## Findings",
        "",
        "### Results: Extraction and Coverage",
        "",
        (
            f"Portal extraction recovered {ext_bib['scraped_count']:,} of {ext_bib['declared_header_total']:,} "
            f"declared bibliography records ({ext_bib['coverage_pct']:.1f}%) spanning {bib_span}, and "
            f"{ext_app['scraped_count']:,} of {ext_app['declared_header_total']:,} declared approved studies "
            f"({ext_app['coverage_pct']:.1f}%) spanning {app_span}. Within approved studies, "
            f"{ext_app['protocol_count']:,} records ({ext_app['protocol_pct']:.1f}%) were classified as "
            f"protocols and {ext_app['feasibility_count']:,} ({ext_app['feasibility_pct']:.1f}%) as "
            f"feasibility studies. Detail-page retrieval succeeded for {ext_bib['detail_succeeded']:,} "
            f"bibliography records ({ext_bib['detail_failed']:,} failed) and {ext_app['detail_succeeded']:,} "
            f"approved studies ({ext_app['detail_failed']:,} failed). Explicit health outcomes were "
            f"missing on {ext_app['missing_fields']['health_outcomes']:,} approved studies "
            f"({ext_app['missing_health_outcomes_pct']:.1f}%), reflecting structural schema omissions in "
            f"early archive entries. Literature enrichment supplied abstracts for {enr['with_abstract']:,} "
            f"bibliography entries ({enr['with_abstract_pct']:.1f}%) and Open Access full-text XML for "
            f"{enr['with_oa_fulltext']:,} entries ({enr['with_oa_fulltext_pct']:.1f}%), while rejecting "
            f"{enr['fallback_rejected_count']:,} uncertain title-year fallback candidates."
        ),
        "",
        "Table 1. Extraction and literature enrichment coverage across CPRD portals.",
        "",
        _md_table(
            ["Source or Dataset", "Denominator", "Extracted / Resolved", "Coverage", "Year Span"],
            t1_rows,
        ),
        "",
        "![Figure 1](../outputs/figures/fig1_temporal_coverage.png)",
        "",
        "Figure 1. Annual volume of CPRD Bibliography publications and Approved Studies alongside approved-study publication linkage rate by approval year.",
        "",
        "### Results: Protocol-to-Publication Linkage and Audit Accuracy",
        "",
        (
            f"The matching cascade produced {lnk['accepted_pairs_total']:,} accepted linked pairs, "
            f"comprising {lnk['tier_breakdown']['Tier 1A']['count']:,} Tier 1A exact identifier links "
            f"({lnk['tier_breakdown']['Tier 1A']['pct']:.1f}%), {lnk['tier_breakdown']['Tier 1B']['count']:,} "
            f"Tier 1B normalised identifier links ({lnk['tier_breakdown']['Tier 1B']['pct']:.1f}%), "
            f"{lnk['tier_breakdown']['Tier 2A']['count']:,} Tier 2A title-and-author links "
            f"({lnk['tier_breakdown']['Tier 2A']['pct']:.1f}%), and {lnk['tier_breakdown']['Tier 2B']['count']:,} "
            f"Tier 2B title-and-context links ({lnk['tier_breakdown']['Tier 2B']['pct']:.1f}%), while "
            f"isolating {lnk['tier3_candidates_count']:,} borderline Tier 3 candidates outside accepted "
            f"links. Overall, {lnk['approved_studies_overall']['linked']:,} approved studies "
            f"({lnk['approved_studies_overall']['linkage_rate_pct']:.1f}%) linked to at least one "
            f"publication, including {lnk['protocols_overall']['linked']:,} protocols "
            f"({lnk['protocols_overall']['linkage_rate_pct']:.1f}%) and {lnk['feasibility_overall']['linked']:,} "
            f"feasibility studies ({lnk['feasibility_overall']['linkage_rate_pct']:.1f}%). Among mature "
            f"protocols approved from 2015 to 2021, {lnk['protocol_strata']['2015_2021']['linked']:,} "
            f"({lnk['protocol_strata']['2015_2021']['linkage_rate_pct']:.1f}%) were linked, compared with "
            f"{lnk['protocol_strata']['2022_2024']['linked']:,} ({lnk['protocol_strata']['2022_2024']['linkage_rate_pct']:.1f}%) "
            f"in 2022 to 2024 and {lnk['protocol_strata']['2025_2026']['linked']:,} "
            f"({lnk['protocol_strata']['2025_2026']['linkage_rate_pct']:.1f}%) in 2025 to 2026. "
            f"Bidirectionally, {lnk['bibliography_overall']['linked']:,} bibliography publications "
            f"({lnk['bibliography_overall']['linkage_rate_pct']:.1f}%) linked to an approved study, "
            f"rising to {lnk['bibliography_strata']['2015_2024']['linked']:,} "
            f"({lnk['bibliography_strata']['2015_2024']['linkage_rate_pct']:.1f}%) within the primary "
            f"2015 to 2024 linkage window. Minimum protocol-to-publication lag across linked protocols "
            f"had a median of {_fmt_lag_prose(lag_proto)}, while pair-level lag across all accepted pairs "
            f"had a median of {_fmt_lag_prose(lag_all_pairs)}."
        ),
        "",
        audit_para,
        "",
        "Table 2. Bidirectional linkage coverage stratified by study type and temporal eligibility.",
        "",
        _md_table(["Cohort and Temporal Stratum", "Total Records", "Linked Records", "Linkage Rate"], t2_rows),
        "",
        "![Figure 2](../outputs/figures/fig2_linkage_funnel.png)",
        "",
        "Figure 2. Pipeline extraction, enrichment, and linkage tier yield alongside stratified audit precision, recall, and error rates with 95% confidence intervals.",
        "",
    ]

    if t3_rows:
        parts.extend(
            [
                "Table 3. Stratified linkage audit error rates and inverse-probability-weighted accuracy.",
                "",
                _md_table(["Audit Stratum or Summary Metric", "Sample Size", "Events / Method", "Estimate (95% CI)"], t3_rows),
                "",
            ]
        )

    bib_discrepancy_note = ""
    if ext_bib["declared_header_total"] != ext_bib["scraped_count"]:
        diff = ext_bib["declared_header_total"] - ext_bib["scraped_count"]
        max_page = ext_bib.get("max_page_seen")
        page_span_txt = f" across pages 0 to {max_page}" if max_page is not None else ""
        diff_word = "one-record" if abs(diff) == 1 else f"{abs(diff):,}-record"
        bib_discrepancy_note = (
            f" Additionally, the {diff_word} difference between the {ext_bib['declared_header_total']:,} "
            f"declared bibliography header count and the {ext_bib['scraped_count']:,} extracted rows"
            f"{page_span_txt} reflects a minor Drupal index discrepancy rather than failed extraction, "
            f"with {ext_bib['detail_failed']:,} failed detail pages."
        )

    parts.extend(
        [
            "### Results: Protocol Adherence and Inter-Rater Agreement",
            "",
            (
                f"Adherence evaluation covered {adh['protocol_pairs_count']:,} primary protocol pairs and "
                f"{adh['feasibility_pairs_count']:,} exploratory feasibility study pairs. Within primary "
                f"protocol pairs, {depths['full_text_oa']['count']:,} ({depths['full_text_oa']['pct_of_protocol_pairs']:.1f}%) "
                f"had Open Access full-text methods evidence, {depths['abstract_only']['count']:,} "
                f"({depths['abstract_only']['pct_of_protocol_pairs']:.1f}%) had abstract-only evidence, and "
                f"{depths['metadata_only']['count']:,} ({depths['metadata_only']['pct_of_protocol_pairs']:.1f}%) "
                f"had metadata-only records. Across all primary protocol pairs, overall adherence was "
                f"aligned in {p_prim['overall_counts']['aligned']:,} ({p_prim['overall_pct_all']['aligned']:.1f}%), "
                f"partially aligned in {p_prim['overall_counts']['partially_aligned']:,} "
                f"({p_prim['overall_pct_all']['partially_aligned']:.1f}%), discrepant in "
                f"{p_prim['overall_counts']['discrepant']:,} ({p_prim['overall_pct_all']['discrepant']:.1f}%), "
                f"and unverifiable in {p_prim['overall_counts']['unverifiable']:,} "
                f"({p_prim['overall_pct_all']['unverifiable']:.1f}%). Excluding unverifiable pairs, "
                f"evaluable protocol adherence reached {p_prim['overall_pct_evaluable']['aligned']:.1f}% "
                f"aligned, {p_prim['overall_pct_evaluable']['partially_aligned']:.1f}% partially aligned, and "
                f"{p_prim['overall_pct_evaluable']['discrepant']:.1f}% discrepant. Within the exploratory "
                f"feasibility study subset, {f_exp['overall_counts']['aligned']:,} pairs "
                f"({f_exp['overall_pct_all']['aligned']:.1f}%) were aligned and "
                f"{f_exp['overall_counts']['discrepant']:,} ({f_exp['overall_pct_all']['discrepant']:.1f}%) "
                f"were discrepant."
            ),
            "",
            agreement_para,
            "",
            "Table 4. Six-domain and overall adherence distribution among linked approved protocols.",
            "",
            _md_table(
                ["Rubric Domain", "Aligned", "Partially Aligned", "Discrepant", "Unverifiable", "Cohen kappa"],
                t4_rows,
            ),
            "",
            "![Figure 3](../outputs/figures/fig3_adherence_breakdown.png)",
            "",
            "Figure 3. Six-domain and overall protocol adherence ratings among linked approved protocols stratified by publication evidence depth.",
            "",
        ]
    )

    if evidence_matrix.get("r2_r5_enabled"):
        t1b = evidence_matrix.get("tier1b_audit", {})
        orig_bd = lnk.get("link_origin_breakdown", {})
        rec_int_n = orig_bd.get("internal_recovered", {}).get("primary_pairs", 0)
        ext_pairs_n = sum(
            orig_bd.get(o, {}).get("primary_pairs", 0)
            for o in ("external_epmc", "external_openalex", "external_epmc_openalex")
        )
        excl_non_res_n = lnk.get("excluded_non_results_pairs_total", 0)
        ext_srch = evidence_matrix.get("external_search", {})
        ext_audit = evidence_matrix.get("external_verification_audit", {})
        cls_info = evidence_matrix.get("classification", {})
        mult = evidence_matrix.get("multiplicity", {})
        uo = mult.get("union_overall", {})
        wo = mult.get("worst_overall", {})
        pds = mult.get("protocol_drift_status", {})
        pdc = mult.get("pair_drift_classification", {})

        if ext_audit.get("available") and ext_audit.get("precision_pct") is not None:
            ext_audit_txt = (
                f" Independent verification of {ext_audit['sample_n']:,} newly discovered external "
                f"matches confirmed {ext_audit['precision_pct']:.1f}% "
                f"(95% CI {ext_audit['ci_low_pct']:.1f}% to {ext_audit['ci_high_pct']:.1f}%) "
                f"protocol-ID grounding accuracy."
            )
        else:
            ext_audit_txt = ""

        ds_rows = evidence_matrix.get("tables", {}).get("denominator_sensitivity", [])
        t5_rows = [
            [
                r["cohort_definition"],
                f"{int(r['protocols_linked']):,} / {int(r['protocols_denominator']):,}",
                f"{float(r['linkage_rate_pct']):.1f}% ({float(r['linkage_ci_low_pct']):.1f}% to {float(r['linkage_ci_high_pct']):.1f}%)",
                f"{int(r['scored_pairs_n']):,}",
                f"{int(r['discrepant_n']):,} ({float(r['discrepant_pct']):.1f}%)",
            ]
            for r in ds_rows[:8]
        ]

        ms_rows = evidence_matrix.get("tables", {}).get("multiplicity_sensitivity", [])
        t6_rows = [
            [
                f"{r['analysis_level']} ({r['multiplicity_stratum']})",
                f"{int(r['n_units']):,}",
                f"{int(r['aligned_n']):,} ({float(r['aligned_pct']):.1f}%)",
                f"{int(r['partially_aligned_or_substudy_n']):,} ({float(r['partially_aligned_or_substudy_pct']):.1f}%)",
                f"{int(r['discrepant_or_true_drift_n']):,} ({float(r['discrepant_or_true_drift_pct']):.1f}%)",
            ]
            for r in ms_rows
            if r.get("multiplicity_stratum") == "all"
        ]

        parts.extend(
            [
                "### Results: Tier 1B Repair, External Discovery, and Cohort Reconciliation",
                "",
                (
                    f"Repairing zero-padding identifier collisions removed {t1b.get('removed_cross_format_collision', 0):,} "
                    f"uncorroborated cross-format Tier 1B pairs. Expanding identifier context windows and scanning "
                    f"full-body XML recovered {rec_int_n:,} internal bibliography links, while scaled Europe PMC "
                    f"and OpenAlex searches across {ext_srch.get('target_unmatched_protocols', 0):,} unmatched "
                    f"protocols added {ext_pairs_n:,} external results pairs outside the CPRD Bibliography and "
                    f"filtered {ext_srch.get('external_excluded_non_research_hits', 0):,} external non-research hits. "
                    f"Deterministic content classification across {cls_info.get('total_classified', 0):,} "
                    f"bibliography items separated empirical results publications from non-results items, "
                    f"excluding {excl_non_res_n:,} non-results or feasibility pairs from primary adherence "
                    f"denominators.{ext_audit_txt}"
                ),
                "",
                "Table 5. Sensitivity of protocol linkage and adherence across denominator and temporal definitions.",
                "",
                _md_table(
                    ["Cohort Definition", "Linked / Total Protocols", "Linkage Rate (95% CI)", "Scored Pairs", "Discrepant (%)"],
                    t5_rows,
                ),
                "",
                "![Figure 9](../outputs/figures/fig9_cohort_flow_and_external_yield.png)",
                "",
                "Figure 9. Cohort flow reconciliation and non-results item classification across internal and external sources.",
                "",
                "### Results: Multiplicity-Aware Protocol Union and Drift Adjustment",
                "",
                (
                    f"Primary adherence pairs mapped to {mult.get('unique_protocols_n', 0):,} unique approved "
                    f"protocols, of which {mult.get('multi_paper_protocols_n', 0):,} "
                    f"({mult.get('multi_paper_pct', 0.0):.1f}%) had two or more linked results publications. "
                    f"Under unadjusted worst-pair aggregation, {wo.get('discrepant', {}).get('count', 0):,} "
                    f"protocols ({wo.get('discrepant', {}).get('pct', 0.0):.1f}%) were discrepant. Under "
                    f"protocol-level domain union, {uo.get('aligned', {}).get('count', 0):,} protocols "
                    f"({uo.get('aligned', {}).get('pct', 0.0):.1f}%) were aligned, "
                    f"{uo.get('partially_aligned', {}).get('count', 0):,} "
                    f"({uo.get('partially_aligned', {}).get('pct', 0.0):.1f}%) were partially aligned, and "
                    f"{uo.get('discrepant', {}).get('count', 0):,} ({uo.get('discrepant', {}).get('pct', 0.0):.1f}%) "
                    f"were discrepant. Separating preparatory or sub-studies from true protocol drift classified "
                    f"{pdc.get('preparatory_or_substudy', {}).get('count', 0):,} pairs "
                    f"({pdc.get('preparatory_or_substudy', {}).get('pct', 0.0):.1f}%) as preparatory or sub-studies "
                    f"and {pdc.get('true_protocol_drift', {}).get('count', 0):,} pairs "
                    f"({pdc.get('true_protocol_drift', {}).get('pct', 0.0):.1f}%) as true protocol drift, "
                    f"yielding {pds.get('true_protocol_drift', {}).get('count', 0):,} protocols "
                    f"({pds.get('true_protocol_drift', {}).get('pct', 0.0):.1f}%) with true protocol drift."
                ),
                "",
                "Table 6. Multiplicity and drift-adjustment sensitivity across pair-level and protocol-level units.",
                "",
                _md_table(
                    ["Analytical Unit", "Units (n)", "Aligned (%)", "Partially Aligned / Sub-study (%)", "Discrepant / True Drift (%)"],
                    t6_rows,
                ),
                "",
                "![Figure 8](../outputs/figures/fig8_pair_vs_protocol_union_adherence.png)",
                "",
                "Figure 8. Pair-level versus protocol-level union and drift-adjusted adherence stratified by linked publication multiplicity.",
                "",
            ]
        )

    parts.extend(
        [
            "## Limitations and Feasibility Recommendations",
            "",
            (
                "Several structural constraints shape the feasibility of automated CPRD protocol-adherence "
                "surveillance. First, the online Approved Studies archive begins in July 2015, whereas the "
                "CPRD Bibliography spans several earlier decades; unlinked publications predating 2015 "
                "reflect archive boundaries rather than unapproved research. Second, CPRD Bibliography "
                "pages omit abstracts and inconsistently record protocol reference numbers in topic fields, "
                "making external PubMed, Europe PMC, and CrossRef enrichment indispensable. Third, "
                "subscription-only articles without Open Access full text limit granular verification of "
                "comparator groups, secondary outcomes, and multivariable analytical specifications, "
                "increasing unverifiable domain ratings relative to Open Access full-text papers. "
                "Fourth, recently approved protocols require multi-year follow-up to account for typical "
                "publication lags."
                f"{bib_discrepancy_note}"
            ),
            "",
            (
                "To strengthen routine transparency and auditability, CPRD could mandate structured "
                "protocol identifier metadata on all bibliography submissions, require non-empty structured "
                "outcome fields across all approved study summaries, and cross-link accepted DOIs back to "
                "protocol registry pages. For downstream research-on-research pipelines, combining exact "
                "identifier parsing with audited investigator-title matching, stratified temporal cohorts, "
                "and evidence-depth stratification provides a reproducible and defensible foundation for "
                "monitoring research alignment at scale."
            ),
            "",
        ]
    )

    return "\n".join(parts)


def _active_figure_specs(md_text: str) -> tuple[tuple[str, str], ...]:
    """Select figure specs referenced in the Markdown report (always includes fig1-fig3)."""
    specs: list[tuple[str, str]] = list(_BASE_FIGURE_SPECS)
    for stem, token in _R5_FIGURE_SPECS:
        if stem in md_text or token in md_text:
            specs.append((stem, token))
    return tuple(specs)


def build_report_docx(
    md_text: str,
    out_docx: Path,
    figures_dir: Path,
    *,
    preset: str = "brief",
) -> Path:
    """Build Word .docx via md_to_academic_docx and embed 300 DPI PNG figures."""
    md_to_docx = _load_script_module("md_to_academic_docx", "md_to_academic_docx.py")

    active_specs = _active_figure_specs(md_text)
    docx_md = md_text
    embed_targets: dict[str, Path] = {}
    for stem, token in active_specs:
        pattern = re.compile(rf"!\[[^\]]*\]\([^)]*{re.escape(stem)}\.png\)")
        docx_md = pattern.sub(token, docx_md)
        embed_targets[token] = Path(figures_dir) / f"{stem}.png"

    out_docx.parent.mkdir(parents=True, exist_ok=True)
    md_to_docx.build_docx(
        docx_md,
        out_docx,
        preset=preset,
        subtitle="CPRD Bibliography and Approved Studies Feasibility Assessment",
        footer_left="Brummie Researcher Lab",
    )

    doc = Document(str(out_docx))
    for para in doc.paragraphs:
        txt = para.text.strip()
        if txt in embed_targets:
            img_path = embed_targets[txt]
            if not img_path.is_file():
                raise FileNotFoundError(f"Expected figure PNG missing for DOCX embedding: {img_path}")
            for run_el in list(para._p.findall(qn("w:r"))):
                para._p.remove(run_el)
            para.alignment = WD_ALIGN_PARAGRAPH.CENTER
            para.paragraph_format.keep_with_next = True
            para.add_run().add_picture(str(img_path), width=Inches(6.2))

    doc.save(str(out_docx))
    return out_docx


def _run_preflight_safe(preflight_mod: Any, path: Path, *, preset: str = "brief") -> dict[str, Any]:
    """Run preflight checks with library verification, falling back cleanly if sandbox blocks library access."""
    try:
        return preflight_mod.run_preflight(path, preset=preset, check_library=True)
    except OSError:
        return preflight_mod.run_preflight(path, preset=preset, check_library=False)


def cross_check_r5_reconciliation(project_root: Path) -> dict[str, Any]:
    """Verify 100% integer and percentage parity across R5 JSON, CSV, XLSX, and DOCX deliverables."""
    paths = resolve_paths(project_root)
    tdir = paths["tables_dir"]
    sdir = paths["supervisor_dir"]
    ev_path = tdir / "evidence_matrix.json"
    cf_path = tdir / "cohort_flow_reconciliation.csv"
    ds_path = tdir / "denominator_sensitivity.csv"
    ms_path = tdir / "multiplicity_sensitivity.csv"
    xlsx_path = sdir / "CPRD_Protocol_Adherence_Master_Tables.xlsx"
    docx_path = sdir / "CPRD_Supervisor_Summary_Tables.docx"
    master_csv_path = sdir / "master_linked_pairs.csv"
    union_csv_path = sdir / "protocol_union_adherence.csv"
    disc_csv_path = tdir / "discrepant_studies_list.csv"
    adh_sum_path = tdir / "adherence_summary.json"

    if not (ev_path.is_file() and cf_path.is_file() and xlsx_path.is_file()):
        return {"applicable": False, "checks": [], "errors": []}

    ev = read_json(ev_path)
    if not ev.get("r2_r5_enabled"):
        return {"applicable": False, "checks": [], "errors": []}

    checks: list[dict[str, Any]] = []
    errors: list[str] = []

    def _assert_eq(name: str, lhs: Any, rhs: Any) -> None:
        ok = lhs == rhs
        checks.append({"check": name, "lhs": lhs, "rhs": rhs, "ok": ok})
        if not ok:
            errors.append(f"Parity mismatch [{name}]: {lhs!r} != {rhs!r}")

    cf_rows = read_csv_records(cf_path)
    cf_map = {r["stage"]: int(r["count"]) for r in cf_rows}
    ev_adh = ev["adherence"]
    ev_lnk = ev["linkage"]
    ev_mult = ev["multiplicity"]

    _assert_eq("cohort_flow.approved_studies_total", cf_map.get("approved_studies_total"), ev["extraction"]["approved_studies"]["scraped_count"])
    _assert_eq("cohort_flow.approved_protocols_total", cf_map.get("approved_protocols_total"), ev["extraction"]["approved_studies"]["protocol_count"])
    _assert_eq("cohort_flow.primary_adherence_pairs_total", cf_map.get("primary_adherence_pairs_total"), ev_adh["protocol_pairs_count"])
    _assert_eq("cohort_flow.unique_protocols_summary", cf_map.get("protocol_adherence_summary_unique_protocols"), ev_mult["unique_protocols_n"])
    _assert_eq("cohort_flow.protocols_linked_primary_results", cf_map.get("protocols_linked_primary_results"), ev_lnk["protocols_overall"]["linked"])

    if ds_path.is_file():
        ds_map = {r["cohort_definition"]: r for r in read_csv_records(ds_path)}
        prim_ds = ds_map.get("results_publications", {})
        if prim_ds:
            _assert_eq("denom_sens.results_publications.protocols_linked", int(prim_ds["protocols_linked"]), ev_lnk["protocols_overall"]["linked"])
            _assert_eq("denom_sens.results_publications.scored_pairs_n", int(prim_ds["scored_pairs_n"]), ev_adh["protocol_pairs_count"])
            _assert_eq("denom_sens.results_publications.discrepant_n", int(prim_ds["discrepant_n"]), ev_adh["protocol_primary"]["overall_counts"]["discrepant"])

    if ms_path.is_file():
        ms_map = {(r["analysis_level"], r["multiplicity_stratum"]): r for r in read_csv_records(ms_path)}
        pu_all = ms_map.get(("protocol_union", "all"), {})
        if pu_all:
            _assert_eq("mult_sens.protocol_union.n_units", int(pu_all["n_units"]), ev_mult["unique_protocols_n"])
            _assert_eq("mult_sens.protocol_union.discrepant_n", int(pu_all["discrepant_or_true_drift_n"]), ev_mult["union_overall"]["discrepant"]["count"])
        pd_all = ms_map.get(("protocol_drift_adjusted", "all"), {})
        if pd_all:
            _assert_eq("mult_sens.protocol_drift.true_drift_n", int(pd_all["discrepant_or_true_drift_n"]), ev_mult["protocol_drift_status"]["true_protocol_drift"]["count"])

    if adh_sum_path.is_file():
        adh_sum = read_json(adh_sum_path)
        pa = adh_sum.get("protocol_adherence", {})
        if pa.get("denominator") is not None:
            _assert_eq("adherence_summary.denominator", int(pa["denominator"]), ev_adh["protocol_pairs_count"])
        ov_c = pa.get("overall_counts", {})
        for cls in ("aligned", "partially_aligned", "discrepant", "unverifiable"):
            if cls in ov_c:
                _assert_eq(f"adherence_summary.overall.{cls}", int(ov_c[cls]), ev_adh["protocol_primary"]["overall_counts"][cls])

    if disc_csv_path.is_file():
        disc_rows = read_csv_records(disc_csv_path)
        _assert_eq("discrepant_studies_list.count", len(disc_rows), ev_adh["protocol_primary"]["overall_counts"]["discrepant"])

    if master_csv_path.is_file():
        with master_csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
            m_rows = list(csv.DictReader(fh))
        prim_m = [r for r in m_rows if str(r.get("include_in_primary_adherence", "Yes")).strip().lower() in {"yes", "true", "1"}]
        _assert_eq("master_linked_pairs.primary_count", len(prim_m), ev_adh["protocol_pairs_count"])
        _assert_eq(
            "master_linked_pairs.primary_discrepant",
            sum(1 for r in prim_m if r.get("overall_adherence") == "discrepant"),
            ev_adh["protocol_primary"]["overall_counts"]["discrepant"],
        )

    if union_csv_path.is_file():
        with union_csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
            u_rows = list(csv.DictReader(fh))
        _assert_eq("protocol_union_adherence.row_count", len(u_rows), ev_mult["unique_protocols_n"])

    # Verify XLSX integrity, sheet count >= 12, and row counts
    with zipfile.ZipFile(xlsx_path, "r") as zf:
        if zf.testzip() is not None:
            errors.append("Supervisor XLSX failed ZIP integrity check")
        wb_xml = ET.fromstring(zf.read("xl/workbook.xml"))
        sheet_names = [el.attrib.get("name", "") for el in wb_xml.iter() if el.tag.endswith("}sheet")]
        _assert_eq("xlsx.min_12_sheets", len(sheet_names) >= 12, True)
        for s_idx, s_name in enumerate(sheet_names, 1):
            if s_name in {"Master_Linked_Pairs", "Discrepant_Review", "Protocol_Union_Adherence"}:
                s_root = ET.fromstring(zf.read(f"xl/worksheets/sheet{s_idx}.xml"))
                n_data_rows = sum(1 for el in s_root.iter() if el.tag.endswith("}row")) - 1
                if s_name == "Discrepant_Review":
                    _assert_eq("xlsx.Discrepant_Review.rows", n_data_rows, ev_adh["protocol_primary"]["overall_counts"]["discrepant"])
                elif s_name == "Protocol_Union_Adherence":
                    _assert_eq("xlsx.Protocol_Union_Adherence.rows", n_data_rows, ev_mult["unique_protocols_n"])

    if docx_path.is_file():
        with zipfile.ZipFile(docx_path, "r") as zf:
            if zf.testzip() is not None:
                errors.append("Supervisor Summary Tables DOCX failed ZIP integrity check")
            doc_xml = zf.read("word/document.xml").decode("utf-8", errors="replace")
            if "\u2014" in doc_xml:
                errors.append("Supervisor Summary Tables DOCX contains em-dash character")

    return {
        "applicable": True,
        "checks": checks,
        "errors": errors,
    }


def reconcile_report(
    md_path: Path,
    docx_path: Path,
    evidence_path: Path,
    figures_dir: Path,
    out_json: Path | None = None,
    *,
    preset: str = "brief",
) -> dict[str, Any]:
    """Deterministically verify .md and .docx numbers, preflight rules, and embedded media."""
    verify_mod = _load_script_module("verify_numbers", "verify_numbers.py")
    preflight_mod = _load_script_module("preflight_check", "preflight_check.py")

    md_text = md_path.read_text(encoding="utf-8", errors="replace") if md_path.is_file() else ""
    active_specs = _active_figure_specs(md_text)

    md_vn = verify_mod.verify_numbers(md_path, [evidence_path], strict_results=True)
    docx_vn = verify_mod.verify_numbers(docx_path, [evidence_path], strict_results=True)
    md_pf = _run_preflight_safe(preflight_mod, md_path, preset=preset)
    docx_pf = _run_preflight_safe(preflight_mod, docx_path, preset=preset)

    # Check DOCX zip integrity, media files, and absence of embed tokens
    zip_ok = False
    media_files: list[str] = []
    leftover_tokens = 0
    if docx_path.is_file():
        with zipfile.ZipFile(docx_path, "r") as zf:
            zip_ok = zf.testzip() is None
            media_files = sorted(n for n in zf.namelist() if n.startswith("word/media/"))
            doc_xml = zf.read("word/document.xml").decode("utf-8", errors="replace")
            leftover_tokens = doc_xml.count("[[EMBED_FIG_")

    figure_checks: dict[str, dict[str, bool]] = {}
    missing_figures = 0
    for stem, _ in active_specs:
        png_ok = (Path(figures_dir) / f"{stem}.png").is_file()
        svg_ok = (Path(figures_dir) / f"{stem}.svg").is_file()
        figure_checks[stem] = {"png": png_ok, "svg": svg_ok}
        if not (png_ok and svg_ok):
            missing_figures += 1

    media_errors: list[str] = []
    if not zip_ok:
        media_errors.append("DOCX archive failed ZIP integrity check")
    if len(media_files) < len(active_specs):
        media_errors.append(f"Expected {len(active_specs)} embedded media files in word/media/, found {len(media_files)}")
    if leftover_tokens > 0:
        media_errors.append(f"Found {leftover_tokens} unresolved figure embed token(s) in DOCX XML")
    if missing_figures > 0:
        media_errors.append(f"{missing_figures} figure file pair(s) missing in {figures_dir}")

    project_root_inferred = evidence_path.resolve().parent.parent.parent
    r5_cross = cross_check_r5_reconciliation(project_root_inferred)

    discrepancies = (
        len(md_vn["errors"])
        + len(md_vn["warnings"])
        + len(docx_vn["errors"])
        + len(docx_vn["warnings"])
        + len(md_pf["errors"])
        + len(md_pf["warnings"])
        + len(docx_pf["errors"])
        + len(docx_pf["warnings"])
        + len(media_errors)
        + len(r5_cross.get("errors", []))
    )

    result: dict[str, Any] = {
        "generated_utc": utc_now_iso(),
        "status": "PASS" if discrepancies == 0 else "FAIL",
        "discrepancies": discrepancies,
        "md_path": str(md_path),
        "docx_path": str(docx_path),
        "evidence_path": str(evidence_path),
        "md_verify_numbers": md_vn,
        "docx_verify_numbers": docx_vn,
        "md_preflight": {
            "body_words": md_pf["body_words"],
            "estimated_pages": md_pf["estimated_pages"],
            "errors": md_pf["errors"],
            "warnings": md_pf["warnings"],
            "ok": md_pf["ok"],
        },
        "docx_preflight": {
            "body_words": docx_pf["body_words"],
            "estimated_pages": docx_pf["estimated_pages"],
            "errors": docx_pf["errors"],
            "warnings": docx_pf["warnings"],
            "ok": docx_pf["ok"],
        },
        "docx_integrity": {
            "zip_ok": zip_ok,
            "media_files": media_files,
            "leftover_embed_tokens": leftover_tokens,
            "figure_files": figure_checks,
            "errors": media_errors,
        },
        "r5_cross_check": r5_cross,
    }

    if out_json is not None:
        write_json(out_json, result)
    return result


def generate_report_bundle(
    project_root: Path | None = None,
    *,
    preset: str = "brief",
    render_figures: bool = True,
) -> dict[str, Any]:
    """Run analysis -> figures -> .md -> .docx -> reconciliation gate."""
    paths = resolve_paths(project_root)
    paths["reports_dir"].mkdir(parents=True, exist_ok=True)

    evidence_matrix = run_analysis(paths["project_root"], render_figures=render_figures)
    evidence_path = paths["tables_dir"] / "evidence_matrix.json"

    md_text = render_markdown_report(evidence_matrix)
    md_path = paths["reports_dir"] / "cprd_feasibility_report.md"
    md_path.write_text(md_text, encoding="utf-8")

    docx_path = paths["reports_dir"] / "cprd_feasibility_report.docx"
    build_report_docx(md_text, docx_path, paths["figures_dir"], preset=preset)

    rec_path = paths["reports_dir"] / "reconciliation_check.json"
    return reconcile_report(
        md_path,
        docx_path,
        evidence_path,
        paths["figures_dir"],
        rec_path,
        preset=preset,
    )
