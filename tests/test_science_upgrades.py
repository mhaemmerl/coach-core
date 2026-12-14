"""Tests for evidence-based upgrades: llm error reporting, STRENGTH sport,
7-day wellness trends, single-run jump guardrail, and ERG-only/prompt guidance."""
from __future__ import annotations

from datetime import date, time, timedelta
from types import SimpleNamespace

import httpx
import pytest

from coach.config import MissingCredentials, Settings
from coach.icu import IcuDataSource
from coach.llm import (DEFAULT_GEMINI_MODEL, ClaudeCliProvider,
                       GeminiApiProvider, provider_from_env)
from coach.models import (Activity, Block, Intensity, Session, Sport, Step,
                          WeekPlan, WellnessEntry, Zones)
from coach.planner import PlannerError, build_prompt, parse_plan
from coach.policy import (Athlete, Availability, DayAvailability, Goals,
                          LongRunLimits, Policy, Principles, Race, Scheduling,
                          WEEKDAYS)
from coach.state import derive_state
from coach.validate import validate_plan

TODAY = date(2026, 11, 29)


def _policy(*, erg_only: bool = False, max_single_jump_pct: float | None = None,
            max_weekly_hours: float | None = 8.0,
            count_strength_in_weekly_cap: bool = True) -> Policy:
    days = {d: DayAvailability(available=True, max_minutes=240, indoor_ok=True)
            for d in WEEKDAYS}
    sched = Scheduling(
        timezone="Europe/Berlin",
        morning_earliest=time(6, 0),
        morning_must_end_by=time(8, 15),
        morning_max_minutes=75,
        evening_earliest=time(18, 30),
        evening_must_end_by=time(22, 0),
        weekend_start=time(9, 0),
        weekend_days=["saturday", "sunday"],
        same_day_gap_minutes=30,
    )
    return Policy(
        athlete=Athlete(
            sport_priority_primary=Sport.BIKE,
            sport_priority_secondary=Sport.RUN,
            bike_indoor_ok=True,
            long_run_day="sunday",
            quality_run_days=["tuesday"],
            run_target_type="hr",
            equipment_power_meter=True,
            equipment_trainer_erg_only=erg_only,
        ),
        goals=Goals(races=[Race(name="Mallorca 312", date=date(2027, 4, 24),
                                sport=Sport.BIKE, priority="A")]),
        availability=Availability(days=days, scheduling=sched),
        principles=Principles(
            max_weekly_ramp_pct=None,
            max_weekly_hours=max_weekly_hours,
            count_strength_in_weekly_cap=count_strength_in_weekly_cap,
            min_rest_days_per_week=1,
            max_consecutive_hard_days=1,
            long_run=LongRunLimits(
                max_duration_min=60,
                max_share_of_weekly_run_time=0.60,
                max_single_jump_pct=max_single_jump_pct,
            ),
            write_window_days=14,
            max_changes_per_run=16,
            missed_session_policy="absorb",
        ),
    )


def test_llm_error_includes_stdout_when_stderr_empty():
    def fake_runner(_argv, _timeout):
        return SimpleNamespace(returncode=1, stderr="", stdout="Not logged in · Please run /login")

    provider = ClaudeCliProvider(runner=fake_runner)
    with pytest.raises(PlannerError, match="Please run /login"):
        provider("hello")


def test_llm_error_combines_stderr_and_stdout():
    def fake_runner(_argv, _timeout):
        return SimpleNamespace(returncode=2, stderr="err line", stdout="out line")

    provider = ClaudeCliProvider(runner=fake_runner)
    with pytest.raises(PlannerError, match=r"err line \| out line"):
        provider("hello")


def test_strength_sport_mapping_and_parsing():
    assert Sport.from_icu("WeightTraining") is Sport.STRENGTH
    assert Sport.from_icu("Workout") is Sport.STRENGTH
    assert Sport.STRENGTH.to_icu() == "WeightTraining"

    raw = """{"sessions": [{
        "date": "2026-12-01",
        "sport": "STRENGTH",
        "name": "Full body strength",
        "intensity": "ENDURANCE",
        "notes": "Heavy lower + general upper",
        "blocks": [{"label": "Main", "repeat": 1,
                    "steps": [{"duration_s": 2700, "distance_m": null,
                               "target": "3x6RM", "cadence": null}]}]
    }]}"""
    plan = parse_plan(raw)
    assert len(plan.sessions) == 1
    assert plan.sessions[0].sport is Sport.STRENGTH


