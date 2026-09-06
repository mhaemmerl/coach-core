"""The synthetic fixtures must reproduce the real API's field-level quirks.

Recorded in docs/api-notes.md: power is present only on rides, distance is
null for non-distance activity types, ids are strings, and start_date_local
is a naive local wall-clock datetime.
"""
import json
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def _activities():
    return json.loads((FIXTURES / "activities.json").read_text())


def test_activities_fixture_is_non_empty():
    assert len(_activities()) >= 40


def test_activity_ids_are_strings():
    assert all(isinstance(a["id"], str) for a in _activities())


def test_start_date_local_is_naive():
    for a in _activities():
        assert "Z" not in a["start_date_local"]
        assert "+" not in a["start_date_local"]


def test_power_is_present_only_for_rides():
    for a in _activities():
        if a["type"] == "Ride":
            assert isinstance(a["icu_average_watts"], int)
        else:
            assert a["icu_average_watts"] is None


def test_distance_is_null_for_workout_type():
    workouts = [a for a in _activities() if a["type"] == "Workout"]
    assert workouts, "fixture must contain at least one non-distance activity"
    assert all(a["distance"] is None for a in workouts)


def test_training_load_is_sometimes_null():
    loads = [a["icu_training_load"] for a in _activities()]
    assert any(v is None for v in loads)
    assert any(isinstance(v, int) for v in loads)


def test_athlete_fixture_has_sport_settings_for_ride_and_run():
    athlete = json.loads((FIXTURES / "athlete.json").read_text())
    types = [entry.get("types") for entry in athlete["sportSettings"]]
    assert any("Ride" in t for t in types)
    assert any("Run" in t for t in types)


def test_events_fixture_is_a_list():
    assert isinstance(json.loads((FIXTURES / "events.json").read_text()), list)


def test_no_personal_data_in_fixtures():
    banned = ("Redacted", "redacted", "redacted", "Example City")
    for name in ("activities.json", "athlete.json", "events.json"):
        text = (FIXTURES / name).read_text()
        for token in banned:
            assert token not in text, f"{token} found in {name}"
