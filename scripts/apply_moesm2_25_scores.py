#!/usr/bin/env python3
"""Apply verified six-domain adherence scores to the 25 genuine MOESM2 pairs (dropping 1 false link MOESM2_025) and sync master_linked_pairs CSV + XLSX."""

import csv
import json
import shutil
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from xml.sax.saxutils import escape

BASE = Path("/Users/simple/teamwork_projects/cprd_protocol_adherence")
PROC = BASE / "data/processed"
SUP = BASE / "outputs/supervisor_pack"
TAB = BASE / "outputs/tables"

pkts = {p["pair_id"]: p for p in json.load(open(PROC / "moesm2_26_adherence_packets.json", encoding="utf-8"))}

# Verified six-domain scores for the 25 genuine MOESM2 pairs (MOESM2_025 dropped as false link: suicide vs skin cancer)
SCORES = {
    "MOESM2_001": ("aligned", "aligned", "aligned", "aligned", "aligned", "aligned", "aligned", "aligned_complete",
                   "Matches protocol 15_223 cohort + nested case-control of finasteride 1mg in men aged 18-59 with alopecia and erectile dysfunction (reported alongside a BPH cohort)."),
    "MOESM2_002": ("partially_aligned", "discrepant", "discrepant", "aligned", "discrepant", "discrepant", "discrepant", "preparatory_or_substudy",
                   "Protocol 16_057 plans descriptive epidemiology of multimorbidity (36 comorbidities); Stat Med paper is a statistical methodology study on computationally efficient mixed models for tall EHR data."),
    "MOESM2_003": ("partially_aligned", "aligned", "aligned", "aligned", "aligned", "aligned", "partially_aligned", "preparatory_or_substudy",
                   "Matches kidney transplant healthcare resource use and cost in the year before graft failure vs years 2-5 using CPRD+HES (ONS Death linkage not confirmed in text)."),
    "MOESM2_004": ("partially_aligned", "aligned", "aligned", "aligned", "aligned", "aligned", "partially_aligned", "preparatory_or_substudy",
                   "Matches liver transplant healthcare resource use and cost in the year before graft failure vs years 2-5 using CPRD+HES (ONS Death linkage not confirmed in text)."),
    "MOESM2_005": ("aligned", "discrepant", "discrepant", "discrepant", "discrepant", "discrepant", "discrepant", "preparatory_or_substudy",
                   "Protocol 18_029 studies modifiers of subsequent event risk in established CHD; JAMIA paper describes the broader CALIBER UK EHR phenotyping platform across 15M individuals."),
    "MOESM2_006": ("partially_aligned", "aligned", "aligned", "aligned", "aligned", "partially_aligned", "partially_aligned", "preparatory_or_substudy",
                   "Matches COPD lung volume reduction surgery eligibility in CPRD GOLD+HES (adds Diagnostic Imaging Dataset; IMD/OP linkages and full model spec not confirmed in abstract)."),
    "MOESM2_007": ("partially_aligned", "partially_aligned", "aligned", "aligned", "partially_aligned", "partially_aligned", "partially_aligned", "preparatory_or_substudy",
                   "Covers COPD-HF comorbidity and mortality in CPRD (2006-2016 vs planned 2005-2017; focuses on HF incidence and all-cause mortality rather than specific death-certificate causes)."),
    "MOESM2_008": ("partially_aligned", "aligned", "aligned", "aligned", "partially_aligned", "partially_aligned", "partially_aligned", "preparatory_or_substudy",
                   "Covers incidence of comorbid HF in COPD as planned in 18_074, but evaluates mortality rather than acute exacerbations of COPD (AECOPD) in this publication."),
    "MOESM2_009": ("partially_aligned", "aligned", "aligned", "aligned", "aligned", "partially_aligned", "partially_aligned", "preparatory_or_substudy",
                   "NIHR HS&DR report directly evaluates primary care quality (QOF and non-QOF) vs health-care use, costs, and outcomes for SMI; abstract omits full linkage/model confirmation."),
    "MOESM2_010": ("partially_aligned", "aligned", "aligned", "aligned", "aligned", "partially_aligned", "partially_aligned", "preparatory_or_substudy",
                   "NIHR HS&DR mixed-methods report directly estimates serious bacterial infection risk with lower primary care antibiotic prescribing alongside qualitative and decision-analytic work."),
    "MOESM2_011": ("partially_aligned", "partially_aligned", "aligned", "aligned", "partially_aligned", "partially_aligned", "partially_aligned", "preparatory_or_substudy",
                   "Protocol 19_110 is a descriptive Aurum antibiotic prescribing study incorporated into the broader NIHR HS&DR mixed-methods antibiotic safety report."),
    "MOESM2_012": ("partially_aligned", "aligned", "aligned", "aligned", "aligned", "aligned", "partially_aligned", "preparatory_or_substudy",
                   "Matches protocol 17_285 scenario-based evaluation of uncertain/conflicting CPRD GOLD Pregnancy Register episodes (adds linked HES beyond CPRD GOLD)."),
    "MOESM2_013": ("partially_aligned", "partially_aligned", "aligned", "aligned", "partially_aligned", "partially_aligned", "partially_aligned", "preparatory_or_substudy",
                   "Examines primary care recording/use of lifestyle interventions as planned in 20_000181, broadening population to hypertension and obesity while omitting clinical effectiveness outcomes."),
    "MOESM2_014": ("partially_aligned", "aligned", "aligned", "aligned", "partially_aligned", "aligned", "partially_aligned", "preparatory_or_substudy",
                   "Evaluates pre-existing painful MSK impact in ACS/stroke cohort using negative binomial and two-part cost models; focuses on healthcare utilisation and costs rather than clinical readmission endpoints."),
    "MOESM2_015": ("partially_aligned", "aligned", "aligned", "aligned", "partially_aligned", "aligned", "partially_aligned", "preparatory_or_substudy",
                   "Evaluates pre-existing painful MSK impact in cancer cohort; focuses on healthcare utilisation and costs rather than mortality, palliative care, or chemotherapy outcomes."),
    "MOESM2_016": ("partially_aligned", "aligned", "aligned", "aligned", "partially_aligned", "aligned", "partially_aligned", "preparatory_or_substudy",
                   "Evaluates pre-existing painful MSK impact in dementia cohort; focuses on healthcare utilisation and costs rather than time to first admission or 30-day readmission endpoints."),
    "MOESM2_017": ("partially_aligned", "aligned", "aligned", "aligned", "partially_aligned", "aligned", "partially_aligned", "preparatory_or_substudy",
                   "Evaluates pre-existing painful MSK impact in pneumonia cohort; focuses on healthcare utilisation and costs rather than initial admission/readmission endpoints."),
    "MOESM2_018": ("partially_aligned", "discrepant", "discrepant", "aligned", "discrepant", "discrepant", "discrepant", "preparatory_or_substudy",
                   "Protocol 20_000211 plans descriptive epidemiology of vaccine AESIs; PDS paper introduces the IncidencePrevalence R package on OMOP CDM using COVID-19 incidence for face validity."),
    "MOESM2_019": ("partially_aligned", "partially_aligned", "aligned", "aligned", "partially_aligned", "discrepant", "discrepant", "preparatory_or_substudy",
                   "Protocol 22_002279 plans COVID-19 infection/reinfection incidence & dashboard comparison; PDS paper is a software validation paper for the IncidencePrevalence R package."),
    "MOESM2_020": ("partially_aligned", "partially_aligned", "discrepant", "aligned", "discrepant", "discrepant", "discrepant", "true_protocol_drift",
                   "Protocol 18_223 (SELECT) plans lung cancer screening risk prediction model development; Thorax paper conducts a matched analysis of pulmonary fibrosis prevalence, stage, and survival in lung cancer."),
    "MOESM2_021": ("partially_aligned", "partially_aligned", "discrepant", "aligned", "discrepant", "discrepant", "discrepant", "true_protocol_drift",
                   "Protocol 20_014 (SELECT) plans external validation of lung cancer screening prediction models (AUC/calibration); Thorax paper analyses pulmonary fibrosis prevalence, stage, and survival in lung cancer."),
    "MOESM2_022": ("aligned", "partially_aligned", "aligned", "aligned", "discrepant", "discrepant", "discrepant", "preparatory_or_substudy",
                   "Protocol 23_003326 plans autoimmune disease incidence, treatment, and mortality in OMOP CPRD; PDS paper presents the 14-step DARWIN EU phenotyping SOP illustrated on pancreatic cancer and SLE."),
    "MOESM2_023": ("aligned", "partially_aligned", "aligned", "aligned", "discrepant", "discrepant", "discrepant", "preparatory_or_substudy",
                   "Protocol 23_003556 plans population-level incidence/prevalence/mortality for DARWIN EU regulatory diseases; PDS paper presents the 14-step DARWIN EU phenotyping SOP."),
    "MOESM2_024": ("partially_aligned", "aligned", "aligned", "aligned", "aligned", "aligned", "partially_aligned", "preparatory_or_substudy",
                   "Matches protocol 18_254 COPD inhaler prescription trends (2000-2016) and 2016 regimen characteristics across 187,588 users (HES/ONS linkages not confirmed in Methods excerpt)."),
    "MOESM2_026": ("partially_aligned", "aligned", "aligned", "aligned", "aligned", "partially_aligned", "partially_aligned", "preparatory_or_substudy",
                   "NIHR HS&DR report directly addresses locum GP working patterns, quality, and safety in the English NHS across 4 work packages; abstract omits granular CPRD linkage/model details."),
}