def test_strength_validation_and_weekly_cap_toggle():
    zones = Zones(ftp_w=260, threshold_pace_s_per_km=None, max_hr=185, run_lthr=165)
    state = derive_state([], zones, TODAY)
    bike = Session(
        date=date(2026, 11, 30), sport=Sport.BIKE, name="Long Z2",
        intensity=Intensity.ENDURANCE, notes="",
        blocks=(Block("Main", 1, (Step(4 * 3600, None, "65-75%", None),)),),
    )
    bike2 = Session(
        date=date(2026, 12, 2), sport=Sport.BIKE, name="Z2",
        intensity=Intensity.ENDURANCE, notes="",
        blocks=(Block("Main", 1, (Step(4 * 3600, None, "65-75%", None),)),),
    )
    strength = Session(
        date=date(2026, 12, 1), sport=Sport.STRENGTH, name="Gym",
        intensity=Intensity.ENDURANCE, notes="",
        blocks=(Block("Main", 1, (Step(3600, None, "3x6RM heavy", None),)),),
    )
    plan = WeekPlan(sessions=(bike, strength, bike2))

    # Counted in weekly cap -> 9h > 8h rejected; no target violation on STRENGTH
    p_in = _policy(max_weekly_hours=8.0, count_strength_in_weekly_cap=True)
    v_in = validate_plan(plan, state, p_in.principles, p_in.availability, TODAY)
    assert [v.rule for v in v_in] == ["weekly_cap"]

    # Excluded from weekly cap -> 8h bike <= 8h accepted cleanly
    p_out = _policy(max_weekly_hours=8.0, count_strength_in_weekly_cap=False)
    v_out = validate_plan(plan, state, p_out.principles, p_out.availability, TODAY)
    assert v_out == []


def test_wellness_parsing_and_7d_vs_60d_summary():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/wellness")
        return httpx.Response(200, json=[
            {"id": "2026-11-28", "restingHR": 44, "hrv": 62.0, "sleepSecs": 27000,
             "readiness": 8, "fatigue": 2},
            {"id": "2026-11-29", "restingHR": 46, "hrv": 58.0, "sleepSecs": 25200,
             "readiness": 6, "fatigue": 3},
            {"id": "bad-date", "restingHR": 50},
            "not-a-dict",
        ])

    s = Settings(athlete_id="i1", api_key="k", base_url="https://example.test/api/v1")
    ds = IcuDataSource(s)
    ds._client = httpx.Client(base_url=s.base_url, transport=httpx.MockTransport(handler))
    entries = ds.get_wellness(date(2026, 11, 20), TODAY)
    assert len(entries) == 2
    assert entries[0].resting_hr == 44 and entries[1].hrv == 58.0

    # Add baseline entries 20 days earlier
    all_entries = [
        WellnessEntry(day=TODAY - timedelta(days=20), resting_hr=42, hrv=70.0, sleep_s=28800),
        WellnessEntry(day=TODAY - timedelta(days=19), resting_hr=43, hrv=68.0, sleep_s=28800),
        *entries,
    ]
    zones = Zones(ftp_w=260, threshold_pace_s_per_km=None, max_hr=185, run_lthr=165)
    state = derive_state([], zones, TODAY, wellness=all_entries)
    assert state.wellness is not None
    assert state.wellness.days_7d == 2
    assert state.wellness.hrv_7d == 60.0
    assert state.wellness.hrv_baseline == 64.5
    assert state.wellness.hrv_baseline_sd is not None
    assert state.wellness.rhr_7d == 45.0
    assert state.wellness.sleep_h_7d == 7.25

    prompt = build_prompt(_policy(), state, TODAY)
    assert "Wellness (7-day trend, n=2d):" in prompt
    assert "HRV 7d 60.0 vs 60d 64.5" in prompt
    assert "false fitness" in prompt


