from unittest import mock

import pytest

import scheduler

SCRAPED_AT = "2026-11-06T00:00:00+00:00"
GRACE = {
    "hospital_name": "Grace Hospital",
    "facility_type": "emergency",
    "raw_wait_time": "15 hrs",
    "wait_time_minutes": 900,
    "wait_capped": True,
    "patients_waiting": 3,
}


@pytest.fixture(autouse=True)
def hospital_cache(monkeypatch):
    monkeypatch.setattr(
        scheduler,
        "_hospital_cache",
        {
            "Health Sciences Centre - Adult Emergency": 1,
            "Grace Hospital": 3,
            "Concordia Hospital": 5,
            "Pan Am Clinic Urgent Care": 8,
        },
    )
    monkeypatch.setattr(scheduler, "_active_hospital_ids", {1, 3, 5})


def test_alias_resolves_to_canonical_hospital_without_a_stub():
    client = mock.Mock()

    hospital_id = scheduler.get_hospital_id(client, "Health Sciences Centre - Adult", "emergency")

    assert hospital_id == 1
    client.table.assert_not_called()


def test_unknown_hospital_gets_a_stub_with_the_scraped_type():
    client = mock.Mock()
    insert = client.table.return_value.insert
    insert.return_value.execute.return_value.data = [{"id": 9}]

    hospital_id = scheduler.get_hospital_id(client, "New Urgent Care", "urgent_care")

    assert hospital_id == 9
    assert insert.call_args.args[0]["type"] == "urgent_care"
    assert 9 in scheduler._active_hospital_ids


def test_build_rows_flags_missing_active_sites_only():
    rows = {row["hospital_id"]: row for row in scheduler.build_rows(mock.Mock(), SCRAPED_AT, [GRACE])}

    assert rows[3]["scrape_status"] == "ok" and rows[3]["wait_capped"] is True
    assert rows[1]["scrape_status"] == "no_data"
    assert rows[5]["scrape_status"] == "no_data"
    assert 8 not in rows, "retired sites must not get sentinel rows"


@pytest.mark.parametrize(
    ("status", "expected"),
    [("success", 0), ("partial", 1), ("failed", 1)],
)
def test_only_a_full_success_exits_zero(status, expected):
    assert scheduler.exit_code(scheduler.CycleResult(status)) == expected


def run_once_with(snapshot):
    """Runs one cycle on a canned scrape; returns the exit code and the scrape_runs row."""
    client = mock.Mock()
    with (
        mock.patch.object(scheduler, "scrape_wait_times", return_value=snapshot),
        mock.patch.object(scheduler, "get_supabase_client", return_value=client),
    ):
        code = scheduler.exit_code(scheduler.run_scrape_and_store())

    client.table.assert_called_once_with("scrape_runs")
    return code, client.table.return_value.insert.call_args.args[0]


def test_timeout_is_recorded_as_failed_and_exits_one():
    snapshot = {
        "scraped_at": SCRAPED_AT,
        "hospitals": [],
        "source_errors": {"url": "timeout"},
    }

    code, run = run_once_with(snapshot)

    assert code == 1
    assert run["status"] == "failed"
    assert not run["error"].startswith("Blocked:")


def test_bot_check_refusal_is_recorded_as_failed_and_exits_zero():
    snapshot = {
        "scraped_at": SCRAPED_AT,
        "hospitals": [],
        "source_errors": {"url": "Site refused the visit (HTTP 403)"},
        "blocked_sources": ["url"],
    }

    code, run = run_once_with(snapshot)

    assert code == 0
    assert run["status"] == "failed"
    assert run["error"].startswith("Blocked:")


def test_refusal_mixed_with_a_timeout_still_exits_one():
    snapshot = {
        "scraped_at": SCRAPED_AT,
        "hospitals": [],
        "source_errors": {"a": "Site refused the visit (HTTP 403)", "b": "timeout"},
        "blocked_sources": ["a"],
    }

    code, run = run_once_with(snapshot)

    assert code == 1
    assert not run["error"].startswith("Blocked:")
