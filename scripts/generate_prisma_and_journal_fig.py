#!/usr/bin/env python3
"""
1. Backfill 425 blank journal names in master_linked_pairs.csv from EJE 2025 MOESM2 and normalise canonical journal names.
2. Generate Figure 14: CPRD Protocol Discrepancies by Journal (n = 1,391) in PNG + SVG + CSV.
3. Generate PRISMA-style Identification, Linkage, Screening, and Adherence Flow Diagram (PNG + SVG).
"""

import csv
import math
import os
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path

os.environ.setdefault("MPLCONFIGDIR", "/tmp/mpl_cache")

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches
import numpy as np

BASE = Path("/Users/simple/teamwork_projects/cprd_protocol_adherence")
SUP = BASE / "outputs/supervisor_pack"
FIG_DIR = BASE / "outputs/figures"
TAB_DIR = BASE / "outputs/tables"
EXT = BASE / "data/external/scientometric_cprd"
ART_DIR = Path("/Users/simple/.gemini/antigravity/brain/a5492500-b2a0-4eac-9d39-881e3bd22c4c")

COL_ALIGNED = "#009E73"
COL_PARTIAL = "#E69F00"
COL_DISCREPANT = "#D55E00"
COL_UNVERIF = "#999999"
COL_BLUE = "#0072B2"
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
    return re.sub(r"[.,;\s]+$", "", s)