def test_single_run_jump_guardrail():
    zones = Zones(ftp_w=260, threshold_pace_s_per_km=None, max_hr=185, run_lthr=165)
    past_run = Activity(
        id="r1", date=TODAY - timedelta(days=5), sport=Sport.RUN,
        moving_time_s=30 * 60, distance_m=5000.0, training_load=30,
        average_hr=140, average_power_w=None,
    )
    state = derive_state([past_run], zones, TODAY)
    assert state.longest_run_s_28d == 1800

    p = _policy(max_single_jump_pct=15.0)
    # 40 min > 30 * 1.15 (34.5 min) -> rejected
    too_long = WeekPlan(sessions=(Session(
        date=date(2026, 12, 1), sport=Sport.RUN, name="Run",
        intensity=Intensity.ENDURANCE, notes="",
        blocks=(Block("Main", 1, (Step(40 * 60, None, "Z2 HR", None),)),),
    ),))
    violations = validate_plan(too_long, state, p.principles, p.availability, TODAY)
    assert [v.rule for v in violations] == ["long_run_jump"]

    # 34 min <= 34.5 min -> accepted
    ok_run = WeekPlan(sessions=(Session(
        date=date(2026, 12, 1), sport=Sport.RUN, name="Run",
        intensity=Intensity.ENDURANCE, notes="",
        blocks=(Block("Main", 1, (Step(34 * 60, None, "Z2 HR", None),)),),
    ),))
    assert validate_plan(ok_run, state, p.principles, p.availability, TODAY) == []

    prompt = build_prompt(p, state, TODAY)
    assert "[long_run_jump]" in prompt


def test_trainer_erg_only_flag_and_prompt_guidance():
    athlete_default = Athlete.from_yaml({
        "sport_priority": {"primary": "BIKE", "secondary": "RUN"},
        "session_preferences": {
            "bike_indoor_ok": True,
            "long_run_day": "sunday",
            "quality_run_days": ["tuesday"],
            "run_target_type": "hr",
        },
        "equipment": {"power_meter": True},
    })
    assert athlete_default.equipment_trainer_erg_only is False

    zones = Zones(ftp_w=260, threshold_pace_s_per_km=None, max_hr=185, run_lthr=165)
    state = derive_state([], zones, TODAY)
    prompt_erg = build_prompt(_policy(erg_only=True), state, TODAY)
    assert "Trainer ERG-only (no shifting): yes." in prompt_erg
    assert "30/15 short intervals" in prompt_erg

    prompt_normal = build_prompt(_policy(erg_only=False), state, TODAY)
    assert "Trainer ERG-only" not in prompt_normal


def test_gemini_provider_request_and_thought_filtering():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1beta/models/gemini-4-neon:generateContent"
        assert "key=" not in str(request.url)
        assert request.headers["x-goog-api-key"] == "test-key"
        return httpx.Response(200, json={
            "candidates": [{
                "content": {
                    "parts": [
                        {"text": "internal reasoning", "thought": True},
                        {"text": '{"sessions": []}'},
                    ]
                }
            }]
        })

    client = httpx.Client(
        base_url="https://example.test/v1beta",
        transport=httpx.MockTransport(handler),
    )
    provider = GeminiApiProvider(api_key="test-key", model="gemini-4-neon", client=client)
    assert provider("plan week") == '{"sessions": []}'


def test_gemini_provider_errors_and_env_selection(monkeypatch: pytest.MonkeyPatch):
    def fail_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="quota exceeded")

    client = httpx.Client(
        base_url="https://example.test/v1beta",
        transport=httpx.MockTransport(fail_handler),
    )
    provider = GeminiApiProvider(api_key="test-key", client=client)
    with pytest.raises(PlannerError, match="gemini returned 429"):
        provider("plan week")

    monkeypatch.setenv("COACH_LLM", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("COACH_LLM_MODEL", raising=False)
    with pytest.raises(MissingCredentials, match="GEMINI_API_KEY"):
        provider_from_env()

    monkeypatch.setenv("GEMINI_API_KEY", "abc123")
    selected = provider_from_env()
    assert isinstance(selected, GeminiApiProvider)
    assert selected._model == DEFAULT_GEMINI_MODEL

    monkeypatch.setenv("COACH_LLM_MODEL", "gemini-4-carbon")
    selected_custom = provider_from_env()
    assert isinstance(selected_custom, GeminiApiProvider)
    assert selected_custom._model == "gemini-4-carbon"
