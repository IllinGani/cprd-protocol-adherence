"""Camoucat + in-browser fetch scraper with serialised Cloudflare recovery & checkpointing."""

from __future__ import annotations

import asyncio
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from camoucat.async_api import AsyncCamoucat
from tqdm import tqdm

from cprd_adherence.config import (
    APPROVED_STUDIES_URL,
    BACKOFF_SECONDS,
    BIBLIOGRAPHY_URL,
    CHALLENGE_WAIT_TIMEOUT_MS,
    DETAIL_BATCH_PAUSE_RANGE,
    DETAIL_CONCURRENCY,
    ITEMS_PER_PAGE,
    LISTING_DELAY_RANGE,
    MAX_URL_RETRIES,
    RAW_CPRD_HTML_DIR,
    SESSION_RECYCLE_EVERY,
    append_jsonl,
    ensure_directories,
    read_json,
    read_jsonl,
    utc_now_iso,
    write_json,
)
from cprd_adherence.parsers import (
    canonicalize_base_protocol_id,
    extract_protocol_ids,
    has_expected_dom,
    is_cloudflare_challenge,
    parse_approved_studies_detail,
    parse_approved_studies_listing,
    parse_bibliography_detail,
    parse_bibliography_listing,
)

_FETCH_JS = """
async (targetUrl) => {
  try {
    const resp = await fetch(targetUrl, {
      method: 'GET',
      credentials: 'same-origin',
      headers: {
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'
      }
    });
    const html = await resp.text();
    return { status: resp.status, html: html, url: resp.url, error: null };
  } catch (err) {
    return { status: 0, html: '', url: targetUrl, error: String(err) };
  }
}
"""


@dataclass(frozen=True)
class SourceSpec:
    name: str
    base_url: str
    listing_kind: str
    detail_kind: str
    listing_selector: str
    id_field: str


SOURCES: dict[str, SourceSpec] = {
    "bibliography": SourceSpec(
        name="bibliography",
        base_url=BIBLIOGRAPHY_URL,
        listing_kind="bibliography_listing",
        detail_kind="bibliography_detail",
        listing_selector=".bibliography-listing__row",
        id_field="bibcite_id",
    ),
    "approved-studies": SourceSpec(
        name="approved-studies",
        base_url=APPROVED_STUDIES_URL,
        listing_kind="approved_studies_listing",
        detail_kind="approved_studies_detail",
        listing_selector=".views-row",
        id_field="study_slug",
    ),
}


