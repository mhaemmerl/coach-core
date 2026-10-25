from datetime import date, time as _time
from pathlib import Path
import pytest
from coach.models import Sport
from coach.policy import load_policy, PolicyError, Goals, Race

ROOT = Path(__file__).resolve().parents[1]


def test_loads_the_real_policy_directory():
    p = load_policy(ROOT)
    assert p.athlete.sport_priority_primary is Sport.BIKE
    assert p.principles.max_weekly_ramp_pct == 10
    assert p.principles.write_window_days == 14
    assert p.principles.max_changes_per_run == 16


def test_next_race_returns_the_soonest_future_a_race():
    goals = Goals(races=[
        Race(name="Example Autumn Marathon", date=date(2026, 10, 11),
             sport=Sport.RUN, priority="A", notes="target 3:30"),
        Race(name="Example Spring Half", date=date(2027, 4, 1),
             sport=Sport.RUN, priority="B", notes=""),
    ])
    nxt = goals.next_race(date(2026, 9, 6))
    assert nxt is not None
    assert nxt.name == "Example Autumn Marathon"


def test_availability_exposes_seven_days_keyed_by_weekday_number():
    p = load_policy(ROOT)
    assert p.availability.for_weekday(0).available is False      # Monday
    assert p.availability.for_weekday(5).max_minutes == 240      # Saturday
    assert p.availability.for_weekday(6).max_minutes == 210      # Sunday


def test_missing_required_field_raises_policy_error(tmp_path):
    (tmp_path / "policy").mkdir()
    for name in ("athlete", "goals", "availability", "principles"):
        (tmp_path / "policy" / f"{name}.yaml").write_text("{}\n")
    with pytest.raises(PolicyError):
        load_policy(tmp_path)


def test_negative_ramp_is_rejected(tmp_path):
    src = ROOT / "policy"
    dst = tmp_path / "policy"
    dst.mkdir()
    for f in src.glob("*.yaml"):
        (dst / f.name).write_text(f.read_text())
    (dst / "principles.yaml").write_text(
        (dst / "principles.yaml").read_text().replace(
            "max_weekly_ramp_pct: 10", "max_weekly_ramp_pct: -5")
    )
    with pytest.raises(PolicyError, match="max_weekly_ramp_pct"):
        load_policy(tmp_path)


def test_missing_policy_file_raises_policy_error(tmp_path):
    """Missing policy file (not missing field) should raise PolicyError."""
    (tmp_path / "policy").mkdir()
    # Only create three of the four required files
    for name in ("athlete", "goals", "availability"):
        (tmp_path / "policy" / f"{name}.yaml").write_text("{}\n")
    # principles.yaml is intentionally missing
    with pytest.raises(PolicyError) as exc_info:
        load_policy(tmp_path)
    # Verify the error message names the absent file
    assert "principles.yaml" in str(exc_info.value) or "Missing policy file" in str(exc_info.value)


def test_malformed_yaml_raises_policy_error(tmp_path):
    """Malformed YAML (syntax error) should raise PolicyError, not raw YAMLError."""
    src = ROOT / "policy"
    dst = tmp_path / "policy"
    dst.mkdir()
    for f in src.glob("*.yaml"):
        (dst / f.name).write_text(f.read_text())
    # Write invalid YAML (unclosed quote) to principles.yaml
    (dst / "principles.yaml").write_text(
        "max_weekly_ramp_pct: 10\nmax_weekly_ramp_pct: \"unclosed\n"
    )
    with pytest.raises(PolicyError):
        load_policy(tmp_path)


def test_athlete_exposes_equipment():
    assert load_policy(ROOT).athlete.equipment_power_meter is True


def test_athlete_exposes_run_target_type_preference():
    assert load_policy(ROOT).athlete.run_target_type == "hr"


