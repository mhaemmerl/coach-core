"""TrainingDataSource is the seam a second backend would implement.

There is no second backend today: Strava's API agreement bars both AI use of
the data and showing one user's data to another, and Garmin's Training API is
closed to new applicants. The protocol exists so the engine stays testable
without a network, and so the .ics feed or a future Garmin partnership can be
reached without a rewrite.

``TrainingDataSource`` is decorated ``@runtime_checkable`` so these tests can
assert real conformance with ``isinstance(obj, TrainingDataSource)`` instead
of a bare type annotation (which Python never checks) or a hand-rolled
``hasattr``/``callable`` loop. Note what ``isinstance`` against a
``@runtime_checkable`` Protocol actually verifies: that the six named
methods are *present* on the object. It does not check their signatures
(parameter names, types, or arity) or return types — a class with all six
methods but the wrong signature on one of them would still satisfy this
check. It is a presence check, not a full structural-typing check.
"""
from datetime import date, time

from coach.config import Settings
from coach.datasource import TrainingDataSource
from coach.icu import IcuDataSource
from coach.models import Activity, PlannedEvent, Sport, Zones


class FakeDataSource:
    """A complete in-memory implementation, by structural typing alone."""

    def __init__(self) -> None:
        self.skipped_events = 0
        self.deleted: list[str] = []

    def get_activities(self, oldest: date, newest: date) -> list[Activity]:
        return [Activity(id="a1", date=oldest, sport=Sport.RUN, moving_time_s=1800,
                         distance_m=5000.0, training_load=40, average_hr=150,
                         average_power_w=None)]

    def get_events(self, oldest: date, newest: date) -> list[PlannedEvent]:
        return []

    def get_zones(self) -> Zones:
        return Zones(ftp_w=250, threshold_pace_s_per_km=None, max_hr=196, run_lthr=178)

    def create_event(self, day: date, sport: Sport, name: str, description: str,
                     moving_time_s: int | None, start_time: time | None = None) -> str:
        return "new-1"

    def update_event(self, event_id: str, day: date, sport: Sport, name: str,
                     description: str, moving_time_s: int | None,
                     start_time: time | None = None) -> None:
        return None

    def delete_event(self, event_id: str) -> None:
        self.deleted.append(event_id)


class Incomplete:
    """Missing ``delete_event`` — must NOT satisfy the protocol.

    Proves the ``isinstance`` checks above have teeth: without this test, a
    class that dropped one of the six methods would still pass every other
    assertion in this file.
    """

    def get_activities(self, oldest: date, newest: date) -> list[Activity]:
        return []

    def get_events(self, oldest: date, newest: date) -> list[PlannedEvent]:
        return []

    def get_zones(self) -> Zones:
        return Zones(ftp_w=250, threshold_pace_s_per_km=None, max_hr=196, run_lthr=178)

    def create_event(self, day: date, sport: Sport, name: str, description: str,
                     moving_time_s: int | None, start_time: time | None = None) -> str:
        return "new-1"

    def update_event(self, event_id: str, day: date, sport: Sport, name: str,
                     description: str, moving_time_s: int | None,
                     start_time: time | None = None) -> None:
        return None

    # delete_event intentionally omitted.


def test_fake_satisfies_the_protocol_at_runtime():
    source: TrainingDataSource = FakeDataSource()
    assert isinstance(source, TrainingDataSource)
    assert source.get_zones().ftp_w == 250
    assert source.create_event(date(2026, 9, 8), Sport.RUN, "n", "d", 1800) == "new-1"


def test_icu_data_source_satisfies_the_protocol():
    settings = Settings(api_key="test-key", athlete_id="i1",
                        base_url="https://intervals.icu/api/v1")
    source = IcuDataSource(settings)
    assert isinstance(source, TrainingDataSource)


def test_incomplete_class_does_not_satisfy_the_protocol():
    assert not isinstance(Incomplete(), TrainingDataSource)