master_csv_path = SUP / "master_linked_pairs.csv"
with open(master_csv_path, newline="", encoding="utf-8-sig") as f:
    reader = csv.DictReader(f)
    fields = list(reader.fieldnames)
    rows = list(reader)

updated_rows = []
moesm2_scored_rows = []
for r in rows:
    pid = r["pair_id"]
    if pid == "MOESM2_025":
        continue  # Drop false link (suicide protocol vs skin cancer paper)
    if pid in SCORES:
        d1, d2, d3, d4, d5, d6, overall, drift_cls, rat = SCORES[pid]
        pkt = pkts[pid]
        disc_domains = [dk for dk, val in [("D1", d1), ("D2", d2), ("D3", d3), ("D4", d4), ("D5", d5), ("D6", d6)] if val == "discrepant"]
        r["pmid"] = pkt["pmid"]
        r["pmcid"] = pkt["pmcid"]
        r["evidence_depth"] = pkt["evidence_depth"]
        r["include_in_primary_adherence"] = "True"
        r["overall_adherence"] = overall
        r["drift_classification"] = drift_cls
        r["drift_rationale"] = rat
        r["n_discrepant_domains"] = str(len(disc_domains))
        r["discrepant_domains"] = ", ".join(disc_domains)
        r["D1_data_linkages"] = d1
        r["D2_design_population"] = d2
        r["D3_exposure"] = d3
        r["D4_comparator"] = d4
        r["D5_outcomes"] = d5
        r["D6_methods"] = d6
        r["rationale"] = rat
        moesm2_scored_rows.append(r)
    updated_rows.append(r)

