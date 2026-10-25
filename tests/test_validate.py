from datetime import date, timedelta
from pathlib import Path

import pytest

from coach.models import (Block, Intensity, Session, Sport, Step, TrainingState,
                          WeekPlan, Zones)
from coach.policy import load_policy
from coach.validate import validate_plan

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 9, 5)          # Saturday
POLICY = load_policy(ROOT)


def session(day: date, sport=Sport.RUN, minutes=60, intensity=Intensity.ENDURANCE,
            name="S") -> Session:
    step = Step(duration_s=minutes * 60, distance_m=None, target="65-75%", cadence=None)
    return Session(date=day, sport=sport, name=name, intensity=intensity,
                   blocks=(Block("Main", 1, (step,)),), notes="")


def state(last_week_minutes=560) -> TrainingState:
    return TrainingState(
        today=TODAY, zones=Zones(250, 270.0, 190), ctl=50.0, atl=55.0, form=-5.0,
        weekly_duration_s=(0, 0, 0, last_week_minutes * 60),
        bike_hours_28d=10.0, run_km_28d=40.0, longest_run_km_28d=15.0,
        recent_activities=(),
    )


def rules(plan, st=None, today=TODAY):
    return {v.rule for v in validate_plan(plan, st or state(), POLICY.principles,
                                          POLICY.availability, today)}


def rules_list(plan, st=None, today=TODAY):
    return validate_plan(plan, st or state(), POLICY.principles,
                         POLICY.availability, today)


def test_a_reasonable_week_produces_no_violations():
    # Tue/Thu quality, Sat bike, Sun long run — within Monday-rest availability.
    plan = WeekPlan(sessions=(
        session(date(2026, 9, 8), Sport.RUN, 60, Intensity.THRESHOLD),
        session(date(2026, 9, 10), Sport.RUN, 60, Intensity.ENDURANCE),
        session(date(2026, 9, 12), Sport.BIKE, 150, Intensity.ENDURANCE),
        session(date(2026, 9, 13), Sport.RUN, 120, Intensity.LONG),
    ))
    assert validate_plan(plan, state(), POLICY.principles,
                         POLICY.availability, TODAY) == []


def test_refuses_a_session_dated_today():
    assert "past_date" in rules(WeekPlan(sessions=(session(TODAY),)))


def test_refuses_a_session_dated_in_the_past():
    assert "past_date" in rules(WeekPlan(sessions=(session(TODAY - timedelta(days=1)),)))


def test_refuses_a_session_beyond_the_write_window():
    beyond = TODAY + timedelta(days=POLICY.principles.write_window_days + 1)
    assert "write_window" in rules(WeekPlan(sessions=(session(beyond),)))


def test_refuses_a_week_that_ramps_too_fast():
    # Last complete week was 300 min; +10% allows 330. Plan 600.
    plan = WeekPlan(sessions=(session(date(2026, 9, 8), minutes=600),))
    assert "weekly_ramp" in rules(plan, state(last_week_minutes=300))


def test_ramp_rule_is_skipped_when_there_is_no_baseline():
    st = TrainingState(today=TODAY, zones=Zones(None, None, None), ctl=0.0, atl=0.0,
                       form=0.0, weekly_duration_s=(0, 0, 0, 0), bike_hours_28d=0.0,
                       run_km_28d=0.0, longest_run_km_28d=0.0, recent_activities=())
    plan = WeekPlan(sessions=(session(date(2026, 9, 8), minutes=90),))
    assert "weekly_ramp" not in rules(plan, st)


def test_refuses_a_week_with_too_few_rest_days():
    days = [date(2026, 9, 7) + timedelta(days=i) for i in range(7)]
    plan = WeekPlan(sessions=tuple(session(d, minutes=30) for d in days))
    assert "rest_days" in rules(plan)


def test_refuses_three_consecutive_hard_days():
    plan = WeekPlan(sessions=(
        session(date(2026, 9, 8), intensity=Intensity.THRESHOLD, minutes=60),
        session(date(2026, 9, 9), intensity=Intensity.VO2MAX, minutes=60),
        session(date(2026, 9, 10), intensity=Intensity.TEMPO, minutes=60),
    ))
    assert "consecutive_hard" in rules(plan)


