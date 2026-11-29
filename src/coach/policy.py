from __future__ import annotations

from datetime import date, time
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from coach.models import Sport

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday",
            "friday", "saturday", "sunday"]


class PolicyError(ValueError):
    pass


class Athlete(BaseModel):
    sport_priority_primary: Sport
    sport_priority_secondary: Sport
    bike_indoor_ok: bool
    long_run_day: str
    quality_run_days: list[str]
    run_target_type: str
    equipment_power_meter: bool
    equipment_trainer_erg_only: bool = False

    @field_validator("run_target_type")
    @classmethod
    def _known_run_target_type(cls, v: str) -> str:
        if v not in {"pace", "hr"}:
            raise ValueError("run_target_type must be 'pace' or 'hr'")
        return v

    @classmethod
    def from_yaml(cls, d: dict) -> "Athlete":
        return cls(
            sport_priority_primary=Sport(d["sport_priority"]["primary"]),
            sport_priority_secondary=Sport(d["sport_priority"]["secondary"]),
            bike_indoor_ok=d["session_preferences"]["bike_indoor_ok"],
            long_run_day=d["session_preferences"]["long_run_day"],
            quality_run_days=d["session_preferences"]["quality_run_days"],
            run_target_type=d["session_preferences"]["run_target_type"],
            equipment_power_meter=d["equipment"]["power_meter"],
            equipment_trainer_erg_only=bool(d["equipment"].get("trainer_erg_only", False)),
        )


class Race(BaseModel):
    name: str
    date: date
    sport: Sport
    priority: str
    notes: str = ""


class Goals(BaseModel):
    races: list[Race] = Field(min_length=1)

    def next_race(self, today: date) -> Race | None:
        future = sorted((r for r in self.races if r.date >= today), key=lambda r: r.date)
        return future[0] if future else None


class DayAvailability(BaseModel):
    available: bool
    max_minutes: int = Field(ge=0)
    indoor_ok: bool


class Scheduling(BaseModel):
    """When sessions are placed during the day.

    All times are naive local wall-clock in ``timezone``. Nothing here is
    timezone-aware; conversion happens only when rendering iCalendar.
    """
    timezone: str
    morning_earliest: time
    morning_must_end_by: time
    morning_max_minutes: int = Field(gt=0)
    evening_earliest: time
    evening_must_end_by: time
    weekend_start: time
    weekend_days: list[str]
    same_day_gap_minutes: int = Field(ge=0)

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone {v!r}") from exc
        return v

    @field_validator("weekend_days")
    @classmethod
    def _known_weekend_days(cls, v: list[str]) -> list[str]:
        for day in v:
            if day not in WEEKDAYS:
                raise ValueError(f"unknown weekday {day!r}")
        return v

    @field_validator("morning_earliest", "morning_must_end_by", "evening_earliest",
                      "evening_must_end_by", "weekend_start")
    @classmethod
    def _naive_time(cls, v: time, info) -> time:
        # The whole domain is deliberately timezone-naive; only icsfeed.py
        # is allowed to reason about timezones. A tz-aware time here would
        # otherwise slip through (an aware morning_earliest happens to be
        # caught incidentally by the window-ordering check, but nothing
        # else here would catch it) and fail later inside schedule.py.
        if v.tzinfo is not None:
            raise ValueError(
                f"{info.field_name} must be timezone-naive, got tzinfo={v.tzinfo!r}")
        return v

    @model_validator(mode="after")
    def _windows_are_ordered(self) -> "Scheduling":
        if self.morning_must_end_by <= self.morning_earliest:
            raise ValueError(
                f"morning window is empty: morning_must_end_by "
                f"({self.morning_must_end_by}) is not after morning_earliest "
                f"({self.morning_earliest})")
        if self.evening_must_end_by <= self.evening_earliest:
            raise ValueError(
                f"evening window is empty: evening_must_end_by "
                f"({self.evening_must_end_by}) is not after evening_earliest "
                f"({self.evening_earliest})")
        return self


