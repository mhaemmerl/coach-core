import json
from datetime import date
from datetime import time as _time
from pathlib import Path

import httpx
import pytest

from coach.config import Settings
from coach.icu import IcuDataSource, IcuError
from coach.models import Sport

FIXTURES = Path(__file__).parent / "fixtures"
SETTINGS = Settings(api_key="test-key", athlete_id="i1", base_url="https://intervals.icu/api/v1")


def test_activities_parse_from_the_recorded_fixture(httpx_mock):
    body = json.loads((FIXTURES / "activities.json").read_text())
    httpx_mock.add_response(json=body)
    acts = IcuDataSource(SETTINGS).get_activities(date(2026, 6, 1), date(2026, 9, 5))
    assert acts, "recorded fixture contained no activities"
    a = acts[0]
    assert isinstance(a.date, date)
    assert a.sport in (Sport.BIKE, Sport.RUN, Sport.OTHER)
    assert a.moving_time_s >= 0
    assert a.id


def test_auth_uses_literal_API_KEY_username(httpx_mock):
    httpx_mock.add_response(json=[])
    IcuDataSource(SETTINGS).get_activities(date(2026, 9, 1), date(2026, 9, 5))
    req = httpx_mock.get_request()
    import base64
    scheme, _, token = req.headers["authorization"].partition(" ")
    assert scheme == "Basic"
    assert base64.b64decode(token).decode() == "API_KEY:test-key"


def test_events_parse_from_the_recorded_fixture(httpx_mock):
    body = json.loads((FIXTURES / "events.json").read_text())
    httpx_mock.add_response(json=body)
    events = IcuDataSource(SETTINGS).get_events(date(2026, 9, 5), date(2026, 9, 26))
    for e in events:
        assert isinstance(e.date, date)
        assert e.id


def test_create_event_posts_expected_payload_and_returns_id(httpx_mock):
    httpx_mock.add_response(json={"id": 555})
    new_id = IcuDataSource(SETTINGS).create_event(
        day=date(2026, 9, 8), sport=Sport.RUN, name="Easy 45",
        description="Main\n- 45m 65-75%", moving_time_s=2700)
    assert new_id == "555"
    sent = json.loads(httpx_mock.get_request().content)
    assert sent["category"] == "WORKOUT"
    assert sent["type"] == "Run"
    assert sent["start_date_local"] == "2026-09-08T00:00:00"
    assert sent["description"] == "Main\n- 45m 65-75%"


def test_http_error_is_wrapped_in_IcuError(httpx_mock):
    httpx_mock.add_response(status_code=500)
    with pytest.raises(IcuError, match="500"):
        IcuDataSource(SETTINGS).get_activities(date(2026, 9, 1), date(2026, 9, 5))


def test_401_gives_an_actionable_message(httpx_mock):
    httpx_mock.add_response(status_code=401)
    with pytest.raises(IcuError, match="API_KEY"):
        IcuDataSource(SETTINGS).get_activities(date(2026, 9, 1), date(2026, 9, 5))


def test_get_zones_reads_ftp_and_max_hr_and_run_lthr_from_the_recorded_fixture(httpx_mock):
    body = json.loads((FIXTURES / "athlete.json").read_text())
    httpx_mock.add_response(json=body)
    zones = IcuDataSource(SETTINGS).get_zones()
    assert zones.ftp_w == 200
    assert zones.max_hr == 190
    assert zones.run_lthr == 170
    # the fixture leaves the run threshold pace unset
    assert zones.threshold_pace_s_per_km is None


def test_get_zones_converts_a_synthetic_run_threshold_pace_from_mps_to_s_per_km(httpx_mock):
    body = json.loads((FIXTURES / "athlete.json").read_text())
    body = dict(body)
    body["sportSettings"] = [
        dict(s, threshold_pace=3.333) if "Run" in s.get("types", []) else s
        for s in body["sportSettings"]
    ]
    httpx_mock.add_response(json=body)
    zones = IcuDataSource(SETTINGS).get_zones()
    assert zones.threshold_pace_s_per_km == pytest.approx(300.0, abs=0.1)


def test_get_zones_handles_missing_sport_settings_without_raising(httpx_mock):
    httpx_mock.add_response(json={"id": "i1"})
    zones = IcuDataSource(SETTINGS).get_zones()
    assert zones.ftp_w is None
    assert zones.threshold_pace_s_per_km is None
    assert zones.max_hr is None
    assert zones.run_lthr is None


def test_event_parse_synthetic_payload_with_all_fields(httpx_mock):
    """Test parsing a plausible event payload with all expected fields."""
    synthetic_event = {
        "id": 42,
        "start_date_local": "2026-09-10T06:00:00",
        "type": "Run",
        "name": "Test Workout",
        "description": "A test\nWorkout",
        "moving_time": 1800,
    }
    httpx_mock.add_response(json=[synthetic_event])
    events = IcuDataSource(SETTINGS).get_events(date(2026, 9, 5), date(2026, 9, 26))
    assert len(events) == 1
    e = events[0]
    assert e.id == "42"
    assert e.date == date(2026, 9, 10)
    assert e.sport == Sport.RUN
    assert e.name == "Test Workout"
    assert e.description == "A test\nWorkout"
    assert e.moving_time_s == 1800


# --- one malformed athlete-owned event must not block the whole job -------

GOOD_EVENT = {
    "id": 42, "start_date_local": "2026-09-10T06:00:00", "type": "Run",
    "name": "Test Workout", "description": "A test", "moving_time": 1800,
}


