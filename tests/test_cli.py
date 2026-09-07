"""CLI wiring tests: `coach plan` == `coach run --dry-run`, and exit codes.

Kept fully offline: `run_weekly` and every collaborator `main`'s run/plan
branch constructs to feed it (`Settings.from_env`, `provider_from_env`,
`resolve_root`) are monkeypatched, so the CLI never touches `.env`, the
network, or `plan_week`'s `claude` subprocess.
"""
from __future__ import annotations

from datetime import date

import coach.cli as cli_mod
from coach.agent import RunReport
from coach.config import MissingCredentials, Settings
from coach.icu import IcuError
from coach.policy import PolicyError


def _patch_collaborators(monkeypatch, root):
    """Stub every collaborator the run/plan branch constructs ahead of
    `run_weekly`, so only the test's injected fake actually runs."""
    monkeypatch.setattr(cli_mod, "resolve_root", lambda: root)
    monkeypatch.setattr(cli_mod.Settings, "from_env",
                        classmethod(lambda cls, root: Settings(api_key="k", athlete_id="a")))
    monkeypatch.setattr(cli_mod, "provider_from_env", lambda: object())


def test_plan_command_is_equivalent_to_run_with_dry_run(tmp_path, monkeypatch):
    calls = []

    def fake_run_weekly(*, today, dry_run=False, **kw):
        calls.append(dry_run)
        return RunReport(ok=True, dry_run=dry_run)

    _patch_collaborators(monkeypatch, tmp_path)
    monkeypatch.setattr(cli_mod, "run_weekly", fake_run_weekly)

    assert cli_mod.main(["plan"]) == 0
    assert cli_mod.main(["run", "--dry-run"]) == 0
    assert cli_mod.main(["run"]) == 0

    assert calls == [True, True, False]


def test_a_failed_run_exits_non_zero(tmp_path, monkeypatch):
    def fake_run_weekly(*, today, dry_run=False, **kw):
        return RunReport(ok=False, error="intervals.icu returned 500")

    _patch_collaborators(monkeypatch, tmp_path)
    monkeypatch.setattr(cli_mod, "run_weekly", fake_run_weekly)

    assert cli_mod.main(["run"]) == 1


def test_a_successful_run_exits_zero(tmp_path, monkeypatch):
    def fake_run_weekly(*, today, dry_run=False, **kw):
        return RunReport(ok=True, changes=[])

    _patch_collaborators(monkeypatch, tmp_path)
    monkeypatch.setattr(cli_mod, "run_weekly", fake_run_weekly)

    assert cli_mod.main(["run"]) == 0


# --- Finding 2: the four collaborators `main`'s run/plan branch constructs
# must actually be wired to the right paths, not just to *some* object that
# satisfies `fake_run_weekly`'s **kw catch-all. ---------------------------

def test_the_cli_wires_collaborators_to_the_right_paths(tmp_path, monkeypatch):
    captured = {}

    def fake_run_weekly(*, today, dry_run=False, **kw):
        captured.update(kw)
        return RunReport(ok=True, dry_run=dry_run)

    _patch_collaborators(monkeypatch, tmp_path)
    monkeypatch.setattr(cli_mod, "run_weekly", fake_run_weekly)

    assert cli_mod.main(["run"]) == 0

    assert captured["log_dir"] == tmp_path / "logs"
    # JsonLedgerStore and YamlPolicySource don't expose a public accessor
    # for the path/root they were built with; `_path` / `_root` are their
    # actual (private) attributes, per coach/writer.py and coach/policy.py.
    assert captured["ledger_store"]._path == tmp_path / "logs" / "ledger.json"
    assert captured["policy_source"]._root == tmp_path
    assert isinstance(captured["source"], cli_mod.IcuDataSource)


# --- Finding 1: a collaborator-construction failure must still produce the
# audit log and the notification, not a bare traceback with neither. -------

def test_a_construction_failure_writes_the_audit_log_and_notifies(tmp_path, monkeypatch):
    """`Settings.from_env` raising `MissingCredentials` (a missing/stale
    `.env`) used to crash `main` before `run_weekly`'s try block ever ran —
    no audit log, no notification, nothing telling the athlete their week
    was not planned. It must now be caught and reported like any other
    rejected run."""
    monkeypatch.setattr(cli_mod, "resolve_root", lambda: tmp_path)

    def broken_from_env(cls, root):
        raise MissingCredentials(
            "Missing ICU_API_KEY, ICU_ATHLETE_ID in .env. Get both from "
            "https://intervals.icu/settings (Developer Settings).")

    monkeypatch.setattr(cli_mod.Settings, "from_env", classmethod(broken_from_env))
    monkeypatch.setattr(cli_mod, "provider_from_env", lambda: object())

    seen = []
    monkeypatch.setattr(cli_mod, "notify", lambda t, b: seen.append((t, b)))

    assert cli_mod.main(["run"]) == 1

    log = tmp_path / "logs" / f"{date.today().isoformat()}-weekly.md"
    assert log.exists()
    text = log.read_text()
    assert "REJECTED" in text
    assert "ICU_API_KEY" in text
    assert len(seen) == 1


