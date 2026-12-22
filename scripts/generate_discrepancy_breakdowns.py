#!/usr/bin/env python3
"""Generate publication-grade discrepancy breakdown figures and tables by institution, research group, and topic."""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

os.environ.setdefault("MPLCONFIGDIR", "/tmp/mpl_cache")

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from cprd_adherence.analysis import resolve_paths
from cprd_adherence.config import read_csv_records, write_csv_records

_THEME_SCRIPT = (
    Path.home()
    / ".gemini"
    / "config"
    / "plugins"
    / "brummie-researcher-lab"
    / "skills"
    / "scientific-figure-generator"
    / "scripts"
    / "brummie_plot_theme.py"
)

# Okabe-Ito colourblind-safe palette
COL_ALIGNED = "#009E73"
COL_PARTIAL = "#E69F00"
COL_DISCREPANT = "#D55E00"
COL_UNVERIF = "#7F7F7F"
COL_BLUE = "#0072B2"
COL_SKY = "#56B4E9"
COL_PURPLE = "#CC79A7"
COL_DARK = "#222222"

DOMAIN_COLS = {
    "D1": ("adjudicated_d1", "d1_data_linkages"),
    "D2": ("adjudicated_d2", "d2_design_population"),
    "D3": ("adjudicated_d3", "d3_exposure"),
    "D4": ("adjudicated_d4", "d4_comparator"),
    "D5": ("adjudicated_d5", "d5_outcomes"),
    "D6": ("adjudicated_d6", "d6_methods"),
}

INST_RULES = [
    ("LSHTM", r"london school of hygiene|lshtm"),
    ("Imperial College London", r"imperial college"),
    ("UCL", r"university college london|\bucl\b"),
    ("University of Oxford", r"university of oxford|oxford university(?!\s+press)"),
    ("University of Manchester", r"university of manchester"),
    ("McGill / Lady Davis Inst.", r"mcgill|lady davis"),
    ("University of Nottingham", r"university of nottingham"),
    ("Keele University", r"keele"),
    ("University of Bristol", r"university of bristol|bristol university"),
    ("AstraZeneca", r"astrazeneca"),
    ("University of Exeter", r"university of exeter"),
    ("King's College London", r"king'?s college london|\bkcl\b"),
    ("University of Leicester", r"university of leicester"),
    ("Utrecht University", r"utrecht"),
    ("University of Birmingham", r"university of birmingham|birmingham university"),
    ("BCDSP (Boston)", r"boston collaborative drug|\bbcdsp\b"),
    ("University of Basel", r"university of basel|basel pharmacoepidemiology"),
    ("University of Cambridge", r"university of cambridge|cambridge university(?!\s+press)"),
    ("University of Southampton", r"university of southampton"),
    ("University of Edinburgh", r"university of edinburgh"),
    ("GSK", r"glaxosmithkline|\bgsk\b"),
    ("CPRD / MHRA", r"\bcprd\b|\bmhra\b|medicines and healthcare products"),
]

GROUP_RULES = [
    ("Nuffield Dept Primary Care (Oxford)", r"nuffield department of primary care"),
    ("Dept Non-Comm. Disease Epi (LSHTM)", r"non-communicable disease epidemiology"),
    ("Centre for Clinical Epi (McGill/LDI)", r"centre for clinical epidemiology|lady davis institute"),
    ("National Heart & Lung Inst. (Imperial)", r"national heart and lung institute"),
    ("Inst. Applied Health Research (Bham)", r"institute of applied health research"),
    ("Inst. Health Informatics (UCL)", r"institute of health informatics"),
    ("Centre Academic Primary Care (Bristol)", r"centre for academic primary care"),
    ("Division of Psychiatry (UCL)", r"division of psychiatry.*university college|university college.*division of psychiatry|division of psychiatry"),
    ("BCDSP (Boston)", r"boston collaborative drug"),
    ("Basel Pharmacoepi Unit", r"basel pharmacoepidemiology"),
    ("Centre Pharmacoepi & Drug Safety (Manc)", r"pharmacoepidemiology and drug safety"),
    ("Primary Care Centre (Keele)", r"school of medicine.*keele|primary care.*keele|versus arthritis.*keele"),
    ("Nuffield Dept Orthopaedics/NDORMS (Oxf)", r"orthopaedics, rheumatology and musculoskeletal|\bndorms\b"),
    ("Div. Primary Care / Lifespan (Nott)", r"centre for academic primary care.*nottingham|division of primary care.*nottingham|lifespan and population health.*nottingham"),
    ("AstraZeneca BioPharma / R&D", r"astrazeneca"),
]