# Recompute multiplicity_group_size across all 1,391 scored rows
proto_counts = Counter(r["protocol_id"] for r in updated_rows)
for r in updated_rows:
    r["multiplicity_group_size"] = str(proto_counts[r["protocol_id"]])

with open(master_csv_path, "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(updated_rows)

with open(TAB / "scientometric_moesm2_added_links.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(moesm2_scored_rows)

# Sync Master_Linked_Pairs tab in Excel workbook
xlsx_path = SUP / "CPRD_Protocol_Adherence_Master_Tables.xlsx"

def col_letter(idx):
    s = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        s = chr(65 + rem) + s
    return s

def sanitize_xml(val):
    if val is None: return ""
    return "".join(ch for ch in str(val) if ch in ("\t", "\n", "\r") or ord(ch) >= 32)

def csv_to_sheet_xml(csv_path):
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        srows = list(csv.reader(f))
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>',
        '<sheetData>',
    ]
    for r_idx, row in enumerate(srows, 1):
        lines.append(f'<row r="{r_idx}">')
        for c_idx, val in enumerate(row, 1):
            ref = f"{col_letter(c_idx)}{r_idx}"
            style = ' s="1"' if r_idx == 1 else ""
            if r_idx > 1 and val != "" and (val.isdigit() or (val.count(".") == 1 and val.replace(".", "", 1).isdigit())):
                lines.append(f'<c r="{ref}"{style}><v>{val}</v></c>')
            else:
                lines.append(f'<c r="{ref}" t="inlineStr"{style}><is><t>{escape(sanitize_xml(val))}</t></is></c>')
        lines.append('</row>')
    lines.append('</sheetData>')
    if srows:
        lines.append(f'<autoFilter ref="A1:{col_letter(len(srows[0]))}{len(srows)}"/>')
    lines.append('</worksheet>')
    return "\n".join(lines).encode("utf-8")

with zipfile.ZipFile(xlsx_path, "r") as zin:
    wb = ET.fromstring(zin.read("xl/workbook.xml"))
    rels = ET.fromstring(zin.read("xl/_rels/workbook.xml.rels"))
    rid_to_target = {e.attrib["Id"]: "xl/" + e.attrib["Target"].lstrip("/") for e in rels}
    target_sheet = None
    for e in wb.iter():
        if e.tag.endswith("sheet") and e.attrib["name"] == "Master_Linked_Pairs":
            rid = next(v for k, v in e.attrib.items() if k.endswith("id"))
            target_sheet = rid_to_target[rid]
    tmp = SUP / "_tmp_sync.xlsx"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            if item.filename == target_sheet:
                zout.writestr(item.filename, csv_to_sheet_xml(master_csv_path))
            else:
                zout.writestr(item, zin.read(item.filename))
shutil.move(tmp, xlsx_path)

with zipfile.ZipFile(xlsx_path, "r") as zchk:
    for n in zchk.namelist():
        if n.endswith(".xml") or n.endswith(".rels"):
            ET.fromstring(zchk.read(n))

print("MOESM2 25 scored breakdown:", Counter(r["overall_adherence"] for r in moesm2_scored_rows))
print("MOESM2 25 drift breakdown:", Counter(r["drift_classification"] for r in moesm2_scored_rows))
print("Full master_linked_pairs (n={}):".format(len(updated_rows)), Counter(r["overall_adherence"] for r in updated_rows))
print("Full master_linked_pairs drift:", Counter(r["drift_classification"] for r in updated_rows))
print("Pending rows remaining:", sum(1 for r in updated_rows if r["overall_adherence"] == "pending_adherence_review"))
print("XLSX XML integrity check PASSED.")