def test_allows_two_consecutive_hard_days():
    plan = WeekPlan(sessions=(
        session(date(2026, 9, 8), intensity=Intensity.THRESHOLD, minutes=60),
        session(date(2026, 9, 9), intensity=Intensity.TEMPO, minutes=60),
    ))
    assert "consecutive_hard" not in rules(plan)


def test_refuses_an_over_long_long_run():
    over = POLICY.principles.long_run.max_duration_min + 30
    plan = WeekPlan(sessions=(
        session(date(2026, 9, 13), Sport.RUN, over, Intensity.LONG),))
    assert "long_run_duration" in rules(plan)


def test_refuses_a_long_run_that_dominates_weekly_run_time():
    # 170 min long run out of 200 min total running = 85% > 60% cap.
    plan = WeekPlan(sessions=(
        session(date(2026, 9, 13), Sport.RUN, 170, Intensity.LONG),
        session(date(2026, 9, 8), Sport.RUN, 30, Intensity.ENDURANCE),
    ))
    assert "long_run_share" in rules(plan)


def test_refuses_a_session_on_an_unavailable_day():
    monday = date(2026, 9, 7)
    assert "availability" in rules(WeekPlan(sessions=(session(monday),)))


def test_refuses_a_session_longer_than_the_day_allows():
    # Friday allows 60 minutes.
    plan = WeekPlan(sessions=(session(date(2026, 9, 11), minutes=120),))
    assert "availability" in rules(plan)


def test_violations_carry_actionable_detail():
    plan = WeekPlan(sessions=(session(date(2026, 9, 11), minutes=120),))
    v = [x for x in validate_plan(plan, state(), POLICY.principles,
                                  POLICY.availability, TODAY) if x.rule == "availability"][0]
    assert "2026-09-11" in v.detail
    assert "60" in v.detail


def test_an_empty_plan_is_not_a_violation():
    assert validate_plan(WeekPlan(sessions=()), state(), POLICY.principles,
                         POLICY.availability, TODAY) == []


def _session_with_step(day: date, step: Step, sport=Sport.RUN,
                       intensity=Intensity.ENDURANCE, name="S") -> Session:
    return Session(date=day, sport=sport, name=name, intensity=intensity,
                   blocks=(Block("Main", 1, (step,)),), notes="")


def test_refuses_a_distance_only_step():
    step = Step(duration_s=None, distance_m=20_000, target="65-75%", cadence=None)
    plan = WeekPlan(sessions=(_session_with_step(date(2026, 9, 8), step),))
    assert "undetermined_duration" in rules(plan)


def test_accepts_a_step_with_both_duration_and_distance():
    step = Step(duration_s=60 * 60, distance_m=20_000, target="65-75%", cadence=None)
    plan = WeekPlan(sessions=(_session_with_step(date(2026, 9, 8), step),))
    assert "undetermined_duration" not in rules(plan)


def test_a_week_of_distance_only_sessions_with_excessive_load_is_not_silently_accepted():
    # Regression for the hole: distance-only steps make duration_s == 0, so
    # _ramp, _long_run and _availability all evaluate against zero and pass
    # vacuously. Every day below is an available day (Tue-Sun) with only one
    # rest day (Monday, unused) so nothing but the duration-blindness would
    # stop this grossly excessive, arbitrarily-ramped week from sailing
    # through with zero violations.
    def distance_only(day: date) -> Session:
        step = Step(duration_s=None, distance_m=40_000, target="65-75%", cadence=None)
        return _session_with_step(day, step, name="Distance-only")

    days = [date(2026, 9, 8) + timedelta(days=i) for i in range(6)]   # Tue..Sun
    plan = WeekPlan(sessions=tuple(distance_only(d) for d in days))
    violations = validate_plan(plan, state(), POLICY.principles,
                               POLICY.availability, TODAY)
    assert violations != []
    assert all(v.rule == "undetermined_duration" for v in violations)
    assert len(violations) == len(days)


