# Protocol-to-Publication Linkage and Adherence Across CPRD Studies

> **Disclaimer: Preliminary AI-Assisted Analysis (Not Yet Verified by Human Reviewers)**  
> This repository presents an exploratory, automated feasibility study generated using AI-assisted extraction, linkage, and coding workflows. All linkage counts, domain classifications, and aggregate adherence figures have **not yet been independently verified by human epidemiologists** and should not be cited as peer-reviewed evidence or treated as an audit of any individual study, investigator, institution, or journal. Full confidential CPRD protocols and approved ISAC/RDG amendments are not publicly available.

This repository contains the reproducible extraction, enrichment, linkage, auditing, and protocol-adherence evaluation pipeline for Clinical Practice Research Datalink (CPRD) studies, comparing live approved protocols (`https://www.cprd.com/approved-studies`) against published literature (`https://www.cprd.com/bibliography`, Europe PMC, OpenAlex, and cross-checked against the 2025 *European Journal of Epidemiology* scientometric CPRD corpus, DOI `10.1007/s10654-025-01347-1`).

## Overview

We extracted the complete live archives of the CPRD Approved Studies portal (3,433 records, 2015 to 2026) and the CPRD Bibliography (3,824 records, 1988 to 2027), enriched bibliography entries via PubMed, Europe PMC, and CrossRef, scaled full-text protocol-identifier searches across Europe PMC and OpenAlex for all 2,585 unmatched approved protocols, and cross-checked our corpus against the 2025 *European Journal of Epidemiology* scientometric dataset (3,779 records).

After repairing cross-format protocol-identifier collisions and excluding non-results items (published study protocols, letters, comments, preprints, and errata), we linked **1,391 published empirical results papers** to **1,101 approved CPRD protocols** (32.9% of all 3,346 approved protocols; 44.1% or higher among mature 2015 to 2021 protocols). Open-access full text was available for **1,130 pairs (81.2%)**, abstracts for **256 (18.4%)**, and metadata only for **5 (0.4%)**.

Across six adherence domains (data linkages, study design and population, exposure, comparator, outcomes, and analytical methods):
- **Aligned**: 105 pairs (7.5%)
- **Partially aligned**: 1,071 pairs (77.0%)
- **Discrepant**: 158 pairs (11.4%), comprising **109 true protocol drift (7.8%)** and 49 discrepant methodological, software, or preparatory sub-studies
- **Unverifiable**: 57 pairs (4.1%)

Among multi-paper umbrella protocols (210 of 1,101 linked protocols produced 2 to 5 papers each), evaluating all papers jointly in a protocol-level union analysis reduced discrepancy from 27.9% (worst single paper) to 4.5% (7.9% across all protocols).

## PRISMA 2020 Flow Diagram

![PRISMA 2020 Flow Diagram](outputs/osf_bundle/figures/fig1_prisma_cprd_flow.png)

## How the Brummie Researcher Lab Was Used

![Brummie Researcher Lab CPRD Workflow Demo](outputs/figures/brummie_lab_cprd_demo.gif)

*20-second animated walkthrough of the workflow (full 720p MP4 also available at [`outputs/figures/brummie_lab_cprd_demo.mp4`](outputs/figures/brummie_lab_cprd_demo.mp4)).*

