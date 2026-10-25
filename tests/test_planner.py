import json
from datetime import date
from pathlib import Path

import pytest

from coach import planner
from coach.models import Intensity, Sport, TrainingState, Zones
from coach.planner import (OUTPUT_CONTRACT, PlannerError, build_prompt, parse_plan,
                           plan_week)
from coach.policy import load_policy
from coach.validate import Violation

ROOT = Path(__file__).resolve().parents[1]
POLICY = load_policy(ROOT)
TODAY = date(2026, 9, 5)

STATE = TrainingState(
    today=TODAY, zones=Zones(ftp_w=250, threshold_pace_s_per_km=270.0, max_hr=190),
    ctl=52.0, atl=61.0, form=-9.0, weekly_duration_s=(0, 18000, 21600, 25200),
    bike_hours_28d=14.5, run_km_28d=38.0, longest_run_km_28d=16.0,
    recent_activities=())

GOOD = {
    "sessions": [
        {"date": "2026-09-08", "sport": "RUN", "name": "Threshold 4x6",
         "intensity": "THRESHOLD", "notes": "Controlled.",
         "blocks": [
             {"label": "Warmup", "repeat": 1,
              "steps": [{"duration_s": 900, "distance_m": None,
                         "target": "65-75%", "cadence": None}]},
             {"label": "Main", "repeat": 4,
              "steps": [{"duration_s": 360, "distance_m": None,
                         "target": "95-100%", "cadence": None},
                        {"duration_s": 120, "distance_m": None,
                         "target": "60%", "cadence": None}]},
         ]}
    ]
}


def _with(**overrides) -> TrainingState:
    fields = {f: getattr(STATE, f) for f in STATE.__dataclass_fields__}
    fields.update(overrides)
    return TrainingState(**fields)


# --- build_prompt: brief-supplied assertions -------------------------------

def test_prompt_states_the_goal_race_and_days_remaining():
    p = build_prompt(POLICY, STATE, TODAY)
    assert "Example Autumn Marathon" in p
    assert "2026-10-11" in p
    assert "36 days" in p          # 2026-09-05 to 2026-10-11


def test_prompt_includes_the_hard_limits_the_validator_enforces():
    p = build_prompt(POLICY, STATE, TODAY)
    assert "10" in p and "ramp" in p.lower()
    assert "max_consecutive_hard_days" in p or "consecutive hard" in p.lower()
    assert "180" in p             # long run cap in minutes


def test_prompt_reports_current_state_and_availability():
    p = build_prompt(POLICY, STATE, TODAY)
    assert "52" in p and "-9" in p          # CTL and form
    assert "16.0" in p                      # longest run last 28d
    assert "monday" in p.lower()


def test_prompt_feeds_back_violations_on_a_retry():
    p = build_prompt(POLICY, STATE, TODAY,
                     feedback=[Violation("rest_days", "0 rest days planned, minimum is 1")])
    assert "rest_days" in p
    assert "0 rest days planned" in p
    assert "rejected" in p.lower()


# --- build_prompt: the controller ruling and the three newer guardrails ----

def test_prompt_requires_duration_on_every_step_and_allows_distance_alongside():
    p = build_prompt(POLICY, STATE, TODAY)
    assert "duration_s" in p
    assert "exactly one of" not in p.lower()          # the superseded contract
    lowered = p.lower()
    assert "every step" in lowered and "duration_s" in lowered
    assert "distance_m" in p and "alongside" in lowered


def test_prompt_names_every_validator_rule_so_feedback_maps_back():
    p = build_prompt(POLICY, STATE, TODAY)
    for rule in ("weekly_ramp", "rest_days", "consecutive_hard", "long_run_duration",
                 "long_run_share", "availability", "past_date", "write_window",
                 "plan_span", "duplicate_slot", "undetermined_duration",
                 "empty_session"):
        assert rule in p, rule


def test_prompt_requires_at_least_one_block_with_at_least_one_step():
    p = build_prompt(POLICY, STATE, TODAY)
    assert "empty_session" in p
    lowered = p.lower()
    assert "at least one block" in lowered and "at least one step" in lowered


