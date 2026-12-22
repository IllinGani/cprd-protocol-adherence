"""Five-tier deterministic and fuzzy linkage cascade between CPRD Approved Studies and Bibliography."""

from __future__ import annotations

import json
import math
import os
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
from rapidfuzz import fuzz
from scipy import sparse

from cprd_adherence import config as _cfg
from cprd_adherence.parsers import (
    canonicalize_base_protocol_id,
    canonicalize_protocol_id,
    clean_text,
    extract_protocol_ids,
    fold_ascii,
    normalize_surname,
    protocol_id_digit_format,
)

LINKAGE_PAIR_COLUMNS: list[str] = [
    "pair_id",
    "study_reference_id",
    "study_slug",
    "bibcite_id",
    "match_tier",
    "match_confidence",
    "composite_score",
    "title_token_set",
    "title_wratio",
    "author_surname_overlap",
    "matched_surnames_json",
    "institution_overlap",
    "pub_year",
    "approval_year",
    "lag_years",
    "tie_flag",
    "match_rationale",
]

PROTOCOL_SUMMARY_COLUMNS: list[str] = [
    "study_slug",
    "study_reference_id",
    "study_type",
    "approval_year",
    "is_linked",
    "n_linked_publications",
    "best_match_tier",
    "linked_bibcite_ids_json",
    "min_lag_years",
    "temporal_stratum",
]

BIBLIOGRAPHY_SUMMARY_COLUMNS: list[str] = [
    "bibcite_id",
    "publication_year",
    "is_linked",
    "n_linked_protocols",
    "best_match_tier",
    "linked_study_ref_ids_json",
    "temporal_stratum",
]

TIER1B_AUDIT_COLUMNS: list[str] = [
    "pair_id",
    "extracted_cid",
    "study_reference_id",
    "extracted_digit_len",
    "protocol_digit_len",
    "same_format_flag",
    "author_surname_overlap",
    "title_token_set",
    "previous_n_discrepant",
    "disposition",
    "audit_notes",
]

TIER_PRIORITY: dict[str, int] = {
    "Tier 1A": 1,
    "Tier 1B": 2,
    "Tier 2A": 3,
    "Tier 2B": 4,
    "Tier 3": 5,
}

# Exact stop-words specified in SPEC.md §4.2 for institution_overlap
INSTITUTION_STOPWORDS: frozenset[str] = frozenset(
    {
        "university",
        "of",
        "the",
        "and",
        "for",
        "institute",
        "department",
        "school",
        "faculty",
        "college",
        "centre",
        "center",
        "nhs",
        "trust",
        "foundation",
        "hospital",
        "research",
        "unit",
        "uk",
        "london",
        "medical",
        "health",
        "sciences",
    }
)

# Generic academic/discipline words that should not by themselves trigger a 1.0 override
_GENERIC_INSTITUTION_MODIFIERS: frozenset[str] = frozenset(
    {
        "public",
        "epidemiology",
        "primary",
        "care",
        "clinical",
        "medicine",
        "population",
        "data",
        "science",
        "statistics",
        "biostatistics",
        "applied",
        "social",
        "preventive",
        "global",
        "national",
        "royal",
        "general",
        "practice",
        "services",
        "division",
        "group",
        "team",
        "study",
        "studies",
        "england",
        "scotland",
        "wales",
        "northern",
        "ireland",
        "in",
        "at",
        "on",
        "to",
        "by",
        "with",
        "de",
        "la",
        "del",
        "et",
        "al",
    }
)

_OUTCOME_STOPWORDS: frozenset[str] = frozenset(
    {
        "with",
        "from",
        "that",
        "this",
        "were",
        "been",
        "have",
        "will",
        "would",
        "could",
        "should",
        "their",
        "they",
        "them",
        "than",
        "then",
        "into",
        "over",
        "more",
        "most",
        "some",
        "such",
        "only",
        "other",
        "both",
        "each",
        "which",
        "where",
        "when",
        "what",
        "there",
        "these",
        "those",
        "about",
        "within",
        "without",
        "through",
        "under",
        "above",
        "below",
        "between",
        "among",
        "during",
        "after",
        "before",
        "including",
        "study",
        "studies",
        "patient",
        "patients",
        "people",
        "adults",
        "population",
        "data",
        "using",
        "used",
        "cprd",
        "clinical",
        "practice",
        "research",
        "datalink",
        "primary",
        "care",
        "health",
        "electronic",
        "records",
        "record",
        "database",
        "linked",
        "linkage",
        "risk",
        "rate",
        "rates",
        "analysis",
        "analyses",
        "cohort",
        "associated",
        "association",
        "outcome",
        "outcomes",
        "measured",
        "measure",
        "measures",
        "year",
        "years",
        "month",
        "months",
        "follow",
        "time",
        "total",
        "also",
        "model",
        "models",
        "regression",
        "number",
        "united",
        "kingdom",
        "england",
        "background",
        "methods",
        "results",
        "conclusions",
        "conclusion",
        "objective",
        "objectives",
        "aims",
        "design",
        "setting",
        "participants",
    }
)

_TITLE_BLOCK_STOPWORDS: frozenset[str] = frozenset(
    {
        "study",
        "cohort",
        "cprd",
        "uk",
        "clinical",
        "practice",
        "research",
        "datalink",
        "using",
        "based",
        "population",
        "patients",
        "primary",
        "care",
        "electronic",
        "health",
        "records",
        "retrospective",
        "observational",
        "analysis",
        "risk",
        "association",
        "among",
        "england",
        "united",
        "kingdom",
        "with",
        "from",
        "and",
        "the",
        "for",
    }
)

_BACKGROUND_CITATION_RE = re.compile(
    r"(?:"
    r"\b(?:previous|prior|earlier|preceding)\s+(?:study|studies|work|analysis|analyses|cohort|report|publication|paper)s?\b"
    r"|\bas\s+previously\s+(?:described|reported|published|shown|noted)\b"
    r"|\badapted\s+from\b"
    r"|\bbased\s+on\s+(?:an?\s+)?(?:earlier|previous|prior)\b"
    r"|\bsimilar\s+to\s+(?:our|a|an)\s+(?:earlier|previous|prior)\b"
    r")",
    re.IGNORECASE,
)

_APPROVAL_CONTEXT_RE = re.compile(
    r"\b(?:"
    r"this\s+(?:study|protocol|project|research)"
    r"|(?:the\s+)?present\s+(?:study|protocol|work)"
    r"|(?:the\s+)?current\s+(?:study|protocol|work)"
    r"|our\s+(?:study|protocol)"
    r"|was\s+approved"
    r")\b",
    re.IGNORECASE,
)

_SENTENCE_BOUNDARY_RE = re.compile(
    r"(?<!\bno)(?<!\bref)(?<!\bfig)(?<!\bet al)[.!?](?:\s+|$)|\n+",
    re.IGNORECASE,
)

_TOKEN_WORD_RE = re.compile(r"[a-z0-9]+")


def parse_int_year(value: Any) -> int | None:
    """Parse an integer calendar year cleanly from CSV/JSON values."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, np.integer)):
        yr = int(value)
        return yr if 1900 <= yr <= 2100 else None
    if isinstance(value, (float, np.floating)):
        if math.isnan(float(value)):
            return None
        yr = int(round(float(value)))
        return yr if 1900 <= yr <= 2100 else None
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "null", "na"}:
        return None
    match = re.search(r"\b(19\d{2}|20\d{2})\b", text)
    if match:
        return int(match.group(1))
    return None


def parse_json_list(raw: Any) -> list[str]:
    """Parse a JSON list string or Python iterable into a clean list of strings."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        return [clean_text(str(x)) for x in raw if clean_text(str(x))]
    text = str(raw).strip()
    if not text or text.lower() in {"nan", "none", "null"}:
        return []
    if text.startswith("["):
        try:
            loaded = json.loads(text)
            if isinstance(loaded, list):
                return [clean_text(str(x)) for x in loaded if clean_text(str(x))]
        except json.JSONDecodeError:
            pass
    if ";" in text:
        return [clean_text(part) for part in text.split(";") if clean_text(part)]
    return [clean_text(text)] if clean_text(text) else []


