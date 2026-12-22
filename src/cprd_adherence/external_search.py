"""Scaled checkpointed external search (Europe PMC + OpenAlex) for unmatched CPRD protocols."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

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

from cprd_adherence import config as _cfg
from cprd_adherence.config import (
    read_csv_records,
    read_json,
    read_jsonl,
    utc_now_iso,
    write_csv_records,
    write_json,
    write_jsonl,
)
from cprd_adherence.enricher import (
    AsyncRateLimiter,
    EPMC_FULLTEXT_URL_TMPL,
    EPMC_SEARCH_URL,
    PMC_EFETCH_BATCH_SIZE,
    PUBMED_EFETCH_URL,
    PUBMED_MAX_RPS,
    RetryableHTTPStatusError,
    _ETHICS_TITLE_RE,
    _METHODS_TITLE_RE,
    _REF_TITLE_RE,
    _RESULTS_TITLE_RE,
    _element_text,
    _local_tag,
    _strip_reference_elements,
    clean_markup_abstract,
    extract_epmc_fulltext_sections,
    normalize_pmcid,
    normalize_title_for_match,
)
from cprd_adherence.linkage import (
    LINKAGE_PAIR_COLUMNS,
    TIER_PRIORITY,
    _is_background_only_occurrence,
    compute_composite_score,
    extract_approved_surnames,
    extract_bibliography_surnames,
    institution_overlap,
    is_temporally_compatible,
    match_author_surnames,
    normalize_title_for_matching,
    parse_int_year,
    parse_json_list,
    temporal_plausibility,
)
from cprd_adherence.parsers import (
    canonicalize_base_protocol_id,
    canonicalize_protocol_id,
    clean_text,
    extract_protocol_ids,
    fold_ascii,
    is_cloudflare_challenge,
    normalize_surname,
)

try:
    from cprd_adherence.parsers import protocol_id_digit_format  # type: ignore[attr-defined]
except ImportError:

    def protocol_id_digit_format(raw_id: str) -> tuple[str, int] | None:
        """Fallback matching SPEC.md §2 R1: return `(prefix, digit_count)`."""
        norm = canonicalize_protocol_id(raw_id)
        if not norm or "_" not in norm:
            return None
        prefix, rest = norm.split("_", 1)
        m = re.match(r"^(\d+)", rest)
        if not m:
            return None
        return (prefix, len(m.group(1)))


try:
    from cprd_adherence.classification import (  # type: ignore[import-not-found]
        classify_publication as _m1_classify_publication,
    )
except ImportError:
    _m1_classify_publication = None


OPENALEX_WORKS_URL = "https://api.openalex.org/works"
OPENALEX_DEFAULT_BATCH_SIZE = 38  # ~2,600 protocols -> ~69 calls (< 100 keyless daily cap)
EPMC_DEFAULT_BATCH_SIZE = 16      # ~2,600 protocols -> ~163 initial calls
EPMC_MAX_RPS = 3.5                # Strictly <= 4 req/s
EPMC_CONCURRENCY = 3
OPENALEX_MAX_RPS = 5.0
OPENALEX_CONCURRENCY = 2
HTML_MAX_RPS = 6.0
HTML_CONCURRENCY = 6
HTTP_TIMEOUT_SECONDS = 30.0
OPENALEX_SATURATION_COUNT = 1000
EPMC_SATURATION_COUNT = 100
OPENALEX_MAX_PAGES_PER_BATCH = 5

RESULTS_CONTENT_TYPES: frozenset[str] = frozenset({"original_research", "hta_nihr_report"})
ALL_CONTENT_TYPES: tuple[str, ...] = (
    "original_research",
    "hta_nihr_report",
    "published_protocol",
    "preprint",
    "letter_comment_editorial",
    "erratum_corrigendum",
    "conference_poster_abstract",
)

EXTERNAL_SEARCH_HIT_COLUMNS: list[str] = [
    "hit_id",
    "study_reference_id",
    "study_slug",
    "approval_year",
    "source_apis",
    "in_cprd_bibliography",
    "matched_bibcite_id",
    "external_pub_id",
    "pmid",
    "pmcid",
    "doi",
    "pub_year",
    "journal",
    "title",
    "authors_raw",
    "author_surname_overlap",
    "title_token_set",
    "id_match_context",
    "evidence_depth",
    "is_cross_format",
    "corroboration_passed",
    "publication_content_type",
    "is_results_publication",
    "include_in_linkage",
    "exclusion_reason",
]

LINKAGE_PAIR_UNIFIED_COLUMNS: list[str] = LINKAGE_PAIR_COLUMNS + [
    "link_origin",
    "external_pub_id",
    "publication_content_type",
    "is_results_publication",
    "include_in_primary_adherence",
    "pmid",
    "pmcid",
    "doi",
    "pub_title",
    "journal",
]

_DOI_PREFIX_RE = re.compile(r"^https?://(?:dx\.)?doi\.org/", re.IGNORECASE)
_PMCID_EXTRACT_RE = re.compile(r"(?:PMC(\d+)|/pmc/articles/(?:PMC)?(\d+))", re.IGNORECASE)
_PMID_EXTRACT_RE = re.compile(r"(\d+)$")
_AMENDMENT_SUFFIX_RE = re.compile(r"(?:[RA]\d*|V\d+)+$", re.IGNORECASE)
_EXCLUSION_MARKER_RE = re.compile(
    r"(?:\b(?:REC|IRAS|MRE|MREC|NREEC|NIBSC|MRC|NIHR|Grant|PROSPERO|SBRE|FK|UW)\b|/MRE|\b(?:NCT|ISRCTN|CRD)\d*\b)",
    re.IGNORECASE,
)
_NON_CPRD_ETHICS_CONTEXT_RE = re.compile(
    r"(?:\b(?:NIBSC|NREEC|MREC|WHO\s+International\s+Standard|research\s+ethics\s+(?:board|committee)|"
    r"institutional\s+review\s+board|university\s+of\s+hong\s+kong|jewish\s+general\s+hospital)\b)",
    re.IGNORECASE,
)
_CPRD_DOCUMENT_CONTEXT_RE = re.compile(
    r"(?:\bCPRD\b|Clinical\s+Practice\s+Research\s+Datalink|\bISAC\b|\bRDG\b|"
    r"Independent\s+Scientific\s+Advisory\s+Committee|Research\s+Data\s+Governance)",
    re.IGNORECASE,
)
_LOCAL_ID_CONTEXT_RE = re.compile(
    r"(?:\bCPRD\b|Clinical\s+Practice\s+Research\s+Datalink|\bISAC\b|\bRDG\b|"
    r"Independent\s+Scientific\s+Advisory\s+Committee|Research\s+Data\s+Governance|"
    r"Medicines\s+and\s+Healthcare\s+products\s+Regulatory\s+Agency)",
    re.IGNORECASE,
)
_FRACTION_BEFORE_RE = re.compile(r"(?:\bn\s*=\s*|\bof\s+|\bin\s+|\bonly\s+|%\s*\(?)\s*$", re.IGNORECASE)
_FRACTION_AFTER_RE = re.compile(
    r"^\s*(?:%|\(\s*\d+(?:[.,]\d+)?\s*%|\s*,\s*\d+(?:[.,]\d+)?\s*%"
    r"|\s*(?:patients?|cases?|pts|participants?|subjects?|individuals?|adults?|children|men|women|controls?|events?|deaths?|admissions?)\b)",
    re.IGNORECASE,
)
_CONF_ABSTRACT_DOI_RE = re.compile(r"(?:\.abstracts\.|btsabstracts)", re.IGNORECASE)
_CONF_ABSTRACT_BOOK_RE = re.compile(
    r"(?:\babstract\s+book\b|\bposter\s+presentations?\b|\bposter\s+sessions?\b|"
    r"\beasd\s+annual\s+meeting\b|\bannual\s+meeting\s+of\s+the\s+european\s+association\b)",
    re.IGNORECASE,
)

# Deterministic fallback classification regexes (R3 parity when M1 classification.py unavailable)
_ERRATUM_TITLE_RE = re.compile(
    r"^(?:erratum|corrigendum|correction|retraction|retracted|expression\s+of\s+concern|"
    r"author\s+correction|publisher\s+correction|errata)\b|"
    r"\b(?:erratum|corrigendum|publisher\s+correction|author\s+correction)\b",
    re.IGNORECASE,
)
_PROTOCOL_TITLE_RE = re.compile(
    r"(?:\bstudy\s+protocol\b|\bprotocol\s+for\s+(?:a|an|the)\b|:\s*(?:a\s+)?(?:study\s+)?protocol\b|"
    r"\bresearch\s+protocol\b)",
    re.IGNORECASE,
)
_PROTOCOL_FALSE_POSITIVE_RE = re.compile(
    r"(?:treatment\s+protocol|cascade[- ]testing\s+protocol|adherence\s+to\s+protocol|"
    r"protocoli[sz]ed|clinical\s+protocol)",
    re.IGNORECASE,
)
_LETTER_TITLE_RE = re.compile(
    r"^(?:re:|letter\s+to\s+the\s+editor|letter\s+in\s+response|correspondence(?:\s+on)?\s*:|"
    r"comment(?:ary)?\s+on\s*:|editorial\s*:|authors?['’]?\s+reply|response\s+to\s+letter|"
    r"invited\s+commentary)\b",
    re.IGNORECASE,
)
_POSTER_TITLE_RE = re.compile(
    r"^(?:posters?|abstracts?|conference\s+abstracts?|poster\s+presentations?|meeting\s+abstracts?)\b|"
    r"\b(?:supplement\s+abstract|abstracts?\s+of\s+the\s+\d+(?:st|nd|rd|th)?\s+(?:annual|international|european))\b",
    re.IGNORECASE,
)
_HTA_JOURNAL_RE = re.compile(
    r"(?:health\s+technology\s+assessment|health\s+and\s+social\s+care\s+delivery\s+research|"
    r"public\s+health\s+research|programme\s+grants\s+for\s+applied\s+research|"
    r"efficacy\s+and\s+mechanism\s+evaluation|nihr\s+journals\s+library|nihr\s+open\s+research)",
    re.IGNORECASE,
)
_PREPRINT_JOURNAL_RE = re.compile(
    r"(?:medrxiv|biorxiv|research\s+square|ssrn|osf\s+preprints|open\s+science\s+framework|preprints\.org|authorea)",
    re.IGNORECASE,
)
_PREPRINT_DOI_RE = re.compile(
    r"^(?:10\.1101/|10\.21203/|10\.31219/|10\.2139/ssrn\.|10\.17605/osf\.io/|10\.31234/osf\.io/|10\.31222/osf\.io/)",
    re.IGNORECASE,
)
_ALL_CAPS_CONF_JOURNAL_RE = re.compile(
    r"^(?:annals\s+of\s+the\s+rheumatic\s+diseases|rheumatology|gut|thorax|heart|bmj)$",
    re.IGNORECASE,
)

_ID_CONTEXT_PRIORITY = {
    "fulltext_xml": 5,
    "title": 4,
    "abstract": 3,
    "oa_html": 2,
    "epmc_snippet": 1,
    "api_fulltext_index_unverified_text": 0,
}

_EVIDENCE_DEPTH_PRIORITY = {
    "full_text_oa": 2,
    "abstract_only": 1,
    "metadata_only": 0,
}


@dataclass(frozen=True)
class SearchPaths:
    project_root: Path
    processed_dir: Path
    raw_external_epmc_dir: Path
    raw_external_openalex_dir: Path
    raw_external_html_dir: Path
    raw_epmc_fulltext_dir: Path
    raw_epmc_sections_jsonl: Path
    external_sections_jsonl: Path
    status_jsonl: Path
    hits_csv: Path
    unified_pairs_csv: Path
    tables_dir: Path
    audit_json: Path


def resolve_search_paths(
    *,
    project_root: Path | None = None,
    processed_dir: Path | None = None,
    tables_dir: Path | None = None,
) -> SearchPaths:
    """Resolve workspace paths respecting `CPRD_PROJECT_ROOT` and explicit overrides."""
    if project_root is not None:
        root = project_root.resolve()
    else:
        env_root = os.environ.get("CPRD_PROJECT_ROOT")
        root = Path(env_root).resolve() if env_root else _cfg.PROJECT_ROOT

    proc = processed_dir.resolve() if processed_dir is not None else (root / "data" / "processed")
    raw = root / "data" / "raw"
    tbl = tables_dir.resolve() if tables_dir is not None else (root / "outputs" / "tables")
    ext_epmc = raw / "external_epmc"
    return SearchPaths(
        project_root=root,
        processed_dir=proc,
        raw_external_epmc_dir=ext_epmc,
        raw_external_openalex_dir=raw / "external_openalex",
        raw_external_html_dir=raw / "external_html",
        raw_epmc_fulltext_dir=raw / "epmc" / "fulltext",
        raw_epmc_sections_jsonl=raw / "epmc" / "extracted_sections.jsonl",
        external_sections_jsonl=ext_epmc / "extracted_sections.jsonl",
        status_jsonl=proc / "external_search_status.jsonl",
        hits_csv=proc / "external_search_hits.csv",
        unified_pairs_csv=proc / "linkage_pairs_unified.csv",
        tables_dir=tbl,
        audit_json=tbl / "external_verification_audit.json",
    )


def ensure_external_search_dirs(paths: SearchPaths) -> None:
    """Ensure all M2 cache and output directories exist."""
    for d in (
        paths.processed_dir,
        paths.raw_external_epmc_dir,
        paths.raw_external_openalex_dir,
        paths.raw_external_html_dir,
        paths.raw_epmc_fulltext_dir,
        paths.tables_dir,
    ):
        d.mkdir(parents=True, exist_ok=True)


def _sha1_hex(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    tmp_path.write_text(text, encoding="utf-8")
    tmp_path.replace(path)


def _normalize_doi(raw: str | None) -> str:
    val = clean_text(raw or "")
    if not val:
        return ""
    val = _DOI_PREFIX_RE.sub("", val).strip().lower()
    return val.rstrip(".")


def _normalize_pmid(raw: Any) -> str:
    val = clean_text(str(raw or ""))
    if not val:
        return ""
    if val.isdigit():
        return val
    m = _PMID_EXTRACT_RE.search(val.rstrip("/"))
    return m.group(1) if m else ""


def _parse_pmcid_any(raw: Any) -> str:
    val = clean_text(str(raw or ""))
    if not val:
        return ""
    m = _PMCID_EXTRACT_RE.search(val)
    if m:
        digits = m.group(1) or m.group(2)
        if digits:
            return f"PMC{digits}"
    if val.isdigit():
        return f"PMC{val}"
    return ""


def _parse_bool(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    return str(raw or "").strip().lower() in {"true", "1", "yes", "y"}


def protocol_query_variants(study_reference_id: str) -> list[str]:
    """Generate `_`, `/`, `-` separator variants for a protocol ID (no 3-digit unpadding for 6-digit IDs)."""
    canon = canonicalize_protocol_id(study_reference_id)
    if not canon:
        return []
    candidates: list[str] = [canon]
    if "_" in canon:
        prefix, rest = canon.split("_", 1)
        base_rest = _AMENDMENT_SUFFIX_RE.sub("", rest)
        if base_rest and base_rest != rest:
            candidates.append(f"{prefix}_{base_rest}")

    variants: list[str] = []
    seen: set[str] = set()
    for cid in candidates:
        for sep in ("_", "/", "-"):
            v = cid.replace("_", sep)
            if v not in seen:
                seen.add(v)
                variants.append(v)
    return variants


def build_openalex_batch_query(study_ref_ids: Sequence[str]) -> str:
    """Build OpenAlex OR-batched boolean query with CPRD context (avoiding bare 'ISAC' IEEE noise)."""
    terms: list[str] = []
    seen: set[str] = set()
    for ref in study_ref_ids:
        for v in protocol_query_variants(ref):
            if v not in seen:
                seen.add(v)
                terms.append(f'"{v}"')
    id_clause = " OR ".join(terms)
    return f'({id_clause}) AND ("CPRD" OR "Clinical Practice Research Datalink")'


def build_epmc_batch_query(study_ref_ids: Sequence[str]) -> str:
    """Build Europe PMC OR-batched boolean query with expanded ISAC/RDG/MHRA context."""
    terms: list[str] = []
    seen: set[str] = set()
    for ref in study_ref_ids:
        for v in protocol_query_variants(ref):
            if v not in seen:
                seen.add(v)
                terms.append(f'"{v}"')
    id_clause = " OR ".join(terms)
    return (
        f'({id_clause}) AND ("CPRD" OR "Clinical Practice Research Datalink" '
        f'OR "ISAC" OR "RDG" OR "Independent Scientific Advisory Committee" '
        f'OR "Research Data Governance" OR "MHRA")'
    )


def reconstruct_openalex_abstract(inverted_index: dict[str, list[int]] | None) -> str:
    """Reconstruct abstract text from OpenAlex `abstract_inverted_index`."""
    if not inverted_index or not isinstance(inverted_index, dict):
        return ""
    pos_words: list[tuple[int, str]] = []
    for word, positions in inverted_index.items():
        if not isinstance(positions, list):
            continue
        for pos in positions:
            if isinstance(pos, int) and pos >= 0:
                pos_words.append((pos, str(word)))
    if not pos_words:
        return ""
    pos_words.sort(key=lambda x: x[0])
    return clean_text(" ".join(w for _, w in pos_words))


def _is_non_pdf_http_url(url: str | None) -> bool:
    if not url:
        return False
    low = url.strip().lower()
    if not (low.startswith("http://") or low.startswith("https://")):
        return False
    path_part = low.split("?", 1)[0].split("#", 1)[0]
    if path_part.endswith(".pdf") or "/pdf/" in path_part or path_part.endswith("/pdf"):
        return False
    return True


def parse_openalex_work(work: dict[str, Any]) -> dict[str, Any]:
    """Normalise an OpenAlex work JSON object into unified publication metadata."""
    ids = work.get("ids") or {}
    doi = _normalize_doi(work.get("doi") or ids.get("doi"))
    pmid = _normalize_pmid(ids.get("pmid"))
    pmcid = _parse_pmcid_any(ids.get("pmcid"))
    title = clean_text(str(work.get("title") or work.get("display_name") or ""))
    pub_year = parse_int_year(work.get("publication_year"))
    primary_loc = work.get("primary_location") or {}
    source_obj = primary_loc.get("source") or {}
    journal = clean_text(str(source_obj.get("display_name") or ""))
    issn_isbn = clean_text(str(source_obj.get("issn_l") or ""))
    pub_type = clean_text(str(work.get("type") or "")).lower()
    abstract = reconstruct_openalex_abstract(work.get("abstract_inverted_index"))

    authors_full: list[str] = []
    affiliations: list[str] = []
    seen_aff: set[str] = set()
    for auth in work.get("authorships") or []:
        if not isinstance(auth, dict):
            continue
        author_obj = auth.get("author") or {}
        disp = clean_text(str(author_obj.get("display_name") or auth.get("raw_author_name") or ""))
        if disp:
            authors_full.append(disp)
        for inst in auth.get("institutions") or []:
            if isinstance(inst, dict):
                iname = clean_text(str(inst.get("display_name") or ""))
                if iname and iname not in seen_aff:
                    seen_aff.add(iname)
                    affiliations.append(iname)
        for raw_aff in auth.get("raw_affiliation_strings") or []:
            r_clean = clean_text(str(raw_aff or ""))
            if r_clean and r_clean not in seen_aff:
                seen_aff.add(r_clean)
                affiliations.append(r_clean)

    oa_obj = work.get("open_access") or {}
    best_oa = work.get("best_oa_location") or {}
    candidate_urls = [
        best_oa.get("landing_page_url"),
        primary_loc.get("landing_page_url"),
        oa_obj.get("oa_url"),
        best_oa.get("url"),
    ]
    oa_html_urls: list[str] = []
    seen_urls: set[str] = set()
    for u in candidate_urls:
        u_str = clean_text(str(u or ""))
        if _is_non_pdf_http_url(u_str) and u_str not in seen_urls:
            seen_urls.add(u_str)
            oa_html_urls.append(u_str)

    return {
        "source_api": "openalex",
        "openalex_id": clean_text(str(work.get("id") or "")),
        "pmid": pmid,
        "pmcid": pmcid,
        "doi": doi,
        "title": title,
        "pub_year": pub_year,
        "journal": journal,
        "issn_isbn": issn_isbn,
        "pub_types": [pub_type] if pub_type else [],
        "abstract": abstract,
        "snippet": "",
        "is_open_access": bool(oa_obj.get("is_oa")),
        "has_fulltext": bool(work.get("has_fulltext")),
        "authors_full": authors_full,
        "affiliations": affiliations,
        "oa_html_urls": oa_html_urls,
    }


def parse_epmc_search_hit(hit: dict[str, Any]) -> dict[str, Any]:
    """Normalise a Europe PMC `resultType=core` hit into unified publication metadata."""
    pmcid = _parse_pmcid_any(hit.get("pmcid"))
    pmid = _normalize_pmid(hit.get("pmid"))
    doi = _normalize_doi(hit.get("doi"))
    title = clean_text(str(hit.get("title") or ""))
    pub_year = parse_int_year(hit.get("pubYear"))
    journal = clean_text(
        str(
            ((hit.get("journalInfo") or {}).get("journal") or {}).get("title")
            or (hit.get("bookOrReportDetails") or {}).get("publisher")
            or ""
        )
    )
    issn_isbn = clean_text(
        str(((hit.get("journalInfo") or {}).get("journal") or {}).get("issn") or "")
    )
    raw_pt = (hit.get("pubTypeList") or {}).get("pubType") or []
    if isinstance(raw_pt, str):
        pub_types = [clean_text(raw_pt).lower()]
    else:
        pub_types = [clean_text(str(x)).lower() for x in raw_pt if clean_text(str(x))]
    abstract = clean_markup_abstract(hit.get("abstractText"))
    snippet = clean_text(str(hit.get("fullTextSnippet") or hit.get("snippet") or ""))
    is_oa = str(hit.get("isOpenAccess") or "").strip().upper() == "Y"

    authors_full: list[str] = []
    affiliations: list[str] = []
    seen_aff: set[str] = set()
    for author in (hit.get("authorList") or {}).get("author") or []:
        if not isinstance(author, dict):
            continue
        full = clean_text(
            author.get("fullName")
            or f"{author.get('firstName', '')} {author.get('lastName', '')}".strip()
            or author.get("collectiveName")
            or ""
        )
        if full:
            authors_full.append(full)
        for aff_obj in (author.get("authorAffiliationDetailsList") or {}).get("authorAffiliation") or []:
            if isinstance(aff_obj, dict):
                aff = clean_text(aff_obj.get("affiliation"))
                if aff and aff not in seen_aff:
                    seen_aff.add(aff)
                    affiliations.append(aff)
        leg_aff = clean_text(author.get("affiliation"))
        if leg_aff and leg_aff not in seen_aff:
            seen_aff.add(leg_aff)
            affiliations.append(leg_aff)
    if not authors_full and hit.get("authorString"):
        authors_full = [clean_text(a) for a in str(hit["authorString"]).split(",") if clean_text(a)]

    oa_html_urls: list[str] = []
    seen_urls: set[str] = set()
    for ft_url in (hit.get("fullTextUrlList") or {}).get("fullTextUrl") or []:
        if not isinstance(ft_url, dict):
            continue
        style = str(ft_url.get("documentStyle") or "").strip().lower()
        u = clean_text(str(ft_url.get("url") or ""))
        if style == "html" and _is_non_pdf_http_url(u) and u not in seen_urls:
            seen_urls.add(u)
            oa_html_urls.append(u)

    return {
        "source_api": "epmc",
        "openalex_id": "",
        "pmid": pmid,
        "pmcid": pmcid,
        "doi": doi,
        "title": title,
        "pub_year": pub_year,
        "journal": journal,
        "issn_isbn": issn_isbn,
        "pub_types": pub_types,
        "epmc_source": clean_text(str(hit.get("source") or "")).upper(),
        "page_info": clean_text(str(hit.get("pageInfo") or "")),
        "abstract": abstract,
        "snippet": snippet,
        "is_open_access": is_oa,
        "has_fulltext": is_oa or bool(pmcid),
        "authors_full": authors_full,
        "affiliations": affiliations,
        "oa_html_urls": oa_html_urls,
    }


def extract_xml_texts_for_search(xml_text: str) -> dict[str, str]:
    """Extract Methods/Ethics/Results sections AND full non-reference body/meta/notes text from JATS XML."""
    sections = extract_epmc_fulltext_sections(xml_text)
    full_non_ref = ""
    if xml_text and xml_text.strip():
        parser = etree.XMLParser(recover=True, resolve_entities=False)
        try:
            root = etree.fromstring(xml_text.encode("utf-8"), parser=parser)
        except etree.XMLSyntaxError:
            root = None
        if root is not None:
            _strip_reference_elements(root)
            chunks: list[str] = []
            for xpath_expr in (
                ".//*[local-name()='article-meta']",
                ".//*[local-name()='body']",
                ".//*[local-name()='back']//*[local-name()='ack' or local-name()='notes' or local-name()='fn-group' or local-name()='funding-group']",
            ):
                for elem in root.xpath(xpath_expr):
                    txt = clean_text(" ".join(elem.itertext()))
                    if txt:
                        chunks.append(txt)
            if not chunks:
                chunks.append(clean_text(" ".join(root.itertext())))
            full_non_ref = "\n\n".join(chunks)

    return {
        "methods_text_full": sections.get("methods_text_full", ""),
        "ethics_text_full": sections.get("ethics_text_full", ""),
        "results_text_full": sections.get("results_text_full", ""),
        "full_non_ref_text": full_non_ref,
    }


def extract_html_texts_for_search(html_text: str) -> dict[str, str]:
    """Extract non-reference body, methods, ethics, and results text from publisher OA HTML."""
    empty = {
        "methods_text_full": "",
        "ethics_text_full": "",
        "results_text_full": "",
        "full_non_ref_text": "",
    }
    if not html_text or is_cloudflare_challenge(html_text):
        return empty
    soup = BeautifulSoup(html_text, "lxml")
    for tag in soup.select("script, style, noscript, nav, footer, header, aside, svg"):
        tag.decompose()

    # Strip reference containers
    for ref_node in soup.find_all(["section", "div", "ol", "ul"]):
        if getattr(ref_node, "attrs", None) is None:
            continue
        attrs_str = " ".join(
            [str(ref_node.get("id") or ""), " ".join(ref_node.get("class") or [])]
        ).lower()
        if re.search(r"\b(?:references?|bibliography|ref-list|citation-list)\b", attrs_str):
            ref_node.decompose()
            continue
        heading = ref_node.find(["h1", "h2", "h3", "h4"])
        if heading:
            h_txt = clean_text(heading.get_text(" ", strip=True))
            if h_txt and _REF_TITLE_RE.match(h_txt) and len(ref_node.find_all(["section"])) <= 1:
                ref_node.decompose()

    container = soup.select_one("article") or soup.select_one("main") or soup.body or soup
    if container is None:
        return empty

    methods_parts: list[str] = []
    ethics_parts: list[str] = []
    results_parts: list[str] = []
    all_parts: list[str] = []
    seen_all: set[str] = set()

    current_bucket = "body"
    for elem in container.find_all(["h1", "h2", "h3", "h4", "p", "li"]):
        txt = clean_text(elem.get_text(" ", strip=True))
        if not txt or len(txt) < 3:
            continue
        if elem.name in {"h1", "h2", "h3", "h4"}:
            if _REF_TITLE_RE.match(txt):
                current_bucket = "references"
                continue
            if _ETHICS_TITLE_RE.search(txt):
                current_bucket = "ethics"
            elif _METHODS_TITLE_RE.search(txt):
                current_bucket = "methods"
            elif _RESULTS_TITLE_RE.search(txt):
                current_bucket = "results"
            else:
                current_bucket = "body"

        if current_bucket == "references":
            continue
        if txt not in seen_all:
            seen_all.add(txt)
            all_parts.append(txt)
        if current_bucket == "methods":
            methods_parts.append(txt)
        elif current_bucket == "ethics":
            ethics_parts.append(txt)
        elif current_bucket == "results":
            results_parts.append(txt)

    full_text = "\n".join(all_parts)
    if len(full_text) < 200:
        return empty
    return {
        "methods_text_full": "\n".join(methods_parts),
        "ethics_text_full": "\n".join(ethics_parts),
        "results_text_full": "\n".join(results_parts),
        "full_non_ref_text": full_text,
    }


def _is_all_caps_title(title: str) -> bool:
    letters = [ch for ch in title if ch.isalpha()]
    if len(letters) < 15 or len(title.split()) < 4:
        return False
    upper_count = sum(1 for ch in letters if ch.isupper())
    return (upper_count / len(letters)) >= 0.90


def _classify_publication_record(
    *,
    title: str,
    doi: str,
    journal: str,
    issn_isbn: str,
    abstract: str,
    pub_types: Sequence[str],
    source_apis: str,
    pmid: str = "",
    epmc_source: str = "",
    page_info: str = "",
    has_fulltext_xml: bool = False,
) -> dict[str, Any]:
    """Classify publication into the 7-class R3 taxonomy (delegates to M1 `classification.py` when present)."""
    rec = {
        "title": title,
        "doi": doi,
        "pmid": pmid,
        "journal": journal,
        "issn_isbn": issn_isbn,
        "enriched_abstract": abstract,
        "abstract": abstract,
        "pub_type": "; ".join(pub_types),
        "pub_types": list(pub_types),
        "epmc_source": epmc_source,
        "page_info": page_info,
        "enriched_source": source_apis,
    }
    t_clean = clean_text(title)
    j_clean = clean_text(journal)
    d_low = _normalize_doi(doi)
    pt_set = {p.lower().strip() for p in pub_types if p}

    def _override_non_results(ctype: str, is_res: bool, inc: bool) -> dict[str, Any]:
        if ctype == "original_research":
            if _PREPRINT_DOI_RE.search(d_low) or _PREPRINT_JOURNAL_RE.search(j_clean) or "osf.io" in d_low:
                return {"publication_content_type": "preprint", "is_results_publication": False, "include_in_linkage": False}
            if (
                _CONF_ABSTRACT_DOI_RE.search(d_low)
                or _CONF_ABSTRACT_BOOK_RE.search(t_clean)
                or (pt_set & {"conference-abstract", "conference abstract", "meeting-abstract", "meeting abstract", "meeting report", "meeting-report", "congress", "poster"})
                or (not has_fulltext_xml and _ALL_CAPS_CONF_JOURNAL_RE.match(j_clean) and _is_all_caps_title(t_clean))
            ):
                return {"publication_content_type": "conference_poster_abstract", "is_results_publication": False, "include_in_linkage": False}
        return {"publication_content_type": ctype, "is_results_publication": is_res, "include_in_linkage": inc}

    if _m1_classify_publication is not None:
        try:
            res = _m1_classify_publication(rec)  # type: ignore[misc]
            if isinstance(res, dict) and res.get("publication_content_type"):
                ctype = str(res["publication_content_type"])
                is_res = bool(res.get("is_results_publication", ctype in RESULTS_CONTENT_TYPES))
                inc = bool(res.get("include_in_linkage", is_res))
                return _override_non_results(ctype, is_res, inc)
        except TypeError:
            pass

    # Deterministic SPEC.md §2 R3 fallback
    abs_clean = clean_text(abstract)

    if _ERRATUM_TITLE_RE.search(t_clean) or any(
        k in pt for pt in pt_set for k in ("erratum", "corrigendum", "correction", "retraction")
    ):
        ctype = "erratum_corrigendum"
    elif (
        _PREPRINT_DOI_RE.search(d_low)
        or "osf.io" in d_low
        or _PREPRINT_JOURNAL_RE.search(j_clean)
        or "preprint" in pt_set
    ):
        ctype = "preprint"
    elif (
        _POSTER_TITLE_RE.search(t_clean)
        or _CONF_ABSTRACT_DOI_RE.search(d_low)
        or _CONF_ABSTRACT_BOOK_RE.search(t_clean)
        or (not has_fulltext_xml and _ALL_CAPS_CONF_JOURNAL_RE.match(j_clean) and _is_all_caps_title(t_clean))
        or any(
            k in pt
            for pt in pt_set
            for k in ("conference-abstract", "conference abstract", "meeting-abstract", "meeting abstract", "congress", "poster")
        )
    ):
        ctype = "conference_poster_abstract"
    elif _LETTER_TITLE_RE.search(t_clean) or any(
        pt in {"letter", "comment", "editorial", "published erratum"} for pt in pt_set
    ):
        ctype = "letter_comment_editorial"
    elif (
        _PROTOCOL_TITLE_RE.search(t_clean)
        and not _PROTOCOL_FALSE_POSITIVE_RE.search(t_clean)
    ):
        ctype = "published_protocol"
    elif d_low.startswith("10.3310/") or _HTA_JOURNAL_RE.search(j_clean):
        ctype = "hta_nihr_report"
        # Bare placeholder lacking real study title/abstract
        is_bare_placeholder = len(t_clean.split()) <= 4 and not abs_clean and "journals library" in j_clean.lower()
        return {
            "publication_content_type": ctype,
            "is_results_publication": not is_bare_placeholder,
            "include_in_linkage": not is_bare_placeholder,
        }
    else:
        ctype = "original_research"

    is_res = ctype in RESULTS_CONTENT_TYPES
    return {
        "publication_content_type": ctype,
        "is_results_publication": is_res,
        "include_in_linkage": is_res,
    }


_RAW_ID_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_/\-])(\d{2}[_/\-]\d{3,6}[A-Za-z]{0,3}|FS[_/\-]\d{4,6})(?![A-Za-z0-9_/\-])",
    re.IGNORECASE,
)


def _match_id_with_exclusion_guard(
    text: str,
    target_id: str,
) -> tuple[bool, bool, str]:
    """Check strict ID boundary, non-REC/fraction exclusion, local context, and non-background guard.

    Returns `(found_any, found_non_background, snippet)`.
    """
    if not text or not target_id:
        return False, False, ""
    escaped = re.escape(target_id).replace("_", r"[_/\-]")
    pattern = re.compile(rf"(?<![A-Za-z0-9_/\-]){escaped}(?![A-Za-z0-9_/\-])", re.IGNORECASE)
    matches = list(pattern.finditer(text))
    if not matches:
        return False, False, ""

    valid_matches: list[re.Match[str]] = []
    for m in matches:
        start, end = m.span()
        matched_str = m.group(0)
        near_before = text[max(0, start - 30) : start]
        near_after = text[end : min(len(text), end + 30)]
        if _EXCLUSION_MARKER_RE.search(near_before) or _EXCLUSION_MARKER_RE.search(near_after):
            continue
        near_wide = text[max(0, start - 110) : min(len(text), end + 40)]
        if _NON_CPRD_ETHICS_CONTEXT_RE.search(near_wide) and not _LOCAL_ID_CONTEXT_RE.search(near_wide):
            continue

        # Slash/hyphen matches can collide with sample fractions (e.g. 15/156, 19/144)
        # or non-CPRD ethics codes; require local CPRD/ISAC/RDG/MHRA-agency context
        # AND guard against fraction formatting.
        is_underscore = "_" in matched_str
        if not is_underscore:
            if _FRACTION_BEFORE_RE.search(near_before) or _FRACTION_AFTER_RE.search(near_after):
                continue
            local_ctx = text[max(0, start - 220) : min(len(text), end + 220)]
            if not _LOCAL_ID_CONTEXT_RE.search(local_ctx):
                continue

        valid_matches.append(m)

    if not valid_matches:
        return False, False, ""

    # Check non-background on the filtered valid spans
    for m in valid_matches:
        start, end = m.span()
        snippet = clean_text(text[max(0, start - 90) : min(len(text), end + 90)])
        local_win = text[max(0, start - 160) : min(len(text), end + 160)]
        _, non_bg = _is_background_only_occurrence(local_win, target_id)
        if non_bg:
            return True, True, snippet

    m0 = valid_matches[0]
    s0, e0 = m0.span()
    return True, False, clean_text(text[max(0, s0 - 90) : min(len(text), e0 + 90)])


def verify_protocol_id_in_text(
    text: str,
    proto_ref_id: str,
    proto_base_id: str,
    *,
    require_cprd_context: bool = False,
) -> tuple[bool, bool, str, bool, str]:
    """Verify protocol ID in a single text block with boundary, exclusion, background & cross-format guards.

    Returns `(found_any, found_non_bg, matched_cid, is_cross_format, snippet)`.
    """
    if not text or not proto_ref_id:
        return False, False, "", False, ""
    if require_cprd_context and not _CPRD_DOCUMENT_CONTEXT_RE.search(text):
        return False, False, "", False, ""

    canon_ref = canonicalize_protocol_id(proto_ref_id)
    same_format_candidates = [canon_ref]
    if "_" in canon_ref:
        prefix, rest = canon_ref.split("_", 1)
        base_rest = _AMENDMENT_SUFFIX_RE.sub("", rest)
        if base_rest and base_rest != rest:
            same_format_candidates.append(f"{prefix}_{base_rest}")

    saw_bg_only = False
    bg_cid = ""
    bg_snippet = ""

    for cand in same_format_candidates:
        found_any, non_bg, snippet = _match_id_with_exclusion_guard(text, cand)
        if non_bg:
            return True, True, cand, False, snippet
        if found_any and not saw_bg_only:
            saw_bg_only = True
            bg_cid = cand
            bg_snippet = snippet

    # Cross-format / extracted ID scan
    proto_fmt = protocol_id_digit_format(canon_ref)
    for extracted_cid in extract_protocol_ids(text):
        if canonicalize_base_protocol_id(extracted_cid) != proto_base_id:
            continue
        found_any, non_bg, snippet = _match_id_with_exclusion_guard(text, extracted_cid)
        is_cross = protocol_id_digit_format(extracted_cid) != proto_fmt
        if non_bg:
            return True, True, extracted_cid, is_cross, snippet
        if found_any and not saw_bg_only:
            saw_bg_only = True
            bg_cid = extracted_cid
            bg_snippet = snippet

    if saw_bg_only:
        return True, False, bg_cid, False, bg_snippet
    return False, False, "", False, ""


class OpenAlexQuotaExhaustedError(Exception):
    """Raised when OpenAlex daily credit budget is exhausted (`x-ratelimit-remaining == 0`)."""


@retry(
    retry=retry_if_exception_type((httpx.TransportError, httpx.TimeoutException, RetryableHTTPStatusError)),
    wait=wait_exponential_jitter(initial=1.0, max=20.0),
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
    kwargs: dict[str, Any] = {}
    if params is not None:
        kwargs["params"] = params
    if headers is not None:
        kwargs["headers"] = headers
    if timeout is not None:
        kwargs["timeout"] = timeout
    resp = await client.get(url, **kwargs)
    if resp.status_code == 429:
        rem_hdr = str(resp.headers.get("x-ratelimit-remaining") or "").strip()
        if (rem_hdr.isdigit() and int(rem_hdr) < 10) or "insufficient" in resp.text.lower():
            raise OpenAlexQuotaExhaustedError(f"OpenAlex daily quota exhausted for {resp.request.url}")
    if resp.status_code in {429, 500, 502, 503, 504}:
        raise RetryableHTTPStatusError(resp.status_code, str(resp.request.url))
    if resp.status_code not in accept_statuses:
        resp.raise_for_status()
    return resp


@dataclass
class PreparedTargetProtocol:
    study_slug: str
    study_reference_id: str
    canonical_base_id: str
    study_type: str
    approval_year: int | None
    title: str
    norm_title: str
    surnames: list[str]
    institutions_raw: Any
    outcomes_text: str
    query_variants: list[str]


def _prepare_target_protocol(row: dict[str, Any]) -> PreparedTargetProtocol:
    ref_id = canonicalize_protocol_id(str(row.get("study_reference_id") or ""))
    base_id = canonicalize_base_protocol_id(str(row.get("canonical_base_id") or ref_id))
    title = clean_text(str(row.get("title") or ""))
    health_outcomes = clean_text(str(row.get("health_outcomes") or ""))
    tech_summary = clean_text(str(row.get("technical_summary") or ""))
    app_yr = parse_int_year(row.get("approval_year")) or parse_int_year(row.get("approval_date_iso"))
    return PreparedTargetProtocol(
        study_slug=clean_text(str(row.get("study_slug") or "")),
        study_reference_id=ref_id,
        canonical_base_id=base_id,
        study_type=clean_text(str(row.get("study_type") or "")),
        approval_year=app_yr,
        title=title,
        norm_title=normalize_title_for_matching(title),
        surnames=extract_approved_surnames(row),
        institutions_raw=row.get("institutions_json", ""),
        outcomes_text=health_outcomes or tech_summary,
        query_variants=protocol_query_variants(ref_id),
    )


def _read_csv_bom_safe(path: Path) -> list[dict[str, str]]:
    import csv

    _cfg.configure_csv_limits()
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def select_target_protocols(
    paths: SearchPaths,
    *,
    pilot_check: bool = False,
    pilot_csv_path: Path | None = None,
    limit: int | None = None,
) -> list[PreparedTargetProtocol]:
    """Load unmatched approved protocols (`study_type == 'Protocol'`), or filter to pilot 50."""
    approved = read_csv_records(paths.processed_dir / "cprd_approved_studies.csv")
    linkage_path = paths.processed_dir / "linkage_pairs.csv"
    linked_slugs: set[str] = set()
    linked_refs: set[str] = set()
    if linkage_path.exists():
        for pair in read_csv_records(linkage_path):
            slug = clean_text(pair.get("study_slug"))
            ref = canonicalize_protocol_id(pair.get("study_reference_id") or "")
            if slug:
                linked_slugs.add(slug)
            if ref:
                linked_refs.add(ref)

    p_csv = pilot_csv_path or (paths.tables_dir / "pilot_external_epmc_50.csv")
    pilot_refs: set[str] = set()
    if p_csv.exists():
        pilot_refs = {
            canonicalize_protocol_id(r.get("protocol_id") or "")
            for r in _read_csv_bom_safe(p_csv)
            if clean_text(r.get("protocol_id"))
        }

    targets: list[PreparedTargetProtocol] = []
    seen_keys: set[tuple[str, str]] = set()
    for row in approved:
        if clean_text(row.get("study_type")).lower() != "protocol":
            continue
        slug = clean_text(row.get("study_slug"))
        ref = canonicalize_protocol_id(row.get("study_reference_id") or "")
        if not ref:
            continue
        if pilot_check:
            if ref not in pilot_refs:
                continue
        else:
            if (slug in linked_slugs or ref in linked_refs) and ref not in pilot_refs:
                continue
        key = (slug, ref)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        targets.append(_prepare_target_protocol(row))

    targets.sort(key=lambda p: (p.approval_year or 9999, p.study_reference_id, p.study_slug))
    if limit is not None:
        targets = targets[:limit]
    return targets


def load_latest_checkpoints(status_jsonl: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """Read append-only `external_search_status.jsonl` returning latest checkpoint per protocol."""
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for rec in read_jsonl(status_jsonl):
        slug = clean_text(str(rec.get("study_slug") or ""))
        ref = canonicalize_protocol_id(str(rec.get("study_reference_id") or ""))
        if ref:
            latest[(slug, ref)] = rec
    return latest


def _work_surnames(work: dict[str, Any]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw_name in work.get("authors_full") or []:
        norm = normalize_surname(str(raw_name))
        if norm and norm not in {"al", "et"} and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def _work_identity_key(work: dict[str, Any]) -> str:
    doi = _normalize_doi(work.get("doi"))
    if doi:
        return f"doi:{doi}"
    pmid = _normalize_pmid(work.get("pmid"))
    if pmid:
        return f"pmid:{pmid}"
    pmcid = _parse_pmcid_any(work.get("pmcid"))
    if pmcid:
        return f"pmcid:{pmcid}"
    nt = normalize_title_for_match(work.get("title"))
    yr = work.get("pub_year") or ""
    return f"title:{nt}|year:{yr}"


def _build_internal_bib_index(
    paths: SearchPaths,
) -> dict[str, Any]:
    """Index `cprd_bibliography.csv` + `bibliography_enriched.csv` for deduplication."""
    bib_by_doi: dict[str, str] = {}
    bib_by_pmid: dict[str, str] = {}
    bib_by_pmcid: dict[str, str] = {}
    bib_titles: list[tuple[str, str, int | None]] = []  # (bibcite_id, norm_title, pub_year)
    bib_meta: dict[str, dict[str, Any]] = {}

    cprd_bib_path = paths.processed_dir / "cprd_bibliography.csv"
    enriched_path = paths.processed_dir / "bibliography_enriched.csv"
    classified_path = paths.processed_dir / "bibliography_classified.csv"

    for csv_path in (cprd_bib_path, enriched_path):
        if not csv_path.exists():
            continue
        for row in read_csv_records(csv_path):
            bid = clean_text(row.get("bibcite_id"))
            if not bid:
                continue
            bib_meta.setdefault(bid, {}).update({k: v for k, v in row.items() if v != ""})
            doi = _normalize_doi(row.get("doi"))
            if doi and doi not in bib_by_doi:
                bib_by_doi[doi] = bid
            pmid = _normalize_pmid(row.get("pmid"))
            if pmid and pmid not in bib_by_pmid:
                bib_by_pmid[pmid] = bid
            pmcid = _parse_pmcid_any(row.get("enriched_pmcid") or row.get("pmcid"))
            if pmcid and pmcid not in bib_by_pmcid:
                bib_by_pmcid[pmcid] = bid

    classified_by_bid: dict[str, dict[str, Any]] = {}
    if classified_path.exists():
        for row in read_csv_records(classified_path):
            bid = clean_text(row.get("bibcite_id"))
            ctype = clean_text(row.get("publication_content_type"))
            if bid and ctype:
                is_res = _parse_bool(row.get("is_results_publication")) if row.get("is_results_publication") != "" else (ctype in RESULTS_CONTENT_TYPES)
                inc_lnk = _parse_bool(row.get("include_in_linkage")) if row.get("include_in_linkage") != "" else is_res
                classified_by_bid[bid] = {
                    "publication_content_type": ctype,
                    "is_results_publication": is_res,
                    "include_in_linkage": inc_lnk,
                }

    for bid, meta in bib_meta.items():
        nt = normalize_title_for_match(meta.get("title"))
        yr = parse_int_year(meta.get("publication_year"))
        if nt:
            bib_titles.append((bid, nt, yr))

    # Build token bucket for fast approximate title lookup
    title_buckets: dict[str, list[int]] = defaultdict(list)
    for idx, (_bid, nt, _yr) in enumerate(bib_titles):
        tokens = sorted({t for t in nt.split() if len(t) >= 5}, key=len, reverse=True)[:4]
        for tok in tokens:
            title_buckets[tok].append(idx)

    return {
        "by_doi": bib_by_doi,
        "by_pmid": bib_by_pmid,
        "by_pmcid": bib_by_pmcid,
        "titles": bib_titles,
        "title_buckets": title_buckets,
        "meta": bib_meta,
        "classified": classified_by_bid,
    }


def match_work_against_cprd_bibliography(
    work: dict[str, Any],
    bib_index: dict[str, Any],
) -> str:
    """Return matching `bibcite_id` if work is in `cprd_bibliography.csv` / `bibliography_enriched.csv`, else ''."""
    doi = _normalize_doi(work.get("doi"))
    if doi and doi in bib_index["by_doi"]:
        return bib_index["by_doi"][doi]
    pmid = _normalize_pmid(work.get("pmid"))
    if pmid and pmid in bib_index["by_pmid"]:
        return bib_index["by_pmid"][pmid]
    pmcid = _parse_pmcid_any(work.get("pmcid"))
    if pmcid and pmcid in bib_index["by_pmcid"]:
        return bib_index["by_pmcid"][pmcid]

    nt = normalize_title_for_match(work.get("title"))
    if not nt:
        return ""
    pub_yr = parse_int_year(work.get("pub_year"))
    tokens = sorted({t for t in nt.split() if len(t) >= 5}, key=len, reverse=True)[:4]
    candidate_idxs: set[int] = set()
    for tok in tokens:
        candidate_idxs.update(bib_index["title_buckets"].get(tok, ()))

    best_bid = ""
    best_ratio = 0.0
    titles_list = bib_index["titles"]
    for idx in candidate_idxs:
        bid, b_nt, b_yr = titles_list[idx]
        if pub_yr is not None and b_yr is not None and abs(pub_yr - b_yr) > 1:
            continue
        if abs(len(nt) - len(b_nt)) > max(20, int(0.15 * max(len(nt), len(b_nt)))):
            continue
        ratio = float(fuzz.ratio(nt, b_nt))
        if ratio >= 95.0 and ratio > best_ratio:
            best_ratio = ratio
            best_bid = bid
    return best_bid


def _record_query_index(cache_dir: Path, cache_filename: str, refs: Sequence[str]) -> None:
    """Append cache filename -> queried protocol refs mapping for deterministic resume."""
    idx_path = cache_dir / "query_index.jsonl"
    idx_path.parent.mkdir(parents=True, exist_ok=True)
    with idx_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"file": cache_filename, "refs": list(refs)}) + "\n")


def _load_query_index(cache_dir: Path) -> dict[str, list[str]]:
    idx_path = cache_dir / "query_index.jsonl"
    mapping: dict[str, list[str]] = {}
    for rec in read_jsonl(idx_path):
        fname = str(rec.get("file") or "")
        refs = [canonicalize_protocol_id(str(r)) for r in (rec.get("refs") or []) if r]
        if fname and refs:
            mapping[fname] = refs
    return mapping


async def _fetch_epmc_query_pages(
    client: httpx.AsyncClient,
    limiter: AsyncRateLimiter,
    sem: asyncio.Semaphore,
    cache_dir: Path,
    query: str,
    cache_prefix: str,
    *,
    batch_refs: Sequence[str] = (),
    page_size: int = 100,
    saturation_limit: int | None = None,
    max_pages: int = 20,
    resume: bool = True,
) -> tuple[str, list[dict[str, Any]], int, bool]:
    """Fetch paginated Europe PMC search results with atomic cache and saturation check.

    Returns `(status, hits, hit_count, saturated)`.
    """
    all_hits: list[dict[str, Any]] = []
    cursor = "*"
    total_hit_count = 0

    for page_idx in range(max_pages):
        q_hash = _sha1_hex(f"{query}|{cursor}")[:16]
        cache_name = f"{cache_prefix}_{q_hash}_p{page_idx}.json"
        cache_path = cache_dir / cache_name
        payload: dict[str, Any] | None = None

        if resume and cache_path.exists():
            try:
                payload = read_json(cache_path)
            except Exception:  # noqa: BLE001
                payload = None

        if payload is None:
            async with sem:
                try:
                    resp = await _http_get_with_retry(
                        client,
                        limiter,
                        EPMC_SEARCH_URL,
                        params={
                            "query": query,
                            "format": "json",
                            "resultType": "core",
                            "pageSize": str(page_size),
                            "cursorMark": cursor,
                        },
                    )
                    payload = resp.json()
                    write_json(cache_path, payload)
                    if batch_refs:
                        _record_query_index(cache_dir, cache_name, batch_refs)
                except Exception:  # noqa: BLE001
                    return "error", all_hits, total_hit_count, False

        if page_idx == 0:
            total_hit_count = int(payload.get("hitCount") or 0)
            if saturation_limit is not None and total_hit_count > saturation_limit:
                return "saturated", [], total_hit_count, True

        page_hits = (payload.get("resultList") or {}).get("result") or []
        all_hits.extend(page_hits)
        next_cursor = str(payload.get("nextCursorMark") or "")
        if not next_cursor or next_cursor == cursor or len(page_hits) < page_size:
            break
        cursor = next_cursor

    return "ok", all_hits, total_hit_count, False


async def _search_epmc_batch_recursive(
    client: httpx.AsyncClient,
    limiter: AsyncRateLimiter,
    sem: asyncio.Semaphore,
    cache_dir: Path,
    batch: Sequence[PreparedTargetProtocol],
    *,
    resume: bool = True,
) -> tuple[dict[tuple[str, str], str], list[dict[str, Any]], dict[tuple[str, str], int]]:
    """Run OR-batched EPMC search with automatic fallback to sub-batches / single-protocol cursorMark."""
    statuses: dict[tuple[str, str], str] = {}
    raw_counts: dict[tuple[str, str], int] = {}
    collected_items: list[dict[str, Any]] = []

    if not batch:
        return statuses, collected_items, raw_counts

    refs = [p.study_reference_id for p in batch]
    query = build_epmc_batch_query(refs)
    is_single = len(batch) == 1
    prefix = f"epmc_p_{re.sub(r'[^A-Za-z0-9_]', '_', refs[0])}" if is_single else f"epmc_b{len(batch)}"

    status, hits, hit_count, saturated = await _fetch_epmc_query_pages(
        client,
        limiter,
        sem,
        cache_dir,
        query,
        prefix,
        batch_refs=refs,
        page_size=100,
        saturation_limit=None if is_single else EPMC_SATURATION_COUNT,
        max_pages=20 if is_single else 2,
        resume=resume,
    )

    if status == "ok":
        batch_keys = [(p.study_slug, p.study_reference_id) for p in batch]
        for p in batch:
            key = (p.study_slug, p.study_reference_id)
            statuses[key] = "ok"
            raw_counts[key] = hit_count if is_single else len(hits)
        for h in hits:
            parsed = parse_epmc_search_hit(h)
            parsed["_batch_protocol_refs"] = list(refs)
            if is_single:
                parsed["_hint_protocol_keys"] = list(batch_keys)
            else:
                parsed["_hint_protocol_keys"] = []
            collected_items.append(parsed)
        return statuses, collected_items, raw_counts

    # Saturated or error -> split batch recursively down to single protocol
    if len(batch) > 1:
        sub_size = 5 if len(batch) > 5 else 1
        for i in range(0, len(batch), sub_size):
            sub_batch = batch[i : i + sub_size]
            sub_st, sub_items, sub_cnt = await _search_epmc_batch_recursive(
                client, limiter, sem, cache_dir, sub_batch, resume=resume
            )
            statuses.update(sub_st)
            collected_items.extend(sub_items)
            raw_counts.update(sub_cnt)
        return statuses, collected_items, raw_counts

    # Single protocol failed
    p = batch[0]
    key = (p.study_slug, p.study_reference_id)
    statuses[key] = "error"
    raw_counts[key] = 0
    return statuses, collected_items, raw_counts


async def _fetch_openalex_query_pages(
    client: httpx.AsyncClient,
    limiter: AsyncRateLimiter,
    sem: asyncio.Semaphore,
    cache_dir: Path,
    query: str,
    cache_prefix: str,
    *,
    mailto: str,
    api_key: str,
    batch_refs: Sequence[str] = (),
    per_page: int = 200,
    saturation_limit: int | None = OPENALEX_SATURATION_COUNT,
    max_pages: int = OPENALEX_MAX_PAGES_PER_BATCH,
    resume: bool = True,
) -> tuple[str, list[dict[str, Any]], int, bool]:
    """Fetch paginated OpenAlex works (cursor with API key; page=1..N keyless) with atomic JSON caching."""
    all_works: list[dict[str, Any]] = []
    use_cursor = bool(api_key)
    cursor = "*"
    total_count = 0

    for page_idx in range(max_pages):
        page_token = cursor if use_cursor else f"page={page_idx + 1}"
        q_hash = _sha1_hex(f"{query}|{page_token}")[:16]
        cache_name = f"{cache_prefix}_{q_hash}_p{page_idx}.json"
        cache_path = cache_dir / cache_name
        payload: dict[str, Any] | None = None

        if resume and cache_path.exists():
            try:
                payload = read_json(cache_path)
            except Exception:  # noqa: BLE001
                payload = None

        if payload is None:
            params: dict[str, Any] = {
                "search": query,
                "per-page": str(per_page),
                "mailto": mailto,
            }
            if use_cursor:
                params["cursor"] = cursor
                params["api_key"] = api_key
            else:
                params["page"] = str(page_idx + 1)
            async with sem:
                try:
                    resp = await _http_get_with_retry(
                        client,
                        limiter,
                        OPENALEX_WORKS_URL,
                        params=params,
                        headers={"User-Agent": f"cprd-protocol-adherence/0.1 (mailto:{mailto})"},
                    )
                    payload = resp.json()
                    write_json(cache_path, payload)
                    if batch_refs:
                        _record_query_index(cache_dir, cache_name, batch_refs)
                except OpenAlexQuotaExhaustedError:
                    return "quota_exhausted", all_works, total_count, False
                except Exception:  # noqa: BLE001
                    return "error", all_works, total_count, False

        meta = payload.get("meta") or {}
        if page_idx == 0:
            total_count = int(meta.get("count") or 0)
            if saturation_limit is not None and total_count > saturation_limit:
                return "saturated", [], total_count, True

        results = payload.get("results") or []
        all_works.extend(results)
        if use_cursor:
            next_cursor = str(meta.get("next_cursor") or "")
            if not next_cursor or next_cursor == cursor or len(results) < per_page:
                break
            cursor = next_cursor
        else:
            if len(results) < per_page or len(all_works) >= total_count:
                break

    return "ok", all_works, total_count, False


async def _search_openalex_batch_recursive(
    client: httpx.AsyncClient,
    limiter: AsyncRateLimiter,
    sem: asyncio.Semaphore,
    cache_dir: Path,
    batch: Sequence[PreparedTargetProtocol],
    *,
    mailto: str,
    api_key: str,
    resume: bool = True,
) -> tuple[dict[tuple[str, str], str], list[dict[str, Any]], dict[tuple[str, str], int]]:
    """Run mandatory OR-batched OpenAlex search with 38 -> 10 -> 1 fallback ONLY on saturation/error."""
    statuses: dict[tuple[str, str], str] = {}
    raw_counts: dict[tuple[str, str], int] = {}
    collected_items: list[dict[str, Any]] = []

    if not batch:
        return statuses, collected_items, raw_counts

    refs = [p.study_reference_id for p in batch]
    query = build_openalex_batch_query(refs)
    is_single = len(batch) == 1
    prefix = f"oa_p_{re.sub(r'[^A-Za-z0-9_]', '_', refs[0])}" if is_single else f"oa_b{len(batch)}"

    status, works, total_count, _saturated = await _fetch_openalex_query_pages(
        client,
        limiter,
        sem,
        cache_dir,
        query,
        prefix,
        mailto=mailto,
        api_key=api_key,
        batch_refs=refs,
        per_page=200,
        saturation_limit=None if is_single else OPENALEX_SATURATION_COUNT,
        max_pages=OPENALEX_MAX_PAGES_PER_BATCH,
        resume=resume,
    )

    if status == "ok":
        batch_keys = [(p.study_slug, p.study_reference_id) for p in batch]
        for p in batch:
            key = (p.study_slug, p.study_reference_id)
            statuses[key] = "ok"
            raw_counts[key] = total_count if is_single else len(works)
        for w in works:
            parsed = parse_openalex_work(w)
            parsed["_batch_protocol_refs"] = list(refs)
            if is_single:
                parsed["_hint_protocol_keys"] = list(batch_keys)
            else:
                parsed["_hint_protocol_keys"] = []
            collected_items.append(parsed)
        return statuses, collected_items, raw_counts

    if status == "quota_exhausted":
        for p in batch:
            key = (p.study_slug, p.study_reference_id)
            statuses[key] = "error"
            raw_counts[key] = 0
        raise OpenAlexQuotaExhaustedError("OpenAlex daily quota exhausted")

    if len(batch) > 1:
        sub_size = 10 if len(batch) > 10 else 1
        for i in range(0, len(batch), sub_size):
            sub_batch = batch[i : i + sub_size]
            sub_st, sub_items, sub_cnt = await _search_openalex_batch_recursive(
                client,
                limiter,
                sem,
                cache_dir,
                sub_batch,
                mailto=mailto,
                api_key=api_key,
                resume=resume,
            )
            statuses.update(sub_st)
            collected_items.extend(sub_items)
            raw_counts.update(sub_cnt)
        return statuses, collected_items, raw_counts

    p = batch[0]
    key = (p.study_slug, p.study_reference_id)
    statuses[key] = "error"
    raw_counts[key] = 0
    return statuses, collected_items, raw_counts


async def _fetch_xml_for_pmcid(
    client: httpx.AsyncClient,
    limiter: AsyncRateLimiter,
    sem: asyncio.Semaphore,
    xml_dir: Path,
    pmcid: str,
    *,
    resume: bool = True,
) -> dict[str, str]:
    empty = {
        "methods_text_full": "",
        "ethics_text_full": "",
        "results_text_full": "",
        "full_non_ref_text": "",
    }
    norm_pmc = _parse_pmcid_any(pmcid)
    if not norm_pmc:
        return empty
    xml_path = xml_dir / f"{norm_pmc}.xml"
    miss_path = xml_dir / f"{norm_pmc}.404"
    unavail_path = xml_dir / f"{norm_pmc}.unavailable.json"
    xml_text = ""
    if resume and xml_path.exists():
        try:
            xml_text = xml_path.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            xml_text = ""
    elif resume and (miss_path.exists() or unavail_path.exists()):
        return empty

    if not xml_text:
        url = EPMC_FULLTEXT_URL_TMPL.format(pmcid=norm_pmc)
        async with sem:
            await limiter.wait()
            try:
                resp = await client.get(url, timeout=8.0)
                if resp.status_code == 200 and resp.text.strip():
                    xml_text = resp.text
                    _atomic_write_text(xml_path, xml_text)
                elif resp.status_code == 404:
                    _atomic_write_text(miss_path, "404\n")
            except Exception as exc:  # noqa: BLE001
                _atomic_write_text(miss_path, f"error:{type(exc).__name__}\n")
                return empty

    if not xml_text:
        return empty
    return extract_xml_texts_for_search(xml_text)


async def _prefetch_pmc_xml_via_ncbi(
    client: httpx.AsyncClient,
    xml_dir: Path,
    works: Sequence[dict[str, Any]],
    *,
    min_target_year: int,
    mailto: str,
    resume: bool = True,
) -> None:
    """Batch-fetch uncached PMC full-text XMLs via NCBI `db=pmc` efetch (20/call, ~400x faster than 1-by-1 EPMC)."""
    pmc_limiter = AsyncRateLimiter(PUBMED_MAX_RPS)
    ncbi_api_key = os.environ.get("NCBI_API_KEY", "").strip()
    is_oa_map: dict[str, bool] = {}
    uncached: list[str] = []
    seen_u: set[str] = set()

    for w in works:
        yr = parse_int_year(w.get("pub_year"))
        if yr is not None and yr < (min_target_year - 1):
            continue
        pmc = _parse_pmcid_any(w.get("pmcid"))
        if not pmc:
            continue
        if w.get("is_open_access"):
            is_oa_map[pmc] = True
        else:
            is_oa_map.setdefault(pmc, False)
        if pmc in seen_u:
            continue
        seen_u.add(pmc)
        if resume and (
            (xml_dir / f"{pmc}.xml").exists()
            or (xml_dir / f"{pmc}.404").exists()
            or (xml_dir / f"{pmc}.unavailable.json").exists()
        ):
            continue
        uncached.append(pmc)

    if not uncached:
        return

    xml_parser = etree.XMLParser(recover=True, resolve_entities=False)
    batches = [
        uncached[i : i + PMC_EFETCH_BATCH_SIZE]
        for i in range(0, len(uncached), PMC_EFETCH_BATCH_SIZE)
    ]
    pbar = tqdm(total=len(batches), desc="NCBI PMC efetch XML", unit="batch")
    for batch in batches:
        params: dict[str, Any] = {
            "db": "pmc",
            "id": ",".join(batch),
            "retmode": "xml",
            "tool": "cprd_protocol_adherence",
            "email": mailto,
        }
        if ncbi_api_key:
            params["api_key"] = ncbi_api_key
        await pmc_limiter.wait()
        try:
            resp = await client.get(PUBMED_EFETCH_URL, params=params, timeout=45.0)
            if resp.status_code != 200 or not resp.text.strip():
                pbar.update(1)
                continue
            root = etree.fromstring(resp.text.encode("utf-8"), parser=xml_parser)
            if root is None:
                pbar.update(1)
                continue
            if _local_tag(root) == "article":
                articles = [root]
            else:
                articles = [c for c in root if _local_tag(c) == "article"]
                if not articles:
                    articles = list(root.xpath(".//*[local-name()='article']"))

            seen_in_batch: set[str] = set()
            for art in articles:
                art_pmcid = ""
                for id_node in art.xpath(
                    "./*[local-name()='front']/*[local-name()='article-meta']/*[local-name()='article-id']"
                ):
                    ptype = (id_node.get("pub-id-type") or "").strip().lower()
                    val = _element_text(id_node)
                    if ptype in {"pmcid", "pmc", "pmcaid"} and val:
                        art_pmcid = _parse_pmcid_any(val)
                        if art_pmcid:
                            break
                if not art_pmcid and len(batch) == 1:
                    art_pmcid = batch[0]
                if not art_pmcid:
                    continue
                seen_in_batch.add(art_pmcid)
                if art.xpath("./*[local-name()='body']"):
                    _atomic_write_text(
                        xml_dir / f"{art_pmcid}.xml",
                        etree.tostring(art, encoding="unicode"),
                    )
                elif not is_oa_map.get(art_pmcid, False):
                    write_json(
                        xml_dir / f"{art_pmcid}.unavailable.json",
                        {"pmcid": art_pmcid, "status_code": "ncbi_no_body", "checked_utc": utc_now_iso()},
                    )

            for req_pmc in batch:
                if req_pmc not in seen_in_batch and not is_oa_map.get(req_pmc, False):
                    unav = xml_dir / f"{req_pmc}.unavailable.json"
                    if not unav.exists():
                        write_json(
                            unav,
                            {"pmcid": req_pmc, "status_code": "ncbi_no_body", "checked_utc": utc_now_iso()},
                        )
        except Exception:  # noqa: BLE001
            pass
        pbar.update(1)
    pbar.close()


async def _fetch_oa_html_texts(
    client: httpx.AsyncClient,
    limiter: AsyncRateLimiter,
    sem: asyncio.Semaphore,
    html_dir: Path,
    urls: Sequence[str],
    *,
    mailto: str,
    resume: bool = True,
) -> dict[str, str]:
    empty = {
        "methods_text_full": "",
        "ethics_text_full": "",
        "results_text_full": "",
        "full_non_ref_text": "",
    }
    for url in urls:
        if not _is_non_pdf_http_url(url):
            continue
        url_hash = _sha1_hex(url)[:16]
        cache_path = html_dir / f"html_{url_hash}.html"
        miss_path = html_dir / f"html_{url_hash}.miss"
        html_body = ""
        if resume and cache_path.exists():
            try:
                html_body = cache_path.read_text(encoding="utf-8")
            except Exception:  # noqa: BLE001
                html_body = ""
        elif resume and miss_path.exists():
            continue
        if not html_body:
            async with sem:
                await limiter.wait()
                try:
                    resp = await client.get(
                        url,
                        headers={
                            "User-Agent": f"Mozilla/5.0 (compatible; cprd-protocol-adherence/0.1; mailto:{mailto})",
                            "Accept": "text/html,application/xhtml+xml",
                        },
                        timeout=6.0,
                    )
                    ctype = str(resp.headers.get("content-type") or "").lower()
                    if resp.status_code == 200 and (
                        "html" in ctype or "xml" in ctype or "<html" in resp.text[:400].lower()
                    ):
                        html_body = resp.text
                        _atomic_write_text(cache_path, html_body)
                    else:
                        _atomic_write_text(miss_path, f"{resp.status_code}\n")
                except Exception as exc:  # noqa: BLE001
                    _atomic_write_text(miss_path, f"error:{type(exc).__name__}\n")
                    continue
        if html_body:
            extracted = extract_html_texts_for_search(html_body)
            if extracted["full_non_ref_text"]:
                return extracted
    return empty


def _build_candidate_text_cache(work: dict[str, Any]) -> dict[str, Any]:
    """Ensure extracted XML / HTML fields exist cleanly on a work dict."""
    return {
        "methods_text_full": str(work.get("methods_text_full") or ""),
        "ethics_text_full": str(work.get("ethics_text_full") or ""),
        "results_text_full": str(work.get("results_text_full") or ""),
        "full_non_ref_text": str(work.get("full_non_ref_text") or ""),
        "text_source_format": str(work.get("text_source_format") or ""),
    }


def evaluate_protocol_work_candidate(
    proto: PreparedTargetProtocol,
    work: dict[str, Any],
    *,
    is_single_proto_query: bool = False,
) -> dict[str, Any] | None:
    """Evaluate a `(protocol, work)` candidate pair under R1/R2/R3 verification rules.

    Returns a structured hit evaluation dict, or `None` if a multi-protocol batch work
    shows neither an exact protocol ID match nor author+title corroboration for `proto`.
    """
    pub_year = parse_int_year(work.get("pub_year"))
    work_title = clean_text(str(work.get("title") or ""))
    norm_work_title = normalize_title_for_matching(work_title)
    work_surnames = _work_surnames(work)
    matched_surnames = match_author_surnames(proto.surnames, work_surnames)
    t_set = float(fuzz.token_set_ratio(proto.norm_title, norm_work_title)) if (proto.norm_title and norm_work_title) else 0.0
    t_wratio = float(fuzz.WRatio(proto.norm_title, norm_work_title)) if (proto.norm_title and norm_work_title) else 0.0

    # Check ID grounding across Priority 1-3 sources
    xml_full = str(work.get("xml_full_non_ref_text") or "")
    html_full = str(work.get("html_full_non_ref_text") or "")
    abstract = str(work.get("abstract") or "")
    snippet = str(work.get("snippet") or "")

    checks: list[tuple[str, str, bool]] = [
        ("fulltext_xml", xml_full, False),
        ("title", work_title, False),
        ("abstract", abstract, False),
        ("oa_html", html_full, False),
        ("epmc_snippet", snippet, False),
    ]

    matched_context = ""
    matched_cid = ""
    is_cross_format = False
    matched_snippet = ""
    saw_background_only = False

    for ctx_name, txt, req_cprd in checks:
        if not txt:
            continue
        found_any, found_non_bg, cid, cross_fmt, snip = verify_protocol_id_in_text(
            txt,
            proto.study_reference_id,
            proto.canonical_base_id,
            require_cprd_context=req_cprd,
        )
        if found_non_bg:
            matched_context = ctx_name
            matched_cid = cid
            is_cross_format = cross_fmt
            matched_snippet = snip
            break
        if found_any:
            saw_background_only = True
            if not matched_cid:
                matched_cid = cid
                is_cross_format = cross_fmt
                matched_snippet = snip

    if not matched_context and not saw_background_only:
        # No local text confirmed ID.
        if not is_single_proto_query and not (len(matched_surnames) >= 1 and t_set >= 60.0):
            return None
        matched_context = "api_fulltext_index_unverified_text"

    # Evaluate temporal, corroboration, and content-type rules
    exclusion_reasons: list[str] = []
    if not is_temporally_compatible(pub_year, proto.approval_year):
        exclusion_reasons.append("temporal_incompatible")

    corroboration_passed = True
    if saw_background_only and not matched_context:
        matched_context = "fulltext_xml" if xml_full else ("oa_html" if html_full else "abstract")
        corroboration_passed = False
        exclusion_reasons.append("background_citation_only")
    elif matched_context == "api_fulltext_index_unverified_text":
        corroboration_passed = (len(matched_surnames) >= 1 and t_set >= 60.0)
        if not corroboration_passed:
            exclusion_reasons.append("unverified_text_insufficient_corroboration")
    elif is_cross_format:
        corroboration_passed = (len(matched_surnames) >= 1 or t_set >= 80.0)
        if not corroboration_passed:
            exclusion_reasons.append("cross_format_collision_uncorroborated")

    classification = _classify_publication_record(
        title=work_title,
        doi=str(work.get("doi") or ""),
        pmid=str(work.get("pmid") or ""),
        journal=str(work.get("journal") or ""),
        issn_isbn=str(work.get("issn_isbn") or ""),
        abstract=abstract,
        pub_types=work.get("pub_types") or [],
        epmc_source=str(work.get("epmc_source") or ""),
        page_info=str(work.get("page_info") or ""),
        source_apis=str(work.get("source_api") or ""),
        has_fulltext_xml=bool(xml_full),
    )
    if not classification["include_in_linkage"]:
        exclusion_reasons.append(f"non_results_{classification['publication_content_type']}")

    is_results_pub = bool(classification["is_results_publication"])
    pub_types_low = {str(pt).strip().lower() for pt in (work.get("pub_types") or []) if pt}
    if pub_types_low & {"dissertation", "thesis"}:
        is_results_pub = False
        exclusion_reasons.append("non_peer_reviewed_dissertation")

    # Evidence depth
    methods_txt = str(work.get("methods_text_full") or "")
    results_txt = str(work.get("results_text_full") or "")
    ethics_txt = str(work.get("ethics_text_full") or "")
    if (xml_full and (methods_txt or results_txt)) or (html_full and (methods_txt or results_txt or len(html_full) >= 800)):
        evidence_depth = "full_text_oa"
    elif abstract:
        evidence_depth = "abstract_only"
    else:
        evidence_depth = "metadata_only"

    include_in_linkage = len(exclusion_reasons) == 0

    return {
        "proto": proto,
        "work": work,
        "matched_cid": matched_cid or proto.study_reference_id,
        "matched_surnames": matched_surnames,
        "author_surname_overlap": len(matched_surnames),
        "title_token_set": round(t_set, 2),
        "title_wratio": round(t_wratio, 2),
        "id_match_context": matched_context,
        "evidence_depth": evidence_depth,
        "is_cross_format": is_cross_format,
        "corroboration_passed": corroboration_passed,
        "publication_content_type": classification["publication_content_type"],
        "is_results_publication": is_results_pub,
        "include_in_linkage": include_in_linkage,
        "exclusion_reason": "; ".join(exclusion_reasons),
        "matched_id_snippet": matched_snippet,
        "methods_text_full": methods_txt,
        "ethics_text_full": ethics_txt,
        "results_text_full": results_txt,
    }


def _merge_work_records(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    """Merge duplicate EPMC + OpenAlex work payloads preserving richest metadata."""
    merged = dict(existing)
    apis = set(str(existing.get("source_api") or "").split("+")) | set(
        str(incoming.get("source_api") or "").split("+")
    )
    apis.discard("")
    ordered_apis = [a for a in ("epmc", "openalex") if a in apis]
    merged["source_api"] = "+".join(ordered_apis) if ordered_apis else "epmc"

    for field_name in ("doi", "pmid", "pmcid", "openalex_id", "journal", "issn_isbn", "epmc_source", "page_info", "abstract", "snippet"):
        if not merged.get(field_name) and incoming.get(field_name):
            merged[field_name] = incoming[field_name]
    if len(str(incoming.get("abstract") or "")) > len(str(merged.get("abstract") or "")):
        merged["abstract"] = incoming["abstract"]
    if not merged.get("pub_year") and incoming.get("pub_year"):
        merged["pub_year"] = incoming["pub_year"]
    if len(incoming.get("authors_full") or []) > len(merged.get("authors_full") or []):
        merged["authors_full"] = incoming["authors_full"]
    if len(incoming.get("affiliations") or []) > len(merged.get("affiliations") or []):
        merged["affiliations"] = incoming["affiliations"]
    merged["pub_types"] = sorted(set(merged.get("pub_types") or []) | set(incoming.get("pub_types") or []))
    merged["is_open_access"] = bool(merged.get("is_open_access")) or bool(incoming.get("is_open_access"))
    merged["has_fulltext"] = bool(merged.get("has_fulltext")) or bool(incoming.get("has_fulltext"))
    urls = list(merged.get("oa_html_urls") or [])
    for u in incoming.get("oa_html_urls") or []:
        if u not in urls:
            urls.append(u)
    merged["oa_html_urls"] = urls
    hints = list(merged.get("_hint_protocol_keys") or [])
    for h in incoming.get("_hint_protocol_keys") or []:
        if h not in hints:
            hints.append(h)
    merged["_hint_protocol_keys"] = hints
    brefs = list(merged.get("_batch_protocol_refs") or [])
    for r in incoming.get("_batch_protocol_refs") or []:
        if r not in brefs:
            brefs.append(r)
    merged["_batch_protocol_refs"] = brefs
    return merged


def _deduplicate_raw_works(works: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate raw EPMC + OpenAlex hits across DOI / PMID / PMCID / normalised title."""
    deduped: list[dict[str, Any]] = []
    idx_by_doi: dict[str, int] = {}
    idx_by_pmid: dict[str, int] = {}
    idx_by_pmcid: dict[str, int] = {}
    idx_by_title_yr: dict[tuple[str, str], int] = {}

    for w in works:
        doi = _normalize_doi(w.get("doi"))
        pmid = _normalize_pmid(w.get("pmid"))
        pmcid = _parse_pmcid_any(w.get("pmcid"))
        nt = normalize_title_for_match(w.get("title"))
        yr_s = str(w.get("pub_year") or "")

        match_idx: int | None = None
        if doi and doi in idx_by_doi:
            match_idx = idx_by_doi[doi]
        elif pmid and pmid in idx_by_pmid:
            match_idx = idx_by_pmid[pmid]
        elif pmcid and pmcid in idx_by_pmcid:
            match_idx = idx_by_pmcid[pmcid]
        elif nt and (nt, yr_s) in idx_by_title_yr:
            match_idx = idx_by_title_yr[(nt, yr_s)]

        if match_idx is not None:
            merged = _merge_work_records(deduped[match_idx], w)
            deduped[match_idx] = merged
        else:
            match_idx = len(deduped)
            deduped.append(dict(w))

        m = deduped[match_idx]
        if m.get("doi"):
            idx_by_doi[str(m["doi"])] = match_idx
        if m.get("pmid"):
            idx_by_pmid[str(m["pmid"])] = match_idx
        if m.get("pmcid"):
            idx_by_pmcid[str(m["pmcid"])] = match_idx
        m_nt = normalize_title_for_match(m.get("title"))
        m_yr = str(m.get("pub_year") or "")
        if m_nt:
            idx_by_title_yr[(m_nt, m_yr)] = match_idx

    return deduped


