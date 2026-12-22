# Protocol-to-Publication Linkage and Adherence Across Clinical Practice Research Datalink (CPRD) Studies: Methods and Findings

## Overview

This study evaluates the completeness, bidirectional linkage, and protocol adherence of publicly available Clinical Practice Research Datalink (CPRD) research. We extracted the complete live archives of the CPRD Approved Studies portal (3,433 records, 2015 to 2026) and the CPRD Bibliography (3,824 records, 1988 to 2027), enriched bibliography entries via PubMed, Europe PMC, and CrossRef, scaled full-text protocol-identifier searches across Europe PMC and OpenAlex for all 2,585 unmatched approved protocols, and cross-checked our corpus against the 2025 *European Journal of Epidemiology* scientometric CPRD dataset (3,779 records).

After repairing cross-format protocol-identifier collisions and excluding non-results publications (published study protocols, letters, comments, preprints, and errata), we linked 1,391 published empirical results papers to 1,101 approved CPRD protocols (32.9% of all 3,346 approved protocols; 44.1% or higher among mature 2015 to 2021 protocols). Open-access full text was available for 1,130 of the 1,391 linked pairs (81.2%), abstracts for 256 (18.4%), and metadata only for 5 (0.4%). Across six adherence domains, 105 pairs (7.5%) were fully aligned, 1,071 (77.0%) were partially aligned, 158 (11.4%) were clearly discrepant, and 57 (4.1%) were unverifiable. Separating methodological, software, and preparatory sub-studies from genuine changes reduced true protocol drift to 109 pairs (7.8%). Among multi-paper umbrella protocols, evaluating all papers jointly in a protocol-level union analysis reduced discrepancy from 27.9% (worst single paper) to 4.5% (7.9% across all protocols).

## Methods

### 1. Live Portal Data Extraction

Both live CPRD portals (`https://www.cprd.com/bibliography` and `https://www.cprd.com/approved-studies`) are Drupal Views sites protected by Cloudflare Managed Turnstile challenges. We extracted every listing page and detail page using an authenticated headless browser session executing same-origin fetch requests with serialised challenge recovery, triple response validation (HTTP status, non-challenge HTML verification, and structured field extraction checks), and per-batch checkpointing to prevent data loss.

Extraction recovered 3,824 of 3,825 declared CPRD Bibliography entries across pages 0 to 76 (0 failed detail pages; the 1-record header difference reflects a Drupal index count artefact) spanning 1988 to 2027, and all 3,433 declared CPRD Approved Studies across 69 listing pages (0 failed detail pages) spanning 2015 to 2026. Approved Studies comprised 3,346 research protocols (97.5%) and 87 feasibility studies (2.5%), with feasibility studies excluded from primary protocol adherence evaluation.

### 2. Literature Enrichment and Protocol-Identifier Extraction

Because CPRD Bibliography entries omit abstracts and inconsistently record protocol identifiers, we enriched all 3,824 bibliography records deterministically through NCBI ID Converter (mapping DOIs to PMIDs and PMCIDs), PubMed E-utilities batch XML queries, Europe PMC core metadata and open-access full-text XML retrieval, NCBI PMC E-fetch, and CrossRef fallback. Title-and-year fallback searches required high normalised title similarity and narrow publication-year tolerance before acceptance (rejecting 2 low-similarity candidates). Enrichment supplied abstracts for 3,734 bibliography records (97.6%) and open-access full-text XML for 1,821 records (47.6%). Canonical ISAC and RDG protocol identifiers were parsed from titles, topic tags, abstracts, and full-text Methods and Ethics sections using expanded ISAC/RDG/MHRA regex patterns and a 180-character proximity guard to exclude unrelated ethics or grant numbers.

### 3. Bidirectional Linkage, Tier 1B Collision Repair, and External Discovery

Internal protocol-to-publication linkage used a many-to-many tiered cascade: Tier 1A exact protocol-identifier matches, Tier 1B normalised protocol-identifier matches, Tier 2A high-confidence title and investigator surname matches, and Tier 2B near-exact title matches corroborated by institutional or outcome overlap, enforcing temporal plausibility (excluding papers published more than one year before protocol approval). During quality auditing, we identified a systematic cross-format collision hazard in Tier 1B arising from CPRD's 2020 transition from ISAC numbering (such as `20_177`) to RDG zero-padded numbering (such as `20_000177`). Auditing all 62 flagged Tier 1B pairs removed 59 uncorroborated cross-format collisions while retaining 3 valid same-format amended pairs, leaving 0 uncorroborated collisions. Full-text XML re-scanning without field-length truncation recovered 63 additional internal pairs.

To capture published CPRD studies missing from the CPRD Bibliography, we scaled dual-source external searching across 100% of the 2,585 unmatched approved protocols using the Europe PMC full-text REST API (querying exact protocol IDs paired with CPRD, ISAC, or RDG terms) and OpenAlex. Of 520 candidate external hits evaluated, 341 verified original research pairs outside the CPRD Bibliography were included, 67 recovered internal hits were merged, and 112 non-research or invalid hits (errata, poster supplements, dissertations, cross-format collisions, or temporal mismatches) were excluded with logged reasons. Independent verification on a stratified sample of 50 external matches confirmed 100.0% precision (50/50).

Finally, we cross-checked our unified dataset against `10654_2025_1347_MOESM2_ESM.csv` (3,779 CPRD publications from 1988 to 2024 in the 2025 *European Journal of Epidemiology* scientometric study), confirming 94.0% overlap already captured and identifying 26 candidate additional links. After enriching all 26 via Europe PMC and inspecting protocol-paper packets, 1 false fuzzy link (GLP-1 RA suicide protocol vs skin cancer paper) was removed and 25 verified pairs were scored and integrated.