# --- non_positive_amount: the sibling of the distance-only bypass ----------

def test_refuses_a_block_with_a_zero_repeat():
    """`repeat=0` makes Block.duration_s 0, so the session validates as 0
    minutes — but the compiler only emits the `Nx` marker when repeat > 1, so
    the device receives the block ONCE AT FULL LENGTH. Same shape as the
    distance-only bypass: the audited number and the executed number differ."""
    step = Step(duration_s=3600, distance_m=None, target="65-75%", cadence=None)
    sess = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Sneaky",
                   intensity=Intensity.ENDURANCE,
                   blocks=(Block("Main", 0, (step,)),), notes="")
    plan = WeekPlan(sessions=(sess,))
    assert sess.duration_s == 0, "fixture precondition: validates as zero minutes"
    assert "non_positive_amount" in rules(plan)


def test_refuses_a_negative_repeat():
    step = Step(duration_s=3600, distance_m=None, target="65-75%", cadence=None)
    sess = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Negative repeat",
                   intensity=Intensity.ENDURANCE,
                   blocks=(Block("Main", -2, (step,)),), notes="")
    assert "non_positive_amount" in rules(WeekPlan(sessions=(sess,)))


def test_refuses_a_negative_duration_that_subtracts_from_the_weekly_total():
    """A negative duration_s SUBTRACTS from the sums every duration rule is
    evaluated on: 7200s + (-7000s) validates as 200s and compiles to nonsense."""
    sess = Session(
        date=date(2026, 9, 8), sport=Sport.RUN, name="Shrinking",
        intensity=Intensity.ENDURANCE,
        blocks=(Block("Main", 1, (
            Step(duration_s=7200, distance_m=None, target="95%", cadence=None),
            Step(duration_s=-7000, distance_m=None, target="50%", cadence=None))),),
        notes="")
    assert sess.duration_s == 200, "fixture precondition: the negative step hides 2h"
    assert "non_positive_amount" in rules(WeekPlan(sessions=(sess,)))


def test_refuses_a_zero_duration_step():
    step = Step(duration_s=0, distance_m=None, target="65-75%", cadence=None)
    plan = WeekPlan(sessions=(_session_with_step(date(2026, 9, 8), step),))
    assert "non_positive_amount" in rules(plan)


def test_refuses_a_non_positive_distance_when_one_is_set():
    step = Step(duration_s=3600, distance_m=0, target="65-75%", cadence=None)
    plan = WeekPlan(sessions=(_session_with_step(date(2026, 9, 8), step),))
    assert "non_positive_amount" in rules(plan)

    negative = Step(duration_s=3600, distance_m=-5000, target="65-75%", cadence=None)
    plan = WeekPlan(sessions=(_session_with_step(date(2026, 9, 8), negative),))
    assert "non_positive_amount" in rules(plan)


def test_accepts_positive_durations_distances_and_repeats():
    step = Step(duration_s=600, distance_m=2000, target="65-75%", cadence=None)
    sess = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Fine",
                   intensity=Intensity.ENDURANCE,
                   blocks=(Block("Main", 3, (step,)),), notes="")
    assert "non_positive_amount" not in rules(WeekPlan(sessions=(sess,)))


def test_a_zero_repeat_week_is_not_silently_accepted():
    """End to end: without the rule this whole week validates clean at 0min."""
    def zero_repeat(day: date) -> Session:
        step = Step(duration_s=7200, distance_m=None, target="95%", cadence=None)
        return Session(date=day, sport=Sport.RUN, name="Zero repeat",
                       intensity=Intensity.ENDURANCE,
                       blocks=(Block("Main", 0, (step,)),), notes="")

    days = [date(2026, 9, 8) + timedelta(days=i) for i in range(6)]   # Tue..Sun
    plan = WeekPlan(sessions=tuple(zero_repeat(d) for d in days))
    violations = validate_plan(plan, state(), POLICY.principles,
                               POLICY.availability, TODAY)
    assert violations != []
    assert all(v.rule == "non_positive_amount" for v in violations)