class CPRDScraper:
    """Async Camoucat scraper executing same-origin fetch inside authenticated browser context."""

    def __init__(self, headless: bool = True) -> None:
        self.headless = headless
        self._browser_cm: AsyncCamoucat | None = None
        self._browser: Any = None
        self._page: Any = None
        self._nav_lock = asyncio.Lock()
        self._session_epoch = 0
        self._browser_epoch = 0
        self._active_source_url: str = BIBLIOGRAPHY_URL

    async def __aenter__(self) -> CPRDScraper:
        await self._start_browser()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self._close_browser()

    async def _start_browser(self) -> None:
        self._browser_cm = AsyncCamoucat(headless=self.headless)
        self._browser = await self._browser_cm.__aenter__()
        self._page = await self._browser.new_page()
        self._session_epoch += 1
        self._browser_epoch += 1

    async def _close_browser(self) -> None:
        if self._browser_cm is not None:
            try:
                await self._browser_cm.__aexit__(None, None, None)
            finally:
                self._browser_cm = None
                self._browser = None
                self._page = None

    async def _restart_browser(self) -> None:
        await self._close_browser()
        await self._start_browser()

    async def ensure_session(self, source_spec: SourceSpec) -> str:
        """Navigate to source listing page and wait for Turnstile clearance."""
        async with self._nav_lock:
            self._active_source_url = source_spec.base_url
            return await self._navigate_and_clear_locked(source_spec)

    async def restart_session(self, source_spec: SourceSpec) -> str:
        """Force a fresh Camoucat browser context and clear Turnstile."""
        async with self._nav_lock:
            self._active_source_url = source_spec.base_url
            return await self._navigate_and_clear_locked(
                source_spec, force_restart=True
            )

    async def _navigate_and_clear_locked(
        self,
        source_spec: SourceSpec,
        *,
        force_restart: bool = False,
    ) -> str:
        """Clear Cloudflare Turnstile on source_spec.base_url (caller holds _nav_lock)."""
        last_error: str = ""
        for nav_attempt in range(1, 5):
            if (force_restart and nav_attempt == 1) or nav_attempt > 2:
                await self._restart_browser()
            try:
                await self._page.goto(
                    f"{source_spec.base_url}?items_per_page={ITEMS_PER_PAGE}&page=0",
                    wait_until="domcontentloaded",
                    timeout=45000,
                )
                await self._page.wait_for_selector(
                    source_spec.listing_selector,
                    timeout=CHALLENGE_WAIT_TIMEOUT_MS,
                )
                html = await self._page.content()
                if not is_cloudflare_challenge(html) and has_expected_dom(
                    html, source_spec.listing_kind
                ):
                    self._session_epoch += 1
                    return html
                last_error = "Turnstile challenge or missing listing DOM after wait_for_selector"
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc)

            backoff = BACKOFF_SECONDS[min(nav_attempt - 1, len(BACKOFF_SECONDS) - 1)]
            await asyncio.sleep(backoff)

        raise RuntimeError(
            f"Failed to clear Cloudflare Turnstile on {source_spec.base_url}: {last_error}"
        )

    async def fetch_validated_html(
        self,
        url: str,
        expected_kind: str,
        source_spec: SourceSpec,
    ) -> str:
        """Fetch URL via in-page fetch() with triple validation and serialised CF recovery."""
        last_reason = "unknown"
        for attempt in range(MAX_URL_RETRIES + 1):
            epoch_before = self._session_epoch
            try:
                result = await self._page.evaluate(_FETCH_JS, url)
            except Exception as exc:  # noqa: BLE001
                result = {"status": 0, "html": "", "error": str(exc)}

            status = int(result.get("status") or 0)
            html = result.get("html") or ""

            if (
                status == 200
                and not is_cloudflare_challenge(html)
                and has_expected_dom(html, expected_kind)
            ):
                return html

            if result.get("error"):
                last_reason = f"js_error={result['error']}"
            elif status != 200:
                last_reason = f"http_status={status}"
            elif is_cloudflare_challenge(html):
                last_reason = "cloudflare_challenge"
            else:
                last_reason = f"missing_expected_dom({expected_kind})"

            if attempt >= MAX_URL_RETRIES:
                break

            force_restart = attempt >= 1
            backoff = BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)]
            async with self._nav_lock:
                # Only re-navigate if another task has not already refreshed the session
                if self._session_epoch == epoch_before:
                    await asyncio.sleep(backoff)
                    await self._navigate_and_clear_locked(
                        source_spec, force_restart=force_restart
                    )

        raise RuntimeError(f"Exhausted retries fetching {url}: {last_reason}")


def _checkpoint_path(source_name: str) -> Path:
    return RAW_CPRD_HTML_DIR / f"checkpoint_{source_name}.jsonl"


def _listing_index_path(source_name: str) -> Path:
    return RAW_CPRD_HTML_DIR / f"listings_index_{source_name}.json"


def _listing_html_path(source_name: str, page: int) -> Path:
    return RAW_CPRD_HTML_DIR / source_name / "listings" / f"page_{page:04d}.html"


def _detail_html_path(source_name: str, item_id: str | int) -> Path:
    return RAW_CPRD_HTML_DIR / source_name / "details" / f"{item_id}.html"


def _load_checkpoint_index(source_name: str) -> dict[str, dict[str, Any]]:
    """Load latest checkpoint state keyed by str(item_id)."""
    records = read_jsonl(_checkpoint_path(source_name))
    state: dict[str, dict[str, Any]] = {}
    for rec in records:
        key = str(rec.get("item_id", ""))
        if key:
            state[key] = rec
    return state


def _fallback_row(source_spec: SourceSpec, item: dict[str, Any], extracted_utc: str) -> dict[str, Any]:
    """Build resilient listing-only fallback record when detail fetch fails."""
    if source_spec.name == "bibliography":
        title = item.get("title", "")
        authors_short = item.get("authors_short", "")
        return {
            "bibcite_id": int(item["bibcite_id"]),
            "detail_url": item["detail_url"],
            "title": title,
            "publication_year": item.get("publication_year", ""),
            "journal": "",
            "issn_isbn": "",
            "pmid": "",
            "doi": item.get("doi", ""),
            "authors_raw": authors_short,
            "author_surnames_json": "[]",
            "topics_raw": "",
            "protocol_ids_cprd_native_json": json.dumps(
                extract_protocol_ids(title), ensure_ascii=False
            ),
            "detail_fetch_status": "failed",
            "extracted_utc": extracted_utc,
        }

    return {
        "study_slug": item["study_slug"],
        "detail_url": item["detail_url"],
        "study_reference_id": "",
        "canonical_base_id": canonicalize_base_protocol_id(""),
        "study_type": "",
        "approval_date_iso": item.get("approval_date_iso", ""),
        "approval_year": item.get("approval_date_iso", "")[:4],
        "title": item.get("title", ""),
        "lay_summary": "",
        "technical_summary": "",
        "health_outcomes": "",
        "collaborators_raw": "",
        "chief_investigator": "",
        "corresponding_applicant": "",
        "investigator_surnames_json": "[]",
        "institutions_json": "[]",
        "linkages": "",
        "detail_fetch_status": "failed",
        "extracted_utc": extracted_utc,
    }


