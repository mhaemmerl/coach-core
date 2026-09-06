from datetime import date, time
from pathlib import Path

from coach.models import Block, Intensity, Session, Sport, Step, WeekPlan
from coach.policy import load_policy
from coach.schedule import schedule_week

ROOT = Path(__file__).resolve().parents[1]
SCHED = load_policy(ROOT).availability.scheduling

# 2026-09-08 Tue, 09-12 Sat, 09-13 Sun


def sess(day: date, minutes: int, sport=Sport.RUN, name="S") -> Session:
    step = Step(duration_s=minutes * 60, distance_m=None,
                target="5:45-6:15/km Pace", cadence=None)
    return Session(date=day, sport=sport, name=name,
                   intensity=Intensity.ENDURANCE,
                   blocks=(Block("Main", 1, (step,)),), notes="")


def times(plan: WeekPlan) -> dict[str, time | None]:
    return {s.name: s.start_time for s in plan.sessions}


def test_short_weekday_session_ends_exactly_at_the_morning_deadline():
    plan = WeekPlan(sessions=(sess(date(2026, 9, 8), 45, name="easy"),))
    out, warnings = schedule_week(plan, SCHED)
    # 45 min ending 08:15 means starting 07:30
    assert times(out)["easy"] == time(7, 30)
    assert warnings == []


def test_long_weekday_session_goes_to_the_evening():
    plan = WeekPlan(sessions=(sess(date(2026, 9, 8), 120, name="long"),))
    out, _ = schedule_week(plan, SCHED)
    assert times(out)["long"] == time(18, 30)


def test_a_session_at_the_morning_threshold_still_gets_the_morning():
    plan = WeekPlan(sessions=(sess(date(2026, 9, 8), 75, name="edge"),))
    out, _ = schedule_week(plan, SCHED)
    assert times(out)["edge"] == time(7, 0)


def test_a_session_one_minute_over_the_threshold_goes_evening():
    plan = WeekPlan(sessions=(sess(date(2026, 9, 8), 76, name="over"),))
    out, _ = schedule_week(plan, SCHED)
    assert times(out)["over"] == time(18, 30)


def test_weekend_sessions_start_at_the_weekend_time():
    plan = WeekPlan(sessions=(sess(date(2026, 9, 12), 200, name="longride"),))
    out, _ = schedule_week(plan, SCHED)
    assert times(out)["longride"] == time(9, 0)


def test_two_weekend_sessions_stack_with_the_gap():
    plan = WeekPlan(sessions=(
        sess(date(2026, 9, 12), 60, Sport.BIKE, name="first"),
        sess(date(2026, 9, 12), 45, Sport.RUN, name="second"),
    ))
    out, _ = schedule_week(plan, SCHED)
    t = times(out)
    assert t["first"] == time(9, 0)
    # 09:00 + 60min + 30min gap
    assert t["second"] == time(10, 30)


def test_two_morning_candidates_are_packed_to_end_at_the_deadline():
    plan = WeekPlan(sessions=(
        sess(date(2026, 9, 8), 30, Sport.BIKE, name="a"),
        sess(date(2026, 9, 8), 30, Sport.RUN, name="b"),
    ))
    out, warnings = schedule_week(plan, SCHED)
    t = times(out)
    # total 30 + 30 gap + 30 = 90 min, ending 08:15 -> start 06:45
    assert t["a"] == time(6, 45)
    assert t["b"] == time(7, 45)
    assert warnings == []


def test_morning_candidates_that_do_not_fit_all_move_to_the_evening():
    # three 60-min sessions cannot fit a 06:00-08:15 window
    plan = WeekPlan(sessions=(
        sess(date(2026, 9, 8), 60, Sport.BIKE, name="a"),
        sess(date(2026, 9, 8), 60, Sport.RUN, name="b"),
        sess(date(2026, 9, 9), 60, Sport.RUN, name="c"),
    ))
    out, _ = schedule_week(plan, SCHED)
    t = times(out)
    assert t["a"] == time(18, 30)
    assert t["b"] == time(20, 0)
    assert t["c"] == time(7, 15)   # alone on its day, fits the morning