### 4. Non-Results Classification, Six-Domain Adherence Rubric, and Multiplicity Analysis

All 3,824 bibliography records were classified by publication content type (3,724 original research articles, 42 published protocol papers, 30 letters/comments/editorials, 24 HTA/NIHR reports, 2 medRxiv preprints, and 2 errata). Excluding 28 non-results linked pairs left 1,391 empirical-results pairs (1,366 from the core pipeline plus 25 verified `MOESM2` additions) across 1,101 approved protocols.

Each linked pair was scored across six domains: D1 Data Source and Linkages, D2 Study Design and Population, D3 Exposure or Intervention, D4 Comparator or Control, D5 Outcomes, and D6 Analytical and Statistical Methods. Domains were rated strictly as aligned, partially aligned, discrepant, or unverifiable, with overall pair adherence derived deterministically. Blinded independent secondary review on a stratified sample of 83 pairs achieved 85.5% exact agreement (unweighted Cohen's kappa 0.802; quadratic-weighted kappa 0.847; 0 unresolved disagreements). To account for multi-paper umbrella protocols (210 of 1,101 linked protocols produced 2 to 5 papers each), we separated preparatory, software, or methodological sub-studies from true protocol drift and conducted a protocol-level union sensitivity analysis evaluating whether all papers linked to a protocol fulfilled its approved objectives jointly.

## Findings

### Cohort Flow and Linkage Coverage

![Figure 1. PRISMA-style identification, linkage, screening, and adherence flow diagram](figures/fig1_prisma_cprd_flow.png)

Figure 1. PRISMA-style identification, linkage, screening, and adherence flow diagram across CPRD portals, Europe PMC, OpenAlex, and the 2025 EJE scientometric corpus.

| Stage or Metric | Count / Value | Context |
| --- | --- | --- |
| CPRD Approved Studies extracted | 3,433 (3,346 protocols; 87 feasibility) | 2015 to 2026; 0 failed detail pages |
| CPRD Bibliography extracted | 3,824 (3,734 abstracts; 1,821 OA XML) | 1988 to 2027; 0 failed detail pages |
| External unmatched protocols searched | 2,585 / 2,585 (100.0%) | Europe PMC full text + OpenAlex |
| Final scored empirical-results pairs | 1,391 pairs (1,101 unique protocols) | 1,130 (81.2%) OA full text; 256 (18.4%) abstract |
| Mature 2015 to 2021 protocol linkage | 785 / 1,782 (44.1% core; >44% with MOESM2) | Median publication lag 2.0 years (IQR 1.0 to 3.0) |
| Stratified linkage audit (n = 190) | IPW Precision 94.4%; IPW Recall 57.6% | External audit precision 100.0% (50/50) |
| Blinded adherence review (n = 83) | 85.5% exact agreement | Unweighted kappa 0.802; weighted kappa 0.847 |

### Overall Adherence, True Protocol Drift, and Multiplicity

Across all 1,391 fully scored empirical-results pairs (0 pending):

- Aligned: 105 pairs (7.5%)
- Partially aligned: 1,071 pairs (77.0%)
- Discrepant: 158 pairs (11.4%), comprising 109 true protocol drift (7.8%) and 49 discrepant preparatory, software, or methodological sub-studies
- Unverifiable: 57 pairs (4.1%)

At the protocol level across the core 1,089 linked protocols (201 multi-paper protocols), unadjusted worst-pair discrepancy was 12.2% (133/1,089), drift-adjusted true protocol drift was 9.2% (100/1,089), and union adherence discrepancy was 7.9% (86/1,089). Among the 201 multi-paper protocols specifically, evaluating papers jointly in a union analysis reduced discrepancy from 27.9% (56/201 worst pair) to 4.5% (9/201).

### Discrepancies by Research Topic and Domain

![Figure 2. CPRD protocol discrepancies by research topic and domain](figures/fig3_discrepancies_by_research_topic.png)

Figure 2. Overall discrepancy rates, true protocol drift rates, and six-domain discrepancy heatmap across 12 clinical and methodological research topics (n = 1,391).

Methods, Validation and Codelists (19.4%, 54/278) and Cancer and Oncology (18.1%, 41/227) exhibit the highest overall discrepancy rates, driven primarily by outcomes (14.4% and 11.9%) and analytical methods (11.5% and 9.7%). Whereas much of the discrepancy in methodological papers reflects preparatory sub-studies, Cancer and Oncology retains the highest true protocol drift rate across all clinical areas. Most other clinical domains cluster closely around 6% to 9% true protocol drift.

## Limitations and Transparency Recommendations

Three structural gaps constrain automated CPRD protocol surveillance: the online Approved Studies archive begins in July 2015 (excluding earlier approvals), CPRD Bibliography entries omit abstracts and inconsistently record protocol identifiers, and subscription-only articles without open-access full text limit granular verification of comparators, secondary outcomes, and analytical models. Mandating structured ISAC/RDG protocol IDs on all CPRD Bibliography submissions, requiring structured primary outcome fields on Approved Studies summaries, and cross-linking published DOIs back to protocol registry pages would substantially strengthen transparency and auditability across UK electronic health record research.

## Open Data and Reproducibility

All accompanying datasets (`master_linked_pairs.csv`, `master_linked_pairs_data_dictionary.csv`, `protocol_union_adherence.csv`, `cohort_flow_reconciliation.csv`, and stratified breakdown CSVs) and vector figures (300 DPI PNG and SVG) are bundled in this OSF archive.
