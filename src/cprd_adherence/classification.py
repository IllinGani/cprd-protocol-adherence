"""Deterministic publication content-type classification for CPRD bibliography and external hits (R3)."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

from lxml import etree

from cprd_adherence.config import (
    PROCESSED_DIR,
    RAW_EPMC_DIR,
    RAW_PUBMED_DIR,
    read_csv_records,
    read_json,
    write_csv_records,
)
from cprd_adherence.enricher import ENRICHED_BIBLIOGRAPHY_COLUMNS, normalize_title_for_match
from cprd_adherence.parsers import clean_text

PUBLICATION_CONTENT_TYPES: tuple[str, ...] = (
    "original_research",
    "hta_nihr_report",
    "published_protocol",
    "preprint",
    "letter_comment_editorial",
    "erratum_corrigendum",
    "conference_poster_abstract",
)

CLASSIFIED_BIBLIOGRAPHY_EXTRA_COLUMNS: list[str] = [
    "resolved_journal",
    "resolved_pub_types_json",
    "publication_content_type",
    "is_results_publication",
    "include_in_linkage",
    "classification_rationale",
]

CLASSIFIED_BIBLIOGRAPHY_COLUMNS: list[str] = (
    ENRICHED_BIBLIOGRAPHY_COLUMNS + CLASSIFIED_BIBLIOGRAPHY_EXTRA_COLUMNS
)

_PREPRINT_DOI_PREFIXES: tuple[str, ...] = (
    "10.1101/",
    "10.21203/",
    "10.31219/",
    "10.2139/ssrn.",
)

_PREPRINT_SERVERS: frozenset[str] = frozenset(
    {
        "medrxiv",
        "biorxiv",
        "research square",
        "ssrn",
        "osf preprints",
        "preprints.org",
    }
)

_HTA_NIHR_JOURNALS: frozenset[str] = frozenset(
    {
        "health technol assess",
        "health technology assessment",
        "health technology assessment (winchester, england)",
        "health soc care deliv res",
        "health and social care delivery research",
        "health services and delivery research",
        "public health res",
        "public health research",
        "programme grants appl res",
        "programme grants for applied research",
        "effic mech eval",
        "efficacy and mechanism evaluation",
        "nihr open res",
        "nihr open research",
    }
)

_BARE_HTA_SERIES_TITLES: frozenset[str] = frozenset(
    {
        "health services and delivery research",
        "health and social care delivery research",
        "health technology assessment",
        "public health research",
        "programme grants for applied research",
        "efficacy and mechanism evaluation",
        "nihr open research",
    }
)

_ERRATUM_TITLE_RE = re.compile(
    r"(?:^(?:erratum|corrigendum|correction(?:\s+to)?|retraction(?:\s+note|\s+notice|\s+of)?|"
    r"expression\s+of\s+concern|withdrawn)\s*[:.\-\[]|"
    r"\[(?:erratum|corrigendum|retraction)\])",
    re.IGNORECASE,
)

_CONFERENCE_TITLE_RE = re.compile(
    r"(?:^(?:posters?|conference\s+abstracts?|meeting\s+abstracts?|abstracts?\s+from)\b|"
    r"\b(?:poster\s+session|poster\s+presentation|supplement\s+abstracts?)\b)",
    re.IGNORECASE,
)

_LETTER_COMMENT_TITLE_RE = re.compile(
    r"(?:^(?:re\s*:|correspondence(?:\s+on)?\s*:|comment(?:ary)?\s+(?:on|re)\s*:|"
    r"letter\s+(?:to\s+the\s+editor|in\s+response)|authors?['’]?\s*reply\b|"
    r"reply\s+to\b|editorial\s*:|invited\s+commentary\s*:)|"
    r"\b(?:a\s+letter\s+in\s+response\s+to|letter\s+to\s+the\s+editor)\b)",
    re.IGNORECASE,
)

_PROTOCOL_TITLE_RE = re.compile(
    r"(?:\b(?:study\s+(?:original\s+)?protocol|protocol\s+paper|cohort\s+(?:analysis\s+|study\s+)?protocol|"
    r"systematic\s+review\s+protocol|scoping\s+review\s+protocol|trial\s+protocol|"
    r"signal\s+detection\s+study\s+protocol)\b|"
    r"^protocol\s+(?:for|of)\b|"
    r"[:\-]\s*(?:a\s+)?(?:study\s+)?protocol(?:\s+(?:for|of)\b|\s*$)|"
    r"\bprotocol\s+(?:for|of)\s+(?:an?\s+|the\s+)?(?:observational|cohort|longitudinal|"
    r"comparative|mixed[\s\-]methods?|qualitative|quantitative|validation|model|"
    r"prediction|retrospective|prospective|randomi[sz]ed|cluster|multicentre|"
    r"multicenter|international|uk|cprd|regression\s+discontinuity|derivation|"
    r"external\s+validation|feasibility|pilot|study)\b)",
    re.IGNORECASE,
)

_PROTOCOL_EXCLUSION_RE = re.compile(
    r"\b(?:cascade[\s\-]testing\s+protocols?|treatment\s+protocols?|testing\s+protocols?|"
    r"adherence\s+to\s+(?:the\s+)?protocol|protocoli[sz]ed)\b",
    re.IGNORECASE,
)

_PAGE_SPAN_RE = re.compile(r"(\d+)\s*[-–]\s*(\d+)")


def _elem_text(elem: etree._Element | None) -> str:
    if elem is None:
        return ""
    return clean_text("".join(elem.itertext()))


def _estimate_page_count(page_info: str) -> int | None:
    if not page_info:
        return None
    m = _PAGE_SPAN_RE.search(page_info)
    if not m:
        return None
    try:
        start = int(m.group(1))
        end = int(m.group(2))
        if end >= start and (end - start) < 1000:
            return end - start + 1
    except ValueError:
        return None
    return None


def _parse_pub_types_field(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, (list, tuple, set)):
        return [clean_text(str(x)) for x in raw if clean_text(str(x))]
    text = str(raw).strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            loaded = json.loads(text)
            if isinstance(loaded, list):
                return [clean_text(str(x)) for x in loaded if clean_text(str(x))]
        except json.JSONDecodeError:
            pass
    return [clean_text(p) for p in re.split(r"[;|]", text) if clean_text(p)]


def load_cached_publication_metadata(
    *,
    pubmed_dir: Path | None = None,
    epmc_search_dir: Path | None = None,
) -> dict[str, Any]:
    """Load cached PubMed XML and Europe PMC search JSON metadata for offline classification."""
    pm_dir = pubmed_dir or RAW_PUBMED_DIR
    ep_dir = epmc_search_dir or (RAW_EPMC_DIR / "search")

    idconv_doi_to_pmid: dict[str, str] = {}
    if pm_dir.exists():
        for path in sorted(pm_dir.glob("idconv_*.json")):
            try:
                payload = read_json(path)
            except Exception:  # noqa: BLE001
                continue
            for rec in payload.get("records") or []:
                if not isinstance(rec, dict):
                    continue
                doi = clean_text(str(rec.get("requested-id") or rec.get("doi") or "")).lower()
                pmid = clean_text(str(rec.get("pmid") or ""))
                if doi and pmid.isdigit() and doi not in idconv_doi_to_pmid:
                    idconv_doi_to_pmid[doi] = pmid

    pubmed_by_pmid: dict[str, dict[str, Any]] = {}
    if pm_dir.exists():
        parser = etree.XMLParser(recover=True, resolve_entities=False)
        for path in sorted(pm_dir.glob("batch_*.xml")):
            try:
                root = etree.fromstring(path.read_bytes(), parser=parser)
            except Exception:  # noqa: BLE001
                continue
            if root is None:
                continue
            for art in root.findall(".//PubmedArticle"):
                pmid = _elem_text(art.find("./MedlineCitation/PMID"))
                if not pmid:
                    continue
                journal = _elem_text(
                    art.find("./MedlineCitation/Article/Journal/Title")
                ) or _elem_text(
                    art.find("./MedlineCitation/Article/Journal/ISOAbbreviation")
                )
                pub_types = [
                    _elem_text(pt)
                    for pt in art.findall("./MedlineCitation/Article/PublicationTypeList/PublicationType")
                    if _elem_text(pt)
                ]
                comment_on_count = sum(
                    1
                    for cc in art.findall(".//CommentsCorrections")
                    if (cc.get("RefType") or "").strip().lower() == "commenton"
                )
                page_info = _elem_text(art.find("./MedlineCitation/Article/Pagination/MedlinePgn"))
                pubmed_by_pmid[pmid] = {
                    "journal": journal,
                    "pub_types": pub_types,
                    "comment_on_count": comment_on_count,
                    "page_info": page_info,
                }

    epmc_by_doi: dict[str, dict[str, Any]] = {}
    epmc_by_pmid: dict[str, dict[str, Any]] = {}
    epmc_by_norm_title: dict[str, dict[str, Any]] = {}
    if ep_dir.exists():
        for path in sorted(ep_dir.glob("*.json")):
            try:
                payload = read_json(path)
            except Exception:  # noqa: BLE001
                continue
            for hit in (payload.get("resultList") or {}).get("result") or []:
                if not isinstance(hit, dict):
                    continue
                journal_info = (hit.get("journalInfo") or {}).get("journal") or {}
                book_info = hit.get("bookOrReportDetails") or {}
                journal = clean_text(
                    str(
                        journal_info.get("title")
                        or journal_info.get("medlineAbbreviation")
                        or book_info.get("publisher")
                        or ""
                    )
                )
                pub_types = [
                    clean_text(str(pt))
                    for pt in ((hit.get("pubTypeList") or {}).get("pubType") or [])
                    if clean_text(str(pt))
                ]
                meta = {
                    "journal": journal,
                    "pub_types": pub_types,
                    "page_info": clean_text(str(hit.get("pageInfo") or "")),
                    "epmc_source": clean_text(str(hit.get("source") or "")),
                }
                doi = clean_text(str(hit.get("doi") or "")).lower()
                pmid = clean_text(str(hit.get("pmid") or ""))
                ntitle = normalize_title_for_match(str(hit.get("title") or ""))
                if doi and doi not in epmc_by_doi:
                    epmc_by_doi[doi] = meta
                if pmid and pmid not in epmc_by_pmid:
                    epmc_by_pmid[pmid] = meta
                if ntitle and ntitle not in epmc_by_norm_title:
                    epmc_by_norm_title[ntitle] = meta

    return {
        "idconv_doi_to_pmid": idconv_doi_to_pmid,
        "pubmed_by_pmid": pubmed_by_pmid,
        "epmc_by_doi": epmc_by_doi,
        "epmc_by_pmid": epmc_by_pmid,
        "epmc_by_norm_title": epmc_by_norm_title,
    }


def _infer_journal_from_doi(doi: str) -> str:
    d = doi.lower()
    if d.startswith("10.1101/"):
        return "medRxiv/bioRxiv"
    if d.startswith("10.3310/hta"):
        return "Health Technology Assessment"
    if d.startswith("10.3310/hsdr"):
        return "Health Services and Delivery Research"
    if d.startswith("10.3310/nihropenres"):
        return "NIHR Open Research"
    if d.startswith("10.3310/"):
        return "NIHR Journals Library"
    return ""


def classify_publication(
    record: dict[str, Any],
    metadata_index: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministically classify a CPRD bibliography or external search publication (R3)."""
    idx = metadata_index or {}
    title = clean_text(str(record.get("title") or ""))
    title_low = title.lower()
    doi = clean_text(str(record.get("doi") or "")).lower()
    pmid = clean_text(str(record.get("pmid") or ""))
    if not pmid and doi:
        pmid = idx.get("idconv_doi_to_pmid", {}).get(doi, "")

    abstract = clean_text(
        str(record.get("enriched_abstract") or record.get("abstract") or "")
    )
    raw_journal = clean_text(str(record.get("journal") or ""))
    issn_isbn = clean_text(str(record.get("issn_isbn") or ""))

    pm_meta = idx.get("pubmed_by_pmid", {}).get(pmid, {}) if pmid else {}
    ep_meta = {}
    if doi:
        ep_meta = idx.get("epmc_by_doi", {}).get(doi, {})
    if not ep_meta and pmid:
        ep_meta = idx.get("epmc_by_pmid", {}).get(pmid, {})
    if not ep_meta and title:
        ep_meta = idx.get("epmc_by_norm_title", {}).get(normalize_title_for_match(title), {})

    resolved_journal = (
        raw_journal
        or clean_text(str(pm_meta.get("journal") or ""))
        or clean_text(str(ep_meta.get("journal") or ""))
        or _infer_journal_from_doi(doi)
    )
    resolved_journal_low = resolved_journal.lower()

    inline_pts = _parse_pub_types_field(
        record.get("pub_types")
        or record.get("pubTypes")
        or record.get("pub_type")
        or record.get("publication_type")
        or record.get("type")
    )
    pub_types: list[str] = []
    seen_pt: set[str] = set()
    for pt in list(pm_meta.get("pub_types") or []) + list(ep_meta.get("pub_types") or []) + inline_pts:
        low = pt.lower()
        if low and low not in seen_pt:
            seen_pt.add(low)
            pub_types.append(pt)

    pub_types_low = {pt.lower() for pt in pub_types}
    epmc_source = clean_text(
        str(record.get("epmc_source") or ep_meta.get("epmc_source") or "")
    ).upper()
    page_info = clean_text(
        str(record.get("page_info") or pm_meta.get("page_info") or ep_meta.get("page_info") or "")
    )
    page_count = _estimate_page_count(page_info)
    comment_on_count = int(pm_meta.get("comment_on_count") or 0)

    def _result(
        ctype: str,
        is_results: bool,
        include_linkage: bool,
        rationale: str,
    ) -> dict[str, Any]:
        return {
            "publication_content_type": ctype,
            "is_results_publication": is_results,
            "include_in_linkage": include_linkage,
            "classification_rationale": rationale,
            "resolved_journal": resolved_journal,
            "resolved_pub_types": pub_types,
        }

    # 1. Errata / Corrigenda / Retractions (excluding full Corrected and Republished Articles)
    erratum_pts = pub_types_low & {
        "published erratum",
        "correction",
        "retracted publication",
        "retraction of publication",
        "expression of concern",
    }
    if "corrected and republished article" in pub_types_low:
        erratum_pts = erratum_pts - {"correction"}
    if erratum_pts:
        return _result(
            "erratum_corrigendum",
            False,
            False,
            f"Metadata pubType indicates erratum/correction/retraction ({', '.join(sorted(erratum_pts))}).",
        )
    if _ERRATUM_TITLE_RE.search(title):
        return _result(
            "erratum_corrigendum",
            False,
            False,
            "Title prefix/tag indicates erratum, corrigendum, correction, or retraction.",
        )

    # 2. Preprints
    if (
        doi.startswith(_PREPRINT_DOI_PREFIXES)
        or "preprint" in pub_types_low
        or epmc_source == "PPR"
        or resolved_journal_low in _PREPRINT_SERVERS
        or "medrxiv" in resolved_journal_low
        or "biorxiv" in resolved_journal_low
    ):
        return _result(
            "preprint",
            False,
            False,
            f"Preprint DOI/server/pubType detected (doi={doi or 'none'}, journal={resolved_journal or 'none'}).",
        )

    # 3. Conference posters / meeting abstracts
    if pub_types_low & {
        "meeting abstract",
        "meeting abstracts",
        "meeting report",
        "meeting-report",
        "conference-abstract",
        "conference abstract",
        "congress",
        "poster",
    }:
        return _result(
            "conference_poster_abstract",
            False,
            False,
            f"Metadata pubType indicates conference/meeting abstract or poster ({', '.join(sorted(pub_types_low))}).",
        )
    if (
        _CONFERENCE_TITLE_RE.search(title)
        or (
            "febs open bio" in resolved_journal_low
            and title_low in {"posters", "poster abstracts", "abstracts"}
        )
    ):
        return _result(
            "conference_poster_abstract",
            False,
            False,
            f"Title/journal indicates conference poster or supplement abstract (journal={resolved_journal or 'none'}).",
        )

    # 4. Letters / Comments / Editorials (guarding against full original research papers that merely have CommentOn links)
    if "letter" in pub_types_low or "editorial" in pub_types_low:
        return _result(
            "letter_comment_editorial",
            False,
            False,
            f"Metadata pubType indicates letter/editorial ({', '.join(sorted(pub_types_low))}).",
        )
    if "comment" in pub_types_low:
        # Full-length peer-reviewed empirical articles in journals like Lancet/Cancer Epidemiol
        # sometimes carry PubMed 'Comment' + CommentOn alongside 'Journal Article' and a full structured abstract.
        is_full_article_with_commenton = (
            "journal article" in pub_types_low
            and comment_on_count > 0
            and len(abstract) >= 800
            and (page_count is None or page_count >= 5)
            and not _LETTER_COMMENT_TITLE_RE.search(title)
        )
        if not is_full_article_with_commenton:
            return _result(
                "letter_comment_editorial",
                False,
                False,
                "Metadata pubType 'Comment' without full original-article pagination/abstract.",
            )
    if _LETTER_COMMENT_TITLE_RE.search(title):
        return _result(
            "letter_comment_editorial",
            False,
            False,
            "Title indicates correspondence, reply, commentary, or editorial.",
        )

    # 5. Published study protocols (disambiguated against clinical/testing protocol studies)
    if pub_types_low & {"clinical trial protocol", "study protocol"}:
        return _result(
            "published_protocol",
            False,
            False,
            "Metadata pubType indicates published Clinical Trial / Study Protocol.",
        )
    if _PROTOCOL_TITLE_RE.search(title) and not _PROTOCOL_EXCLUSION_RE.search(title):
        # Double-check against empirical results abstracts unless title explicitly declares a study protocol
        has_results_heading = bool(re.search(r"\bRESULTS\s*:", abstract))
        explicit_protocol_title = bool(
            re.search(
                r"(?:\bstudy\s+protocol\b|\bprotocol\s+paper\b|^protocol\s+for\b|"
                r":\s*(?:a\s+)?(?:study\s+)?protocol\b)",
                title,
                re.IGNORECASE,
            )
        )
        if explicit_protocol_title or not has_results_heading:
            return _result(
                "published_protocol",
                False,
                False,
                "Title matches published study protocol pattern without empirical results conflict.",
            )

    # 6. HTA / NIHR monographs & reports
    is_hta_nihr = (
        doi.startswith("10.3310/")
        or resolved_journal_low in _HTA_NIHR_JOURNALS
        or "health technology assessment" in resolved_journal_low
        or "health services and delivery research" in resolved_journal_low
        or "health and social care delivery research" in resolved_journal_low
    )
    if is_hta_nihr:
        is_placeholder = title_low in _BARE_HTA_SERIES_TITLES or len(title) < 15
        if is_placeholder:
            return _result(
                "hta_nihr_report",
                True,
                False,
                f"Bare NIHR/HTA series placeholder lacking study title (title={title!r}).",
            )
        return _result(
            "hta_nihr_report",
            True,
            True,
            f"Empirical NIHR/HTA Journals Library report (doi={doi or 'none'}, journal={resolved_journal or 'none'}).",
        )

    # 7. Default: Original peer-reviewed research publication
    rationale = "Peer-reviewed empirical publication"
    if resolved_journal:
        rationale += f" ({resolved_journal})"
    elif issn_isbn:
        rationale += f" (ISSN/ISBN={issn_isbn})"
    return _result("original_research", True, True, rationale + ".")