def test_prompt_lists_the_seven_dates_to_plan_with_weekday_and_budget():
    p = build_prompt(POLICY, STATE, TODAY)
    # today is Saturday 2026-09-05; the week to plan is Sun 09-06 .. Sat 09-12
    for d in ("2026-09-06", "2026-09-07", "2026-09-08", "2026-09-09",
              "2026-09-10", "2026-09-11", "2026-09-12"):
        assert d in p, d
    assert "2026-09-05" in p                 # named as today
    assert "2026-09-13" not in p             # not part of the planned week
    assert "unavailable" in p.lower()        # Monday
    assert "210" in p and "240" in p         # Sun/Sat budgets
    assert "one session per sport per day" in p.lower()


def test_prompt_precomputes_the_ramp_ceiling_like_the_validator():
    p = build_prompt(POLICY, STATE, TODAY)
    # last complete week 25200s = 420 min, +10% = 462 min
    assert "420" in p and "462" in p


def test_prompt_uses_the_max_week_when_last_week_is_zero_like_the_validator():
    p = build_prompt(POLICY, _with(weekly_duration_s=(18000, 21600, 25200, 0)), TODAY)
    assert "462" in p


def test_prompt_says_the_ramp_rule_is_moot_without_history():
    p = build_prompt(POLICY, _with(weekly_duration_s=(0, 0, 0, 0)), TODAY)
    assert "no training history" in p.lower()


def test_prompt_states_zones_in_device_units():
    p = build_prompt(POLICY, STATE, TODAY)
    assert "250 W" in p
    assert "4:30/km" in p        # 270 s/km
    assert "190 bpm" in p


def test_prompt_degrades_sensibly_when_threshold_pace_is_unset():
    real_zones = Zones(ftp_w=250, threshold_pace_s_per_km=None, max_hr=196, run_lthr=178)
    p = build_prompt(POLICY, _with(zones=real_zones), TODAY)
    assert "None" not in p
    assert "178" in p and "196" in p
    assert "bpm" in p
    assert "not set" in p.lower()


def test_prompt_never_prints_a_bare_none_for_missing_fitness_numbers():
    p = build_prompt(POLICY, _with(ctl=None, atl=None, form=None,
                                   zones=Zones(None, None, None)), TODAY)
    assert "None" not in p


# --- parse_plan --------------------------------------------------------------

def test_parse_builds_a_week_plan():
    plan = parse_plan(json.dumps(GOOD))
    s = plan.sessions[0]
    assert s.date == date(2026, 9, 8)
    assert s.sport is Sport.RUN
    assert s.intensity is Intensity.THRESHOLD
    assert len(s.blocks) == 2
    assert s.blocks[1].repeat == 4
    assert s.duration_s == 900 + 4 * (360 + 120)


def test_parse_tolerates_prose_around_the_json():
    raw = "Here is the week:\n```json\n" + json.dumps(GOOD) + "\n```\nHope that helps."
    assert parse_plan(raw).sessions[0].name == "Threshold 4x6"


def test_parse_tolerates_braces_in_the_surrounding_prose():
    raw = "Plan for {the athlete}:\n" + json.dumps(GOOD) + "\nNotes: {none}."
    assert parse_plan(raw).sessions[0].name == "Threshold 4x6"


def test_parse_rejects_an_unknown_intensity():
    bad = json.loads(json.dumps(GOOD))
    bad["sessions"][0]["intensity"] = "SUPERHARD"
    with pytest.raises(PlannerError, match="SUPERHARD"):
        parse_plan(json.dumps(bad))


def test_parse_rejects_output_containing_no_json():
    with pytest.raises(PlannerError, match="no JSON"):
        parse_plan("I could not produce a plan.")


def test_parse_accepts_an_explicitly_empty_week():
    assert parse_plan(json.dumps({"sessions": []})).sessions == ()


