"""Deterministic HTML parsers and protocol ID normalisation for CPRD pages."""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup, NavigableString, Tag

from cprd_adherence.config import CPRD_BASE_URL

_WHITESPACE_RE = re.compile(r"\s+")
_TOTAL_RESULTS_RE = re.compile(r"\b(\d[\d,]*)\s+results?\b", re.IGNORECASE)
_BIBCITE_ID_RE = re.compile(r"/bibcite/reference/(\d+)(?:[/?#]|$)")
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_DOI_PREFIX_RE = re.compile(r"^https?://(?:dx\.)?doi\.org/", re.IGNORECASE)

# Protocol ID patterns from SPEC.md §4.1 + R2.1 expanded ISAC/RDG/MHRA context
_EXPLICIT_PROTOCOL_RE = re.compile(
    r"\b(?:ISAC|RDG|MHRA"
    r"|Independent\s+Scientific\s+Advisory\s+Committee"
    r"(?:\s+for\s+(?:the\s+)?Medicines\s+and\s+Healthcare\s+products\s+Regulatory\s+Agency)?"
    r"|Research\s+Data\s+Governance"
    r"|Medicines\s+and\s+Healthcare\s+products\s+Regulatory\s+Agency"
    r"|CPRD(?:\s+(?:protocol|study))?"
    r"|protocol(?:\s+(?:no\.?|number|id|ref(?:erence)?))?)"
    r"[\s:#\-(\[]*(?:(?:protocol|study|reference|ref|number|no\.?|id)[\s:#\-(\[]*)*"
    r"(\d{2}[_/-]\d{3,6}[A-Za-z]{0,3}|FS[_/-]\d{4,6})\b",
    re.IGNORECASE,
)
_FEASIBILITY_PROTOCOL_RE = re.compile(r"\b(FS[_/-]\d{4,6})\b", re.IGNORECASE)
_CONTEXTUAL_BARE_PROTOCOL_RE = re.compile(
    r"\b(\d{2}[_/-]\d{3,6}[A-Za-z]{0,3})\b"
)
_CPRD_CONTEXT_RE = re.compile(
    r"\b(?:"
    r"CPRD|ISAC|RDG|MHRA"
    r"|Independent\s+Scientific\s+Advisory\s+Committee"
    r"(?:\s+for\s+(?:the\s+)?Medicines\s+and\s+Healthcare\s+products\s+Regulatory\s+Agency)?"
    r"|Research\s+Data\s+Governance"
    r"|Medicines\s+and\s+Healthcare\s+products\s+Regulatory\s+Agency"
    r")\b",
    re.IGNORECASE,
)
_EXCLUSION_MARKER_RE = re.compile(
    r"(?:REC|IRAS|/MRE|MRE|MRC|NIHR|Grant|NCT|ISRCTN|PROSPERO|CRD)",
    re.IGNORECASE,
)
_AMENDMENT_SUFFIX_RE = re.compile(r"(?:[RA]\d*|V\d+)$", re.IGNORECASE)
_CONTEXT_PROXIMITY_WINDOW = 180

_TITLE_PREFIXES = {
    "dr",
    "prof",
    "professor",
    "mr",
    "mrs",
    "ms",
    "miss",
    "sir",
    "dame",
    "rev",
    "reverend",
    "lord",
    "lady",
    "hon",
}
_CREDENTIAL_SUFFIXES = {
    "phd",
    "md",
    "mbbs",
    "mbchb",
    "frcp",
    "frcgp",
    "mph",
    "msc",
    "bsc",
    "obe",
    "cbe",
    "mbe",
    "kbe",
    "frs",
    "fmedsci",
    "jr",
    "sr",
    "ii",
    "iii",
}


def clean_text(text: str | None) -> str:
    """Collapse internal whitespace and strip surrounding whitespace."""
    if not text:
        return ""
    return _WHITESPACE_RE.sub(" ", text).strip()


_SPECIAL_ASCII_MAP = str.maketrans(
    {
        "ł": "l",
        "Ł": "L",
        "ø": "o",
        "Ø": "O",
        "ß": "ss",
        "æ": "ae",
        "Æ": "AE",
        "œ": "oe",
        "Œ": "OE",
        "ð": "d",
        "Ð": "D",
        "þ": "th",
        "Þ": "TH",
    }
)


