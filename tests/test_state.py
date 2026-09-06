from datetime import date, timedelta
import pytest
from coach.models import Activity, Sport, Zones
from coach.state import derive_state

ZONES = Zones(ftp_w=250, threshold_pace_s_per_km=270.0, max_hr=190)


def act(d: date, sport: Sport, minutes: int, load: int = 50, km: float | None = None):
    return Activity(id=f"a{d}{sport}", date=d, sport=sport,
                    moving_time_s=minutes * 60,
                    distance_m=(km * 1000) if km is not None else None,
                    training_load=load, average_hr=140, average_power_w=200)


def test_empty_history_gives_zeroed_state():
    s = derive_state([], ZONES, date(2026, 9, 5))
    assert s.ctl == 0 and s.atl == 0 and s.form == 0
    assert s.weekly_duration_s == (0, 0, 0, 0)
    assert s.bike_hours_28d == 0
    assert s.longest_run_km_28d == 0


def test_weekly_duration_covers_four_complete_weeks_oldest_first():
    # 2026-09-05 is a Saturday; the current week began Monday 2026-08-31.
    today = date(2026, 9, 5)
    acts = []
    for weeks_back, minutes in enumerate([60, 120, 180, 240], start=1):
        monday = date(2026, 8, 31) - timedelta(weeks=weeks_back)
        acts.append(act(monday, Sport.BIKE, minutes))
    s = derive_state(acts, ZONES, today)
    # oldest first: 4 weeks back had 240 min, then 180, 120, 60
    assert s.weekly_duration_s == (240 * 60, 180 * 60, 120 * 60, 60 * 60)


def test_a_partial_week_is_excluded_from_weekly_duration():
    # 2026-09-05 is a SATURDAY, so the week that began Monday 2026-08-31 is
    # still in progress and must not count as a baseline.
    today = date(2026, 9, 5)
    assert today.weekday() == 5
    s = derive_state([act(date(2026, 9, 2), Sport.BIKE, 999)], ZONES, today)
    assert s.weekly_duration_s == (0, 0, 0, 0)


def test_a_week_that_ended_today_counts_as_complete_on_sunday():
    """The unattended job runs Sunday *evening*, when the Mon-Sun week that
    ends today is over. Excluding it made the ramp baseline the week before
    last — a two-week-stale number that four separate places described as
    "last week"."""
    today = date(2026, 9, 6)          # Sunday
    assert today.weekday() == 6
    s = derive_state([act(date(2026, 9, 2), Sport.BIKE, 999)], ZONES, today)
    assert s.weekly_duration_s[-1] == 999 * 60


def test_sunday_baseline_is_the_week_ending_today_not_the_one_before():
    today = date(2026, 9, 6)          # Sunday, week 2026-08-31..2026-09-06
    acts = [act(date(2026, 9, 2), Sport.BIKE, 300),      # week ending today
            act(date(2026, 8, 26), Sport.BIKE, 100)]     # the week before it
    s = derive_state(acts, ZONES, today)
    assert s.weekly_duration_s == (0, 0, 100 * 60, 300 * 60)


def test_28_day_totals_split_by_sport():
    today = date(2026, 9, 5)
    acts = [
        act(today - timedelta(days=3), Sport.BIKE, 120),
        act(today - timedelta(days=5), Sport.RUN, 60, km=12.0),
        act(today - timedelta(days=40), Sport.RUN, 90, km=30.0),   # outside window
    ]
    s = derive_state(acts, ZONES, today)
    assert s.bike_hours_28d == pytest.approx(2.0)
    assert s.run_km_28d == pytest.approx(12.0)
    assert s.longest_run_km_28d == pytest.approx(12.0)


def test_a_long_steady_load_converges_on_the_true_value():
    """CTL/ATL used to seed at 0, so the 42-day CTL series was still ~12%
    short after 90 days of steady training: 60 days of load 50 reported
    `ctl 38.2, atl 50.0, form -11.8` where the truth is 50/50/0. The prompt
    tells the model that strongly negative form means it should start the
    week easier, so the seeding artefact was a systematic nudge toward
    under-training — and the athlete's intervals.icu screen showed a
    different Fitness number than their coach was reasoning on."""
    today = date(2026, 9, 5)
    acts = [act(today - timedelta(days=i), Sport.BIKE, 60, load=50) for i in range(60)]
    s = derive_state(acts, ZONES, today)
    assert s.ctl == pytest.approx(50.0, abs=0.5)
    assert s.atl == pytest.approx(50.0, abs=0.5)
    assert s.form == pytest.approx(0.0, abs=1.0)


def test_ctl_and_atl_respond_at_different_rates():
    """ATL (7-day) tracks a recent step-up in load far faster than CTL
    (42-day). Expressed as a step rather than a flat load: with the seeding
    fixed, a genuinely steady load converges to ctl == atl, so a flat
    fixture can no longer demonstrate the difference in time constants."""
    today = date(2026, 9, 5)
    acts = ([act(today - timedelta(days=i), Sport.BIKE, 60, load=40)
             for i in range(14, 90)] +                       # long steady base
            [act(today - timedelta(days=i), Sport.BIKE, 90, load=120)
             for i in range(0, 14)])                         # recent hard block
    s = derive_state(acts, ZONES, today)
    assert s.atl > s.ctl
    assert s.atl > 90        # the 7-day series has largely caught the new load
    assert 40 < s.ctl < 75   # the 42-day series has only partly moved
    assert s.form == pytest.approx(s.ctl - s.atl)


def test_a_short_history_falls_back_to_a_conservative_cold_start():
    """With less history than CTL_DAYS there is nothing to estimate a
    starting fitness from, so the series must not extrapolate a single big
    ride into a high seed."""
    today = date(2026, 9, 5)
    acts = [act(today - timedelta(days=i), Sport.BIKE, 120, load=200) for i in range(3)]
    s = derive_state(acts, ZONES, today)
    assert s.ctl < 20


def test_activities_after_today_are_ignored():
    today = date(2026, 9, 5)
    s = derive_state([act(today + timedelta(days=2), Sport.BIKE, 300)], ZONES, today)
    assert s.bike_hours_28d == 0