def test_parse_rejects_an_object_without_a_sessions_list():
    with pytest.raises(PlannerError, match="sessions"):
        parse_plan(json.dumps({"error": "could not plan"}))


def test_parse_rejects_a_rest_session_the_contract_says_to_omit():
    bad = json.loads(json.dumps(GOOD))
    bad["sessions"][0]["intensity"] = "REST"
    with pytest.raises(PlannerError, match="REST"):
        parse_plan(json.dumps(bad))


def test_parse_rejects_a_sport_the_contract_does_not_offer():
    bad = json.loads(json.dumps(GOOD))
    bad["sessions"][0]["sport"] = "OTHER"
    with pytest.raises(PlannerError, match="OTHER"):
        parse_plan(json.dumps(bad))


def test_parse_rejects_an_unparseable_date():
    bad = json.loads(json.dumps(GOOD))
    bad["sessions"][0]["date"] = "next Tuesday"
    with pytest.raises(PlannerError, match="date"):
        parse_plan(json.dumps(bad))


def test_parse_keeps_a_step_that_carries_both_duration_and_distance():
    both = json.loads(json.dumps(GOOD))
    both["sessions"][0]["blocks"][0]["steps"][0]["distance_m"] = 3000
    step = parse_plan(json.dumps(both)).sessions[0].blocks[0].steps[0]
    assert step.duration_s == 900 and step.distance_m == 3000


def test_parse_passes_a_missing_duration_through_for_the_validator_to_refuse():
    """Policy is the validator's job: parse must not hide the breach."""
    missing = json.loads(json.dumps(GOOD))
    missing["sessions"][0]["blocks"][0]["steps"][0]["duration_s"] = None
    step = parse_plan(json.dumps(missing)).sessions[0].blocks[0].steps[0]
    assert step.duration_s is None


def test_parse_coerces_whole_number_floats_and_rejects_garbage_numbers():
    floaty = json.loads(json.dumps(GOOD))
    floaty["sessions"][0]["blocks"][0]["steps"][0]["duration_s"] = 900.0
    assert parse_plan(json.dumps(floaty)).sessions[0].blocks[0].steps[0].duration_s == 900

    garbage = json.loads(json.dumps(GOOD))
    garbage["sessions"][0]["blocks"][0]["steps"][0]["duration_s"] = "fifteen minutes"
    with pytest.raises(PlannerError, match="duration_s"):
        parse_plan(json.dumps(garbage))


# --- plan_week ---------------------------------------------------------------

def test_plan_week_passes_the_prompt_to_the_runner_and_parses_the_reply():
    seen = {}

    def runner(prompt: str) -> str:
        seen["prompt"] = prompt
        return json.dumps(GOOD)

    plan = plan_week(POLICY, STATE, TODAY, runner=runner)
    assert "Example Autumn Marathon" in seen["prompt"]
    assert plan.sessions[0].name == "Threshold 4x6"


def test_plan_week_forwards_feedback_into_the_prompt():
    seen = {}

    def runner(prompt: str) -> str:
        seen["prompt"] = prompt
        return json.dumps(GOOD)

    plan_week(POLICY, STATE, TODAY,
              feedback=[Violation("plan_span", "plan spans 9 days")], runner=runner)
    assert "plan spans 9 days" in seen["prompt"]


def test_plan_week_wraps_runner_failure_in_PlannerError():
    def runner(prompt: str) -> str:
        raise OSError("claude not found")

    with pytest.raises(PlannerError, match="claude"):
        plan_week(POLICY, STATE, TODAY, runner=runner)


# --- policy: the field the prompt reads -------------------------------------

def test_policy_exposes_power_meter_for_the_prompt():
    assert POLICY.athlete.equipment_power_meter is True
    assert "Power meter: yes" in build_prompt(POLICY, STATE, TODAY)


# --- malformed structures are retryable PlannerErrors, not AttributeErrors ---
#
# Each payload below was verified to raise a bare AttributeError before the
# fix. AttributeError is not a PlannerError, so it escaped the agent's retry
# loop AND its outer exception handler: the run died with no audit log and no
# notification. All three are plausible LLM output.

