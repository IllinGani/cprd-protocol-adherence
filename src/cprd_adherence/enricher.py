"""Literature enrichment via PubMed E-utilities, Europe PMC, and CrossRef."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from bs4 import BeautifulSoup
from lxml import etree
from rapidfuzz import fuzz
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)
from tqdm import tqdm

from cprd_adherence.config import (
    BIBLIOGRAPHY_COLUMNS,
    PROCESSED_DIR,
    RAW_EPMC_DIR,
    RAW_PUBMED_DIR,
    ensure_directories,
    read_csv_records,
    read_json,
    utc_now_iso,
    write_csv_records,
    write_json,
    write_jsonl,
)
from cprd_adherence.parsers import clean_text, extract_protocol_ids, fold_ascii

NCBI_IDCONV_URL = "https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/"
PUBMED_EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
EPMC_SEARCH_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
EPMC_FULLTEXT_URL_TMPL = "https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"
CROSSREF_WORK_URL_TMPL = "https://api.crossref.org/works/{doi}"

PUBMED_BATCH_SIZE = 150
PMC_EFETCH_BATCH_SIZE = 20
PUBMED_MAX_RPS = 2.8  # Strictly <= 3 req/sec per NCBI E-utilities policy
EPMC_MAX_RPS = 2.0
CROSSREF_MAX_RPS = 3.0
EPMC_CONCURRENCY = 2
HTTP_TIMEOUT_SECONDS = 25.0
PMC_EFETCH_TIMEOUT_SECONDS = 60.0

METHODS_CSV_MAX_CHARS = 4000
ETHICS_CSV_MAX_CHARS = 2000
TITLE_MATCH_THRESHOLD = 90.0
YEAR_TOLERANCE = 1

ENRICHED_BIBLIOGRAPHY_EXTRA_COLUMNS: list[str] = [
    "enriched_source",
    "enriched_pmcid",
    "enriched_abstract",
    "enriched_authors_full",
    "enriched_affiliations_json",
    "enriched_oa_fulltext_available",
    "enriched_methods_text",
    "enriched_ethics_text",
    "enriched_protocol_ids_json",
    "all_extracted_protocol_ids_json",
    "enriched_utc",
]

ENRICHED_BIBLIOGRAPHY_COLUMNS: list[str] = (
    BIBLIOGRAPHY_COLUMNS + ENRICHED_BIBLIOGRAPHY_EXTRA_COLUMNS
)

_NUMERIC_PMID_RE = re.compile(r"^\d+$")
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]+")
_REF_TITLE_RE = re.compile(
    r"^(?:references?|bibliography|literature\s+cited|works?\s+cited|reference\s+list)\b",
    re.IGNORECASE,
)
_METHODS_TITLE_RE = re.compile(
    r"\b(?:methods?|methodology|materials?\s+and\s+methods?|patients?\s+and\s+methods?|"
    r"study\s+design|study\s+population|data\s+sources?|statistical\s+analysis|"
    r"experimental\s+procedures?|setting\s+and\s+participants?|research\s+design)\b",
    re.IGNORECASE,
)
_RESULTS_TITLE_RE = re.compile(
    r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:results?|findings?|main\s+findings?|study\s+results?)"
    r"(?:\s+and\s+(?:discussion|interpretation))?\b",
    re.IGNORECASE,
)
_NON_MR_PARENT_TITLE_RE = re.compile(
    r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:introduction|background|discussion|conclusions?|"
    r"strengths?\s+and\s+limitations?|summary)\b",
    re.IGNORECASE,
)
_NON_MR_SEC_TYPES = {"intro", "introduction", "background", "discussion", "conclusions", "conclusion"}
_ETHICS_TITLE_RE = re.compile(
    r"(?:ethic|irb|isac|rdg|approv|declaration|funding|grant|financial|"
    r"competing|conflict|acknowledg|data[\s\-_]*availab|availability|"
    r"consent|governance|oversight|role[\s\-_]*of[\s\-_]*the[\s\-_]*fund|"
    r"sponsor|contributor|author[\s\-_]*contrib|registration|statement)",
    re.IGNORECASE,
)
_METHODS_SEC_TYPES = {
    "methods",
    "materials",
    "materials|methods",
    "subjects",
    "patients",
    "study-design",
    "statistical-analysis",
    "data-sources",
    "design",
}
_RESULTS_SEC_TYPES = {"results", "findings"}
_ETHICS_SEC_TYPES = {
    "ethics",
    "ethical-statement",
    "funding",
    "financial-disclosure",
    "competing-interests",
    "conflict-of-interest",
    "acknowledgments",
    "acknowledgements",
    "data-availability",
    "declarations",
    "author-contributions",
    "additional-information",
}


class RetryableHTTPStatusError(Exception):
    """Transient HTTP error eligible for tenacity retry."""

    def __init__(self, status_code: int, url: str) -> None:
        self.status_code = status_code
        self.url = url
        super().__init__(f"HTTP {status_code} for {url}")


class AsyncRateLimiter:
    """Coroutine-safe minimum-interval rate limiter."""

    def __init__(self, max_rps: float) -> None:
        self._min_interval = 1.0 / max_rps if max_rps > 0 else 0.0
        self._lock = asyncio.Lock()
        self._last_ts = 0.0

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            wait_for = self._min_interval - (now - self._last_ts)
            if wait_for > 0:
                await asyncio.sleep(wait_for)
            self._last_ts = time.monotonic()


def _sha1_hex(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8")).hexdigest()


def _parse_int_year(raw: Any) -> int | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    match = _YEAR_RE.search(text)
    return int(match.group(1)) if match else None


def normalize_pmcid(raw_pmcid: str | None) -> str:
    """Normalise PMCID to uppercase 'PMC...' format."""
    if not raw_pmcid:
        return ""
    cleaned = clean_text(raw_pmcid).upper()
    if not cleaned:
        return ""
    if cleaned.startswith("PMC"):
        return cleaned
    if cleaned.isdigit():
        return f"PMC{cleaned}"
    return cleaned


def normalize_title_for_match(title: str | None) -> str:
    """Normalise publication title for fuzzy comparison."""
    if not title:
        return ""
    folded = fold_ascii(title).lower()
    alnum = _NON_ALNUM_RE.sub(" ", folded)
    return clean_text(alnum)


def evaluate_epmc_title_year_match(
    cprd_title: str,
    cprd_year: str | int | None,
    epmc_title: str,
    epmc_year: str | int | None,
) -> tuple[bool, float, int | None, str]:
    """Enforce rapidfuzz ratio >= 90.0 and year tolerance <= 1 for TITLE+PUB_YEAR fallback."""
    norm_cprd = normalize_title_for_match(cprd_title)
    norm_epmc = normalize_title_for_match(epmc_title)
    if not norm_cprd or not norm_epmc:
        return False, 0.0, None, "empty_title"

    ratio = float(fuzz.ratio(norm_cprd, norm_epmc))
    cprd_yr = _parse_int_year(cprd_year)
    epmc_yr = _parse_int_year(epmc_year)
    year_diff = abs(cprd_yr - epmc_yr) if (cprd_yr is not None and epmc_yr is not None) else None

    if ratio < TITLE_MATCH_THRESHOLD:
        return False, ratio, year_diff, "low_title_similarity"
    if cprd_yr is None or epmc_yr is None:
        return False, ratio, None, "missing_year"
    if year_diff is not None and year_diff > YEAR_TOLERANCE:
        return False, ratio, year_diff, "year_mismatch"
    return True, ratio, year_diff, "accepted"


def clean_markup_abstract(raw_abstract: str | None) -> str:
    """Strip HTML or JATS XML tags from abstracts while preserving section headings."""
    if not raw_abstract:
        return ""
    text = raw_abstract.strip()
    if not text:
        return ""
    if "<" not in text or ">" not in text:
        return clean_text(text)

    soup = BeautifulSoup(text, "lxml")
    blocks: list[str] = []
    heading_tags = {"h1", "h2", "h3", "h4", "h5", "h6", "title", "jats:title"}

    # Extract structured paragraphs/sections if present
    structural = soup.find_all(["p", "jats:p", "sec", "jats:sec", "h1", "h2", "h3", "h4", "title", "jats:title"])
    if structural:
        # Process headings and paragraphs in document order without duplicating nested sec children
        for node in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "title", "jats:title", "p", "jats:p"]):
            txt = clean_text(node.get_text())
            if not txt:
                continue
            if node.name in heading_tags:
                blocks.append(f"{txt.rstrip(':')}:")
            else:
                if blocks and blocks[-1].endswith(":") and "\n" not in blocks[-1]:
                    blocks[-1] = f"{blocks[-1]} {txt}"
                else:
                    blocks.append(txt)
        if blocks:
            return "\n".join(blocks)

    return clean_text(soup.get_text())


def _element_text(elem: etree._Element | None) -> str:
    if elem is None:
        return ""
    return clean_text("".join(elem.itertext()))


def parse_pubmed_xml(xml_text: str) -> dict[str, dict[str, Any]]:
    """Parse PubMed efetch XML into a mapping keyed by numeric PMID."""
    if not xml_text or not xml_text.strip():
        return {}
    parser = etree.XMLParser(recover=True, resolve_entities=False)
    try:
        root = etree.fromstring(xml_text.encode("utf-8"), parser=parser)
    except etree.XMLSyntaxError:
        return {}
    if root is None:
        return {}

    records: dict[str, dict[str, Any]] = {}
    for article in root.findall(".//PubmedArticle"):
        pmid_el = article.find("./MedlineCitation/PMID")
        pmid = _element_text(pmid_el)
        if not pmid:
            continue

        title = _element_text(article.find("./MedlineCitation/Article/ArticleTitle"))

        # Structured abstract preservation
        abstract_parts: list[str] = []
        for abs_el in article.findall("./MedlineCitation/Article/Abstract/AbstractText"):
            body = _element_text(abs_el)
            if not body:
                continue
            label = clean_text(abs_el.get("Label") or "")
            if label and label.upper() != "UNLABELLED":
                clean_label = label.rstrip(":")
                if not body.upper().startswith(f"{clean_label.upper()}:"):
                    abstract_parts.append(f"{clean_label}: {body}")
                else:
                    abstract_parts.append(body)
            else:
                abstract_parts.append(body)
        abstract = "\n".join(abstract_parts)

        # Full authors + affiliations
        authors_full: list[str] = []
        affiliations: list[str] = []
        seen_affil: set[str] = set()
        for author_el in article.findall("./MedlineCitation/Article/AuthorList/Author"):
            collective = _element_text(author_el.find("CollectiveName"))
            if collective:
                authors_full.append(collective)
            else:
                fore = _element_text(author_el.find("ForeName"))
                initials = _element_text(author_el.find("Initials"))
                last = _element_text(author_el.find("LastName"))
                first_part = fore or initials
                full_name = clean_text(f"{first_part} {last}".strip())
                if full_name:
                    authors_full.append(full_name)

            for aff_el in author_el.findall("./AffiliationInfo/Affiliation"):
                aff_txt = _element_text(aff_el)
                if aff_txt and aff_txt not in seen_affil:
                    seen_affil.add(aff_txt)
                    affiliations.append(aff_txt)

        # Article IDs (PMCID, DOI)
        pmcid = ""
        doi = ""
        for aid_el in article.findall("./PubmedData/ArticleIdList/ArticleId"):
            id_type = (aid_el.get("IdType") or "").lower()
            val = _element_text(aid_el)
            if id_type == "pmc" and val and not pmcid:
                pmcid = normalize_pmcid(val)
            elif id_type == "doi" and val and not doi:
                doi = val

        # Grant / protocol IDs with agency context
        grant_strings: list[str] = []
        for grant_el in article.findall("./MedlineCitation/Article/GrantList/Grant"):
            gid = _element_text(grant_el.find("GrantID"))
            agency = _element_text(grant_el.find("Agency"))
            if gid:
                grant_strings.append(clean_text(f"{agency} {gid}".strip()))

        pub_year = ""
        year_el = article.find("./MedlineCitation/Article/Journal/JournalIssue/PubDate/Year")
        if year_el is not None:
            pub_year = _element_text(year_el)
        if not pub_year:
            medline_date = _element_text(
                article.find("./MedlineCitation/Article/Journal/JournalIssue/PubDate/MedlineDate")
            )
            parsed_yr = _parse_int_year(medline_date)
            if parsed_yr is not None:
                pub_year = str(parsed_yr)

        records[pmid] = {
            "pmid": pmid,
            "pmcid": pmcid,
            "doi": doi,
            "title": title,
            "pub_year": pub_year,
            "abstract": abstract,
            "authors_full": authors_full,
            "affiliations": affiliations,
            "grant_strings": grant_strings,
        }
    return records


def _local_tag(elem: etree._Element) -> str:
    tag = elem.tag
    if isinstance(tag, str) and "}" in tag:
        return tag.split("}", 1)[1]
    return str(tag)


def _strip_reference_elements(root: etree._Element) -> None:
    """Remove ref-list and reference/bibliography sections in-place before extraction."""
    for ref_list in root.xpath(".//*[local-name()='ref-list']"):
        parent = ref_list.getparent()
        if parent is not None:
            parent.remove(ref_list)

    for sec in list(root.xpath(".//*[local-name()='sec']")):
        if sec.getparent() is None:
            continue
        sec_type = (sec.get("sec-type") or "").strip().lower()
        title_el = next((c for c in sec if _local_tag(c) == "title"), None)
        title_txt = _element_text(title_el)
        if sec_type in {"references", "bibliography", "ref-list"} or (
            title_txt and _REF_TITLE_RE.match(title_txt)
        ):
            parent = sec.getparent()
            if parent is not None:
                parent.remove(sec)


def _sec_clean_text(sec: etree._Element) -> str:
    """Extract clean paragraph-level text from a JATS XML section."""
    blocks: list[str] = []
    seen: set[str] = set()
    for node in sec.iter():
        tag = _local_tag(node)
        if tag in {"title", "p"}:
            # Skip <p> nested inside another <p>
            if tag == "p" and node.getparent() is not None and _local_tag(node.getparent()) == "p":
                continue
            txt = _element_text(node)
            if txt and txt not in seen:
                seen.add(txt)
                blocks.append(txt)
    if blocks:
        return "\n".join(blocks)
    return _element_text(sec)


def extract_epmc_fulltext_sections(xml_text: str) -> dict[str, str]:
    """Extract Methods, Ethics/Declarations/Funding, and Results from JATS XML (excluding References)."""
    if not xml_text or not xml_text.strip():
        return {
            "methods_text_full": "",
            "ethics_text_full": "",
            "results_text_full": "",
        }

    parser = etree.XMLParser(recover=True, resolve_entities=False)
    try:
        root = etree.fromstring(xml_text.encode("utf-8"), parser=parser)
    except etree.XMLSyntaxError:
        return {
            "methods_text_full": "",
            "ethics_text_full": "",
            "results_text_full": "",
        }
    if root is None:
        return {
            "methods_text_full": "",
            "ethics_text_full": "",
            "results_text_full": "",
        }

    _strip_reference_elements(root)

    methods_blocks: list[str] = []
    results_blocks: list[str] = []
    ethics_blocks: list[str] = []
    seen_methods: set[str] = set()
    seen_results: set[str] = set()
    seen_ethics: set[str] = set()

    def _append_unique(target: list[str], seen: set[str], txt: str) -> None:
        if txt and txt not in seen:
            seen.add(txt)
            target.append(txt)

    def _is_descendant_of_matched(sec: etree._Element, matched_elems: set[int]) -> bool:
        parent = sec.getparent()
        while parent is not None:
            if id(parent) in matched_elems:
                return True
            parent = parent.getparent()
        return False

    matched_methods_ids: set[int] = set()
    matched_results_ids: set[int] = set()
    matched_ethics_ids: set[int] = set()

    all_secs = list(root.xpath(".//*[local-name()='sec']"))

    # Pass 1: Ethics/Declarations/Funding at any nesting level (e.g. Ethics inside Methods or Back)
    for sec in all_secs:
        sec_type = (sec.get("sec-type") or "").strip().lower()
        title_el = next((c for c in sec if _local_tag(c) == "title"), None)
        title_txt = _element_text(title_el)
        if _is_descendant_of_matched(sec, matched_ethics_ids):
            continue
        if sec_type in _ETHICS_SEC_TYPES or (
            title_txt and _ETHICS_TITLE_RE.search(title_txt)
        ) or (sec_type and _ETHICS_TITLE_RE.search(sec_type)):
            matched_ethics_ids.add(id(sec))
            _append_unique(ethics_blocks, seen_ethics, _sec_clean_text(sec))

    # Pass 2: Methods and Results (top-most matching section to avoid nested duplicates)
    non_mr_ids: set[int] = set()
    for sec in all_secs:
        sec_type = (sec.get("sec-type") or "").strip().lower()
        title_el = next((c for c in sec if _local_tag(c) == "title"), None)
        title_txt = _element_text(title_el)

        is_methods = (
            sec_type in _METHODS_SEC_TYPES
            or "method" in sec_type
            or bool(title_txt and _METHODS_TITLE_RE.search(title_txt))
        )
        is_results = (
            sec_type in _RESULTS_SEC_TYPES
            or "result" in sec_type
            or bool(title_txt and _RESULTS_TITLE_RE.search(title_txt))
        )

        # Avoid classifying "Discussion" / "Introduction" sections (or their subsections) as Results/Methods
        if title_txt and "discussion" in title_txt.lower() and "result" not in title_txt.lower():
            is_results = False

        if (
            (sec_type in _NON_MR_SEC_TYPES or (title_txt and _NON_MR_PARENT_TITLE_RE.match(title_txt)))
            and not is_methods
            and not is_results
        ):
            non_mr_ids.add(id(sec))
            continue

        if _is_descendant_of_matched(sec, non_mr_ids):
            continue

        if is_methods and not _is_descendant_of_matched(sec, matched_methods_ids):
            matched_methods_ids.add(id(sec))
            _append_unique(methods_blocks, seen_methods, _sec_clean_text(sec))

        if is_results and not _is_descendant_of_matched(sec, matched_results_ids):
            matched_results_ids.add(id(sec))
            _append_unique(results_blocks, seen_results, _sec_clean_text(sec))

    # Pass 3: <back> declarations outside <sec> (ack, funding-group, notes, fn-group)
    for back in root.xpath(".//*[local-name()='back']"):
        for child in back:
            tag = _local_tag(child)
            if tag in {"ack", "funding-group", "notes", "fn-group"}:
                txt = _sec_clean_text(child)
                _append_unique(ethics_blocks, seen_ethics, txt)

    # Also capture <funding-group>, <notes>, <fn-group>, or <ack> inside <article-meta> or <body>
    for decl_node in root.xpath(
        ".//*[local-name()='article-meta']//*[local-name()='funding-group' or local-name()='notes' or local-name()='fn-group' or local-name()='ack']"
        " | .//*[local-name()='body']//*[local-name()='notes' or local-name()='fn-group' or local-name()='ack']"
    ):
        txt = _sec_clean_text(decl_node)
        _append_unique(ethics_blocks, seen_ethics, txt)

    return {
        "methods_text_full": "\n\n".join(methods_blocks),
        "ethics_text_full": "\n\n".join(ethics_blocks),
        "results_text_full": "\n\n".join(results_blocks),
    }


def extract_epmc_protocol_scan_text(xml_text: str) -> str:
    """Extract untruncated full-body <sec>, <notes>, <fn-group>, <ack>, and <article-meta> text (excluding <ref-list>)."""
    if not xml_text or not xml_text.strip():
        return ""
    parser = etree.XMLParser(recover=True, resolve_entities=False)
    try:
        root = etree.fromstring(xml_text.encode("utf-8"), parser=parser)
    except etree.XMLSyntaxError:
        return ""
    if root is None:
        return ""

    _strip_reference_elements(root)

    blocks: list[str] = []
    seen: set[str] = set()

    def _add_block(txt: str) -> None:
        if txt and txt not in seen:
            seen.add(txt)
            blocks.append(txt)

    # 1. <article-meta> (abstract, custom-meta, funding-group, notes, fn-group, title-group)
    for meta in root.xpath(".//*[local-name()='article-meta']"):
        _add_block(_sec_clean_text(meta))

    # 2. Full-body <sec> and direct <p>/<notes>/<fn-group>/<ack> inside <body>
    for body in root.xpath(".//*[local-name()='body']"):
        for sec in body.xpath(".//*[local-name()='sec']"):
            _add_block(_sec_clean_text(sec))
        for child in body:
            tag = _local_tag(child)
            if tag in {"p", "notes", "fn-group", "ack"}:
                _add_block(_sec_clean_text(child))

    # 3. <back> declarations & non-reference <sec>, plus standalone <notes>/<fn-group>/<ack>
    for back in root.xpath(".//*[local-name()='back']"):
        for child in back:
            tag = _local_tag(child)
            if tag in {"sec", "ack", "funding-group", "notes", "fn-group"}:
                _add_block(_sec_clean_text(child))

    for node in root.xpath(".//*[local-name()='notes' or local-name()='fn-group' or local-name()='ack']"):
        _add_block(_sec_clean_text(node))

    return "\n\n".join(blocks)


def _parse_epmc_hit(hit: dict[str, Any]) -> dict[str, Any]:
    """Extract normalised metadata from one Europe PMC resultType=core item."""
    pmcid = normalize_pmcid(hit.get("pmcid"))
    pmid = str(hit.get("pmid") or "").strip()
    doi = str(hit.get("doi") or "").strip()
    title = clean_text(str(hit.get("title") or ""))
    pub_year = _parse_int_year(hit.get("pubYear"))
    abstract = clean_markup_abstract(hit.get("abstractText"))
    is_oa = str(hit.get("isOpenAccess") or "").strip().upper() == "Y"

    authors_full: list[str] = []
    affiliations: list[str] = []
    seen_affil: set[str] = set()
    author_list = (hit.get("authorList") or {}).get("author") or []
    for author in author_list:
        if not isinstance(author, dict):
            continue
        full = clean_text(
            author.get("fullName")
            or f"{author.get('firstName', '')} {author.get('lastName', '')}"
            or author.get("collectiveName")
            or ""
        )
        if full:
            authors_full.append(full)

        aff_details = (author.get("authorAffiliationDetailsList") or {}).get("authorAffiliation") or []
        for aff_obj in aff_details:
            if isinstance(aff_obj, dict):
                aff = clean_text(aff_obj.get("affiliation"))
                if aff and aff not in seen_affil:
                    seen_affil.add(aff)
                    affiliations.append(aff)
        legacy_aff = clean_text(author.get("affiliation"))
        if legacy_aff and legacy_aff not in seen_affil:
            seen_affil.add(legacy_aff)
            affiliations.append(legacy_aff)

    return {
        "pmcid": pmcid,
        "pmid": pmid,
        "doi": doi,
        "title": title,
        "pub_year": pub_year,
        "abstract": abstract,
        "is_open_access": is_oa,
        "authors_full": authors_full,
        "affiliations": affiliations,
    }


def _parse_crossref_message(msg: dict[str, Any]) -> dict[str, Any]:
    """Extract abstract, authors, and affiliations from a CrossRef work message."""
    abstract = clean_markup_abstract(msg.get("abstract"))
    authors_full: list[str] = []
    affiliations: list[str] = []
    seen_affil: set[str] = set()

    for author in msg.get("author") or []:
        if not isinstance(author, dict):
            continue
        given = clean_text(author.get("given"))
        family = clean_text(author.get("family"))
        name = clean_text(author.get("name"))
        full = clean_text(f"{given} {family}".strip()) or name
        if full:
            authors_full.append(full)
        for aff_obj in author.get("affiliation") or []:
            if isinstance(aff_obj, dict):
                aff = clean_text(aff_obj.get("name"))
                if aff and aff not in seen_affil:
                    seen_affil.add(aff)
                    affiliations.append(aff)

    return {
        "abstract": abstract,
        "authors_full": authors_full,
        "affiliations": affiliations,
    }


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _safe_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(x) for x in parsed if str(x).strip()]
    except (json.JSONDecodeError, TypeError):
        pass
    return []


@retry(
    retry=retry_if_exception_type((httpx.HTTPError, httpx.TimeoutException, RetryableHTTPStatusError)),
    wait=wait_exponential_jitter(initial=1.0, max=15.0),
    stop=stop_after_attempt(4),
    reraise=True,
)
async def _http_get_with_retry(
    client: httpx.AsyncClient,
    limiter: AsyncRateLimiter,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    accept_statuses: tuple[int, ...] = (200,),
    timeout: float | None = None,
) -> httpx.Response:
    await limiter.wait()
    kwargs: dict[str, Any] = {"params": params, "headers": headers}
    if timeout is not None:
        kwargs["timeout"] = timeout
    resp = await client.get(url, **kwargs)
    if resp.status_code in {429, 500, 502, 503, 504}:
        raise RetryableHTTPStatusError(resp.status_code, str(resp.request.url))
    if resp.status_code not in accept_statuses:
        resp.raise_for_status()
    return resp


async def enrich_bibliography(
    *,
    resume: bool = True,
    limit: int | None = None,
    input_csv: Path | None = None,
    output_csv: Path | None = None,
    sections_jsonl: Path | None = None,
    manifest_path: Path | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run deterministic PubMed -> Europe PMC -> OA Full-Text XML -> CrossRef enrichment."""
    ensure_directories()
    run_started_utc = utc_now_iso()

    in_csv = input_csv or (PROCESSED_DIR / "cprd_bibliography.csv")
    out_csv = output_csv or (PROCESSED_DIR / "bibliography_enriched.csv")
    out_sections = sections_jsonl or (RAW_EPMC_DIR / "extracted_sections.jsonl")
    out_manifest = manifest_path or (PROCESSED_DIR / "enrichment_manifest.json")

    epmc_search_dir = RAW_EPMC_DIR / "search"
    epmc_fulltext_dir = RAW_EPMC_DIR / "fulltext"
    crossref_dir = RAW_EPMC_DIR / "crossref"
    for d in (RAW_PUBMED_DIR, RAW_EPMC_DIR, epmc_search_dir, epmc_fulltext_dir, crossref_dir):
        d.mkdir(parents=True, exist_ok=True)

    rows = read_csv_records(in_csv)
    if limit is not None:
        rows = rows[:limit]

    mailto = os.environ.get("CPRD_CROSSREF_MAILTO", "research@illingani.co.uk")
    ncbi_api_key = os.environ.get("NCBI_API_KEY", "").strip()
    crossref_headers = {
        "User-Agent": f"cprd-protocol-adherence/0.1 (mailto:{mailto})",
        "Accept": "application/json",
    }

    pubmed_limiter = AsyncRateLimiter(PUBMED_MAX_RPS)
    epmc_limiter = AsyncRateLimiter(EPMC_MAX_RPS)
    crossref_limiter = AsyncRateLimiter(CROSSREF_MAX_RPS)

    stats: dict[str, Any] = {
        "run_started_utc": run_started_utc,
        "input_csv": str(in_csv),
        "output_csv": str(out_csv),
        "extracted_sections_jsonl": str(out_sections),
        "limit_applied": limit,
        "resume": resume,
        "total_input_records": len(rows),
        "ncbi_idconv": {
            "records_missing_pmid_with_doi": 0,
            "unique_dois_queried": 0,
            "cached_dois_reused": 0,
            "batches_fetched": 0,
            "dois_resolved_to_pmid": 0,
            "dois_resolved_to_pmcid": 0,
            "failed_batches": 0,
        },
        "pubmed": {
            "records_with_numeric_pmid": 0,
            "unique_numeric_pmids": 0,
            "cached_pmids_reused": 0,
            "batches_fetched": 0,
            "pmids_resolved": 0,
            "pmids_unresolved": 0,
            "failed_batches": 0,
        },
        "epmc_doi": {
            "queries_attempted": 0,
            "cached_reused": 0,
            "hits_resolved": 0,
            "no_hits": 0,
            "errors": 0,
        },
        "epmc_title_year_fallback": {
            "attempted": 0,
            "cached_reused": 0,
            "accepted": 0,
            "rejected": 0,
            "no_hits": 0,
            "errors": 0,
            "rejected_reasons": {},
            "rejected_samples": [],
        },
        "ncbi_pmc_efetch": {
            "uncached_pmcids_queued": 0,
            "batches_fetched": 0,
            "failed_batches": 0,
            "fetched_xml_200": 0,
            "unavailable_no_body": 0,
        },
        "epmc_fulltext_xml": {
            "eligible_pmcid_records": 0,
            "cached_xml_reused": 0,
            "fetched_xml_200": 0,
            "unavailable_or_non_oa": 0,
            "errors": 0,
        },
        "crossref": {
            "queries_attempted": 0,
            "cached_reused": 0,
            "abstracts_recovered": 0,
            "no_abstract_or_404": 0,
            "errors": 0,
        },
    }

    # Per-record working enrichment state keyed by bibcite_id string
    state: dict[str, dict[str, Any]] = {}
    for row in rows:
        bid = str(row["bibcite_id"])
        state[bid] = {
            "sources": [],
            "pmcid": "",
            "abstract": "",
            "authors_full": [],
            "affiliations": [],
            "grant_strings": [],
            "is_open_access": None,
            "oa_fulltext_available": False,
            "methods_text_full": "",
            "ethics_text_full": "",
            "results_text_full": "",
            "protocol_scan_text": "",
            "pubmed_resolved": False,
            "epmc_doi_resolved": False,
        }

    # ------------------------------------------------------------------
    # Stage 0.5: Batch DOI -> PMID/PMCID pre-resolution (NCBI ID Converter)
    # Never mutates CPRD-native CSV `pmid` column; held in memory only.
    # ------------------------------------------------------------------
    idconv_by_doi: dict[str, dict[str, str]] = {}
    if resume:
        for idconv_path in sorted(RAW_PUBMED_DIR.glob("idconv_*.json")):
            try:
                idconv_payload = read_json(idconv_path)
            except Exception:  # noqa: BLE001
                continue
            for rec in idconv_payload.get("records") or []:
                if not isinstance(rec, dict):
                    continue
                req_doi = clean_text(
                    str(rec.get("requested-id") or rec.get("doi") or "")
                ).lower()
                if not req_doi:
                    continue
                idconv_by_doi[req_doi] = {
                    "pmid": clean_text(str(rec.get("pmid") or "")),
                    "pmcid": normalize_pmcid(rec.get("pmcid")),
                }

    dois_missing_pmid: list[str] = []
    for row in rows:
        pmid_clean = clean_text(row.get("pmid"))
        doi_clean = clean_text(row.get("doi"))
        if doi_clean and not _NUMERIC_PMID_RE.match(pmid_clean):
            stats["ncbi_idconv"]["records_missing_pmid_with_doi"] += 1
            dois_missing_pmid.append(doi_clean)

    unique_idconv_dois = _dedupe_preserve_order(
        [d.lower() for d in dois_missing_pmid]
    )
    stats["ncbi_idconv"]["unique_dois_queried"] = len(unique_idconv_dois)

    dois_to_convert: list[str] = []
    for d_low in unique_idconv_dois:
        if resume and d_low in idconv_by_doi:
            stats["ncbi_idconv"]["cached_dois_reused"] += 1
        else:
            dois_to_convert.append(d_low)

    # ------------------------------------------------------------------
    # Stage 1: PubMed E-utilities batched efetch (<= 150 PMIDs/request)
    # ------------------------------------------------------------------
    pubmed_by_pmid: dict[str, dict[str, Any]] = {}
    unresolved_marker_path = RAW_PUBMED_DIR / "unresolved_pmids.json"
    previously_unresolved: set[str] = set()
    if resume:
        for xml_path in sorted(RAW_PUBMED_DIR.glob("batch_*.xml")):
            parsed_batch = parse_pubmed_xml(xml_path.read_text(encoding="utf-8"))
            pubmed_by_pmid.update(parsed_batch)
        if unresolved_marker_path.exists():
            try:
                previously_unresolved = set(read_json(unresolved_marker_path))
            except Exception:  # noqa: BLE001
                previously_unresolved = set()

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=True) as client:
        if dois_to_convert:
            idconv_batches = [
                dois_to_convert[i : i + PUBMED_BATCH_SIZE]
                for i in range(0, len(dois_to_convert), PUBMED_BATCH_SIZE)
            ]
            pbar = tqdm(total=len(idconv_batches), desc="NCBI IDConv DOI batches", unit="batch")
            for batch in idconv_batches:
                batch_key = _sha1_hex(",".join(sorted(batch)))[:12]
                batch_path = RAW_PUBMED_DIR / f"idconv_{batch_key}.json"
                params: dict[str, Any] = {
                    "ids": ",".join(batch),
                    "format": "json",
                    "tool": "cprd_protocol_adherence",
                    "email": mailto,
                }
                try:
                    resp = await _http_get_with_retry(
                        client, pubmed_limiter, NCBI_IDCONV_URL, params=params
                    )
                    payload = resp.json()
                    write_json(batch_path, payload)
                    stats["ncbi_idconv"]["batches_fetched"] += 1
                    seen_in_resp: set[str] = set()
                    for rec in payload.get("records") or []:
                        if not isinstance(rec, dict):
                            continue
                        req_doi = clean_text(
                            str(rec.get("requested-id") or rec.get("doi") or "")
                        ).lower()
                        if req_doi:
                            seen_in_resp.add(req_doi)
                            idconv_by_doi[req_doi] = {
                                "pmid": clean_text(str(rec.get("pmid") or "")),
                                "pmcid": normalize_pmcid(rec.get("pmcid")),
                            }
                    for req_doi in batch:
                        if req_doi not in seen_in_resp:
                            idconv_by_doi.setdefault(req_doi, {"pmid": "", "pmcid": ""})
                except Exception:  # noqa: BLE001
                    stats["ncbi_idconv"]["failed_batches"] += 1
                pbar.update(1)
            pbar.close()

        # Build in-memory effective PMID map & apply any idconv PMCIDs without touching CSV rows
        effective_pmid_by_bid: dict[str, str] = {}
        resolved_idconv_pmid_dois: set[str] = set()
        resolved_idconv_pmcid_dois: set[str] = set()
        for row in rows:
            bid = str(row["bibcite_id"])
            pmid_clean = clean_text(row.get("pmid"))
            if _NUMERIC_PMID_RE.match(pmid_clean):
                effective_pmid_by_bid[bid] = pmid_clean
                continue
            doi_low = clean_text(row.get("doi")).lower()
            if doi_low and doi_low in idconv_by_doi:
                conv = idconv_by_doi[doi_low]
                conv_pmid = conv.get("pmid", "")
                conv_pmcid = conv.get("pmcid", "")
                if _NUMERIC_PMID_RE.match(conv_pmid):
                    effective_pmid_by_bid[bid] = conv_pmid
                    resolved_idconv_pmid_dois.add(doi_low)
                if conv_pmcid:
                    if not state[bid]["pmcid"]:
                        state[bid]["pmcid"] = conv_pmcid
                    resolved_idconv_pmcid_dois.add(doi_low)

        stats["ncbi_idconv"]["dois_resolved_to_pmid"] = len(resolved_idconv_pmid_dois)
        stats["ncbi_idconv"]["dois_resolved_to_pmcid"] = len(resolved_idconv_pmcid_dois)

        numeric_pmids_in_rows: list[str] = []
        for row in rows:
            bid = str(row["bibcite_id"])
            eff_pmid = effective_pmid_by_bid.get(bid, "")
            if _NUMERIC_PMID_RE.match(eff_pmid):
                stats["pubmed"]["records_with_numeric_pmid"] += 1
                numeric_pmids_in_rows.append(eff_pmid)

        unique_pmids = _dedupe_preserve_order(numeric_pmids_in_rows)
        stats["pubmed"]["unique_numeric_pmids"] = len(unique_pmids)

        pmids_to_fetch: list[str] = []
        for pmid in unique_pmids:
            if pmid in pubmed_by_pmid or (resume and pmid in previously_unresolved):
                stats["pubmed"]["cached_pmids_reused"] += 1
            else:
                pmids_to_fetch.append(pmid)

        if pmids_to_fetch:
            batches = [
                pmids_to_fetch[i : i + PUBMED_BATCH_SIZE]
                for i in range(0, len(pmids_to_fetch), PUBMED_BATCH_SIZE)
            ]
            pbar = tqdm(total=len(batches), desc="PubMed efetch batches", unit="batch")
            for batch in batches:
                batch_key = _sha1_hex(",".join(sorted(batch)))[:12]
                batch_path = RAW_PUBMED_DIR / f"batch_{batch_key}.xml"
                params = {
                    "db": "pubmed",
                    "id": ",".join(batch),
                    "retmode": "xml",
                    "tool": "cprd_protocol_adherence",
                    "email": mailto,
                }
                if ncbi_api_key:
                    params["api_key"] = ncbi_api_key
                try:
                    resp = await _http_get_with_retry(
                        client, pubmed_limiter, PUBMED_EFETCH_URL, params=params
                    )
                    xml_body = resp.text
                    batch_path.write_text(xml_body, encoding="utf-8")
                    parsed_batch = parse_pubmed_xml(xml_body)
                    pubmed_by_pmid.update(parsed_batch)
                    stats["pubmed"]["batches_fetched"] += 1
                    for pmid in batch:
                        if pmid not in parsed_batch:
                            previously_unresolved.add(pmid)
                except Exception:  # noqa: BLE001
                    stats["pubmed"]["failed_batches"] += 1
                pbar.update(1)
            pbar.close()
            write_json(unresolved_marker_path, sorted(previously_unresolved))

        # Apply PubMed results to state
        resolved_pmids_set: set[str] = set()
        unresolved_pmids_set: set[str] = set()
        for row in rows:
            bid = str(row["bibcite_id"])
            eff_pmid = effective_pmid_by_bid.get(bid, "")
            if not _NUMERIC_PMID_RE.match(eff_pmid):
                continue
            pm_rec = pubmed_by_pmid.get(eff_pmid)
            if pm_rec:
                resolved_pmids_set.add(eff_pmid)
                st = state[bid]
                st["pubmed_resolved"] = True
                st["sources"].append("pubmed")
                if pm_rec["abstract"]:
                    st["abstract"] = pm_rec["abstract"]
                if pm_rec["pmcid"]:
                    st["pmcid"] = pm_rec["pmcid"]
                if pm_rec["authors_full"]:
                    st["authors_full"] = list(pm_rec["authors_full"])
                if pm_rec["affiliations"]:
                    st["affiliations"] = list(pm_rec["affiliations"])
                if pm_rec["grant_strings"]:
                    st["grant_strings"] = list(pm_rec["grant_strings"])
            else:
                unresolved_pmids_set.add(eff_pmid)
        stats["pubmed"]["pmids_resolved"] = len(resolved_pmids_set)
        stats["pubmed"]["pmids_unresolved"] = len(unresolved_pmids_set)

        # --------------------------------------------------------------
        # Stage 2A: Europe PMC REST API by exact DOI
        # (for records still lacking abstract OR missing pmcid where DOI exists)
        # --------------------------------------------------------------
        epmc_sem = asyncio.Semaphore(EPMC_CONCURRENCY)

        async def _epmc_doi_lookup(row: dict[str, Any]) -> None:
            bid = str(row["bibcite_id"])
            st = state[bid]
            doi = clean_text(row.get("doi"))
            if not doi:
                return
            if st["abstract"] and st["pmcid"]:
                return

            stats["epmc_doi"]["queries_attempted"] += 1
            cache_path = epmc_search_dir / f"doi_{_sha1_hex(doi.lower())[:16]}.json"
            payload: dict[str, Any] | None = None
            if resume and cache_path.exists():
                try:
                    payload = read_json(cache_path)
                    stats["epmc_doi"]["cached_reused"] += 1
                except Exception:  # noqa: BLE001
                    payload = None

            if payload is None:
                async with epmc_sem:
                    try:
                        resp = await _http_get_with_retry(
                            client,
                            epmc_limiter,
                            EPMC_SEARCH_URL,
                            params={
                                "query": f'DOI:"{doi}"',
                                "resultType": "core",
                                "format": "json",
                                "pageSize": 5,
                            },
                        )
                        payload = resp.json()
                        write_json(cache_path, payload)
                    except Exception:  # noqa: BLE001
                        stats["epmc_doi"]["errors"] += 1
                        return

            results = (payload.get("resultList") or {}).get("result") or []
            matched_hit: dict[str, Any] | None = None
            doi_lower = doi.lower()
            for candidate in results:
                cand_doi = clean_text(str(candidate.get("doi") or "")).lower()
                if cand_doi == doi_lower:
                    matched_hit = candidate
                    break
            if matched_hit is None and results:
                matched_hit = results[0]

            if matched_hit is None:
                stats["epmc_doi"]["no_hits"] += 1
                return

            stats["epmc_doi"]["hits_resolved"] += 1
            st["epmc_doi_resolved"] = True
            parsed = _parse_epmc_hit(matched_hit)
            if "epmc_doi" not in st["sources"]:
                st["sources"].append("epmc_doi")
            if not st["abstract"] and parsed["abstract"]:
                st["abstract"] = parsed["abstract"]
            if not st["pmcid"] and parsed["pmcid"]:
                st["pmcid"] = parsed["pmcid"]
            if parsed["is_open_access"]:
                st["is_open_access"] = True
            elif st["is_open_access"] is None:
                st["is_open_access"] = False
            if not st["authors_full"] and parsed["authors_full"]:
                st["authors_full"] = parsed["authors_full"]
            if not st["affiliations"] and parsed["affiliations"]:
                st["affiliations"] = parsed["affiliations"]

        doi_rows = [
            r
            for r in rows
            if clean_text(r.get("doi"))
            and (not state[str(r["bibcite_id"])]["abstract"] or not state[str(r["bibcite_id"])]["pmcid"])
        ]
        if doi_rows:
            pbar = tqdm(total=len(doi_rows), desc="Europe PMC DOI lookup", unit="rec")
            for idx in range(0, len(doi_rows), 25):
                batch = doi_rows[idx : idx + 25]
                await asyncio.gather(*[_epmc_doi_lookup(r) for r in batch])
                pbar.update(len(batch))
            pbar.close()

        # --------------------------------------------------------------
        # Stage 2B: Europe PMC TITLE + PUB_YEAR fallback
        # ONLY when both PMID and DOI are absent or unresolved
        # --------------------------------------------------------------
        def _record_fallback_rejection(
            bid: str,
            reason: str,
            ratio: float,
            cprd_year: str,
            cand_year: int | None,
            cand_title: str,
        ) -> None:
            fb_stats = stats["epmc_title_year_fallback"]
            fb_stats["rejected"] += 1
            reasons_map: dict[str, int] = fb_stats["rejected_reasons"]
            reasons_map[reason] = reasons_map.get(reason, 0) + 1
            if len(fb_stats["rejected_samples"]) < 25:
                fb_stats["rejected_samples"].append(
                    {
                        "bibcite_id": bid,
                        "reason": reason,
                        "title_ratio": round(ratio, 2),
                        "cprd_year": cprd_year,
                        "epmc_year": cand_year,
                        "epmc_title": cand_title[:200],
                    }
                )

        async def _epmc_title_year_lookup(row: dict[str, Any]) -> None:
            bid = str(row["bibcite_id"])
            st = state[bid]
            # Strict guard: only when BOTH PMID and DOI are absent/unresolved
            if st["pubmed_resolved"] or st["epmc_doi_resolved"]:
                return
            if st["abstract"] and st["pmcid"]:
                return

            cprd_title = clean_text(row.get("title"))
            cprd_year = clean_text(row.get("publication_year"))
            if not cprd_title:
                return

            stats["epmc_title_year_fallback"]["attempted"] += 1
            if _parse_int_year(cprd_year) is None:
                _record_fallback_rejection(bid, "missing_year", 0.0, cprd_year, None, "")
                return

            escaped_title = cprd_title.replace("\\", " ").replace('"', " ").strip()
            cache_key = _sha1_hex(f"{normalize_title_for_match(cprd_title)}|{cprd_year}")[:16]
            cache_path = epmc_search_dir / f"title_{cache_key}.json"
            payload: dict[str, Any] | None = None
            if resume and cache_path.exists():
                try:
                    payload = read_json(cache_path)
                    stats["epmc_title_year_fallback"]["cached_reused"] += 1
                except Exception:  # noqa: BLE001
                    payload = None

            if payload is None:
                async with epmc_sem:
                    try:
                        resp = await _http_get_with_retry(
                            client,
                            epmc_limiter,
                            EPMC_SEARCH_URL,
                            params={
                                "query": f'TITLE:"{escaped_title}"',
                                "resultType": "core",
                                "format": "json",
                                "pageSize": 10,
                            },
                        )
                        payload = resp.json()
                        write_json(cache_path, payload)
                    except Exception:  # noqa: BLE001
                        stats["epmc_title_year_fallback"]["errors"] += 1
                        return

            results = (payload.get("resultList") or {}).get("result") or []
            if not results:
                stats["epmc_title_year_fallback"]["no_hits"] += 1
                return

            best_accepted: tuple[float, dict[str, Any]] | None = None
            best_rejected: tuple[float, str, int | None, str] | None = None

            for cand in results:
                parsed = _parse_epmc_hit(cand)
                ok, ratio, _ydiff, reason = evaluate_epmc_title_year_match(
                    cprd_title,
                    cprd_year,
                    parsed["title"],
                    parsed["pub_year"],
                )
                if ok:
                    if best_accepted is None or ratio > best_accepted[0]:
                        best_accepted = (ratio, parsed)
                else:
                    if best_rejected is None or ratio > best_rejected[0]:
                        best_rejected = (ratio, reason, parsed["pub_year"], parsed["title"])

            if best_accepted is None:
                if best_rejected is not None:
                    _record_fallback_rejection(
                        bid,
                        best_rejected[1],
                        best_rejected[0],
                        cprd_year,
                        best_rejected[2],
                        best_rejected[3],
                    )
                return

            stats["epmc_title_year_fallback"]["accepted"] += 1
            parsed = best_accepted[1]
            if "epmc_title_year" not in st["sources"]:
                st["sources"].append("epmc_title_year")
            if not st["abstract"] and parsed["abstract"]:
                st["abstract"] = parsed["abstract"]
            if not st["pmcid"] and parsed["pmcid"]:
                st["pmcid"] = parsed["pmcid"]
            if parsed["is_open_access"]:
                st["is_open_access"] = True
            elif st["is_open_access"] is None:
                st["is_open_access"] = False
            if not st["authors_full"] and parsed["authors_full"]:
                st["authors_full"] = parsed["authors_full"]
            if not st["affiliations"] and parsed["affiliations"]:
                st["affiliations"] = parsed["affiliations"]

        fallback_rows = [
            r
            for r in rows
            if not state[str(r["bibcite_id"])]["pubmed_resolved"]
            and not state[str(r["bibcite_id"])]["epmc_doi_resolved"]
            and (not state[str(r["bibcite_id"])]["abstract"] or not state[str(r["bibcite_id"])]["pmcid"])
        ]
        if fallback_rows:
            pbar = tqdm(total=len(fallback_rows), desc="Europe PMC Title+Year fallback", unit="rec")
            for idx in range(0, len(fallback_rows), 25):
                batch = fallback_rows[idx : idx + 25]
                await asyncio.gather(*[_epmc_title_year_lookup(r) for r in batch])
                pbar.update(len(batch))
            pbar.close()

        # --------------------------------------------------------------
        # Stage 3A: Batched NCBI PMC efetch (db=pmc, <= 20 PMCIDs/call)
        # Stage 3B: Europe PMC /fullTextXML fallback for remaining OA/failed
        # --------------------------------------------------------------
        pmcid_rows = [r for r in rows if state[str(r["bibcite_id"])]["pmcid"]]
        is_oa_by_pmcid: dict[str, bool] = {}
        eligible_pmcids: list[str] = []
        for r in pmcid_rows:
            st = state[str(r["bibcite_id"])]
            pmcid = st["pmcid"]
            if st["is_open_access"] is False:
                continue
            if st["is_open_access"] is True:
                is_oa_by_pmcid[pmcid] = True
            else:
                is_oa_by_pmcid.setdefault(pmcid, False)
            eligible_pmcids.append(pmcid)

        unique_eligible_pmcids = _dedupe_preserve_order(eligible_pmcids)
        uncached_pmcids: list[str] = []
        for pmcid in unique_eligible_pmcids:
            xml_path = epmc_fulltext_dir / f"{pmcid}.xml"
            unavail_path = epmc_fulltext_dir / f"{pmcid}.unavailable.json"
            if resume and (xml_path.exists() or unavail_path.exists()):
                continue
            uncached_pmcids.append(pmcid)

        stats["ncbi_pmc_efetch"]["uncached_pmcids_queued"] = len(uncached_pmcids)
        ncbi_failed_pmcids: set[str] = set()

        if uncached_pmcids:
            pmc_batches = [
                uncached_pmcids[i : i + PMC_EFETCH_BATCH_SIZE]
                for i in range(0, len(uncached_pmcids), PMC_EFETCH_BATCH_SIZE)
            ]
            pbar = tqdm(total=len(pmc_batches), desc="NCBI PMC efetch XML", unit="batch")
            xml_parser = etree.XMLParser(recover=True, resolve_entities=False)
            for batch in pmc_batches:
                params = {
                    "db": "pmc",
                    "id": ",".join(batch),
                    "retmode": "xml",
                    "tool": "cprd_protocol_adherence",
                    "email": mailto,
                }
                if ncbi_api_key:
                    params["api_key"] = ncbi_api_key
                try:
                    resp = await _http_get_with_retry(
                        client,
                        pubmed_limiter,
                        PUBMED_EFETCH_URL,
                        params=params,
                        timeout=PMC_EFETCH_TIMEOUT_SECONDS,
                    )
                    stats["ncbi_pmc_efetch"]["batches_fetched"] += 1
                    root = etree.fromstring((resp.text or "").encode("utf-8"), parser=xml_parser)
                    articles: list[etree._Element] = []
                    if root is not None:
                        if _local_tag(root) == "article":
                            articles = [root]
                        else:
                            articles = [c for c in root if _local_tag(c) == "article"]
                            if not articles:
                                articles = list(root.xpath(".//*[local-name()='article']"))

                    seen_in_batch: set[str] = set()
                    for art in articles:
                        art_pmcid = ""
                        id_nodes = art.xpath(
                            "./*[local-name()='front']/*[local-name()='article-meta']/*[local-name()='article-id']"
                        )
                        id_map: dict[str, str] = {}
                        for id_node in id_nodes:
                            ptype = (id_node.get("pub-id-type") or "").strip().lower()
                            val = _element_text(id_node)
                            if ptype and val:
                                id_map[ptype] = val
                        for key in ("pmcid", "pmc", "pmcaid"):
                            if key in id_map:
                                art_pmcid = normalize_pmcid(id_map[key])
                                break
                        if not art_pmcid and len(batch) == 1:
                            art_pmcid = batch[0]
                        if not art_pmcid:
                            continue

                        seen_in_batch.add(art_pmcid)
                        xml_path = epmc_fulltext_dir / f"{art_pmcid}.xml"
                        unavail_path = epmc_fulltext_dir / f"{art_pmcid}.unavailable.json"
                        has_body = bool(art.xpath("./*[local-name()='body']"))
                        if has_body:
                            xml_path.write_text(
                                etree.tostring(art, encoding="unicode"),
                                encoding="utf-8",
                            )
                            stats["ncbi_pmc_efetch"]["fetched_xml_200"] += 1
                        elif not is_oa_by_pmcid.get(art_pmcid, False):
                            write_json(
                                unavail_path,
                                {
                                    "pmcid": art_pmcid,
                                    "status_code": "ncbi_no_body",
                                    "checked_utc": utc_now_iso(),
                                },
                            )
                            stats["ncbi_pmc_efetch"]["unavailable_no_body"] += 1

                    # Mark PMCIDs absent from NCBI response when not explicitly OA
                    for req_pmcid in batch:
                        if req_pmcid not in seen_in_batch and not is_oa_by_pmcid.get(req_pmcid, False):
                            unavail_path = epmc_fulltext_dir / f"{req_pmcid}.unavailable.json"
                            if not unavail_path.exists():
                                write_json(
                                    unavail_path,
                                    {
                                        "pmcid": req_pmcid,
                                        "status_code": "ncbi_no_body",
                                        "checked_utc": utc_now_iso(),
                                    },
                                )
                                stats["ncbi_pmc_efetch"]["unavailable_no_body"] += 1
                except Exception:  # noqa: BLE001
                    stats["ncbi_pmc_efetch"]["failed_batches"] += 1
                    ncbi_failed_pmcids.update(batch)
                pbar.update(1)
            pbar.close()

        # Stage 3B: EPMC /fullTextXML for remaining uncached OA or NCBI-failed PMCIDs
        epmc_fallback_pmcids = [
            pmcid
            for pmcid in uncached_pmcids
            if not (epmc_fulltext_dir / f"{pmcid}.xml").exists()
            and not (epmc_fulltext_dir / f"{pmcid}.unavailable.json").exists()
            and (is_oa_by_pmcid.get(pmcid, False) or pmcid in ncbi_failed_pmcids)
        ]

        async def _epmc_fetch_one_pmcid(pmcid: str) -> None:
            xml_path = epmc_fulltext_dir / f"{pmcid}.xml"
            unavail_path = epmc_fulltext_dir / f"{pmcid}.unavailable.json"
            url = EPMC_FULLTEXT_URL_TMPL.format(pmcid=quote(pmcid, safe=""))
            async with epmc_sem:
                try:
                    resp = await _http_get_with_retry(
                        client,
                        epmc_limiter,
                        url,
                        accept_statuses=(200, 404, 403),
                    )
                except Exception:  # noqa: BLE001
                    stats["epmc_fulltext_xml"]["errors"] += 1
                    return

            body = resp.text or ""
            if resp.status_code == 200 and "<article" in body.lower():
                xml_path.write_text(body, encoding="utf-8")
                stats["epmc_fulltext_xml"]["fetched_xml_200"] += 1
            else:
                write_json(
                    unavail_path,
                    {
                        "pmcid": pmcid,
                        "status_code": resp.status_code,
                        "checked_utc": utc_now_iso(),
                    },
                )

        if epmc_fallback_pmcids:
            pbar = tqdm(
                total=len(epmc_fallback_pmcids),
                desc="Europe PMC OA fullTextXML fallback",
                unit="rec",
            )
            for idx in range(0, len(epmc_fallback_pmcids), 25):
                batch = epmc_fallback_pmcids[idx : idx + 25]
                await asyncio.gather(*[_epmc_fetch_one_pmcid(p) for p in batch])
                pbar.update(len(batch))
            pbar.close()

        # Apply cached/fetched full-text XML sections to all eligible rows
        pre_existing_set = set(unique_eligible_pmcids) - set(uncached_pmcids)
        for row in pmcid_rows:
            bid = str(row["bibcite_id"])
            st = state[bid]
            pmcid = st["pmcid"]
            if st["is_open_access"] is False:
                stats["epmc_fulltext_xml"]["unavailable_or_non_oa"] += 1
                continue

            stats["epmc_fulltext_xml"]["eligible_pmcid_records"] += 1
            xml_path = epmc_fulltext_dir / f"{pmcid}.xml"
            if xml_path.exists():
                if pmcid in pre_existing_set:
                    stats["epmc_fulltext_xml"]["cached_xml_reused"] += 1
                xml_body = xml_path.read_text(encoding="utf-8")
                sections = extract_epmc_fulltext_sections(xml_body)
                st["oa_fulltext_available"] = True
                st["is_open_access"] = True
                st["methods_text_full"] = sections["methods_text_full"]
                st["ethics_text_full"] = sections["ethics_text_full"]
                st["results_text_full"] = sections["results_text_full"]
                st["protocol_scan_text"] = extract_epmc_protocol_scan_text(xml_body)
                if "epmc_oa" not in st["sources"]:
                    st["sources"].append("epmc_oa")
            else:
                stats["epmc_fulltext_xml"]["unavailable_or_non_oa"] += 1

        # --------------------------------------------------------------
        # Stage 4: CrossRef API last-resort fallback for DOI records lacking abstract
        # --------------------------------------------------------------
        async def _crossref_lookup(row: dict[str, Any]) -> None:
            bid = str(row["bibcite_id"])
            st = state[bid]
            doi = clean_text(row.get("doi"))
            if not doi or st["abstract"]:
                return

            stats["crossref"]["queries_attempted"] += 1
            cache_path = crossref_dir / f"cr_{_sha1_hex(doi.lower())[:16]}.json"
            payload: dict[str, Any] | None = None
            if resume and cache_path.exists():
                try:
                    payload = read_json(cache_path)
                    stats["crossref"]["cached_reused"] += 1
                except Exception:  # noqa: BLE001
                    payload = None

            if payload is None:
                url = CROSSREF_WORK_URL_TMPL.format(doi=quote(doi, safe=""))
                async with epmc_sem:
                    try:
                        resp = await _http_get_with_retry(
                            client,
                            crossref_limiter,
                            url,
                            headers=crossref_headers,
                            accept_statuses=(200, 404),
                        )
                        if resp.status_code == 200:
                            payload = resp.json()
                        else:
                            payload = {"status": "not_found", "http_status": resp.status_code}
                        write_json(cache_path, payload)
                    except Exception:  # noqa: BLE001
                        stats["crossref"]["errors"] += 1
                        return

            msg = payload.get("message")
            if not isinstance(msg, dict):
                stats["crossref"]["no_abstract_or_404"] += 1
                return

            parsed = _parse_crossref_message(msg)
            if parsed["abstract"]:
                st["abstract"] = parsed["abstract"]
                stats["crossref"]["abstracts_recovered"] += 1
                if "crossref" not in st["sources"]:
                    st["sources"].append("crossref")
            else:
                stats["crossref"]["no_abstract_or_404"] += 1

            if not st["authors_full"] and parsed["authors_full"]:
                st["authors_full"] = parsed["authors_full"]
            if not st["affiliations"] and parsed["affiliations"]:
                st["affiliations"] = parsed["affiliations"]

        crossref_rows = [
            r
            for r in rows
            if clean_text(r.get("doi")) and not state[str(r["bibcite_id"])]["abstract"]
        ]
        if crossref_rows:
            pbar = tqdm(total=len(crossref_rows), desc="CrossRef fallback", unit="rec")
            for idx in range(0, len(crossref_rows), 25):
                batch = crossref_rows[idx : idx + 25]
                await asyncio.gather(*[_crossref_lookup(r) for r in batch])
                pbar.update(len(batch))
            pbar.close()

    # ------------------------------------------------------------------
    # Stage 5: Assemble bibliography_enriched.csv & extracted_sections.jsonl
    # ------------------------------------------------------------------
    enriched_ts = utc_now_iso()
    enriched_rows: list[dict[str, Any]] = []
    sections_records: list[dict[str, Any]] = []

    source_counts: dict[str, int] = {}
    coverage = {
        "with_abstract": 0,
        "with_pmcid": 0,
        "with_oa_fulltext": 0,
        "with_methods_text": 0,
        "with_ethics_text": 0,
        "with_results_text": 0,
        "with_authors_full": 0,
        "with_affiliations": 0,
        "with_enriched_protocol_ids": 0,
        "with_any_protocol_ids": 0,
    }

    for row in rows:
        bid_str = str(row["bibcite_id"])
        st = state[bid_str]
        enriched_source = "+".join(st["sources"]) if st["sources"] else "none"
        source_counts[enriched_source] = source_counts.get(enriched_source, 0) + 1

        methods_full = st["methods_text_full"]
        ethics_full = st["ethics_text_full"]
        results_full = st["results_text_full"]

        # Extract protocol IDs from enriched abstract, OA Methods & Ethics, full-body XML scan
        # (excluding References), plus any CPRD-contextualised grant strings.
        enriched_id_parts = [
            st["abstract"],
            methods_full,
            ethics_full,
            st["protocol_scan_text"],
            "\n".join(st["grant_strings"]),
        ]
        enriched_protocol_ids = _dedupe_preserve_order(
            extract_protocol_ids("\n".join(p for p in enriched_id_parts if p))
        )
        native_protocol_ids = _safe_json_list(row.get("protocol_ids_cprd_native_json"))
        all_protocol_ids = _dedupe_preserve_order(
            native_protocol_ids + enriched_protocol_ids
        )

        if st["abstract"]:
            coverage["with_abstract"] += 1
        if st["pmcid"]:
            coverage["with_pmcid"] += 1
        if st["oa_fulltext_available"]:
            coverage["with_oa_fulltext"] += 1
        if methods_full:
            coverage["with_methods_text"] += 1
        if ethics_full:
            coverage["with_ethics_text"] += 1
        if results_full:
            coverage["with_results_text"] += 1
        if st["authors_full"]:
            coverage["with_authors_full"] += 1
        if st["affiliations"]:
            coverage["with_affiliations"] += 1
        if enriched_protocol_ids:
            coverage["with_enriched_protocol_ids"] += 1
        if all_protocol_ids:
            coverage["with_any_protocol_ids"] += 1

        if st["oa_fulltext_available"] or methods_full or ethics_full or results_full:
            sections_records.append(
                {
                    "bibcite_id": int(bid_str) if bid_str.isdigit() else bid_str,
                    "pmcid": st["pmcid"],
                    "oa_fulltext_available": bool(st["oa_fulltext_available"]),
                    "methods_text_full": methods_full,
                    "ethics_text_full": ethics_full,
                    "results_text_full": results_full,
                    "enriched_protocol_ids": enriched_protocol_ids,
                    "extracted_utc": enriched_ts,
                }
            )

        out_row = {col: row.get(col, "") for col in BIBLIOGRAPHY_COLUMNS}
        out_row.update(
            {
                "enriched_source": enriched_source,
                "enriched_pmcid": st["pmcid"],
                "enriched_abstract": st["abstract"],
                "enriched_authors_full": "; ".join(st["authors_full"]),
                "enriched_affiliations_json": json.dumps(st["affiliations"], ensure_ascii=False),
                "enriched_oa_fulltext_available": "True" if st["oa_fulltext_available"] else "False",
                "enriched_methods_text": methods_full[:METHODS_CSV_MAX_CHARS],
                "enriched_ethics_text": ethics_full[:ETHICS_CSV_MAX_CHARS],
                "enriched_protocol_ids_json": json.dumps(enriched_protocol_ids, ensure_ascii=False),
                "all_extracted_protocol_ids_json": json.dumps(all_protocol_ids, ensure_ascii=False),
                "enriched_utc": enriched_ts,
            }
        )
        enriched_rows.append(out_row)

    sections_written = write_jsonl(out_sections, sections_records)
    csv_rows_written = write_csv_records(
        out_csv, enriched_rows, ENRICHED_BIBLIOGRAPHY_COLUMNS
    )

    stats["run_completed_utc"] = utc_now_iso()
    stats["rows_written"] = csv_rows_written
    stats["sections_jsonl_rows_written"] = sections_written
    stats["enrichment_source_counts"] = source_counts
    stats["coverage"] = coverage

    write_json(out_manifest, stats)
    return enriched_rows, stats


