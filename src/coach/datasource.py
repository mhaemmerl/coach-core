"""The training-data port.

Everything the engine needs from a training platform, and nothing more. One
implementation exists — ``coach.icu.IcuDataSource``. The protocol is here so
that the engine can be exercised without a network, and so a second backend
can be added without touching the planner, validator or writer.

Deliberately narrow: six methods, all in terms of ``coach.models`` types
rather than any platform's JSON shape.
"""
from __future__ import annotations

from datetime import date, time
from typing import Protocol, runtime_checkable

from coach.models import Activity, PlannedEvent, Sport, Zones


@runtime_checkable
class TrainingDataSource(Protocol):
    def get_activities(self, oldest: date, newest: date) -> list[Activity]: ...

    def get_events(self, oldest: date, newest: date) -> list[PlannedEvent]: ...

    def get_zones(self) -> Zones: ...

    def create_event(self, day: date, sport: Sport, name: str, description: str,
                     moving_time_s: int | None,
                     start_time: time | None = None) -> str: ...

    def update_event(self, event_id: str, day: date, sport: Sport, name: str,
                     description: str, moving_time_s: int | None,
                     start_time: time | None = None) -> None: ...

    def delete_event(self, event_id: str) -> None: ...