def test_a_session_running_past_the_evening_deadline_warns_but_still_schedules():
    plan = WeekPlan(sessions=(sess(date(2026, 9, 8), 300, name="epic"),))
    out, warnings = schedule_week(plan, SCHED)
    assert times(out)["epic"] == time(18, 30)
    assert any("epic" in w and "22:00" in w for w in warnings)


def test_scheduling_never_changes_a_date():
    days = [date(2026, 9, 8), date(2026, 9, 12), date(2026, 9, 13)]
    plan = WeekPlan(sessions=tuple(sess(d, 90, name=str(d)) for d in days))
    out, _ = schedule_week(plan, SCHED)
    assert [s.date for s in out.sessions] == days


def test_an_empty_plan_is_returned_unchanged():
    out, warnings = schedule_week(WeekPlan(sessions=()), SCHED)
    assert out.sessions == ()
    assert warnings == []


def test_scheduling_is_deterministic():
    plan = WeekPlan(sessions=(
        sess(date(2026, 9, 8), 40, Sport.BIKE, name="a"),
        sess(date(2026, 9, 8), 40, Sport.RUN, name="b"),
    ))
    first, _ = schedule_week(plan, SCHED)
    second, _ = schedule_week(plan, SCHED)
    assert times(first) == times(second)


def test_a_stack_that_would_cross_midnight_is_clamped_to_the_same_day():
    # Defence-in-depth: unreachable under the real policy (weekend caps at
    # 240 min from 09:00 ends at 14:00), so drive it with a synthetic
    # Scheduling whose weekend window starts late enough that two stacked
    # 60-minute sessions with a 30-minute gap push the cursor past midnight.
    late_sched = SCHED.model_copy(update={"weekend_start": time(23, 0)})
    plan = WeekPlan(sessions=(
        sess(date(2026, 9, 12), 60, name="first"),
        sess(date(2026, 9, 12), 60, name="second"),
    ))
    out, warnings = schedule_week(plan, late_sched)
    t = times(out)
    assert t["first"] == time(23, 0)
    # "second" would naturally start at 00:30 the next day; it must be
    # clamped to a late-but-same-day time instead, and the date must never
    # change no matter how far the stack overran.
    assert t["second"] is not None and t["second"] != time(0, 30)
    assert all(s.date == date(2026, 9, 12) for s in out.sessions)
    assert any("2026-09-12" in w and "second" in w for w in warnings)


def test_an_overflowed_morning_session_does_not_jump_ahead_of_a_longer_evening_one():
    # Three sessions on Tuesday: a (55 min) and b (55 min) are morning candidates
    # (both <= 75 min), and c (90 min) is a genuine evening session.
    # The two 55-minute sessions plus 30-minute gap span 140 minutes, but the
    # morning window 06:00-08:15 is only 135 minutes, so all three end up in the
    # evening. With proper re-sorting, the longest (c) gets the first evening slot,
    # not the first overflowed morning sessions (a, b).
    plan = WeekPlan(sessions=(
        sess(date(2026, 9, 8), 55, Sport.BIKE, name="a"),
        sess(date(2026, 9, 8), 55, Sport.RUN, name="b"),
        sess(date(2026, 9, 8), 90, Sport.RUN, name="c"),
    ))
    out, warnings = schedule_week(plan, SCHED)
    t = times(out)
    # With the fix, order is longest-first: c, then a, then b
    assert t["c"] == time(18, 30)
    assert t["a"] == time(20, 30)
    assert t["b"] == time(21, 55)
    # Last session ends at 22:50, past evening_must_end_by 22:00
    # The warning is on the last session scheduled, which is b after the reorder
    assert any("b" in w and "22:00" in w for w in warnings)