def fold_ascii(text: str) -> str:
    """Fold Unicode characters to ASCII via special-char transliteration + NFKD."""
    mapped = text.translate(_SPECIAL_ASCII_MAP)
    norm = unicodedata.normalize("NFKD", mapped)
    return norm.encode("ascii", "ignore").decode("ascii")


def normalize_surname(name: str) -> str:
    """Extract and normalise an investigator or author surname."""
    raw = clean_text(name)
    if not raw:
        return ""
    raw = fold_ascii(raw)

    # Handle "Last, First Middle" format before stripping trailing credentials
    if "," in raw:
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        if parts:
            left_tokens = [
                re.sub(r"[^a-zA-Z\-]", "", t).lower()
                for t in parts[0].split()
            ]
            left_tokens = [
                t for t in left_tokens if t and t not in _TITLE_PREFIXES
            ]
            if left_tokens:
                if len(left_tokens) > 1 and left_tokens[-2] in {
                    "van",
                    "von",
                    "de",
                    "del",
                    "la",
                    "le",
                    "di",
                    "da",
                    "st",
                }:
                    return " ".join(left_tokens[-2:]).strip("-")
                return left_tokens[-1].strip("-")

    # Strip punctuation except hyphens and spaces for "First Middle Last" / "F. Last"
    tokens = raw.replace(".", " ").split()
    raw_cleaned_tokens: list[str] = []
    cleaned_tokens: list[str] = []
    for token in tokens:
        raw_tok = re.sub(r"[^a-zA-Z\-]", "", token).strip("-")
        if not raw_tok:
            continue
        raw_cleaned_tokens.append(raw_tok)
        cleaned_tokens.append(raw_tok.lower())

    while cleaned_tokens and cleaned_tokens[0] in _TITLE_PREFIXES:
        cleaned_tokens.pop(0)
        raw_cleaned_tokens.pop(0)
    while cleaned_tokens and cleaned_tokens[-1] in _CREDENTIAL_SUFFIXES:
        cleaned_tokens.pop()
        raw_cleaned_tokens.pop()

    if not cleaned_tokens:
        return ""

    # Handle "Smith J" / "Smith AB" (surname first with ALL-CAPS 1-2 letter initials)
    last_raw = raw_cleaned_tokens[-1]
    if (
        len(cleaned_tokens) >= 2
        and len(last_raw) <= 2
        and last_raw.isupper()
        and len(cleaned_tokens[0]) > 2
        and "-" not in last_raw
    ):
        return cleaned_tokens[0]

    return cleaned_tokens[-1]


def canonicalize_protocol_id(raw_id: str) -> str:
    """Normalise CPRD protocol ID separators ('-' and '/' -> '_') and uppercase."""
    cleaned = clean_text(raw_id).upper()
    if not cleaned:
        return ""
    return cleaned.replace("-", "_").replace("/", "_")


def canonicalize_base_protocol_id(canonical_id: str) -> str:
    """Return base protocol ID with amendment suffixes stripped and zero-padding removed."""
    norm = canonicalize_protocol_id(canonical_id)
    if not norm:
        return ""
    if "_" not in norm:
        return norm
    prefix, rest = norm.split("_", 1)
    if prefix == "FS":
        digits = re.sub(r"[^0-9]", "", rest)
        return f"FS_{int(digits)}" if digits else norm
    base_rest = _AMENDMENT_SUFFIX_RE.sub("", rest)
    digits_match = re.match(r"^(\d+)", base_rest)
    if digits_match:
        return f"{prefix}_{int(digits_match.group(1))}"
    return f"{prefix}_{base_rest}"


def protocol_id_digit_format(raw_id: str) -> tuple[str, int] | None:
    """Return `(prefix, digit_length)` for a CPRD protocol ID, or None if unparseable.

    Canonicalises `-`/`/` to `_`, uppercases, splits on `_`, and matches leading digits
    directly via `^(\\d+)` so multi-letter amendment suffixes (e.g. `15_165RA`,
    `16_003RAR`) parse cleanly without single-pass suffix stripping.
    """
    norm = canonicalize_protocol_id(raw_id)
    if not norm or "_" not in norm:
        return None
    prefix, rest = norm.split("_", 1)
    digits_match = re.match(r"^(\d+)", rest)
    if not digits_match:
        return None
    return (prefix, len(digits_match.group(1)))


