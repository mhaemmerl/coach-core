"""Interactive onboarding wizard: ``coach init``.

Creates ``policy/{athlete,goals,availability,principles}.yaml`` (and optionally
``.env``) from a short guided questionnaire, then validates the generated
policy with ``load_policy`` so a new athlete cannot start with a broken config.

I/O is injected (``input_fn`` / ``output_fn``) so the wizard is fully testable
without a terminal or network.
"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Callable

import yaml

from coach.policy import WEEKDAYS, load_policy

InputFn = Callable[[str], str]
OutputFn = Callable[[str], None]


def _ask(prompt: str, default: str, input_fn: InputFn) -> str:
    raw = input_fn(f"{prompt} [{default}]: ").strip()
    return raw if raw else default


def _ask_bool(prompt: str, default: bool, input_fn: InputFn) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        raw = input_fn(f"{prompt} [{hint}]: ").strip().lower()
        if not raw:
            return default
        if raw in {"y", "yes", "j", "ja"}:
            return True
        if raw in {"n", "no", "nein"}:
            return False


def _ask_choice(prompt: str, choices: tuple[str, ...], default: str,
                input_fn: InputFn) -> str:
    allowed = {c.lower(): c for c in choices}
    opts = "/".join(choices)
    while True:
        raw = input_fn(f"{prompt} ({opts}) [{default}]: ").strip().lower()
        if not raw:
            return default
        if raw in allowed:
            return allowed[raw]


def _ask_int(prompt: str, default: int, input_fn: InputFn, *,
             minimum: int = 0) -> int:
    while True:
        raw = input_fn(f"{prompt} [{default}]: ").strip()
        if not raw:
            return default
        try:
            val = int(raw)
        except ValueError:
            continue
        if val >= minimum:
            return val


def _ask_float(prompt: str, default: float, input_fn: InputFn, *,
               minimum: float = 0.0) -> float:
    while True:
        raw = input_fn(f"{prompt} [{default:g}]: ").strip()
        if not raw:
            return default
        try:
            val = float(raw)
        except ValueError:
            continue
        if val >= minimum:
            return val


def _ask_date(prompt: str, default: date, input_fn: InputFn) -> date:
    while True:
        raw = input_fn(f"{prompt} (YYYY-MM-DD) [{default.isoformat()}]: ").strip()
        if not raw:
            return default
        try:
            return date.fromisoformat(raw)
        except ValueError:
            continue


def run_init(root: Path, *, force: bool = False,
             input_fn: InputFn = input,
             output_fn: OutputFn = print,
             today: date | None = None) -> int:
    """Guide the user through initial setup and write validated policy files."""
    today = today or date.today()
    policy_dir = root / "policy"
    existing = [p for p in (
        policy_dir / "athlete.yaml",
        policy_dir / "goals.yaml",
        policy_dir / "availability.yaml",
        policy_dir / "principles.yaml",
    ) if p.exists()]
    if existing and not force:
        output_fn(
            f"Refusing to overwrite existing policy files in {policy_dir}. "
            f"Re-run with --force to replace them."
        )
        return 1

    output_fn("coach init — interactive setup (press Enter to accept defaults)\n")

    # 1. Sports & equipment
    primary = _ask_choice("Primary sport", ("BIKE", "RUN"), "BIKE", input_fn)
    secondary = "RUN" if primary == "BIKE" else "BIKE"
    indoor_ok = _ask_bool("Indoor cycling allowed", True, input_fn)
    power_meter = _ask_bool("Cycling power meter available", True, input_fn)
    erg_only = _ask_bool("Indoor trainer is ERG-only (no shifting)", False, input_fn) if indoor_ok else False
    run_target = _ask_choice("Run workout targets", ("hr", "pace"), "hr", input_fn)

    # 2. Goal race
    default_race_date = today + timedelta(days=120)
    race_name = _ask("Goal race name", "Target Event", input_fn)
    race_date = _ask_date("Goal race date", default_race_date, input_fn)
    race_sport = _ask_choice("Goal race sport", ("BIKE", "RUN"), primary, input_fn)
    race_notes = _ask("Short goal notes (e.g. distance, elevation, focus)", "", input_fn)

    # 3. Weekly budget & guardrails
    max_hours = _ask_float("Weekly training cap in hours (bike + run)", 8.0, input_fn, minimum=1.0)
    min_rest = _ask_int("Minimum full rest days per week", 1, input_fn, minimum=0)
    max_hard = _ask_int("Max consecutive hard days (1 = >=48h recovery)", 1, input_fn, minimum=1)
    long_run_max = _ask_int("Max single run duration in minutes", 60, input_fn, minimum=15)
    use_jump_cap = _ask_bool("Enable single-run jump cap (+15% above 28d longest run)", True, input_fn)
    include_strength = _ask_bool("Plan strength sessions (STRENGTH) alongside endurance", False, input_fn)
    count_strength = (
        _ask_bool("Count STRENGTH inside the weekly hour cap", False, input_fn)
        if include_strength else True
    )

    # 4. Availability
    tz = _ask("Timezone (IANA)", "Europe/Berlin", input_fn)
    weekday_min = _ask_int("Typical weekday time budget (minutes)", 90, input_fn, minimum=30)
    weekend_min = _ask_int("Typical weekend day time budget (minutes)", 180, input_fn, minimum=30)

    # 5. Optional intervals.icu credentials
    env_path = root / ".env"
    write_env = False
    athlete_id = ""
    api_key = ""
    if not env_path.exists() or force:
        if _ask_bool("Configure intervals.icu credentials (.env) now", False, input_fn):
            athlete_id = _ask("intervals.icu Athlete ID (e.g. i12345)", "", input_fn)
            api_key = _ask("intervals.icu API key", "", input_fn)
            write_env = bool(athlete_id and api_key)

    notes_parts = [race_notes] if race_notes else []
    if include_strength:
        notes_parts.append(
            "Include 2x/week STRENGTH sessions (45 min) on non-rest days; "
            "label intensity ENDURANCE on non-interval days."
        )

    athlete_doc = {
        "sport_priority": {"primary": primary, "secondary": secondary},
        "session_preferences": {
            "bike_indoor_ok": indoor_ok,
            "long_run_day": "sunday",
            "quality_run_days": [] if primary == "BIKE" else ["tuesday", "thursday"],
            "run_target_type": run_target,
        },
        "equipment": {
            "power_meter": power_meter,
            "hr_monitor": True,
            "trainer_erg_only": erg_only,
        },
    }
    goals_doc = {
        "races": [{
            "name": race_name,
            "date": race_date.isoformat(),
            "sport": race_sport,
            "priority": "A",
            "notes": " ".join(notes_parts).strip(),
        }]
    }
    availability_doc = {
        "week": {
            day: {
                "available": True,
                "max_minutes": weekend_min if day in {"saturday", "sunday"} else weekday_min,
                "indoor_ok": indoor_ok,
            }
            for day in WEEKDAYS
        },
        "scheduling": {
            "timezone": tz,
            "morning_earliest": "06:00",
            "morning_must_end_by": "08:15",
            "morning_max_minutes": 75,
            "evening_earliest": "18:30",
            "evening_must_end_by": "22:00",
            "weekend_start": "09:00",
            "weekend_days": ["saturday", "sunday"],
            "same_day_gap_minutes": 30,
        },
    }
    principles_doc: dict = {
        "max_weekly_ramp_pct": None,
        "max_weekly_hours": max_hours,
        "count_strength_in_weekly_cap": count_strength,
        "min_rest_days_per_week": min_rest,
        "max_consecutive_hard_days": max_hard,
        "long_run": {
            "max_duration_min": long_run_max,
            "max_share_of_weekly_run_time": 0.60,
            **({"max_single_jump_pct": 15} if use_jump_cap else {}),
        },
        "write_window_days": 14,
        "max_changes_per_run": 16,
        "missed_session_policy": "absorb",
    }

    policy_dir.mkdir(parents=True, exist_ok=True)
    for filename, doc in (
        ("athlete.yaml", athlete_doc),
        ("goals.yaml", goals_doc),
        ("availability.yaml", availability_doc),
        ("principles.yaml", principles_doc),
    ):
        (policy_dir / filename).write_text(
            yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)
        )

    if write_env:
        env_path.write_text(
            f"INTERVALS_ATHLETE_ID={athlete_id}\nINTERVALS_API_KEY={api_key}\n"
        )

    # Verify the generated policy loads cleanly before declaring success.
    load_policy(root)

    output_fn(f"\nCreated and validated policy files in {policy_dir}/.")
    if write_env:
        output_fn(f"Wrote credentials to {env_path}.")
    elif not env_path.exists():
        output_fn("Next: copy .env.example to .env and add your intervals.icu credentials.")
    output_fn("Then run:\n  coach doctor   # verify intervals.icu connection & zones\n  coach state    # inspect fitness & 7-day wellness trends\n  coach plan     # dry-run your first week")
    return 0