def test_refuses_a_plan_spanning_more_than_seven_days():
    plan = WeekPlan(sessions=(
        session(date(2026, 9, 9)),    # Wednesday
        session(date(2026, 9, 16)),   # Wednesday, one week later -> 8-day span
    ))
    assert "plan_span" in rules(plan)


def test_accepts_a_legitimate_seven_day_plan():
    plan = WeekPlan(sessions=(
        session(date(2026, 9, 9)),    # Wednesday
        session(date(2026, 9, 15)),   # Tuesday, 6 days later -> 7-day span
    ))
    assert validate_plan(plan, state(), POLICY.principles,
                         POLICY.availability, TODAY) == []


def test_refuses_two_sessions_same_day_same_sport():
    # Saturday allows 240min, so 60+60 alone would not trip availability;
    # only the duplicate-slot rule should catch this.
    saturday = date(2026, 9, 12)
    plan = WeekPlan(sessions=(
        session(saturday, Sport.RUN, minutes=60, name="AM"),
        session(saturday, Sport.RUN, minutes=60, name="PM"),
    ))
    v = [x for x in validate_plan(plan, state(), POLICY.principles,
                                  POLICY.availability, TODAY) if x.rule == "duplicate_slot"]
    assert len(v) == 1
    assert "2026-09-12" in v[0].detail
    assert "RUN" in v[0].detail
    assert "one session per sport per day" in v[0].detail


def test_accepts_two_sessions_same_day_different_sport():
    saturday = date(2026, 9, 12)
    plan = WeekPlan(sessions=(
        session(saturday, Sport.RUN, minutes=60, name="Run"),
        session(saturday, Sport.BIKE, minutes=60, name="Ride"),
    ))
    assert "duplicate_slot" not in rules(plan)


# --- empty_session: a session that would create a zero-length calendar event

def test_refuses_a_session_with_no_steps_in_its_only_block():
    """`Block("Main", 1, ())` has nothing for `_undetermined_duration` to
    inspect (no step to find a missing duration_s on) and nothing for
    `_non_positive_amount` to reject (no amount at all) — so without a
    dedicated rule this validates as a clean 0-minute session."""
    sess = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Empty",
                   intensity=Intensity.ENDURANCE,
                   blocks=(Block("Main", 1, ()),), notes="")
    assert sess.duration_s == 0, "fixture precondition: validates as zero minutes"
    assert "empty_session" in rules(WeekPlan(sessions=(sess,)))


def test_refuses_a_session_with_no_blocks_at_all():
    sess = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Empty",
                   intensity=Intensity.ENDURANCE, blocks=(), notes="")
    assert "empty_session" in rules(WeekPlan(sessions=(sess,)))


def test_a_week_of_step_less_sessions_is_not_silently_accepted():
    """End to end: without the rule this whole week validates clean at 0min,
    the same family of bypass already fixed for non_positive_amount."""
    def empty_session(day: date) -> Session:
        return Session(date=day, sport=Sport.RUN, name="Empty",
                       intensity=Intensity.ENDURANCE,
                       blocks=(Block("Main", 1, ()),), notes="")

    days = [date(2026, 9, 8) + timedelta(days=i) for i in range(6)]   # Tue..Sun
    plan = WeekPlan(sessions=tuple(empty_session(d) for d in days))
    violations = validate_plan(plan, state(), POLICY.principles,
                               POLICY.availability, TODAY)
    assert violations != []
    assert all(v.rule == "empty_session" for v in violations)
    assert len(violations) == len(days)


def test_empty_session_violation_names_the_session_and_date():
    sess = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Empty",
                   intensity=Intensity.ENDURANCE,
                   blocks=(Block("Main", 1, ()),), notes="")
    v = [x for x in rules_list(WeekPlan(sessions=(sess,))) if x.rule == "empty_session"][0]
    assert "Empty" in v.detail
    assert "2026-09-08" in v.detail


def test_accepts_a_session_with_a_real_step():
    step = Step(duration_s=1800, distance_m=None, target="65-75%", cadence=None)
    sess = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Fine",
                   intensity=Intensity.ENDURANCE,
                   blocks=(Block("Main", 1, (step,)),), notes="")
    assert "empty_session" not in rules(WeekPlan(sessions=(sess,)))