@pytest.mark.parametrize("payload, was", [
    ({"sessions": ["rest day"]},
     "AttributeError: 'str' object has no attribute 'get'"),
    ({"sessions": [{"date": "2026-09-08", "sport": "RUN", "name": "x",
                    "intensity": "ENDURANCE", "blocks": "none"}]},
     "AttributeError: 'str' object has no attribute 'get'"),
    ({"sessions": [{"date": "2026-09-08", "sport": "RUN", "name": "x",
                    "intensity": "ENDURANCE",
                    "blocks": [{"label": "Main", "repeat": 1, "steps": [1, 2]}]}]},
     "AttributeError: 'int' object has no attribute 'get'"),
])
def test_malformed_plan_structures_raise_plannererror(payload, was):
    with pytest.raises(PlannerError):
        parse_plan(json.dumps(payload))


def test_a_non_object_block_entry_raises_plannererror():
    payload = {"sessions": [{"date": "2026-09-08", "sport": "RUN", "name": "x",
                             "intensity": "ENDURANCE", "blocks": ["Main"]}]}
    with pytest.raises(PlannerError, match="must be a JSON object"):
        parse_plan(json.dumps(payload))


def test_a_non_list_sessions_entry_still_raises_plannererror():
    with pytest.raises(PlannerError, match="must be a JSON array"):
        parse_plan(json.dumps({"sessions": [
            {"date": "2026-09-08", "sport": "RUN", "name": "x",
             "intensity": "ENDURANCE", "blocks": {"label": "Main"}}]}))


def test_missing_blocks_or_steps_are_still_tolerated_as_empty():
    plan = parse_plan(json.dumps({"sessions": [
        {"date": "2026-09-08", "sport": "RUN", "name": "x",
         "intensity": "ENDURANCE"}]}))
    assert plan.sessions[0].blocks == ()


# --- M6: the prompt's ramp ceiling is the validator's, by construction ------

def test_the_prompt_ramp_ceiling_matches_the_validator(monkeypatch):
    from coach.validate import ramp_allowance_s
    line = planner._ramp_line(STATE, POLICY.principles)
    allowed = ramp_allowance_s(STATE, POLICY.principles)
    assert allowed is not None
    assert f"{int(allowed // 60)} min" in line


def test_the_prompt_describes_the_baseline_as_the_most_recent_complete_week():
    line = planner._ramp_line(STATE, POLICY.principles)
    assert "most recent complete week" in line
    assert "reference week" not in line


def test_the_prompt_requires_positive_amounts():
    p = build_prompt(POLICY, STATE, TODAY)
    assert "non_positive_amount" in p
    assert "POSITIVE" in p


# --- target-syntax fix: absolute bpm is silently discarded by intervals.icu --

def test_output_contract_never_suggests_absolute_bpm_as_a_valid_form():
    lowered = OUTPUT_CONTRACT.lower()
    # "bpm" may appear only as part of an explicit warning not to use it,
    # never as an example of a target the model should emit.
    assert "150-160bpm" not in lowered and "140-150bpm" not in lowered
    for line in lowered.splitlines():
        if "bpm" in line:
            assert "never" in line


def test_output_contract_states_the_verified_bike_grammar():
    lowered = OUTPUT_CONTRACT.lower()
    assert "% of ftp" in lowered or "ftp" in lowered
    assert "watt" in lowered
    assert "zone" in lowered
    assert "z2" in lowered or "z3-z4" in lowered.replace(" ", "") or "power zone" in lowered


def test_output_contract_states_the_verified_run_grammar():
    lowered = OUTPUT_CONTRACT.lower()
    assert "pace" in lowered
    assert "lthr" in lowered
    assert "% hr" in lowered or "hr\"" in lowered or "heart" in lowered


def test_output_contract_prefers_absolute_pace_for_running():
    lowered = OUTPUT_CONTRACT.lower()
    assert "prefer" in lowered and "absolute pace" in lowered


