"""Assign a time of day to each planned session.

Pure: no I/O, no clock, no network. The planner decides WHAT to train and on
which day; this decides WHEN within that day. Dates are never changed, so this
cannot interact with the training guardrails.

All times are naive local wall-clock. Timezone conversion happens only when
rendering iCalendar.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from typing import Sequence

from coach.models import Session, WeekPlan
from coach.policy import WEEKDAYS, Scheduling

# Fallback time for a session that would otherwise be laid out past
# midnight (see _lay_out). Late enough to stay obviously last in the day,
# never allowed to push the date forward.
_MIDNIGHT_CLAMP = time(23, 59)


def schedule_week(plan: WeekPlan, sched: Scheduling) -> tuple[WeekPlan, list[str]]:
    """Return a new plan whose sessions carry a start time, plus warnings.

    Never raises and never fails a run: if nothing fits, a session keeps a
    usable time and the problem is reported as a warning for the audit log.
    """
    by_day: dict[date, list[Session]] = defaultdict(list)
    for s in plan.sessions:
        by_day[s.date].append(s)

    scheduled: list[Session] = []
    warnings: list[str] = []
    for day in sorted(by_day):
        # Longest first, so the big session takes the good slot.
        day_sessions = sorted(by_day[day], key=lambda s: (-s.duration_s, s.name))
        placed, day_warnings = _schedule_day(day, day_sessions, sched)
        scheduled.extend(placed)
        warnings.extend(day_warnings)

    scheduled.sort(key=lambda s: (s.date, s.start_time, s.name))
    return WeekPlan(sessions=tuple(scheduled)), warnings


def _schedule_day(day: date, sessions: Sequence[Session],
                  sched: Scheduling) -> tuple[list[Session], list[str]]:
    if _is_weekend(day, sched):
        return _stack(day, sessions, sched.weekend_start, sched, "weekend")

    morning = [s for s in sessions
               if s.duration_s <= sched.morning_max_minutes * 60]
    evening = [s for s in sessions
               if s.duration_s > sched.morning_max_minutes * 60]

    placed: list[Session] = []
    warnings: list[str] = []

    if morning:
        span = _span_seconds(morning, sched.same_day_gap_minutes)
        start_dt = _at(day, sched.morning_must_end_by) - timedelta(seconds=span)
        if start_dt >= _at(day, sched.morning_earliest):
            done, warn = _lay_out(day, morning, start_dt, sched.same_day_gap_minutes)
            placed.extend(done)
            warnings.extend(warn)
        else:
            # Too much to fit before work; everything moves to the evening.
            evening = sorted(morning + evening, key=lambda s: (-s.duration_s, s.name))

    if evening:
        done, warn = _stack(day, evening, sched.evening_earliest, sched, "evening")
        placed.extend(done)
        warnings.extend(warn)

    return placed, warnings


def _stack(day: date, sessions: Sequence[Session], start: time,
           sched: Scheduling, window: str) -> tuple[list[Session], list[str]]:
    placed, warnings = _lay_out(day, sessions, _at(day, start), sched.same_day_gap_minutes)
    if placed:
        last = placed[-1]
        end = _at(day, last.start_time) + timedelta(seconds=last.duration_s)
        limit = _at(day, sched.evening_must_end_by)
        if end > limit:
            warnings.append(
                f"{day.isoformat()} {window}: {last.name} ends at "
                f"{end.time().strftime('%H:%M')}, past "
                f"{sched.evening_must_end_by.strftime('%H:%M')}")
    return placed, warnings


def _lay_out(day: date, sessions: Sequence[Session], start_dt: datetime,
             gap_minutes: int) -> tuple[list[Session], list[str]]:
    """Place sessions back-to-back from ``start_dt``, never past midnight.

    The session's own ``date`` field is never touched here — only
    ``start_time`` is assigned — so this guard cannot change a date; it
    only stops the *time of day* wrapping into the small hours while the
    date silently stays put, which would otherwise read as an event nearly
    24 hours early. Once a stack has overrun, every remaining session in it
    is clamped to the same late-but-same-day time and warned about, rather
    than attempting (and re-triggering) further arithmetic.
    """
    out: list[Session] = []
    warnings: list[str] = []
    cursor = start_dt
    overrun = False
    for s in sessions:
        if not overrun and cursor.date() != day:
            overrun = True
        if overrun:
            out.append(replace(s, start_time=_MIDNIGHT_CLAMP))
            warnings.append(
                f"{day.isoformat()}: stack overran midnight, clamped "
                f"{s.name} to {_MIDNIGHT_CLAMP.strftime('%H:%M')} "
                f"on {day.isoformat()}")
        else:
            out.append(replace(s, start_time=cursor.time()))
            cursor += timedelta(seconds=s.duration_s, minutes=gap_minutes)
    return out, warnings


def _span_seconds(sessions: Sequence[Session], gap_minutes: int) -> int:
    total = sum(s.duration_s for s in sessions)
    return total + gap_minutes * 60 * max(0, len(sessions) - 1)


def _at(day: date, t: time) -> datetime:
    return datetime.combine(day, t)


def _is_weekend(day: date, sched: Scheduling) -> bool:
    return WEEKDAYS[day.weekday()] in sched.weekend_days