PHARMA_PAT = re.compile(
    r"astrazeneca|glaxosmithkline|\bgsk\b|pfizer|novartis|roche|sanofi|janssen|lilly|merck|msd|boehringer|bayer|abbvie|amgen|takeda|novo nordisk|iqvia|evidera|adelphi|oxon epidemiology|pharmaceutical|biopharma|therapeutics|inc\.|ltd",
    re.IGNORECASE,
)
NHS_GOV_PAT = re.compile(
    r"\bnhs\b|public health england|ukhsa|health security agency|\bmhra\b|\bcprd\b|department of health|hospital|trust",
    re.IGNORECASE,
)
UK_UNI_PAT = re.compile(
    r"oxford|cambridge|bristol|birmingham|manchester|nottingham|keele|exeter|leicester|southampton|edinburgh|glasgow|sheffield|leeds|liverpool|newcastle|warwick|cardiff|aberdeen|dundee|york|surrey|east anglia|imperial college|university college london|lshtm|london school of hygiene|king'?s college|queen mary|st george",
    re.IGNORECASE,
)
INTL_UNI_PAT = re.compile(
    r"mcgill|utrecht|basel|boston|harvard|johns hopkins|stanford|yale|heidelberg|karolinska|aarhus|toronto|alberta|monash|sydney|melbourne|tsukuba|hong kong|singapore|columbia|michigan|pennsylvania",
    re.IGNORECASE,
)

TOPIC_RULES = [
    ("Cardiovascular & Stroke", r"cardiovascular|coronary|myocardial|heart failure|atrial fibrillation|stroke|hypertension|statin|anticoagul|venous thrombo|ischaemic heart|ischemic heart|angina|arrhythmia|lipid"),
    ("Diabetes & Metabolic", r"diabet|glycaem|glycem|metformin|sglt2|glp-1|dpp-4|insulin|obesity|body mass index|\bbmi\b|metabolic|thyroid"),
    ("Respiratory & COPD/Asthma", r"\bcopd\b|asthma|pulmonary|respiratory|pneumonia|bronch|inhaler|inhaled corticosteroid|lung disease|interstitial lung"),
    ("Cancer & Oncology", r"cancer|carcinoma|tumour|tumor|neoplasm|melanoma|leukaemia|leukemia|lymphoma|myeloma|oncolog|malignan|chemotherapy|screening.*cancer"),
    ("Mental Health & Dementia", r"depress|anxiety|schizophren|bipolar|psychosis|psychiatr|mental health|mental illness|dementia|alzheimer|suicide|self-harm|antidepressant|antipsychotic|autism|\badhd\b|eating disorder"),
    ("Musculoskeletal & Rheumatology", r"arthritis|osteoarthritis|rheumatoid|gout|osteoporosis|fracture|bisphosphonate|lupus|spondylo|musculoskeletal|back pain|joint replacement|hip replacement|knee replacement|opioid"),
    ("Infectious Diseases & COVID-19", r"covid|sars-cov|antibiotic|antimicrobial|infection|influenza|vaccin|sepsis|herpes|zoster|hepatitis|\bhiv\b|tuberculosis|uti|urinary tract"),
    ("Maternal, Pregnancy & Child", r"pregnan|maternal|birth|neonat|paediatric|pediatric|child|adolescen|infant|contracept|fertility|breastfeed|preeclampsia"),
    ("Renal, Liver & GI", r"kidney|renal|ckd|dialysis|liver|cirrhosis|nafld|inflammatory bowel|crohn|colitis|gastrointestinal|peptic|proton pump|\bppi\b|pancrea"),
    ("Multimorbidity & Primary Care", r"multimorbid|polypharmacy|frailty|consultation|primary care.*utilis|continuity of care|deprivation|inequalit|social need|gp practice|general practice|frequent attend"),
    ("Methods, Validation & Codelists", r"validat|codelist|algorithm|prediction model|propensity score|machine learning|artificial intelligence|curat|harmonised|data quality|framework|guideline|reporting|methodology|bias"),
]


def _load_theme() -> Any:
    if _THEME_SCRIPT.is_file():
        spec = importlib.util.spec_from_file_location("brummie_plot_theme", _THEME_SCRIPT)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    return None


