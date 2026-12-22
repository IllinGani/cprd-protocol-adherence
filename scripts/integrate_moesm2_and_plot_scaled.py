#!/usr/bin/env python3
"""
1. Add 26 newly verified MOESM2 protocol-publication pairs into outputs/supervisor_pack/master_linked_pairs.csv
   (tagged with link_origin='scientometric_moesm2_*' and overall_adherence='pending_adherence_review' so scored n=1,366 remains intact).
2. Generate 4 publication-grade discrepancy figures on the scaled, verified n=1,366 empirical-results cohort:
   - fig10_scaled_discrepancies_by_institution.{png,svg}
   - fig11_scaled_discrepancies_by_research_group.{png,svg}
   - fig12_scaled_discrepancies_by_chief_investigator.{png,svg}
   - fig13_scaled_discrepancies_by_research_topic.{png,svg}
"""

import csv
import json
import math
import os
import re
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

os.environ.setdefault("MPLCONFIGDIR", "/tmp/mpl_cache")

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

BASE = Path("/Users/simple/teamwork_projects/cprd_protocol_adherence")
PROC = BASE / "data/processed"
EXT = BASE / "data/external/scientometric_cprd"
FIG_DIR = BASE / "outputs/figures"
TAB_DIR = BASE / "outputs/tables"
SUP_DIR = BASE / "outputs/supervisor_pack"

COL_ALIGNED = "#009E73"
COL_PARTIAL = "#E69F00"
COL_DISCREPANT = "#D55E00"
COL_UNVERIF = "#999999"
COL_BLUE = "#0072B2"
COL_SKY = "#56B4E9"
COL_DRIFT = "#7A1FA2"

plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
    "axes.edgecolor": "#444444",
    "axes.linewidth": 0.8,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "xtick.color": "#333333",
    "ytick.color": "#333333",
    "text.color": "#222222",
    "figure.facecolor": "white",
    "axes.facecolor": "white",
})


def wilson_ci(k, n, z=1.959964):
    if n == 0:
        return 0.0, 0.0, 0.0
    p = k / n
    denom = 1 + z**2 / n
    centre = (p + z**2 / (2 * n)) / denom
    half = (z * math.sqrt((p * (1 - p) + z**2 / (4 * n)) / n)) / denom
    return p * 100.0, max(0.0, (centre - half) * 100.0), min(100.0, (centre + half) * 100.0)


def norm_doi(s):
    if not s:
        return ""
    s = re.sub(r"^https?://(dx\.)?doi\.org/", "", s.strip().lower())
    s = re.sub(r"[.,;\s]+$", "", s)
    return s if s.startswith("10.") else ""


