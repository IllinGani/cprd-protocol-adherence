#!/usr/bin/env python3
"""Build supervisor-ready master pack (.xlsx, .docx, flat CSVs, data dictionary, and discrepant list)."""

from __future__ import annotations

import argparse
import csv
import json
import sys
import zipfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from docx.shared import Inches, Pt, RGBColor

from cprd_adherence.analysis import (
    _synthesise_protocol_adherence_summary,
    resolve_paths,
)
from cprd_adherence.config import read_csv_records, read_json, write_csv_records

DOMAIN_COLS = [
    ("D1", "adjudicated_d1", "d1_data_linkages"),
    ("D2", "adjudicated_d2", "d2_design_population"),
    ("D3", "adjudicated_d3", "d3_exposure"),
    ("D4", "adjudicated_d4", "d4_comparator"),
    ("D5", "adjudicated_d5", "d5_outcomes"),
    ("D6", "adjudicated_d6", "d6_methods"),
]


def _parse_bool(val: Any) -> bool:
    return str(val or "").strip().lower() in {"1", "true", "yes", "y"}


def _parse_int(val: Any) -> int | None:
    try:
        s = str(val or "").strip()
        return int(float(s)) if s else None
    except ValueError:
        return None


def _col_letter(idx: int) -> str:
    s = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        s = chr(65 + rem) + s
    return s


def _sanitize_xml(val: Any) -> str:
    if val is None:
        return ""
    s = str(val)
    return "".join(ch for ch in s if ch in ("\t", "\n", "\r") or ord(ch) >= 32)


def _build_sheet_xml(
    rows: list[list[Any]],
    header_row_idx: int = 1,
    freeze_header: bool = True,
    col_widths: list[int] | None = None,
) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
    ]
    if freeze_header and header_row_idx >= 1:
        lines.append(
            f'<sheetViews><sheetView workbookViewId="0">'
            f'<pane ySplit="{header_row_idx}" topLeftCell="A{header_row_idx + 1}" activePane="bottomLeft" state="frozen"/>'
            f"</sheetView></sheetViews>"
        )
    if col_widths:
        lines.append("<cols>")
        for i, w in enumerate(col_widths, 1):
            lines.append(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>')
        lines.append("</cols>")
    lines.append("<sheetData>")
    for r_idx, row in enumerate(rows, 1):
        lines.append(f'<row r="{r_idx}">')
        for c_idx, val in enumerate(row, 1):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            style = ' s="1"' if r_idx == header_row_idx else ""
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                lines.append(f'<c r="{ref}"{style}><v>{val}</v></c>')
            else:
                txt = escape(_sanitize_xml(val))
                lines.append(f'<c r="{ref}" t="inlineStr"{style}><is><t>{txt}</t></is></c>')
        lines.append("</row>")
    lines.append("</sheetData>")
    if freeze_header and rows and max(len(r) for r in rows) > 0:
        max_col = _col_letter(max(len(r) for r in rows))
        lines.append(f'<autoFilter ref="A{header_row_idx}:{max_col}{len(rows)}"/>')
    lines.append("</worksheet>")
    return "\n".join(lines)


def _dicts_to_rows(dict_list: list[dict[str, Any]], fallback_headers: list[str] | None = None) -> list[list[Any]]:
    if not dict_list:
        return [fallback_headers] if fallback_headers else [[]]
    headers = list(dict_list[0].keys())
    out: list[list[Any]] = [headers]
    for d in dict_list:
        row: list[Any] = []
        for h in headers:
            v = d.get(h, "")
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                row.append(v)
            elif isinstance(v, str) and v.isdigit():
                row.append(int(v))
            else:
                if isinstance(v, str) and "." in v and v.replace(".", "", 1).isdigit():
                    try:
                        row.append(float(v))
                        continue
                    except ValueError:
                        pass
                row.append(v)
        out.append(row)
    return out


def _read_opt_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    return read_csv_records(path)


def _write_xlsx(xlsx_path: Path, sheets: list[tuple[str, list[list[Any]], int, bool, list[int]]]) -> None:
    xlsx_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(xlsx_path, "w", zipfile.ZIP_DEFLATED) as zf:
        ct_parts = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
            '<Default Extension="xml" ContentType="application/xml"/>',
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
        ]
        for i in range(1, len(sheets) + 1):
            ct_parts.append(
                f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
                f'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            )
        ct_parts.append("</Types>")
        zf.writestr("[Content_Types].xml", "\n".join(ct_parts))

        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>\n'
            "</Relationships>",
        )

        zf.writestr(
            "xl/styles.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">\n'
            '<fonts count="2">\n'
            '  <font><sz val="10"/><name val="Calibri"/></font>\n'
            '  <font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>\n'
            "</fonts>\n"
            '<fills count="3">\n'
            '  <fill><patternFill patternType="none"/></fill>\n'
            '  <fill><patternFill patternType="gray125"/></fill>\n'
            '  <fill><patternFill patternType="solid"><fgColor rgb="FF1F4E78"/><bgColor indexed="64"/></patternFill></fill>\n'
            "</fills>\n"
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>\n'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>\n'
            '<cellXfs count="2">\n'
            '  <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>\n'
            '  <xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>\n'
            "</cellXfs>\n"
            "</styleSheet>",
        )

        wb_lines = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">',
            "<sheets>",
        ]
        rel_lines = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
            '<Relationship Id="rIdStyle" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>',
        ]
        for i, (name, s_rows, hdr, frz, widths) in enumerate(sheets, 1):
            safe_name = name[:31]
            wb_lines.append(f'<sheet name="{escape(safe_name)}" sheetId="{i}" r:id="rId{i}"/>')
            rel_lines.append(
                f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
            )
            zf.writestr(f"xl/worksheets/sheet{i}.xml", _build_sheet_xml(s_rows, hdr, frz, widths))
        wb_lines.extend(["</sheets>", "</workbook>"])
        rel_lines.append("</Relationships>")
        zf.writestr("xl/workbook.xml", "\n".join(wb_lines))
        zf.writestr("xl/_rels/workbook.xml.rels", "\n".join(rel_lines))


