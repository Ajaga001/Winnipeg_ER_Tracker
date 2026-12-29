from pathlib import Path
from unittest import mock

import pytest
from playwright.sync_api import sync_playwright

import scrape_wait_times as scraper
from scrape_wait_times import (
    SourceBlockedError,
    block_third_party,
    build_hospital_record,
    is_wait_capped,
    load_table,
    parse_patient_count,
    parse_rows,
    parse_wait_minutes,
)

FIXTURE = Path(__file__).parent / "fixtures" / "emergency_table.html"


@pytest.mark.parametrize(
    ("raw", "minutes"),
    [
        ("15 hrs", 900),
        ("14.75 hrs", 885),
        ("3.5 hrs", 210),
        ("2h 15m", 135),
        ("45m", 45),
        ("90", 90),
        ("n/a", None),
        ("Closed", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_wait_minutes(raw, minutes):
    assert parse_wait_minutes(raw) == minutes


@pytest.mark.parametrize(
    ("raw", "count"), [("58", 58), ("12 patients", 12), ("--", None), (None, None)]
)
def test_parse_patient_count(raw, count):
    assert parse_patient_count(raw) == count


@pytest.mark.parametrize(
    ("minutes", "capped"), [(900, True), (885, False), (0, False), (None, False)]
)
def test_is_wait_capped(minutes, capped):
    assert is_wait_capped(minutes) is capped


def test_build_hospital_record_keeps_raw_value_and_flags_cap():
    record = build_hospital_record(
        ["Grace Hospital", "16", "54", "15 hrs"], "emergency"
    )

    assert record == {
        "hospital_name": "Grace Hospital",
        "facility_type": "emergency",
        "raw_wait_time": "15 hrs",
        "wait_time_minutes": 900,
        "wait_capped": True,
        "patients_waiting": 16,
    }


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://wrha.mb.ca/wait-times/emergency/", True),
        ("https://static.wrha.mb.ca/app.js", True),
        ("https://googleads.g.doubleclick.net/pagead", False),
        ("https://notwrha.mb.ca/x.js", False),
    ],
)
def test_block_third_party_only_lets_wrha_through(url, allowed):
    route = mock.Mock()
    route.request.url = url

    block_third_party(route)

    assert route.continue_.called is allowed
    assert route.abort.called is not allowed


def test_refused_visit_raises_at_once_without_retrying():
    page = mock.Mock()
    page.goto.return_value.status = 403
    page.title.return_value = "Just a moment..."

    with pytest.raises(SourceBlockedError, match="HTTP 403"):
        load_table(page, "https://wrha.mb.ca/wait-times/emergency/")

    page.goto.assert_called_once()
    page.wait_for_selector.assert_not_called()


def test_refusal_is_reported_and_skips_the_remaining_pages():
    refusal = SourceBlockedError("Site refused the visit (HTTP 403)")
    with (
        mock.patch.object(scraper, "sync_playwright"),
        mock.patch.object(
            scraper, "scrape_source", side_effect=refusal
        ) as scrape_source,
    ):
        snapshot = scraper.scrape_wait_times()

    first_url = scraper.SOURCES[0][1]
    scrape_source.assert_called_once()
    assert snapshot["blocked_sources"] == [first_url]
    assert list(snapshot["source_errors"]) == [first_url]


def test_parse_rows_reads_saved_page_and_skips_malformed_rows():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(FIXTURE.read_text(encoding="utf-8"))
        records = parse_rows(page, "emergency")
        browser.close()

    assert [record["hospital_name"] for record in records] == [
        "St. Boniface Hospital",
        "Health Sciences Centre - Children's",
    ]
    assert records[0]["wait_capped"] is True
    assert records[1]["wait_time_minutes"] == 210