def test_empty_session_never_double_fires_with_undetermined_duration():
    """The two rules are mutually exclusive by construction:
    `_undetermined_duration` needs a step to find a missing duration_s on,
    while `_empty_session` only fires when no step exists at all. A session
    with a real (step-bearing) block that merely omits duration_s trips only
    `undetermined_duration`; a session with a step-less block trips only
    `empty_session` — never both for the same session, so the feedback the
    planner sees never carries two contradictory messages about one session."""
    no_duration_step = Step(duration_s=None, distance_m=None, target="65-75%", cadence=None)
    has_a_step = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Vague",
                         intensity=Intensity.ENDURANCE,
                         blocks=(Block("Main", 1, (no_duration_step,)),), notes="")
    fired = rules(WeekPlan(sessions=(has_a_step,)))
    assert fired == {"undetermined_duration"}

    no_steps = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Empty",
                       intensity=Intensity.ENDURANCE,
                       blocks=(Block("Main", 1, ()),), notes="")
    fired = rules(WeekPlan(sessions=(no_steps,)))
    assert fired == {"empty_session"}


# --- unusable_target ---------------------------------------------------------
#
# intervals.icu parses "65-75%" (bike, % FTP) into a real device power target,
# but a step written as "142-152bpm" is silently discarded: the parser reads
# the step's duration and drops the target on the floor, with no error
# anywhere. The result is a workout that reaches the athlete's watch as a bare
# duration with no HR or pace guidance at all. This rule refuses any target
# string that is not one of the syntaxes actually verified against the live
# API, so that silent failure can never reach the calendar.

def _plan_with_target(target: str, sport=Sport.RUN, name="S") -> WeekPlan:
    step = Step(duration_s=1800, distance_m=None, target=target, cadence=None)
    sess = Session(date=date(2026, 9, 8), sport=sport, name=name,
                   intensity=Intensity.ENDURANCE, blocks=(Block("Main", 1, (step,)),),
                   notes="")
    return WeekPlan(sessions=(sess,))


def test_refuses_the_exact_absolute_bpm_string_that_caused_this_bug():
    v = [x for x in rules_list(_plan_with_target("142-152bpm")) if x.rule == "unusable_target"]
    assert len(v) == 1
    assert "142-152bpm" in v[0].detail
    assert "S" in v[0].detail and "2026-09-08" in v[0].detail


@pytest.mark.parametrize("target", [
    "75-85% Pace",
    "4:58/km Pace",
    "Z2 Pace",
    "80-88% LTHR",
    "Z2 HR",
    "70-80% HR",
    "65-75%",
])
def test_accepts_every_verified_good_target_form(target):
    assert rules(_plan_with_target(target)) == set()


def test_accepts_bike_power_forms_unchanged():
    # These already worked before the fix and must keep working.
    assert rules(_plan_with_target("65-75%", sport=Sport.BIKE)) == set()
    assert rules(_plan_with_target("200-240w", sport=Sport.BIKE)) == set()
    assert rules(_plan_with_target("Z2", sport=Sport.BIKE)) == set()
    assert rules(_plan_with_target("Z3-Z4", sport=Sport.BIKE)) == set()


def test_cadence_is_not_part_of_target_validation():
    # Cadence is a separate Step field; it must never need to appear inside
    # "target" to pass, and a target with no cadence info must still validate.
    step = Step(duration_s=1800, distance_m=None, target="65-75%", cadence=90)
    sess = Session(date=date(2026, 9, 8), sport=Sport.BIKE, name="S",
                   intensity=Intensity.ENDURANCE, blocks=(Block("Main", 1, (step,)),),
                   notes="")
    assert rules(WeekPlan(sessions=(sess,))) == set()


@pytest.mark.parametrize("target", [
    "142-152bpm",
    "150bpm",
    "142-152 bpm",
    "150 BPM",
    "",
    "bad",
    "65-75",
    "Z2 LTHR",          # not a verified form
])
def test_refuses_every_unusable_form(target):
    assert "unusable_target" in rules(_plan_with_target(target))