def extract_protocol_ids(text: str | None) -> list[str]:
    """Extract canonical CPRD ISAC/RDG/Feasibility IDs with SPEC.md §4.1 & R2.1 context guards."""
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()

    def _add(candidate: str) -> None:
        canon = canonicalize_protocol_id(candidate)
        if canon and canon not in seen:
            seen.add(canon)
            found.append(canon)

    for match in _EXPLICIT_PROTOCOL_RE.finditer(text):
        start = match.start(1)
        near_before = text[max(0, start - 30) : start]
        if _EXCLUSION_MARKER_RE.search(near_before):
            continue
        _add(match.group(1))

    for match in _FEASIBILITY_PROTOCOL_RE.finditer(text):
        _add(match.group(1))

    for match in _CONTEXTUAL_BARE_PROTOCOL_RE.finditer(text):
        start, end = match.span(1)
        window_start = max(0, start - _CONTEXT_PROXIMITY_WINDOW)
        window_end = min(len(text), end + _CONTEXT_PROXIMITY_WINDOW)
        context_window = text[window_start:window_end]
        if not _CPRD_CONTEXT_RE.search(context_window):
            continue
        near_before = text[max(0, start - 30) : start]
        near_after = text[end : min(len(text), end + 25)]
        if _EXCLUSION_MARKER_RE.search(near_before) or _EXCLUSION_MARKER_RE.search(near_after):
            continue
        _add(match.group(1))

    return found


def is_cloudflare_challenge(html: str) -> bool:
    """Detect Cloudflare Turnstile / managed challenge interstitial pages."""
    if not html or len(html.strip()) < 50:
        return True
    lower = html.lower()
    if "<title>just a moment...</title>" in lower:
        return True
    if "<title>attention required! | cloudflare</title>" in lower:
        return True
    markers = (
        "window._cf_chl_opt",
        "/cdn-cgi/challenge-platform/",
        "cf-turnstile",
        "enable javascript and cookies to continue",
        "cf-challenge-running",
    )
    return any(marker in lower for marker in markers)


def has_expected_dom(html: str, page_kind: str) -> bool:
    """Validate expected CPRD DOM marker for the given page kind."""
    if not html or is_cloudflare_challenge(html):
        return False
    soup = BeautifulSoup(html, "lxml")
    if page_kind == "bibliography_listing":
        return soup.select_one(".bibliography-listing__row") is not None
    if page_kind == "approved_studies_listing":
        return soup.select_one(".views-row .large-teaser, .views-row") is not None
    if page_kind == "bibliography_detail":
        return soup.select_one("article.bibcite-reference") is not None
    if page_kind == "approved_studies_detail":
        return (
            soup.select_one("main dl") is not None
            and soup.select_one(
                "article.bibcite-reference, .bibliography-listing__row, "
                ".view-approved-studies, .view-bibliography, .views-row"
            )
            is None
        )
    raise ValueError(f"Unknown page_kind: {page_kind}")


def extract_declared_total(soup: BeautifulSoup) -> int | None:
    """Extract declared result count from Drupal view header."""
    for selector in (".view-header", "main", "body"):
        node = soup.select_one(selector)
        if node:
            match = _TOTAL_RESULTS_RE.search(clean_text(node.get_text(" ", strip=True)))
            if match:
                return int(match.group(1).replace(",", ""))
    return None


def extract_max_page(soup: BeautifulSoup) -> int | None:
    """Extract maximum 0-indexed page number from Drupal pager/pagination links."""
    max_page: int | None = None
    selector = (
        "nav.pagination a[href], .pagination a[href], "
        ".pager a[href], nav.pager a[href], ul.pager__items a[href]"
    )
    for link in soup.select(selector):
        href = link.get("href", "")
        parsed = urlparse(href)
        qs = parse_qs(parsed.query)
        if "page" in qs and qs["page"]:
            try:
                page_num = int(qs["page"][0])
            except ValueError:
                continue
            if max_page is None or page_num > max_page:
                max_page = page_num
    return max_page


def _clean_doi(raw_doi: str) -> str:
    val = clean_text(raw_doi)
    val = _DOI_PREFIX_RE.sub("", val)
    return val.strip()


def _extract_year(raw_year: str) -> str:
    match = _YEAR_RE.search(clean_text(raw_year))
    return match.group(1) if match else ""