def test_an_unknown_llm_provider_also_writes_the_audit_log_and_notifies(tmp_path, monkeypatch):
    """`provider_from_env` raising `ValueError` on an unknown `COACH_LLM`
    has the same shape as the missing-credentials case: it must not escape
    `main` unreported."""
    monkeypatch.setattr(cli_mod, "resolve_root", lambda: tmp_path)
    monkeypatch.setattr(cli_mod.Settings, "from_env",
                        classmethod(lambda cls, root: Settings(api_key="k", athlete_id="a")))

    def broken_provider_from_env():
        raise ValueError("unknown COACH_LLM provider 'bogus'; supported: claude-cli")

    monkeypatch.setattr(cli_mod, "provider_from_env", broken_provider_from_env)

    seen = []
    monkeypatch.setattr(cli_mod, "notify", lambda t, b: seen.append((t, b)))

    assert cli_mod.main(["plan"]) == 1

    log = tmp_path / "logs" / f"{date.today().isoformat()}-weekly.md"
    assert log.exists()
    text = log.read_text()
    assert "REJECTED" in text
    assert "COACH_LLM" in text
    assert len(seen) == 1


def test_ics_command_writes_a_file(tmp_path, monkeypatch):
    from datetime import date, time
    from types import SimpleNamespace

    from coach import cli
    from coach.models import PlannedEvent, Sport

    class FakeDataSource:
        def __init__(self, *a, **k):
            pass

        def get_events(self, oldest, newest):
            return [PlannedEvent(id="1", date=date(2026, 9, 8), sport=Sport.RUN,
                                 name="Easy Run", description="Main\n- 45m 60%",
                                 moving_time_s=2700, start_time=time(7, 30))]

    # Minimal stub policy with only the fields the ics command reads
    stub_policy = SimpleNamespace(
        principles=SimpleNamespace(write_window_days=14),
        availability=SimpleNamespace(scheduling=SimpleNamespace(timezone="Europe/Berlin"))
    )

    monkeypatch.setattr(cli, "resolve_root", lambda: tmp_path)
    monkeypatch.setattr(cli, "IcuDataSource", FakeDataSource)
    monkeypatch.setattr(cli.Settings, "from_env", classmethod(lambda cls, root: None))
    monkeypatch.setattr(cli, "load_policy", lambda root: stub_policy)
    out = tmp_path / "t.ics"
    assert cli.main(["ics", "--out", str(out)]) == 0
    text = out.read_text()
    assert "BEGIN:VCALENDAR" in text and "SUMMARY:" in text


# --- Final review, FIX 6: `state` and `ics` constructed Settings.from_env,
# load_policy and IcuDataSource bare, so a stale .env or a malformed policy/
# reached the terminal as a traceback. -----------------------------------

