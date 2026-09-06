"""CLI wiring tests: `coach plan` == `coach run --dry-run`, and exit codes.

Kept fully offline: `run_weekly` and every collaborator `main`'s run/plan
branch constructs to feed it (`Settings.from_env`, `provider_from_env`,
`resolve_root`) are monkeypatched, so the CLI never touches `.env`, the
network, or `plan_week`'s `claude` subprocess.
"""
from __future__ import annotations

import coach.cli as cli_mod
from coach.agent import RunReport
from coach.config import Settings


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
