"""Tests for the interactive ``coach init`` onboarding wizard."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from coach.init import run_init
from coach.models import Sport
from coach.policy import load_policy


def test_init_with_all_defaults_creates_valid_policy(tmp_path: Path):
    out: list[str] = []
    rc = run_init(
        tmp_path,
        input_fn=lambda _prompt: "",
        output_fn=out.append,
        today=date(2026, 12, 14),
    )
    assert rc == 0
    policy = load_policy(tmp_path)
    assert policy.athlete.sport_priority_primary is Sport.BIKE
    assert policy.athlete.equipment_trainer_erg_only is False
    assert policy.principles.max_weekly_hours == 8.0
    assert policy.principles.max_consecutive_hard_days == 1
    assert policy.principles.long_run.max_single_jump_pct == 15
    assert not (tmp_path / ".env").exists()
    assert any("coach doctor" in line for line in out)


def test_init_custom_answers_and_env(tmp_path: Path):
    answers = iter([
        "BIKE",           # primary sport
        "y",              # indoor ok
        "y",              # power meter
        "y",              # ERG-only
        "pace",           # run target
        "Alpine Fondo",   # race name
        "2027-06-20",     # race date
        "BIKE",           # race sport
        "200km hilly",    # notes
        "10",             # max weekly hours
        "1",              # min rest days
        "1",              # max consecutive hard
        "50",             # long run max duration
        "y",              # jump cap
        "y",              # include strength
        "n",              # count strength in weekly cap
        "Europe/Zurich",  # timezone
        "120",            # weekday min
        "240",            # weekend min
        "y",              # configure .env now
        "i99999",         # athlete id
        "secret-key",     # api key
    ])
    rc = run_init(
        tmp_path,
        input_fn=lambda _prompt: next(answers),
        output_fn=lambda _msg: None,
        today=date(2026, 12, 14),
    )
    assert rc == 0
    policy = load_policy(tmp_path)
    assert policy.athlete.equipment_trainer_erg_only is True
    assert policy.athlete.run_target_type == "pace"
    assert policy.goals.races[0].name == "Alpine Fondo"
    assert "STRENGTH" in policy.goals.races[0].notes
    assert policy.principles.max_weekly_hours == 10.0
    assert policy.principles.count_strength_in_weekly_cap is False
    assert policy.availability.scheduling.timezone == "Europe/Zurich"
    assert policy.availability.for_weekday(0).max_minutes == 120
    assert policy.availability.for_weekday(5).max_minutes == 240
    env_text = (tmp_path / ".env").read_text()
    assert "INTERVALS_ATHLETE_ID=i99999" in env_text
    assert "INTERVALS_API_KEY=secret-key" in env_text


def test_init_refuses_overwrite_without_force(tmp_path: Path):
    assert run_init(tmp_path, input_fn=lambda _: "", output_fn=lambda _: None) == 0
    out: list[str] = []
    assert run_init(tmp_path, input_fn=lambda _: "", output_fn=out.append) == 1
    assert any("--force" in line for line in out)
    assert run_init(tmp_path, force=True, input_fn=lambda _: "", output_fn=lambda _: None) == 0