def classify_bibliography_records(
    rows: Sequence[dict[str, Any]],
    metadata_index: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Classify all bibliography rows and compute summary counts."""
    idx = metadata_index if metadata_index is not None else load_cached_publication_metadata()
    classified_rows: list[dict[str, Any]] = []
    type_counts: Counter[str] = Counter()
    results_count = 0
    include_count = 0

    for row in rows:
        res = classify_publication(row, metadata_index=idx)
        ctype = res["publication_content_type"]
        type_counts[ctype] += 1
        if res["is_results_publication"]:
            results_count += 1
        if res["include_in_linkage"]:
            include_count += 1

        out_row = {col: row.get(col, "") for col in ENRICHED_BIBLIOGRAPHY_COLUMNS}
        out_row.update(
            {
                "resolved_journal": res["resolved_journal"],
                "resolved_pub_types_json": json.dumps(
                    res["resolved_pub_types"], ensure_ascii=False
                ),
                "publication_content_type": ctype,
                "is_results_publication": "True" if res["is_results_publication"] else "False",
                "include_in_linkage": "True" if res["include_in_linkage"] else "False",
                "classification_rationale": res["classification_rationale"],
            }
        )
        classified_rows.append(out_row)

    summary = {
        "total_records": len(classified_rows),
        "results_publications": results_count,
        "non_results_publications": len(classified_rows) - results_count,
        "include_in_linkage_true": include_count,
        "include_in_linkage_false": len(classified_rows) - include_count,
        "counts_by_type": {k: type_counts[k] for k in PUBLICATION_CONTENT_TYPES},
    }
    return classified_rows, summary


def execute_classification_pipeline(
    *,
    input_csv: Path | None = None,
    output_csv: Path | None = None,
    pubmed_dir: Path | None = None,
    epmc_search_dir: Path | None = None,
) -> dict[str, Any]:
    """Read enriched bibliography, classify all records using cached metadata, and write `bibliography_classified.csv`."""
    in_path = input_csv or (PROCESSED_DIR / "bibliography_enriched.csv")
    if not in_path.exists():
        in_path = PROCESSED_DIR / "cprd_bibliography.csv"
    out_path = output_csv or (PROCESSED_DIR / "bibliography_classified.csv")

    rows = read_csv_records(in_path)
    meta_idx = load_cached_publication_metadata(
        pubmed_dir=pubmed_dir,
        epmc_search_dir=epmc_search_dir,
    )
    classified_rows, summary = classify_bibliography_records(rows, metadata_index=meta_idx)
    written = write_csv_records(out_path, classified_rows, CLASSIFIED_BIBLIOGRAPHY_COLUMNS)
    summary["input_csv"] = str(in_path)
    summary["output_csv"] = str(out_path)
    summary["rows_written"] = written
    return summary