def norm_title(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def surnames_from_str(s):
    out = set()
    for part in re.split(r"[,;]+", s or ""):
        toks = re.findall(r"[a-z]{3,}", part.lower())
        if toks:
            out.add(toks[0])
            out.add(toks[-1])
    return out


# ---------------------------------------------------------------------------
# PART 1: Add 26 newly verified MOESM2 links into master_linked_pairs.csv
# ---------------------------------------------------------------------------
approved = list(csv.DictReader(open(PROC / "cprd_approved_studies.csv", newline="", encoding="utf-8")))
app_by_ref = {r["study_reference_id"].strip(): r for r in approved}
app_by_slug = {r["study_slug"].strip(): r for r in approved}

master_csv_path = SUP_DIR / "master_linked_pairs.csv"
with open(master_csv_path, newline="", encoding="utf-8-sig") as f:
    reader = csv.DictReader(f)
    master_fields = list(reader.fieldnames)
    master_rows = [r for r in reader if not (r.get("link_origin") or "").startswith("scientometric_moesm2")]

# Existing pairs across unified linkage
unified = list(csv.DictReader(open(PROC / "linkage_pairs_unified.csv", newline="", encoding="utf-8")))
existing_pairs_doi = {(r["study_reference_id"].strip(), norm_doi(r.get("doi"))) for r in unified if norm_doi(r.get("doi"))}
existing_pairs_title = {(r["study_reference_id"].strip(), norm_title(r.get("pub_title"))) for r in unified if norm_title(r.get("pub_title"))}

moesm2 = list(csv.DictReader(open(EXT / "10654_2025_1347_MOESM2_ESM.csv", newline="", encoding="utf-8-sig")))

new_moesm2_entries = []
seen_new = set()

# 1a. Explicit protocol_id matches in MOESM2
for r in moesm2:
    pid_raw = (r.get("protocol_id") or "").strip()
    if not pid_raw:
        continue
    d = norm_doi(r.get("doi_url"))
    t = norm_title(r.get("title"))
    pids = [x.strip() for x in re.split(r"[;,/\s]+", pid_raw) if re.match(r"^\d{2}_\d+", x.strip())]
    for p in pids:
        if p in app_by_ref:
            if (p, d) in existing_pairs_doi or (p, t) in existing_pairs_title or (p, t) in seen_new:
                continue
            app = app_by_ref[p]
            py = int(r["year"]) if (r.get("year") or "").isdigit() else 9999
            ay = int(app["approval_year"]) if (app.get("approval_year") or "").isdigit() else 0
            if py >= ay - 1:
                seen_new.add((p, t))
                new_moesm2_entries.append((p, app, r, "scientometric_moesm2_protocol_id", "Tier 1A (MOESM2)", f"Explicit protocol_id {p} in EJE 2025 scientometric MOESM2"))

# 1b. High-confidence title+author matches from missing 2015-2024 MOESM2 rows
missing_2015 = [
    r for r in csv.DictReader(open(TAB_DIR / "scientometric_moesm2_crosscheck_missing.csv", newline="", encoding="utf-8-sig"))
    if (r.get("year") or "").isdigit() and int(r["year"]) >= 2015
]
app_pre = []
for a in approved:
    if (a.get("study_type") or "").strip().lower() != "protocol":
        continue
    ay = int(a["approval_year"]) if (a.get("approval_year") or "").isdigit() else 9999
    try:
        surs = {x.lower() for x in json.loads(a.get("investigator_surnames_json") or "[]")}
    except Exception:
        surs = set()
    app_pre.append((a["study_reference_id"].strip(), ay, norm_title(a.get("title")), surs, a))

for r in missing_2015:
    t = norm_title(r.get("title"))
    py = int(r["year"])
    rsurs = surnames_from_str(r.get("authors"))
    best = (0.0, None, 0)
    for pid, ay, at, asurs, a in app_pre:
        if py < ay - 1 or not at or not t:
            continue
        ov = len(rsurs & asurs)
        if ov == 0:
            continue
        sim = SequenceMatcher(None, t, at).ratio()
        if sim > best[0]:
            best = (sim, a, ov)
    if best[0] >= 0.72 and best[1] is not None:
        pid = best[1]["study_reference_id"].strip()
        if (pid, t) not in seen_new and (pid, t) not in existing_pairs_title:
            seen_new.add((pid, t))
            new_moesm2_entries.append((
                pid, best[1], r, "scientometric_moesm2_title_author", "Tier 2A (MOESM2)",
                f"High-confidence title+author match from EJE 2025 MOESM2 (title_sim={best[0]:.3f}, surname_overlap={best[2]})"
            ))

# Append newly verified MOESM2 rows cleanly to master_linked_pairs.csv
moesm2_added_rows = []
for idx, (pid, app, r, origin, tier, note) in enumerate(new_moesm2_entries, 1):
    try:
        inst_str = "; ".join(json.loads(app.get("institutions_json") or "[]"))
    except Exception:
        inst_str = ""
    doi_val = norm_doi(r.get("doi_url"))
    row_dict = {k: "" for k in master_fields}
    row_dict.update({
        "pair_id": f"MOESM2_{idx:03d}",
        "protocol_id": pid,
        "approval_year": app.get("approval_year", ""),
        "protocol_title": (app.get("title") or "").strip(),
        "chief_investigator": (app.get("chief_investigator") or "").strip(),
        "institutions": inst_str,
        "protocol_url": (app.get("detail_url") or "").strip(),
        "link_origin": origin,
        "bibcite_id": "",
        "external_pub_id": doi_val or f"moesm2_{idx:03d}",
        "publication_content_type": "original_research",
        "is_results_publication": "True",
        "include_in_primary_adherence": "False",
        "multiplicity_group_size": "",
        "publication_year": (r.get("year") or "").strip(),
        "publication_title": (r.get("title") or "").strip(),
        "journal": (r.get("journal") or "").strip(),
        "doi": doi_val,
        "pmid": "",
        "pmcid": "",
        "publication_url": (r.get("doi_url") or "").strip(),
        "match_tier": tier,
        "evidence_depth": "metadata_only",
        "overall_adherence": "pending_adherence_review",
        "drift_classification": "pending_adherence_review",
        "drift_rationale": note,
        "n_discrepant_domains": "",
        "discrepant_domains": "",
        "rationale": note,
    })
    moesm2_added_rows.append(row_dict)

combined_master = master_rows + moesm2_added_rows
with open(master_csv_path, "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=master_fields)
    w.writeheader()
    w.writerows(combined_master)

with open(TAB_DIR / "scientometric_moesm2_added_links.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=master_fields)
    w.writeheader()
    w.writerows(moesm2_added_rows)

print(f"Updated {master_csv_path}: {len(master_rows)} scored primary pairs + {len(moesm2_added_rows)} newly added MOESM2 pairs = {len(combined_master)} total rows.")


# ---------------------------------------------------------------------------
# PART 2: Build 4 publication-grade discrepancy graphs on scaled scored n=1,366
# ---------------------------------------------------------------------------
bib_enr = {r["bibcite_id"]: r for r in csv.DictReader(open(PROC / "bibliography_enriched.csv", newline="", encoding="utf-8"))}

# Load external search hits for affiliations/abstracts if available
ext_aff_by_key = {}
if (PROC / "external_search_hits.csv").exists():
    for r in csv.DictReader(open(PROC / "external_search_hits.csv", newline="", encoding="utf-8")):
        for k in [norm_doi(r.get("doi")), (r.get("pmid") or "").strip(), (r.get("pmcid") or "").strip()]:
            if k:
                ext_aff_by_key[k] = r

scored = master_rows  # exact 1,366 primary empirical-results pairs
N_SCORED = len(scored)
N_DISC = sum(1 for r in scored if r["overall_adherence"] == "discrepant")
N_DRIFT = sum(1 for r in scored if r["drift_classification"] == "true_protocol_drift")
OVERALL_DISC_RATE = N_DISC / N_SCORED * 100.0
OVERALL_DRIFT_RATE = N_DRIFT / N_SCORED * 100.0
print(f"Scaled scored cohort: n={N_SCORED}, discrepant={N_DISC} ({OVERALL_DISC_RATE:.2f}%), true_protocol_drift={N_DRIFT} ({OVERALL_DRIFT_RATE:.2f}%)")

# Enrich each scored row with affiliations and topics
enriched_records = []
for r in scored:
    app = app_by_ref.get(r["protocol_id"]) or {}
    be = bib_enr.get(r["bibcite_id"]) or {}
    try:
        affs = json.loads(be.get("enriched_affiliations_json") or "[]")
    except Exception:
        affs = []
    insts = [x.strip() for x in (r["institutions"] or "").split(";") if x.strip()]
    enriched_records.append({
        **r,
        "inst_list": insts,
        "aff_list": affs,
        "topics_raw": (be.get("topics_raw") or "").strip(),
        "health_outcomes": (app.get("health_outcomes") or "").strip(),
    })


def plot_two_panel_lollipop_stacked(rows, label_key, title, subtitle_note, panel_a_title, out_stem, figsize=(14.0, 7.6), x_pad=14):
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=figsize, gridspec_kw={"width_ratios": [1.18, 1.0]}, sharey=True)
    y_pos = np.arange(len(rows))
    labels_y = [f"{r[label_key]}  (n={r['n']})" for r in rows]

    ax1.axvline(OVERALL_DISC_RATE, color="#666666", linestyle="--", linewidth=1.1, zorder=1)
    ax1.annotate(f"Overall discrepant ({OVERALL_DISC_RATE:.1f}%)",
                 xy=(OVERALL_DISC_RATE, 1.0), xycoords=("data", "axes fraction"),
                 xytext=(4, -2), textcoords="offset points",
                 fontsize=8.2, color="#555555", va="top", ha="left")

    for i, r in enumerate(rows):
        ax1.plot([r["ci_lo"], r["ci_hi"]], [i, i], color="#888888", linewidth=1.5, zorder=2)
        col = COL_DISCREPANT if r["disc_pct"] > OVERALL_DISC_RATE else COL_BLUE
        ax1.scatter(r["disc_pct"], i, color=col, s=56, zorder=4, edgecolors="white", linewidth=0.7,
                    label="Overall discrepant" if i == 0 else "")
        ax1.scatter(r["drift_pct"], i, color=COL_DRIFT, marker="D", s=26, zorder=5, edgecolors="white", linewidth=0.4,
                    label="True protocol drift" if i == 0 else "")
        ax1.text(r["ci_hi"] + 0.8, i, f"{r['disc_pct']:.1f}% ({r['discrepant']}/{r['n']})",
                 va="center", ha="left", fontsize=8.3, color="#222222")

    ax1.set_yticks(y_pos)
    ax1.set_yticklabels(labels_y, fontsize=9.0)
    ax1.invert_yaxis()
    ax1.set_xlim(0, max(r["ci_hi"] for r in rows) + x_pad)
    ax1.set_xlabel("Discrepant pairs (% with 95% Wilson CI; purple diamond = true drift %)", fontsize=9.5, fontweight="bold")
    ax1.set_title(panel_a_title, fontsize=11, fontweight="bold", loc="left", pad=8)
    ax1.grid(axis="x", linestyle=":", alpha=0.45)

    left_vals = np.zeros(len(rows))
    for key, col, leg_label in [
        ("aligned", COL_ALIGNED, "Aligned"),
        ("partially_aligned", COL_PARTIAL, "Partially aligned"),
        ("discrepant", COL_DISCREPANT, "Discrepant"),
        ("unverifiable", COL_UNVERIF, "Unverifiable"),
    ]:
        vals = np.array([r[key] / r["n"] * 100.0 for r in rows])
        ax2.barh(y_pos, vals, left=left_vals, color=col, height=0.68, edgecolor="white", linewidth=0.5, label=leg_label)
        left_vals += vals

    ax2.set_xlim(0, 100)
    ax2.set_xlabel("Share of linked pairs (%)", fontsize=9.5, fontweight="bold")
    ax2.set_title("B. Full Adherence Breakdown", fontsize=11, fontweight="bold", loc="left", pad=8)
    ax2.legend(loc="upper center", bbox_to_anchor=(0.5, -0.085), ncol=4, frameon=False, fontsize=9)
    ax2.grid(axis="x", linestyle=":", alpha=0.35)

    fig.suptitle(title, fontsize=13, fontweight="bold", y=0.98)
    fig.text(0.5, 0.01, subtitle_note, ha="center", fontsize=8.3, color="#555555", style="italic")
    plt.tight_layout(rect=[0, 0.04, 1, 0.94])
    fig.savefig(FIG_DIR / f"{out_stem}.png", dpi=300, bbox_inches="tight")
    fig.savefig(FIG_DIR / f"{out_stem}.svg", bbox_inches="tight")
    plt.close(fig)


# --- GRAPH 1: BY INSTITUTION (fig10) ---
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

inst_stats = defaultdict(Counter)
inst_drift = Counter()
for rec in enriched_records:
    blob = " ; ".join(rec["inst_list"])
    for label, pat in INST_RULES:
        if re.search(pat, blob, re.IGNORECASE):
            inst_stats[label][rec["overall_adherence"]] += 1
            if rec["drift_classification"] == "true_protocol_drift":
                inst_drift[label] += 1

inst_rows = []
for label, cnt in inst_stats.items():
    tot = sum(cnt.values())
    if tot >= 22:
        k = cnt["discrepant"]
        d = inst_drift[label]
        p, lo, hi = wilson_ci(k, tot)
        inst_rows.append({
            "institution": label, "n": tot,
            "aligned": cnt["aligned"], "partially_aligned": cnt["partially_aligned"],
            "discrepant": k, "unverifiable": cnt["unverifiable"],
            "true_drift": d, "drift_pct": round(d / tot * 100.0, 2),
            "disc_pct": round(p, 2), "ci_lo": round(lo, 2), "ci_hi": round(hi, 2),
        })
inst_rows.sort(key=lambda x: (-x["disc_pct"], -x["n"]))
with open(TAB_DIR / "scaled_discrepancy_by_institution.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=list(inst_rows[0].keys())); w.writeheader(); w.writerows(inst_rows)

plot_two_panel_lollipop_stacked(
    inst_rows, "institution",
    f"CPRD Protocol Discrepancies by Institution (Scaled Verified Cohort, n = {N_SCORED})",
    "Note: Includes cleaned internal links plus scaled Europe PMC/OpenAlex external discoveries (n >= 22 pairs). Purple diamond shows true protocol drift excluding preparatory/sub-studies.",
    "A. Discrepancy & True Drift Rate by Institution",
    "fig10_scaled_discrepancies_by_institution",
    figsize=(14.0, 7.8), x_pad=13,
)


# --- GRAPH 2: BY RESEARCH GROUP & SECTOR (fig11) ---
GROUP_RULES = [
    ("Nuffield Dept Primary Care (Oxford)", r"nuffield department of primary care"),
    ("Dept Non-Comm. Disease Epi (LSHTM)", r"non-communicable disease epidemiology"),
    ("Centre for Clinical Epi (McGill/LDI)", r"centre for clinical epidemiology|lady davis institute"),
    ("National Heart & Lung Inst. (Imperial)", r"national heart and lung institute"),
    ("Inst. Applied Health Research (Bham)", r"institute of applied health research"),
    ("Inst. Health Informatics (UCL)", r"institute of health informatics"),
    ("Centre Academic Primary Care (Bristol)", r"centre for academic primary care"),
    ("Division of Psychiatry (UCL)", r"division of psychiatry"),
    ("BCDSP (Boston)", r"boston collaborative drug"),
    ("Basel Pharmacoepi Unit", r"basel pharmacoepidemiology"),
    ("Centre Pharmacoepi & Drug Safety (Manc)", r"pharmacoepidemiology and drug safety"),
    ("Primary Care Centre (Keele)", r"school of medicine.*keele|primary care.*keele|versus arthritis.*keele"),
    ("Nuffield Dept Orthopaedics/NDORMS (Oxf)", r"orthopaedics, rheumatology and musculoskeletal|\bndorms\b"),
    ("Div. Primary Care / Lifespan (Nott)", r"centre for academic primary care.*nottingham|division of primary care.*nottingham|lifespan and population health.*nottingham"),
    ("AstraZeneca BioPharma / R&D", r"astrazeneca"),
    ("GSK Epidemiology / R&D", r"glaxosmithkline|\bgsk\b"),
]

PHARMA_PAT = re.compile(r"astrazeneca|glaxosmithkline|\bgsk\b|pfizer|novartis|roche|sanofi|janssen|lilly|merck|msd|boehringer|bayer|abbvie|amgen|takeda|novo nordisk|iqvia|evidera|adelphi|oxon epidemiology|pharmaceutical|biopharma|therapeutics|inc\.|ltd", re.IGNORECASE)
NHS_GOV_PAT = re.compile(r"\bnhs\b|public health england|ukhsa|health security agency|\bmhra\b|\bcprd\b|department of health|hospital|trust", re.IGNORECASE)
UK_UNI_PAT = re.compile(r"oxford|cambridge|bristol|birmingham|manchester|nottingham|keele|exeter|leicester|southampton|edinburgh|glasgow|sheffield|leeds|liverpool|newcastle|warwick|cardiff|aberdeen|dundee|york|surrey|east anglia|imperial college|university college london|lshtm|london school of hygiene|king'?s college|queen mary|st george", re.IGNORECASE)
INTL_UNI_PAT = re.compile(r"mcgill|utrecht|basel|boston|harvard|johns hopkins|stanford|yale|heidelberg|karolinska|aarhus|toronto|alberta|monash|sydney|melbourne|tsukuba|hong kong|singapore|columbia|michigan|pennsylvania", re.IGNORECASE)

group_stats = defaultdict(Counter)
group_drift = Counter()
sector_stats = defaultdict(Counter)
sector_drift = Counter()

for rec in enriched_records:
    aff_blob = " ; ".join(rec["aff_list"] + rec["inst_list"])
    for label, pat in GROUP_RULES:
        if re.search(pat, aff_blob, re.IGNORECASE):
            group_stats[label][rec["overall_adherence"]] += 1
            if rec["drift_classification"] == "true_protocol_drift":
                group_drift[label] += 1

    inst_blob = " ; ".join(rec["inst_list"])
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
    sector_stats[sec][rec["overall_adherence"]] += 1
    if rec["drift_classification"] == "true_protocol_drift":
        sector_drift[sec] += 1

group_rows = []
for label, cnt in group_stats.items():
    tot = sum(cnt.values())
    if tot >= 15:
        k = cnt["discrepant"]
        d = group_drift[label]
        p, lo, hi = wilson_ci(k, tot)
        group_rows.append({
            "group": label, "n": tot,
            "aligned": cnt["aligned"], "partially_aligned": cnt["partially_aligned"],
            "discrepant": k, "unverifiable": cnt["unverifiable"],
            "true_drift": d, "drift_pct": round(d / tot * 100.0, 2),
            "disc_pct": round(p, 2), "ci_lo": round(lo, 2), "ci_hi": round(hi, 2),
        })
group_rows.sort(key=lambda x: (-x["disc_pct"], -x["n"]))
with open(TAB_DIR / "scaled_discrepancy_by_research_group.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=list(group_rows[0].keys())); w.writeheader(); w.writerows(group_rows)

sector_rows = []
for sec, cnt in sector_stats.items():
    tot = sum(cnt.values())
    if tot >= 10:
        k = cnt["discrepant"]
        d = sector_drift[sec]
        p, lo, hi = wilson_ci(k, tot)
        sector_rows.append({
            "sector": sec, "n": tot, "discrepant": k,
            "true_drift": d, "drift_pct": round(d / tot * 100.0, 2),
            "disc_pct": round(p, 2), "ci_lo": round(lo, 2), "ci_hi": round(hi, 2),
        })
sector_rows.sort(key=lambda x: (-x["disc_pct"], -x["n"]))

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.2, 7.0), gridspec_kw={"width_ratios": [1.35, 1.0]})
y1 = np.arange(len(group_rows))
ax1.axvline(OVERALL_DISC_RATE, color="#666666", linestyle="--", linewidth=1.1, zorder=1)
ax1.annotate(f"Overall ({OVERALL_DISC_RATE:.1f}%)", xy=(OVERALL_DISC_RATE, 1.0), xycoords=("data", "axes fraction"),
             xytext=(4, -2), textcoords="offset points", fontsize=8.2, color="#555555", va="top", ha="left")
for i, r in enumerate(group_rows):
    ax1.plot([r["ci_lo"], r["ci_hi"]], [i, i], color="#888888", linewidth=1.5, zorder=2)
    col = COL_DISCREPANT if r["disc_pct"] > OVERALL_DISC_RATE else COL_BLUE
    ax1.scatter(r["disc_pct"], i, color=col, s=55, zorder=4, edgecolors="white", linewidth=0.7)
    ax1.scatter(r["drift_pct"], i, color=COL_DRIFT, marker="D", s=26, zorder=5, edgecolors="white", linewidth=0.4)
    ax1.text(r["ci_hi"] + 0.8, i, f"{r['disc_pct']:.1f}% ({r['discrepant']}/{r['n']})", va="center", ha="left", fontsize=8.4)
ax1.set_yticks(y1)
ax1.set_yticklabels([f"{r['group']}  (n={r['n']})" for r in group_rows], fontsize=8.9)
ax1.invert_yaxis()
ax1.set_xlim(0, max(r["ci_hi"] for r in group_rows) + 14)
ax1.set_xlabel("Discrepant pairs (% with 95% Wilson CI; purple diamond = true drift %)", fontsize=9.5, fontweight="bold")
ax1.set_title("A. Top Named CPRD Research Groups & Units", fontsize=11, fontweight="bold", loc="left", pad=8)
ax1.grid(axis="x", linestyle=":", alpha=0.45)

y2 = np.arange(len(sector_rows))
ax2.axvline(OVERALL_DISC_RATE, color="#666666", linestyle="--", linewidth=1.1, zorder=1)
ax2.barh(y2, [r["disc_pct"] for r in sector_rows],
         color=[COL_DISCREPANT if r["disc_pct"] > OVERALL_DISC_RATE else COL_SKY for r in sector_rows],
         height=0.58, alpha=0.88, edgecolor="white", zorder=2)
for i, r in enumerate(sector_rows):
    ax2.errorbar(r["disc_pct"], i, xerr=[[r["disc_pct"] - r["ci_lo"]], [r["ci_hi"] - r["disc_pct"]]],
                 fmt="none", ecolor="#333333", elinewidth=1.3, capsize=3, zorder=3)
    ax2.scatter(r["drift_pct"], i, color=COL_DRIFT, marker="D", s=28, zorder=5, edgecolors="white", linewidth=0.5)
    ax2.text(r["ci_hi"] + 0.8, i, f"{r['disc_pct']:.1f}%\n({r['discrepant']}/{r['n']})", va="center", ha="left", fontsize=8.4)
ax2.set_yticks(y2)
ax2.set_yticklabels([f"{r['sector']} (n={r['n']})" for r in sector_rows], fontsize=9.0)
ax2.invert_yaxis()
ax2.set_xlim(0, max(r["ci_hi"] for r in sector_rows) + 12)
ax2.set_xlabel("Discrepant pairs (% with 95% Wilson CI; purple diamond = true drift %)", fontsize=9.5, fontweight="bold")
ax2.set_title("B. Discrepancy Rate by Organisation Sector", fontsize=11, fontweight="bold", loc="left", pad=8)
ax2.grid(axis="x", linestyle=":", alpha=0.45)

fig.suptitle(f"CPRD Protocol Discrepancies by Research Group and Sector (Scaled Verified Cohort, n = {N_SCORED})",
             fontsize=13, fontweight="bold", y=0.98)
fig.text(0.5, 0.01,
         "Note: Named research groups identified from enriched affiliations and approved protocol institutions (n >= 15). Purple diamonds indicate true protocol drift rate.",
         ha="center", fontsize=8.3, color="#555555", style="italic")
plt.tight_layout(rect=[0, 0.04, 1, 0.94])
fig.savefig(FIG_DIR / "fig11_scaled_discrepancies_by_research_group.png", dpi=300, bbox_inches="tight")
fig.savefig(FIG_DIR / "fig11_scaled_discrepancies_by_research_group.svg", bbox_inches="tight")
plt.close(fig)


# --- GRAPH 3: BY CHIEF INVESTIGATOR (fig12) ---
SHORT_INST = [
    ("LSHTM", r"london school of hygiene|lshtm"), ("Imperial", r"imperial college"),
    ("UCL", r"university college london|\bucl\b"), ("Oxford", r"university of oxford|oxford university"),
    ("Manchester", r"university of manchester"), ("McGill", r"mcgill|lady davis"),
    ("Nottingham", r"university of nottingham"), ("Keele", r"keele"),
    ("Bristol", r"university of bristol"), ("Exeter", r"university of exeter"),
    ("KCL", r"king'?s college london|\bkcl\b"), ("Leicester", r"university of leicester"),
    ("Utrecht", r"utrecht"), ("Birmingham", r"university of birmingham"),
    ("BCDSP", r"boston collaborative drug|\bbcdsp\b"), ("Basel", r"basel"),
    ("Cambridge", r"university of cambridge"), ("AstraZeneca", r"astrazeneca"),
    ("GSK", r"glaxosmithkline|\bgsk\b"), ("OPRI/Aberdeen", r"observational and pragmatic|aberdeen"),
    ("NCI (US)", r"national cancer institute"), ("Southampton", r"university of southampton"),
]

def normalise_ci(name):
    if not name:
        return "", ""
    s = re.sub(r"^(prof\.?|professor|dr\.?|mr\.?|ms\.?|mrs\.?)\s+", "", name.strip(), flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip()
    key = s.lower()
    if s.isupper():
        s = s.title()
    return key, s

def short_inst(inst_list):
    blob = " ; ".join(inst_list)
    for label, pat in SHORT_INST:
        if re.search(pat, blob, re.IGNORECASE):
            return label
    return inst_list[0][:18] if inst_list else ""

ci_stats = defaultdict(Counter)
ci_drift = Counter()
ci_display = {}
ci_insts = defaultdict(Counter)

for rec in enriched_records:
    key, disp = normalise_ci(rec["chief_investigator"])
    if not key:
        continue
    if key not in ci_display or (ci_display[key].isupper() and not disp.isupper()):
        ci_display[key] = disp
    ci_stats[key][rec["overall_adherence"]] += 1
    if rec["drift_classification"] == "true_protocol_drift":
        ci_drift[key] += 1
    si = short_inst(rec["inst_list"])
    if si:
        ci_insts[key][si] += 1

ci_rows = []
for key, cnt in ci_stats.items():
    tot = sum(cnt.values())
    if tot >= 8:
        k = cnt["discrepant"]
        d = ci_drift[key]
        p, lo, hi = wilson_ci(k, tot)
        top_i = ci_insts[key].most_common(1)[0][0] if ci_insts[key] else ""
        ci_rows.append({
            "ci_label": f"{ci_display[key]} ({top_i})" if top_i else ci_display[key],
            "chief_investigator": ci_display[key], "primary_institution": top_i, "n": tot,
            "aligned": cnt["aligned"], "partially_aligned": cnt["partially_aligned"],
            "discrepant": k, "unverifiable": cnt["unverifiable"],
            "true_drift": d, "drift_pct": round(d / tot * 100.0, 2),
            "disc_pct": round(p, 2), "ci_lo": round(lo, 2), "ci_hi": round(hi, 2),
        })
ci_rows.sort(key=lambda x: (-x["disc_pct"], -x["n"], x["chief_investigator"]))
with open(TAB_DIR / "scaled_discrepancy_by_chief_investigator.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=list(ci_rows[0].keys())); w.writeheader(); w.writerows(ci_rows)

plot_two_panel_lollipop_stacked(
    ci_rows, "ci_label",
    f"CPRD Protocol Discrepancies by Chief Investigator (Scaled Verified Cohort, n = {N_SCORED})",
    f"Note: Shows all {len(ci_rows)} Chief Investigators with >= 8 linked empirical-results pairs. Purple diamond = true protocol drift %; wide CIs reflect small per-investigator counts.",
    "A. Discrepancy & True Drift Rate by Chief Investigator (n >= 8)",
    "fig12_scaled_discrepancies_by_chief_investigator",
    figsize=(14.2, 8.6), x_pad=16,
)


# --- GRAPH 4: BY RESEARCH TOPIC + DOMAIN HEATMAP (fig13) ---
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

DOM_MAP = [
    ("D1", "D1_data_linkages"),
    ("D2", "D2_design_population"),
    ("D3", "D3_exposure"),
    ("D4", "D4_comparator"),
    ("D5", "D5_outcomes"),
    ("D6", "D6_methods"),
]

topic_overall = defaultdict(Counter)
topic_drift = Counter()
topic_domains = defaultdict(lambda: defaultdict(Counter))

for rec in enriched_records:
    text = f"{rec['protocol_title']} {rec['publication_title']} {rec['topics_raw']} {rec['health_outcomes']}".lower()
    matched = [lbl for lbl, pat in TOPIC_RULES if re.search(pat, text, re.IGNORECASE)] or ["Other Clinical Areas"]
    for t in matched:
        topic_overall[t][rec["overall_adherence"]] += 1
        if rec["drift_classification"] == "true_protocol_drift":
            topic_drift[t] += 1
        for dk, colname in DOM_MAP:
            topic_domains[t][dk][rec[colname]] += 1

topic_rows = []
for t, cnt in topic_overall.items():
    tot = sum(cnt.values())
    if tot >= 20:
        k = cnt["discrepant"]
        d = topic_drift[t]
        p, lo, hi = wilson_ci(k, tot)
        row = {
            "topic": t, "n": tot,
            "aligned": cnt["aligned"], "partially_aligned": cnt["partially_aligned"],
            "discrepant": k, "unverifiable": cnt["unverifiable"],
            "true_drift": d, "drift_pct": round(d / tot * 100.0, 2),
            "disc_pct": round(p, 2), "ci_lo": round(lo, 2), "ci_hi": round(hi, 2),
        }
        for dk, _ in DOM_MAP:
            row[f"{dk}_disc_pct"] = round(topic_domains[t][dk]["discrepant"] / tot * 100.0, 2)
        topic_rows.append(row)

topic_rows.sort(key=lambda x: (-x["disc_pct"], -x["n"]))
with open(TAB_DIR / "scaled_discrepancy_by_research_topic.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=list(topic_rows[0].keys())); w.writeheader(); w.writerows(topic_rows)

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.2, 7.0), gridspec_kw={"width_ratios": [1.18, 1.0]}, sharey=True)
yt = np.arange(len(topic_rows))
ax1.axvline(OVERALL_DISC_RATE, color="#666666", linestyle="--", linewidth=1.1, zorder=1)
ax1.annotate(f"Overall ({OVERALL_DISC_RATE:.1f}%)", xy=(OVERALL_DISC_RATE, 1.0), xycoords=("data", "axes fraction"),
             xytext=(4, -2), textcoords="offset points", fontsize=8.2, color="#555555", va="top", ha="left")

for i, r in enumerate(topic_rows):
    ax1.plot([r["ci_lo"], r["ci_hi"]], [i, i], color="#888888", linewidth=1.5, zorder=2)
    col = COL_DISCREPANT if r["disc_pct"] > OVERALL_DISC_RATE else COL_BLUE
    ax1.scatter(r["disc_pct"], i, color=col, s=56, zorder=4, edgecolors="white", linewidth=0.7)
    ax1.scatter(r["drift_pct"], i, color=COL_DRIFT, marker="D", s=26, zorder=5, edgecolors="white", linewidth=0.4)
    ax1.text(r["ci_hi"] + 0.7, i, f"{r['disc_pct']:.1f}% ({r['discrepant']}/{r['n']})", va="center", ha="left", fontsize=8.4)

ax1.set_yticks(yt)
ax1.set_yticklabels([f"{r['topic']}  (n={r['n']})" for r in topic_rows], fontsize=9.3)
ax1.invert_yaxis()
ax1.set_xlim(0, max(r["ci_hi"] for r in topic_rows) + 12)
ax1.set_xlabel("Discrepant pairs (% with 95% Wilson CI; purple diamond = true drift %)", fontsize=9.5, fontweight="bold")
ax1.set_title("A. Discrepancy & True Drift by Clinical / Research Topic", fontsize=11, fontweight="bold", loc="left", pad=8)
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
        txt_col = "white" if val > vmax * 0.58 else "#222222"
        ax2.text(j, i, f"{val:.1f}%", ha="center", va="center", fontsize=8.4, color=txt_col,
                 fontweight="bold" if val >= 5.0 else "normal")
cbar = fig.colorbar(im, ax=ax2, fraction=0.04, pad=0.03)
cbar.set_label("Domain discrepant (%)", fontsize=9)

fig.suptitle(f"CPRD Protocol Discrepancies by Research Topic and Domain (Scaled Verified Cohort, n = {N_SCORED})",
             fontsize=13, fontweight="bold", y=0.98)
fig.text(0.5, 0.01,
         "Note: Multi-label topic mapping from protocol title, publication title, CPRD topics, and health outcomes. Purple diamonds indicate true protocol drift rate.",
         ha="center", fontsize=8.3, color="#555555", style="italic")
plt.tight_layout(rect=[0, 0.04, 1, 0.94])
fig.savefig(FIG_DIR / "fig13_scaled_discrepancies_by_research_topic.png", dpi=300, bbox_inches="tight")
fig.savefig(FIG_DIR / "fig13_scaled_discrepancies_by_research_topic.svg", bbox_inches="tight")
plt.close(fig)

print("Generated Fig 10, Fig 11, Fig 12, Fig 13 successfully.")
print("Institutions plotted:", len(inst_rows), "| Groups plotted:", len(group_rows), "| CIs plotted:", len(ci_rows), "| Topics plotted:", len(topic_rows))