def test_an_event_missing_an_id_is_skipped_not_fatal(httpx_mock):
    """_parse_event is applied to EVERY event in the window — notes, races and
    anything the athlete created by hand, none of which are ledger-owned and
    none of which affect the diff. A single one missing 'id' used to abort the
    entire weekly run, so one malformed athlete-owned event blocked the job
    permanently."""
    bad = {"start_date_local": "2026-09-10T06:00:00", "type": "Run",
           "name": "No ID Event"}
    httpx_mock.add_response(json=[bad, GOOD_EVENT])
    client = IcuDataSource(SETTINGS)
    events = client.get_events(date(2026, 9, 5), date(2026, 9, 26))
    assert [e.id for e in events] == ["42"]
    assert client.skipped_events == 1


def test_an_event_with_an_unparseable_date_is_skipped_not_fatal(httpx_mock):
    """An unparseable start_date_local used to escape as a raw ValueError —
    not an IcuError — so it was not even one of the exception types the
    fail-closed weekly run knew how to report."""
    bad = {"id": 7, "start_date_local": "not-a-date", "type": "Run", "name": "Note"}
    httpx_mock.add_response(json=[bad, GOOD_EVENT])
    client = IcuDataSource(SETTINGS)
    events = client.get_events(date(2026, 9, 5), date(2026, 9, 26))
    assert [e.id for e in events] == ["42"]
    assert client.skipped_events == 1


def test_an_event_that_is_not_an_object_is_skipped(httpx_mock):
    httpx_mock.add_response(json=["a bare string", GOOD_EVENT, 17])
    client = IcuDataSource(SETTINGS)
    events = client.get_events(date(2026, 9, 5), date(2026, 9, 26))
    assert [e.id for e in events] == ["42"]
    assert client.skipped_events == 2


def test_the_skipped_count_resets_between_calls(httpx_mock):
    """The count must describe the latest window only — a stale count would
    keep reporting a schema problem that has already gone away."""
    bad = {"start_date_local": "2026-09-10T06:00:00", "name": "No ID"}
    httpx_mock.add_response(json=[bad])
    httpx_mock.add_response(json=[GOOD_EVENT])
    client = IcuDataSource(SETTINGS)
    client.get_events(date(2026, 9, 5), date(2026, 9, 26))
    assert client.skipped_events == 1
    client.get_events(date(2026, 9, 5), date(2026, 9, 26))
    assert client.skipped_events == 0


def test_a_new_client_reports_zero_skipped_events():
    assert IcuDataSource(SETTINGS).skipped_events == 0


def test_an_unparseable_activity_date_is_an_icuerror_not_a_valueerror(httpx_mock):
    """Activities are not skipped — a malformed one there is a real problem —
    but it must surface as IcuError so the weekly run reports it cleanly
    instead of crashing on an uncaught ValueError."""
    httpx_mock.add_response(json=[{"id": "a1", "start_date_local": "13-13-13",
                                   "type": "Run", "moving_time": 60}])
    with pytest.raises(IcuError, match="Unparseable date"):
        IcuDataSource(SETTINGS).get_activities(date(2026, 9, 1), date(2026, 9, 5))


def test_malformed_json_in_2xx_response_wrapped_in_icuerror(httpx_mock):
    """Test that malformed JSON body in a 2xx response is wrapped in IcuError."""
    httpx_mock.add_response(status_code=200, content=b"not valid json{")
    with pytest.raises(IcuError):
        IcuDataSource(SETTINGS).get_activities(date(2026, 9, 1), date(2026, 9, 5))


def test_create_event_sends_the_start_time_when_given(httpx_mock):
    httpx_mock.add_response(json={"id": 900})
    IcuDataSource(SETTINGS).create_event(
        day=date(2026, 9, 8), sport=Sport.RUN, name="Easy",
        description="Main\n- 45m 5:45-6:15/km Pace", moving_time_s=2700,
        start_time=_time(7, 30))
    sent = json.loads(httpx_mock.get_request().content)
    assert sent["start_date_local"] == "2026-09-08T07:30:00"


def test_create_event_defaults_to_midnight_without_a_start_time(httpx_mock):
    httpx_mock.add_response(json={"id": 901})
    IcuDataSource(SETTINGS).create_event(
        day=date(2026, 9, 8), sport=Sport.RUN, name="Easy",
        description="Main\n- 45m 5:45-6:15/km Pace", moving_time_s=2700)
    sent = json.loads(httpx_mock.get_request().content)
    assert sent["start_date_local"] == "2026-09-08T00:00:00"


def test_parse_event_reads_back_a_start_time():
    payload = {"id": "42", "start_date_local": "2026-09-08T07:30:00",
               "type": "Run", "name": "Easy", "description": "Main\n- 45m 60%",
               "moving_time": 2700}
    e = IcuDataSource._parse_event(payload)
    assert e.date == date(2026, 9, 8)
    assert e.start_time == _time(7, 30)


def test_parse_event_treats_midnight_as_no_start_time():
    payload = {"id": "43", "start_date_local": "2026-09-08T00:00:00",
               "type": "Run", "name": "Easy", "description": "", "moving_time": 0}
    assert IcuDataSource._parse_event(payload).start_time is None


@pytest.mark.live
def test_live_smoke():
    acts = IcuDataSource(Settings.load()).get_activities(date(2026, 8, 1), date.today())
    assert isinstance(acts, list)
