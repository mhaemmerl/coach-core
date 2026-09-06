from datetime import date
from coach.models import (
    Sport, Intensity, Step, Block, Session, WeekPlan,
    Activity, PlannedEvent, Zones, TrainingState,
)


def test_sport_parses_intervals_icu_type_names():
    assert Sport.from_icu("Ride") is Sport.BIKE
    assert Sport.from_icu("VirtualRide") is Sport.BIKE
    assert Sport.from_icu("Run") is Sport.RUN
    assert Sport.from_icu("Swim") is Sport.OTHER


def test_sport_renders_back_to_icu_type():
    assert Sport.BIKE.to_icu() == "Ride"
    assert Sport.RUN.to_icu() == "Run"


def test_session_is_frozen():
    s = Session(
        date=date(2026, 9, 8), sport=Sport.RUN, name="Easy",
        intensity=Intensity.ENDURANCE,
        blocks=(Block(label="Main", repeat=1,
                      steps=(Step(duration_s=1800, distance_m=None,
                                  target="65-75%", cadence=None),)),),
        notes="",
    )
    import dataclasses, pytest
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.name = "changed"


def test_week_plan_total_duration_sums_all_steps_including_repeats():
    block = Block(label="Main", repeat=4,
                  steps=(Step(duration_s=480, distance_m=None, target="95-105%", cadence=90),
                         Step(duration_s=240, distance_m=None, target="55%", cadence=None)))
    session = Session(date=date(2026, 9, 8), sport=Sport.BIKE, name="Threshold",
                      intensity=Intensity.THRESHOLD, blocks=(block,), notes="")
    assert session.duration_s == 4 * (480 + 240)
    assert WeekPlan(sessions=(session,)).total_duration_s == 2880


def test_intensity_hard_set_matches_spec():
    assert Intensity.THRESHOLD.is_hard is True
    assert Intensity.VO2MAX.is_hard is True
    assert Intensity.LONG.is_hard is True
    assert Intensity.TEMPO.is_hard is True
    assert Intensity.ENDURANCE.is_hard is False
    assert Intensity.RECOVERY.is_hard is False
    assert Intensity.REST.is_hard is False


# --- M8: Activity.id is carried but never read ----------------------------

def test_nothing_in_src_reads_activity_id():
    """`Activity.id` is populated by `coach.icu` and never consumed. Keeping
    the field is fine — it is cheap, natural, and useful for debugging — but
    it is set as `str(_first(...))`, which yields the literal string "None"
    when the key is absent. This test pins the fact that no behaviour depends
    on that, so the field stays inert rather than quietly load-bearing.
    """
    import re
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "src" / "coach"
    readers = []
    for path in sorted(src.glob("*.py")):
        for lineno, line in enumerate(path.read_text().splitlines(), 1):
            code = line.split("#", 1)[0]
            # `a.id` / `activity.id` style reads on an Activity-shaped name.
            if re.search(r"\b(a|act|activity|activities\[\d+\])\.id\b", code):
                readers.append(f"{path.name}:{lineno}: {line.strip()}")
    assert readers == [], (
        "something now reads Activity.id — it may be exposed to the str(None) "
        "fallback in coach.icu._parse_activity:\n" + "\n".join(readers))


def test_an_activity_with_a_missing_id_is_still_constructible():
    """Documents the actual behaviour rather than asserting it is desirable:
    a missing id becomes the string "None", which is harmless only because
    nothing reads it (see the test above)."""
    from coach.icu import IcuDataSource
    a = IcuDataSource._parse_activity({"start_date_local": "2026-09-02T17:48:17",
                                   "type": "Run", "moving_time": 3600})
    assert a.id == "None"
    assert a.date == date(2026, 9, 2)