def test_invalid_run_target_type_is_rejected(tmp_path):
    src = ROOT / "policy"
    dst = tmp_path / "policy"
    dst.mkdir()
    for f in src.glob("*.yaml"):
        (dst / f.name).write_text(f.read_text())
    (dst / "athlete.yaml").write_text(
        (dst / "athlete.yaml").read_text().replace(
            "run_target_type: hr", "run_target_type: speed")
    )
    with pytest.raises(PolicyError, match="run_target_type"):
        load_policy(tmp_path)


def test_missing_policy_dir_names_the_searched_directory_and_coach_root(tmp_path):
    """An athlete debugging a silent Sunday job needs to know *where* it
    looked and how to point it elsewhere via COACH_ROOT."""
    with pytest.raises(PolicyError) as exc_info:
        load_policy(tmp_path)
    message = str(exc_info.value)
    assert str(tmp_path / "policy") in message
    assert "COACH_ROOT" in message


def test_scheduling_block_is_parsed():
    sched = load_policy(ROOT).availability.scheduling
    assert sched.timezone == "Europe/London"
    assert sched.morning_earliest == _time(6, 0)
    assert sched.morning_must_end_by == _time(8, 15)
    assert sched.morning_max_minutes == 75
    assert sched.evening_earliest == _time(18, 30)
    assert sched.evening_must_end_by == _time(22, 0)
    assert sched.weekend_start == _time(9, 0)
    assert sched.weekend_days == ["saturday", "sunday"]
    assert sched.same_day_gap_minutes == 30


def test_scheduling_rejects_a_morning_window_that_ends_before_it_starts(tmp_path):
    src = ROOT / "policy"
    dst = tmp_path / "policy"
    dst.mkdir()
    for f in src.glob("*.yaml"):
        (dst / f.name).write_text(f.read_text())
    (dst / "availability.yaml").write_text(
        (dst / "availability.yaml").read_text().replace(
            'morning_must_end_by: "08:15"', 'morning_must_end_by: "05:00"'))
    with pytest.raises(PolicyError, match="morning"):
        load_policy(tmp_path)


def test_scheduling_rejects_an_unknown_weekend_day(tmp_path):
    src = ROOT / "policy"
    dst = tmp_path / "policy"
    dst.mkdir()
    for f in src.glob("*.yaml"):
        (dst / f.name).write_text(f.read_text())
    (dst / "availability.yaml").write_text(
        (dst / "availability.yaml").read_text().replace(
            "weekend_days: [saturday, sunday]", "weekend_days: [caturday]"))
    with pytest.raises(PolicyError, match="caturday"):
        load_policy(tmp_path)


def test_scheduling_rejects_a_timezone_aware_time_field(tmp_path):
    src = ROOT / "policy"
    dst = tmp_path / "policy"
    dst.mkdir()
    for f in src.glob("*.yaml"):
        (dst / f.name).write_text(f.read_text())
    (dst / "availability.yaml").write_text(
        (dst / "availability.yaml").read_text().replace(
            'weekend_start: "09:00"', 'weekend_start: "09:00+02:00"'))
    with pytest.raises(PolicyError, match="weekend_start"):
        load_policy(tmp_path)


def test_scheduling_rejects_an_unknown_timezone(tmp_path):
    src = ROOT / "policy"
    dst = tmp_path / "policy"
    dst.mkdir()
    for f in src.glob("*.yaml"):
        (dst / f.name).write_text(f.read_text())
    (dst / "availability.yaml").write_text(
        (dst / "availability.yaml").read_text().replace(
            "timezone: Europe/London", "timezone: Mars/Olympus_Mons"))
    with pytest.raises(PolicyError, match="Mars/Olympus_Mons"):
        load_policy(tmp_path)


# --- Final review, FIX 5: an availability.yaml missing a weekday used to
# load cleanly and then raise a bare KeyError from deep inside a run. -----

