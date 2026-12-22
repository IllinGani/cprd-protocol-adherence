#!/usr/bin/env python3
"""Pilot test: query Europe PMC full-text API for 50 randomly sampled unmatched 2015-2021 CPRD protocols."""

import csv
import json
import random
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE = Path("/Users/simple/teamwork_projects/cprd_protocol_adherence")
PROC = BASE / "data/processed"
OUT = BASE / "outputs/tables/pilot_external_epmc_50.csv"

# Load linked protocol slugs/refs
linked_refs = set()
linked_slugs = set()
with open(PROC / "linkage_pairs.csv", newline="", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        linked_refs.add(r["study_reference_id"].strip())
        linked_slugs.add(r["study_slug"].strip())

# Load all CPRD bibliography DOIs, PMIDs, and normalised titles to distinguish inside vs outside CPRD Bibliography
bib_dois = set()
bib_pmids = set()
bib_titles = set()
def norm_title(t):
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()

with open(PROC / "cprd_bibliography.csv", newline="", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        d = (r.get("doi") or "").strip().lower()
        if d:
            bib_dois.add(d)
        p = (r.get("pmid") or "").strip()
        if p:
            bib_pmids.add(p)
        nt = norm_title(r.get("title") or "")
        if nt:
            bib_titles.add(nt)

# Also include enriched PMIDs/DOIs from bibliography_enriched.csv
with open(PROC / "bibliography_enriched.csv", newline="", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        d = (r.get("doi") or "").strip().lower()
        if d:
            bib_dois.add(d)
        p = (r.get("pmid") or "").strip()
        if p:
            bib_pmids.add(p)

# Collect unmatched 2015-2021 approved protocols
unmatched = []
with open(PROC / "cprd_approved_studies.csv", newline="", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        if (r.get("study_type") or "").strip().lower() != "protocol":
            continue
        yr_s = (r.get("approval_year") or "").strip()
        if not yr_s.isdigit():
            continue
        yr = int(yr_s)
        if not (2015 <= yr <= 2021):
            continue
        ref = (r.get("study_reference_id") or "").strip()
        slug = (r.get("study_slug") or "").strip()
        if not ref or ref in linked_refs or slug in linked_slugs:
            continue
        unmatched.append(r)

random.seed(42)
sample = random.sample(unmatched, min(50, len(unmatched)))
print(f"Total unmatched 2015-2021 approved protocols: {len(unmatched)}; sampled: {len(sample)}")

results = []
found_protocols_any = 0
found_protocols_outside = 0
found_protocols_inside = 0
total_hits_outside = 0
total_hits_inside = 0

for idx, proto in enumerate(sample, 1):
    ref = proto["study_reference_id"].strip()
    app_yr = int(proto["approval_year"])
    # Query exact protocol reference ID with CPRD/ISAC/RDG context in Europe PMC full text
    q = f'"{ref}" AND ("CPRD" OR "Clinical Practice Research Datalink" OR "ISAC" OR "RDG")'
    url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + urllib.parse.urlencode({
        "query": q,
        "format": "json",
        "resultType": "core",
        "pageSize": "10",
    })
    req = urllib.request.Request(url, headers={"User-Agent": "CPRD-Adherence-Pilot/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    hits = data.get("resultList", {}).get("result", [])
    valid_hits = []
    for h in hits:
        py = str(h.get("pubYear") or "").strip()
        if py.isdigit() and int(py) < app_yr - 1:
            continue
        doi = (h.get("doi") or "").strip().lower()
        pmid = str(h.get("pmid") or "").strip()
        pmcid = str(h.get("pmcid") or "").strip()
        title = (h.get("title") or "").strip()
        journal = (h.get("journalInfo", {}).get("journal", {}).get("title") or h.get("bookOrReportDetails", {}).get("publisher") or "").strip()
        in_bib = (doi and doi in bib_dois) or (pmid and pmid in bib_pmids) or (norm_title(title) in bib_titles)
        valid_hits.append({
            "pub_year": py,
            "pmid": pmid,
            "pmcid": pmcid,
            "doi": doi,
            "journal": journal,
            "title": title,
            "in_cprd_bibliography": "Yes" if in_bib else "No",
        })

    if valid_hits:
        found_protocols_any += 1
        has_out = any(h["in_cprd_bibliography"] == "No" for h in valid_hits)
        has_in = any(h["in_cprd_bibliography"] == "Yes" for h in valid_hits)
        if has_out:
            found_protocols_outside += 1
        if has_in:
            found_protocols_inside += 1
        for h in valid_hits:
            if h["in_cprd_bibliography"] == "No":
                total_hits_outside += 1
            else:
                total_hits_inside += 1
            results.append({
                "protocol_id": ref,
                "approval_year": app_yr,
                "protocol_title": (proto.get("title") or "").strip(),
                "chief_investigator": (proto.get("chief_investigator") or "").strip(),
                "epmc_hit_count": len(valid_hits),
                **h,
            })
    else:
        results.append({
            "protocol_id": ref,
            "approval_year": app_yr,
            "protocol_title": (proto.get("title") or "").strip(),
            "chief_investigator": (proto.get("chief_investigator") or "").strip(),
            "epmc_hit_count": 0,
            "pub_year": "",
            "pmid": "",
            "pmcid": "",
            "doi": "",
            "journal": "",
            "title": "",
            "in_cprd_bibliography": "",
        })
    time.sleep(0.12)

with open(OUT, "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=list(results[0].keys()))
    w.writeheader()
    w.writerows(results)

print(f"\nPilot summary (n = {len(sample)} unmatched 2015-2021 protocols):")
print(f"  Protocols with >=1 Europe PMC full-text hit: {found_protocols_any}/{len(sample)} ({found_protocols_any/len(sample)*100:.1f}%)")
print(f"  Protocols with >=1 hit OUTSIDE CPRD Bibliography: {found_protocols_outside}/{len(sample)} ({found_protocols_outside/len(sample)*100:.1f}%)")
print(f"  Protocols with >=1 hit ALREADY IN CPRD Bibliography (missed internal link): {found_protocols_inside}/{len(sample)} ({found_protocols_inside/len(sample)*100:.1f}%)")
print(f"  Total papers found: {total_hits_outside + total_hits_inside} ({total_hits_outside} outside CPRD Bibliography, {total_hits_inside} inside)")

print("\nPapers found OUTSIDE CPRD Bibliography:")
for r in results:
    if r["in_cprd_bibliography"] == "No":
        print(f"  {r['protocol_id']} ({r['approval_year']}) -> {r['pub_year']} | {r['journal']} | PMID:{r['pmid']} | {r['title'][:85]}")