def _split_author_string(raw: str) -> list[str]:
    if not raw:
        return []
    if ";" in raw:
        return [clean_text(p) for p in raw.split(";") if clean_text(p)]
    parts = [clean_text(p) for p in raw.split(",") if clean_text(p)]
    if len(parts) <= 1:
        return parts
    short_count = sum(1 for p in parts[1::2] if len(p.replace(".", "").strip()) <= 4)
    if short_count >= max(1, len(parts) // 3):
        paired: list[str] = []
        i = 0
        while i < len(parts):
            if i + 1 < len(parts) and len(parts[i + 1].replace(".", "").strip()) <= 4:
                paired.append(f"{parts[i]}, {parts[i + 1]}")
                i += 2
            else:
                paired.append(parts[i])
                i += 1
        return paired
    return parts


def extract_approved_surnames(record: dict[str, Any]) -> list[str]:
    """Extract deduplicated normalised investigator surnames for an approved study."""
    candidates: list[str] = []
    candidates.extend(parse_json_list(record.get("investigator_surnames_json")))
    for field in ("chief_investigator", "corresponding_applicant"):
        raw = clean_text(str(record.get(field, "") or ""))
        if raw:
            for item in raw.split(";"):
                if clean_text(item):
                    candidates.append(clean_text(item))
    if not candidates:
        collab = str(record.get("collaborators_raw", "") or "")
        for line in collab.splitlines():
            line_clean = clean_text(line)
            if line_clean:
                name_part = line_clean.split(" - ")[0].strip()
                if name_part:
                    candidates.append(name_part)

    seen: set[str] = set()
    out: list[str] = []
    for cand in candidates:
        norm = normalize_surname(cand)
        if norm and norm not in {"al", "et"} and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def extract_bibliography_surnames(record: dict[str, Any]) -> list[str]:
    """Extract deduplicated normalised author surnames for a bibliography record."""
    candidates: list[str] = []
    candidates.extend(parse_json_list(record.get("author_surnames_json")))
    for field in ("enriched_authors_full", "authors_raw"):
        raw = record.get(field)
        if isinstance(raw, (list, tuple)):
            candidates.extend(str(x) for x in raw)
        elif raw:
            raw_str = str(raw).strip()
            if raw_str.startswith("["):
                candidates.extend(parse_json_list(raw_str))
            else:
                candidates.extend(_split_author_string(raw_str))

    seen: set[str] = set()
    out: list[str] = []
    for cand in candidates:
        low = clean_text(cand).lower().strip(".")
        if not low or low in {"et al", "et al.", "collaborators", "group"}:
            continue
        norm = normalize_surname(cand)
        if norm and norm not in {"al", "et"} and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def _surname_match_tokens(surname: str) -> set[str]:
    """Return full normalised surname plus hyphen-split components (>=2 chars)."""
    if not surname:
        return set()
    tokens = {surname}
    if "-" in surname:
        for part in surname.split("-"):
            part_clean = part.strip()
            if len(part_clean) >= 2:
                tokens.add(part_clean)
    return tokens


def match_author_surnames(
    protocol_surnames: Sequence[str],
    bib_surnames: Sequence[str],
) -> list[str]:
    """Match protocol investigator surnames against bibliography author surnames.

    Supports full hyphenated surname matching as well as hyphen-component matching,
    counting each matched protocol investigator surname at most once.
    """
    if not protocol_surnames or not bib_surnames:
        return []
    bib_expanded: set[str] = set()
    for bs in bib_surnames:
        bib_expanded.update(_surname_match_tokens(bs))

    matched: list[str] = []
    seen: set[str] = set()
    for ps in protocol_surnames:
        if ps in seen:
            continue
        p_tokens = _surname_match_tokens(ps)
        if p_tokens & bib_expanded:
            seen.add(ps)
            matched.append(ps)
    return matched


def _tokenise_institution_list(raw_institutions: Any) -> set[str]:
    """Tokenise institution strings into non-stopword lowercase tokens."""
    items = parse_json_list(raw_institutions)
    if not items:
        return set()
    tokens: set[str] = set()
    for item in items:
        folded = fold_ascii(item).lower()
        if "university college london" in folded:
            tokens.add("ucl")
        if "london school of hygiene" in folded:
            tokens.add("lshtm")
        if "king s college london" in folded or "kings college london" in folded:
            tokens.add("kcl")
        if "queen mary university of london" in folded:
            tokens.add("qmul")
        for tok in _TOKEN_WORD_RE.findall(folded):
            if len(tok) < 2 or tok in INSTITUTION_STOPWORDS:
                continue
            tokens.add(tok)
    return tokens


def institution_overlap(
    protocol_institutions: Any,
    publication_affiliations: Any,
) -> float:
    """Compute institutional overlap per SPEC.md §4.2.

    Removes generic stop-words and returns 1.0 if at least one distinctive
    institutional token matches, Jaccard overlap if only generic academic
    tokens overlap, and 0.0 if either source lacks institution metadata.
    """
    tokens_a = _tokenise_institution_list(protocol_institutions)
    tokens_b = _tokenise_institution_list(publication_affiliations)
    if not tokens_a or not tokens_b:
        return 0.0
    shared = tokens_a & tokens_b
    if not shared:
        return 0.0
    distinctive_shared = shared - _GENERIC_INSTITUTION_MODIFIERS
    if distinctive_shared:
        return 1.0
    union = tokens_a | tokens_b
    return round(len(shared) / len(union), 4) if union else 0.0


def _tokenise_outcome_text(text: str | None) -> set[str]:
    if not text:
        return set()
    folded = fold_ascii(text).lower()
    out: set[str] = set()
    for tok in _TOKEN_WORD_RE.findall(folded):
        if len(tok) >= 4 and tok not in _OUTCOME_STOPWORDS and not tok.isdigit():
            out.add(tok)
    return out


def outcome_keyword_overlap(
    protocol_outcomes_or_summary: str | None,
    publication_text: str | None,
) -> int:
    """Count distinct non-stopword clinical/epidemiological tokens (len >= 4) shared."""
    proto_tokens = _tokenise_outcome_text(protocol_outcomes_or_summary)
    pub_tokens = _tokenise_outcome_text(publication_text)
    if not proto_tokens or not pub_tokens:
        return 0
    return len(proto_tokens & pub_tokens)


def temporal_plausibility(
    pub_year: int | None,
    approval_year: int | None,
) -> float:
    """Score temporal plausibility per SPEC.md §4.2.

    - 1.0 if 0 <= (pub_year - approval_year) <= 7
    - 0.5 if (pub_year - approval_year) == -1 or > 7, or if pub_year (or approval_year) is missing
    - 0.0 if (pub_year - approval_year) < -1 (hard temporal exclusion)
    """
    if pub_year is None or approval_year is None:
        return 0.5
    lag = pub_year - approval_year
    if lag < -1:
        return 0.0
    if 0 <= lag <= 7:
        return 1.0
    return 0.5


def is_temporally_compatible(
    pub_year: int | None,
    approval_year: int | None,
) -> bool:
    """Return True unless pub_year and approval_year are both known and pub_year < approval_year - 1."""
    if pub_year is None or approval_year is None:
        return True
    return pub_year >= (approval_year - 1)


def normalize_title_for_matching(title: str | None) -> str:
    """Normalise title text for RapidFuzz comparison."""
    if not title:
        return ""
    folded = fold_ascii(title).lower()
    words = _TOKEN_WORD_RE.findall(folded)
    return " ".join(words)


def compute_composite_score(
    title_token_set: float,
    matched_surnames_count: int,
    protocol_team_size: int,
    inst_overlap: float,
    temp_plausibility: float,
) -> float:
    """Compute SPEC.md §4.2 composite linkage score."""
    title_term = 0.55 * (float(title_token_set) / 100.0)
    denom = min(3, max(0, int(protocol_team_size)))
    surname_ratio = min(1.0, float(matched_surnames_count) / denom) if denom > 0 else 0.0
    surname_term = 0.25 * surname_ratio
    inst_term = 0.10 * float(inst_overlap)
    temp_term = 0.10 * float(temp_plausibility)
    return round(title_term + surname_term + inst_term + temp_term, 6)


def _sentence_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    """Return `(sent_start, sent_end)` containing `[start, end]`."""
    sent_start = 0
    for m in _SENTENCE_BOUNDARY_RE.finditer(text, 0, start):
        sent_start = m.end()
    sent_end = len(text)
    m_after = _SENTENCE_BOUNDARY_RE.search(text, end)
    if m_after:
        sent_end = m_after.start()
    return sent_start, sent_end


def _is_background_only_occurrence(text: str, canonical_id: str) -> tuple[bool, bool]:
    """Inspect occurrences of `canonical_id` in `text`.

    Returns `(found_in_text, has_non_background_occurrence)`.
    """
    if not text or not canonical_id:
        return False, False
    # Build flexible regex matching '-', '/', '_' separators
    escaped = re.escape(canonical_id).replace("_", r"[_/\-]")
    pattern = re.compile(rf"\b{escaped}\b", re.IGNORECASE)
    matches = list(pattern.finditer(text))
    if not matches:
        return False, False
    for match in matches:
        start, end = match.span()
        sent_start, sent_end = _sentence_bounds(text, start, end)
        before = text[max(sent_start, start - 160) : start]
        window = text[sent_start:sent_end]
        is_bg = bool(_BACKGROUND_CITATION_RE.search(before))
        has_approval = bool(_APPROVAL_CONTEXT_RE.search(window))
        if not is_bg or has_approval:
            return True, True
    return True, False


def extract_non_background_protocol_ids(
    bib_record: dict[str, Any],
    sections_record: dict[str, Any] | None = None,
) -> list[str]:
    """Gather canonical protocol IDs for a bibliography record, excluding background-only citations."""
    title = str(bib_record.get("title", "") or "")
    topics = str(bib_record.get("topics_raw", "") or "")
    abstract = str(bib_record.get("enriched_abstract", "") or "")
    methods = str(
        (sections_record or {}).get("methods_text_full")
        or bib_record.get("enriched_methods_text")
        or ""
    )
    ethics = str(
        (sections_record or {}).get("ethics_text_full")
        or bib_record.get("enriched_ethics_text")
        or ""
    )

    candidate_ids: list[str] = []
    seen_raw: set[str] = set()

    def _add_ids(ids: Iterable[str]) -> None:
        for cid in ids:
            canon = canonicalize_protocol_id(cid)
            if canon and canon not in seen_raw:
                seen_raw.add(canon)
                candidate_ids.append(canon)

    _add_ids(parse_json_list(bib_record.get("protocol_ids_cprd_native_json")))
    _add_ids(parse_json_list(bib_record.get("enriched_protocol_ids_json")))
    _add_ids(parse_json_list(bib_record.get("all_extracted_protocol_ids_json")))
    _add_ids(extract_protocol_ids(title))
    _add_ids(extract_protocol_ids(topics))
    _add_ids(extract_protocol_ids(abstract))
    _add_ids(extract_protocol_ids(methods))
    _add_ids(extract_protocol_ids(ethics))

    accepted: list[str] = []
    for cid in candidate_ids:
        # Title, topics, and ethics sections are inherently primary-study metadata unless explicitly background
        in_title_topics_ethics = False
        has_valid_tte = False
        for seg in (title, topics, ethics):
            found, non_bg = _is_background_only_occurrence(seg, cid)
            if found:
                in_title_topics_ethics = True
                if non_bg:
                    has_valid_tte = True
        if in_title_topics_ethics:
            if has_valid_tte:
                accepted.append(cid)
            continue

        in_abs_methods = False
        has_valid_am = False
        for seg in (abstract, methods):
            found, non_bg = _is_background_only_occurrence(seg, cid)
            if found:
                in_abs_methods = True
                if non_bg:
                    has_valid_am = True
        if in_abs_methods:
            if has_valid_am:
                accepted.append(cid)
            continue

        # Fallback: ID came from pre-extracted JSON columns when text was truncated/absent
        accepted.append(cid)

    return accepted


class TfidfTitleIndex:
    """Lightweight deterministic TF-IDF cosine similarity index over titles."""

    def __init__(self, target_titles: Sequence[str]) -> None:
        self.n_targets = len(target_titles)
        self.vocab: dict[str, int] = {}
        self.idf: np.ndarray = np.empty(0, dtype=np.float64)
        self.target_matrix: sparse.csr_matrix = sparse.csr_matrix((0, 0), dtype=np.float64)

        if self.n_targets == 0:
            return

        tokenized_docs: list[list[str]] = []
        df: dict[str, int] = defaultdict(int)
        for title in target_titles:
            tokens = self._tokenise(title)
            tokenized_docs.append(tokens)
            for tok in set(tokens):
                df[tok] += 1

        if not df:
            return

        sorted_vocab = sorted(df.keys())
        self.vocab = {tok: idx for idx, tok in enumerate(sorted_vocab)}
        n_vocab = len(self.vocab)
        self.idf = np.array(
            [math.log((1.0 + self.n_targets) / (1.0 + df[tok])) + 1.0 for tok in sorted_vocab],
            dtype=np.float64,
        )
        self.target_matrix = self._encode_docs(tokenized_docs, n_vocab)

    @staticmethod
    def _tokenise(text: str) -> list[str]:
        folded = fold_ascii(text or "").lower()
        return [tok for tok in _TOKEN_WORD_RE.findall(folded) if len(tok) >= 2]

    def _encode_docs(
        self,
        tokenized_docs: Sequence[Sequence[str]],
        n_vocab: int,
    ) -> sparse.csr_matrix:
        rows: list[int] = []
        cols: list[int] = []
        vals: list[float] = []
        for row_idx, tokens in enumerate(tokenized_docs):
            counts: dict[int, int] = defaultdict(int)
            for tok in tokens:
                col_idx = self.vocab.get(tok)
                if col_idx is not None:
                    counts[col_idx] += 1
            if not counts:
                continue
            row_vals: list[tuple[int, float]] = []
            sq_sum = 0.0
            for col_idx, tf in counts.items():
                w = (1.0 + math.log(tf)) * self.idf[col_idx]
                row_vals.append((col_idx, w))
                sq_sum += w * w
            norm = math.sqrt(sq_sum)
            if norm > 0.0:
                for col_idx, w in row_vals:
                    rows.append(row_idx)
                    cols.append(col_idx)
                    vals.append(w / norm)
        return sparse.csr_matrix(
            (vals, (rows, cols)),
            shape=(len(tokenized_docs), n_vocab),
            dtype=np.float64,
        )

    def query_batch(self, query_titles: Sequence[str], batch_size: int = 500) -> np.ndarray:
        """Compute cosine similarity matrix of shape (len(query_titles), n_targets)."""
        if not query_titles or self.n_targets == 0 or not self.vocab:
            return np.zeros((len(query_titles), self.n_targets), dtype=np.float64)
        tokenized_queries = [self._tokenise(t) for t in query_titles]
        q_mat = self._encode_docs(tokenized_queries, len(self.vocab))
        out = np.zeros((len(query_titles), self.n_targets), dtype=np.float64)
        for start in range(0, len(query_titles), batch_size):
            end = min(len(query_titles), start + batch_size)
            block = (q_mat[start:end] @ self.target_matrix.T).toarray()
            out[start:end] = block
        return out

    def top_k_indices(self, query_titles: Sequence[str], k: int = 5) -> list[list[int]]:
        """Return top-k target indices per query title."""
        if self.n_targets == 0 or not query_titles or not self.vocab:
            return [[] for _ in query_titles]
        k_eff = min(k, self.n_targets)
        tokenized_queries = [self._tokenise(t) for t in query_titles]
        q_mat = self._encode_docs(tokenized_queries, len(self.vocab))
        results: list[list[int]] = []
        batch_size = 500
        for start in range(0, len(query_titles), batch_size):
            end = min(len(query_titles), start + batch_size)
            block = (q_mat[start:end] @ self.target_matrix.T).toarray()
            for row in block:
                if k_eff >= self.n_targets:
                    order = np.argsort(-row)
                else:
                    top_part = np.argpartition(-row, k_eff - 1)[:k_eff]
                    order = top_part[np.argsort(-row[top_part])]
                results.append([int(idx) for idx in order if row[idx] > 0.0])
        return results


@dataclass
class _PreparedProtocol:
    idx: int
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


@dataclass
class _PreparedBib:
    idx: int
    bibcite_id: str
    publication_year: int | None
    title: str
    norm_title: str
    surnames: list[str]
    affiliations_raw: Any
    pub_text: str
    extracted_protocol_ids: list[str]


def _prepare_protocols(approved_studies: Sequence[dict[str, Any]]) -> list[_PreparedProtocol]:
    prepared: list[_PreparedProtocol] = []
    for idx, rec in enumerate(approved_studies):
        slug = clean_text(str(rec.get("study_slug", "") or ""))
        ref_id = canonicalize_protocol_id(str(rec.get("study_reference_id", "") or ""))
        base_id = canonicalize_base_protocol_id(
            str(rec.get("canonical_base_id") or ref_id)
        )
        study_type = clean_text(str(rec.get("study_type", "") or ""))
        approval_year = parse_int_year(rec.get("approval_year"))
        if approval_year is None:
            approval_year = parse_int_year(rec.get("approval_date_iso"))
        title = clean_text(str(rec.get("title", "") or ""))
        surnames = extract_approved_surnames(rec)
        health_outcomes = clean_text(str(rec.get("health_outcomes", "") or ""))
        tech_summary = clean_text(str(rec.get("technical_summary", "") or ""))
        outcomes_text = health_outcomes if health_outcomes else tech_summary
        prepared.append(
            _PreparedProtocol(
                idx=idx,
                study_slug=slug,
                study_reference_id=ref_id,
                canonical_base_id=base_id,
                study_type=study_type,
                approval_year=approval_year,
                title=title,
                norm_title=normalize_title_for_matching(title),
                surnames=surnames,
                institutions_raw=rec.get("institutions_json", ""),
                outcomes_text=outcomes_text,
            )
        )
    return prepared


def _prepare_bibliography(
    bibliography: Sequence[dict[str, Any]],
    sections_by_bibcite: dict[str, dict[str, Any]] | None = None,
) -> list[_PreparedBib]:
    sections_by_bibcite = sections_by_bibcite or {}
    prepared: list[_PreparedBib] = []
    for idx, rec in enumerate(bibliography):
        bib_id = str(rec.get("bibcite_id", "")).strip()
        pub_year = parse_int_year(rec.get("publication_year"))
        title = clean_text(str(rec.get("title", "") or ""))
        surnames = extract_bibliography_surnames(rec)
        abstract = str(rec.get("enriched_abstract", "") or "")
        topics = str(rec.get("topics_raw", "") or "")
        pub_text = f"{title} {abstract} {topics}".strip()
        sec = sections_by_bibcite.get(bib_id)
        extracted_ids = extract_non_background_protocol_ids(rec, sec)
        prepared.append(
            _PreparedBib(
                idx=idx,
                bibcite_id=bib_id,
                publication_year=pub_year,
                title=title,
                norm_title=normalize_title_for_matching(title),
                surnames=surnames,
                affiliations_raw=rec.get("enriched_affiliations_json", ""),
                pub_text=pub_text,
                extracted_protocol_ids=extracted_ids,
            )
        )
    return prepared


def _make_pair_row(
    proto: _PreparedProtocol,
    bib: _PreparedBib,
    match_tier: str,
    match_confidence: str,
    composite_score: float,
    title_token_set: float,
    title_wratio: float,
    matched_surnames: list[str],
    inst_overlap: float,
    tie_flag: bool,
    match_rationale: str,
) -> dict[str, Any]:
    lag_years = (
        bib.publication_year - proto.approval_year
        if (bib.publication_year is not None and proto.approval_year is not None)
        else ""
    )
    pair_id = f"{proto.study_slug}__{proto.study_reference_id}__{bib.bibcite_id}"
    return {
        "pair_id": pair_id,
        "study_reference_id": proto.study_reference_id,
        "study_slug": proto.study_slug,
        "bibcite_id": bib.bibcite_id,
        "match_tier": match_tier,
        "match_confidence": match_confidence,
        "composite_score": round(composite_score, 4),
        "title_token_set": round(title_token_set, 2),
        "title_wratio": round(title_wratio, 2),
        "author_surname_overlap": len(matched_surnames),
        "matched_surnames_json": json.dumps(matched_surnames, ensure_ascii=False),
        "institution_overlap": round(inst_overlap, 4),
        "pub_year": "" if bib.publication_year is None else bib.publication_year,
        "approval_year": "" if proto.approval_year is None else proto.approval_year,
        "lag_years": lag_years,
        "tie_flag": tie_flag,
        "match_rationale": match_rationale,
    }


def _protocol_temporal_stratum(approval_year: int | None) -> str:
    if approval_year is None:
        return "year_missing"
    if approval_year <= 2021:
        return "2015_2021"
    if approval_year <= 2024:
        return "2022_2024"
    return "2025_2026"


def _bibliography_temporal_stratum(pub_year: int | None) -> str:
    if pub_year is None:
        return "year_missing"
    if pub_year < 2015:
        return "pre_2015"
    if pub_year <= 2024:
        return "2015_2024"
    return "2025_2027"


def _evaluate_pair_metrics(
    proto: _PreparedProtocol,
    bib: _PreparedBib,
) -> tuple[float, float, list[str], float, float, float]:
    """Compute pairwise features and composite_score."""
    t_token_set = float(fuzz.token_set_ratio(proto.norm_title, bib.norm_title))
    t_wratio = float(fuzz.WRatio(proto.norm_title, bib.norm_title))
    matched_surnames = match_author_surnames(proto.surnames, bib.surnames)
    inst_ov = institution_overlap(proto.institutions_raw, bib.affiliations_raw)
    t_plaus = temporal_plausibility(bib.publication_year, proto.approval_year)
    comp = compute_composite_score(
        title_token_set=t_token_set,
        matched_surnames_count=len(matched_surnames),
        protocol_team_size=len(proto.surnames),
        inst_overlap=inst_ov,
        temp_plausibility=t_plaus,
    )
    return t_token_set, t_wratio, matched_surnames, inst_ov, t_plaus, comp


def _tie_break_key(
    candidate: tuple[dict[str, Any], _PreparedProtocol],
    pub_year: int | None,
) -> tuple[int, float, int, str, str]:
    """Rank tied Tier 2 candidates by closest approval_year, then composite_score desc."""
    row, proto = candidate
    if pub_year is not None and proto.approval_year is not None:
        # Prefer smallest |pub_year - approval_year|; break equal distance in favour of pub_year >= approval_year
        dist = abs(pub_year - proto.approval_year)
        non_negative_penalty = 0 if pub_year >= proto.approval_year else 1
        return (dist, -float(row["composite_score"]), non_negative_penalty, proto.study_reference_id, proto.study_slug)
    return (
        9999,
        -float(row["composite_score"]),
        -(proto.approval_year or 0),
        proto.study_reference_id,
        proto.study_slug,
    )


def evaluate_tier1b_candidate(
    cid: str,
    study_reference_id: str,
    title_token_set: float,
    author_surname_overlap: int,
) -> tuple[bool, bool, int | str, int | str, str]:
    """Evaluate R1 Tier 1B Rules A & B for a candidate sharing `canonical_base_id`.

    Rule A (same-format): `protocol_id_digit_format(cid) == protocol_id_digit_format(study_reference_id)`
      and `(title_token_set >= 35.0 or author_surname_overlap >= 1)`.
    Rule B (cross-format): `protocol_id_digit_format(cid) != protocol_id_digit_format(study_reference_id)`
      and `(author_surname_overlap >= 1 or title_token_set >= 80.0)`.

    Returns:
        `(accepted, same_format_flag, extracted_digit_len, protocol_digit_len, disposition)`
    """
    cid_fmt = protocol_id_digit_format(cid)
    proto_fmt = protocol_id_digit_format(study_reference_id)
    cid_len: int | str = cid_fmt[1] if cid_fmt is not None else ""
    proto_len: int | str = proto_fmt[1] if proto_fmt is not None else ""
    same_format = cid_fmt is not None and proto_fmt is not None and cid_fmt == proto_fmt

    if same_format:
        accepted = float(title_token_set) >= 35.0 or int(author_surname_overlap) >= 1
        disposition = (
            "retained_same_format_valid" if accepted else "removed_same_format_low_overlap"
        )
        return accepted, True, cid_len, proto_len, disposition

    accepted = int(author_surname_overlap) >= 1 or float(title_token_set) >= 80.0
    disposition = (
        "retained_cross_format_corroborated"
        if accepted
        else "removed_cross_format_collision"
    )
    return accepted, False, cid_len, proto_len, disposition


def run_linkage_cascade(
    approved_studies: Sequence[dict[str, Any]],
    bibliography: Sequence[dict[str, Any]],
    sections_by_bibcite: dict[str, dict[str, Any]] | None = None,
    *,
    tier1b_audit_out: list[dict[str, Any]] | None = None,
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    """Execute the 5-tier linkage cascade and build protocol & bibliography summaries.

    Returns:
        `(linkage_pairs, tier3_candidates, protocol_summary, bibliography_summary)`
    """
    protocols = _prepare_protocols(approved_studies)
    bibs = _prepare_bibliography(bibliography, sections_by_bibcite=sections_by_bibcite)

    # Index protocols for Tier 1 exact & base ID matching
    exact_id_index: dict[str, list[int]] = defaultdict(list)
    base_id_index: dict[str, list[int]] = defaultdict(list)
    surname_index: dict[str, set[int]] = defaultdict(set)
    title_token_index: dict[str, set[int]] = defaultdict(set)

    for proto in protocols:
        if proto.study_reference_id:
            exact_id_index[proto.study_reference_id].append(proto.idx)
        if proto.canonical_base_id:
            base_id_index[proto.canonical_base_id].append(proto.idx)
        for s in proto.surnames:
            for tok in _surname_match_tokens(s):
                surname_index[tok].add(proto.idx)
        for tok in set(_TOKEN_WORD_RE.findall(proto.norm_title)):
            if len(tok) >= 4 and tok not in _TITLE_BLOCK_STOPWORDS:
                title_token_index[tok].add(proto.idx)

    # Precompute TF-IDF top candidates across protocol titles for blocking
    tfidf_index = TfidfTitleIndex([p.title for p in protocols])
    bib_top5_tfidf = tfidf_index.top_k_indices([b.title for b in bibs], k=5)
    bib_top20_tfidf = tfidf_index.top_k_indices([b.title for b in bibs], k=20)

    linkage_pairs: list[dict[str, Any]] = []
    tier3_candidates: list[dict[str, Any]] = []

    for bib in bibs:
        # 1. Tier 1A and Tier 1B (retain all 1-to-many / many-to-1)
        tier1_matched_proto_idxs: set[int] = set()

        same_format_resolved_cids: set[str] = set()

        for cid in bib.extracted_protocol_ids:
            # Tier 1A: exact canonical ID match
            for p_idx in exact_id_index.get(cid, []):
                proto = protocols[p_idx]
                if not is_temporally_compatible(bib.publication_year, proto.approval_year):
                    continue
                same_format_resolved_cids.add(cid)
                if p_idx in tier1_matched_proto_idxs:
                    continue
                t_set, t_wratio, m_surnames, inst_ov, _tp, _comp = _evaluate_pair_metrics(
                    proto, bib
                )
                row = _make_pair_row(
                    proto=proto,
                    bib=bib,
                    match_tier="Tier 1A",
                    match_confidence="definite",
                    composite_score=1.00,
                    title_token_set=t_set,
                    title_wratio=t_wratio,
                    matched_surnames=m_surnames,
                    inst_overlap=inst_ov,
                    tie_flag=False,
                    match_rationale=f"Exact canonical protocol ID match ({cid})",
                )
                linkage_pairs.append(row)
                tier1_matched_proto_idxs.add(p_idx)

        for cid in bib.extracted_protocol_ids:
            # Tier 1B: canonical base ID / zero-padded normalisation match (R1 Rule A & Rule B)
            c_base = canonicalize_base_protocol_id(cid)
            if not c_base:
                continue
            cid_fmt = protocol_id_digit_format(cid)
            base_candidates = base_id_index.get(c_base, [])
            # Evaluate same-format candidates first (Rule A); if cid already resolves to a
            # same-format protocol in Tier 1A or Rule A, do not also emit/audit a cross-format collision.
            same_fmt_idxs = [
                p_idx
                for p_idx in base_candidates
                if cid_fmt is not None
                and protocol_id_digit_format(protocols[p_idx].study_reference_id) == cid_fmt
            ]
            cross_fmt_idxs = [
                p_idx
                for p_idx in base_candidates
                if p_idx not in same_fmt_idxs
            ]

            for p_idx in same_fmt_idxs:
                if p_idx in tier1_matched_proto_idxs:
                    continue
                proto = protocols[p_idx]
                if not is_temporally_compatible(bib.publication_year, proto.approval_year):
                    continue
                t_set, t_wratio, m_surnames, inst_ov, _tp, _comp = _evaluate_pair_metrics(
                    proto, bib
                )
                accepted, same_format, cid_len, proto_len, disposition = (
                    evaluate_tier1b_candidate(
                        cid=cid,
                        study_reference_id=proto.study_reference_id,
                        title_token_set=t_set,
                        author_surname_overlap=len(m_surnames),
                    )
                )
                pair_id = f"{proto.study_slug}__{proto.study_reference_id}__{bib.bibcite_id}"
                if tier1b_audit_out is not None:
                    tier1b_audit_out.append(
                        {
                            "pair_id": pair_id,
                            "extracted_cid": cid,
                            "study_reference_id": proto.study_reference_id,
                            "extracted_digit_len": cid_len,
                            "protocol_digit_len": proto_len,
                            "same_format_flag": same_format,
                            "author_surname_overlap": len(m_surnames),
                            "title_token_set": round(t_set, 2),
                            "disposition": disposition,
                            "base_id": c_base,
                        }
                    )
                if accepted:
                    same_format_resolved_cids.add(cid)
                    row = _make_pair_row(
                        proto=proto,
                        bib=bib,
                        match_tier="Tier 1B",
                        match_confidence="definite",
                        composite_score=0.98,
                        title_token_set=t_set,
                        title_wratio=t_wratio,
                        matched_surnames=m_surnames,
                        inst_overlap=inst_ov,
                        tie_flag=False,
                        match_rationale=(
                            f"Base/zero-pad protocol ID match ({cid} <-> {proto.study_reference_id}, "
                            f"base={c_base}, same-format)"
                        ),
                    )
                    linkage_pairs.append(row)
                    tier1_matched_proto_idxs.add(p_idx)

            for p_idx in cross_fmt_idxs:
                if p_idx in tier1_matched_proto_idxs:
                    continue
                proto = protocols[p_idx]
                if not is_temporally_compatible(bib.publication_year, proto.approval_year):
                    continue
                t_set, t_wratio, m_surnames, inst_ov, _tp, _comp = _evaluate_pair_metrics(
                    proto, bib
                )
                accepted, same_format, cid_len, proto_len, disposition = (
                    evaluate_tier1b_candidate(
                        cid=cid,
                        study_reference_id=proto.study_reference_id,
                        title_token_set=t_set,
                        author_surname_overlap=len(m_surnames),
                    )
                )
                superseded = cid in same_format_resolved_cids
                if superseded:
                    accepted = False
                    disposition = "superseded_by_same_format_match"
                pair_id = f"{proto.study_slug}__{proto.study_reference_id}__{bib.bibcite_id}"
                if tier1b_audit_out is not None:
                    tier1b_audit_out.append(
                        {
                            "pair_id": pair_id,
                            "extracted_cid": cid,
                            "study_reference_id": proto.study_reference_id,
                            "extracted_digit_len": cid_len,
                            "protocol_digit_len": proto_len,
                            "same_format_flag": same_format,
                            "author_surname_overlap": len(m_surnames),
                            "title_token_set": round(t_set, 2),
                            "disposition": disposition,
                            "base_id": c_base,
                            "superseded_by_same_format": superseded,
                        }
                    )
                if accepted:
                    row = _make_pair_row(
                        proto=proto,
                        bib=bib,
                        match_tier="Tier 1B",
                        match_confidence="definite",
                        composite_score=0.98,
                        title_token_set=t_set,
                        title_wratio=t_wratio,
                        matched_surnames=m_surnames,
                        inst_overlap=inst_ov,
                        tie_flag=False,
                        match_rationale=(
                            f"Base/zero-pad protocol ID match ({cid} <-> {proto.study_reference_id}, "
                            f"base={c_base}, corroborated cross-format)"
                        ),
                    )
                    linkage_pairs.append(row)
                    tier1_matched_proto_idxs.add(p_idx)

        if tier1_matched_proto_idxs:
            # Publications with Tier 1 matches do not receive Tier 2/3 fuzzy links
            continue

        # 2. Blocking for Tier 2A, Tier 2B, and Tier 3
        surname_candidates: set[int] = set()
        for bs in bib.surnames:
            for tok in _surname_match_tokens(bs):
                surname_candidates.update(surname_index.get(tok, ()))

        tfidf5_set = set(bib_top5_tfidf[bib.idx])
        tfidf20_set = set(bib_top20_tfidf[bib.idx])

        # Shared non-stopword title tokens (>=2 shared, or all protocols if small corpus)
        token_hit_counts: dict[int, int] = defaultdict(int)
        for tok in set(_TOKEN_WORD_RE.findall(bib.norm_title)):
            if len(tok) >= 4 and tok not in _TITLE_BLOCK_STOPWORDS:
                for p_idx in title_token_index.get(tok, ()):
                    token_hit_counts[p_idx] += 1
        shared_title_candidates = {
            p_idx for p_idx, cnt in token_hit_counts.items() if cnt >= 2
        }

        if len(protocols) <= 300:
            candidate_pool = set(range(len(protocols)))
        else:
            candidate_pool = surname_candidates | tfidf20_set | shared_title_candidates

        tier2a_block = surname_candidates | tfidf5_set

        tier2_candidates: list[tuple[dict[str, Any], _PreparedProtocol]] = []
        bib_tier3_rows: list[dict[str, Any]] = []

        for p_idx in sorted(candidate_pool):
            proto = protocols[p_idx]
            if not is_temporally_compatible(bib.publication_year, proto.approval_year):
                continue

            t_set, t_wratio, m_surnames, inst_ov, t_plaus, comp = _evaluate_pair_metrics(
                proto, bib
            )

            # Tier 2A check
            if (
                p_idx in tier2a_block
                and t_set >= 88.0
                and len(m_surnames) >= 1
                and comp >= 0.85
            ):
                row = _make_pair_row(
                    proto=proto,
                    bib=bib,
                    match_tier="Tier 2A",
                    match_confidence="probable",
                    composite_score=comp,
                    title_token_set=t_set,
                    title_wratio=t_wratio,
                    matched_surnames=m_surnames,
                    inst_overlap=inst_ov,
                    tie_flag=False,
                    match_rationale=(
                        f"Tier 2A: title_token_set={t_set:.1f}, surnames={len(m_surnames)}, "
                        f"composite={comp:.3f}"
                    ),
                )
                tier2_candidates.append((row, proto))
                continue

            # Tier 2B check: near-exact title match without author match (or fallback)
            if t_wratio >= 92.0:
                out_ov = (
                    outcome_keyword_overlap(proto.outcomes_text, bib.pub_text)
                    if inst_ov <= 0.0
                    else 0
                )
                if inst_ov > 0.0 or out_ov >= 2:
                    flag_note = "no_author_overlap; " if len(m_surnames) == 0 else ""
                    row = _make_pair_row(
                        proto=proto,
                        bib=bib,
                        match_tier="Tier 2B",
                        match_confidence="probable",
                        composite_score=comp,
                        title_token_set=t_set,
                        title_wratio=t_wratio,
                        matched_surnames=m_surnames,
                        inst_overlap=inst_ov,
                        tie_flag=False,
                        match_rationale=(
                            f"Tier 2B ({flag_note}title_wratio={t_wratio:.1f}, "
                            f"inst_overlap={inst_ov:.2f}, outcome_overlap={out_ov})"
                        ),
                    )
                    tier2_candidates.append((row, proto))
                    continue

            # Tier 3 check: borderline candidate
            if len(m_surnames) >= 1 and 0.68 <= comp < 0.85:
                row = _make_pair_row(
                    proto=proto,
                    bib=bib,
                    match_tier="Tier 3",
                    match_confidence="candidate_unlinked",
                    composite_score=comp,
                    title_token_set=t_set,
                    title_wratio=t_wratio,
                    matched_surnames=m_surnames,
                    inst_overlap=inst_ov,
                    tie_flag=False,
                    match_rationale=(
                        f"Tier 3 borderline: composite={comp:.3f}, title_token_set={t_set:.1f}, "
                        f"surnames={len(m_surnames)}"
                    ),
                )
                bib_tier3_rows.append(row)

        if tier2_candidates:
            max_score = max(float(row["composite_score"]) for row, _ in tier2_candidates)
            near_top = [
                cand
                for cand in tier2_candidates
                if (max_score - float(cand[0]["composite_score"])) <= 0.03 + 1e-9
            ]
            has_tie = len(near_top) > 1
            near_top.sort(key=lambda c: _tie_break_key(c, bib.publication_year))
            winner_row, _winner_proto = near_top[0]
            if has_tie:
                winner_row["tie_flag"] = True
                winner_row["match_rationale"] = (
                    f"{winner_row['match_rationale']}; tie_within_0.03 (n={len(near_top)})"
                )
            linkage_pairs.append(winner_row)
        elif bib_tier3_rows:
            bib_tier3_rows.sort(
                key=lambda r: (-float(r["composite_score"]), r["study_reference_id"], r["study_slug"])
            )
            tier3_candidates.extend(bib_tier3_rows)

    # Sort linkage_pairs and tier3_candidates deterministically
    linkage_pairs.sort(
        key=lambda r: (
            TIER_PRIORITY.get(r["match_tier"], 99),
            -float(r["composite_score"]),
            str(r["study_reference_id"]),
            int(r["bibcite_id"]) if str(r["bibcite_id"]).isdigit() else str(r["bibcite_id"]),
        )
    )
    tier3_candidates.sort(
        key=lambda r: (
            -float(r["composite_score"]),
            str(r["study_reference_id"]),
            int(r["bibcite_id"]) if str(r["bibcite_id"]).isdigit() else str(r["bibcite_id"]),
        )
    )

    # Build protocol_linkage_summary.csv (unique key: study_slug + study_reference_id)
    pairs_by_protocol: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    pairs_by_bib: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pair in linkage_pairs:
        pairs_by_protocol[(pair["study_slug"], pair["study_reference_id"])].append(pair)
        pairs_by_bib[str(pair["bibcite_id"])].append(pair)

    protocol_summary: list[dict[str, Any]] = []
    seen_proto_keys: set[tuple[str, str]] = set()
    for proto in protocols:
        key = (proto.study_slug, proto.study_reference_id)
        if key in seen_proto_keys:
            continue
        seen_proto_keys.add(key)
        p_pairs = pairs_by_protocol.get(key, [])
        if p_pairs:
            best_tier = min(
                (p["match_tier"] for p in p_pairs),
                key=lambda t: TIER_PRIORITY.get(t, 99),
            )
            linked_bibs = sorted(
                {str(p["bibcite_id"]) for p in p_pairs},
                key=lambda x: (0, int(x)) if x.isdigit() else (1, x),
            )
            lags = [int(p["lag_years"]) for p in p_pairs if p["lag_years"] != ""]
            min_lag: int | str = min(lags) if lags else ""
        else:
            best_tier = ""
            linked_bibs = []
            min_lag = ""

        protocol_summary.append(
            {
                "study_slug": proto.study_slug,
                "study_reference_id": proto.study_reference_id,
                "study_type": proto.study_type,
                "approval_year": "" if proto.approval_year is None else proto.approval_year,
                "is_linked": len(p_pairs) > 0,
                "n_linked_publications": len(linked_bibs),
                "best_match_tier": best_tier,
                "linked_bibcite_ids_json": json.dumps(linked_bibs, ensure_ascii=False),
                "min_lag_years": min_lag,
                "temporal_stratum": _protocol_temporal_stratum(proto.approval_year),
            }
        )

    # Build bibliography_linkage_summary.csv (unique key: bibcite_id)
    bib_summary: list[dict[str, Any]] = []
    seen_bib_ids: set[str] = set()
    for bib in bibs:
        if bib.bibcite_id in seen_bib_ids:
            continue
        seen_bib_ids.add(bib.bibcite_id)
        b_pairs = pairs_by_bib.get(bib.bibcite_id, [])
        if b_pairs:
            best_tier = min(
                (p["match_tier"] for p in b_pairs),
                key=lambda t: TIER_PRIORITY.get(t, 99),
            )
            linked_refs = sorted(
                {p["study_reference_id"] or p["study_slug"] for p in b_pairs}
            )
        else:
            best_tier = ""
            linked_refs = []

        bib_summary.append(
            {
                "bibcite_id": bib.bibcite_id,
                "publication_year": "" if bib.publication_year is None else bib.publication_year,
                "is_linked": len(b_pairs) > 0,
                "n_linked_protocols": len(linked_refs),
                "best_match_tier": best_tier,
                "linked_study_ref_ids_json": json.dumps(linked_refs, ensure_ascii=False),
                "temporal_stratum": _bibliography_temporal_stratum(bib.publication_year),
            }
        )

    return linkage_pairs, tier3_candidates, protocol_summary, bib_summary


def _resolve_project_root() -> Path:
    env_root = os.environ.get("CPRD_PROJECT_ROOT")
    if env_root:
        return Path(env_root).resolve()
    return _cfg.PROJECT_ROOT


def _get_processed_dir() -> Path:
    env_root = os.environ.get("CPRD_PROJECT_ROOT")
    if env_root:
        return Path(env_root).resolve() / "data" / "processed"
    return _cfg.PROCESSED_DIR


def _get_raw_epmc_dir() -> Path:
    env_root = os.environ.get("CPRD_PROJECT_ROOT")
    if env_root:
        return Path(env_root).resolve() / "data" / "raw" / "epmc"
    return _cfg.RAW_EPMC_DIR


def load_sections_by_bibcite(sections_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load Europe PMC extracted sections keyed by bibcite_id if available."""
    path = sections_path or (_get_raw_epmc_dir() / "extracted_sections.jsonl")
    if not path.exists():
        return {}
    out: dict[str, dict[str, Any]] = {}
    for rec in _cfg.read_jsonl(path):
        bid = str(rec.get("bibcite_id", "")).strip()
        if bid:
            out[bid] = rec
    return out


_ADHERENCE_DOMAIN_COLS: tuple[tuple[str, str], ...] = (
    ("adjudicated_d1", "d1_data_linkages"),
    ("adjudicated_d2", "d2_design_population"),
    ("adjudicated_d3", "d3_exposure"),
    ("adjudicated_d4", "d4_comparator"),
    ("adjudicated_d5", "d5_outcomes"),
    ("adjudicated_d6", "d6_methods"),
)


def _load_baseline_tier1b_discrepancies(
    baseline_reconciled_path: Path | None = None,
    existing_audit_path: Path | None = None,
) -> dict[str, int]:
    """Load `previous_n_discrepant` for baseline Tier 1B pairs before/after reconciliation."""
    prev_map: dict[str, int] = {}
    if existing_audit_path is not None and existing_audit_path.exists():
        for r in _cfg.read_csv_records(existing_audit_path):
            pid = str(r.get("pair_id") or "").strip()
            val = str(r.get("previous_n_discrepant") or "").strip()
            if pid and val.isdigit():
                prev_map[pid] = int(val)

    if baseline_reconciled_path is not None and baseline_reconciled_path.exists():
        for r in _cfg.read_csv_records(baseline_reconciled_path):
            if str(r.get("match_tier") or "").strip() != "Tier 1B":
                continue
            pid = str(r.get("pair_id") or "").strip()
            if not pid:
                continue
            n_disc = sum(
                1
                for adj_c, pri_c in _ADHERENCE_DOMAIN_COLS
                if (str(r.get(adj_c) or "").strip() or str(r.get(pri_c) or "").strip())
                == "discrepant"
            )
            if pid not in prev_map:
                prev_map[pid] = n_disc
    return prev_map


def build_tier1b_collision_audit(
    evaluated_candidates: Sequence[dict[str, Any]],
    *,
    baseline_reconciled_path: Path | None = None,
    existing_audit_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Build `tier1b_collision_audit.csv` rows covering all 62 flagged pairs + all cross-format Tier 1B candidates."""
    prev_n_disc_map = _load_baseline_tier1b_discrepancies(
        baseline_reconciled_path=baseline_reconciled_path,
        existing_audit_path=existing_audit_path,
    )

    audit_rows: list[dict[str, Any]] = []
    seen_pairs: set[str] = set()
    for cand in evaluated_candidates:
        pair_id = str(cand["pair_id"])
        same_format = bool(cand["same_format_flag"])
        prev_nd = prev_n_disc_map.get(pair_id)
        is_flagged_baseline = prev_nd is not None and prev_nd >= 5
        if same_format and not is_flagged_baseline:
            continue
        if pair_id in seen_pairs:
            continue
        seen_pairs.add(pair_id)

        disposition = str(cand["disposition"])
        if is_flagged_baseline and not same_format:
            # All 59 baseline flagged cross-format collisions
            disposition = "removed_cross_format_collision"
        elif disposition == "removed_cross_format_collision" and not is_flagged_baseline:
            # Newly evaluated cross-format candidate that never entered baseline linkage_pairs.csv
            disposition = "rejected_cross_format_candidate"

        if disposition == "removed_cross_format_collision":
            note = (
                f"Removed baseline cross-format collision (digits {cand['extracted_digit_len']} vs "
                f"{cand['protocol_digit_len']}, auth={cand['author_surname_overlap']}, "
                f"tset={cand['title_token_set']}); failed Rule B / same-format precedence."
            )
        elif disposition == "rejected_cross_format_candidate":
            note = (
                f"Rejected newly evaluated cross-format candidate (digits {cand['extracted_digit_len']} vs "
                f"{cand['protocol_digit_len']}, auth={cand['author_surname_overlap']}, "
                f"tset={cand['title_token_set']}); failed Rule B."
            )
        elif disposition == "superseded_by_same_format_match":
            note = (
                f"Skipped cross-format candidate (digits {cand['extracted_digit_len']} vs "
                f"{cand['protocol_digit_len']}, auth={cand['author_surname_overlap']}, "
                f"tset={cand['title_token_set']}); cid already matched same-format protocol."
            )
        elif disposition == "retained_cross_format_corroborated":
            note = (
                f"Retained cross-format variant (digits {cand['extracted_digit_len']} vs "
                f"{cand['protocol_digit_len']}, auth={cand['author_surname_overlap']}, "
                f"tset={cand['title_token_set']}); passed Rule B corroboration."
            )
        elif disposition == "retained_same_format_valid":
            note = (
                f"Retained same-format pair (digits {cand['extracted_digit_len']} == "
                f"{cand['protocol_digit_len']}, auth={cand['author_surname_overlap']}, "
                f"tset={cand['title_token_set']}); previously swept into n_disc>=5 proxy."
            )
        else:
            note = f"Evaluated Tier 1B candidate ({disposition})."

        audit_rows.append(
            {
                "pair_id": pair_id,
                "extracted_cid": cand["extracted_cid"],
                "study_reference_id": cand["study_reference_id"],
                "extracted_digit_len": cand["extracted_digit_len"],
                "protocol_digit_len": cand["protocol_digit_len"],
                "same_format_flag": same_format,
                "author_surname_overlap": cand["author_surname_overlap"],
                "title_token_set": cand["title_token_set"],
                "previous_n_discrepant": "" if prev_nd is None else prev_nd,
                "disposition": disposition,
                "audit_notes": note,
            }
        )

    audit_rows.sort(
        key=lambda r: (
            str(r["disposition"]),
            str(r["study_reference_id"]),
            str(r["pair_id"]),
        )
    )
    return audit_rows


def execute_linkage_pipeline(
    approved_studies_path: Path | None = None,
    bibliography_path: Path | None = None,
    sections_path: Path | None = None,
    output_dir: Path | None = None,
    baseline_reconciled_path: Path | None = None,
) -> dict[str, Any]:
    """Run full linkage cascade from processed CSVs and write all linkage & Tier 1B audit outputs."""
    out_dir = output_dir or _get_processed_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    proc_dir = _get_processed_dir()
    app_path = approved_studies_path or (proc_dir / "cprd_approved_studies.csv")
    if bibliography_path is not None:
        bib_path = bibliography_path
    else:
        enriched_default = proc_dir / "bibliography_enriched.csv"
        bib_path = (
            enriched_default
            if enriched_default.exists()
            else (proc_dir / "cprd_bibliography.csv")
        )

    approved_rows = _cfg.read_csv_records(app_path)
    bib_rows = _cfg.read_csv_records(bib_path)
    sections_map = load_sections_by_bibcite(sections_path)

    tier1b_evaluated: list[dict[str, Any]] = []
    pairs, tier3, proto_summary, bib_summary = run_linkage_cascade(
        approved_studies=approved_rows,
        bibliography=bib_rows,
        sections_by_bibcite=sections_map,
        tier1b_audit_out=tier1b_evaluated,
    )

    pairs_path = out_dir / "linkage_pairs.csv"
    tier3_path = out_dir / "linkage_candidates_tier3.csv"
    proto_sum_path = out_dir / "protocol_linkage_summary.csv"
    bib_sum_path = out_dir / "bibliography_linkage_summary.csv"
    audit_path = out_dir / "tier1b_collision_audit.csv"

    reconciled_ref = baseline_reconciled_path or (proc_dir / "adherence_reconciled.csv")
    tier1b_audit_rows = build_tier1b_collision_audit(
        tier1b_evaluated,
        baseline_reconciled_path=reconciled_ref,
        existing_audit_path=audit_path,
    )

    _cfg.write_csv_records(pairs_path, pairs, LINKAGE_PAIR_COLUMNS)
    _cfg.write_csv_records(tier3_path, tier3, LINKAGE_PAIR_COLUMNS)
    _cfg.write_csv_records(proto_sum_path, proto_summary, PROTOCOL_SUMMARY_COLUMNS)
    _cfg.write_csv_records(bib_sum_path, bib_summary, BIBLIOGRAPHY_SUMMARY_COLUMNS)
    _cfg.write_csv_records(audit_path, tier1b_audit_rows, TIER1B_AUDIT_COLUMNS)

    tier_counts: dict[str, int] = defaultdict(int)
    for row in pairs:
        tier_counts[row["match_tier"]] += 1

    disp_counts: dict[str, int] = defaultdict(int)
    for row in tier1b_audit_rows:
        disp_counts[str(row["disposition"])] += 1

    return {
        "approved_studies_total": len(proto_summary),
        "approved_studies_linked": sum(1 for r in proto_summary if r["is_linked"]),
        "bibliography_total": len(bib_summary),
        "bibliography_linked": sum(1 for r in bib_summary if r["is_linked"]),
        "linkage_pairs_total": len(pairs),
        "tier_counts": dict(sorted(tier_counts.items())),
        "tier3_candidates_total": len(tier3),
        "tier1b_audit_total": len(tier1b_audit_rows),
        "tier1b_audit_dispositions": dict(sorted(disp_counts.items())),
        "outputs": {
            "linkage_pairs": str(pairs_path),
            "linkage_candidates_tier3": str(tier3_path),
            "protocol_linkage_summary": str(proto_sum_path),
            "bibliography_linkage_summary": str(bib_sum_path),
            "tier1b_collision_audit": str(audit_path),
        },
    }
