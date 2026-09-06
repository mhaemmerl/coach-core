"""TrainingDataSource is the seam a second backend would implement.

There is no second backend today: Strava's API agreement bars both AI use of
the data and showing one user's data to another, and Garmin's Training API is
closed to new applicants. The protocol exists so the engine stays testable
without a network, and so the .ics feed or a future Garmin partnership can be
reached without a rewrite.
"""
from datetime import date, time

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


def test_fake_satisfies_the_protocol_at_runtime():
    source: TrainingDataSource = FakeDataSource()
    assert source.get_zones().ftp_w == 250
    assert source.create_event(date(2026, 9, 8), Sport.RUN, "n", "d", 1800) == "new-1"


def test_icu_data_source_satisfies_the_protocol():
    assert isinstance(IcuDataSource, type)
    for name in ("get_activities", "get_events", "get_zones",
                 "create_event", "update_event", "delete_event"):
        assert callable(getattr(IcuDataSource, name)), name
