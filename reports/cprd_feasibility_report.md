# Feasibility of Linking CPRD Approved Studies to Published Literature and Evaluating Protocol Adherence

## Executive Summary

This feasibility assessment evaluates whether publicly available Clinical Practice Research Datalink (CPRD) records can be extracted completely, linked bidirectionally between approved research protocols and peer-reviewed publications, and appraised systematically for protocol adherence. Across the live portals, 3,824 of 3,825 declared CPRD Bibliography entries (100.0%) and 3,433 of 3,433 declared Approved Studies (100.0%) were extracted successfully. Approved Studies comprised 3,346 protocols (97.5%) and 87 feasibility studies (2.5%). External literature enrichment resolved publication abstracts for 3,734 bibliography records (97.6%) and Open Access full-text XML for 1,821 records (47.6%).

Applying a deterministic protocol-identifier and probabilistic investigator-title cascade identified 1,394 accepted protocol-to-publication links, connecting 1,089 approved studies (31.7%) and 1,030 bibliography entries (26.9%). Because the online Approved Studies archive begins in 2015 while bibliography entries span 1988 to 2027, stratification by temporal eligibility is essential: 785 mature protocols approved from 2015 to 2021 (44.1%) linked to a publication, with a median publication lag of 2.0 years (IQR 2.0 to 3.0; range -1.0 to 9.0). Across 1,366 linked protocol pairs evaluated under a six-domain adherence rubric, 104 (7.6%) were classified as aligned, 1,055 (77.2%) as partially aligned, 150 (11.0%) as discrepant, and 57 (4.2%) as unverifiable.

## Methods

### Data Extraction and Literature Enrichment

Both CPRD portals use Drupal Views protected by Cloudflare Managed Turnstile challenges. Extraction executed inside an authenticated headless browser context using same-origin fetch calls with serialised challenge recovery, triple response validation, and per-batch checkpointing. Declared header counts, unique detail URLs, fetch failures, and field-level missingness were logged in an extraction manifest. Because CPRD Bibliography entries omit abstracts, records were enriched deterministically via PubMed E-utilities batch XML queries, Europe PMC core metadata and Open Access full-text XML retrieval, and CrossRef fallback for remaining DOI records. Title-and-year fallback searches required high normalised title similarity and narrow publication-year tolerance before acceptance.

### Bidirectional Linkage Cascade and Stratified Audit

Canonical CPRD Independent Scientific Advisory Committee and Research Data Governance protocol identifiers were extracted from bibliography titles, topic keywords, enriched abstracts, and Open Access Methods and Ethics sections, applying proximity guards to exclude unrelated ethics or grant identifiers. Accepted pairs in the many-to-many linkage cascade comprised Tier 1A exact identifier matches, Tier 1B normalised base or zero-padded identifier matches, Tier 2A high-confidence title and investigator surname matches, and Tier 2B near-exact title matches corroborated by institutional or clinical outcome overlap. All Tier 1 and Tier 2 links enforced temporal plausibility so publications predating protocol approval by more than one year were excluded. Borderline Tier 3 candidates were retained separately and excluded from linked counts. A stratified audit sample spanning Tier 1 matches (Stratum A), Tier 2 matches (Stratum B), unmatched 2015 to 2022 approved studies (Stratum C), and unmatched bibliography records from 2016 onwards (Stratum D) was adjudicated independently to derive Wilson 95% confidence intervals and inverse-probability-weighted overall precision and recall.

### Six-Domain Adherence Rubric and Independent Review

Protocol-to-publication consistency was appraised across six domains: D1 Data Source and Linkages, D2 Study Design and Population, D3 Exposure or Intervention, D4 Comparator or Control, D5 Outcomes, and D6 Analytical and Statistical Methods. Each domain was scored strictly as aligned, partially aligned, discrepant, or unverifiable, with overall pair adherence derived deterministically according to domain discrepancy and evaluability rules. Primary adherence estimates were restricted to approved protocols, with linked feasibility studies analysed separately as an exploratory subset. A stratified subset of protocol pairs underwent blinded independent secondary review stripped of primary labels, enabling computation of percent agreement, unweighted Cohen's kappa, quadratic weighted kappa, and formal adjudication.

## Findings

### Results: Extraction and Coverage