def _build_data_dictionary(
    *,
    n_master: int,
    n_primary: int,
    n_disc: int,
    n_union: int,
) -> list[dict[str, str]]:
    return [
        {
            "column_name": "pair_id",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "String",
            "source": "Linkage pipeline",
            "allowed_values_or_format": "{study_slug}__{study_reference_id}__{bibcite_id|external_pub_id}",
            "description": f"Unique identifier for each linked protocol-publication pair ({n_master:,} total rows; {n_primary:,} primary results pairs).",
        },
        {
            "column_name": "protocol_id",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review; Protocol_Union_Adherence",
            "data_type": "String",
            "source": "CPRD Approved Studies",
            "allowed_values_or_format": "ISAC/RDG reference (e.g. 18_197, 21_000683)",
            "description": "Official CPRD Independent Scientific Advisory Committee (ISAC) or Research Data Governance (RDG) protocol reference number.",
        },
        {
            "column_name": "approval_year",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review; Protocol_Union_Adherence",
            "data_type": "Integer",
            "source": "CPRD Approved Studies",
            "allowed_values_or_format": "YYYY (2015 to 2026)",
            "description": "Calendar year in which the study protocol was approved by CPRD.",
        },
        {
            "column_name": "protocol_title",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review; Protocol_Union_Adherence",
            "data_type": "String",
            "source": "CPRD Approved Studies",
            "allowed_values_or_format": "Free text",
            "description": "Full title of the approved study protocol as published on the CPRD Approved Studies portal.",
        },
        {
            "column_name": "chief_investigator",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review; Protocol_Union_Adherence",
            "data_type": "String",
            "source": "CPRD Approved Studies",
            "allowed_values_or_format": "Free text (may be blank)",
            "description": "Named Chief Investigator listed on the CPRD Approved Studies record.",
        },
        {
            "column_name": "institutions",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review; Protocol_Union_Adherence",
            "data_type": "String",
            "source": "CPRD Approved Studies",
            "allowed_values_or_format": "Semicolon-separated list",
            "description": "All collaborating institutions or organisations listed on the approved CPRD protocol.",
        },
        {
            "column_name": "protocol_url",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review; Protocol_Union_Adherence",
            "data_type": "URL",
            "source": "CPRD Approved Studies",
            "allowed_values_or_format": "https://www.cprd.com/approved-studies/...",
            "description": "Direct link to the live approved protocol summary page on the CPRD website.",
        },
        {
            "column_name": "link_origin",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Categorical",
            "source": "Unified linkage pipeline",
            "allowed_values_or_format": "internal_existing | internal_recovered | external_epmc | external_openalex | external_epmc_openalex",
            "description": "Provenance of the link: existing CPRD Bibliography link, recovered internal link via expanded context/XML scan, or newly discovered external publication from Europe PMC / OpenAlex.",
        },
        {
            "column_name": "bibcite_id",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Integer (blank if external)",
            "source": "CPRD Bibliography",
            "allowed_values_or_format": "Numeric ID or blank",
            "description": "Internal Drupal bibliography record ID assigned by the CPRD Bibliography portal (blank for external discoveries outside the CPRD Bibliography).",
        },
        {
            "column_name": "external_pub_id",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "String (blank if internal)",
            "source": "Scaled external search",
            "allowed_values_or_format": "EXT_<10hex> or blank",
            "description": "Stable SHA1-derived identifier for newly discovered external publications outside the CPRD Bibliography.",
        },
        {
            "column_name": "publication_content_type",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Categorical",
            "source": "Content classification",
            "allowed_values_or_format": "original_research | hta_nihr_report | published_protocol | preprint | letter_comment_editorial | erratum_corrigendum | conference_poster_abstract",
            "description": "Mutually exclusive publication content classification separating empirical results papers and NIHR/HTA monographs from non-results items.",
        },
        {
            "column_name": "is_results_publication",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Boolean (Yes/No)",
            "source": "Content classification",
            "allowed_values_or_format": "Yes | No",
            "description": "Yes for empirical results publications (original_research and empirical hta_nihr_report monographs); No for non-results items.",
        },
        {
            "column_name": "include_in_primary_adherence",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Boolean (Yes/No)",
            "source": "Cohort filter",
            "allowed_values_or_format": "Yes | No",
            "description": f"Yes for approved Protocol pairs linked to empirical results publications (n = {n_primary:,} primary adherence pairs); No for non-results items and exploratory feasibility studies.",
        },
        {
            "column_name": "multiplicity_group_size",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Integer",
            "source": "Multiplicity synthesis",
            "allowed_values_or_format": "Integer >= 1",
            "description": f"Total number of linked empirical-results publications mapped to the same approved protocol (across {n_union:,} unique linked protocols).",
        },
        {
            "column_name": "publication_year",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Integer",
            "source": "CPRD Bibliography / External Search",
            "allowed_values_or_format": "YYYY",
            "description": "Calendar year of publication.",
        },
        {
            "column_name": "publication_title",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "String",
            "source": "CPRD Bibliography / External Search",
            "allowed_values_or_format": "Free text",
            "description": "Title of the published article or monograph.",
        },
        {
            "column_name": "journal",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "String",
            "source": "CPRD Bibliography / Enrichment / External Search",
            "allowed_values_or_format": "Free text (may be blank)",
            "description": "Journal or monograph series title.",
        },
        {
            "column_name": "doi",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "String",
            "source": "CPRD Bibliography / Enrichment / External Search",
            "allowed_values_or_format": "DOI string (e.g. 10.1136/...)",
            "description": "Digital Object Identifier for the published paper, where available.",
        },
        {
            "column_name": "pmid",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Integer / String",
            "source": "CPRD Bibliography / Enrichment / External Search",
            "allowed_values_or_format": "PubMed ID (numeric, may be blank)",
            "description": "PubMed identifier (PMID) for the published paper, where available.",
        },
        {
            "column_name": "pmcid",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "String",
            "source": "Enrichment / External Search",
            "allowed_values_or_format": "PMC identifier (e.g. PMC9212140) or blank",
            "description": "PubMed Central identifier for Open Access full-text records, where available.",
        },
        {
            "column_name": "publication_url",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "URL",
            "source": "CPRD Bibliography / External Search",
            "allowed_values_or_format": "CPRD bibcite URL, Europe PMC URL, or https://doi.org/...",
            "description": "Direct link to the CPRD Bibliography entry (for internal links) or Europe PMC / DOI landing page (for external discoveries).",
        },
        {
            "column_name": "match_tier",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Categorical",
            "source": "Linkage pipeline",
            "allowed_values_or_format": "Tier 1A | Tier 1B | Tier 2A | Tier 2B",
            "description": "Linkage rule tier: Tier 1A = exact protocol ID match; Tier 1B = corroborated or same-format normalised protocol ID match (zero uncorroborated collisions); Tier 2A = title and surname match; Tier 2B = near-exact title plus contextual overlap.",
        },
        {
            "column_name": "evidence_depth",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Categorical",
            "source": "Enrichment / External Search",
            "allowed_values_or_format": "full_text_oa | abstract_only | metadata_only",
            "description": "Depth of publication text available for adherence scoring: full_text_oa = open-access XML or HTML full text; abstract_only = abstract without full text; metadata_only = title/metadata only.",
        },
        {
            "column_name": "overall_adherence",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Categorical",
            "source": "Adherence rubric (reconciled)",
            "allowed_values_or_format": "aligned | partially_aligned | discrepant | unverifiable",
            "description": "Final reconciled overall adherence rating across the six domains (incorporating blinded independent review adjudication where sampled).",
        },
        {
            "column_name": "drift_classification",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Categorical",
            "source": "Multiplicity & drift evaluation",
            "allowed_values_or_format": "aligned_complete | preparatory_or_substudy | true_protocol_drift | unverifiable_insufficient_text",
            "description": "Separates genuine protocol drift (true_protocol_drift) from narrow validation, codelist, feasibility, or umbrella-partitioned papers (preparatory_or_substudy).",
        },
        {
            "column_name": "drift_rationale",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "String",
            "source": "Multiplicity & drift evaluation",
            "allowed_values_or_format": "Free text",
            "description": "Explicit rationale explaining the assigned drift_classification.",
        },
        {
            "column_name": "n_discrepant_domains",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Integer",
            "source": "Adherence rubric (reconciled)",
            "allowed_values_or_format": "0 to 6",
            "description": "Count of rubric domains (D1 to D6) scored as discrepant for this pair.",
        },
        {
            "column_name": "discrepant_domains",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "String",
            "source": "Adherence rubric (reconciled)",
            "allowed_values_or_format": "Comma-separated list of D1..D6 (blank if 0)",
            "description": "Compact list of which specific domains were rated discrepant.",
        },
        {
            "column_name": "D1_data_linkages",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Categorical",
            "source": "Adherence rubric (reconciled)",
            "allowed_values_or_format": "aligned | partially_aligned | discrepant | unverifiable",
            "description": "Domain 1 adherence: CPRD database (GOLD/Aurum) and linked datasets (HES, ONS, IMD, NCRAS, etc.).",
        },
        {
            "column_name": "D2_design_population",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Categorical",
            "source": "Adherence rubric (reconciled)",
            "allowed_values_or_format": "aligned | partially_aligned | discrepant | unverifiable",
            "description": "Domain 2 adherence: Study design, eligibility criteria, study period, and target population.",
        },
        {
            "column_name": "D3_exposure",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Categorical",
            "source": "Adherence rubric (reconciled)",
            "allowed_values_or_format": "aligned | partially_aligned | discrepant | unverifiable",
            "description": "Domain 3 adherence: Primary exposure, drug class, risk factor, or intervention definition.",
        },
        {
            "column_name": "D4_comparator",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Categorical",
            "source": "Adherence rubric (reconciled)",
            "allowed_values_or_format": "aligned | partially_aligned | discrepant | unverifiable",
            "description": "Domain 4 adherence: Comparator, control group, or reference category (or single-arm consistency).",
        },
        {
            "column_name": "D5_outcomes",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Categorical",
            "source": "Adherence rubric (reconciled)",
            "allowed_values_or_format": "aligned | partially_aligned | discrepant | unverifiable",
            "description": "Domain 5 adherence: Primary and secondary health outcomes compared against approved protocol outcomes.",
        },
        {
            "column_name": "D6_methods",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "Categorical",
            "source": "Adherence rubric (reconciled)",
            "allowed_values_or_format": "aligned | partially_aligned | discrepant | unverifiable",
            "description": "Domain 6 adherence: Analytical and statistical modelling methods.",
        },
        {
            "column_name": "rationale",
            "sheet_scope": "Master_Linked_Pairs; Discrepant_Review",
            "data_type": "String",
            "source": "Adherence rubric / Adjudication",
            "allowed_values_or_format": "Free text",
            "description": "Domain-by-domain justification for the assigned adherence scores, including independent adjudication notes where reviewed.",
        },
        {
            "column_name": "supervisor_classification",
            "sheet_scope": "Discrepant_Review only",
            "data_type": "Categorical (blank)",
            "source": "Manual review",
            "allowed_values_or_format": "True drift | Preparatory/sub-study | False link | Unclear",
            "description": f"Blank column provided for supervisor adjudication of the {n_disc:,} primary discrepant pairs.",
        },
        {
            "column_name": "supervisor_notes",
            "sheet_scope": "Discrepant_Review only",
            "data_type": "String (blank)",
            "source": "Manual review",
            "allowed_values_or_format": "Free text",
            "description": "Blank column for free-text supervisor comments during manual adjudication.",
        },
    ]