def _apply_theme(theme_mod: Any) -> None:
    if theme_mod is not None:
        theme_mod.apply_brummie_theme(base_font_size=9.0, dpi=300)
    else:
        plt.rcParams.update(
            {
                "font.family": "sans-serif",
                "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans"],
                "axes.edgecolor": "#334155",
                "axes.linewidth": 0.8,
                "axes.spines.top": False,
                "axes.spines.right": False,
                "xtick.color": "#333333",
                "ytick.color": "#333333",
                "text.color": "#222222",
                "figure.facecolor": "white",
                "axes.facecolor": "white",
                "svg.fonttype": "none",
            }
        )


def _save_fig(fig: plt.Figure, stem: Path, theme_mod: Any) -> None:
    stem.parent.mkdir(parents=True, exist_ok=True)
    if theme_mod is not None:
        theme_mod.save_publication_figure(fig, stem, dpi=300, formats=("png", "svg"))
    else:
        fig.savefig(stem.with_suffix(".png"), dpi=300, bbox_inches="tight", facecolor="white")
        fig.savefig(stem.with_suffix(".svg"), dpi=300, bbox_inches="tight", facecolor="white")


def wilson_ci(k: int, n: int, z: float = 1.959964) -> tuple[float, float, float]:
    if n == 0:
        return 0.0, 0.0, 0.0
    p = k / n
    denom = 1 + z**2 / n
    centre = (p + z**2 / (2 * n)) / denom
    half = (z * math.sqrt((p * (1 - p) + z**2 / (4 * n)) / n)) / denom
    return p * 100.0, max(0.0, (centre - half) * 100.0), min(100.0, (centre + half) * 100.0)


def _parse_bool(val: Any) -> bool:
    return str(val or "").strip().lower() in {"1", "true", "yes", "y"}


def load_cleaned_primary_records(pdir: Path) -> tuple[list[dict[str, Any]], int]:
    """Load primary adherence protocol records directly from reconciled data (no collision proxies)."""
    app_by_slug: dict[str, dict[str, str]] = {}
    app_by_ref: dict[str, dict[str, str]] = {}
    for r in read_csv_records(pdir / "cprd_approved_studies.csv"):
        app_by_slug[r["study_slug"]] = r
        app_by_ref[r["study_reference_id"]] = r

    bib_enr: dict[str, dict[str, str]] = {}
    if (pdir / "bibliography_enriched.csv").is_file():
        for r in read_csv_records(pdir / "bibliography_enriched.csv"):
            bib_enr[str(r["bibcite_id"]).strip()] = r

    unified_by_pair: dict[str, dict[str, str]] = {}
    if (pdir / "linkage_pairs_unified.csv").is_file():
        for r in read_csv_records(pdir / "linkage_pairs_unified.csv"):
            unified_by_pair[str(r.get("pair_id", "")).strip()] = r

    ext_by_id: dict[str, dict[str, str]] = {}
    if (pdir / "external_search_hits.csv").is_file():
        for r in read_csv_records(pdir / "external_search_hits.csv"):
            ep = str(r.get("external_pub_id", "")).strip()
            if ep:
                ext_by_id[ep] = r

    rec_rows = read_csv_records(pdir / "adherence_reconciled.csv")
    has_primary_col = any(str(r.get("include_in_primary_adherence", "")).strip() for r in rec_rows)

    records: list[dict[str, Any]] = []
    excluded_non_primary = 0
    for r in rec_rows:
        pid = str(r.get("pair_id", "")).strip()
        up = unified_by_pair.get(pid, {})
        stype = str(r.get("study_type", "")).strip().lower()
        if "protocol" not in stype and stype:
            excluded_non_primary += 1
            continue
        if has_primary_col:
            if not _parse_bool(r.get("include_in_primary_adherence")):
                excluded_non_primary += 1
                continue
        elif up and str(up.get("include_in_primary_adherence", "")).strip():
            if not _parse_bool(up.get("include_in_primary_adherence")):
                excluded_non_primary += 1
                continue

        overall = (r.get("adjudicated_overall") or "").strip() or (r.get("overall_adherence") or "").strip()
        d_scores: dict[str, str] = {}
        n_disc = 0
        for dk, (ac, pc) in DOMAIN_COLS.items():
            v = (r.get(ac) or "").strip() or (r.get(pc) or "").strip()
            d_scores[dk] = v
            if v == "discrepant":
                n_disc += 1

        app = app_by_slug.get(r.get("study_slug", "")) or app_by_ref.get(r.get("study_reference_id", "")) or {}
        bid = str(r.get("bibcite_id", "")).strip()
        ext_pid = str(r.get("external_pub_id", "") or up.get("external_pub_id", "")).strip()
        be = bib_enr.get(bid) or {}
        eh = ext_by_id.get(ext_pid) or {}

        try:
            insts = json.loads(app.get("institutions_json") or "[]")
        except Exception:
            insts = []
        try:
            affs = json.loads(be.get("enriched_affiliations_json") or "[]")
        except Exception:
            affs = []

        pub_title = (be.get("title") or up.get("pub_title") or eh.get("title") or "").strip()
        drift_cls = str(r.get("drift_classification", "")).strip()
        is_true_drift = (drift_cls == "true_protocol_drift") if drift_cls else (overall == "discrepant")

        records.append(
            {
                "pair_id": pid,
                "study_reference_id": r.get("study_reference_id", ""),
                "bibcite_id": bid,
                "external_pub_id": ext_pid,
                "link_origin": str(r.get("link_origin", "") or up.get("link_origin", "") or "internal_existing").strip(),
                "match_tier": r.get("match_tier", ""),
                "overall": overall,
                "drift_classification": drift_cls,
                "is_true_drift": is_true_drift,
                "d_scores": d_scores,
                "n_disc": n_disc,
                "institutions": insts,
                "affiliations": affs,
                "ci": (app.get("chief_investigator") or "").strip(),
                "proto_title": (app.get("title") or "").strip(),
                "pub_title": pub_title,
                "topics_raw": (be.get("topics_raw") or "").strip(),
                "health_outcomes": (app.get("health_outcomes") or "").strip(),
            }
        )

    return records, excluded_non_primary