def _load_single_protocol_openalex_keys(paths: SearchPaths) -> dict[str, set[str]]:
    """Load work identity keys returned by single-protocol OpenAlex queries (`len(refs) == 1`)."""
    oa_qidx = _load_query_index(paths.raw_external_openalex_dir)
    keys_by_ref: dict[str, set[str]] = {}
    for json_path in sorted(paths.raw_external_openalex_dir.glob("oa_p_*.json")):
        refs = oa_qidx.get(json_path.name, [])
        if len(refs) != 1:
            continue
        ref = refs[0]
        key_set = keys_by_ref.setdefault(ref, set())
        try:
            payload = read_json(json_path)
        except Exception:  # noqa: BLE001
            continue
        for raw_w in payload.get("results") or []:
            pw = parse_openalex_work(raw_w)
            for k in (
                pw.get("openalex_id"),
                _normalize_doi(pw.get("doi")),
                _normalize_pmid(pw.get("pmid")),
                _parse_pmcid_any(pw.get("pmcid")),
                normalize_title_for_match(pw.get("title")),
            ):
                if k:
                    key_set.add(str(k))
    return keys_by_ref


def _work_in_single_oa_keys(work: dict[str, Any], allowed_keys: set[str]) -> bool:
    for k in (
        work.get("openalex_id"),
        _normalize_doi(work.get("doi")),
        _normalize_pmid(work.get("pmid")),
        _parse_pmcid_any(work.get("pmcid")),
        normalize_title_for_match(work.get("title")),
    ):
        if k and str(k) in allowed_keys:
            return True
    return False


