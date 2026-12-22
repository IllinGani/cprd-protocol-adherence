"""Automated verification tests for CPRD HTML parsers, Turnstile detection, and ID normalisation."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from cprd_adherence.config import CPRD_BASE_URL
from cprd_adherence.parsers import (
    canonicalize_base_protocol_id,
    canonicalize_protocol_id,
    extract_protocol_ids,
    has_expected_dom,
    is_cloudflare_challenge,
    normalize_surname,
    parse_approved_studies_detail,
    parse_approved_studies_listing,
    parse_bibliography_detail,
    parse_bibliography_listing,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _read_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Cloudflare Turnstile Detection & DOM Guards
# ---------------------------------------------------------------------------


def test_cloudflare_challenge_detection() -> None:
    cf_html = _read_fixture("cloudflare_turnstile.html")
    assert is_cloudflare_challenge(cf_html) is True
    assert is_cloudflare_challenge("") is True
    assert is_cloudflare_challenge("<html><body>short</body></html>") is True
    assert (
        is_cloudflare_challenge(
            "<html><head><title>Attention Required! | Cloudflare</title></head><body>Blocked</body></html>"
        )
        is True
    )
    assert is_cloudflare_challenge(_read_fixture("bibliography_listing.html")) is False
    assert is_cloudflare_challenge(_read_fixture("approved_studies_detail_protocol.html")) is False


@pytest.mark.parametrize(
    ("fixture_name", "expected_kind"),
    [
        ("bibliography_listing.html", "bibliography_listing"),
        ("bibliography_detail_complete.html", "bibliography_detail"),
        ("approved_studies_listing.html", "approved_studies_listing"),
        ("approved_studies_detail_protocol.html", "approved_studies_detail"),
    ],
)
def test_has_expected_dom_positive_and_cross_mismatch(
    fixture_name: str, expected_kind: str
) -> None:
    html = _read_fixture(fixture_name)
    assert has_expected_dom(html, expected_kind) is True

    other_kinds = {
        "bibliography_listing",
        "bibliography_detail",
        "approved_studies_listing",
        "approved_studies_detail",
    } - {expected_kind}
    for wrong_kind in other_kinds:
        assert has_expected_dom(html, wrong_kind) is False


def test_has_expected_dom_rejects_turnstile_and_unknown_kind() -> None:
    cf_html = _read_fixture("cloudflare_turnstile.html")
    for kind in (
        "bibliography_listing",
        "bibliography_detail",
        "approved_studies_listing",
        "approved_studies_detail",
    ):
        assert has_expected_dom(cf_html, kind) is False

    with pytest.raises(ValueError, match="Unknown page_kind"):
        has_expected_dom(_read_fixture("bibliography_listing.html"), "invalid_kind")


# ---------------------------------------------------------------------------
# Surname Normalisation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_name", "expected"),
    [
        ("Prof Jane Smith", "smith"),
        ("Dr. Maria O'Connor PhD", "oconnor"),
        ("Professor Sir Liam Gallagher", "gallagher"),
        ("Dame Alice Brown", "brown"),
        ("Müller, A.", "muller"),
        ("Ł Kuźma", "kuzma"),
        ("J. Smith", "smith"),
        ("Smith J", "smith"),
        ("M. Pladevall-Vila", "pladevall-vila"),
        ("van der Berg, H.", "berg"),
        ("", ""),
    ],
)
def test_normalize_surname(raw_name: str, expected: str) -> None:
    assert normalize_surname(raw_name) == expected


# ---------------------------------------------------------------------------
# ISAC / RDG / Feasibility Regex, False-Positive Rejection, & Zero-Pad Normalisation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_id", "expected_canon", "expected_base"),
    [
        ("20-177r", "20_177R", "20_177"),
        ("21/000456", "21_000456", "21_456"),
        ("21_000456R2", "21_000456R2", "21_456"),
        ("15_155A1", "15_155A1", "15_155"),
        ("22_001234V2", "22_001234V2", "22_1234"),
        ("fs-006642", "FS_006642", "FS_6642"),
    ],
)
def test_protocol_id_canonicalisation_and_zero_pad_normalisation(
    raw_id: str, expected_canon: str, expected_base: str
) -> None:
    assert canonicalize_protocol_id(raw_id) == expected_canon
    assert canonicalize_base_protocol_id(raw_id) == expected_base
    # Verify 6-digit zero-padded and unpadded base IDs converge to identical canonical_base_id
    assert canonicalize_base_protocol_id("21_000456") == canonicalize_base_protocol_id("21_456")


def test_extract_protocol_ids_positive_and_false_positive_rejection() -> None:
    text = (
        "This study was approved under CPRD ISAC protocol number 20-177r and RDG reference 21_000456. "
        "Feasibility checks were done under FS-006642. "
        "Within CPRD governance, study 19/088 was also reviewed. "
        "Unrelated approvals included NHS REC 19/1234, IRAS 21/000123, NIHR Grant 22/12345, "
        "MRC 18/0045, NCT 20_9999, ISRCTN 21_8888, PROSPERO 22_7777, and CRD 23_6666, "
        "plus CPRD mention far away from any REC 24/5555 reference; "
        "bare 17_1234 without CPRD/ISAC/RDG context must not match."
    )
    extracted = extract_protocol_ids(text)
    assert "20_177R" in extracted
    assert "21_000456" in extracted
    assert "FS_006642" in extracted
    assert "19_088" in extracted

    for false_positive in (
        "19_1234",
        "21_000123",
        "22_12345",
        "18_0045",
        "20_9999",
        "21_8888",
        "22_7777",
        "23_6666",
        "24_5555",
        "17_1234",
    ):
        assert false_positive not in extracted


def test_extract_protocol_ids_empty_and_none() -> None:
    assert extract_protocol_ids(None) == []
    assert extract_protocol_ids("") == []


# ---------------------------------------------------------------------------
# CPRD Bibliography Listing & Detail Parsing
# ---------------------------------------------------------------------------


def test_parse_bibliography_listing() -> None:
    html = _read_fixture("bibliography_listing.html")
    rows, declared_total, max_page = parse_bibliography_listing(html, base_url=CPRD_BASE_URL)
    assert declared_total == 120
    assert max_page == 2
    assert len(rows) == 2

    first = rows[0]
    assert first["bibcite_id"] == 9001
    assert first["detail_url"] == "https://www.cprd.com/bibcite/reference/9001"
    assert first["publication_year"] == "2024"
    assert first["doi"] == "10.1136/bmjopen-2023-090001"
    assert "J. Smith" in first["authors_short"]

    second = rows[1]
    assert second["bibcite_id"] == 10467
    assert second["publication_year"] == ""
    assert second["doi"] == ""
    assert second["authors_short"] == "R. Davies"


def test_parse_bibliography_detail_complete_and_minimal() -> None:
    complete_html = _read_fixture("bibliography_detail_complete.html")
    rec = parse_bibliography_detail(
        complete_html,
        "https://www.cprd.com/bibcite/reference/9001",
        extracted_utc="2026-12-21T16:50:00Z",
    )
    assert rec["bibcite_id"] == 9001
    assert rec["publication_year"] == "2024"
    assert rec["journal"] == "BMJ Open"
    assert rec["issn_isbn"] == "2044-6055"
    assert rec["pmid"] == "38001234"
    assert rec["doi"] == "10.1136/bmjopen-2023-090001"
    assert json.loads(rec["author_surnames_json"]) == ["smith", "oconnor", "muller"]
    assert json.loads(rec["protocol_ids_cprd_native_json"]) == ["20_177R"]
    assert rec["detail_fetch_status"] == "ok"

    minimal_html = _read_fixture("bibliography_detail_minimal.html")
    minimal = parse_bibliography_detail(
        minimal_html,
        "https://www.cprd.com/bibcite/reference/10467",
        extracted_utc="2026-12-21T16:50:00Z",
    )
    assert minimal["bibcite_id"] == 10467
    assert minimal["publication_year"] == ""
    assert minimal["journal"] == ""
    assert minimal["pmid"] == ""
    assert minimal["doi"] == ""
    assert json.loads(minimal["author_surnames_json"]) == ["davies"]
    assert json.loads(minimal["protocol_ids_cprd_native_json"]) == []


# ---------------------------------------------------------------------------
# CPRD Approved Studies Listing & Detail Parsing
# ---------------------------------------------------------------------------


def test_parse_approved_studies_listing() -> None:
    html = _read_fixture("approved_studies_listing.html")
    rows, declared_total, max_page = parse_approved_studies_listing(html, base_url=CPRD_BASE_URL)
    assert declared_total == 85
    assert max_page == 1
    assert len(rows) == 3
    assert [r["study_slug"] for r in rows] == [
        "statin-safety-cohort",
        "legacy-diabetes-study",
        "asthma-feasibility-check",
    ]
    assert [r["approval_date_iso"] for r in rows] == [
        "2021-03-15",
        "2015-07-14",
        "2026-05-02",
    ]


def test_parse_approved_studies_detail_protocol_2015_and_feasibility() -> None:
    proto = parse_approved_studies_detail(
        _read_fixture("approved_studies_detail_protocol.html"),
        "https://www.cprd.com/approved-studies/statin-safety-cohort",
        extracted_utc="2026-12-21T16:50:00Z",
    )
    assert proto["study_type"] == "Protocol"
    assert proto["study_reference_id"] == "21_000456"
    assert proto["canonical_base_id"] == "21_456"
    assert proto["approval_date_iso"] == "2021-03-15"
    assert proto["approval_year"] == "2021"
    assert "All-cause mortality" in proto["health_outcomes"]
    assert proto["chief_investigator"] == "Prof Jane Smith"
    assert proto["corresponding_applicant"] == "Dr Maria O'Connor"
    assert json.loads(proto["investigator_surnames_json"]) == ["smith", "oconnor"]
    assert json.loads(proto["institutions_json"]) == [
        "University of Oxford",
        "University of Birmingham",
    ]
    assert proto["linkages"] == "HES Admitted Patient Care; ONS Death Registration Data"

    legacy_2015 = parse_approved_studies_detail(
        _read_fixture("approved_studies_detail_2015_no_outcomes.html"),
        "https://www.cprd.com/approved-studies/legacy-diabetes-study",
    )
    assert legacy_2015["study_type"] == "Protocol"
    assert legacy_2015["study_reference_id"] == "15_155"
    assert legacy_2015["approval_year"] == "2015"
    assert legacy_2015["health_outcomes"] == ""

    feasibility = parse_approved_studies_detail(
        _read_fixture("approved_studies_detail_feasibility.html"),
        "https://www.cprd.com/approved-studies/asthma-feasibility-check",
    )
    assert feasibility["study_type"] == "Feasibility Study"
    assert feasibility["study_reference_id"] == "FS_006642"
    assert feasibility["canonical_base_id"] == "FS_6642"
    assert feasibility["approval_year"] == "2026"


# ---------------------------------------------------------------------------
# Sample XML Fixture Validity (PubMed & Europe PMC OA)
# ---------------------------------------------------------------------------


def test_xml_fixtures_well_formed_and_contain_expected_sections() -> None:
    pm_root = ET.fromstring(_read_fixture("pubmed_efetch_sample.xml"))
    pm_ids = [el.text for el in pm_root.findall(".//ArticleId") if el.text]
    assert "PMC9876543" in pm_ids
    methods_nodes = [
        el.text for el in pm_root.findall(".//AbstractText") if el.attrib.get("Label") == "METHODS"
    ]
    assert len(methods_nodes) == 1
    assert extract_protocol_ids(methods_nodes[0]) == ["21_000456"]

    epmc_root = ET.fromstring(_read_fixture("epmc_fulltext_sample.xml"))
    ethics_sec = epmc_root.find(".//sec[@sec-type='ethics-statement']")
    assert ethics_sec is not None
    ethics_text = "".join(ethics_sec.itertext())
    # Ethics section contains ISAC 20_177R plus REC/IRAS/NIHR false-positive traps
    assert extract_protocol_ids(ethics_text) == ["20_177R"]