class Availability(BaseModel):
    days: dict[str, DayAvailability]
    scheduling: Scheduling

    @model_validator(mode="after")
    def _every_weekday_is_declared(self) -> "Availability":
        """All seven weekdays must be present, and nothing else.

        `for_weekday` indexes `days` by name, so a weekday missing from
        `availability.yaml` used to load cleanly and then raise a bare
        `KeyError: 'monday'` from deep inside a run -- after the API calls,
        with no mention of which file was wrong. Every other policy mistake
        surfaces as a `PolicyError` naming the file, and hand-editing
        `availability.yaml` after copying `policy.example/` is the single
        most likely thing a new user does. Raising `ValueError` here means
        `load_policy` wraps it like any other validation failure.

        An unknown key is rejected in the same pass: a `mondey:` typo would
        otherwise satisfy nothing and silently leave Monday undeclared, and
        reporting only "monday is missing" would send the reader looking for
        an absent line rather than at the misspelled one in front of them.
        """
        missing = [d for d in WEEKDAYS if d not in self.days]
        unknown = sorted(set(self.days) - set(WEEKDAYS))
        problems = []
        if missing:
            problems.append(f"missing weekday(s): {', '.join(missing)}")
        if unknown:
            problems.append(f"unknown weekday(s): {', '.join(unknown)}")
        if problems:
            raise ValueError(
                f"availability must declare all seven weekdays — "
                f"{'; '.join(problems)}")
        return self

    def for_weekday(self, weekday: int) -> DayAvailability:
        """weekday: 0 = Monday, matching date.weekday()."""
        return self.days[WEEKDAYS[weekday]]

    def is_weekend(self, weekday: int) -> bool:
        return WEEKDAYS[weekday] in self.scheduling.weekend_days


class LongRunLimits(BaseModel):
    max_duration_min: int = Field(gt=0)
    max_share_of_weekly_run_time: float = Field(gt=0, le=1)
    max_single_jump_pct: float | None = Field(default=None, ge=0, le=200)


class Principles(BaseModel):
    # null disables the ramp rule; the weekly hour cap can bound the week instead
    max_weekly_ramp_pct: float | None = Field(ge=0, le=100)
    max_weekly_hours: float | None = Field(default=None, gt=0)
    count_strength_in_weekly_cap: bool = True
    min_rest_days_per_week: int = Field(ge=0, le=7)
    max_consecutive_hard_days: int = Field(ge=1, le=7)
    long_run: LongRunLimits
    write_window_days: int = Field(gt=0, le=28)
    max_changes_per_run: int = Field(gt=0)
    missed_session_policy: str

    @field_validator("missed_session_policy")
    @classmethod
    def _known_policy(cls, v: str) -> str:
        if v not in {"absorb", "reschedule"}:
            raise ValueError("missed_session_policy must be 'absorb' or 'reschedule'")
        return v


class Policy(BaseModel):
    athlete: Athlete
    goals: Goals
    availability: Availability
    principles: Principles


def load_policy(root: Path) -> Policy:
    """Load and validate the four policy files under ``root/policy``."""
    d = root / "policy"
    try:
        raw = {n: yaml.safe_load((d / f"{n}.yaml").read_text()) or {}
               for n in ("athlete", "goals", "availability", "principles")}
        return Policy(
            athlete=Athlete.from_yaml(raw["athlete"]),
            goals=Goals(**raw["goals"]),
            availability=Availability(days=raw["availability"]["week"],
                                      scheduling=raw["availability"]["scheduling"]),
            principles=Principles(**raw["principles"]),
        )
    except (KeyError, TypeError, ValidationError, ValueError, yaml.YAMLError) as exc:
        raise PolicyError(f"Invalid policy in {d}: {exc}") from exc
    except FileNotFoundError as exc:
        raise PolicyError(
            f"Missing policy file under {d} (searched {root}; set COACH_ROOT "
            f"to point at the project root, or run from the repo directory): {exc}"
        ) from exc


class PolicySource(Protocol):
    """Where a Policy comes from.

    The engine takes one of these rather than a directory path. The CLI passes
    a YamlPolicySource; a multi-athlete server passes something backed by its
    own storage, without forking the engine.
    """

    def load(self) -> Policy: ...


class YamlPolicySource:
    """Reads the four YAML files under ``root/policy`` — today's behaviour."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def load(self) -> Policy:
        return load_policy(self._root)