async def extract_source(
    scraper: CPRDScraper,
    source_name: str,
    *,
    resume: bool = True,
    limit: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run listing + detail extraction for one CPRD source with per-batch checkpointing."""
    ensure_directories()
    spec = SOURCES[source_name]
    started_utc = utc_now_iso()

    checkpoint_file = _checkpoint_path(source_name)
    listing_index_file = _listing_index_path(source_name)

    if not resume:
        if checkpoint_file.exists():
            checkpoint_file.unlink()
        if listing_index_file.exists():
            listing_index_file.unlink()

    parse_listing_fn = (
        parse_bibliography_listing
        if source_name == "bibliography"
        else parse_approved_studies_listing
    )
    parse_detail_fn = (
        parse_bibliography_detail
        if source_name == "bibliography"
        else parse_approved_studies_detail
    )

    # Phase 1: Listing sweep (resume from listing index or saved listing HTML where available)
    declared_header_total: int | None = None
    max_page: int | None = None
    listing_items_by_id: dict[str, dict[str, Any]] = {}
    listing_rows_fetched = 0
    pages_fetched: list[int] = []

    await scraper.ensure_session(spec)

    page = 0
    while True:
        page_html_path = _listing_html_path(source_name, page)
        if resume and page_html_path.exists():
            html = page_html_path.read_text(encoding="utf-8")
            if not has_expected_dom(html, spec.listing_kind):
                html = ""
        else:
            html = ""

        if not html:
            page_url = f"{spec.base_url}?items_per_page={ITEMS_PER_PAGE}&page={page}"
            html = await scraper.fetch_validated_html(page_url, spec.listing_kind, spec)
            page_html_path.write_text(html, encoding="utf-8")
            await asyncio.sleep(random.uniform(*LISTING_DELAY_RANGE))

        page_rows, page_total, page_max = parse_listing_fn(html)
        if declared_header_total is None and page_total is not None:
            declared_header_total = page_total
        if page_max is not None:
            max_page = page_max if max_page is None else max(max_page, page_max)

        listing_rows_fetched += len(page_rows)
        for item in page_rows:
            item_key = str(item[spec.id_field])
            if item_key not in listing_items_by_id:
                listing_items_by_id[item_key] = item
        pages_fetched.append(page)

        if limit is not None and len(listing_items_by_id) >= limit:
            break
        if max_page is not None and page >= max_page:
            break
        if not page_rows:
            break
        page += 1

    all_listing_items = list(listing_items_by_id.values())
    if limit is not None:
        all_listing_items = all_listing_items[:limit]

    write_json(
        listing_index_file,
        {
            "source": source_name,
            "declared_header_total": declared_header_total,
            "max_page_seen": max_page,
            "pages_fetched": len(pages_fetched),
            "listing_rows_fetched": listing_rows_fetched,
            "unique_detail_urls": len(all_listing_items),
            "limit_applied": limit,
            "updated_utc": utc_now_iso(),
        },
    )

    # Phase 2: Detail fetch in polite batches of DETAIL_CONCURRENCY with per-batch flushing
    checkpoint_state = _load_checkpoint_index(source_name) if resume else {}
    pending_items: list[dict[str, Any]] = []
    for item in all_listing_items:
        item_key = str(item[spec.id_field])
        cp = checkpoint_state.get(item_key)
        detail_path = _detail_html_path(source_name, item_key)
        if cp and cp.get("status") == "ok" and detail_path.exists():
            continue
        pending_items.append(item)

    semaphore = asyncio.Semaphore(DETAIL_CONCURRENCY)

    async def _fetch_one(item: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        item_key = str(item[spec.id_field])
        detail_path = _detail_html_path(source_name, item_key)
        now_utc = utc_now_iso()
        async with semaphore:
            if resume and detail_path.exists():
                cached_html = detail_path.read_text(encoding="utf-8")
                if has_expected_dom(cached_html, spec.detail_kind):
                    parsed = parse_detail_fn(
                        cached_html,
                        item["detail_url"],
                        fallback=item,
                        extracted_utc=now_utc,
                    )
                    return parsed, {
                        "item_id": item_key,
                        "detail_url": item["detail_url"],
                        "status": "ok",
                        "extracted_utc": now_utc,
                    }

            try:
                html = await scraper.fetch_validated_html(
                    item["detail_url"], spec.detail_kind, spec
                )
                detail_path.write_text(html, encoding="utf-8")
                parsed = parse_detail_fn(
                    html,
                    item["detail_url"],
                    fallback=item,
                    extracted_utc=now_utc,
                )
                return parsed, {
                    "item_id": item_key,
                    "detail_url": item["detail_url"],
                    "status": "ok",
                    "extracted_utc": now_utc,
                }
            except Exception as exc:  # noqa: BLE001
                return _fallback_row(spec, item, now_utc), {
                    "item_id": item_key,
                    "detail_url": item["detail_url"],
                    "status": "failed",
                    "error": str(exc),
                    "extracted_utc": now_utc,
                }

    if pending_items:
        pbar = tqdm(
            total=len(pending_items),
            desc=f"Extract {source_name} details",
            unit="rec",
        )
        fetched_since_restart = 0
        last_browser_epoch = scraper._browser_epoch
        for idx in range(0, len(pending_items), DETAIL_CONCURRENCY):
            batch = pending_items[idx : idx + DETAIL_CONCURRENCY]
            results = await asyncio.gather(*[_fetch_one(it) for it in batch])
            cp_batch = [cp_entry for _, cp_entry in results]
            append_jsonl(checkpoint_file, cp_batch)
            for cp_entry in cp_batch:
                checkpoint_state[str(cp_entry["item_id"])] = cp_entry
            pbar.update(len(batch))

            if scraper._browser_epoch != last_browser_epoch:
                fetched_since_restart = 0
                last_browser_epoch = scraper._browser_epoch
            else:
                fetched_since_restart += len(batch)

            if (
                fetched_since_restart >= SESSION_RECYCLE_EVERY
                and idx + DETAIL_CONCURRENCY < len(pending_items)
            ):
                await scraper.restart_session(spec)
                fetched_since_restart = 0
                last_browser_epoch = scraper._browser_epoch
            elif idx + DETAIL_CONCURRENCY < len(pending_items):
                await asyncio.sleep(random.uniform(*DETAIL_BATCH_PAUSE_RANGE))
        pbar.close()

    # Phase 3: Re-assemble complete ordered records deterministically from cached HTML + fallback
    final_rows: list[dict[str, Any]] = []
    failed_urls: list[str] = []
    succeeded = 0
    for item in all_listing_items:
        item_key = str(item[spec.id_field])
        detail_path = _detail_html_path(source_name, item_key)
        cp = checkpoint_state.get(item_key, {})
        ts = str(cp.get("extracted_utc") or utc_now_iso())
        if detail_path.exists():
            html = detail_path.read_text(encoding="utf-8")
            if has_expected_dom(html, spec.detail_kind):
                row = parse_detail_fn(
                    html,
                    item["detail_url"],
                    fallback=item,
                    extracted_utc=ts,
                )
                final_rows.append(row)
                succeeded += 1
                continue

        failed_urls.append(item["detail_url"])
        final_rows.append(_fallback_row(spec, item, ts))

    completed_utc = utc_now_iso()
    missing_field_counts = _compute_missing_field_counts(final_rows)

    stats: dict[str, Any] = {
        "source": source_name,
        "source_url": spec.base_url,
        "extraction_started_utc": started_utc,
        "extraction_completed_utc": completed_utc,
        "limit_applied": limit,
        "declared_header_total": declared_header_total,
        "max_page_seen": max_page,
        "listing_pages_processed": len(pages_fetched),
        "listing_rows_fetched": listing_rows_fetched,
        "unique_detail_urls": len(all_listing_items),
        "detail_pages_succeeded": succeeded,
        "detail_pages_failed_count": len(failed_urls),
        "detail_pages_failed_urls": failed_urls,
        "missing_field_counts": missing_field_counts,
    }
    return final_rows, stats


def _compute_missing_field_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    if not rows:
        return {}
    keys = list(rows[0].keys())
    counts: dict[str, int] = {}
    for key in keys:
        missing = 0
        for row in rows:
            val = row.get(key)
            if val is None or val == "" or val == "[]":
                missing += 1
        counts[key] = missing
    return counts