def main(argv: list[str] | None = None, *, project_root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate discrepancy breakdown CSVs and Figures 4-6.")
    parser.add_argument("--project-root", type=Path, default=None, help="Optional project root override.")
    args = parser.parse_args(argv)
    paths = resolve_paths(project_root or args.project_root)

    pdir = paths["processed_dir"]
    fig_dir = paths["figures_dir"]
    tab_dir = paths["tables_dir"]
    fig_dir.mkdir(parents=True, exist_ok=True)
    tab_dir.mkdir(parents=True, exist_ok=True)

    theme_mod = _load_theme()
    _apply_theme(theme_mod)

    records, excluded_non_primary = load_cleaned_primary_records(pdir)
    n_clean = len(records)
    if n_clean == 0:
        raise RuntimeError("No primary adherence protocol records found in adherence_reconciled.csv")

    disc_clean = sum(1 for x in records if x["overall"] == "discrepant")
    overall_disc_rate = disc_clean / n_clean * 100.0
    min_inst_n = 18 if n_clean >= 200 else 1
    min_grp_n = 12 if n_clean >= 200 else 1
    min_sec_n = 10 if n_clean >= 200 else 1
    min_top_n = 15 if n_clean >= 200 else 1

    # 1. Institution normalisation
    inst_stats: dict[str, Counter[str]] = defaultdict(Counter)
    inst_drift: Counter[str] = Counter()
    for rec in records:
        joined_inst = " ; ".join(rec["institutions"])
        matched = set()
        for label, pat in INST_RULES:
            if re.search(pat, joined_inst, re.IGNORECASE):
                matched.add(label)
        for label in matched:
            inst_stats[label][rec["overall"]] += 1
            if rec["is_true_drift"]:
                inst_drift[label] += 1

    inst_rows = []
    for label, cnt in inst_stats.items():
        tot = sum(cnt.values())
        if tot >= min_inst_n:
            k = cnt["discrepant"]
            p, lo, hi = wilson_ci(k, tot)
            td = inst_drift[label]
            inst_rows.append(
                {
                    "label": label,
                    "n": tot,
                    "aligned": cnt["aligned"],
                    "partially_aligned": cnt["partially_aligned"],
                    "discrepant": k,
                    "unverifiable": cnt["unverifiable"],
                    "disc_pct": round(p, 2),
                    "ci_lo": round(lo, 2),
                    "ci_hi": round(hi, 2),
                    "true_drift_n": td,
                    "true_drift_pct": round(td / tot * 100.0, 2),
                }
            )
    inst_rows.sort(key=lambda x: (-x["disc_pct"], -x["n"]))
    inst_rows = inst_rows[:22]

    inst_fields = ["label", "n", "aligned", "partially_aligned", "discrepant", "unverifiable", "disc_pct", "ci_lo", "ci_hi", "true_drift_n", "true_drift_pct"]
    write_csv_records(tab_dir / "discrepancy_by_institution.csv", inst_rows, inst_fields)

    if inst_rows:
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.5, 7.2), gridspec_kw={"width_ratios": [1.15, 1.0]}, sharey=True)
        y_pos = np.arange(len(inst_rows))
        labels_y = [f"{r['label']}  (n={r['n']})" for r in inst_rows]

        ax1.axvline(overall_disc_rate, color="#666666", linestyle="--", linewidth=1.1, zorder=1)
        ax1.annotate(
            f"Overall mean ({overall_disc_rate:.1f}%)",
            xy=(overall_disc_rate, 1.0),
            xycoords=("data", "axes fraction"),
            xytext=(4, -2),
            textcoords="offset points",
            fontsize=8.2,
            color="#555555",
            va="top",
            ha="left",
        )
        for i, r in enumerate(inst_rows):
            ax1.plot([r["ci_lo"], r["ci_hi"]], [i, i], color="#888888", linewidth=1.6, zorder=2)
            col = COL_DISCREPANT if r["disc_pct"] > overall_disc_rate else COL_BLUE
            ax1.scatter(r["disc_pct"], i, color=col, s=58, zorder=3, edgecolors="white", linewidth=0.7)
            ax1.text(r["ci_hi"] + 0.8, i, f"{r['disc_pct']:.1f}% ({r['discrepant']}/{r['n']})", va="center", ha="left", fontsize=8.5, color=COL_DARK)
        ax1.set_yticks(y_pos)
        ax1.set_yticklabels(labels_y, fontsize=9.5)
        ax1.invert_yaxis()
        ax1.set_xlim(0, max(r["ci_hi"] for r in inst_rows) + 12)
        ax1.set_xlabel("Discrepant pairs (% with 95% Wilson CI)", fontsize=10, fontweight="bold")
        ax1.set_title("A. Discrepancy Rate by Institution", fontsize=11, fontweight="bold", loc="left", pad=8)
        ax1.grid(axis="x", linestyle=":", alpha=0.45)

        left_vals = np.zeros(len(inst_rows))
        for key, col, leg_label in [
            ("aligned", COL_ALIGNED, "Aligned"),
            ("partially_aligned", COL_PARTIAL, "Partially aligned"),
            ("discrepant", COL_DISCREPANT, "Discrepant"),
            ("unverifiable", COL_UNVERIF, "Unverifiable"),
        ]:
            vals = np.array([r[key] / r["n"] * 100.0 for r in inst_rows])
            ax2.barh(y_pos, vals, left=left_vals, color=col, height=0.68, edgecolor="white", linewidth=0.5, label=leg_label)
            left_vals += vals
        ax2.set_xlim(0, 100)
        ax2.set_xlabel("Share of linked pairs (%)", fontsize=10, fontweight="bold")
        ax2.set_title("B. Full Adherence Breakdown", fontsize=11, fontweight="bold", loc="left", pad=8)
        ax2.legend(loc="upper center", bbox_to_anchor=(0.5, -0.09), ncol=4, frameon=False, fontsize=9)
        ax2.grid(axis="x", linestyle=":", alpha=0.35)

        fig.suptitle(f"CPRD Protocol Discrepancies by Institution (Primary Results Pairs, n = {n_clean:,})", fontsize=13, fontweight="bold", y=0.98)
        fig.text(
            0.5,
            0.01,
            f"Note: Multi-institution protocols contribute to each listed institution (n >= {min_inst_n}). Derived from primary empirical-results protocol pairs (n = {n_clean:,}; excludes Tier 1B collisions and {excluded_non_primary:,} non-results/feasibility items).",
            ha="center",
            fontsize=8.3,
            color="#555555",
            style="italic",
        )
        plt.tight_layout(rect=[0, 0.04, 1, 0.94])
        _save_fig(fig, fig_dir / "fig4_discrepancies_by_institution", theme_mod)
        plt.close(fig)

    # 2. Research Groups / Units & Sector Type
    group_stats: dict[str, Counter[str]] = defaultdict(Counter)
    group_drift: Counter[str] = Counter()
    sector_stats: dict[str, Counter[str]] = defaultdict(Counter)
    for rec in records:
        aff_blob = " ; ".join(rec["affiliations"] + rec["institutions"])
        for label, pat in GROUP_RULES:
            if re.search(pat, aff_blob, re.IGNORECASE):
                group_stats[label][rec["overall"]] += 1
                if rec["is_true_drift"]:
                    group_drift[label] += 1

        inst_blob = " ; ".join(rec["institutions"])
        has_pharma = bool(PHARMA_PAT.search(inst_blob))
        has_uk_uni = bool(UK_UNI_PAT.search(inst_blob))
        has_intl_uni = bool(INTL_UNI_PAT.search(inst_blob))
        has_nhs = bool(NHS_GOV_PAT.search(inst_blob))

        if has_pharma and (has_uk_uni or has_intl_uni):
            sec = "Industry-Academic\nCollaboration"
        elif has_pharma:
            sec = "Pharma / Commercial\nOnly"
        elif has_uk_uni and has_intl_uni:
            sec = "UK + International\nAcademic"
        elif has_uk_uni:
            sec = "UK University\nLed"
        elif has_intl_uni:
            sec = "International\nUniversity Led"
        elif has_nhs:
            sec = "NHS / Public Health\n/ CPRD"
        else:
            sec = "Other / Unspecified"
        sector_stats[sec][rec["overall"]] += 1

    group_rows = []
    for label, cnt in group_stats.items():
        tot = sum(cnt.values())
        if tot >= min_grp_n:
            k = cnt["discrepant"]
            p, lo, hi = wilson_ci(k, tot)
            td = group_drift[label]
            group_rows.append(
                {
                    "group": label,
                    "n": tot,
                    "aligned": cnt["aligned"],
                    "partially_aligned": cnt["partially_aligned"],
                    "discrepant": k,
                    "unverifiable": cnt["unverifiable"],
                    "disc_pct": round(p, 2),
                    "ci_lo": round(lo, 2),
                    "ci_hi": round(hi, 2),
                    "true_drift_n": td,
                    "true_drift_pct": round(td / tot * 100.0, 2),
                }
            )
    group_rows.sort(key=lambda x: (-x["disc_pct"], -x["n"]))

    sector_rows = []
    for sec, cnt in sector_stats.items():
        tot = sum(cnt.values())
        if tot >= min_sec_n:
            k = cnt["discrepant"]
            p, lo, hi = wilson_ci(k, tot)
            sector_rows.append(
                {
                    "sector": sec,
                    "n": tot,
                    "discrepant": k,
                    "aligned": cnt["aligned"],
                    "partially_aligned": cnt["partially_aligned"],
                    "unverifiable": cnt["unverifiable"],
                    "disc_pct": round(p, 2),
                    "ci_lo": round(lo, 2),
                    "ci_hi": round(hi, 2),
                }
            )
    sector_rows.sort(key=lambda x: (-x["disc_pct"], -x["n"]))

    grp_fields = ["group", "n", "aligned", "partially_aligned", "discrepant", "unverifiable", "disc_pct", "ci_lo", "ci_hi", "true_drift_n", "true_drift_pct"]
    write_csv_records(tab_dir / "discrepancy_by_research_group.csv", group_rows, grp_fields)

    if group_rows and sector_rows:
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.0, 6.8), gridspec_kw={"width_ratios": [1.35, 1.0]})
        y1 = np.arange(len(group_rows))
        ax1.axvline(overall_disc_rate, color="#666666", linestyle="--", linewidth=1.1, zorder=1)
        ax1.annotate(
            f"Overall ({overall_disc_rate:.1f}%)",
            xy=(overall_disc_rate, 1.0),
            xycoords=("data", "axes fraction"),
            xytext=(4, -2),
            textcoords="offset points",
            fontsize=8.2,
            color="#555555",
            va="top",
            ha="left",
        )
        for i, r in enumerate(group_rows):
            ax1.plot([r["ci_lo"], r["ci_hi"]], [i, i], color="#888888", linewidth=1.6, zorder=2)
            col = COL_DISCREPANT if r["disc_pct"] > overall_disc_rate else COL_BLUE
            ax1.scatter(r["disc_pct"], i, color=col, s=55, zorder=3, edgecolors="white", linewidth=0.7)
            ax1.text(r["ci_hi"] + 0.8, i, f"{r['disc_pct']:.1f}% ({r['discrepant']}/{r['n']})", va="center", ha="left", fontsize=8.5)
        ax1.set_yticks(y1)
        ax1.set_yticklabels([f"{r['group']}  (n={r['n']})" for r in group_rows], fontsize=9)
        ax1.invert_yaxis()
        ax1.set_xlim(0, max(r["ci_hi"] for r in group_rows) + 14)
        ax1.set_xlabel("Discrepant pairs (% with 95% Wilson CI)", fontsize=10, fontweight="bold")
        ax1.set_title("A. Top Named CPRD Research Groups & Units", fontsize=11, fontweight="bold", loc="left", pad=8)
        ax1.grid(axis="x", linestyle=":", alpha=0.45)

        y2 = np.arange(len(sector_rows))
        ax2.axvline(overall_disc_rate, color="#666666", linestyle="--", linewidth=1.1, zorder=1)
        ax2.barh(
            y2,
            [r["disc_pct"] for r in sector_rows],
            color=[COL_DISCREPANT if r["disc_pct"] > overall_disc_rate else COL_SKY for r in sector_rows],
            height=0.58,
            alpha=0.88,
            edgecolor="white",
            zorder=2,
        )
        for i, r in enumerate(sector_rows):
            ax2.errorbar(
                r["disc_pct"],
                i,
                xerr=[[r["disc_pct"] - r["ci_lo"]], [r["ci_hi"] - r["disc_pct"]]],
                fmt="none",
                ecolor="#333333",
                elinewidth=1.3,
                capsize=3,
                zorder=3,
            )
            ax2.text(r["ci_hi"] + 0.8, i, f"{r['disc_pct']:.1f}%\n({r['discrepant']}/{r['n']})", va="center", ha="left", fontsize=8.5)
        ax2.set_yticks(y2)
        ax2.set_yticklabels([f"{r['sector']} (n={r['n']})" for r in sector_rows], fontsize=9)
        ax2.invert_yaxis()
        ax2.set_xlim(0, max(r["ci_hi"] for r in sector_rows) + 12)
        ax2.set_xlabel("Discrepant pairs (% with 95% Wilson CI)", fontsize=10, fontweight="bold")
        ax2.set_title("B. Discrepancy Rate by Organisation Sector", fontsize=11, fontweight="bold", loc="left", pad=8)
        ax2.grid(axis="x", linestyle=":", alpha=0.45)

        fig.suptitle(f"CPRD Protocol Discrepancies by Research Group and Sector (Primary Results Pairs, n = {n_clean:,})", fontsize=13, fontweight="bold", y=0.98)
        fig.text(
            0.5,
            0.01,
            f"Note: Research groups identified from enriched author affiliations and CPRD protocol institutions (n >= {min_grp_n}). Derived from primary empirical-results protocol pairs (n = {n_clean:,}).",
            ha="center",
            fontsize=8.3,
            color="#555555",
            style="italic",
        )
        plt.tight_layout(rect=[0, 0.04, 1, 0.94])
        _save_fig(fig, fig_dir / "fig5_discrepancies_by_research_group", theme_mod)
        plt.close(fig)

    # 3. Research Topics (Clinical & Methodological Domains) + Domain Heatmap
    topic_overall: dict[str, Counter[str]] = defaultdict(Counter)
    topic_drift: Counter[str] = Counter()
    topic_domains: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: defaultdict(Counter))

    for rec in records:
        text = f"{rec['proto_title']} {rec['pub_title']} {rec['topics_raw']} {rec['health_outcomes']}".lower()
        matched_topics = []
        for label, pat in TOPIC_RULES:
            if re.search(pat, text, re.IGNORECASE):
                matched_topics.append(label)
        if not matched_topics:
            matched_topics = ["Other Clinical Areas"]
        for t in matched_topics:
            topic_overall[t][rec["overall"]] += 1
            if rec["is_true_drift"]:
                topic_drift[t] += 1
            for dk, val in rec["d_scores"].items():
                topic_domains[t][dk][val] += 1

    topic_rows = []
    for t, cnt in topic_overall.items():
        tot = sum(cnt.values())
        if tot >= min_top_n:
            k = cnt["discrepant"]
            p, lo, hi = wilson_ci(k, tot)
            td = topic_drift[t]
            d_pcts = {dk: topic_domains[t][dk]["discrepant"] / tot * 100.0 for dk in ["D1", "D2", "D3", "D4", "D5", "D6"]}
            topic_rows.append(
                {
                    "topic": t,
                    "n": tot,
                    "aligned": cnt["aligned"],
                    "partially_aligned": cnt["partially_aligned"],
                    "discrepant": k,
                    "unverifiable": cnt["unverifiable"],
                    "disc_pct": round(p, 2),
                    "ci_lo": round(lo, 2),
                    "ci_hi": round(hi, 2),
                    "true_drift_n": td,
                    "true_drift_pct": round(td / tot * 100.0, 2),
                    **{f"{dk}_disc_pct": round(d_pcts[dk], 2) for dk in ["D1", "D2", "D3", "D4", "D5", "D6"]},
                }
            )
    topic_rows.sort(key=lambda x: (-x["disc_pct"], -x["n"]))

    topic_fields = [
        "topic", "n", "aligned", "partially_aligned", "discrepant", "unverifiable",
        "disc_pct", "ci_lo", "ci_hi", "true_drift_n", "true_drift_pct",
        "D1_disc_pct", "D2_disc_pct", "D3_disc_pct", "D4_disc_pct", "D5_disc_pct", "D6_disc_pct",
    ]
    write_csv_records(tab_dir / "discrepancy_by_research_topic.csv", topic_rows, topic_fields)

    if topic_rows:
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.0, 6.8), gridspec_kw={"width_ratios": [1.15, 1.0]}, sharey=True)
        yt = np.arange(len(topic_rows))
        ax1.axvline(overall_disc_rate, color="#666666", linestyle="--", linewidth=1.1, zorder=1)
        ax1.annotate(
            f"Overall ({overall_disc_rate:.1f}%)",
            xy=(overall_disc_rate, 1.0),
            xycoords=("data", "axes fraction"),
            xytext=(4, -2),
            textcoords="offset points",
            fontsize=8.2,
            color="#555555",
            va="top",
            ha="left",
        )
        for i, r in enumerate(topic_rows):
            ax1.plot([r["ci_lo"], r["ci_hi"]], [i, i], color="#888888", linewidth=1.6, zorder=2)
            col = COL_DISCREPANT if r["disc_pct"] > overall_disc_rate else COL_BLUE
            ax1.scatter(r["disc_pct"], i, color=col, s=58, zorder=3, edgecolors="white", linewidth=0.7)
            ax1.text(r["ci_hi"] + 0.7, i, f"{r['disc_pct']:.1f}% ({r['discrepant']}/{r['n']})", va="center", ha="left", fontsize=8.5)
        ax1.set_yticks(yt)
        ax1.set_yticklabels([f"{r['topic']}  (n={r['n']})" for r in topic_rows], fontsize=9.5)
        ax1.invert_yaxis()
        ax1.set_xlim(0, max(r["ci_hi"] for r in topic_rows) + 11)
        ax1.set_xlabel("Overall discrepant pairs (% with 95% Wilson CI)", fontsize=10, fontweight="bold")
        ax1.set_title("A. Discrepancy Rate by Clinical / Research Topic", fontsize=11, fontweight="bold", loc="left", pad=8)
        ax1.grid(axis="x", linestyle=":", alpha=0.45)

        dom_keys = ["D1", "D2", "D3", "D4", "D5", "D6"]
        dom_short = ["D1\nData", "D2\nDesign", "D3\nExposure", "D4\nCompar.", "D5\nOutcomes", "D6\nMethods"]
        mat = np.array([[r[f"{dk}_disc_pct"] for dk in dom_keys] for r in topic_rows])
        vmax = max(15.0, float(np.max(mat)))
        im = ax2.imshow(mat, cmap="YlOrRd", aspect="auto", vmin=0, vmax=vmax)
        ax2.set_xticks(np.arange(len(dom_keys)))
        ax2.set_xticklabels(dom_short, fontsize=9, fontweight="bold")
        ax2.set_title("B. Domain-Specific Discrepancy Rate (%)", fontsize=11, fontweight="bold", loc="left", pad=8)
        ax2.spines["left"].set_visible(False)
        ax2.spines["bottom"].set_visible(False)
        ax2.tick_params(length=0)

        for i in range(mat.shape[0]):
            for j in range(mat.shape[1]):
                val = mat[i, j]
                txt_col = "white" if val > vmax * 0.58 else COL_DARK
                ax2.text(j, i, f"{val:.1f}%", ha="center", va="center", fontsize=8.5, color=txt_col, fontweight="bold" if val >= 5.0 else "normal")
        cbar = fig.colorbar(im, ax=ax2, fraction=0.04, pad=0.03)
        cbar.set_label("Domain discrepant (%)", fontsize=9)

        fig.suptitle(f"CPRD Protocol Discrepancies by Research Topic and Domain (Primary Results Pairs, n = {n_clean:,})", fontsize=13, fontweight="bold", y=0.98)
        fig.text(
            0.5,
            0.01,
            f"Note: Studies may map to more than one clinical or methodological topic. Derived from primary empirical-results protocol pairs (n = {n_clean:,}; excludes Tier 1B collisions and non-results items).",
            ha="center",
            fontsize=8.3,
            color="#555555",
            style="italic",
        )
        plt.tight_layout(rect=[0, 0.04, 1, 0.94])
        _save_fig(fig, fig_dir / "fig6_discrepancies_by_research_topic", theme_mod)
        plt.close(fig)

    print(
        f"Generated Fig 4, Fig 5, Fig 6 for {n_clean} primary results protocol pairs "
        f"(excluded {excluded_non_primary} non-primary pairs; discrepant={disc_clean} [{overall_disc_rate:.2f}%])."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