def select_disambiguation_protocols(
    hits_csv: Path,
    *,
    max_calls: int = 44,
    extra_refs: Sequence[str] = (
        "19_192",
        "22_001826",
        "23_003422",
        "17_094",
        "22_001706",
        "21_001649",
        "22_001712",
        "23_002676",
        "23_003658",
        "25_005164",
        "17_090",
        "18_297",
    ),
) -> list[str]:
    """Select priority protocols among `api_fulltext_index_unverified_text` hits for single-protocol OpenAlex checks."""
    if not hits_csv.exists():
        return []
    inc = [r for r in read_csv_records(hits_csv) if _parse_bool(r.get("include_in_linkage"))]
    unv = [r for r in inc if r.get("id_match_context") == "api_fulltext_index_unverified_text"]
    pub_counts = Counter(
        (r.get("external_pub_id") or r.get("matched_bibcite_id") or "")
        for r in unv
    )
    multi_protos = {
        canonicalize_protocol_id(r["study_reference_id"])
        for r in unv
        if pub_counts.get(r.get("external_pub_id") or r.get("matched_bibcite_id") or "", 0) >= 2
    }
    auth1_protos = {
        canonicalize_protocol_id(r["study_reference_id"])
        for r in unv
        if int(r.get("author_surname_overlap") or 0) == 1
    }
    flagged = {canonicalize_protocol_id(x) for x in extra_refs if x}
    ordered = sorted(multi_protos | auth1_protos | flagged)
    return ordered[:max_calls]