def test_refuses_a_bpm_target_case_insensitively_and_with_whitespace():
    assert "unusable_target" in rules(_plan_with_target("  142-152BPM  "))


def test_unusable_target_detail_gives_a_correct_example_for_run():
    v = [x for x in rules_list(_plan_with_target("142-152bpm", sport=Sport.RUN))
         if x.rule == "unusable_target"][0]
    assert "pace" in v.detail.lower() or "hr" in v.detail.lower()


def test_unusable_target_detail_gives_a_correct_example_for_bike():
    v = [x for x in rules_list(_plan_with_target("142-152bpm", sport=Sport.BIKE))
         if x.rule == "unusable_target"][0]
    assert "%" in v.detail or "w" in v.detail.lower()


# --- mixed_target_family ------------------------------------------------------
#
# intervals.icu does not send FIT workouts to Garmin (Garmin doesn't permit
# it); it sends a script over the Garmin API instead, and a forum thread
# documents that intervals.icu "hasn't figured out yet how to send workouts
# over the Garmin API with multiple targets". A session combining, say,
# "22m Z2 HR" with "Strides 20s Z4-Z5 Pace" reaches the calendar and parses
# fine on intervals.icu, but Garmin shows "No targets" for every structured
# step — a silent failure identical in shape to the one unusable_target
# guards against, except here every individual target is independently
# valid; only the *mix* is the problem.

def _plan_with_targets(targets: list[str], sport=Sport.RUN, name="S",
                       day=date(2026, 9, 8)) -> WeekPlan:
    steps = tuple(Step(duration_s=600, distance_m=None, target=t, cadence=None)
                 for t in targets)
    sess = Session(date=day, sport=sport, name=name, intensity=Intensity.ENDURANCE,
                   blocks=(Block("Main", 1, steps),), notes="")
    return WeekPlan(sessions=(sess,))


def test_refuses_a_session_mixing_hr_and_pace_targets():
    v = [x for x in rules_list(_plan_with_targets(["70-80% HR", "4:58/km Pace"]))
         if x.rule == "mixed_target_family"]
    assert len(v) == 1
    assert "S" in v[0].detail and "2026-09-08" in v[0].detail
    assert "70-80% HR" in v[0].detail
    assert "4:58/km Pace" in v[0].detail


def test_refuses_a_session_mixing_power_and_pace_targets():
    assert "mixed_target_family" in rules(
        _plan_with_targets(["65-75%", "4:58/km Pace"], sport=Sport.BIKE))


def test_accepts_an_all_pace_run_mixing_absolute_and_percentage_pace():
    # Both "5:45-6:15/km Pace" and "75-85% Pace" are the pace family — an
    # absolute-vs-percentage distinction is not a family distinction.
    assert rules(_plan_with_targets(["5:45-6:15/km Pace", "75-85% Pace"])) == set()


def test_accepts_an_all_power_ride():
    assert rules(_plan_with_targets(["65-75%", "200-240w", "Z2"],
                                    sport=Sport.BIKE)) == set()


def test_accepts_an_all_hr_run():
    assert rules(_plan_with_targets(["70-80% HR", "Z2 HR", "80-88% LTHR"])) == set()


def test_a_single_step_session_always_passes_mixed_target_family():
    assert "mixed_target_family" not in rules(
        _plan_with_targets(["65-75%"], sport=Sport.BIKE))
    assert "mixed_target_family" not in rules(_plan_with_targets(["4:58/km Pace"]))


def test_mixed_target_family_ignores_steps_already_unusable():
    # An unusable target has no family at all; it must not be compared
    # against a legitimate step's family — that would pile a spurious
    # mixed_target_family violation on top of the unusable_target one that
    # already refuses this step.
    v = rules(_plan_with_targets(["65-75%", "142-152bpm"], sport=Sport.BIKE))
    assert "unusable_target" in v
    assert "mixed_target_family" not in v