Portal extraction recovered 3,824 of 3,825 declared bibliography records (100.0%) spanning 1988 to 2027, and 3,433 of 3,433 declared approved studies (100.0%) spanning 2015 to 2026. Within approved studies, 3,346 records (97.5%) were classified as protocols and 87 (2.5%) as feasibility studies. Detail-page retrieval succeeded for 3,824 bibliography records (0 failed) and 3,433 approved studies (0 failed). Explicit health outcomes were missing on 199 approved studies (5.8%), reflecting structural schema omissions in early archive entries. Literature enrichment supplied abstracts for 3,734 bibliography entries (97.6%) and Open Access full-text XML for 1,821 entries (47.6%), while rejecting 2 uncertain title-year fallback candidates.

Table 1. Extraction and literature enrichment coverage across CPRD portals.

| Source or Dataset | Denominator | Extracted / Resolved | Coverage | Year Span |
| --- | --- | --- | --- | --- |
| CPRD Bibliography | 3,825 | 3,824 | 100.0% | 1988 to 2027 |
| CPRD Approved Studies (all) | 3,433 | 3,433 | 100.0% | 2015 to 2026 |
| Approved Protocols | 3,346 | 3,346 | 97.5% | 2015 to 2026 |
| Approved Feasibility Studies | 87 | 87 | 2.5% | 2015 to 2026 |
| Bibliography with Enriched Abstract | 3,824 | 3,734 | 97.6% | 1988 to 2027 |
| Bibliography with OA Full Text | 3,824 | 1,821 | 47.6% | 1988 to 2027 |

![Figure 1](../outputs/figures/fig1_temporal_coverage.png)

Figure 1. Annual volume of CPRD Bibliography publications and Approved Studies alongside approved-study publication linkage rate by approval year.

### Results: Protocol-to-Publication Linkage and Audit Accuracy

The matching cascade produced 1,394 accepted linked pairs, comprising 967 Tier 1A exact identifier links (69.4%), 272 Tier 1B normalised identifier links (19.5%), 154 Tier 2A title-and-author links (11.0%), and 1 Tier 2B title-and-context links (0.1%), while isolating 5,686 borderline Tier 3 candidates outside accepted links. Overall, 1,089 approved studies (31.7%) linked to at least one publication, including 1,089 protocols (32.5%) and 0 feasibility studies (0.0%). Among mature protocols approved from 2015 to 2021, 785 (44.1%) were linked, compared with 289 (31.1%) in 2022 to 2024 and 15 (2.4%) in 2025 to 2026. Bidirectionally, 1,030 bibliography publications (26.9%) linked to an approved study, rising to 907 (38.2%) within the primary 2015 to 2024 linkage window. Minimum protocol-to-publication lag across linked protocols had a median of 2.0 years (IQR 2.0 to 3.0; range -1.0 to 9.0), while pair-level lag across all accepted pairs had a median of 3.0 years (IQR 2.0 to 4.0; range -1.0 to 9.0).

Independent audit adjudication of 190 stratified records yielded an inverse-probability-weighted overall linkage precision of 94.4% (95% CI 88.2% to 99.3%) and an inverse-probability-weighted overall recall of 57.6% (95% CI 51.7% to 64.5%). Across individual strata, the false-positive rate was 5.0% (95% CI 1.4% to 16.5%) for Tier 1 protocol-identifier matches in Stratum A and 8.3% (95% CI 3.3% to 19.6%) for Tier 2 probabilistic matches in Stratum B. False-negative rates among unmatched records were 33.3% (95% CI 21.7% to 47.5%) for mature approved studies in Stratum C and 42.9% (95% CI 30.0% to 56.7%) for eligible recent bibliography publications in Stratum D.

Table 2. Bidirectional linkage coverage stratified by study type and temporal eligibility.

| Cohort and Temporal Stratum | Total Records | Linked Records | Linkage Rate |
| --- | --- | --- | --- |
| Approved Studies (all) | 3,433 | 1,089 | 31.7% |
| Approved Protocols (all years) | 3,346 | 1,089 | 32.5% |
| Approved Protocols (2015 to 2021) | 1,782 | 785 | 44.1% |
| Approved Protocols (2022 to 2024) | 930 | 289 | 31.1% |
| Approved Protocols (2025 to 2026) | 634 | 15 | 2.4% |
| Approved Feasibility Studies | 87 | 0 | 0.0% |
| CPRD Bibliography (all years) | 3,824 | 1,030 | 26.9% |
| CPRD Bibliography (prior to 2015) | 1,271 | 0 | 0.0% |
| CPRD Bibliography (2015 to 2024) | 2,377 | 907 | 38.2% |
| CPRD Bibliography (2025 to 2027) | 176 | 123 | 69.9% |

![Figure 2](../outputs/figures/fig2_linkage_funnel.png)