def _add_styled_table(
    doc: Document,
    title_text: str,
    headers: list[str],
    rows_data: list[list[Any]],
    footnote: str | None = None,
) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.keep_with_next = True
    run = p.add_run(title_text)
    run.bold = True
    run.font.size = Pt(10.5)
    run.font.color.rgb = RGBColor(0x1F, 0x4E, 0x78)

    table = doc.add_table(rows=1 + max(len(rows_data), 1), cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"

    hdr_cells = table.rows[0].cells
    for j, h in enumerate(headers):
        hdr_cells[j].text = str(h)
        shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="1F4E78"/>')
        hdr_cells[j]._tc.get_or_add_tcPr().append(shading)
        for p_cell in hdr_cells[j].paragraphs:
            for r_cell in p_cell.runs:
                r_cell.bold = True
                r_cell.font.size = Pt(8.8)
                r_cell.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)

    if not rows_data:
        rows_data = [["No rows available"] + [""] * (len(headers) - 1)]

    for i, rdata in enumerate(rows_data, 1):
        cells = table.rows[i].cells
        bg = "F4F7FA" if i % 2 == 0 else "FFFFFF"
        for j, val in enumerate(rdata):
            cells[j].text = str(val)
            shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{bg}"/>')
            cells[j]._tc.get_or_add_tcPr().append(shading)
            for p_cell in cells[j].paragraphs:
                for r_cell in p_cell.runs:
                    r_cell.font.size = Pt(8.5)

    if footnote:
        fn = doc.add_paragraph(footnote)
        fn.paragraph_format.space_before = Pt(3)
        fn.paragraph_format.space_after = Pt(6)
        for r in fn.runs:
            r.italic = True
            r.font.size = Pt(8.3)
            r.font.color.rgb = RGBColor(0x55, 0x55, 0x55)