def _load_all_cached_works(paths: SearchPaths) -> list[dict[str, Any]]:
    """Reconstruct raw parsed works from cached JSONs in `external_epmc/` and `external_openalex/`."""
    works: list[dict[str, Any]] = []
    epmc_qidx = _load_query_index(paths.raw_external_epmc_dir)
    oa_qidx = _load_query_index(paths.raw_external_openalex_dir)

    for json_path in sorted(paths.raw_external_epmc_dir.glob("epmc_*.json")):
        try:
            payload = read_json(json_path)
        except Exception:  # noqa: BLE001
            continue
        brefs = epmc_qidx.get(json_path.name, [])
        for h in (payload.get("resultList") or {}).get("result") or []:
            parsed = parse_epmc_search_hit(h)
            if brefs:
                parsed["_batch_protocol_refs"] = list(brefs)
            works.append(parsed)

    for json_path in sorted(paths.raw_external_openalex_dir.glob("oa_*.json")):
        try:
            payload = read_json(json_path)
        except Exception:  # noqa: BLE001
            continue
        brefs = oa_qidx.get(json_path.name, [])
        for w in payload.get("results") or []:
            parsed = parse_openalex_work(w)
            if brefs:
                parsed["_batch_protocol_refs"] = list(brefs)
            works.append(parsed)
    return _deduplicate_raw_works(works)