Figure 2. Pipeline extraction, enrichment, and linkage tier yield alongside stratified audit precision, recall, and error rates with 95% confidence intervals.

Table 3. Stratified linkage audit error rates and inverse-probability-weighted accuracy.

| Audit Stratum or Summary Metric | Sample Size | Events / Method | Estimate (95% CI) |
| --- | --- | --- | --- |
| Stratum A (Tier 1 FP rate) | 40 | 2 | 5.0% (95% CI 1.4% to 16.5%) |
| Stratum B (Tier 2 FP rate) | 48 | 4 | 8.3% (95% CI 3.3% to 19.6%) |
| Stratum C (Mature protocol FN rate) | 48 | 16 | 33.3% (95% CI 21.7% to 47.5%) |
| Stratum D (Eligible bibliography FN rate) | 49 | 21 | 42.9% (95% CI 30.0% to 56.7%) |
| IPW Overall Precision | 190 | Weighted | 94.4% (95% CI 88.2% to 99.3%) |
| IPW Overall Recall | 190 | Weighted | 57.6% (95% CI 51.7% to 64.5%) |

### Results: Protocol Adherence and Inter-Rater Agreement

Adherence evaluation covered 1,366 primary protocol pairs and 0 exploratory feasibility study pairs. Within primary protocol pairs, 1,125 (82.4%) had Open Access full-text methods evidence, 236 (17.3%) had abstract-only evidence, and 5 (0.4%) had metadata-only records. Across all primary protocol pairs, overall adherence was aligned in 104 (7.6%), partially aligned in 1,055 (77.2%), discrepant in 150 (11.0%), and unverifiable in 57 (4.2%). Excluding unverifiable pairs, evaluable protocol adherence reached 7.9% aligned, 80.6% partially aligned, and 11.5% discrepant. Within the exploratory feasibility study subset, 0 pairs (0.0%) were aligned and 0 (0.0%) were discrepant.

Blinded secondary review of 83 protocol-publication pairs demonstrated 85.5% overall exact agreement, with an unweighted Cohen's kappa of 0.802 and a quadratic weighted kappa of 0.847 across evaluable ordinal categories.

Table 4. Six-domain and overall adherence distribution among linked approved protocols.

| Rubric Domain | Aligned | Partially Aligned | Discrepant | Unverifiable | Cohen kappa |
| --- | --- | --- | --- | --- | --- |
| D1. Data Source and Linkages | 522 (38.2%) | 735 (53.8%) | 10 (0.7%) | 99 (7.2%) | 0.892 |
| D2. Study Design and Population | 568 (41.6%) | 689 (50.4%) | 44 (3.2%) | 65 (4.8%) | 0.811 |
| D3. Exposure or Intervention | 853 (62.4%) | 383 (28.0%) | 67 (4.9%) | 63 (4.6%) | 0.886 |
| D4. Comparator or Control | 1041 (76.2%) | 179 (13.1%) | 74 (5.4%) | 72 (5.3%) | 0.935 |
| D5. Outcomes | 392 (28.7%) | 819 (60.0%) | 88 (6.4%) | 67 (4.9%) | 0.865 |
| D6. Analytical and Statistical Methods | 601 (44.0%) | 567 (41.5%) | 71 (5.2%) | 127 (9.3%) | 0.757 |
| Overall Pair Adherence | 104 (7.6%) | 1055 (77.2%) | 150 (11.0%) | 57 (4.2%) | 0.802 |

![Figure 3](../outputs/figures/fig3_adherence_breakdown.png)

Figure 3. Six-domain and overall protocol adherence ratings among linked approved protocols stratified by publication evidence depth.

### Results: Tier 1B Repair, External Discovery, and Cohort Reconciliation

Repairing zero-padding identifier collisions removed 59 uncorroborated cross-format Tier 1B pairs. Expanding identifier context windows and scanning full-body XML recovered 63 internal bibliography links, while scaled Europe PMC and OpenAlex searches across 2,585 unmatched protocols added 341 external results pairs outside the CPRD Bibliography and filtered 78 external non-research hits. Deterministic content classification across 3,824 bibliography items separated empirical results publications from non-results items, excluding 28 non-results or feasibility pairs from primary adherence denominators. Independent verification of 50 newly discovered external matches confirmed 100.0% (95% CI 92.9% to 100.0%) protocol-ID grounding accuracy.

Table 5. Sensitivity of protocol linkage and adherence across denominator and temporal definitions.