This exploratory project was built and orchestrated using the **Brummie Researcher Lab** ([illingani.co.uk](https://illingani.co.uk)), a multi-agent academic research workflow designed to pair specialist AI agents with structured epidemiological protocols, automated testing, and independent verification gates. Rather than relying on a single ad-hoc prompt, the study ran as a modular, test-driven research pipeline coordinated by a Principal Investigator (PI) agent directing specialist roles across extraction, literature enrichment, causal/statistical design, independent review, and scientific visualisation.

```mermaid
flowchart TD
    PI["Human Researcher & PI Coordinator (Scope, Ethics & Final Decisions)"]
    E1["Data Engineering & Extraction (Live CPRD Portals + PubMed/Europe PMC/OpenAlex)"]
    E2["Quantitative & Linkage Specialists (Tiered Cascade, Tier 1B Repair & Multiplicity)"]
    E3["Systematic Review & Adherence Coders (6-Domain Rubric & Drift Separation)"]
    QA1["Independent Blinded Reviewer & Peer-Reviewer #2 (n = 83 Kappa Audit + Cold-Start Rubric)"]
    QA2["Automated Verification Gate (109 Pytest Checks + 59 Locked Metric Reconciliations)"]
    FIG["Scientific Figure Designer (PRISMA 2020 & Okabe-Ito Publication Figures)"]
    HUM["Next Step: Human Epidemiologist Verification (Required Before Journal Submission)"]

    PI --> E1
    E1 --> E2
    E2 --> E3
    E3 --> QA1
    E2 --> QA2
    QA1 --> QA2
    QA2 --> FIG
    FIG --> HUM
```

### How each lab role contributed

| Research Stage | Brummie Researcher Lab Role | Concrete Output in This Repository |
| --- | --- | --- |
| Scoping & governance | Human Researcher + PI Coordinator + Lab Administrator | Defined research questions, enforced aggregate-only public privacy boundaries, and tracked verification gates |
| Portal scraping & enrichment | Quantitative Pipeline & Literature Specialists | Extracted 3,433 approved studies and 3,824 bibliography entries; enriched abstracts and OA full text via PubMed, Europe PMC, CrossRef, and OpenAlex (`src/cprd_adherence/scraper.py`, `enricher.py`, `external_search.py`) |
| Linkage & bias repair | Quantitative Statistician & Empirical Challenger | Built the tiered linkage cascade, identified and removed 59 Tier 1B zero-padding ID collisions, and ran stratified IPW precision/recall audits (`linkage.py`, `audit.py`) |
| Adherence & multiplicity | Public Health / Systematic Reviewer | Operationalised the six-domain rubric, separated preparatory sub-studies from protocol drift, and ran protocol-level union sensitivity analysis (`adherence.py`, `classification.py`) |
| Independent QA | Blinded Reviewer + Peer Reviewer ("Reviewer #2") | Performed blinded secondary coding (`n = 83`, kappa = 0.802), empirical challenge checks, and 109 automated pytest assertions (`tests/`) |
| Figures & reporting | Scientific Figure Designer & Academic Editor | Generated the PRISMA 2020 flow diagram and Okabe-Ito colourblind-safe figures (`outputs/figures/`) |

### What AI automated vs what still requires human judgement

The Brummie Researcher Lab automated the heavy engineering and meta-research scaffolding: scraping, API enrichment, regex protocol-ID extraction, collision auditing, unit testing, metric reconciliation, and reproducible figure generation. However, **automated coding is not a substitute for human epidemiological review**. Before any findings are submitted for peer-reviewed publication, human epidemiologists must independently adjudicate flagged protocol-paper pairs and interpret them alongside CPRD's confidential amendment process.

## Methods

### 1. Live Portal Extraction
Both live CPRD portals (`https://www.cprd.com/bibliography` and `https://www.cprd.com/approved-studies`) are Drupal Views sites protected by Cloudflare Managed Turnstile challenges. Every listing page and detail page was extracted via an authenticated headless browser session using same-origin fetch requests, serialised challenge recovery, triple response validation, and per-batch checkpointing (0 failed detail pages across 3,824 bibliography entries and 3,433 approved studies).

### 2. Literature Enrichment and Protocol-ID Parsing
All 3,824 CPRD Bibliography records were enriched via NCBI ID Converter, PubMed E-utilities, Europe PMC metadata and open-access full-text XML, NCBI PMC E-fetch, and CrossRef fallback, resolving abstracts for 3,734 entries (97.6%) and open-access full text for 1,821 entries (47.6%). Canonical ISAC and RDG protocol identifiers were extracted from titles, topics, abstracts, and full-text Methods and Ethics sections using expanded ISAC/RDG/MHRA regex rules with a 180-character proximity guard.

### 3. Bidirectional Linkage, Tier 1B Repair, and External Discovery
Internal linkage combined exact protocol-ID matches (Tier 1A), normalised protocol-ID matches (Tier 1B), high-confidence title and surname matches (Tier 2A), and title plus institutional/outcome overlap (Tier 2B), enforcing temporal plausibility. Auditing all 62 flagged Tier 1B pairs from CPRD's 2020 ISAC-to-RDG numbering transition removed 59 uncorroborated cross-format collisions while retaining 3 valid same-format amended pairs (0 uncorroborated collisions remaining). Full-text XML re-scanning recovered 63 additional internal pairs.

External searching across 100% of the 2,585 unmatched approved protocols via Europe PMC full text and OpenAlex added 341 verified original research pairs outside the CPRD Bibliography (100.0% precision on a 50-pair independent audit). Cross-checking against the 2025 *European Journal of Epidemiology* `MOESM2` dataset confirmed 94.0% overlap already captured and added 25 further verified and scored pairs (after excluding 1 false fuzzy link).

### 4. Six-Domain Adherence Rubric and Multiplicity Sensitivity
Non-results items (28 linked pairs) were excluded from the primary adherence denominator. All 1,391 empirical-results pairs were scored across six domains (D1 Data and Linkages, D2 Study Design and Population, D3 Exposure, D4 Comparator, D5 Outcomes, and D6 Analytical Methods). Blinded independent review (`n = 83`) achieved 85.5% exact agreement (unweighted kappa 0.802; quadratic-weighted kappa 0.847; 0 unresolved disagreements). Preparatory or methodological sub-studies were separated from true protocol drift, alongside a protocol-level union sensitivity analysis.

## Key Findings

### Discrepancies by Research Topic and Domain

![CPRD Protocol Discrepancies by Research Topic and Domain](outputs/osf_bundle/figures/fig3_discrepancies_by_research_topic.png)

Methods, Validation and Codelists (19.4%, 54/278) and Cancer and Oncology (18.1%, 41/227) show the highest overall discrepancy rates, driven primarily by outcomes (14.4% and 11.9%) and analytical methods (11.5% and 9.7%). Cancer and Oncology retains the highest true protocol drift rate across clinical areas, while most other clinical domains cluster closely around 6% to 9% true protocol drift.

## Important Methodological Caveat

This repository presents an exploratory, aggregate-level feasibility study of public-facing metadata and reporting transparency across CPRD portals. Full approved CPRD protocols and formal ISAC/RDG amendments are not publicly available, and multi-paper research programmes routinely slice aims across multiple publications. Accordingly, apparent differences between short public summaries and published papers do not indicate poor research practice or misconduct. To avoid unfair attribution to individual papers, investigators, institutions, or journals, all public outputs in this repository are strictly aggregate-level (code, PRISMA flow, linkage audit metrics, and clinical-topic summaries).

## Repository Structure

- `outputs/osf_bundle/`: Aggregate report summary (`OSF_Methods_and_Findings.md`), PRISMA + Research Topic figures (`figures/`), and aggregate flow/topic CSVs (`data/`).
- `outputs/tables/` & `outputs/figures/`: Aggregate summary tables and 300 DPI PNG/SVG figures (no individual paper ratings, investigator names, or institution/journal rankings).
- `src/` & `scripts/`: Python extraction, enrichment, linkage, adherence scoring, and plotting scripts.
- `tests/`: Automated verification suite (109 passing tests via `uv run pytest -v`).

## Note on Excluded Files

Raw scraped HTML/XML caches (`data/raw/`, ~2.1 GB), third-party *European Journal of Epidemiology* supplementary files (`data/external/`), and individual paper-level / investigator-level / institution-level / journal-level outputs (`private_local/`) are excluded via `.gitignore`.