def _policy_with_availability(tmp_path, transform):
    """Copy the real policy dir into tmp_path, rewriting availability.yaml."""
    src = ROOT / "policy"
    dst = tmp_path / "policy"
    dst.mkdir()
    for f in src.glob("*.yaml"):
        (dst / f.name).write_text(f.read_text())
    path = dst / "availability.yaml"
    path.write_text(transform(path.read_text()))
    return tmp_path


def test_a_missing_weekday_raises_policy_error_naming_the_day_and_the_file(tmp_path):
    """Hand-editing availability.yaml after copying policy.example/ is the
    most likely first mistake a new user makes. It must not surface as
    `KeyError: 'monday'` from `for_weekday`, hundreds of lines and several
    API calls later, with nothing pointing at the file responsible."""
    root = _policy_with_availability(
        tmp_path,
        lambda t: "\n".join(l for l in t.splitlines()
                            if not l.startswith("  monday:")) + "\n")
    with pytest.raises(PolicyError) as exc:
        load_policy(root)
    assert "monday" in str(exc.value)
    assert str(root / "policy") in str(exc.value)


def test_every_missing_weekday_is_named_not_just_the_first(tmp_path):
    """One edit-run-fix cycle per missing day is exactly the experience the
    validator exists to remove."""
    root = _policy_with_availability(
        tmp_path,
        lambda t: "\n".join(l for l in t.splitlines()
                            if not l.startswith(("  monday:", "  friday:",
                                                 "  sunday:"))) + "\n")
    with pytest.raises(PolicyError) as exc:
        load_policy(root)
    message = str(exc.value)
    assert "monday" in message and "friday" in message and "sunday" in message


def test_a_misspelled_weekday_is_reported_as_unknown_as_well_as_missing(tmp_path):
    """A `mondey:` typo leaves Monday undeclared. Reporting only the absence
    would send the reader hunting for a line that is right in front of them."""
    root = _policy_with_availability(
        tmp_path, lambda t: t.replace("  monday:", "  mondey:"))
    with pytest.raises(PolicyError) as exc:
        load_policy(root)
    message = str(exc.value)
    assert "mondey" in message
    assert "monday" in message


def test_the_example_policy_declares_all_seven_weekdays(tmp_path):
    """The shipped example must not itself trip the new validator."""
    root = tmp_path
    (root / "policy").mkdir()
    for f in (ROOT / "policy.example").glob("*.yaml"):
        (root / "policy" / f.name).write_text(f.read_text())
    policy = load_policy(root)
    assert sorted(policy.availability.days) == sorted(
        ["monday", "tuesday", "wednesday", "thursday", "friday",
         "saturday", "sunday"])


def _copy_policy(tmp_path):
    dst = tmp_path / "policy"
    dst.mkdir()
    for f in (ROOT / "policy").glob("*.yaml"):
        (dst / f.name).write_text(f.read_text())
    return dst


def test_ramp_can_be_disabled_with_null(tmp_path):
    dst = _copy_policy(tmp_path)
    (dst / "principles.yaml").write_text(
        (dst / "principles.yaml").read_text().replace(
            "max_weekly_ramp_pct: 10", "max_weekly_ramp_pct: null"))
    assert load_policy(tmp_path).principles.max_weekly_ramp_pct is None


def test_weekly_hour_cap_is_optional_and_off_by_default():
    assert load_policy(ROOT).principles.max_weekly_hours is None


def test_weekly_hour_cap_is_read_from_principles(tmp_path):
    dst = _copy_policy(tmp_path)
    (dst / "principles.yaml").write_text(
        (dst / "principles.yaml").read_text() + "max_weekly_hours: 8\n")
    assert load_policy(tmp_path).principles.max_weekly_hours == 8


def test_non_positive_weekly_hour_cap_is_rejected(tmp_path):
    dst = _copy_policy(tmp_path)
    (dst / "principles.yaml").write_text(
        (dst / "principles.yaml").read_text() + "max_weekly_hours: 0\n")
    with pytest.raises(PolicyError, match="max_weekly_hours"):
        load_policy(tmp_path)