def test_state_reports_missing_credentials_instead_of_a_traceback(
        tmp_path, monkeypatch, capsys):
    """`coach state` is the first command a new user runs, so a stale or
    absent `.env` is the traceback they are most likely to hit."""
    monkeypatch.setattr(cli_mod, "resolve_root", lambda: tmp_path)

    def broken_from_env(cls, root):
        raise MissingCredentials(
            "Missing ICU_API_KEY, ICU_ATHLETE_ID in .env. Get both from "
            "https://intervals.icu/settings (Developer Settings).")

    monkeypatch.setattr(cli_mod.Settings, "from_env", classmethod(broken_from_env))

    assert cli_mod.main(["state"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("FAILED: MissingCredentials:")
    assert "ICU_API_KEY" in err


def test_state_reports_an_api_failure_instead_of_a_traceback(
        tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli_mod, "resolve_root", lambda: tmp_path)
    monkeypatch.setattr(cli_mod.Settings, "from_env",
                        classmethod(lambda cls, root: Settings(api_key="k", athlete_id="a")))

    class BrokenDataSource:
        def __init__(self, *a, **k):
            pass

        def get_activities(self, oldest, newest):
            raise IcuError("intervals.icu returned 503")

        def get_zones(self):
            raise AssertionError("should not be reached")

    monkeypatch.setattr(cli_mod, "IcuDataSource", BrokenDataSource)

    assert cli_mod.main(["state"]) == 1
    assert "FAILED: IcuError: intervals.icu returned 503" in capsys.readouterr().err


def test_ics_reports_a_malformed_policy_instead_of_a_traceback(
        tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli_mod, "resolve_root", lambda: tmp_path)
    monkeypatch.setattr(cli_mod.Settings, "from_env",
                        classmethod(lambda cls, root: None))

    def broken_load_policy(root):
        raise PolicyError(f"Invalid policy in {root}/policy: availability must "
                          f"declare all seven weekdays")

    monkeypatch.setattr(cli_mod, "load_policy", broken_load_policy)

    assert cli_mod.main(["ics"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("FAILED: PolicyError:")
    assert "seven weekdays" in err


def test_ics_reports_an_unwritable_output_path_instead_of_a_traceback(
        tmp_path, monkeypatch, capsys):
    """The failure need not come from a collaborator: `--out` is a path the
    user typed, and it can be undirectory-able."""
    from types import SimpleNamespace

    class EmptyDataSource:
        def __init__(self, *a, **k):
            pass

        def get_events(self, oldest, newest):
            return []

    stub_policy = SimpleNamespace(
        principles=SimpleNamespace(write_window_days=14),
        availability=SimpleNamespace(scheduling=SimpleNamespace(timezone="Europe/Berlin")))

    monkeypatch.setattr(cli_mod, "resolve_root", lambda: tmp_path)
    monkeypatch.setattr(cli_mod, "IcuDataSource", EmptyDataSource)
    monkeypatch.setattr(cli_mod.Settings, "from_env", classmethod(lambda cls, root: None))
    monkeypatch.setattr(cli_mod, "load_policy", lambda root: stub_policy)

    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")

    assert cli_mod.main(["ics", "--out", str(blocker / "sub" / "t.ics")]) == 1
    assert capsys.readouterr().err.startswith("FAILED: ")


# --- `coach doctor` --------------------------------------------------------

class _FakeIcu:
    """Enough of `IcuDataSource` for the diagnostic, including the raw call."""

    def __init__(self, settings):
        pass

    def get_zones(self):
        from coach.models import Zones
        return Zones(250, None, 190)          # no run threshold pace

    def get_activities(self, oldest, newest):
        return []

    def get_events(self, oldest, newest):
        return []

    def get_activities_raw(self, oldest, newest):
        return [{"id": "i1", "type": "VirtualRide", "moving_time": 3600,
                 "start_date_local": "2026-09-02T18:00:00",
                 "icu_training_load": 70, "device_name": "Whatever"}]


def test_doctor_reports_zones_activities_and_the_fields_that_exist(
        tmp_path, monkeypatch, capsys):
    """The point of the last section: field names are *discovered*, not looked
    up. `device_name` is not in `_ACTIVITY_KEYS` and not in any fixture, so it
    can only appear in this output by having been read off the payload."""
    _patch_collaborators(monkeypatch, tmp_path)
    monkeypatch.setattr(cli_mod, "IcuDataSource", _FakeIcu)

    assert cli_mod.main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "VirtualRide" in out
    assert "device_name" in out
    assert "not set" in out                    # the missing threshold pace
    assert "docs/indoor-training.md" in out


def test_doctor_returns_before_the_run_path_reads_dry_run(tmp_path, monkeypatch):
    """Only `plan` and `run` define `--dry-run`. If `doctor` fell through to
    the run/plan tail it would die on `args.dry_run` with an AttributeError
    outside any handler, so a clean exit code is what proves it returns early."""
    _patch_collaborators(monkeypatch, tmp_path)
    monkeypatch.setattr(cli_mod, "IcuDataSource", _FakeIcu)
    assert cli_mod.main(["doctor", "--days", "3"]) == 0


def test_doctor_reports_an_api_failure_instead_of_raising(tmp_path, monkeypatch, capsys):
    class Broken(_FakeIcu):
        def get_zones(self):
            raise IcuError("intervals.icu returned 500")

    _patch_collaborators(monkeypatch, tmp_path)
    monkeypatch.setattr(cli_mod, "IcuDataSource", Broken)

    assert cli_mod.main(["doctor"]) == 1
    assert "FAILED: IcuError" in capsys.readouterr().err


def test_doctor_says_so_plainly_when_no_activities_come_back(
        tmp_path, monkeypatch, capsys):
    """The most alarming case, and the one most easily misread as 'fine'.

    An empty list is what a wholly invisible training week looks like from
    here, so it must not render as a bare count of zero.
    """
    class Empty(_FakeIcu):
        def get_activities_raw(self, oldest, newest):
            return []

    _patch_collaborators(monkeypatch, tmp_path)
    monkeypatch.setattr(cli_mod, "IcuDataSource", Empty)

    assert cli_mod.main(["doctor"]) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "No activities came back at all" in out
    assert "none of it is reaching" in out