def test_output_contract_warns_bpm_is_silently_discarded():
    lowered = OUTPUT_CONTRACT.lower()
    assert "silently discard" in lowered or "discarded" in lowered
    assert "never" in lowered


def test_prompt_states_the_athletes_actual_threshold_pace_for_computing_percentages():
    p = build_prompt(POLICY, STATE, TODAY)
    # STATE has threshold_pace_s_per_km=270.0 -> 4:30/km
    assert "4:30/km" in p
    assert "threshold pace" in p.lower()


def test_prompt_hr_fallback_uses_correct_syntax_never_bpm_when_pace_is_unset():
    real_zones = Zones(ftp_w=250, threshold_pace_s_per_km=None, max_hr=196, run_lthr=178)
    p = build_prompt(POLICY, _with(zones=real_zones), TODAY)
    lowered = p.lower()
    # the fallback guidance text itself must use the real syntax, not bpm
    assert "% lthr" in lowered or "lthr" in lowered
    assert "z2 hr" in lowered or "hr zone" in lowered or "hr\"" in lowered


def test_prompt_bike_hr_fallback_also_avoids_bpm_syntax_when_no_ftp():
    zones_no_ftp = Zones(ftp_w=None, threshold_pace_s_per_km=270.0, max_hr=190, run_lthr=178)
    p = build_prompt(POLICY, _with(zones=zones_no_ftp), TODAY)
    # the FTP anchor line describing bike-without-power guidance must not
    # tell the model to use bare bpm for bike targets either
    ftp_line = next(line for line in p.splitlines() if line.startswith("- FTP:"))
    assert "bpm" not in ftp_line.lower()


# --- athlete run-target preference (pace vs heart rate) --------------------

def _with_run_target_type(run_target_type: str):
    """POLICY with athlete.run_target_type overridden, everything else kept."""
    athlete = POLICY.athlete.model_copy(update={"run_target_type": run_target_type})
    return POLICY.model_copy(update={"athlete": athlete})


def test_prompt_demands_pace_targets_when_preference_is_pace_and_threshold_is_set():
    # STATE has threshold_pace_s_per_km=270.0, and POLICY's athlete preference
    # is "pace" (policy/athlete.yaml) -> the prompt must instruct pace-only.
    p = build_prompt(_with_run_target_type("pace"), STATE, TODAY)
    lowered = p.lower()
    assert "every run step must use a pace target" in lowered
    assert "never heart rate" in lowered


def test_prompt_falls_back_to_heart_rate_when_pace_preferred_but_threshold_unset():
    real_zones = Zones(ftp_w=250, threshold_pace_s_per_km=None, max_hr=196, run_lthr=178)
    p = build_prompt(_with_run_target_type("pace"), _with(zones=real_zones), TODAY)
    lowered = p.lower()
    assert "every run step must use a pace target" not in lowered
    assert "every run step must use a heart-rate target" in lowered


def test_prompt_asks_for_heart_rate_when_preference_is_hr():
    p = build_prompt(_with_run_target_type("hr"), STATE, TODAY)
    lowered = p.lower()
    assert "every run step must use a heart-rate target" in lowered
    assert "every run step must use a pace target" not in lowered


# --- optional ramp, fixed weekly cap ----------------------------------------

def _policy_with(**principle_overrides):
    return POLICY.model_copy(update={
        "principles": POLICY.principles.model_copy(update=principle_overrides)})


def test_prompt_omits_the_ramp_limit_when_disabled():
    p = build_prompt(_policy_with(max_weekly_ramp_pct=None), STATE, TODAY)
    assert "[weekly_ramp]" not in p
    assert "462" not in p


def test_prompt_states_the_weekly_hour_cap_in_minutes():
    p = build_prompt(_policy_with(max_weekly_ramp_pct=None, max_weekly_hours=8),
                     STATE, TODAY)
    assert "[weekly_cap]" in p
    assert "480 min" in p


def test_prompt_has_no_weekly_cap_line_when_unset():
    p = build_prompt(POLICY, STATE, TODAY)
    assert "[weekly_cap]" not in p