async def run_scaled_external_search(
    *,
    paths: SearchPaths | None = None,
    resume: bool = True,
    pilot_check: bool = False,
    pilot_csv_path: Path | None = None,
    limit: int | None = None,
    epmc_batch_size: int = EPMC_DEFAULT_BATCH_SIZE,
    openalex_batch_size: int = OPENALEX_DEFAULT_BATCH_SIZE,
    skip_epmc: bool = False,
    skip_openalex: bool = False,
    build_unified_only: bool = False,
    disambiguate_unverified: bool = False,
    max_disambiguate_calls: int = 44,
) -> dict[str, Any]:
    """Execute checkpointed OR-batched Europe PMC + OpenAlex search and build unified outputs."""
    resolved_paths = paths or resolve_search_paths()
    ensure_external_search_dirs(resolved_paths)

    targets = select_target_protocols(
        resolved_paths,
        pilot_check=pilot_check,
        pilot_csv_path=pilot_csv_path,
        limit=limit,
    )

    mailto = os.environ.get("CPRD_CROSSREF_MAILTO", "research@illingani.co.uk").strip()
    oa_api_key = os.environ.get("OPENALEX_API_KEY", "").strip()

    checkpoints = load_latest_checkpoints(resolved_paths.status_jsonl) if resume else {}
    epmc_todo: list[PreparedTargetProtocol] = []
    openalex_todo: list[PreparedTargetProtocol] = []

    epmc_status_map: dict[tuple[str, str], str] = {}
    openalex_status_map: dict[tuple[str, str], str] = {}
    epmc_raw_count_map: dict[tuple[str, str], int] = {}
    openalex_raw_count_map: dict[tuple[str, str], int] = {}

    for proto in targets:
        key = (proto.study_slug, proto.study_reference_id)
        cp = checkpoints.get(key)
        epmc_ok = bool(cp and cp.get("epmc_status") == "ok")
        oa_ok = bool(cp and cp.get("openalex_status") == "ok")
        if resume and epmc_ok and oa_ok:
            epmc_status_map[key] = "ok"
            openalex_status_map[key] = "ok"
            epmc_raw_count_map[key] = int(cp.get("epmc_raw_count") or 0)
            openalex_raw_count_map[key] = int(cp.get("openalex_raw_count") or 0)
            continue

        if skip_epmc or (resume and epmc_ok):
            epmc_status_map[key] = "ok" if epmc_ok else "skipped"
            epmc_raw_count_map[key] = int(cp.get("epmc_raw_count") or 0) if cp else 0
        else:
            epmc_todo.append(proto)

        if skip_openalex or (resume and oa_ok):
            openalex_status_map[key] = "ok" if oa_ok else "skipped"
            openalex_raw_count_map[key] = int(cp.get("openalex_raw_count") or 0) if cp else 0
        else:
            openalex_todo.append(proto)

    epmc_limiter = AsyncRateLimiter(EPMC_MAX_RPS)
    oa_limiter = AsyncRateLimiter(OPENALEX_MAX_RPS)
    html_limiter = AsyncRateLimiter(HTML_MAX_RPS)
    epmc_sem = asyncio.Semaphore(EPMC_CONCURRENCY)
    oa_sem = asyncio.Semaphore(OPENALEX_CONCURRENCY)
    html_sem = asyncio.Semaphore(HTML_CONCURRENCY)
    status_lock = asyncio.Lock()

    collected_works: list[dict[str, Any]] = []

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=True) as client:
        if not build_unified_only:
            # 1. Run Europe PMC OR-batched search
            if epmc_todo:
                epmc_batches = [
                    epmc_todo[i : i + max(1, epmc_batch_size)]
                    for i in range(0, len(epmc_todo), max(1, epmc_batch_size))
                ]
                pbar = tqdm(total=len(epmc_batches), desc="Europe PMC OR-batches", unit="batch")
                for batch in epmc_batches:
                    st_map, items, cnt_map = await _search_epmc_batch_recursive(
                        client,
                        epmc_limiter,
                        epmc_sem,
                        resolved_paths.raw_external_epmc_dir,
                        batch,
                        resume=resume,
                    )
                    epmc_status_map.update(st_map)
                    epmc_raw_count_map.update(cnt_map)
                    collected_works.extend(items)
                    pbar.update(1)
                pbar.close()

            # 2. Run OpenAlex OR-batched search
            if openalex_todo:
                oa_batches = [
                    openalex_todo[i : i + max(1, openalex_batch_size)]
                    for i in range(0, len(openalex_todo), max(1, openalex_batch_size))
                ]
                pbar = tqdm(total=len(oa_batches), desc="OpenAlex OR-batches", unit="batch")
                quota_hit = False
                for batch in oa_batches:
                    if quota_hit:
                        for p in batch:
                            key = (p.study_slug, p.study_reference_id)
                            openalex_status_map[key] = "error"
                            openalex_raw_count_map[key] = 0
                        pbar.update(1)
                        continue
                    try:
                        st_map, items, cnt_map = await _search_openalex_batch_recursive(
                            client,
                            oa_limiter,
                            oa_sem,
                            resolved_paths.raw_external_openalex_dir,
                            batch,
                            mailto=mailto,
                            api_key=oa_api_key,
                            resume=resume,
                        )
                        openalex_status_map.update(st_map)
                        openalex_raw_count_map.update(cnt_map)
                        collected_works.extend(items)
                    except OpenAlexQuotaExhaustedError:
                        quota_hit = True
                        for p in batch:
                            key = (p.study_slug, p.study_reference_id)
                            openalex_status_map[key] = "error"
                            openalex_raw_count_map[key] = 0
                    pbar.update(1)
                pbar.close()

            # 2b. Optional single-protocol OpenAlex disambiguation for OR-batch unverified_text hits
            if disambiguate_unverified and not skip_openalex:
                disambig_refs = select_disambiguation_protocols(
                    resolved_paths.hits_csv,
                    max_calls=max_disambiguate_calls,
                )
                targets_by_ref_only = {p.study_reference_id: p for p in targets}
                disambig_protos = [
                    targets_by_ref_only[r] for r in disambig_refs if r in targets_by_ref_only
                ]
                if disambig_protos:
                    pbar = tqdm(
                        total=len(disambig_protos),
                        desc="OpenAlex single-protocol disambiguation",
                        unit="proto",
                    )
                    for proto in disambig_protos:
                        safe_ref = re.sub(r"[^A-Za-z0-9_]", "_", proto.study_reference_id)
                        query = build_openalex_batch_query([proto.study_reference_id])
                        try:
                            status, works, _cnt, _sat = await _fetch_openalex_query_pages(
                                client,
                                oa_limiter,
                                oa_sem,
                                resolved_paths.raw_external_openalex_dir,
                                query,
                                f"oa_p_{safe_ref}",
                                mailto=mailto,
                                api_key=oa_api_key,
                                batch_refs=[proto.study_reference_id],
                                per_page=200,
                                saturation_limit=None,
                                max_pages=1,
                                resume=resume,
                            )
                            if status == "ok":
                                for w in works:
                                    parsed = parse_openalex_work(w)
                                    parsed["_batch_protocol_refs"] = [proto.study_reference_id]
                                    parsed["_hint_protocol_keys"] = [(proto.study_slug, proto.study_reference_id)]
                                    collected_works.append(parsed)
                        except OpenAlexQuotaExhaustedError:
                            pbar.update(1)
                            break
                        pbar.update(1)
                    pbar.close()

        # Reconstruct full deduplicated work pool from cache + current run so --resume builds complete hits
        cached_works = _load_all_cached_works(resolved_paths)
        all_works = _deduplicate_raw_works(list(cached_works) + list(collected_works))
        single_oa_keys_by_ref = _load_single_protocol_openalex_keys(resolved_paths)

        # 3. Fetch fullTextXML and OA HTML for candidate works that need full-text verification / sections
        min_target_year = min(
            (p.approval_year for p in targets if p.approval_year is not None),
            default=2015,
        )
        all_target_surnames = {s for p in targets for s in p.surnames}

        def _work_is_plausible_for_hydration(work: dict[str, Any]) -> bool:
            pub_yr = parse_int_year(work.get("pub_year"))
            if pub_yr is not None and pub_yr < (min_target_year - 1):
                return False
            title_abs = f"{work.get('title') or ''} {work.get('abstract') or ''} {work.get('snippet') or ''}"
            if _CPRD_DOCUMENT_CONTEXT_RE.search(title_abs):
                return True
            if any(ws in all_target_surnames for ws in _work_surnames(work)):
                return True
            # Also hydrate EPMC hits if they matched in single-protocol query or already contain an ID pattern
            if work.get("_hint_protocol_keys") or extract_protocol_ids(title_abs):
                return True
            return False

        async def _hydrate_work(work: dict[str, Any]) -> None:
            pub_yr = parse_int_year(work.get("pub_year"))
            if pub_yr is not None and pub_yr < (min_target_year - 1):
                return
            pmcid = _parse_pmcid_any(work.get("pmcid"))
            if pmcid:
                xml_sec = await _fetch_xml_for_pmcid(
                    client,
                    epmc_limiter,
                    epmc_sem,
                    resolved_paths.raw_epmc_fulltext_dir,
                    pmcid,
                    resume=resume,
                )
                work["xml_full_non_ref_text"] = xml_sec["full_non_ref_text"]
                if xml_sec["methods_text_full"] or xml_sec["ethics_text_full"] or xml_sec["results_text_full"]:
                    work["methods_text_full"] = xml_sec["methods_text_full"]
                    work["ethics_text_full"] = xml_sec["ethics_text_full"]
                    work["results_text_full"] = xml_sec["results_text_full"]
                    work["text_source_format"] = "epmc_xml"
                elif xml_sec["full_non_ref_text"]:
                    work["text_source_format"] = "epmc_xml"

            if not work.get("xml_full_non_ref_text") and work.get("oa_html_urls") and work.get("is_open_access") and _work_is_plausible_for_hydration(work):
                cls_check = _classify_publication_record(
                    title=str(work.get("title") or ""),
                    doi=str(work.get("doi") or ""),
                    pmid=str(work.get("pmid") or ""),
                    journal=str(work.get("journal") or ""),
                    issn_isbn=str(work.get("issn_isbn") or ""),
                    abstract=str(work.get("abstract") or ""),
                    pub_types=work.get("pub_types") or [],
                    epmc_source=str(work.get("epmc_source") or ""),
                    page_info=str(work.get("page_info") or ""),
                    source_apis=str(work.get("source_api") or ""),
                )
                if not cls_check["include_in_linkage"]:
                    return
                html_sec = await _fetch_oa_html_texts(
                    client,
                    html_limiter,
                    html_sem,
                    resolved_paths.raw_external_html_dir,
                    list(work["oa_html_urls"])[:2],
                    mailto=mailto,
                    resume=resume,
                )
                work["html_full_non_ref_text"] = html_sec["full_non_ref_text"]
                if html_sec["full_non_ref_text"]:
                    work["methods_text_full"] = html_sec["methods_text_full"] or html_sec["full_non_ref_text"][:4000]
                    work["ethics_text_full"] = html_sec["ethics_text_full"]
                    work["results_text_full"] = html_sec["results_text_full"]
                    work["text_source_format"] = "oa_html"

        if not build_unified_only and all_works:
            await _prefetch_pmc_xml_via_ncbi(
                client,
                resolved_paths.raw_epmc_fulltext_dir,
                all_works,
                min_target_year=min_target_year,
                mailto=mailto,
                resume=resume,
            )
            hydrate_tasks = [_hydrate_work(w) for w in all_works]
            pbar = tqdm(total=len(hydrate_tasks), desc="Hydrating OA XML/HTML", unit="work")
            for coro in asyncio.as_completed(hydrate_tasks):
                await coro
                pbar.update(1)
            pbar.close()
        else:
            # Hydrate purely from local XML/HTML caches if build_unified_only
            for w in all_works:
                pmcid = _parse_pmcid_any(w.get("pmcid"))
                if pmcid:
                    xml_path = resolved_paths.raw_epmc_fulltext_dir / f"{pmcid}.xml"
                    if xml_path.exists():
                        xml_sec = extract_xml_texts_for_search(xml_path.read_text(encoding="utf-8"))
                        w["xml_full_non_ref_text"] = xml_sec["full_non_ref_text"]
                        w["methods_text_full"] = xml_sec["methods_text_full"]
                        w["ethics_text_full"] = xml_sec["ethics_text_full"]
                        w["results_text_full"] = xml_sec["results_text_full"]
                        if xml_sec["full_non_ref_text"]:
                            w["text_source_format"] = "epmc_xml"
                if not w.get("xml_full_non_ref_text") and w.get("oa_html_urls"):
                    for url in w["oa_html_urls"]:
                        hp = resolved_paths.raw_external_html_dir / f"html_{_sha1_hex(url)[:16]}.html"
                        if hp.exists():
                            html_sec = extract_html_texts_for_search(hp.read_text(encoding="utf-8"))
                            if html_sec["full_non_ref_text"]:
                                w["html_full_non_ref_text"] = html_sec["full_non_ref_text"]
                                w["methods_text_full"] = html_sec["methods_text_full"] or html_sec["full_non_ref_text"][:4000]
                                w["ethics_text_full"] = html_sec["ethics_text_full"]
                                w["results_text_full"] = html_sec["results_text_full"]
                                w["text_source_format"] = "oa_html"
                                break

    # 4. Evaluate candidate works against target protocols
    bib_index = _build_internal_bib_index(resolved_paths)
    evals_by_proto: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)

    # Index target protocols by base ID and surname for fast candidate routing
    targets_by_key: dict[tuple[str, str], PreparedTargetProtocol] = {
        (p.study_slug, p.study_reference_id): p for p in targets
    }
    targets_by_base_id: dict[str, list[PreparedTargetProtocol]] = defaultdict(list)
    targets_by_variant_canon: dict[str, list[PreparedTargetProtocol]] = defaultdict(list)
    targets_by_surname: dict[str, list[PreparedTargetProtocol]] = defaultdict(list)
    for p in targets:
        if p.canonical_base_id:
            targets_by_base_id[p.canonical_base_id].append(p)
        for v in p.query_variants:
            vc = canonicalize_protocol_id(v)
            if vc:
                targets_by_variant_canon[vc].append(p)
        for s in p.surnames:
            targets_by_surname[s].append(p)

    for work in tqdm(all_works, desc="Evaluating candidate matches", unit="work"):
        candidate_proto_keys: dict[tuple[str, str], bool] = {}
        # (a) Hint keys from single-protocol queries
        for hk in work.get("_hint_protocol_keys") or []:
            if hk in targets_by_key:
                candidate_proto_keys[hk] = True

        # (b) Protocol IDs extracted from work title / abstract / snippet / XML / HTML
        combined_text = "\n".join(
            [
                str(work.get("title") or ""),
                str(work.get("abstract") or ""),
                str(work.get("snippet") or ""),
                str(work.get("xml_full_non_ref_text") or ""),
                str(work.get("html_full_non_ref_text") or ""),
            ]
        )
        for cid in extract_protocol_ids(combined_text):
            c_base = canonicalize_base_protocol_id(cid)
            cands = targets_by_base_id.get(c_base, ())
            if not cands:
                continue
            cid_fmt = protocol_id_digit_format(cid)
            exact_fmt = [tp for tp in cands if protocol_id_digit_format(tp.study_reference_id) == cid_fmt]
            routed = exact_fmt if exact_fmt else cands
            for tp in routed:
                candidate_proto_keys.setdefault((tp.study_slug, tp.study_reference_id), False)

        # Direct O(1) lookup for raw ID tokens whose surrounding phrasing wasn't caught by extract_protocol_ids
        seen_raw_tokens: set[str] = set()
        for m in _RAW_ID_TOKEN_RE.finditer(combined_text):
            tok_canon = canonicalize_protocol_id(m.group(1))
            if not tok_canon or tok_canon in seen_raw_tokens:
                continue
            seen_raw_tokens.add(tok_canon)
            for tp in targets_by_variant_canon.get(tok_canon, ()):
                candidate_proto_keys.setdefault((tp.study_slug, tp.study_reference_id), False)

        # (c) Author-surname candidate check for works lacking verified local full text (scoped to queried batch refs when available)
        if not work.get("xml_full_non_ref_text") and not work.get("html_full_non_ref_text"):
            scoped_refs = set(work.get("_batch_protocol_refs") or [])
            for ws in _work_surnames(work):
                for tp in targets_by_surname.get(ws, ()):
                    if scoped_refs and tp.study_reference_id not in scoped_refs:
                        continue
                    candidate_proto_keys.setdefault((tp.study_slug, tp.study_reference_id), False)

        for key, is_single in candidate_proto_keys.items():
            tp = targets_by_key[key]
            ev = evaluate_protocol_work_candidate(tp, work, is_single_proto_query=is_single)
            if ev is not None:
                if (
                    ev["id_match_context"] == "api_fulltext_index_unverified_text"
                    and "openalex" in str(work.get("source_api") or "")
                    and tp.study_reference_id in single_oa_keys_by_ref
                ):
                    if not _work_in_single_oa_keys(work, single_oa_keys_by_ref[tp.study_reference_id]):
                        ev["corroboration_passed"] = False
                        ev["include_in_linkage"] = False
                        ev["exclusion_reason"] = (
                            f"{ev['exclusion_reason']}; or_batch_cross_contamination"
                            if ev["exclusion_reason"]
                            else "or_batch_cross_contamination"
                        )
                evals_by_proto[key].append(ev)

    # Deduplicate per-protocol hits on work identity
    hit_rows: list[dict[str, Any]] = []
    external_sections_by_id: dict[str, dict[str, Any]] = {}
    audit_candidates: list[dict[str, Any]] = []

    # 5. Append checkpoint status records (only for newly evaluated protocols when not build_unified_only)
    now_utc = utc_now_iso()
    new_checkpoints: list[dict[str, Any]] = []

    for proto in targets:
        key = (proto.study_slug, proto.study_reference_id)
        raw_evs = evals_by_proto.get(key, [])

        # Deduplicate evaluations for the same work under this protocol
        by_work_key: dict[str, dict[str, Any]] = {}
        for ev in raw_evs:
            wk = _work_identity_key(ev["work"])
            prev = by_work_key.get(wk)
            if prev is None:
                by_work_key[wk] = ev
            else:
                # Prefer included over excluded, higher context priority, higher evidence depth
                prev_rank = (
                    1 if prev["include_in_linkage"] else 0,
                    _ID_CONTEXT_PRIORITY.get(prev["id_match_context"], 0),
                    _EVIDENCE_DEPTH_PRIORITY.get(prev["evidence_depth"], 0),
                )
                cur_rank = (
                    1 if ev["include_in_linkage"] else 0,
                    _ID_CONTEXT_PRIORITY.get(ev["id_match_context"], 0),
                    _EVIDENCE_DEPTH_PRIORITY.get(ev["evidence_depth"], 0),
                )
                if cur_rank > prev_rank:
                    ev["work"] = _merge_work_records(prev["work"], ev["work"])
                    by_work_key[wk] = ev
                else:
                    prev["work"] = _merge_work_records(prev["work"], ev["work"])

        deduped_evs = list(by_work_key.values())
        validated_count = 0
        validated_ext_results_count = 0
        recovered_internal_count = 0

        for ev in deduped_evs:
            work = ev["work"]
            matched_bid = match_work_against_cprd_bibliography(work, bib_index)
            in_bib = bool(matched_bid)

            # Inherit authoritative R3 classification from bibliography_classified.csv for internal matches
            if in_bib:
                bib_cls = (bib_index.get("classified") or {}).get(matched_bid)
                if bib_cls:
                    ev["publication_content_type"] = bib_cls["publication_content_type"]
                    ev["is_results_publication"] = bib_cls["is_results_publication"]
                    if not bib_cls["include_in_linkage"]:
                        ev["include_in_linkage"] = False
                        reason_tag = f"non_results_{bib_cls['publication_content_type']}"
                        existing_reasons = [r.strip() for r in str(ev.get("exclusion_reason") or "").split(";") if r.strip()]
                        if reason_tag not in existing_reasons:
                            existing_reasons.append(reason_tag)
                        ev["exclusion_reason"] = "; ".join(existing_reasons)

            work_ext_hash = f"EXT_{_sha1_hex(_work_identity_key(work))[:10]}"
            ext_pub_id = "" if (in_bib or not ev["corroboration_passed"]) else work_ext_hash
            hit_id = f"{proto.study_slug}__{proto.study_reference_id}__{matched_bid or work_ext_hash}"

            if ev["include_in_linkage"]:
                validated_count += 1
                if in_bib:
                    recovered_internal_count += 1
                elif ev["is_results_publication"]:
                    validated_ext_results_count += 1

            hit_row = {
                "hit_id": hit_id,
                "study_reference_id": proto.study_reference_id,
                "study_slug": proto.study_slug,
                "approval_year": "" if proto.approval_year is None else proto.approval_year,
                "source_apis": work.get("source_api") or "epmc",
                "in_cprd_bibliography": in_bib,
                "matched_bibcite_id": matched_bid,
                "external_pub_id": ext_pub_id,
                "pmid": work.get("pmid") or "",
                "pmcid": work.get("pmcid") or "",
                "doi": work.get("doi") or "",
                "pub_year": "" if work.get("pub_year") is None else work["pub_year"],
                "journal": work.get("journal") or "",
                "title": work.get("title") or "",
                "authors_raw": "; ".join(work.get("authors_full") or []),
                "author_surname_overlap": ev["author_surname_overlap"],
                "title_token_set": ev["title_token_set"],
                "id_match_context": ev["id_match_context"],
                "evidence_depth": ev["evidence_depth"],
                "is_cross_format": ev["is_cross_format"],
                "corroboration_passed": ev["corroboration_passed"],
                "publication_content_type": ev["publication_content_type"],
                "is_results_publication": ev["is_results_publication"],
                "include_in_linkage": ev["include_in_linkage"],
                "exclusion_reason": ev["exclusion_reason"],
            }
            hit_rows.append(hit_row)

            # Store external full-text sections for M3 adherence scoring
            if not in_bib and ext_pub_id and ev["include_in_linkage"]:
                src_fmt = str(work.get("text_source_format") or "")
                if src_fmt not in {"epmc_xml", "oa_html"}:
                    src_fmt = "abstract_only"
                external_sections_by_id[ext_pub_id] = {
                    "external_pub_id": ext_pub_id,
                    "pmid": work.get("pmid") or "",
                    "pmcid": work.get("pmcid") or "",
                    "doi": work.get("doi") or "",
                    "abstract": work.get("abstract") or "",
                    "methods_text_full": ev["methods_text_full"],
                    "ethics_text_full": ev["ethics_text_full"],
                    "results_text_full": ev["results_text_full"],
                    "source_format": src_fmt,
                }

            if not in_bib and ev["include_in_linkage"]:
                audit_candidates.append(
                    {
                        **hit_row,
                        "protocol_title": proto.title,
                        "matched_id_snippet": ev["matched_id_snippet"],
                    }
                )

        if not build_unified_only:
            cp_old = checkpoints.get(key)
            ep_st = epmc_status_map.get(key, cp_old.get("epmc_status") if cp_old else "ok")
            oa_st = openalex_status_map.get(key, cp_old.get("openalex_status") if cp_old else "ok")
            if not (resume and cp_old and cp_old.get("epmc_status") == "ok" and cp_old.get("openalex_status") == "ok"):
                new_checkpoints.append(
                    {
                        "study_reference_id": proto.study_reference_id,
                        "study_slug": proto.study_slug,
                        "approval_year": proto.approval_year,
                        "epmc_status": ep_st,
                        "epmc_raw_count": epmc_raw_count_map.get(key, 0),
                        "openalex_status": oa_st,
                        "openalex_raw_count": openalex_raw_count_map.get(key, 0),
                        "validated_hit_count": validated_count,
                        "validated_external_original_count": validated_ext_results_count,
                        "recovered_internal_count": recovered_internal_count,
                        "searched_utc": now_utc,
                    }
                )

    if new_checkpoints:
        async with status_lock:
            resolved_paths.status_jsonl.parent.mkdir(parents=True, exist_ok=True)
            with resolved_paths.status_jsonl.open("a", encoding="utf-8") as handle:
                for rec in new_checkpoints:
                    handle.write(json.dumps(rec, ensure_ascii=False) + "\n")
                handle.flush()

    hit_rows.sort(
        key=lambda r: (
            str(r["study_reference_id"]),
            str(r["study_slug"]),
            0 if r["include_in_linkage"] else 1,
            str(r["external_pub_id"] or r["matched_bibcite_id"]),
        )
    )
    write_csv_records(resolved_paths.hits_csv, hit_rows, EXTERNAL_SEARCH_HIT_COLUMNS)

    ext_sections_list = sorted(external_sections_by_id.values(), key=lambda x: x["external_pub_id"])
    write_jsonl(resolved_paths.external_sections_jsonl, ext_sections_list)

    unified_rows = build_linkage_pairs_unified(
        paths=resolved_paths,
        hit_rows=hit_rows,
        all_works_by_ext_id={
            f"EXT_{_sha1_hex(_work_identity_key(w))[:10]}": w for w in all_works
        },
        targets_by_key=targets_by_key,
    )

    audit_report = build_external_verification_audit(
        paths=resolved_paths,
        hit_rows=hit_rows,
        audit_candidates=audit_candidates,
        targets=targets,
        pilot_check=pilot_check,
        pilot_csv_path=pilot_csv_path,
    )

    return {
        "targets_evaluated": len(targets),
        "new_checkpoints_written": len(new_checkpoints),
        "total_hit_rows": len(hit_rows),
        "included_hit_rows": sum(1 for r in hit_rows if _parse_bool(r["include_in_linkage"])),
        "external_results_hits": sum(
            1
            for r in hit_rows
            if _parse_bool(r["include_in_linkage"]) and not _parse_bool(r["in_cprd_bibliography"])
        ),
        "recovered_internal_hits": sum(
            1
            for r in hit_rows
            if _parse_bool(r["include_in_linkage"]) and _parse_bool(r["in_cprd_bibliography"])
        ),
        "external_sections_written": len(ext_sections_list),
        "unified_pairs_written": len(unified_rows),
        "audit_sample_size": len(audit_report.get("stratified_sample") or []),
    }


