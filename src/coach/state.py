"""Pure derivation of ``TrainingState`` from a list of completed activities.

No I/O, no network. ``coach.icu`` is responsible for fetching activities;
this module only turns them into the numbers the planner reasons over.

``HISTORY_DAYS`` is the single source of truth for how much completed
history the pipeline reads. It lives here, next to the code that consumes
it, and ``coach.agent`` / ``coach.cli`` import it rather than each carrying
their own copy — they previously disagreed (120 vs 90 vs a hardcoded 120),
so the CTL/ATL integration silently ignored a month of the history that had
actually been fetched.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Sequence

from coach.models import Activity, Sport, TrainingState, Zones

CTL_DAYS = 42
ATL_DAYS = 7
HISTORY_DAYS = 120


def derive_state(activities: Sequence[Activity], zones: Zones, today: date) -> TrainingState:
    past = [a for a in activities if a.date <= today]
    ctl, atl = _fitness_fatigue(past, today)
    ctl_r, atl_r = round(ctl, 1), round(atl, 1)
    return TrainingState(
        today=today,
        zones=zones,
        ctl=ctl_r,
        atl=atl_r,
        # Derived from the *reported* (rounded) ctl/atl, not the raw values:
        # independently rounding ctl and atl can drift from round(raw_ctl -
        # raw_atl, 1) by 0.1 near a rounding boundary, which would make
        # form inconsistent with the ctl/atl this TrainingState actually
        # reports.
        form=round(ctl_r - atl_r, 1),
        weekly_duration_s=_weekly_durations(past, today),
        bike_hours_28d=_hours(past, today, Sport.BIKE),
        run_km_28d=_km(past, today, Sport.RUN),
        longest_run_km_28d=_longest_km(past, today, Sport.RUN),
        recent_activities=tuple(sorted(past, key=lambda a: a.date, reverse=True)[:40]),
    )


def _fitness_fatigue(activities: Sequence[Activity], today: date) -> tuple[float, float]:
    """Exponentially weighted fitness (CTL) and fatigue (ATL) as of ``today``.

    Both series are seeded with a warm-up estimate rather than 0. Seeding at
    zero makes the 42-day CTL series systematically *under*-report: 90 days
    of steady load leaves it ~12% short of the truth, which drags reported
    form negative and nudges the planner toward under-training for no reason
    other than where the integration happened to start. Under steady load
    the seeded series lands on the true value instead.

    The seed is the mean daily load over the first ``CTL_DAYS`` days of the
    available history, applied to both series, and the integration then runs
    over the whole window from the earliest activity to ``today``. When the
    history is shorter than ``CTL_DAYS`` there is not enough of it to
    estimate a starting fitness from, so the series falls back to the
    cold-start seed of 0 — deliberately the conservative direction for an
    athlete we know little about.
    """
    daily: dict[date, float] = defaultdict(float)
    for a in activities:
        daily[a.date] += float(a.training_load or 0)
    if not daily:
        return 0.0, 0.0

    start = min(daily)
    if start > today:
        return 0.0, 0.0

    span_days = (today - start).days + 1
    seed = 0.0
    if span_days >= CTL_DAYS:
        seed_total = sum(daily.get(start + timedelta(days=i), 0.0)
                         for i in range(CTL_DAYS))
        seed = seed_total / CTL_DAYS

    ctl = atl = seed
    day = start
    while day <= today:
        load = daily.get(day, 0.0)
        ctl += (load - ctl) / CTL_DAYS
        atl += (load - atl) / ATL_DAYS
        day += timedelta(days=1)
    return ctl, atl


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def last_complete_week_end(today: date) -> date:
    """The Sunday ending the most recent week that has already finished.

    A week is complete once its last day is over. The weekly job is expected
    to run once a week, typically on a Sunday *evening*, so on a Sunday the
    week ending today is treated as finished and is the correct ramp
    baseline; treating it as "current" would silently use a two-week-old week
    instead.

    That assumption is load-bearing and has a visible consequence when it
    does not hold. Run on a Sunday *morning*, the baseline is the week
    ending today — which still has the day's long run in it, unrecorded — so
    the reported volume is lower than the week really was and the ramp
    allowance derived from it is tighter than the athlete's policy intends.
    The failure is conservative (it under-trains, never over-trains), so the
    behaviour is deliberately left as is and documented in the README's
    "Known limitations" instead.
    """
    if today.weekday() == 6:          # Sunday: this week ended today
        return today
    return _week_start(today) - timedelta(days=1)


def _weekly_durations(activities: Sequence[Activity], today: date) -> tuple[int, ...]:
    """The last four *complete* Mon–Sun weeks, oldest first.

    On a Sunday the week ending today counts as complete and is the last
    entry; on any other weekday the in-progress week is excluded.
    """
    end = last_complete_week_end(today)
    totals: list[int] = []
    for weeks_back in range(3, -1, -1):
        week_end = end - timedelta(weeks=weeks_back)
        week_start = week_end - timedelta(days=6)
        totals.append(sum(a.moving_time_s for a in activities
                          if week_start <= a.date <= week_end))
    return tuple(totals)


def _window(activities: Sequence[Activity], today: date, sport: Sport) -> list[Activity]:
    cutoff = today - timedelta(days=28)
    return [a for a in activities if a.sport is sport and cutoff <= a.date <= today]


def _hours(activities: Sequence[Activity], today: date, sport: Sport) -> float:
    return round(sum(a.moving_time_s for a in _window(activities, today, sport)) / 3600, 2)


def _km(activities: Sequence[Activity], today: date, sport: Sport) -> float:
    return round(sum((a.distance_m or 0) for a in _window(activities, today, sport)) / 1000, 2)


def _longest_km(activities: Sequence[Activity], today: date, sport: Sport) -> float:
    distances = [(a.distance_m or 0) for a in _window(activities, today, sport)]
    return round(max(distances, default=0) / 1000, 2)
