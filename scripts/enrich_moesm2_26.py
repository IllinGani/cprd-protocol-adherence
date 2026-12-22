#!/usr/bin/env python3
"""Fetch Europe PMC metadata/abstracts/OA full text for the 26 newly added MOESM2 pairs and build scoring packets."""

import csv
import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

BASE = Path("/Users/simple/teamwork_projects/cprd_protocol_adherence")
PROC = BASE / "data/processed"
TAB = BASE / "outputs/tables"

app_by_ref = {}
with open(PROC / "cprd_approved_studies.csv", newline="", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        app_by_ref[r["study_reference_id"].strip()] = r

moesm2_rows = list(csv.DictReader(open(TAB / "scientometric_moesm2_added_links.csv", newline="", encoding="utf-8-sig")))


def fetch_epmc_meta(doi, title):
    queries = []
    if doi:
        queries.append(f'DOI:"{doi}"')
    if title:
        clean_t = re.sub(r'["()]', " ", title).strip()
        queries.append(f'TITLE:"{clean_t}"')
    for q in queries:
        url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + urllib.parse.urlencode({
            "query": q, "format": "json", "resultType": "core", "pageSize": "3"
        })
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "CPRD-Adherence-MOESM2/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            hits = data.get("resultList", {}).get("result", [])
            if hits:
                return hits[0]
        except Exception:
            pass
    return None


def fetch_epmc_xml_methods(pmcid):
    if not pmcid:
        return ""
    url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "CPRD-Adherence-MOESM2/1.0"})
        with urllib.request.urlopen(req, timeout=25) as resp:
            xml_txt = resp.read().decode("utf-8", errors="ignore")
        root = ET.fromstring(xml_txt)
        parts = []
        for sec in root.iter("sec"):
            t_el = sec.find("title")
            sec_title = "".join(t_el.itertext()).strip().lower() if t_el is not None else ""
            if any(k in sec_title for k in ["method", "design", "data", "population", "cohort", "outcome", "exposure", "statist", "ethic", "result"]):
                txt = re.sub(r"\s+", " ", "".join(sec.itertext())).strip()
                parts.append(f"[{sec_title.upper()}] {txt[:1800]}")
        return "\n".join(parts)[:6500]
    except Exception:
        return ""


# Cache by DOI/title so papers linked to multiple protocols are only fetched once
cache = {}
packets = []
for row in moesm2_rows:
    doi = (row.get("doi") or "").strip()
    title = (row.get("publication_title") or "").strip()
    ckey = doi or title.lower()
    if ckey not in cache:
        meta = fetch_epmc_meta(doi, title)
        pmid = str(meta.get("pmid") or "").strip() if meta else ""
        pmcid = str(meta.get("pmcid") or "").strip() if meta else ""
        abstract = re.sub(r"<[^>]+>", " ", (meta.get("abstractText") or "")).strip() if meta else ""
        abstract = re.sub(r"\s+", " ", abstract)
        fulltext = fetch_epmc_xml_methods(pmcid) if pmcid else ""
        cache[ckey] = {"pmid": pmid, "pmcid": pmcid, "abstract": abstract, "fulltext": fulltext}
        time.sleep(0.15)

    info = cache[ckey]
    app = app_by_ref.get(row["protocol_id"].strip()) or {}
    ev_depth = "full_text_oa" if info["fulltext"] else ("abstract_only" if info["abstract"] else "metadata_only")

    packets.append({
        "pair_id": row["pair_id"],
        "protocol_id": row["protocol_id"],
        "approval_year": row["approval_year"],
        "protocol_title": row["protocol_title"],
        "protocol_linkages": (app.get("linkages") or "").strip(),
        "protocol_health_outcomes": (app.get("health_outcomes") or "").strip(),
        "protocol_lay_summary": (app.get("lay_summary") or "").strip()[:1500],
        "protocol_technical_summary": (app.get("technical_summary") or "").strip()[:2500],
        "publication_year": row["publication_year"],
        "publication_title": title,
        "journal": row["journal"],
        "doi": doi,
        "pmid": info["pmid"],
        "pmcid": info["pmcid"],
        "evidence_depth": ev_depth,
        "abstract": info["abstract"][:2500],
        "fulltext_excerpt": info["fulltext"][:4500],
    })

out_json = PROC / "moesm2_26_adherence_packets.json"
out_json.write_text(json.dumps(packets, indent=2, ensure_ascii=False), encoding="utf-8")

from collections import Counter
print("Built packets:", len(packets))
print("Evidence depth:", Counter(p["evidence_depth"] for p in packets))
for p in packets:
    print(f"  {p['pair_id']} | {p['protocol_id']} | {p['evidence_depth']:13s} | PMID:{p['pmid']:8s} | PMCID:{p['pmcid']:10s} | {p['publication_title'][:60]}")