def build_linkage_pairs_unified(
    *,
    paths: SearchPaths,
    hit_rows: Sequence[dict[str, Any]] | None = None,
    all_works_by_ext_id: dict[str, dict[str, Any]] | None = None,
    targets_by_key: dict[tuple[str, str], PreparedTargetProtocol] | None = None,
) -> list[dict[str, Any]]:
    """Combine cleaned internal `linkage_pairs.csv` + recovered internal + validated external results pairs."""
    hits = list(hit_rows) if hit_rows is not None else (
        read_csv_records(paths.hits_csv) if paths.hits_csv.exists() else []
    )
    all_works_by_ext_id = all_works_by_ext_id or {}

    # Load approved studies for metadata lookup
    approved_map: dict[tuple[str, str], PreparedTargetProtocol] = dict(targets_by_key or {})
    approved_csv = paths.processed_dir / "cprd_approved_studies.csv"
    if approved_csv.exists():
        for row in read_csv_records(approved_csv):
            tp = _prepare_target_protocol(row)
            approved_map.setdefault((tp.study_slug, tp.study_reference_id), tp)

    # Load internal bibliography metadata + classification
    bib_meta: dict[str, dict[str, Any]] = {}
    for b_csv in (
        paths.processed_dir / "cprd_bibliography.csv",
        paths.processed_dir / "bibliography_enriched.csv",
        paths.processed_dir / "bibliography_classified.csv",
    ):
        if b_csv.exists():
            for row in read_csv_records(b_csv):
                bid = clean_text(row.get("bibcite_id"))
                if bid:
                    bib_meta.setdefault(bid, {}).update({k: v for k, v in row.items() if v != ""})

    # Optional baseline adherence_scores pair_ids to tag internal_existing vs internal_recovered
    baseline_pair_ids: set[str] = set()
    adh_scores_path = paths.processed_dir / "adherence_scores.csv"
    if adh_scores_path.exists():
        baseline_pair_ids = {
            clean_text(r.get("pair_id"))
            for r in read_csv_records(adh_scores_path)
            if clean_text(r.get("pair_id"))
        }

    unified: list[dict[str, Any]] = []
    seen_pair_ids: set[str] = set()
    seen_internal_triples: set[tuple[str, str, str]] = set()

    # 1. Existing / M1-recovered internal linkage_pairs.csv
    internal_linkage_path = paths.processed_dir / "linkage_pairs.csv"
    if internal_linkage_path.exists():
        for row in read_csv_records(internal_linkage_path):
            pid = clean_text(row.get("pair_id"))
            bid = clean_text(row.get("bibcite_id"))
            slug = clean_text(row.get("study_slug"))
            ref = canonicalize_protocol_id(row.get("study_reference_id") or "")
            if not pid or pid in seen_pair_ids:
                continue
            seen_pair_ids.add(pid)
            seen_internal_triples.add((slug, ref, bid))

            b_rec = bib_meta.get(bid, {})
            ctype = clean_text(b_rec.get("publication_content_type"))
            if ctype:
                is_res = _parse_bool(b_rec.get("is_results_publication")) if b_rec.get("is_results_publication") != "" else (ctype in RESULTS_CONTENT_TYPES)
                inc_adh = _parse_bool(b_rec.get("include_in_linkage")) if b_rec.get("include_in_linkage") != "" else is_res
            else:
                cls_res = _classify_publication_record(
                    title=str(b_rec.get("title") or ""),
                    doi=str(b_rec.get("doi") or ""),
                    journal=str(b_rec.get("journal") or ""),
                    issn_isbn=str(b_rec.get("issn_isbn") or ""),
                    abstract=str(b_rec.get("enriched_abstract") or ""),
                    pub_types=[],
                    source_apis=str(b_rec.get("enriched_source") or ""),
                )
                ctype = cls_res["publication_content_type"]
                is_res = cls_res["is_results_publication"]
                inc_adh = cls_res["include_in_linkage"]

            if baseline_pair_ids:
                origin = "internal_existing" if pid in baseline_pair_ids else "internal_recovered"
            else:
                origin = "internal_existing"

            out_row = {col: row.get(col, "") for col in LINKAGE_PAIR_COLUMNS}
            out_row.update(
                {
                    "link_origin": origin,
                    "external_pub_id": "",
                    "publication_content_type": ctype,
                    "is_results_publication": is_res,
                    "include_in_primary_adherence": inc_adh,
                    "pmid": _normalize_pmid(b_rec.get("pmid")),
                    "pmcid": _parse_pmcid_any(b_rec.get("enriched_pmcid") or b_rec.get("pmcid")),
                    "doi": _normalize_doi(b_rec.get("doi")),
                    "pub_title": clean_text(str(b_rec.get("title") or "")),
                    "journal": clean_text(str(b_rec.get("journal") or "")),
                }
            )
            unified.append(out_row)

    # 2. M2 recovered internal & validated external results pairs
    for h in hits:
        if not _parse_bool(h.get("include_in_linkage")):
            continue
        in_bib = _parse_bool(h.get("in_cprd_bibliography"))
        slug = clean_text(h.get("study_slug"))
        ref = canonicalize_protocol_id(h.get("study_reference_id") or "")
        proto = approved_map.get((slug, ref))
        pub_yr = parse_int_year(h.get("pub_year"))
        app_yr = parse_int_year(h.get("approval_year")) or (proto.approval_year if proto else None)
        lag_years: int | str = (pub_yr - app_yr) if (pub_yr is not None and app_yr is not None) else ""

        if in_bib:
            bid = clean_text(h.get("matched_bibcite_id"))
            if not bid or (slug, ref, bid) in seen_internal_triples:
                continue
            pair_id = f"{slug}__{ref}__{bid}"
            if pair_id in seen_pair_ids:
                continue
            seen_pair_ids.add(pair_id)
            seen_internal_triples.add((slug, ref, bid))
            b_rec = bib_meta.get(bid, {})
            origin = "internal_recovered"
            ext_id = ""
        else:
            bid = ""
            ext_id = clean_text(h.get("external_pub_id"))
            if not ext_id:
                continue
            pair_id = f"{slug}__{ref}__{ext_id}"
            if pair_id in seen_pair_ids:
                continue
            seen_pair_ids.add(pair_id)
            src_api = str(h.get("source_apis") or "epmc")
            if src_api == "epmc+openalex":
                origin = "external_epmc_openalex"
            elif src_api == "openalex":
                origin = "external_openalex"
            else:
                origin = "external_epmc"

        is_cross = _parse_bool(h.get("is_cross_format"))
        match_tier = "Tier 1B" if is_cross else "Tier 1A"
        comp_score = 0.98 if is_cross else 1.00

        title_str = clean_text(str(h.get("title") or ""))
        norm_pub_title = normalize_title_for_matching(title_str)
        if proto:
            t_set = float(fuzz.token_set_ratio(proto.norm_title, norm_pub_title)) if (proto.norm_title and norm_pub_title) else 0.0
            t_wratio = float(fuzz.WRatio(proto.norm_title, norm_pub_title)) if (proto.norm_title and norm_pub_title) else 0.0
            work_obj = all_works_by_ext_id.get(ext_id, {})
            raw_authors = work_obj.get("authors_full") or [a.strip() for a in str(h.get("authors_raw") or "").split(";") if a.strip()]
            surnames = []
            seen_s: set[str] = set()
            for a in raw_authors:
                ns = normalize_surname(str(a))
                if ns and ns not in {"al", "et"} and ns not in seen_s:
                    seen_s.add(ns)
                    surnames.append(ns)
            matched_s = match_author_surnames(proto.surnames, surnames)
            inst_ov = institution_overlap(proto.institutions_raw, work_obj.get("affiliations", []))
        else:
            t_set = float(h.get("title_token_set") or 0.0)
            t_wratio = t_set
            matched_s = []
            inst_ov = 0.0

        ctype = clean_text(str(h.get("publication_content_type") or "original_research"))
        is_res = _parse_bool(h.get("is_results_publication"))

        unified.append(
            {
                "pair_id": pair_id,
                "study_reference_id": ref,
                "study_slug": slug,
                "bibcite_id": bid,
                "match_tier": match_tier,
                "match_confidence": "definite",
                "composite_score": comp_score,
                "title_token_set": round(t_set, 2),
                "title_wratio": round(t_wratio, 2),
                "author_surname_overlap": int(h.get("author_surname_overlap") or len(matched_s)),
                "matched_surnames_json": json.dumps(matched_s, ensure_ascii=False),
                "institution_overlap": round(inst_ov, 4),
                "pub_year": "" if pub_yr is None else pub_yr,
                "approval_year": "" if app_yr is None else app_yr,
                "lag_years": lag_years,
                "tie_flag": False,
                "match_rationale": (
                    f"Scaled external search ({h.get('source_apis')}; "
                    f"context={h.get('id_match_context')}; depth={h.get('evidence_depth')})"
                ),
                "link_origin": origin,
                "external_pub_id": ext_id,
                "publication_content_type": ctype,
                "is_results_publication": is_res,
                "include_in_primary_adherence": is_res,
                "pmid": clean_text(str(h.get("pmid") or "")),
                "pmcid": clean_text(str(h.get("pmcid") or "")),
                "doi": clean_text(str(h.get("doi") or "")),
                "pub_title": title_str,
                "journal": clean_text(str(h.get("journal") or "")),
            }
        )

    unified.sort(
        key=lambda r: (
            0 if str(r["link_origin"]).startswith("internal") else 1,
            TIER_PRIORITY.get(str(r["match_tier"]), 99),
            str(r["study_reference_id"]),
            str(r["pair_id"]),
        )
    )
    write_csv_records(paths.unified_pairs_csv, unified, LINKAGE_PAIR_UNIFIED_COLUMNS)
    return unified