def norm_title(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


# ---------------------------------------------------------------------------
# 1. Backfill blank journal names from MOESM2
# ---------------------------------------------------------------------------
m2 = list(csv.DictReader(open(EXT / "10654_2025_1347_MOESM2_ESM.csv", newline="", encoding="utf-8-sig")))
m2_by_doi = {norm_doi(r["doi_url"]): r["journal"].strip() for r in m2 if norm_doi(r["doi_url"]) and r["journal"].strip()}
m2_by_title = {norm_title(r["title"]): r["journal"].strip() for r in m2 if norm_title(r["title"]) and r["journal"].strip()}

master_path = SUP / "master_linked_pairs.csv"
with open(master_path, newline="", encoding="utf-8-sig") as f:
    reader = csv.DictReader(f)
    fields = list(reader.fieldnames)
    rows = list(reader)

backfilled = 0
for r in rows:
    if not (r.get("journal") or "").strip():
        j = m2_by_doi.get(norm_doi(r.get("doi"))) or m2_by_title.get(norm_title(r.get("publication_title"))) or ""
        if j:
            r["journal"] = j
            backfilled += 1

with open(master_path, "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(rows)

print(f"Backfilled {backfilled} blank journals in master_linked_pairs.csv (remaining blank: {sum(1 for r in rows if not (r.get('journal') or '').strip())})")


# ---------------------------------------------------------------------------
# 2. Canonical journal normalisation and Figure 14 (By Journal)
# ---------------------------------------------------------------------------
JOURNAL_RULES = [
    ("BMJ Open", r"^bmj\s+open$"),
    ("Br J Gen Pract", r"br(itish)?\s*j(\.|ournal)?\s*(of\s+)?gen(eral)?\s*pract"),
    ("Pharmacoepidemiol Drug Saf", r"pharmacoepidemiol.*drug\s*saf"),
    ("PLOS ONE", r"^plos\s*one$"),
    ("BMJ", r"^(the\s+)?bmj(\s*\(clinical research ed\.?\))?$"),
    ("Diabetes Obes Metab", r"diabetes[,\s]+obes(ity)?\s*(&|and)?\s*metab"),
    ("Int J Chron Obstruct Pulmon Dis", r"int.*chron.*obstruct.*pulmon|ijcopd"),
    ("Clinical Epidemiology", r"^clin(ical)?\s+epidemiol"),
    ("BMC Medicine", r"^bmc\s+med(icine)?$"),
    ("PLOS Medicine", r"^plos\s+med(icine)?$"),
    ("Br J Clin Pharmacol", r"br(itish)?\s*j(\.|ournal)?\s*(of\s+)?clin(ical)?\s*pharmacol"),
    ("Thorax", r"^thorax$"),
    ("eClinicalMedicine", r"^eclinicalmedicine$"),
    ("Lancet Reg Health Eur", r"lancet\s+reg(ional)?\s+health.*eur"),
    ("Rheumatology (Oxford)", r"^rheumatology"),
    ("Diabetes Care", r"^diabetes\s+care$"),
    ("Drug Safety", r"^drug\s+saf(ety)?$"),
    ("Diabetologia", r"^diabetologia$"),
    ("BMC Public Health", r"^bmc\s+public\s+health$"),
    ("Eur Respir J", r"eur(opean)?\s+respir(atory)?\s+j"),
    ("BMJ Medicine", r"^bmj\s+med(icine)?$"),
    ("Nature Communications", r"^nat(ure)?\s+commun"),
    ("Lancet Public Health", r"lancet\s+public\s+health"),
    ("Lancet Healthy Longev", r"lancet\s+healthy\s+longev"),
    ("Lancet Digit Health", r"lancet\s+digit(al)?\s+health"),
    ("Heart", r"^heart(\s*\(british cardiac society\))?$"),
    ("J Epidemiol Community Health", r"j(\.|ournal)?\s*(of\s+)?epidemiol.*community\s+health|jech"),
    ("Eur J Epidemiol", r"eur(opean)?\s+j(\.|ournal)?\s*(of\s+)?epidemiol"),
    ("Diabetic Medicine", r"^diabet(ic)?\s+med"),
    ("Br J Cancer", r"br(itish)?\s*j(\.|ournal)?\s*(of\s+)?cancer"),
    ("Am J Epidemiol", r"am(erican)?\s+j(\.|ournal)?\s*(of\s+)?epidemiol"),
    ("Age and Ageing", r"^age\s*(and|&)\s*ageing$"),
    ("J Am Heart Assoc", r"j(\.|ournal)?\s*(of\s+the\s+)?am(erican)?\s+heart\s+assoc|jaha"),
    ("Health Serv Deliv Res", r"health\s+(and\s+social\s+care|serv).*deliv.*res"),
    ("Health Technol Assess", r"health\s+technol.*assess"),
    ("Curr Med Res Opin", r"curr(ent)?\s+med(ical)?\s+res.*opin"),
]


def canon_journal(j):
    s = re.sub(r"\s+", " ", (j or "").strip())
    if not s:
        return "Unspecified"
    low = s.lower().rstrip(".")
    for label, pat in JOURNAL_RULES:
        if re.search(pat, low, re.IGNORECASE):
            return label
    return s


N_TOT = len(rows)
N_DISC = sum(1 for r in rows if r["overall_adherence"] == "discrepant")
N_DRIFT = sum(1 for r in rows if r["drift_classification"] == "true_protocol_drift")
OVERALL_DISC = N_DISC / N_TOT * 100.0
OVERALL_DRIFT = N_DRIFT / N_TOT * 100.0

j_stats = defaultdict(Counter)
j_drift = Counter()
for r in rows:
    cj = canon_journal(r.get("journal"))
    j_stats[cj][r["overall_adherence"]] += 1
    if r["drift_classification"] == "true_protocol_drift":
        j_drift[cj] += 1

j_rows = []
for label, cnt in j_stats.items():
    tot = sum(cnt.values())
    if label == "Unspecified":
        continue
    if tot >= 12:
        k = cnt["discrepant"]
        d = j_drift[label]
        p, lo, hi = wilson_ci(k, tot)
        j_rows.append({
            "journal": label, "n": tot,
            "aligned": cnt["aligned"], "partially_aligned": cnt["partially_aligned"],
            "discrepant": k, "unverifiable": cnt["unverifiable"],
            "true_drift": d, "drift_pct": round(d / tot * 100.0, 2),
            "disc_pct": round(p, 2), "ci_lo": round(lo, 2), "ci_hi": round(hi, 2),
        })

j_rows.sort(key=lambda x: (-x["disc_pct"], -x["n"], x["journal"]))
j_csv = TAB_DIR / "scaled_discrepancy_by_journal.csv"
with open(j_csv, "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=list(j_rows[0].keys()))
    w.writeheader()
    w.writerows(j_rows)

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.4, 8.2), gridspec_kw={"width_ratios": [1.2, 1.0]}, sharey=True)
y_pos = np.arange(len(j_rows))
labels_y = [f"{r['journal']}  (n={r['n']})" for r in j_rows]

ax1.axvline(OVERALL_DISC, color="#666666", linestyle="--", linewidth=1.1, zorder=1)
ax1.axvline(OVERALL_DRIFT, color=COL_DRIFT, linestyle=":", linewidth=1.0, alpha=0.65, zorder=1)
ax1.annotate(f"Overall discrepant ({OVERALL_DISC:.1f}%)",
             xy=(OVERALL_DISC, 1.0), xycoords=("data", "axes fraction"),
             xytext=(4, -2), textcoords="offset points",
             fontsize=8.2, color="#555555", va="top", ha="left")

for i, r in enumerate(j_rows):
    ax1.plot([r["ci_lo"], r["ci_hi"]], [i, i], color="#888888", linewidth=1.5, zorder=2)
    col = COL_DISCREPANT if r["disc_pct"] > OVERALL_DISC else COL_BLUE
    ax1.scatter(r["disc_pct"], i, color=col, s=56, zorder=4, edgecolors="white", linewidth=0.7)
    ax1.scatter(r["drift_pct"], i, color=COL_DRIFT, marker="D", s=27, zorder=5, edgecolors="white", linewidth=0.45)
    ax1.text(r["ci_hi"] + 0.9, i, f"{r['disc_pct']:.1f}% ({r['discrepant']}/{r['n']})",
             va="center", ha="left", fontsize=8.3, color="#222222")

ax1.scatter([], [], color=COL_DISCREPANT, s=50, label="Discrepant > mean")
ax1.scatter([], [], color=COL_BLUE, s=50, label="Discrepant <= mean")
ax1.scatter([], [], color=COL_DRIFT, marker="D", s=30, label=f"True protocol drift (mean {OVERALL_DRIFT:.1f}%)")
ax1.legend(loc="upper center", bbox_to_anchor=(0.48, -0.095), ncol=3, frameon=False, fontsize=8.4)

ax1.set_yticks(y_pos)
ax1.set_yticklabels(labels_y, fontsize=9.0)
ax1.invert_yaxis()
ax1.set_xlim(0, max(r["ci_hi"] for r in j_rows) + 16)
ax1.set_xlabel("Discrepant pairs (% with 95% Wilson CI)", fontsize=9.6, fontweight="bold")
ax1.set_title("A. Discrepancy & True Protocol Drift by Journal (n >= 12)", fontsize=11, fontweight="bold", loc="left", pad=8)
ax1.grid(axis="x", linestyle=":", alpha=0.45)

left_vals = np.zeros(len(j_rows))
for key, col, leg_label in [
    ("aligned", COL_ALIGNED, "Aligned"),
    ("partially_aligned", COL_PARTIAL, "Partially aligned"),
    ("discrepant", COL_DISCREPANT, "Discrepant"),
    ("unverifiable", COL_UNVERIF, "Unverifiable"),
]:
    vals = np.array([r[key] / r["n"] * 100.0 for r in j_rows])
    ax2.barh(y_pos, vals, left=left_vals, color=col, height=0.68, edgecolor="white", linewidth=0.5, label=leg_label)
    left_vals += vals

ax2.set_xlim(0, 100)
ax2.set_xlabel("Share of linked pairs (%)", fontsize=9.6, fontweight="bold")
ax2.set_title("B. Full Adherence Breakdown", fontsize=11, fontweight="bold", loc="left", pad=8)
ax2.legend(loc="upper center", bbox_to_anchor=(0.5, -0.095), ncol=4, frameon=False, fontsize=8.8)
ax2.grid(axis="x", linestyle=":", alpha=0.35)

fig.suptitle(f"CPRD Protocol Discrepancies by Journal (Final Verified Cohort, n = {N_TOT})",
             fontsize=13, fontweight="bold", y=0.98)
fig.text(0.5, 0.008,
         f"Note: Shows all {len(j_rows)} journals with >= 12 linked empirical-results pairs after journal name normalisation and MOESM2 metadata backfill.",
         ha="center", fontsize=8.3, color="#555555", style="italic")
plt.tight_layout(rect=[0, 0.045, 1, 0.94])

j_png = FIG_DIR / "fig14_scaled_discrepancies_by_journal.png"
j_svg = FIG_DIR / "fig14_scaled_discrepancies_by_journal.svg"
fig.savefig(j_png, dpi=300, bbox_inches="tight")
fig.savefig(j_svg, bbox_inches="tight")
plt.close(fig)
shutil.copy2(j_png, ART_DIR / "fig14_scaled_discrepancies_by_journal.png")
print(f"Generated Fig 14 ({len(j_rows)} journals with n >= 12).")


# ---------------------------------------------------------------------------
# 3. Publication-Grade PRISMA-Style Flow Diagram (fig_prisma_cprd_flow)
# ---------------------------------------------------------------------------
fig, ax = plt.subplots(figsize=(13.5, 11.2))
ax.set_xlim(0, 100)
ax.set_ylim(0, 100)
ax.axis("off")

def draw_box(x, y, w, h, text, fc="#F8FAFC", ec="#1F4E78", lw=1.3, fontsize=8.6, bold_first=True, align="center"):
    box = patches.FancyBboxPatch(
        (x, y), w, h,
        boxstyle="round,pad=0.35,rounding_size=0.9",
        facecolor=fc, edgecolor=ec, linewidth=lw, zorder=3
    )
    ax.add_patch(box)
    lines = text.strip().split("\n")
    if bold_first and len(lines) > 1:
        # Place first line bold near top, rest below
        cx = x + w / 2 if align == "center" else x + 1.2
        top_y = y + h - 1.35
        ax.text(cx, top_y, lines[0], ha=align, va="top", fontsize=fontsize + 0.3, fontweight="bold", color="#111111", zorder=4)
        body = "\n".join(lines[1:])
        ax.text(cx, top_y - 2.0, body, ha=align, va="top", fontsize=fontsize - 0.15, color="#222222", linespacing=1.28, zorder=4)
    else:
        cx = x + w / 2
        cy = y + h / 2
        ax.text(cx, cy, text, ha="center", va="center", fontsize=fontsize, fontweight="bold" if bold_first else "normal",
                color="#111111", linespacing=1.28, zorder=4)

def draw_arrow(x1, y1, x2, y2, color="#333333"):
    ax.annotate("", xy=(x2, y2), xytext=(x1, y1),
                arrowprops=dict(arrowstyle="-|>,head_width=0.35,head_length=0.55", color=color, lw=1.2), zorder=2)

def draw_phase_bar(y, h, label, color="#1F4E78"):
    bar = patches.FancyBboxPatch((0.8, y), 3.6, h, boxstyle="round,pad=0.2,rounding_size=0.5",
                                 facecolor=color, edgecolor="none", zorder=3)
    ax.add_patch(bar)
    ax.text(2.6, y + h / 2, label, ha="center", va="center", rotation=90,
            color="white", fontsize=9.5, fontweight="bold", zorder=4)

# Title
ax.text(50, 98.2, "PRISMA-Style Identification, Linkage, Screening, and Adherence Flow Diagram",
        ha="center", va="center", fontsize=13.5, fontweight="bold", color="#111111")
ax.text(50, 95.6, "CPRD Approved Protocols (2015-2026) Linked to CPRD Bibliography, Europe PMC, OpenAlex, and EJE 2025 Scientometric Corpus",
        ha="center", va="center", fontsize=9.2, color="#444444", style="italic")

# Phase bars on left
draw_phase_bar(75.5, 17.5, "IDENTIFICATION", "#1F4E78")
draw_phase_bar(53.0, 19.5, "LINKAGE &\nCLEANING", "#2E6B9E")
draw_phase_bar(29.0, 21.0, "ELIGIBILITY &\nSCREENING", "#0072B2")
draw_phase_bar(4.5, 21.5, "INCLUDED &\nADHERENCE", "#006D5B")

# --- ROW 1: IDENTIFICATION (y=75.5 to 93) ---
draw_box(6.5, 76.5, 27.5, 15.5,
         "CPRD Approved Studies Portal\n(Live extraction: 2015 to 2026)\nTotal extracted: n = 3,433 (0 failed)\n• Approved protocols: n = 3,346\n• Feasibility studies: n = 87 (excluded)",
         fc="#EEF5FB", ec="#1F4E78")

draw_box(37.0, 76.5, 28.5, 15.5,
         "CPRD Bibliography Portal\n(Live extraction: 1988 to 2027)\nTotal extracted: n = 3,824 (0 failed)\n• Abstracts enriched: 3,734 (97.6%)\n• OA full-text XML: 1,821 (47.6%)",
         fc="#EEF5FB", ec="#1F4E78")

draw_box(68.5, 76.5, 30.0, 15.5,
         "External Discovery & Cross-Check\n• Europe PMC + OpenAlex across\n  2,585 unmatched protocols (100%)\n  -> 520 candidate hits evaluated\n• EJE 2025 MOESM2 (n = 3,779):\n  -> 26 candidate new pairs",
         fc="#F3F0FA", ec="#5E3C99")

# Arrows down from Row 1 to Row 2
draw_arrow(20.2, 76.5, 20.2, 70.5)
draw_arrow(51.2, 76.5, 51.2, 70.5)
draw_arrow(83.5, 76.5, 83.5, 70.5)

# --- ROW 2: LINKAGE & CLEANING (y=53 to 70.5) ---
draw_box(6.5, 54.0, 27.5, 16.5,
         "Eligible Approved Protocols\nn = 3,346 protocols\n(Feasibility studies excluded: n = 87)\n\nMature cohort (2015-2021): n = 1,782\nRecent cohort (2022-2026): n = 1,564",
         fc="#FFFFFF", ec="#2E6B9E")

draw_box(37.0, 54.0, 28.5, 16.5,
         "Internal Linkage & Tier 1B Repair\n• Initial internal pairs: n = 1,049\n• Removed Tier 1B cross-format ID\n  collisions (e.g. 20_177): -59 pairs\n• Cleaned baseline internal: n = 990\n• XML/regex recovered internal: +63",
         fc="#FFFFFF", ec="#2E6B9E")

draw_box(68.5, 54.0, 30.0, 16.5,
         "External & MOESM2 Filtering\n• EPMC/OpenAlex excluded: -112\n  (non-research, errata, posters, collisions)\n• EPMC/OpenAlex included: +341 pairs\n  (67 recovered internal merged at left)\n• MOESM2 false link excluded: -1\n• MOESM2 verified pairs added: +25",
         fc="#FFFFFF", ec="#5E3C99")

# Arrows into unified pool (Row 3)
draw_arrow(20.2, 54.0, 20.2, 46.5)
draw_arrow(51.2, 54.0, 42.0, 46.5)
draw_arrow(83.5, 54.0, 56.0, 46.5)

# --- ROW 3: ELIGIBILITY & SCREENING (y=29 to 46.5) ---
draw_box(6.5, 30.0, 27.5, 16.5,
         "Protocol-Level Coverage\n• Unlinked protocols: n = 2,245 (67.1%)\n  (archive lag, unpublished, or paywalled\n   without protocol ID in searchable text)\n• Linked to >=1 results paper:\n  n = 1,101 protocols (32.9% overall;\n  44.1%+ in mature 2015-2021)",
         fc="#FFF9F2", ec="#D55E00")

draw_box(37.0, 30.0, 30.5, 16.5,
         "Unified Linked Pairs Pool\nTotal linked protocol-paper pairs:\nn = 1,419\n• Internal (cleaned + recovered): 1,053\n• External (Europe PMC / OpenAlex): 341\n• EJE 2025 MOESM2 additions: 25",
         fc="#EEF5FB", ec="#0072B2")

draw_box(70.5, 30.0, 28.0, 16.5,
         "Non-Results Exclusions (-28 pairs)\nExcluded from primary adherence:\n• Published protocol papers\n• Letters, comments & editorials\n• Preprints (medRxiv)\n• Errata / feasibility pairs\n(Retained in sensitivity tables)",
         fc="#FDF2F2", ec="#B22222")

draw_arrow(67.5, 38.2, 70.5, 38.2, color="#B22222")
draw_arrow(52.2, 30.0, 52.2, 24.5)

# --- ROW 4: INCLUDED & FINAL ADHERENCE (y=4.5 to 24.5) ---
draw_box(6.5, 5.5, 42.0, 19.0,
         "Final Scored Empirical-Results Cohort\nn = 1,391 protocol-paper pairs (1,101 unique protocols)\n• OA full text: 1,130 (81.2%) | Abstract: 256 (18.4%) | Meta: 5\n• Multiplicity: 210 multi-paper protocols (2 to 5 papers each)\n\nPair-Level Six-Domain Adherence (0 pending):\n• Aligned: 105 (7.5%)    • Partially aligned: 1,071 (77.0%)\n• Discrepant: 158 (11.4%)  • Unverifiable: 57 (4.1%)",
         fc="#EBF7F3", ec="#006D5B", lw=1.6)

draw_box(51.5, 5.5, 47.0, 19.0,
         "Drift Separation, Union Sensitivity & Audit Quality\n• Separating preparatory/sub-studies (1,120; 80.5%) from true drift:\n  -> True protocol drift: 109 pairs (7.8% of all 1,391 pairs)\n• Protocol-level union sensitivity (n = 1,089 core protocols):\n  -> Multi-paper discrepancy drops from 27.9% (worst pair) to 4.5% (union)\n• Verification: Stratified linkage audit IPW precision 94.4% (n = 190);\n  external audit 100.0% (50/50); blinded adherence kappa = 0.802 (n = 83)",
         fc="#F3F0FA", ec="#5E3C99", lw=1.6)

draw_arrow(48.5, 15.0, 51.5, 15.0, color="#006D5B")

p_png = FIG_DIR / "fig_prisma_cprd_flow.png"
p_svg = FIG_DIR / "fig_prisma_cprd_flow.svg"
fig.savefig(p_png, dpi=300, bbox_inches="tight")
fig.savefig(p_svg, bbox_inches="tight")
plt.close(fig)
shutil.copy2(p_png, ART_DIR / "fig_prisma_cprd_flow.png")
print("Generated PRISMA flow diagram successfully.")