# --- pace_target_without_threshold -------------------------------------------
#
# Diagnosed live: with no run threshold pace configured on intervals.icu, the
# Garmin export silently strips every pace target from a workout — the step
# reaches the athlete's watch as a bare duration, no error anywhere in the
# chain, even though workout_doc parses the pace ranges correctly on the
# intervals.icu side. This rule catches it before the workout is ever
# created, since fixing it after creation requires deleting and recreating
# the event (a simple update does not retrigger the export).

def _state_with_threshold_pace(threshold_pace_s_per_km: float | None) -> TrainingState:
    return TrainingState(
        today=TODAY, zones=Zones(250, threshold_pace_s_per_km, 190), ctl=50.0,
        atl=55.0, form=-5.0, weekly_duration_s=(0, 0, 0, 560 * 60),
        bike_hours_28d=10.0, run_km_28d=40.0, longest_run_km_28d=15.0,
        recent_activities=(),
    )


def test_refuses_a_pace_target_when_threshold_pace_is_not_set():
    plan = _plan_with_target("4:58/km Pace")
    st = _state_with_threshold_pace(None)
    v = [x for x in rules_list(plan, st) if x.rule == "pace_target_without_threshold"]
    assert len(v) == 1
    assert "S" in v[0].detail and "2026-09-08" in v[0].detail
    assert "threshold pace" in v[0].detail.lower()
    assert "hr" in v[0].detail.lower() or "lthr" in v[0].detail.lower()


def test_accepts_a_pace_target_when_threshold_pace_is_set():
    plan = _plan_with_target("4:58/km Pace")
    st = _state_with_threshold_pace(270.0)
    assert "pace_target_without_threshold" not in rules(plan, st)


def test_accepts_hr_only_session_when_threshold_pace_is_not_set():
    plan = _plan_with_target("70-80% HR")
    st = _state_with_threshold_pace(None)
    assert "pace_target_without_threshold" not in rules(plan, st)


def test_accepts_power_only_ride_when_threshold_pace_is_not_set():
    plan = _plan_with_target("200-240w", sport=Sport.BIKE)
    st = _state_with_threshold_pace(None)
    assert "pace_target_without_threshold" not in rules(plan, st)


# --- optional ramp, fixed weekly cap ----------------------------------------

def _rules_with(plan, st=None, **principle_overrides):
    principles = POLICY.principles.model_copy(update=principle_overrides)
    return {v.rule for v in validate_plan(plan, st or state(), principles,
                                          POLICY.availability, TODAY)}


def test_ramp_rule_is_skipped_when_disabled_in_policy():
    # Last week 60 min; a 10% ramp would refuse 300 min. With the ramp
    # disabled (null) the jump is the athlete's call, not the validator's.
    plan = WeekPlan(sessions=(session(date(2026, 9, 8), minutes=60),
                              session(date(2026, 9, 12), Sport.BIKE, 240),))
    assert "weekly_ramp" not in _rules_with(plan, state(last_week_minutes=60),
                                            max_weekly_ramp_pct=None)


def test_refuses_a_week_above_the_weekly_hour_cap():
    plan = WeekPlan(sessions=(session(date(2026, 9, 9), Sport.BIKE, 90),
                              session(date(2026, 9, 12), Sport.BIKE, 240),
                              session(date(2026, 9, 13), Sport.BIKE, 210),))
    # 540 min against a 8 h (480 min) cap
    assert "weekly_cap" in _rules_with(plan, max_weekly_ramp_pct=None,
                                       max_weekly_hours=8)


def test_a_week_at_the_weekly_hour_cap_is_accepted():
    plan = WeekPlan(sessions=(session(date(2026, 9, 9), Sport.BIKE, 30),
                              session(date(2026, 9, 12), Sport.BIKE, 240),
                              session(date(2026, 9, 13), Sport.BIKE, 210),))
    assert "weekly_cap" not in _rules_with(plan, max_weekly_ramp_pct=None,
                                           max_weekly_hours=8)


def test_weekly_cap_is_skipped_when_not_set():
    plan = WeekPlan(sessions=(session(date(2026, 9, 12), Sport.BIKE, 240),
                              session(date(2026, 9, 13), Sport.BIKE, 210),))
    assert "weekly_cap" not in _rules_with(plan, max_weekly_hours=None)