def rescan_cached_xml_protocol_ids(
    *,
    enriched_csv: Path | None = None,
    fulltext_dir: Path | None = None,
) -> dict[str, Any]:
    """Offline re-scan of cached full-text XMLs and text columns to update protocol IDs in `bibliography_enriched.csv`.

    Scans full-body `<sec>`, `<notes>`, `<fn-group>`, `<ack>`, and `<article-meta>` (excluding
    `<ref-list>`) without CSV truncation when populating `enriched_protocol_ids_json` and
    `all_extracted_protocol_ids_json`. Does not hit external APIs or touch `extracted_sections.jsonl`.
    """
    csv_path = enriched_csv or (PROCESSED_DIR / "bibliography_enriched.csv")
    xml_dir = fulltext_dir or (RAW_EPMC_DIR / "fulltext")
    rows = read_csv_records(csv_path)

    xml_cache: dict[str, tuple[dict[str, str], str]] = {}
    scanned_xmls = 0
    rows_updated = 0
    newly_recovered_ids: list[dict[str, Any]] = []

    for row in rows:
        bid = str(row.get("bibcite_id", ""))
        pmcid = normalize_pmcid(row.get("enriched_pmcid"))
        old_enriched = _safe_json_list(row.get("enriched_protocol_ids_json"))
        old_all = _safe_json_list(row.get("all_extracted_protocol_ids_json"))

        methods_full = str(row.get("enriched_methods_text") or "")
        ethics_full = str(row.get("enriched_ethics_text") or "")
        scan_text = ""

        if pmcid:
            xml_path = xml_dir / f"{pmcid}.xml"
            if xml_path.exists():
                if pmcid not in xml_cache:
                    xml_body = xml_path.read_text(encoding="utf-8")
                    xml_cache[pmcid] = (
                        extract_epmc_fulltext_sections(xml_body),
                        extract_epmc_protocol_scan_text(xml_body),
                    )
                    scanned_xmls += 1
                sections, scan_text = xml_cache[pmcid]
                if sections["methods_text_full"]:
                    methods_full = sections["methods_text_full"]
                if sections["ethics_text_full"]:
                    ethics_full = sections["ethics_text_full"]

        # Re-extract native IDs as well so widened ISAC/RDG/MHRA context applies consistently
        native_ids = _dedupe_preserve_order(
            _safe_json_list(row.get("protocol_ids_cprd_native_json"))
            + extract_protocol_ids(
                "\n".join(
                    p
                    for p in (
                        str(row.get("title") or ""),
                        str(row.get("topics_raw") or ""),
                    )
                    if p
                )
            )
        )
        enriched_id_parts = [
            str(row.get("enriched_abstract") or ""),
            methods_full,
            ethics_full,
            scan_text,
        ]
        new_enriched = _dedupe_preserve_order(
            old_enriched + extract_protocol_ids("\n".join(p for p in enriched_id_parts if p))
        )
        new_all = _dedupe_preserve_order(native_ids + new_enriched)

        added = [x for x in new_all if x not in set(old_all)]
        if added:
            rows_updated += 1
            newly_recovered_ids.append(
                {
                    "bibcite_id": bid,
                    "pmcid": pmcid,
                    "added_ids": added,
                    "old_all": old_all,
                    "new_all": new_all,
                }
            )

        row["enriched_protocol_ids_json"] = json.dumps(new_enriched, ensure_ascii=False)
        row["all_extracted_protocol_ids_json"] = json.dumps(new_all, ensure_ascii=False)

    write_csv_records(csv_path, rows, ENRICHED_BIBLIOGRAPHY_COLUMNS)
    return {
        "rows_total": len(rows),
        "unique_cached_xmls_scanned": scanned_xmls,
        "rows_with_new_protocol_ids": rows_updated,
        "newly_recovered_sample": newly_recovered_ids,
    }