def main(argv: list[str] | None = None, *, project_root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build supervisor-ready master pack (.xlsx, .docx, CSVs).")
    parser.add_argument("--project-root", type=Path, default=None, help="Optional project root override.")
    args = parser.parse_args(argv)
    paths = resolve_paths(project_root or args.project_root)

    pdir = paths["processed_dir"]
    tdir = paths["tables_dir"]
    rdir = paths["reports_dir"]
    out = paths["supervisor_dir"]
    out.mkdir(parents=True, exist_ok=True)
    tdir.mkdir(parents=True, exist_ok=True)
    rdir.mkdir(parents=True, exist_ok=True)

    # Load authoritative evidence matrix & summaries
    ev_path = tdir / "evidence_matrix.json"
    if not ev_path.is_file():
        raise FileNotFoundError(f"evidence_matrix.json missing at {ev_path}; run analysis first.")
    ev = read_json(ev_path)

    app_by_slug: dict[str, dict[str, str]] = {}
    app_by_ref: dict[str, dict[str, str]] = {}
    app_year_by_slug: dict[str, int | None] = {}
    app_year_by_ref: dict[str, int | None] = {}
    for r in read_csv_records(pdir / "cprd_approved_studies.csv"):
        app_by_slug[r["study_slug"]] = r
        app_by_ref[r["study_reference_id"]] = r
        app_year_by_slug[r["study_slug"]] = _parse_int(r.get("approval_year"))
        app_year_by_ref[r["study_reference_id"]] = _parse_int(r.get("approval_year"))

    bib_by_id: dict[str, dict[str, str]] = {}
    for r in read_csv_records(pdir / "cprd_bibliography.csv"):
        bib_by_id[str(r["bibcite_id"]).strip()] = r

    enr_by_id: dict[str, dict[str, str]] = {}
    for r in _read_opt_csv(pdir / "bibliography_enriched.csv"):
        enr_by_id[str(r["bibcite_id"]).strip()] = r

    unified_by_pair: dict[str, dict[str, str]] = {}
    lp_path = pdir / "linkage_pairs_unified.csv"
    if not lp_path.is_file():
        lp_path = pdir / "linkage_pairs.csv"
    for r in _read_opt_csv(lp_path):
        unified_by_pair[str(r.get("pair_id", "")).strip()] = r

    ext_by_id: dict[str, dict[str, str]] = {}
    for r in _read_opt_csv(pdir / "external_search_hits.csv"):
        ep = str(r.get("external_pub_id", "")).strip()
        if ep:
            ext_by_id[ep] = r

    rec_rows = read_csv_records(pdir / "adherence_reconciled.csv")
    has_primary_col = any(str(r.get("include_in_primary_adherence", "")).strip() for r in rec_rows)

    # Count multiplicity group sizes across primary pairs
    proto_group_counts: dict[tuple[str, str], int] = {}
    for r in rec_rows:
        pid = str(r.get("pair_id", "")).strip()
        up = unified_by_pair.get(pid, {})
        stype = str(r.get("study_type", "")).strip().lower()
        is_proto = (not stype) or ("protocol" in stype)
        if has_primary_col:
            inc = _parse_bool(r.get("include_in_primary_adherence")) and is_proto
        elif up and str(up.get("include_in_primary_adherence", "")).strip():
            inc = _parse_bool(up.get("include_in_primary_adherence")) and is_proto
        else:
            inc = is_proto
        if inc:
            k = (str(r.get("study_slug", "")).strip(), str(r.get("study_reference_id", "")).strip())
            proto_group_counts[k] = proto_group_counts.get(k, 0) + 1

    master_rows: list[dict[str, Any]] = []
    for r in rec_rows:
        pid = str(r.get("pair_id", "")).strip()
        up = unified_by_pair.get(pid, {})
        app = app_by_slug.get(r.get("study_slug", "")) or app_by_ref.get(r.get("study_reference_id", "")) or {}
        bid = str(r.get("bibcite_id", "")).strip()
        ext_pid = str(r.get("external_pub_id", "") or up.get("external_pub_id", "")).strip()
        bib = bib_by_id.get(bid) or {}
        enr = enr_by_id.get(bid) or {}
        eh = ext_by_id.get(ext_pid) or {}

        overall = (r.get("adjudicated_overall") or "").strip() or (r.get("overall_adherence") or "").strip()
        d_scores: dict[str, str] = {}
        disc_list: list[str] = []
        for dk, ac, pc in DOMAIN_COLS:
            val = (r.get(ac) or "").strip() or (r.get(pc) or "").strip()
            d_scores[dk] = val
            if val == "discrepant":
                disc_list.append(dk)
        n_disc = len(disc_list)

        stype = str(r.get("study_type", "")).strip().lower()
        is_proto = (not stype) or ("protocol" in stype)
        if has_primary_col:
            inc_primary = _parse_bool(r.get("include_in_primary_adherence")) and is_proto
        elif up and str(up.get("include_in_primary_adherence", "")).strip():
            inc_primary = _parse_bool(up.get("include_in_primary_adherence")) and is_proto
        else:
            inc_primary = is_proto

        is_res_raw = str(r.get("is_results_publication", "") or up.get("is_results_publication", "")).strip()
        is_res = _parse_bool(is_res_raw) if is_res_raw else True

        ctype = str(r.get("publication_content_type", "") or up.get("publication_content_type", "") or "original_research").strip()
        link_origin = str(r.get("link_origin", "") or up.get("link_origin", "") or "internal_existing").strip()

        m_size_raw = _parse_int(r.get("multiplicity_group_size"))
        m_size = m_size_raw if m_size_raw is not None else proto_group_counts.get(
            (str(r.get("study_slug", "")).strip(), str(r.get("study_reference_id", "")).strip()),
            1 if inc_primary else 0,
        )

        try:
            insts = json.loads(app.get("institutions_json") or "[]")
            inst_str = "; ".join(insts)
        except Exception:
            inst_str = ""

        adj_note = (r.get("adjudication_notes") or "").strip()
        pri_note = (r.get("primary_rationale") or "").strip()
        if adj_note and not adj_note.lower().startswith("not_sampled") and not adj_note.lower().startswith("consensus"):
            rationale = f"[Adjudicated] {adj_note} | [Primary] {pri_note}"
        else:
            rationale = pri_note

        doi = (bib.get("doi") or up.get("doi") or eh.get("doi") or "").strip()
        pmid = (bib.get("pmid") or up.get("pmid") or eh.get("pmid") or "").strip()
        pmcid = (enr.get("enriched_pmcid") or up.get("pmcid") or eh.get("pmcid") or "").strip()
        pub_title = (bib.get("title") or up.get("pub_title") or eh.get("title") or "").strip()
        pub_year = (bib.get("publication_year") or up.get("pub_year") or eh.get("pub_year") or "").strip()
        journal = (bib.get("journal") or up.get("journal") or eh.get("journal") or "").strip()
        pub_url = (bib.get("detail_url") or "").strip()
        if not pub_url:
            if pmcid:
                pub_url = f"https://europepmc.org/article/PMC/{pmcid}"
            elif doi:
                pub_url = f"https://doi.org/{doi}"
            elif pmid:
                pub_url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"

        drift_cls = str(r.get("drift_classification", "")).strip()
        if not drift_cls:
            if overall == "aligned":
                drift_cls = "aligned_complete"
            elif overall == "unverifiable":
                drift_cls = "unverifiable_insufficient_text"
            elif overall == "discrepant":
                drift_cls = "true_protocol_drift"
            else:
                drift_cls = "preparatory_or_substudy"
        drift_rat = str(r.get("drift_rationale", "")).strip()

        master_rows.append(
            {
                "pair_id": pid,
                "protocol_id": r.get("study_reference_id", ""),
                "approval_year": app.get("approval_year", ""),
                "protocol_title": (app.get("title") or "").strip(),
                "chief_investigator": (app.get("chief_investigator") or "").strip(),
                "institutions": inst_str,
                "protocol_url": (app.get("detail_url") or "").strip(),
                "link_origin": link_origin,
                "bibcite_id": bid,
                "external_pub_id": ext_pid,
                "publication_content_type": ctype,
                "is_results_publication": "Yes" if is_res else "No",
                "include_in_primary_adherence": "Yes" if inc_primary else "No",
                "multiplicity_group_size": m_size,
                "publication_year": pub_year,
                "publication_title": pub_title,
                "journal": journal,
                "doi": doi,
                "pmid": pmid,
                "pmcid": pmcid,
                "publication_url": pub_url,
                "match_tier": r.get("match_tier", ""),
                "evidence_depth": r.get("evidence_depth", ""),
                "overall_adherence": overall,
                "drift_classification": drift_cls,
                "drift_rationale": drift_rat,
                "n_discrepant_domains": n_disc,
                "discrepant_domains": ", ".join(disc_list),
                "D1_data_linkages": d_scores["D1"],
                "D2_design_population": d_scores["D2"],
                "D3_exposure": d_scores["D3"],
                "D4_comparator": d_scores["D4"],
                "D5_outcomes": d_scores["D5"],
                "D6_methods": d_scores["D6"],
                "rationale": rationale,
            }
        )

    order_map = {"discrepant": 0, "partially_aligned": 1, "aligned": 2, "unverifiable": 3}
    master_rows.sort(
        key=lambda x: (
            0 if x["include_in_primary_adherence"] == "Yes" else 1,
            order_map.get(x["overall_adherence"], 9),
            -x["n_discrepant_domains"],
            x["protocol_id"],
        )
    )

    primary_rows = [r for r in master_rows if r["include_in_primary_adherence"] == "Yes"]

    # Write flat master CSV (UTF-8 with BOM for Excel) restricted to primary empirical-results cohort
    master_csv_path = out / "master_linked_pairs.csv"
    if primary_rows:
        with master_csv_path.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(primary_rows[0].keys()))
            w.writeheader()
            w.writerows(primary_rows)
    disc_review_rows: list[dict[str, Any]] = []
    for row in primary_rows:
        if row["overall_adherence"] == "discrepant":
            d = dict(row)
            d["supervisor_classification"] = ""
            d["supervisor_notes"] = ""
            disc_review_rows.append(d)

    # Update discrepant_studies_list.csv & reports/discrepant_studies_list.md dynamically
    disc_list_fields = [
        "pair_id", "study_reference_id", "approval_year", "protocol_title", "protocol_url",
        "link_origin", "bibcite_id", "external_pub_id", "publication_content_type",
        "publication_year", "publication_title", "journal", "doi", "pmid", "pmcid",
        "publication_url", "match_tier", "evidence_depth", "drift_classification", "drift_rationale",
        "n_discrepant_domains", "discrepant_domains",
        "d1_data_linkages", "d2_design_population", "d3_exposure", "d4_comparator", "d5_outcomes", "d6_methods",
        "rationale",
    ]
    disc_list_rows = []
    for row in disc_review_rows:
        disc_list_rows.append(
            {
                "pair_id": row["pair_id"],
                "study_reference_id": row["protocol_id"],
                "approval_year": row["approval_year"],
                "protocol_title": row["protocol_title"],
                "protocol_url": row["protocol_url"],
                "link_origin": row["link_origin"],
                "bibcite_id": row["bibcite_id"],
                "external_pub_id": row["external_pub_id"],
                "publication_content_type": row["publication_content_type"],
                "publication_year": row["publication_year"],
                "publication_title": row["publication_title"],
                "journal": row["journal"],
                "doi": row["doi"],
                "pmid": row["pmid"],
                "pmcid": row["pmcid"],
                "publication_url": row["publication_url"],
                "match_tier": row["match_tier"],
                "evidence_depth": row["evidence_depth"],
                "drift_classification": row["drift_classification"],
                "drift_rationale": row["drift_rationale"],
                "n_discrepant_domains": row["n_discrepant_domains"],
                "discrepant_domains": row["discrepant_domains"],
                "d1_data_linkages": row["D1_data_linkages"],
                "d2_design_population": row["D2_design_population"],
                "d3_exposure": row["D3_exposure"],
                "d4_comparator": row["D4_comparator"],
                "d5_outcomes": row["D5_outcomes"],
                "d6_methods": row["D6_methods"],
                "rationale": row["rationale"],
            }
        )
    write_csv_records(tdir / "discrepant_studies_list.csv", disc_list_rows, disc_list_fields)

    unique_disc_pubs = len({(r["bibcite_id"] or r["external_pub_id"] or r["publication_title"]) for r in disc_list_rows})
    unique_disc_protos = len({r["study_reference_id"] for r in disc_list_rows})
    md_lines = [
        f"# CPRD Discrepant Protocol-Publication Pairs (n = {len(disc_list_rows)})",
        "",
        (
            f"This table lists all {len(disc_list_rows):,} primary empirical-results protocol-publication pairs "
            f"({unique_disc_pubs:,} unique publications, {unique_disc_protos:,} unique approved protocols) rated as "
            f"discrepant in the reconciled six-domain adherence assessment, ordered by number of discrepant domains "
            f"and protocol identifier. Uncorroborated Tier 1B zero-padding collisions and non-results items are excluded."
        ),
        "",
        "| # | Protocol ID (Year) | Approved Protocol Title | Publication (Year, Journal) | Origin | Drift Class | Discrepant Domains | Evidence | Rationale |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for idx, r in enumerate(disc_list_rows, 1):
        p_link = f"[{r['study_reference_id']}]({r['protocol_url']})" if r["protocol_url"] else r["study_reference_id"]
        pub_disp = f"[{r['publication_title']}]({r['publication_url']})" if r["publication_url"] else r["publication_title"]
        rat_clean = str(r["rationale"]).replace("|", "\\|").replace("\n", " ")
        pt_clean = str(r["protocol_title"]).replace("|", "\\|").replace("\n", " ")
        pub_clean = f"{pub_disp} ({r['publication_year']}, {r['journal']})".replace("|", "\\|").replace("\n", " ")
        md_lines.append(
            f"| {idx} | {p_link} ({r['approval_year']}) | {pt_clean} | {pub_clean} | {r['link_origin']} | {r['drift_classification']} | {r['discrepant_domains']} | {r['evidence_depth']} | {rat_clean} |"
        )
    (rdir / "discrepant_studies_list.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    # Build protocol_union_adherence.csv
    proto_adh_csv = _read_opt_csv(pdir / "protocol_adherence_summary.csv")
    if not proto_adh_csv:
        prim_for_synth = [
            {
                **r,
                "study_slug": (app_by_ref.get(r["protocol_id"]) or {}).get("study_slug", ""),
                "study_reference_id": r["protocol_id"],
                "d1_data_linkages": r["D1_data_linkages"],
                "d2_design_population": r["D2_design_population"],
                "d3_exposure": r["D3_exposure"],
                "d4_comparator": r["D4_comparator"],
                "d5_outcomes": r["D5_outcomes"],
                "d6_methods": r["D6_methods"],
            }
            for r in primary_rows
        ]
        proto_adh_csv = _synthesise_protocol_adherence_summary(prim_for_synth, app_year_by_slug, app_year_by_ref)

    union_rows: list[dict[str, Any]] = []
    for pr in proto_adh_csv:
        app = app_by_slug.get(pr.get("study_slug", "")) or app_by_ref.get(pr.get("study_reference_id", "")) or {}
        try:
            insts = "; ".join(json.loads(app.get("institutions_json") or "[]"))
        except Exception:
            insts = ""
        union_rows.append(
            {
                "study_reference_id": pr.get("study_reference_id", ""),
                "study_slug": pr.get("study_slug", ""),
                "approval_year": pr.get("approval_year", ""),
                "temporal_stratum": pr.get("temporal_stratum", ""),
                "protocol_title": (app.get("title") or "").strip(),
                "chief_investigator": (app.get("chief_investigator") or "").strip(),
                "institutions": insts,
                "protocol_url": (app.get("detail_url") or "").strip(),
                "n_linked_original_research": pr.get("n_linked_original_research", ""),
                "link_origins_json": pr.get("link_origins_json", ""),
                "linked_pub_ids_json": pr.get("linked_pub_ids_json", ""),
                "union_d1": pr.get("union_d1", ""),
                "union_d2": pr.get("union_d2", ""),
                "union_d3": pr.get("union_d3", ""),
                "union_d4": pr.get("union_d4", ""),
                "union_d5": pr.get("union_d5", ""),
                "union_d6": pr.get("union_d6", ""),
                "union_n_evaluable_domains": pr.get("union_n_evaluable_domains", ""),
                "union_overall_adherence": pr.get("union_overall_adherence", ""),
                "worst_overall_adherence": pr.get("worst_overall_adherence", ""),
                "has_preparatory_substudy": pr.get("has_preparatory_substudy", ""),
                "has_true_protocol_drift": pr.get("has_true_protocol_drift", ""),
                "protocol_drift_status": pr.get("protocol_drift_status", ""),
                "multiplicity_notes": pr.get("multiplicity_notes", ""),
            }
        )
    union_csv_path = out / "protocol_union_adherence.csv"
    if union_rows:
        with union_csv_path.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(union_rows[0].keys()))
            w.writeheader()
            w.writerows(union_rows)

    # Load supporting R3/R4/R5 tables
    cohort_flow_rows = _read_opt_csv(tdir / "cohort_flow_reconciliation.csv")
    denom_sens_rows = _read_opt_csv(tdir / "denominator_sensitivity.csv")
    mult_sens_rows = _read_opt_csv(tdir / "multiplicity_sensitivity.csv")
    ext_disc_rows = _read_opt_csv(tdir / "external_discovery_summary.csv")
    inst_rows = _read_opt_csv(tdir / "discrepancy_by_institution.csv")
    topic_rows = _read_opt_csv(tdir / "discrepancy_by_research_topic.csv")
    group_rows = _read_opt_csv(tdir / "discrepancy_by_research_group.csv")
    ci_rows = _read_opt_csv(tdir / "discrepancy_by_chief_investigator.csv")

    # Build dynamic Executive Summary from evidence_matrix.json
    ext_bib = ev["extraction"]["bibliography"]
    ext_app = ev["extraction"]["approved_studies"]
    enr = ev["enrichment"]
    lnk = ev["linkage"]
    lag_p = ev["lag"]["protocol_min_lag_protocol_only"]
    audit = ev["audit"]
    ext_audit = ev.get("external_verification_audit", {})
    adh = ev["adherence"]
    p_prim = adh["protocol_primary"]
    agr = ev["agreement"]
    mult = ev.get("multiplicity", {})
    t1b = ev.get("tier1b_audit", {})
    ext_srch = ev.get("external_search", {})

    bib_span = f"{ext_bib.get('min_year')} to {ext_bib.get('max_year')}"
    app_span = f"{ext_app.get('min_year')} to {ext_app.get('max_year')}"
    lag_txt = (
        f"Median lag {lag_p['median']:.1f} yrs (IQR {lag_p['q25']:.1f} to {lag_p['q75']:.1f})"
        if lag_p.get("n")
        else "Lag not available"
    )
    orig_bd = lnk.get("link_origin_breakdown", {})
    rec_int_n = orig_bd.get("internal_recovered", {}).get("primary_pairs", 0)
    ext_res_n = sum(
        orig_bd.get(o, {}).get("primary_pairs", 0)
        for o in ("external_epmc", "external_openalex", "external_epmc_openalex")
    )

    exec_rows: list[list[Any]] = [
        ["CPRD Protocol-to-Publication Adherence: Executive Master Summary", "", "", "", ""],
        ["", "", "", "", ""],
        ["Section 1. Portal Extraction, Enrichment, and External Search", "Denominator", "Extracted / Resolved", "Rate (%)", "Notes"],
        ["CPRD Bibliography (published studies)", ext_bib["declared_header_total"], ext_bib["scraped_count"], f"{ext_bib['coverage_pct']:.1f}%", bib_span],
        ["CPRD Approved Studies (all)", ext_app["declared_header_total"], ext_app["scraped_count"], f"{ext_app['coverage_pct']:.1f}%", app_span],
        ["  Approved Protocols", ext_app["scraped_count"], ext_app["protocol_count"], f"{ext_app['protocol_pct']:.1f}%", app_span],
        ["  Approved Feasibility Studies", ext_app["scraped_count"], ext_app["feasibility_count"], f"{ext_app['feasibility_pct']:.1f}%", app_span],
        ["Bibliography with Enriched Abstract", enr["total_records"], enr["with_abstract"], f"{enr['with_abstract_pct']:.1f}%", "PubMed, Europe PMC, CrossRef"],
        ["Bibliography with Open-Access Full Text", enr["total_records"], enr["with_oa_fulltext"], f"{enr['with_oa_fulltext_pct']:.1f}%", "XML full text parsed"],
        ["Tier 1B Cross-Format Collisions Removed (R1)", t1b.get("total_evaluated", 0), t1b.get("removed_cross_format_collision", 0), "-", "Uncorroborated ISAC/RDG collisions removed"],
        ["Scaled External Search Target Protocols (R2)", ext_srch.get("target_unmatched_protocols", 0), ext_srch.get("both_apis_ok", 0), "-", "Europe PMC + OpenAlex dual-source search"],
        ["", "", "", "", ""],
        ["Section 2. Bidirectional Linkage Coverage (Primary Results Cohort)", "Total Records", "Linked Records", "Linkage Rate (%)", "Notes"],
        ["Approved Protocols (all years, primary results)", lnk["protocols_overall"]["total"], lnk["protocols_overall"]["linked"], f"{lnk['protocols_overall']['linkage_rate_pct']:.1f}%", lag_txt],
        ["Approved Protocols (2015 to 2021 mature window)", lnk["protocol_strata"]["2015_2021"]["total"], lnk["protocol_strata"]["2015_2021"]["linked"], f"{lnk['protocol_strata']['2015_2021']['linkage_rate_pct']:.1f}%", "Primary mature cohort"],
        ["Approved Protocols (2022 to 2024)", lnk["protocol_strata"]["2022_2024"]["total"], lnk["protocol_strata"]["2022_2024"]["linked"], f"{lnk['protocol_strata']['2022_2024']['linkage_rate_pct']:.1f}%", "Subject to publication lag"],
        ["Approved Protocols (2025 to 2026)", lnk["protocol_strata"]["2025_2026"]["total"], lnk["protocol_strata"]["2025_2026"]["linked"], f"{lnk['protocol_strata']['2025_2026']['linkage_rate_pct']:.1f}%", "Too recent to publish"],
        ["CPRD Bibliography (all years)", lnk["bibliography_overall"]["total"], lnk["bibliography_overall"]["linked"], f"{lnk['bibliography_overall']['linkage_rate_pct']:.1f}%", "Archive starts July 2015"],
        ["CPRD Bibliography (2015 to 2024 window)", lnk["bibliography_strata"]["2015_2024"]["total"], lnk["bibliography_strata"]["2015_2024"]["linked"], f"{lnk['bibliography_strata']['2015_2024']['linkage_rate_pct']:.1f}%", "Primary linkage window"],
        ["Primary Results Pairs Breakdown", adh["protocol_pairs_count"], f"Recovered int: {rec_int_n}", f"External: {ext_res_n}", f"Excluded non-results/feas: {lnk.get('excluded_non_results_pairs_total', 0)}"],
        ["", "", "", "", ""],
        ["Section 3. Primary Protocol Adherence (Pair-Level vs Protocol Union)", f"Pair-Level (n = {p_prim['total']})", "Pair-Level (%)", f"Protocol Union (n = {mult.get('unique_protocols_n', 0)})", "Protocol Union (%)"],
    ]
    uo = mult.get("union_overall", {})
    for cls, lbl in (
        ("aligned", "Aligned (matches across all evaluable domains)"),
        ("partially_aligned", "Partially aligned (narrowed scope / minor omissions)"),
        ("discrepant", "Discrepant (clear change in >= 1 core domain)"),
        ("unverifiable", "Unverifiable (insufficient text detail)"),
    ):
        u_blk = uo.get(cls, {})
        exec_rows.append(
            [
                lbl,
                p_prim["overall_counts"][cls],
                f"{p_prim['overall_pct_all'][cls]:.1f}%",
                u_blk.get("count", 0),
                f"{u_blk.get('pct', 0.0):.1f}%",
            ]
        )

    pds = mult.get("protocol_drift_status", {})
    pdc = mult.get("pair_drift_classification", {})
    exec_rows.append(
        [
            "True Protocol Drift (drift-adjusted)",
            pdc.get("true_protocol_drift", {}).get("count", 0),
            f"{pdc.get('true_protocol_drift', {}).get('pct', 0.0):.1f}%",
            pds.get("true_protocol_drift", {}).get("count", 0),
            f"{pds.get('true_protocol_drift', {}).get('pct', 0.0):.1f}%",
        ]
    )
    if agr.get("available"):
        ov = agr.get("overall", {})
        exec_rows.append(
            [
                f"Blinded Inter-Rater Agreement (n = {agr.get('sample_n', 0)})",
                f"Exact: {ov.get('agreement_pct', 0.0):.1f}%",
                f"Unweighted kappa: {ov.get('cohens_kappa', 0.0):.3f}",
                f"Weighted kappa: {ov.get('weighted_kappa', 0.0):.3f}",
                "0 unresolved",
            ]
        )
    if audit.get("available"):
        exec_rows.append(
            [
                f"Baseline Pre-R1 Linkage Audit (n = {audit.get('sample_total', 0)})",
                f"IPW Precision: {audit.get('ipw_precision', {}).get('pct', 0.0):.1f}%",
                f"IPW Recall: {audit.get('ipw_recall', {}).get('pct', 0.0):.1f}%",
                f"Ext Audit (n = {ext_audit.get('sample_n', 0)})",
                f"Ext Precision: {ext_audit.get('precision_pct', 0.0):.1f}%" if ext_audit.get("available") else "Pending",
            ]
        )
    exec_rows.extend(
        [
            ["", "", "", "", ""],
            [f"Section 4. Domain-Level Adherence (Primary Pairs, n = {p_prim['total']})", "Aligned", "Partially Aligned", "Discrepant", "Unverifiable"],
        ]
    )
    for col, lbl in (
        ("d1_data_linkages", "D1. Data Source and Linkages"),
        ("d2_design_population", "D2. Study Design and Population"),
        ("d3_exposure", "D3. Exposure or Intervention"),
        ("d4_comparator", "D4. Comparator or Control"),
        ("d5_outcomes", "D5. Outcomes"),
        ("d6_methods", "D6. Analytical and Statistical Methods"),
    ):
        d = p_prim["domains"][col]
        exec_rows.append(
            [
                lbl,
                f"{d['counts']['aligned']} ({d['pct_all']['aligned']:.1f}%)",
                f"{d['counts']['partially_aligned']} ({d['pct_all']['partially_aligned']:.1f}%)",
                f"{d['counts']['discrepant']} ({d['pct_all']['discrepant']:.1f}%)",
                f"{d['counts']['unverifiable']} ({d['pct_all']['unverifiable']:.1f}%)",
            ]
        )

    # Data dictionary
    data_dict_rows = _build_data_dictionary(
        n_master=len(primary_rows),
        n_primary=len(primary_rows),
        n_disc=len(disc_review_rows),
        n_union=len(union_rows),
    )
    dict_csv_path = out / "master_linked_pairs_data_dictionary.csv"
    with dict_csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(data_dict_rows[0].keys()))
        w.writeheader()
        w.writerows(data_dict_rows)

    dict_md_path = out / "master_linked_pairs_data_dictionary.md"
    with dict_md_path.open("w", encoding="utf-8") as f:
        f.write("# Data Dictionary: `master_linked_pairs`, `Discrepant_Review`, and `Protocol_Union_Adherence`\n\n")
        f.write("| Column Name | Scope | Type | Source | Allowed Values / Format | Description |\n")
        f.write("| --- | --- | --- | --- | --- | --- |\n")
        for d in data_dict_rows:
            f.write(
                f"| `{d['column_name']}` | {d['sheet_scope']} | {d['data_type']} | {d['source']} | "
                f"{d['allowed_values_or_format']} | {d['description']} |\n"
            )

    sheets: list[tuple[str, list[list[Any]], int, bool, list[int]]] = [
        ("Executive_Summary", exec_rows, 0, False, [52, 24, 24, 24, 28]),
        ("Data_Dictionary", _dicts_to_rows(data_dict_rows), 1, True, [28, 38, 18, 26, 40, 68]),
        ("Cohort_Flow", _dicts_to_rows(cohort_flow_rows), 1, True, [12, 24, 38, 12, 12, 12, 12, 60]),
        ("Denominator_Sensitivity", _dicts_to_rows(denom_sens_rows), 1, True, [28, 52, 14, 14, 14, 14, 14] + [12] * 21),
        ("Multiplicity_Sensitivity", _dicts_to_rows(mult_sens_rows), 1, True, [24, 14, 10] + [12] * 18 + [46]),
        ("External_Discovery", _dicts_to_rows(ext_disc_rows), 1, True, [26, 36, 12, 12, 12, 54]),
        ("Protocol_Union_Adherence", _dicts_to_rows(union_rows), 1, True, [14, 34, 12, 14, 42, 22, 32, 30, 12, 24, 24] + [14] * 13),
        ("Master_Linked_Pairs", _dicts_to_rows(primary_rows), 1, True, [32, 13, 12, 42, 24, 34, 30, 18, 11, 16, 22, 12, 12, 12, 10, 42, 24, 22, 12, 14, 30, 10, 14, 16, 22, 40, 12, 22] + [14] * 6 + [55]),
        ("Discrepant_Review", _dicts_to_rows(disc_review_rows), 1, True, [32, 13, 12, 42, 24, 34, 30, 18, 11, 16, 22, 12, 12, 12, 10, 42, 24, 22, 12, 14, 30, 10, 14, 16, 22, 40, 12, 22] + [14] * 6 + [55, 24, 34]),
        ("By_Institution", _dicts_to_rows(inst_rows), 1, True, [28, 8, 10, 16, 12, 12, 10, 10, 10, 12, 12]),
        ("By_Research_Topic", _dicts_to_rows(topic_rows), 1, True, [32, 8, 10, 16, 12, 12, 10, 10, 10, 12, 12] + [11] * 6),
        ("By_Research_Group", _dicts_to_rows(group_rows), 1, True, [38, 8, 10, 16, 12, 12, 10, 10, 10, 12, 12]),
        ("By_Chief_Investigator", _dicts_to_rows(ci_rows), 1, True, [28, 18, 8, 10, 16, 12, 12, 10, 10, 10, 12, 12]),
    ]

    xlsx_path = out / "CPRD_Protocol_Adherence_Master_Tables.xlsx"
    _write_xlsx(xlsx_path, sheets)

    # Word (.docx) Supervisor Summary Tables document
    doc = Document()
    section = doc.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = section.page_height, section.page_width
    section.top_margin = Inches(0.60)
    section.bottom_margin = Inches(0.60)
    section.left_margin = Inches(0.60)
    section.right_margin = Inches(0.60)

    style_normal = doc.styles["Normal"]
    style_normal.font.name = "Calibri"
    style_normal.font.size = Pt(10)

    doc.add_heading("CPRD Protocol-to-Publication Adherence: Supervisor Summary Tables", level=0)
    doc.add_paragraph(
        f"This summary pack accompanies CPRD_Protocol_Adherence_Master_Tables.xlsx, covering "
        f"{len(primary_rows):,} primary empirical-results protocol-publication pairs across "
        f"{len(union_rows):,} unique approved protocols and {len(disc_review_rows):,} primary discrepant pairs "
        f"ready for supervisor review. Uncorroborated Tier 1B zero-padding collisions "
        f"({t1b.get('removed_cross_format_collision', 0):,} removed) and non-results items "
        f"({lnk.get('excluded_non_results_pairs_total', 0):,} excluded from primary adherence) are explicitly reconciled."
    )

    _add_styled_table(
        doc,
        "Table 1. CPRD Portal Extraction, Enrichment, External Discovery, and Linkage Summary",
        ["Dataset / Cohort", "Denominator", "Extracted / Linked", "Rate (%)", "Key Context"],
        [
            ["CPRD Bibliography (published studies)", f"{ext_bib['declared_header_total']:,}", f"{ext_bib['scraped_count']:,}", f"{ext_bib['coverage_pct']:.1f}%", f"{bib_span}; {ext_bib['detail_failed']:,} failed detail pages"],
            ["CPRD Approved Studies (all)", f"{ext_app['declared_header_total']:,}", f"{ext_app['scraped_count']:,}", f"{ext_app['coverage_pct']:.1f}%", f"{app_span} ({ext_app['protocol_count']:,} protocols; {ext_app['feasibility_count']:,} feasibility)"],
            ["Bibliography with Enriched Abstract", f"{enr['total_records']:,}", f"{enr['with_abstract']:,}", f"{enr['with_abstract_pct']:.1f}%", "PubMed, Europe PMC, CrossRef"],
            ["Bibliography with Open-Access Full Text", f"{enr['total_records']:,}", f"{enr['with_oa_fulltext']:,}", f"{enr['with_oa_fulltext_pct']:.1f}%", "XML full text parsed for Methods and Ethics"],
            ["Linked Approved Protocols (all years, primary results)", f"{lnk['protocols_overall']['total']:,}", f"{lnk['protocols_overall']['linked']:,}", f"{lnk['protocols_overall']['linkage_rate_pct']:.1f}%", lag_txt],
            ["Linked Approved Protocols (2015 to 2021)", f"{lnk['protocol_strata']['2015_2021']['total']:,}", f"{lnk['protocol_strata']['2015_2021']['linked']:,}", f"{lnk['protocol_strata']['2015_2021']['linkage_rate_pct']:.1f}%", "Primary mature cohort"],
            ["Linked Bibliography Papers (all years)", f"{lnk['bibliography_overall']['total']:,}", f"{lnk['bibliography_overall']['linked']:,}", f"{lnk['bibliography_overall']['linkage_rate_pct']:.1f}%", f"{lnk['bibliography_strata']['2015_2024']['linkage_rate_pct']:.1f}% within 2015 to 2024 window"],
            ["Baseline Pre-R1 Linkage Audit", f"{audit.get('sample_total', 0):,}", f"IPW Precision {audit.get('ipw_precision', {}).get('pct', 0.0):.1f}%", f"IPW Recall {audit.get('ipw_recall', {}).get('pct', 0.0):.1f}%", "Baseline internal linkage audit"],
        ]
        + (
            [
                [
                    "Scaled External Verification Audit",
                    f"{ext_audit.get('sample_n', 0):,}",
                    f"{ext_audit.get('confirmed_valid_n', 0):,}",
                    f"{ext_audit.get('precision_pct', 0.0):.1f}%",
                    f"95% CI {ext_audit.get('ci_low_pct', 0.0):.1f}% to {ext_audit.get('ci_high_pct', 0.0):.1f}%",
                ]
            ]
            if ext_audit.get("available")
            else []
        ),
    )

    _add_styled_table(
        doc,
        "Table 2. Cohort Flow Reconciliation Across Approved Studies, Linkage Origins, and Primary Adherence",
        ["Stream", "Stage", "Count", "Delta", "Denominator", "Note"],
        [
            [r["cohort_stream"], r["stage"], f"{int(r['count']):,}", r["delta"], f"{int(r['denominator']):,}", r["reconciliation_note"]]
            for r in cohort_flow_rows
        ],
    )

    _add_styled_table(
        doc,
        "Table 3. Pair-Level vs Protocol-Level Union Adherence and Six-Domain Breakdown",
        ["Category / Rubric Domain", "Aligned", "Partially Aligned", "Discrepant", "Unverifiable"],
        [
            [
                f"Overall Adherence (Primary pairs, n = {p_prim['total']:,})",
                f"{p_prim['overall_counts']['aligned']:,} ({p_prim['overall_pct_all']['aligned']:.1f}%)",
                f"{p_prim['overall_counts']['partially_aligned']:,} ({p_prim['overall_pct_all']['partially_aligned']:.1f}%)",
                f"{p_prim['overall_counts']['discrepant']:,} ({p_prim['overall_pct_all']['discrepant']:.1f}%)",
                f"{p_prim['overall_counts']['unverifiable']:,} ({p_prim['overall_pct_all']['unverifiable']:.1f}%)",
            ],
            [
                f"Protocol-Level Union (n = {mult.get('unique_protocols_n', 0):,})",
                f"{uo.get('aligned', {}).get('count', 0):,} ({uo.get('aligned', {}).get('pct', 0.0):.1f}%)",
                f"{uo.get('partially_aligned', {}).get('count', 0):,} ({uo.get('partially_aligned', {}).get('pct', 0.0):.1f}%)",
                f"{uo.get('discrepant', {}).get('count', 0):,} ({uo.get('discrepant', {}).get('pct', 0.0):.1f}%)",
                f"{uo.get('unverifiable', {}).get('count', 0):,} ({uo.get('unverifiable', {}).get('pct', 0.0):.1f}%)",
            ],
            [
                f"Protocol Drift-Adjusted (n = {mult.get('unique_protocols_n', 0):,})",
                f"{pds.get('aligned', {}).get('count', 0):,} ({pds.get('aligned', {}).get('pct', 0.0):.1f}%)",
                f"{pds.get('partially_aligned_or_substudy', {}).get('count', 0):,} ({pds.get('partially_aligned_or_substudy', {}).get('pct', 0.0):.1f}%)",
                f"{pds.get('true_protocol_drift', {}).get('count', 0):,} ({pds.get('true_protocol_drift', {}).get('pct', 0.0):.1f}%)",
                f"{pds.get('unverifiable', {}).get('count', 0):,} ({pds.get('unverifiable', {}).get('pct', 0.0):.1f}%)",
            ],
        ]
        + [
            [
                f"{lbl} (n = {p_prim['total']:,})",
                f"{p_prim['domains'][col]['counts']['aligned']:,} ({p_prim['domains'][col]['pct_all']['aligned']:.1f}%)",
                f"{p_prim['domains'][col]['counts']['partially_aligned']:,} ({p_prim['domains'][col]['pct_all']['partially_aligned']:.1f}%)",
                f"{p_prim['domains'][col]['counts']['discrepant']:,} ({p_prim['domains'][col]['pct_all']['discrepant']:.1f}%)",
                f"{p_prim['domains'][col]['counts']['unverifiable']:,} ({p_prim['domains'][col]['pct_all']['unverifiable']:.1f}%)",
            ]
            for col, lbl in (
                ("d1_data_linkages", "D1. Data Source and Linkages"),
                ("d2_design_population", "D2. Study Design and Population"),
                ("d3_exposure", "D3. Exposure or Intervention"),
                ("d4_comparator", "D4. Comparator or Control"),
                ("d5_outcomes", "D5. Outcomes"),
                ("d6_methods", "D6. Analytical and Statistical Methods"),
            )
        ],
        footnote=(
            f"Blinded independent review (n = {agr.get('sample_n', 0):,}): "
            f"{agr.get('overall', {}).get('agreement_pct', 0.0):.1f}% exact agreement, "
            f"unweighted kappa {agr.get('overall', {}).get('cohens_kappa', 0.0):.3f}, "
            f"weighted kappa {agr.get('overall', {}).get('weighted_kappa', 0.0):.3f}."
            if agr.get("available")
            else None
        ),
    )

    _add_styled_table(
        doc,
        "Table 4. Denominator and Temporal Sensitivity Analysis (with Wilson 95% CIs)",
        ["Cohort Definition", "Linked / Total Protocols", "Linkage Rate (95% CI)", "Scored Pairs", "Aligned (%)", "Discrepant (95% CI)"],
        [
            [
                r["cohort_definition"],
                f"{int(r['protocols_linked']):,} / {int(r['protocols_denominator']):,}",
                f"{float(r['linkage_rate_pct']):.1f}% ({float(r['linkage_ci_low_pct']):.1f}% to {float(r['linkage_ci_high_pct']):.1f}%)",
                f"{int(r['scored_pairs_n']):,}",
                f"{int(r['aligned_n']):,} ({float(r['aligned_pct']):.1f}%)",
                f"{int(r['discrepant_n']):,} ({float(r['discrepant_pct']):.1f}%; {float(r['discrepant_ci_low_pct']):.1f}% to {float(r['discrepant_ci_high_pct']):.1f}%)",
            ]
            for r in denom_sens_rows
        ],
    )

    _add_styled_table(
        doc,
        "Table 5. Multiplicity Sensitivity Analysis (Pair-Level vs Protocol Union vs Drift-Adjusted)",
        ["Analytical Level", "Linked Papers", "Units (n)", "Aligned (%)", "Partially / Sub-study (%)", "Discrepant / True Drift (95% CI)"],
        [
            [
                r["analysis_level"],
                r["multiplicity_stratum"],
                f"{int(r['n_units']):,}",
                f"{int(r['aligned_n']):,} ({float(r['aligned_pct']):.1f}%)",
                f"{int(r['partially_aligned_or_substudy_n']):,} ({float(r['partially_aligned_or_substudy_pct']):.1f}%)",
                f"{int(r['discrepant_or_true_drift_n']):,} ({float(r['discrepant_or_true_drift_pct']):.1f}%; {float(r['discrepant_ci_low_pct']):.1f}% to {float(r['discrepant_ci_high_pct']):.1f}%)",
            ]
            for r in mult_sens_rows
        ],
    )

    _add_styled_table(
        doc,
        f"Table 6. Protocol Discrepancies by Institution (Primary Results Pairs, n = {len(primary_rows):,})",
        ["Institution", "Linked Pairs (n)", "Aligned", "Partially Aligned", "Discrepant", "Unverifiable", "Discrepant Rate (95% Wilson CI)"],
        [
            [
                r["label"],
                r["n"],
                r["aligned"],
                r["partially_aligned"],
                r["discrepant"],
                r["unverifiable"],
                f"{float(r['disc_pct']):.1f}% ({float(r['ci_lo']):.1f}% to {float(r['ci_hi']):.1f}%)",
            ]
            for r in inst_rows
        ],
        footnote="Multi-institution protocols contribute to each listed institution.",
    )

    _add_styled_table(
        doc,
        f"Table 7. Protocol Discrepancies by Clinical / Research Topic (Primary Results Pairs, n = {len(primary_rows):,})",
        ["Research Topic", "Pairs (n)", "Discrepant (n)", "Overall Discrepant (95% CI)", "D2 Design", "D3 Exposure", "D4 Compar.", "D5 Outcomes", "D6 Methods"],
        [
            [
                r["topic"],
                r["n"],
                r["discrepant"],
                f"{float(r['disc_pct']):.1f}% ({float(r['ci_lo']):.1f}% to {float(r['ci_hi']):.1f}%)",
                f"{float(r['D2_disc_pct']):.1f}%",
                f"{float(r['D3_disc_pct']):.1f}%",
                f"{float(r['D4_disc_pct']):.1f}%",
                f"{float(r['D5_disc_pct']):.1f}%",
                f"{float(r['D6_disc_pct']):.1f}%",
            ]
            for r in topic_rows
        ],
        footnote="Studies may map to more than one clinical or methodological topic.",
    )

    docx_path = out / "CPRD_Supervisor_Summary_Tables.docx"
    doc.save(docx_path)

    print(f"Built Excel workbook: {xlsx_path} ({xlsx_path.stat().st_size:,} bytes, {len(sheets)} sheets)")
    print(f"Built flat master CSV: {master_csv_path} ({len(primary_rows)} primary rows; total reconciled={len(master_rows)})")
    print(f"Built protocol union CSV: {union_csv_path} ({len(union_rows)} rows)")
    print(f"Built Word summary tables: {docx_path} ({docx_path.stat().st_size:,} bytes)")
    print(f"Discrepant review rows (primary): {len(disc_review_rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