def _is_initials_fragment(fragment: str) -> bool:
    """Return True if fragment looks purely like author initials (e.g. 'J.', 'A.B.')."""
    return bool(re.fullmatch(r"(?:[A-Za-z]\.?\s*){1,3}", fragment.strip()))


def _split_authors(authors_raw: str) -> list[str]:
    """Split raw author string into individual author name strings."""
    if not authors_raw:
        return []
    if ";" in authors_raw:
        return [clean_text(part) for part in authors_raw.split(";") if clean_text(part)]
    comma_parts = [clean_text(p) for p in authors_raw.split(",") if clean_text(p)]
    if len(comma_parts) <= 1:
        return comma_parts
    # Pair "Last, F." only when the second part is strictly initials and first isn't "F. Last"
    if any(
        _is_initials_fragment(comma_parts[i + 1])
        and not re.match(r"^[A-Za-z]\.\s", comma_parts[i])
        for i in range(0, len(comma_parts) - 1, 2)
    ):
        paired: list[str] = []
        i = 0
        while i < len(comma_parts):
            if (
                i + 1 < len(comma_parts)
                and _is_initials_fragment(comma_parts[i + 1])
                and not re.match(r"^[A-Za-z]\.\s", comma_parts[i])
            ):
                paired.append(f"{comma_parts[i]}, {comma_parts[i + 1]}")
                i += 2
            else:
                paired.append(comma_parts[i])
                i += 1
        return paired
    return comma_parts