| Cohort Definition | Linked / Total Protocols | Linkage Rate (95% CI) | Scored Pairs | Discrepant (%) |
| --- | --- | --- | --- | --- |
| results_publications | 1,089 / 3,346 | 32.5% (31.0% to 34.2%) | 1,366 | 150 (11.0%) |
| original_research_only | 1,082 / 3,346 | 32.3% (30.8% to 33.9%) | 1,353 | 149 (11.0%) |
| all_linked_items | 1,099 / 3,346 | 32.8% (31.3% to 34.5%) | 1,394 | 155 (11.1%) |
| internal_only_results | 812 / 3,346 | 24.3% (22.8% to 25.7%) | 1,025 | 99 (9.7%) |
| internal_existing_only_results | 755 / 3,346 | 22.6% (21.2% to 24.0%) | 962 | 96 (10.0%) |
| internal_plus_external_results | 1,089 / 3,346 | 32.5% (31.0% to 34.2%) | 1,366 | 150 (11.0%) |
| mature_2015_2021 | 785 / 1,782 | 44.1% (41.8% to 46.4%) | 1,013 | 105 (10.4%) |
| mature_2015_2022 | 895 / 2,079 | 43.0% (40.9% to 45.2%) | 1,145 | 127 (11.1%) |

![Figure 9](../outputs/figures/fig9_cohort_flow_and_external_yield.png)

Figure 9. Cohort flow reconciliation and non-results item classification across internal and external sources.

### Results: Multiplicity-Aware Protocol Union and Drift Adjustment

Primary adherence pairs mapped to 1,089 unique approved protocols, of which 201 (18.5%) had two or more linked results publications. Under unadjusted worst-pair aggregation, 133 protocols (12.2%) were discrepant. Under protocol-level domain union, 108 protocols (9.9%) were aligned, 846 (77.7%) were partially aligned, and 86 (7.9%) were discrepant. Separating preparatory or sub-studies from true protocol drift classified 1,098 pairs (80.4%) as preparatory or sub-studies and 107 pairs (7.8%) as true protocol drift, yielding 100 protocols (9.2%) with true protocol drift.

Table 6. Multiplicity and drift-adjustment sensitivity across pair-level and protocol-level units.

| Analytical Unit | Units (n) | Aligned (%) | Partially Aligned / Sub-study (%) | Discrepant / True Drift (%) |
| --- | --- | --- | --- | --- |
| pair_level_unadjusted (all) | 1,366 | 104 (7.6%) | 1,055 (77.2%) | 150 (11.0%) |
| pair_level_drift_adjusted (all) | 1,366 | 104 (7.6%) | 1,098 (80.4%) | 107 (7.8%) |
| protocol_union (all) | 1,089 | 108 (9.9%) | 846 (77.7%) | 86 (7.9%) |
| protocol_worst_pair (all) | 1,089 | 93 (8.5%) | 814 (74.7%) | 133 (12.2%) |
| protocol_drift_adjusted (all) | 1,089 | 93 (8.5%) | 847 (77.8%) | 100 (9.2%) |

![Figure 8](../outputs/figures/fig8_pair_vs_protocol_union_adherence.png)

Figure 8. Pair-level versus protocol-level union and drift-adjusted adherence stratified by linked publication multiplicity.

## Limitations and Feasibility Recommendations

Several structural constraints shape the feasibility of automated CPRD protocol-adherence surveillance. First, the online Approved Studies archive begins in July 2015, whereas the CPRD Bibliography spans several earlier decades; unlinked publications predating 2015 reflect archive boundaries rather than unapproved research. Second, CPRD Bibliography pages omit abstracts and inconsistently record protocol reference numbers in topic fields, making external PubMed, Europe PMC, and CrossRef enrichment indispensable. Third, subscription-only articles without Open Access full text limit granular verification of comparator groups, secondary outcomes, and multivariable analytical specifications, increasing unverifiable domain ratings relative to Open Access full-text papers. Fourth, recently approved protocols require multi-year follow-up to account for typical publication lags. Additionally, the one-record difference between the 3,825 declared bibliography header count and the 3,824 extracted rows across pages 0 to 76 reflects a minor Drupal index discrepancy rather than failed extraction, with 0 failed detail pages.

To strengthen routine transparency and auditability, CPRD could mandate structured protocol identifier metadata on all bibliography submissions, require non-empty structured outcome fields across all approved study summaries, and cross-link accepted DOIs back to protocol registry pages. For downstream research-on-research pipelines, combining exact identifier parsing with audited investigator-title matching, stratified temporal cohorts, and evidence-depth stratification provides a reproducible and defensible foundation for monitoring research alignment at scale.