def build_external_verification_audit(
    *,
    paths: SearchPaths,
    hit_rows: Sequence[dict[str, Any]],
    audit_candidates: Sequence[dict[str, Any]],
    targets: Sequence[PreparedTargetProtocol],
    pilot_check: bool = False,
    pilot_csv_path: Path | None = None,
    sample_size: int = 50,
    seed: int = 42,
) -> dict[str, Any]:
    """Build `outputs/tables/external_verification_audit.json` with stratified sample (n >= 40) & invariants."""
    rng = random.Random(seed)
    by_stratum: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for cand in audit_candidates:
        yr = parse_int_year(cand.get("approval_year"))
        if yr is None:
            era = "year_missing"
        elif yr <= 2021:
            era = "2015_2021"
        elif yr <= 2024:
            era = "2022_2024"
        else:
            era = "2025_2026"
        stratum = (
            str(cand.get("source_apis") or ""),
            era,
            str(cand.get("id_match_context") or ""),
        )
        by_stratum[stratum].append(dict(cand))

    sampled: list[dict[str, Any]] = []
    if len(audit_candidates) <= sample_size:
        sampled = [dict(c) for c in audit_candidates]
    else:
        strata_keys = sorted(by_stratum.keys())
        # Proportional allocation with minimum 1 per stratum
        remaining = sample_size
        selected_ids: set[str] = set()
        for sk in strata_keys:
            pool = sorted(by_stratum[sk], key=lambda x: str(x["hit_id"]))
            rng.shuffle(pool)
            take = max(1, round(sample_size * len(pool) / len(audit_candidates)))
            take = min(take, len(pool), remaining)
            for item in pool[:take]:
                sampled.append(item)
                selected_ids.add(str(item["hit_id"]))
                remaining -= 1
                if remaining == 0:
                    break
            if remaining == 0:
                break
        if remaining > 0:
            leftover = [dict(c) for c in audit_candidates if str(c["hit_id"]) not in selected_ids]
            leftover.sort(key=lambda x: str(x["hit_id"]))
            rng.shuffle(leftover)
            sampled.extend(leftover[:remaining])

    # Invariant checks
    uncorr_cross = [
        r for r in hit_rows
        if _parse_bool(r.get("include_in_linkage"))
        and _parse_bool(r.get("is_cross_format"))
        and not _parse_bool(r.get("corroboration_passed"))
    ]
    weak_unverified = [
        r for r in hit_rows
        if _parse_bool(r.get("include_in_linkage"))
        and r.get("id_match_context") == "api_fulltext_index_unverified_text"
        and (int(r.get("author_surname_overlap") or 0) < 1 or float(r.get("title_token_set") or 0.0) < 60.0)
    ]

    pilot_summary: dict[str, Any] = {}
    p_csv = pilot_csv_path or (paths.tables_dir / "pilot_external_epmc_50.csv")
    if p_csv.exists():
        pilot_rows = _read_csv_bom_safe(p_csv)
        expected_ext_orig = {
            canonicalize_protocol_id(r["protocol_id"])
            for r in pilot_rows
            if r.get("in_cprd_bibliography") == "No"
            and canonicalize_protocol_id(r["protocol_id"]) not in {"17_118", "17_043"}
        }
        expected_ext_nonres = {
            canonicalize_protocol_id(r["protocol_id"])
            for r in pilot_rows
            if r.get("in_cprd_bibliography") == "No"
            and canonicalize_protocol_id(r["protocol_id"]) in {"17_118", "17_043"}
        }
        expected_internal = {
            canonicalize_protocol_id(r["protocol_id"])
            for r in pilot_rows
            if r.get("in_cprd_bibliography") == "Yes"
        }
        found_ext_orig = {
            canonicalize_protocol_id(r["study_reference_id"])
            for r in hit_rows
            if _parse_bool(r.get("include_in_linkage"))
            and not _parse_bool(r.get("in_cprd_bibliography"))
            and canonicalize_protocol_id(r["study_reference_id"]) in expected_ext_orig
        }
        excluded_ext_nonres = {
            canonicalize_protocol_id(r["study_reference_id"])
            for r in hit_rows
            if not _parse_bool(r.get("include_in_linkage"))
            and not _parse_bool(r.get("is_results_publication"))
            and canonicalize_protocol_id(r["study_reference_id"]) in expected_ext_nonres
        }
        found_internal_via_search = {
            canonicalize_protocol_id(r["study_reference_id"])
            for r in hit_rows
            if _parse_bool(r.get("include_in_linkage"))
            and _parse_bool(r.get("in_cprd_bibliography"))
            and canonicalize_protocol_id(r["study_reference_id"]) in expected_internal
        }
        linked_in_unified: set[str] = set()
        if paths.unified_pairs_csv.exists():
            for ur in read_csv_records(paths.unified_pairs_csv):
                if _parse_bool(ur.get("include_in_primary_adherence")):
                    linked_in_unified.add(canonicalize_protocol_id(ur.get("study_reference_id") or ""))
        pilot_summary = {
            "pilot_csv": str(p_csv),
            "expected_external_original_protocols": sorted(expected_ext_orig),
            "reproduced_external_original_protocols": sorted(found_ext_orig),
            "missing_external_original_protocols": sorted(expected_ext_orig - found_ext_orig),
            "expected_excluded_non_research_protocols": sorted(expected_ext_nonres),
            "reproduced_excluded_non_research_protocols": sorted(excluded_ext_nonres),
            "expected_internal_protocols": sorted(expected_internal),
            "internal_detected_in_search": sorted(found_internal_via_search),
            "internal_linked_in_unified": sorted(expected_internal & linked_in_unified),
            "pilot_check_mode": pilot_check,
        }

    report = {
        "audit_scope": "post_r2_scaled_external_search",
        "generated_utc": utc_now_iso(),
        "summary": {
            "targets_evaluated": len(targets),
            "total_candidate_hits": len(hit_rows),
            "included_hits": sum(1 for r in hit_rows if _parse_bool(r.get("include_in_linkage"))),
            "external_results_hits": sum(
                1
                for r in hit_rows
                if _parse_bool(r.get("include_in_linkage")) and not _parse_bool(r.get("in_cprd_bibliography"))
            ),
            "recovered_internal_hits": sum(
                1
                for r in hit_rows
                if _parse_bool(r.get("include_in_linkage")) and _parse_bool(r.get("in_cprd_bibliography"))
            ),
            "excluded_hits_by_reason": dict(
                Counter(str(r.get("exclusion_reason") or "") for r in hit_rows if not _parse_bool(r.get("include_in_linkage")))
            ),
            "content_types_all_hits": dict(Counter(str(r.get("publication_content_type") or "") for r in hit_rows)),
            "id_match_context_included": dict(
                Counter(str(r.get("id_match_context") or "") for r in hit_rows if _parse_bool(r.get("include_in_linkage")))
            ),
            "evidence_depth_included": dict(
                Counter(str(r.get("evidence_depth") or "") for r in hit_rows if _parse_bool(r.get("include_in_linkage")))
            ),
            "source_apis_included": dict(
                Counter(str(r.get("source_apis") or "") for r in hit_rows if _parse_bool(r.get("include_in_linkage")))
            ),
        },
        "invariants": {
            "zero_uncorroborated_cross_format_collisions": len(uncorr_cross) == 0,
            "zero_weak_unverified_text_hits": len(weak_unverified) == 0,
            "uncorroborated_cross_format_count": len(uncorr_cross),
            "weak_unverified_text_count": len(weak_unverified),
        },
        "pilot_benchmark_check": pilot_summary,
        "stratified_sample_n": len(sampled),
        "stratified_sample": sampled,
    }
    write_json(paths.audit_json, report)
    return report
