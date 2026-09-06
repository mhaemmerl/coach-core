"""Domain types shared across the coach pipeline.

These are deliberately independent of intervals.icu's JSON shape. Only
``coach.icu`` knows how to map between the two, so a hub change touches
one module.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time
from enum import Enum


class Sport(Enum):
    BIKE = "BIKE"
    RUN = "RUN"
    OTHER = "OTHER"

    @classmethod
    def from_icu(cls, icu_type: str | None) -> "Sport":
        match icu_type:
            case "Ride" | "VirtualRide" | "GravelRide" | "MountainBikeRide":
                return cls.BIKE
            case "Run" | "VirtualRun" | "TrailRun":
                return cls.RUN
            case _:
                return cls.OTHER

    def to_icu(self) -> str:
        return {Sport.BIKE: "Ride", Sport.RUN: "Run", Sport.OTHER: "Other"}[self]


class Intensity(Enum):
    REST = "REST"
    RECOVERY = "RECOVERY"
    ENDURANCE = "ENDURANCE"
    TEMPO = "TEMPO"
    THRESHOLD = "THRESHOLD"
    VO2MAX = "VO2MAX"
    LONG = "LONG"

    @property
    def is_hard(self) -> bool:
        return self in _HARD_INTENSITIES


_HARD_INTENSITIES = frozenset(
    {Intensity.TEMPO, Intensity.THRESHOLD, Intensity.VO2MAX, Intensity.LONG}
)


@dataclass(frozen=True)
class Step:
    """One workout step. ``duration_s`` is required; ``distance_m`` is optional
    and supplementary (never set alone)."""
    duration_s: int | None
    distance_m: int | None
    target: str          # "65-75%", "200-220w", "4:58/km Pace", "80-88% LTHR"
    cadence: int | None


@dataclass(frozen=True)
class Block:
    label: str           # "Warmup" | "Main" | "Cooldown"
    repeat: int
    steps: tuple[Step, ...]

    @property
    def duration_s(self) -> int:
        return self.repeat * sum(s.duration_s or 0 for s in self.steps)


@dataclass(frozen=True)
class Session:
    date: date
    sport: Sport
    name: str
    intensity: Intensity
    blocks: tuple[Block, ...]
    notes: str
    start_time: time | None = None

    @property
    def duration_s(self) -> int:
        return sum(b.duration_s for b in self.blocks)


@dataclass(frozen=True)
class WeekPlan:
    sessions: tuple[Session, ...]

    @property
    def total_duration_s(self) -> int:
        return sum(s.duration_s for s in self.sessions)


@dataclass(frozen=True)
class Activity:
    """A completed activity."""
    id: str
    date: date
    sport: Sport
    moving_time_s: int
    distance_m: float | None
    training_load: int | None
    average_hr: int | None
    average_power_w: int | None


@dataclass(frozen=True)
class PlannedEvent:
    """A calendar event that already exists in the hub."""
    id: str
    date: date
    sport: Sport
    name: str
    description: str
    moving_time_s: int | None
    start_time: time | None = None


@dataclass(frozen=True)
class Zones:
    ftp_w: int | None
    threshold_pace_s_per_km: float | None
    max_hr: int | None
    run_lthr: int | None = None


@dataclass(frozen=True)
class TrainingState:
    today: date
    zones: Zones
    ctl: float | None
    atl: float | None
    form: float | None
    weekly_duration_s: tuple[int, ...]      # last 4 complete weeks, oldest first
    bike_hours_28d: float
    run_km_28d: float
    longest_run_km_28d: float
    recent_activities: tuple[Activity, ...]
