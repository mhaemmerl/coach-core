"""Did last week's planned sessions actually come back as activities?

This exists because of a specific silent failure. ``coach`` plans against
``TrainingState.weekly_duration_s``, which ``coach.state`` builds from
activities read through the intervals.icu **API**. Not every activity that
reaches intervals.icu is exposed there — activities that arrive via Strava
are visible in the web UI but are not returned by the API. If an athlete's
training reaches the hub by such a route (an indoor platform that exports
only to Strava is the case that prompted this; see
``docs/indoor-training.md``), then ``coach`` sees empty days, the ramp
baseline is computed from a week missing most of its volume, and every
subsequent week is planned smaller — while every guardrail reports
compliance, because nothing in the chain knows the difference between a week
that was not trained and a week it cannot see.

**What this module can and cannot tell you.** It reports that planned work is
unaccounted for. It does *not* report why, and it cannot: a session the
athlete skipped and a session the API is hiding produce an identical row.
Only a human who knows what they actually rode can tell those apart. The
value is in making the quantity visible at all — the same reason
``IcuDataSource.skipped_events`` is counted and surfaced rather than left to
look like an empty calendar.

Pure: no I/O, no clock. Like ``coach.writer.plan_changes``, it is handed
everything it needs and returns a value.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Sequence

from coach.models import Activity, PlannedEvent, Sport
from coach.writer import Ledger


@dataclass(frozen=True)
class SlotCoverage:
    """One ``(day, sport)`` slot that this system planned, and what came back.

    Keyed by slot rather than by event because that is the key the writer
    itself reconciles on (``coach.writer.plan_changes``), which guarantees at
    most one owned event per slot. Keying by event instead would let two
    events sharing a slot each claim the same activities and double-count
    them in the totals; by construction that cannot happen here.
    """
    day: date
    sport: Sport
    names: tuple[str, ...]
    planned_s: int
    seen_s: int
    seen_count: int

    @property
    def seen(self) -> bool:
        return self.seen_count > 0


@dataclass(frozen=True)
class CoverageReport:
    start: date
    end: date
    rows: tuple[SlotCoverage, ...]
    unplanned_count: int
    unplanned_s: int

    @property
    def planned_count(self) -> int:
        return len(self.rows)

    @property
    def seen_slots(self) -> int:
        return sum(1 for r in self.rows if r.seen)

    @property
    def planned_s(self) -> int:
        return sum(r.planned_s for r in self.rows)

    @property
    def seen_s(self) -> int:
        return sum(r.seen_s for r in self.rows)

    @property
    def unaccounted(self) -> tuple[SlotCoverage, ...]:
        """Slots that were planned and written, with nothing to show for them."""
        return tuple(r for r in self.rows if not r.seen)

    @property
    def complete(self) -> bool:
        """True when every planned slot has at least one matching activity.

        Note what this does *not* claim: that the athlete trained as planned.
        Only that nothing this system wrote to the calendar is missing from
        what the API returns.
        """
        return not self.unaccounted


def assess_coverage(events: Sequence[PlannedEvent], activities: Sequence[Activity],
                    ledger: Ledger, start: date, end: date) -> CoverageReport:
    """Join the sessions this system planned in ``[start, end]`` to activities.

    ``events`` is filtered to ledger-owned entries the same way
    ``coach.writer.plan_changes`` filters them, so anything the athlete
    created by hand — a race, a note, a workout they added themselves — is
    ignored. This system only reports on work it is responsible for.

    Matching is on ``(date, sport)``, the same slot key the writer
    reconciles on. It is deliberately coarse: an activity on the right day
    in the right sport counts, whatever its duration. A stricter match (on
    duration, say) would report a shortened session as missing, which is a
    different question from the one this answers.
    """
    by_slot: dict[tuple[date, Sport], list[Activity]] = defaultdict(list)
    for a in activities:
        if start <= a.date <= end:
            by_slot[(a.date, a.sport)].append(a)

    planned: dict[tuple[date, Sport], list[PlannedEvent]] = defaultdict(list)
    for e in events:
        if ledger.owns(e.id) and start <= e.date <= end:
            planned[(e.date, e.sport)].append(e)

    rows = []
    for slot in sorted(planned, key=lambda s: (s[0], s[1].value)):
        found = by_slot.get(slot, [])
        rows.append(SlotCoverage(
            day=slot[0],
            sport=slot[1],
            names=tuple(e.name for e in planned[slot]),
            planned_s=sum(e.moving_time_s or 0 for e in planned[slot]),
            seen_s=sum(a.moving_time_s for a in found),
            seen_count=len(found),
        ))

    unplanned = [a for slot, found in by_slot.items() if slot not in planned
                 for a in found]
    return CoverageReport(
        start=start, end=end, rows=tuple(rows),
        unplanned_count=len(unplanned),
        unplanned_s=sum(a.moving_time_s for a in unplanned),
    )


def describe(report: CoverageReport) -> list[str]:
    """Render a report as audit-log lines. Shared by the agent and ``coach doctor``
    so the file on disk and the terminal cannot describe the same week differently.
    """
    if not report.rows:
        return [f"No sessions were planned by this system for "
                f"{report.start} – {report.end}, so there is nothing to account for."]
    lines = [
        f"Week {report.start} – {report.end} (the week the ramp baseline is "
        f"measured from):",
        f"- planned and written: {report.planned_count} session(s), "
        f"{report.planned_s // 60} min",
        f"- seen as activities: {report.seen_slots} session(s), "
        f"{report.seen_s // 60} min",
    ]
    if report.unplanned_count:
        lines.append(f"- activities in slots nothing was planned for: "
                     f"{report.unplanned_count} ({report.unplanned_s // 60} min)")
    if report.unaccounted:
        lines.append("- unaccounted for:")
        lines += [f"  - {r.day} {r.sport.value} {', '.join(r.names)} "
                  f"({r.planned_s // 60} min planned, no activity)"
                  for r in report.unaccounted]
        lines += [
            "  A session that was skipped and a session the API cannot show look",
            "  identical here. If you trained these, the ramp baseline is",
            "  understated and next week will be planned too small.",
        ]
    return lines


__all__ = ["CoverageReport", "SlotCoverage", "assess_coverage", "describe"]
