"""R5 numeric reconciliation and deliverable integrity tests across tables, figures, and supervisor pack."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from docx import Document

from cprd_adherence.config import read_csv_records, read_json

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
TABLES_DIR = PROJECT_ROOT / "outputs" / "tables"
FIGURES_DIR = PROJECT_ROOT / "outputs" / "figures"
SUPERVISOR_DIR = PROJECT_ROOT / "outputs" / "supervisor_pack"
REPORTS_DIR = PROJECT_ROOT / "reports"


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in {"true", "1", "yes"}


def _extract_xlsx_text_and_sheets(xlsx_path: Path) -> tuple[list[str], str]:
    """Read sheet names and all shared/inline string + numeric cell text from an .xlsx archive."""
    ns_main = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(xlsx_path, "r") as zf:
        assert zf.testzip() is None, f"Corrupted XLSX zip archive: {xlsx_path}"
        wb_xml = ET.fromstring(zf.read("xl/workbook.xml"))
        sheet_names = [
            el.attrib.get("name", "")
            for el in wb_xml.findall(f".//{ns_main}sheet")
            if el.attrib.get("name")
        ]
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            ss_xml = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_xml.findall(f".//{ns_main}si"):
                shared_strings.append("".join(si.itertext()))

        cell_texts: list[str] = []
        for name in sorted(zf.namelist()):
            if name.startswith("xl/worksheets/sheet") and name.endswith(".xml"):
                ws_xml = ET.fromstring(zf.read(name))
                for cell in ws_xml.findall(f".//{ns_main}c"):
                    ctype = cell.attrib.get("t", "")
                    v_el = cell.find(f"{ns_main}v")
                    is_el = cell.find(f"{ns_main}is")
                    if ctype == "s" and v_el is not None and v_el.text is not None:
                        idx = int(v_el.text)
                        if 0 <= idx < len(shared_strings):
                            cell_texts.append(shared_strings[idx])
                    elif ctype == "inlineStr" and is_el is not None:
                        cell_texts.append("".join(is_el.itertext()))
                    elif v_el is not None and v_el.text is not None:
                        cell_texts.append(v_el.text)
        return sheet_names, "\n".join(cell_texts)


def _extract_docx_all_text(docx_path: Path) -> str:
    with zipfile.ZipFile(docx_path, "r") as zf:
        assert zf.testzip() is None, f"Corrupted DOCX zip archive: {docx_path}"
    doc = Document(str(docx_path))
    parts: list[str] = [p.text for p in doc.paragraphs if p.text]
    for tbl in doc.tables:
        for row in tbl.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Deliverable Presence & Structural Checks
# ---------------------------------------------------------------------------


def test_real_r5_required_tables_figures_and_supervisor_pack_exist() -> None:
    required_tables = [
        "evidence_matrix.json",
        "adherence_summary.json",
        "linkage_metrics.json",
        "external_verification_audit.json",
        "cohort_flow_reconciliation.csv",
        "denominator_sensitivity.csv",
        "multiplicity_sensitivity.csv",
        "external_discovery_summary.csv",
        "coverage_summary.csv",
        "discrepancy_by_institution.csv",
        "discrepancy_by_research_group.csv",
        "discrepancy_by_research_topic.csv",
        "discrepancy_by_chief_investigator.csv",
        "discrepant_studies_list.csv",
    ]
    for filename in required_tables:
        path = TABLES_DIR / filename
        assert path.is_file() and path.stat().st_size > 0, f"Missing or empty table: {path}"

    # Figures fig1..fig9 dual PNG + SVG
    for fig_num in range(1, 10):
        pngs = list(FIGURES_DIR.glob(f"fig{fig_num}_*.png"))
        svgs = list(FIGURES_DIR.glob(f"fig{fig_num}_*.svg"))
        assert len(pngs) == 1 and pngs[0].stat().st_size > 0, (
            f"Expected exactly 1 non-empty fig{fig_num}_*.png in {FIGURES_DIR}"
        )
        assert len(svgs) == 1 and svgs[0].stat().st_size > 0, (
            f"Expected exactly 1 non-empty fig{fig_num}_*.svg in {FIGURES_DIR}"
        )

    for exact_stem in (
        "fig1_temporal_coverage",
        "fig2_linkage_funnel",
        "fig3_adherence_breakdown",
        "fig8_pair_vs_protocol_union_adherence",
        "fig9_cohort_flow_and_external_yield",
    ):
        assert (FIGURES_DIR / f"{exact_stem}.png").is_file(), f"Missing {exact_stem}.png"
        assert (FIGURES_DIR / f"{exact_stem}.svg").is_file(), f"Missing {exact_stem}.svg"

    # Supervisor pack files
    required_supervisor = [
        "CPRD_Protocol_Adherence_Master_Tables.xlsx",
        "CPRD_Supervisor_Summary_Tables.docx",
        "master_linked_pairs.csv",
        "master_linked_pairs_data_dictionary.csv",
        "master_linked_pairs_data_dictionary.md",
        "protocol_union_adherence.csv",
    ]
    for filename in required_supervisor:
        path = SUPERVISOR_DIR / filename
        assert path.is_file() and path.stat().st_size > 0, f"Missing or empty supervisor file: {path}"

    # Reconciliation check JSON
    recon_path = REPORTS_DIR / "reconciliation_check.json"
    assert recon_path.is_file(), f"Missing {recon_path}"
    recon = read_json(recon_path)
    assert recon.get("status") == "PASS"
    assert recon.get("discrepancies") == 0


# ---------------------------------------------------------------------------
# 100% Numeric Parity & Reconciliation Across All Deliverables
# ---------------------------------------------------------------------------


def test_real_r5_cohort_flow_and_denominator_sensitivity_reconciliation() -> None:
    approved = read_csv_records(PROCESSED_DIR / "cprd_approved_studies.csv")
    bib = read_csv_records(PROCESSED_DIR / "cprd_bibliography.csv")
    unified = read_csv_records(PROCESSED_DIR / "linkage_pairs_unified.csv")
    reconciled = read_csv_records(PROCESSED_DIR / "adherence_reconciled.csv")

    flow_rows = read_csv_records(TABLES_DIR / "cohort_flow_reconciliation.csv")
    sens_rows = read_csv_records(TABLES_DIR / "denominator_sensitivity.csv")

    assert len(approved) == 3433
    assert sum(1 for r in approved if r.get("study_type") == "Protocol") == 3346
    assert sum(1 for r in approved if r.get("study_type") == "Feasibility Study") == 87
    assert len(bib) == 3824

    primary_reconciled = [
        r
        for r in reconciled
        if r.get("study_type", "").strip().lower() == "protocol"
        and _parse_bool(r.get("include_in_primary_adherence", True))
    ]
    primary_unified = [
        r
        for r in unified
        if _parse_bool(r.get("include_in_primary_adherence", True))
        and r.get("match_tier") in {"Tier 1A", "Tier 1B", "Tier 2A", "Tier 2B"}
    ]
    assert len(primary_reconciled) == len(primary_unified), (
        f"Primary reconciled pairs ({len(primary_reconciled)}) != primary unified pairs ({len(primary_unified)})"
    )

    # Check exact integer reconciliation in cohort_flow_reconciliation.csv
    assert flow_rows, "cohort_flow_reconciliation.csv must not be empty"
    flow_text = json.dumps(flow_rows)
    for expected_int in (
        len(approved),
        3346,
        len(bib),
        len(unified),
        len(primary_reconciled),
    ):
        assert str(expected_int) in flow_text, (
            f"Expected reconciled integer {expected_int} in cohort_flow_reconciliation.csv"
        )

    # Check denominator_sensitivity.csv covers key R3/R5 sensitivity specifications
    assert len(sens_rows) >= 5
    sens_names = " | ".join(
        str(r.get("cohort_definition") or r.get("denominator_name") or r.get("sensitivity_scenario") or next(iter(r.values()), ""))
        for r in sens_rows
    ).lower()
    for expected_kw in ("results", "original", "internal", "2015", "2021"):
        assert expected_kw in sens_names, (
            f"Expected sensitivity scenario keyword {expected_kw!r} in denominator_sensitivity.csv"
        )


def test_real_r5_adherence_evidence_matrix_and_multiplicity_numeric_parity() -> None:
    reconciled = read_csv_records(PROCESSED_DIR / "adherence_reconciled.csv")
    proto_sum = read_csv_records(PROCESSED_DIR / "protocol_adherence_summary.csv")
    adh_json = read_json(TABLES_DIR / "adherence_summary.json")
    ev_matrix = read_json(TABLES_DIR / "evidence_matrix.json")
    mult_rows = read_csv_records(TABLES_DIR / "multiplicity_sensitivity.csv")
    linkage_metrics = read_json(TABLES_DIR / "linkage_metrics.json")

    # linkage_metrics.json explicitly tagged as pre-R1 baseline audit
    assert linkage_metrics.get("audit_scope") == "baseline_pre_r1_internal_linkage"

    primary_rows = [
        r
        for r in reconciled
        if r.get("study_type", "").strip().lower() == "protocol"
        and _parse_bool(r.get("include_in_primary_adherence", True))
    ]
    n_primary = len(primary_rows)
    assert adh_json["protocol_adherence"]["denominator"] == n_primary
    assert ev_matrix["adherence"]["protocol_primary"]["denominator"] == n_primary

    for cls in ("aligned", "partially_aligned", "discrepant", "unverifiable"):
        expected_cnt = sum(1 for r in primary_rows if r["adjudicated_overall"] == cls)
        assert adh_json["protocol_adherence"]["overall_counts"][cls] == expected_cnt
        assert ev_matrix["adherence"]["protocol_primary"]["overall_counts"][cls] == expected_cnt

    for depth in ("full_text_oa", "abstract_only", "metadata_only"):
        expected_depth_cnt = sum(1 for r in primary_rows if r["evidence_depth"] == depth)
        assert adh_json["protocol_adherence"]["by_evidence_depth"][depth] == expected_depth_cnt

    # Multiplicity parity across protocol_adherence_summary.csv, multiplicity_sensitivity.csv, and evidence_matrix.json
    n_protocols = len(proto_sum)
    assert n_protocols == len({(r["study_slug"], r["study_reference_id"]) for r in primary_rows})
    union_disc = sum(1 for r in proto_sum if r["union_overall_adherence"] == "discrepant")
    worst_disc = sum(1 for r in proto_sum if r["worst_overall_adherence"] == "discrepant")
    true_drift_proto = sum(1 for r in proto_sum if r["protocol_drift_status"] == "true_protocol_drift")
    true_drift_pair = sum(1 for r in primary_rows if r["drift_classification"] == "true_protocol_drift")

    assert union_disc <= worst_disc
    assert true_drift_proto <= union_disc or true_drift_proto <= worst_disc

    mult_blob = json.dumps(mult_rows)
    for num in (n_primary, n_protocols, union_disc, worst_disc, true_drift_proto, true_drift_pair):
        assert str(num) in mult_blob, (
            f"Expected multiplicity metric {num} in multiplicity_sensitivity.csv"
        )


def test_real_r5_supervisor_pack_parity_xlsx_docx_and_no_stale_proxies() -> None:
    reconciled = read_csv_records(PROCESSED_DIR / "adherence_reconciled.csv")
    proto_sum = read_csv_records(PROCESSED_DIR / "protocol_adherence_summary.csv")
    adh_json = read_json(TABLES_DIR / "adherence_summary.json")

    primary_rows = [
        r
        for r in reconciled
        if r.get("study_type", "").strip().lower() == "protocol"
        and _parse_bool(r.get("include_in_primary_adherence", True))
    ]
    n_primary = len(primary_rows)
    n_protocols = len(proto_sum)

    # 1. master_linked_pairs.csv & protocol_union_adherence.csv parity
    master_rows = read_csv_records(SUPERVISOR_DIR / "master_linked_pairs.csv")
    sup_proto_rows = read_csv_records(SUPERVISOR_DIR / "protocol_union_adherence.csv")
    assert len(master_rows) == len(primary_rows), (
        f"master_linked_pairs.csv ({len(master_rows)}) != primary adherence pairs ({len(primary_rows)})"
    )
    assert len(sup_proto_rows) == n_protocols
    for col in ("link_origin", "external_pub_id", "publication_content_type", "drift_classification"):
        assert col in master_rows[0], f"Missing column {col!r} in master_linked_pairs.csv"

    dict_csv = read_csv_records(SUPERVISOR_DIR / "master_linked_pairs_data_dictionary.csv")
    dict_vars = {r.get("column_name") or r.get("variable") or next(iter(r.values()), "") for r in dict_csv}
    dict_md = (SUPERVISOR_DIR / "master_linked_pairs_data_dictionary.md").read_text(encoding="utf-8")
    for col in ("link_origin", "external_pub_id", "publication_content_type", "drift_classification"):
        assert col in dict_vars or col in dict_md, f"Data dictionary missing {col!r}"

    # 2. XLSX workbook validation and numeric parity
    xlsx_path = SUPERVISOR_DIR / "CPRD_Protocol_Adherence_Master_Tables.xlsx"
    sheet_names, xlsx_text = _extract_xlsx_text_and_sheets(xlsx_path)
    assert len(sheet_names) >= 3, f"Expected multi-sheet supervisor workbook, got {sheet_names}"
    assert str(n_primary) in xlsx_text, f"Primary denominator {n_primary} missing from XLSX"
    assert str(n_protocols) in xlsx_text, f"Protocol count {n_protocols} missing from XLSX"
    # Ensure stale baseline hardcoded proxy count (974) is not presented as cleaned primary total
    if n_primary != 974:
        assert not re.search(r"\b974\s+linked\s+pairs\b", xlsx_text, re.IGNORECASE)

    # 3. DOCX summary tables validation and numeric parity
    docx_path = SUPERVISOR_DIR / "CPRD_Supervisor_Summary_Tables.docx"
    docx_text = _extract_docx_all_text(docx_path)
    assert "[[EMBED_" not in docx_text
    assert f"{n_primary:,}" in docx_text or str(n_primary) in docx_text, (
        f"Primary denominator {n_primary} missing from CPRD_Supervisor_Summary_Tables.docx"
    )
    assert f"{n_protocols:,}" in docx_text or str(n_protocols) in docx_text, (
        f"Protocol count {n_protocols} missing from CPRD_Supervisor_Summary_Tables.docx"
    )
    reviewed_n = adh_json["scope"]["reviewed_pairs_count"]
    assert str(reviewed_n) in docx_text, (
        f"Reviewed pairs count {reviewed_n} missing from CPRD_Supervisor_Summary_Tables.docx"
    )