def _unique_surnames(names: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for name in names:
        surname = normalize_surname(name)
        if surname and surname not in seen:
            seen.add(surname)
            out.append(surname)
    return out


def parse_bibliography_listing(
    html: str,
    base_url: str = CPRD_BASE_URL,
) -> tuple[list[dict[str, Any]], int | None, int | None]:
    """Parse one `/bibliography` listing page into summary rows, declared total, and max page."""
    soup = BeautifulSoup(html, "lxml")
    declared_total = extract_declared_total(soup)
    max_page = extract_max_page(soup)

    rows: list[dict[str, Any]] = []
    for row_el in soup.select(".bibliography-listing__row"):
        link = row_el.select_one("a[href*='/bibcite/reference/']")
        if not link:
            continue
        href = link.get("href", "").strip()
        detail_url = urljoin(base_url, href)
        id_match = _BIBCITE_ID_RE.search(detail_url)
        if not id_match:
            continue
        bibcite_id = int(id_match.group(1))
        title = clean_text(link.get_text(" ", strip=True))

        # Extract optional listing-level metadata as resilience fallback
        doi = ""
        publication_year = ""
        authors_short = ""

        # Check <dt>/<dd> or labelled elements inside listing row
        for dt in row_el.select("dt"):
            dd = dt.find_next_sibling("dd")
            if not dd:
                continue
            label = clean_text(dt.get_text(" ", strip=True)).rstrip(":").lower()
            val = clean_text(dd.get_text(" ", strip=True))
            if "doi" in label:
                doi = _clean_doi(val)
            elif "publish" in label or "year" in label:
                publication_year = _extract_year(val)
            elif "author" in label:
                authors_short = val

        if not (doi or publication_year or authors_short):
            # Fallback scan for labelled spans/divs or text lines
            for child in row_el.select("div, span, p, li"):
                txt = clean_text(child.get_text(" ", strip=True))
                lower_txt = txt.lower()
                if lower_txt.startswith("doi:") and not doi:
                    doi = _clean_doi(txt.split(":", 1)[1])
                elif (lower_txt.startswith("published:") or lower_txt.startswith("year:")) and not publication_year:
                    publication_year = _extract_year(txt.split(":", 1)[1])
                elif lower_txt.startswith("authors:") and not authors_short:
                    authors_short = clean_text(txt.split(":", 1)[1])

        rows.append(
            {
                "bibcite_id": bibcite_id,
                "detail_url": detail_url,
                "title": title,
                "publication_year": publication_year,
                "doi": doi,
                "authors_short": authors_short,
            }
        )

    return rows, declared_total, max_page


def _extract_dl_map(container: Tag) -> dict[str, list[Tag]]:
    """Collect mapping from normalised <dt> label to associated <dd> Tags.

    Supports direct <dl><dt/><dd/></dl>, wrapper divs (<div class="data-list-item">),
    and nested <dl> structures.
    """
    mapping: dict[str, list[Tag]] = {}
    for dt in container.select("dt"):
        key = clean_text(dt.get_text(" ", strip=True)).rstrip(":").lower()
        if not key:
            continue
        dds: list[Tag] = []
        for sib in dt.next_siblings:
            if not isinstance(sib, Tag):
                continue
            sib_name = sib.name.lower()
            if sib_name == "dt" or sib.select_one("dt") is not None:
                break
            if sib_name == "dd":
                dds.append(sib)
            else:
                nested_dds = sib.select("dd")
                if nested_dds:
                    dds.extend(nested_dds)
        if not dds and dt.parent is not None and dt.parent.name.lower() != "dl":
            for sib in dt.parent.next_siblings:
                if not isinstance(sib, Tag):
                    continue
                if sib.name.lower() == "dt" or sib.select_one("dt") is not None:
                    break
                if sib.name.lower() == "dd":
                    dds.append(sib)
                else:
                    nested_dds = sib.select("dd")
                    if nested_dds:
                        dds.extend(nested_dds)
        if dds:
            mapping.setdefault(key, []).extend(dds)
    return mapping


def _collect_lines_with_br(node: Tag | NavigableString) -> list[str]:
    """Split a Tag into clean text lines using <br> and block elements as boundaries."""
    lines: list[str] = []
    buf: list[str] = []

    def _flush() -> None:
        line = clean_text(" ".join(buf))
        buf.clear()
        if line:
            lines.append(line)

    def _walk(cur: Any) -> None:
        if isinstance(cur, NavigableString):
            txt = clean_text(str(cur))
            if txt:
                buf.append(txt)
            return
        if not isinstance(cur, Tag):
            return
        tag = cur.name.lower()
        if tag == "br":
            _flush()
            return
        is_block = tag in {"p", "li", "div", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}
        if is_block:
            _flush()
        for child in cur.children:
            _walk(child)
        if is_block:
            _flush()

    _walk(node)
    _flush()
    return lines


def _dd_items_text(dds: list[Tag]) -> list[str]:
    """Extract distinct items from one or more <dd> tags, splitting <br/> and list items."""
    items: list[str] = []
    for dd in dds:
        list_items = dd.select("li")
        if list_items:
            for li in list_items:
                items.extend(_collect_lines_with_br(li))
            continue
        links = dd.select(":scope > a")
        if len(links) > 1:
            for a in links:
                val = clean_text(a.get_text(" ", strip=True))
                if val:
                    items.append(val)
            continue
        items.extend(_collect_lines_with_br(dd))
    return items


def parse_bibliography_detail(
    html: str,
    detail_url: str,
    fallback: dict[str, Any] | None = None,
    extracted_utc: str = "",
) -> dict[str, Any]:
    """Parse a `/bibcite/reference/{id}` detail page into `cprd_bibliography.csv` schema."""
    fallback = fallback or {}
    soup = BeautifulSoup(html, "lxml")
    article = soup.select_one("article.bibcite-reference") or soup

    id_match = _BIBCITE_ID_RE.search(detail_url)
    bibcite_id = int(id_match.group(1)) if id_match else int(fallback["bibcite_id"])

    h1 = article.select_one("h1") or soup.select_one("main h1") or soup.select_one("h1")
    title = clean_text(h1.get_text(" ", strip=True)) if h1 else clean_text(fallback.get("title"))

    dl_map = _extract_dl_map(article)

    def _first_val(*keys: str) -> str:
        for k in keys:
            if k in dl_map and dl_map[k]:
                items = _dd_items_text(dl_map[k])
                if items:
                    return items[0]
        return ""

    def _joined_val(*keys: str, sep: str = "; ") -> str:
        for k in keys:
            if k in dl_map and dl_map[k]:
                items = _dd_items_text(dl_map[k])
                if items:
                    return sep.join(items)
        return ""

    publication_year = _extract_year(_first_val("year of publication", "year", "published"))
    if not publication_year:
        publication_year = _extract_year(str(fallback.get("publication_year", "")))

    journal = _first_val("journal", "secondary title")
    issn_isbn = _first_val("isbn number", "issn number", "issn", "isbn", "issn/isbn")
    pmid = _first_val("accession number", "pmid")

    doi_raw = ""
    for doi_key in ("doi",):
        if doi_key in dl_map and dl_map[doi_key]:
            dd = dl_map[doi_key][0]
            link = dd.select_one("a[href]")
            doi_raw = link.get("href", "") if link else dd.get_text(" ", strip=True)
            break
    doi = _clean_doi(doi_raw) or _clean_doi(str(fallback.get("doi", "")))

    authors_raw = _joined_val("authors", "author", sep="; ")
    if not authors_raw:
        authors_raw = clean_text(str(fallback.get("authors_short", "")))

    topics_raw = _joined_val("topics", "keywords", "topic", sep="; ")

    author_list = _split_authors(authors_raw)
    surnames = _unique_surnames(author_list)
    protocol_ids = extract_protocol_ids(f"{title}\n{topics_raw}")

    return {
        "bibcite_id": bibcite_id,
        "detail_url": detail_url,
        "title": title,
        "publication_year": publication_year,
        "journal": journal,
        "issn_isbn": issn_isbn,
        "pmid": pmid,
        "doi": doi,
        "authors_raw": authors_raw,
        "author_surnames_json": json.dumps(surnames, ensure_ascii=False),
        "topics_raw": topics_raw,
        "protocol_ids_cprd_native_json": json.dumps(protocol_ids, ensure_ascii=False),
        "detail_fetch_status": "ok",
        "extracted_utc": extracted_utc,
    }


def _parse_iso_date(raw_date: str) -> tuple[str, str]:
    """Parse DD-MM-YYYY / YYYY-MM-DD date text to (YYYY-MM-DD, YYYY)."""
    cleaned = clean_text(raw_date)
    if not cleaned:
        return "", ""
    # Handle ISO timestamp prefix like 2026-09-14T12:00:00Z
    iso_prefix = re.match(r"^(\d{4})-(\d{2})-(\d{2})", cleaned)
    if iso_prefix:
        return f"{iso_prefix.group(1)}-{iso_prefix.group(2)}-{iso_prefix.group(3)}", iso_prefix.group(1)

    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%d %B %Y", "%d %b %Y", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(cleaned, fmt)
            return dt.strftime("%Y-%m-%d"), str(dt.year)
        except ValueError:
            continue
    year_match = _YEAR_RE.search(cleaned)
    return "", (year_match.group(1) if year_match else "")


def parse_approved_studies_listing(
    html: str,
    base_url: str = CPRD_BASE_URL,
) -> tuple[list[dict[str, Any]], int | None, int | None]:
    """Parse one `/approved-studies` listing page into summary rows, declared total, and max page."""
    soup = BeautifulSoup(html, "lxml")
    declared_total = extract_declared_total(soup)
    max_page = extract_max_page(soup)

    rows: list[dict[str, Any]] = []
    for row_el in soup.select(".views-row"):
        link = row_el.select_one("a[href*='/approved-studies/']")
        if not link:
            continue
        href = link.get("href", "").strip()
        detail_url = urljoin(base_url, href)
        path = urlparse(detail_url).path.rstrip("/")
        study_slug = path.split("/")[-1] if "/" in path else ""
        if not study_slug or study_slug == "approved-studies":
            continue
        title = clean_text(link.get_text(" ", strip=True))

        time_el = row_el.select_one("time[datetime]") or row_el.select_one("time")
        approval_date_iso = ""
        if time_el:
            dt_attr = time_el.get("datetime", "") or time_el.get_text(" ", strip=True)
            approval_date_iso, _ = _parse_iso_date(dt_attr)

        rows.append(
            {
                "study_slug": study_slug,
                "detail_url": detail_url,
                "title": title,
                "approval_date_iso": approval_date_iso,
            }
        )

    return rows, declared_total, max_page


def _parse_collaborators(
    collaborator_entries: list[str],
) -> tuple[str, str, list[str], list[str]]:
    """Extract CI, corresponding applicant, unique surnames, and unique institutions."""
    ci_names: list[str] = []
    ca_names: list[str] = []
    all_names: list[str] = []
    institutions: list[str] = []
    seen_inst: set[str] = set()

    for entry in collaborator_entries:
        cleaned = clean_text(entry)
        if not cleaned:
            continue
        parts = [clean_text(p) for p in cleaned.split(" - ")]
        name = parts[0] if parts else ""
        role = parts[1].lower() if len(parts) >= 2 else ""
        institution = " - ".join(parts[3:]) if len(parts) >= 4 else ""

        if name:
            all_names.append(name)
            if "chief investigator" in role or role == "ci":
                if name not in ci_names:
                    ci_names.append(name)
            if "corresponding applicant" in role:
                if name not in ca_names:
                    ca_names.append(name)
        if institution and institution not in seen_inst:
            seen_inst.add(institution)
            institutions.append(institution)

    return (
        "; ".join(ci_names),
        "; ".join(ca_names),
        _unique_surnames(all_names),
        institutions,
    )


def _extract_rich_dd_text(dds: list[Tag]) -> str:
    """Extract readable summary text preserving <br/> line breaks and paragraph separation."""
    blocks: list[str] = []
    for dd in dds:
        paras = dd.select("p, li")
        if paras:
            for p in paras:
                lines = _collect_lines_with_br(p)
                if lines:
                    blocks.append("\n".join(lines))
        else:
            lines = _collect_lines_with_br(dd)
            if lines:
                blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def parse_approved_studies_detail(
    html: str,
    detail_url: str,
    fallback: dict[str, Any] | None = None,
    extracted_utc: str = "",
) -> dict[str, Any]:
    """Parse an `/approved-studies/{slug}` detail page into `cprd_approved_studies.csv` schema."""
    fallback = fallback or {}
    soup = BeautifulSoup(html, "lxml")
    main = soup.select_one("main") or soup

    path = urlparse(detail_url).path.rstrip("/")
    study_slug = path.split("/")[-1] if "/" in path else str(fallback.get("study_slug", ""))

    h1 = main.select_one("h1") or soup.select_one("h1")
    title = clean_text(h1.get_text(" ", strip=True)) if h1 else clean_text(fallback.get("title"))

    dl_map = _extract_dl_map(main)

    def _find_dds(*prefixes: str) -> list[Tag]:
        for key, dds in dl_map.items():
            if any(key == p or key.startswith(p) for p in prefixes):
                return dds
        return []

    study_type_items = _dd_items_text(_find_dds("study type"))
    study_type = study_type_items[0] if study_type_items else ""

    date_items = _dd_items_text(_find_dds("date of approval", "approval date"))
    approval_date_iso, approval_year = _parse_iso_date(date_items[0] if date_items else "")
    if not approval_date_iso and fallback.get("approval_date_iso"):
        approval_date_iso, approval_year = _parse_iso_date(str(fallback["approval_date_iso"]))

    ref_items = _dd_items_text(_find_dds("study reference id", "reference id"))
    study_reference_id = canonicalize_protocol_id(ref_items[0] if ref_items else "")
    canonical_base_id = canonicalize_base_protocol_id(study_reference_id)

    lay_summary = _extract_rich_dd_text(_find_dds("lay summary"))
    technical_summary = _extract_rich_dd_text(_find_dds("technical summary"))
    health_outcomes = _extract_rich_dd_text(_find_dds("health outcomes"))

    collab_entries = _dd_items_text(_find_dds("collaborators"))
    collaborators_raw = "\n".join(collab_entries)
    chief_investigator, corresponding_applicant, inv_surnames, institutions = _parse_collaborators(
        collab_entries
    )

    linkage_items = _dd_items_text(_find_dds("linkages", "linked data"))
    # Normalise into semicolon-separated list while splitting any embedded semicolon items cleanly
    flat_linkages: list[str] = []
    for item in linkage_items:
        for sub in item.split(";"):
            sub_clean = clean_text(sub)
            if sub_clean and sub_clean not in flat_linkages:
                flat_linkages.append(sub_clean)
    linkages = "; ".join(flat_linkages)

    return {
        "study_slug": study_slug,
        "detail_url": detail_url,
        "study_reference_id": study_reference_id,
        "canonical_base_id": canonical_base_id,
        "study_type": study_type,
        "approval_date_iso": approval_date_iso,
        "approval_year": approval_year,
        "title": title,
        "lay_summary": lay_summary,
        "technical_summary": technical_summary,
        "health_outcomes": health_outcomes,
        "collaborators_raw": collaborators_raw,
        "chief_investigator": chief_investigator,
        "corresponding_applicant": corresponding_applicant,
        "investigator_surnames_json": json.dumps(inv_surnames, ensure_ascii=False),
        "institutions_json": json.dumps(institutions, ensure_ascii=False),
        "linkages": linkages,
        "detail_fetch_status": "ok",
        "extracted_utc": extracted_utc,
    }
