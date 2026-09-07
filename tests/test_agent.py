import json
import logging
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from coach.agent import RunReport, notify, notify_argv, run_weekly
from coach.icu import IcuError
from coach.models import (Activity, Block, Intensity, PlannedEvent, Session,
                          Sport, Step, WeekPlan, Zones)
from coach.planner import PlannerError
from coach.policy import YamlPolicySource
from coach.writer import JsonLedgerStore

# Must match the hardcoded default in `_kwargs` below — kept as a separate
# constant purely so assertions (audit log filenames, etc.) can reference it
# by name instead of repeating the literal.
TODAY = date(2026, 9, 6)


def _kwargs(tmp_path, source, llm, **over):
    base = dict(policy_source=YamlPolicySource(tmp_path),
                ledger_store=JsonLedgerStore(tmp_path / "logs" / "ledger.json"),
                source=source, llm=llm, today=TODAY,
                log_dir=tmp_path / "logs")
    base.update(over)
    return base


def good_plan() -> WeekPlan:
    def s(day, minutes, intensity, sport=Sport.RUN, name="S"):
        step = Step(duration_s=minutes * 60, distance_m=None, target="65-75%", cadence=None)
        return Session(date=day, sport=sport, name=name, intensity=intensity,
                       blocks=(Block("Main", 1, (step,)),), notes="")
    # NOTE: the brief's original fixture used a 100min long run alongside a
    # 60min threshold run, giving a 62.5% long-run share of weekly run time —
    # this repo's real policy/principles.yaml caps that share at 60%, so that
    # plan is actually rejected by validate_plan (long_run_share violation).
    # A prior revision used 90min, landing the share at exactly 0.60 — the
    # cap itself, with zero margin (any later change to the cap or this
    # fixture would silently flip every success-path test). 80min gives
    # 80/140 ≈ 0.571, comfortably clear of the 0.60 cap.
    return WeekPlan(sessions=(
        s(date(2026, 9, 8), 60, Intensity.THRESHOLD, name="Threshold"),
        s(date(2026, 9, 13), 80, Intensity.LONG, name="Long run"),
    ))


def bad_plan() -> WeekPlan:
    step = Step(duration_s=3600, distance_m=None, target="65%", cadence=None)
    return WeekPlan(sessions=(Session(date=date(2026, 9, 7), sport=Sport.RUN,
                                      name="Monday", intensity=Intensity.ENDURANCE,
                                      blocks=(Block("Main", 1, (step,)),), notes=""),))


def empty_plan() -> WeekPlan:
    return WeekPlan(sessions=())


def _plan_payload(plan: WeekPlan) -> dict:
    """Serialize a `WeekPlan` back into the JSON shape `parse_plan` expects.

    Lets tests hand `FakeLlm` a `WeekPlan` fixture (as before) while the run
    actually exercises the real `plan_week` -> `parse_plan` pipeline, instead
    of bypassing it the way the old `planner=` injection did.
    """
    return {"sessions": [
        {"date": s.date.isoformat(), "sport": s.sport.value, "name": s.name,
         "intensity": s.intensity.value, "notes": s.notes,
         "blocks": [{"label": b.label, "repeat": b.repeat,
                     "steps": [{"duration_s": st.duration_s, "distance_m": st.distance_m,
                                "target": st.target, "cadence": st.cadence}
                               for st in b.steps]}
                    for b in s.blocks]}
        for s in plan.sessions
    ]}


class FakeLlm:
    """A callable `LlmProvider` stub standing in for `coach.llm`.

    Takes one reply per call, cycling through the given sequence and
    repeating the last one for any further call. Each reply is either a
    `WeekPlan` (serialized to the planner's JSON contract), a raw string
    (passed straight through, e.g. a malformed payload), or an exception
    instance (raised directly). Every prompt actually built by
    `build_prompt` is recorded, so a test can check whether validator
    feedback made it into a later attempt's prompt.
    """

    def __init__(self, *replies):
        self._replies = list(replies)
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        idx = min(len(self.prompts) - 1, len(self._replies) - 1)
        reply = self._replies[idx]
        if isinstance(reply, BaseException):
            raise reply
        if isinstance(reply, WeekPlan):
            return json.dumps(_plan_payload(reply))
        return reply

    def had_feedback(self, call_index: int) -> bool:
        """Whether the ``call_index``-th (0-based) prompt carried the
        validator's "previous attempt was rejected" feedback section."""
        return "Your previous attempt was rejected" in self.prompts[call_index]


class FakeClient:
    def __init__(self):
        self.created = []
    def get_activities(self, oldest, newest):
        return [Activity(id="1", date=date(2026, 9, 1), sport=Sport.RUN,
                         moving_time_s=18000, distance_m=40000, training_load=60,
                         average_hr=140, average_power_w=None)]
    def get_events(self, oldest, newest):
        return []
    def get_zones(self):
        return Zones(250, 270.0, 190)
    def create_event(self, day, sport, name, description, moving_time_s,
                     start_time=None):
        self.created.append((day, name)); return f"e{len(self.created)}"
    def update_event(self, *a, **kw): ...
    def delete_event(self, event_id): ...


@pytest.fixture
def repo(tmp_path):
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "policy").mkdir()
    for f in (root / "policy").glob("*.yaml"):
        (tmp_path / "policy" / f.name).write_text(f.read_text())
    return tmp_path


def test_a_valid_plan_is_written_and_reported(repo):
    client = FakeClient()
    report = run_weekly(**_kwargs(repo, client, FakeLlm(good_plan()),
                                  dry_run=False, notifier=lambda t, b: None))
    assert report.ok is True
    assert len(client.created) == 2
    assert report.attempts == 1


def test_dry_run_writes_nothing(repo):
    client = FakeClient()
    report = run_weekly(**_kwargs(repo, client, FakeLlm(good_plan()),
                                  dry_run=True, notifier=lambda t, b: None))
    assert report.ok is True
    assert client.created == []


def test_violations_trigger_a_retry_with_feedback(repo):
    client = FakeClient()
    llm = FakeLlm(bad_plan(), good_plan())
    report = run_weekly(**_kwargs(repo, client, llm,
                                  dry_run=False, notifier=lambda t, b: None))
    assert report.ok is True
    assert report.attempts == 2
    assert not llm.had_feedback(0)
    assert llm.had_feedback(1), "second attempt received no feedback"


def test_persistently_invalid_plan_aborts_without_writing(repo):
    client = FakeClient()
    report = run_weekly(**_kwargs(repo, client, FakeLlm(bad_plan()),
                                  dry_run=False, notifier=lambda t, b: None))
    assert report.ok is False
    assert client.created == []
    assert any(v.rule == "availability" for v in report.violations)


def test_an_audit_log_is_always_written(repo):
    run_weekly(**_kwargs(repo, FakeClient(), FakeLlm(bad_plan()),
                         dry_run=False, notifier=lambda t, b: None))
    log = repo / "logs" / f"{TODAY.isoformat()}-weekly.md"
    assert log.exists()
    assert "REJECTED" in log.read_text()


def test_log_dir_none_skips_the_file_but_the_notifier_still_fires(repo):
    """Pins invariant 1 against a future edit: `log_dir=None` must skip the
    file, not the notification. Nothing else in this file calls `run_weekly`
    with `log_dir=None` — every other test goes through `_kwargs`, which
    always supplies a real `log_dir` — so this branch was previously
    untested, and `test_an_audit_log_is_always_written` alone no longer
    verified what its name claims."""
    seen = []
    report = run_weekly(**_kwargs(repo, FakeClient(), FakeLlm(bad_plan()),
                                  dry_run=False, log_dir=None,
                                  notifier=lambda t, b: seen.append((t, b))))
    assert report.ok is False
    log = repo / "logs" / f"{TODAY.isoformat()}-weekly.md"
    assert not log.exists()
    assert not (repo / "logs").exists()
    assert len(seen) == 1


def test_the_ledger_persists_created_ids(repo):
    run_weekly(**_kwargs(repo, FakeClient(), FakeLlm(good_plan()),
                         dry_run=False, notifier=lambda t, b: None))
    ledger = json.loads((repo / "logs" / "ledger.json").read_text())
    assert set(ledger) == {"e1", "e2"}


def test_api_failure_is_reported_not_raised(repo):
    class Broken(FakeClient):
        def get_activities(self, oldest, newest):
            raise IcuError("intervals.icu returned 500")

    report = run_weekly(**_kwargs(repo, Broken(), FakeLlm(good_plan()),
                                  dry_run=False, notifier=lambda t, b: None))
    assert report.ok is False
    assert "500" in report.error


def test_the_notifier_is_called_once_with_a_summary(repo):
    seen = []
    run_weekly(**_kwargs(repo, FakeClient(), FakeLlm(good_plan()),
                         dry_run=False, notifier=lambda t, b: seen.append((t, b))))
    assert len(seen) == 1
    assert "2" in seen[0][1]


# --- Requirement 1: an empty plan is a failed attempt, not a valid week ---

def test_an_empty_plan_is_retried_with_feedback_then_succeeds(repo):
    client = FakeClient()
    llm = FakeLlm(empty_plan(), good_plan())
    report = run_weekly(**_kwargs(repo, client, llm,
                                  dry_run=False, notifier=lambda t, b: None))
    assert report.ok is True
    assert report.attempts == 2
    assert not llm.had_feedback(0)
    assert llm.had_feedback(1), "second attempt received no feedback about the empty plan"


def test_a_persistently_empty_plan_aborts_without_writing(repo):
    client = FakeClient()
    report = run_weekly(**_kwargs(repo, client, FakeLlm(empty_plan()),
                                  dry_run=False, notifier=lambda t, b: None))
    assert report.ok is False
    assert report.attempts == 3
    assert client.created == []


def test_an_empty_plan_never_reaches_the_writer_so_nothing_is_deleted(repo):
    """An empty plan must not be diffed against the calendar at all: if it
    were, every ledger-owned event in the write window would come back as a
    DELETE change, wiping the athlete's whole planned week because a model
    returned an empty list."""
    (repo / "logs").mkdir()
    (repo / "logs" / "ledger.json").write_text(
        json.dumps({"e1": "2026-09-08", "e2": "2026-09-13"}))

    class ClientWithOwnedEvents(FakeClient):
        def __init__(self):
            super().__init__()
            self.deleted = []
        def get_events(self, oldest, newest):
            return [
                PlannedEvent(id="e1", date=date(2026, 9, 8), sport=Sport.RUN,
                            name="Threshold", description="", moving_time_s=3600),
                PlannedEvent(id="e2", date=date(2026, 9, 13), sport=Sport.RUN,
                            name="Long run", description="", moving_time_s=6000),
            ]
        def delete_event(self, event_id):
            self.deleted.append(event_id)

    client = ClientWithOwnedEvents()
    report = run_weekly(**_kwargs(repo, client, FakeLlm(empty_plan()),
                                  dry_run=False, notifier=lambda t, b: None))
    assert report.ok is False
    assert client.deleted == []
    assert report.changes == []


# --- Requirement 2: PlannerError is retryable, not fatal ---

def test_a_planner_error_on_the_first_attempt_triggers_a_retry(repo):
    client = FakeClient()
    llm = FakeLlm(PlannerError("model emitted sport OTHER"), good_plan())
    report = run_weekly(**_kwargs(repo, client, llm,
                                  dry_run=False, notifier=lambda t, b: None))
    assert report.ok is True
    assert report.attempts == 2
    assert llm.had_feedback(1), "second attempt received no feedback about the PlannerError"


def test_a_persistent_planner_error_aborts_without_writing(repo):
    client = FakeClient()
    llm = FakeLlm(PlannerError("model keeps emitting REST sessions"))
    report = run_weekly(**_kwargs(repo, client, llm,
                                  dry_run=False, notifier=lambda t, b: None))
    assert report.ok is False
    assert report.attempts == 3
    assert client.created == []
    assert "PlannerError" in report.error or "planner" in report.error.lower()


# --- Requirement 3: writer's new exceptions are caught, fail-closed ---

def test_a_corrupt_ledger_yields_a_clean_failure_with_no_writes(repo):
    (repo / "logs").mkdir()
    (repo / "logs" / "ledger.json").write_text("{not valid json")

    client = FakeClient()
    report = run_weekly(**_kwargs(repo, client, FakeLlm(good_plan()),
                                  dry_run=False, notifier=lambda t, b: None))
    assert report.ok is False
    assert client.created == []
    log = repo / "logs" / f"{TODAY.isoformat()}-weekly.md"
    assert log.exists()
    assert "REJECTED" in log.read_text()


# --- Requirement 4: the ledger is persisted after every mutation ---

def test_save_is_invoked_after_each_mutation_not_only_at_the_end(repo):
    class FlakyClient(FakeClient):
        def create_event(self, day, sport, name, description, moving_time_s,
                         start_time=None):
            if name == "Long run":
                raise IcuError("simulated failure on the second create")
            return super().create_event(day, sport, name, description, moving_time_s)

    client = FlakyClient()
    report = run_weekly(**_kwargs(repo, client, FakeLlm(good_plan()),
                                  dry_run=False, notifier=lambda t, b: None))
    assert report.ok is False
    # The first create succeeded before the second raised; that id must
    # already be durable on disk, not lost because the run as a whole failed.
    ledger = json.loads((repo / "logs" / "ledger.json").read_text())
    assert set(ledger) == {"e1"}


def test_save_is_never_invoked_in_dry_run(repo):
    client = FakeClient()
    report = run_weekly(**_kwargs(repo, client, FakeLlm(good_plan()),
                                  dry_run=True, notifier=lambda t, b: None))
    assert report.ok is True
    assert not (repo / "logs" / "ledger.json").exists()


# --- Finding 1: MissingCredentials remains a recognised guardrail failure ---

def test_missing_credentials_is_reported_not_raised(repo):
    """`MissingCredentials` stays in `_KNOWN_FAILURES` even though nothing
    reachable from inside `run_weekly` can raise it any more: its only
    `raise` site is `Settings.from_env` in `coach.config`, and constructing
    `Settings` now happens entirely in the CLI, before `run_weekly` is even
    called (see `coach.cli`'s wrapped construction step). A real
    `IcuDataSource` cannot raise it either — bad credentials there surface as
    `IcuError` (a 401), since `IcuDataSource.__init__` takes an
    already-built `Settings`, not raw credentials.

    The entry is retained defensively rather than removed, since it is
    harmless. This test pins the catch-all behaviour for it: if any
    `TrainingDataSource` ever does raise `MissingCredentials`, it must still
    produce a normal failure report — audit log, notifier, no exception
    escaping — exactly like any other recognised failure type."""
    from coach.config import MissingCredentials

    class BrokenSource(FakeClient):
        def get_activities(self, oldest, newest):
            raise MissingCredentials(
                "Missing ICU_API_KEY, ICU_ATHLETE_ID in .env. Get both from "
                "https://intervals.icu/settings (Developer Settings)."
            )

    seen = []
    report = run_weekly(**_kwargs(repo, BrokenSource(), FakeLlm(good_plan()),
                                  dry_run=False,
                                  notifier=lambda t, b: seen.append((t, b))))

    assert report.ok is False
    assert "ICU_API_KEY" in report.error
    assert "intervals.icu/settings" in report.error

    log = repo / "logs" / f"{TODAY.isoformat()}-weekly.md"
    assert log.exists()
    assert "REJECTED" in log.read_text()
    assert "ICU_API_KEY" in log.read_text()

    assert len(seen) == 1


# --- C1: the notifier must actually work -----------------------------------
#
# `notify` built its AppleScript with Python's repr(), which emits SINGLE
# quotes. AppleScript has no single-quoted string literal, so every call was a
# syntax error (-2741). `check=False` plus a bare `except Exception: pass`
# hid it completely, and every other test in this file injects a fake
# notifier — so 144 green tests said nothing about guardrail 7, which had
# never once fired. Only a test that runs the real thing catches that.

requires_osascript = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("osascript") is None,
    reason="osascript is only available on macOS")


@requires_osascript
def test_the_real_notifier_command_exits_zero():
    proc = subprocess.run(notify_argv("Training coach", "test notification"),
                          capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, f"osascript failed: {proc.stderr}"


@requires_osascript
def test_the_real_notifier_survives_quotes_apostrophes_and_newlines():
    """Title and body are passed as argv, not interpolated, so a session name
    like "Nico's 4x8\" threshold" can neither break the script nor inject
    AppleScript into it."""
    nasty = 'Nico\'s 4x8" threshold\nline two \\ backslash'
    proc = subprocess.run(notify_argv(nasty, nasty),
                          capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, f"osascript failed: {proc.stderr}"


@requires_osascript
def test_calling_the_real_notify_logs_no_warning(caplog):
    """`notify()` itself, end to end. A failure is logged rather than
    swallowed, so an empty WARNING log is evidence the notification landed."""
    with caplog.at_level(logging.WARNING, logger="coach.agent"):
        notify("Training coach", "real notify() smoke test")
    assert caplog.records == []


def test_a_failing_notifier_is_logged_not_swallowed(monkeypatch, caplog):
    """Best-effort must not mean invisible: a non-zero osascript exit has to
    leave a trace somewhere, or the next breakage hides for another 144 tests."""
    import coach.agent as agent_mod

    class FakeProc:
        returncode = 1
        stderr = "syntax error (-2741)"

    monkeypatch.setattr(agent_mod.subprocess, "run", lambda *a, **k: FakeProc())
    with caplog.at_level(logging.WARNING, logger="coach.agent"):
        notify("Training coach", "body")
    assert any("-2741" in r.getMessage() for r in caplog.records)


def test_a_notifier_that_raises_never_fails_the_run(monkeypatch, caplog):
    import coach.agent as agent_mod

    def boom(*a, **k):
        raise FileNotFoundError("osascript")

    monkeypatch.setattr(agent_mod.subprocess, "run", boom)
    with caplog.at_level(logging.WARNING, logger="coach.agent"):
        notify("Training coach", "body")          # must not raise
    assert any("FileNotFoundError" in r.getMessage() for r in caplog.records)


# --- C2(b): the outer handler is a catch-all, so _finish always runs --------

def test_an_unexpected_exception_still_writes_the_audit_log_and_notifies(repo):
    """The outer handler used to list seven concrete exception types, so
    anything else propagated out and `_finish` — which writes the audit log
    AND notifies — never ran. Verified directly: a data source raising
    AttributeError escaped uncaught and logs/ was never created.

    Task 9 note: the trigger moved from the planner to the data source.
    `plan_week` now normalises *any* exception the injected `llm` runner
    raises into a retryable `PlannerError` itself, so an `llm` that raises
    `AttributeError` no longer reaches this catch-all at all — it becomes an
    ordinary retried planner failure. A genuinely unexpected exception still
    has to come from somewhere `plan_week` doesn't wrap, such as the
    `TrainingDataSource`."""
    class Broken(FakeClient):
        def get_activities(self, oldest, newest):
            raise AttributeError("'str' object has no attribute 'get'")

    seen = []
    report = run_weekly(**_kwargs(repo, Broken(), FakeLlm(good_plan()),
                                  dry_run=False,
                                  notifier=lambda t, b: seen.append((t, b))))

    assert report.ok is False
    assert "AttributeError" in report.error
    log = repo / "logs" / f"{TODAY.isoformat()}-weekly.md"
    assert log.exists(), "no audit log was written for an unexpected exception"
    text = log.read_text()
    assert "REJECTED" in text
    assert "AttributeError" in text
    assert "Unexpected exception" in text      # traceback is preserved
    assert len(seen) == 1


def test_an_unexpected_exception_writes_nothing_to_the_calendar(repo):
    class Broken(FakeClient):
        def get_zones(self):
            raise TypeError("unexpected shape from the hub")

    client = Broken()
    report = run_weekly(**_kwargs(repo, client, FakeLlm(good_plan()),
                                  dry_run=False, notifier=lambda t, b: None))
    assert report.ok is False
    assert client.created == []


@pytest.mark.parametrize("payload", [
    {"sessions": ["rest day"]},
    {"sessions": [{"date": "2026-09-08", "sport": "RUN", "name": "x",
                   "intensity": "ENDURANCE", "blocks": "none"}]},
    {"sessions": [{"date": "2026-09-08", "sport": "RUN", "name": "x",
                   "intensity": "ENDURANCE",
                   "blocks": [{"label": "Main", "repeat": 1, "steps": [1, 2]}]}]},
])
def test_malformed_llm_payloads_are_retried_not_fatal(repo, payload):
    """Each of these produced a bare AttributeError before the fix. They are
    now PlannerErrors, so the run retries them like any other parse failure
    and still ends with an audit log and a notification."""
    seen = []
    llm = FakeLlm(json.dumps(payload))
    report = run_weekly(**_kwargs(repo, FakeClient(), llm,
                                  dry_run=False,
                                  notifier=lambda t, b: seen.append((t, b))))
    assert report.ok is False
    assert report.attempts == 3, "a malformed payload must be retried, not fatal"
    assert (repo / "logs" / f"{TODAY.isoformat()}-weekly.md").exists()
    assert len(seen) == 1


# --- I5: a partial write is reported as a partial write --------------------

def five_session_plan() -> WeekPlan:
    def s(day, minutes, intensity, sport, name):
        step = Step(duration_s=minutes * 60, distance_m=None,
                    target="65-75%", cadence=None)
        return Session(date=day, sport=sport, name=name, intensity=intensity,
                       blocks=(Block("Main", 1, (step,)),), notes="")
    return WeekPlan(sessions=(
        s(date(2026, 9, 8), 60, Intensity.THRESHOLD, Sport.RUN, "Threshold"),
        s(date(2026, 9, 9), 60, Intensity.ENDURANCE, Sport.BIKE, "Bike easy"),
        s(date(2026, 9, 10), 60, Intensity.ENDURANCE, Sport.RUN, "Run easy"),
        s(date(2026, 9, 11), 60, Intensity.RECOVERY, Sport.BIKE, "Spin"),
        s(date(2026, 9, 13), 100, Intensity.LONG, Sport.RUN, "Long run"),
    ))


def test_a_partial_write_is_reported_logged_and_notified(repo):
    """With 5 creates and a failure on the third, 2 events are really on the
    athlete's calendar and already synced to their devices. The report used
    to say `changes == []`, the audit log said REJECTED with no Changes
    section, and the notification said "No changes written." — the artefact
    the athlete reads actively misstated what happened to their own week."""
    class FailsOnThirdCreate(FakeClient):
        def create_event(self, day, sport, name, description, moving_time_s,
                         start_time=None):
            if len(self.created) == 2:
                raise IcuError("intervals.icu returned 503 for /events")
            return super().create_event(day, sport, name, description, moving_time_s)

    # `five_session_plan` totals 340min across the week. Under the module's
    # default TODAY (2026-09-06, a Sunday), the fake history's one activity
    # (2026-09-01) falls inside the current, now-complete week, giving
    # `derive_state` a 300min "most recent complete week" baseline — and the
    # 10% ramp cap (330min) then rejects this fixture outright before any
    # write happens, a validator concern unrelated to what this test is
    # about (a write failing partway through). One day earlier, there is no
    # complete week at all in the fake history yet (the activity falls after
    # the last complete week ends), so `ramp_allowance_s` returns `None` and
    # the ramp rule does not apply — not "the same baseline, recalibrated",
    # but no baseline to rank against at all.
    partial_write_today = date(2026, 9, 5)

    seen = []
    client = FailsOnThirdCreate()
    report = run_weekly(**_kwargs(repo, client, FakeLlm(five_session_plan()),
                                  dry_run=False, today=partial_write_today,
                                  notifier=lambda t, b: seen.append((t, b))))

    assert report.ok is False
    assert len(client.created) == 2, "fixture precondition: two events really landed"

    # 1. the report knows what landed
    assert [c.name for c in report.changes] == ["Threshold", "Bike easy"]

    # 2. the audit log says so
    text = (repo / "logs" / f"{partial_write_today.isoformat()}-weekly.md").read_text()
    assert "PARTIAL" in text
    assert "503" in text
    assert "Threshold" in text and "Bike easy" in text
    assert "Run easy" not in text.split("## Changes")[-1]

    # 3. and so does the notification the athlete actually sees
    assert len(seen) == 1
    body = seen[0][1]
    assert "No changes written" not in body
    assert "PARTIAL" in body and "2" in body

    # 4. the ledger matches the calendar
    ledger = json.loads((repo / "logs" / "ledger.json").read_text())
    assert set(ledger) == {"e1", "e2"}


def test_a_failure_before_any_write_still_reports_no_changes(repo):
    """The partial-write reporting must not invent changes that never landed."""
    class BlowsUpOnFirstCreate(FakeClient):
        def create_event(self, *a, **kw):
            raise IcuError("intervals.icu returned 503 for /events")

    seen = []
    report = run_weekly(**_kwargs(repo, BlowsUpOnFirstCreate(), FakeLlm(good_plan()),
                                  dry_run=False,
                                  notifier=lambda t, b: seen.append((t, b))))
    assert report.ok is False
    assert report.changes == []
    text = (repo / "logs" / f"{TODAY.isoformat()}-weekly.md").read_text()
    assert "REJECTED" in text
    assert "No changes written" in seen[0][1]


# --- I7: skipped calendar events are surfaced in the audit log -------------

def test_skipped_calendar_events_are_counted_in_the_audit_log(repo):
    # A run fetches two event windows — the write window ahead of today, and
    # last week for the coverage check — and `get_events` *replaces*
    # `skipped_events` on each call rather than accumulating it. So the agent
    # has to read the count after each call and sum. Giving the two windows
    # different counts is what pins that down: reading once at the end would
    # report 1 here, and summing a single reused value would report 6.
    class ClientWithSkips(FakeClient):
        def get_events(self, oldest, newest):
            self.skipped_events = 3 if newest > TODAY else 1
            return []

    run_weekly(**_kwargs(repo, ClientWithSkips(), FakeLlm(good_plan()),
                         dry_run=False, notifier=lambda t, b: None))
    text = (repo / "logs" / f"{TODAY.isoformat()}-weekly.md").read_text()
    assert "skipped as unparseable: 4" in text


# --- M7: a dry run says so, unmistakably ----------------------------------

# --- Task 4: scheduling is wired into the weekly run -----------------------

def test_written_sessions_carry_start_times(repo):
    class TimeCapturingClient(FakeClient):
        def __init__(self):
            super().__init__()
            self.times = []

        def create_event(self, day, sport, name, description, moving_time_s,
                         start_time=None):
            self.times.append((day, start_time))
            return super().create_event(day, sport, name, description, moving_time_s)

    client = TimeCapturingClient()
    report = run_weekly(**_kwargs(repo, client, FakeLlm(good_plan()),
                                  dry_run=False, notifier=lambda t, b: None))
    assert report.ok is True
    assert client.times, "no events were created"
    assert all(t is not None for _, t in client.times), \
        f"some sessions had no start time: {client.times}"


def test_scheduling_warnings_reach_the_report_and_audit_log(repo):
    """Controller ruling (overrides the brief): the brief's original version
    of this test planned a 300-minute session on a Wednesday, but Wednesday's
    availability cap is 90 minutes, so `_availability` rejects the plan,
    validation fails before scheduling ever runs, and the test's
    `if report.ok:` guard meant it asserted nothing at all — a vacuous test.

    Worse, with the real policy the warning branch is unreachable from any
    plan that passes validation: weekday caps are 60-90 minutes, far below
    the 210 minutes needed to overrun 18:30-22:00, and Saturday's 240 minutes
    starting 09:00 ends at 13:00.

    Rewritten per the controller's ruling: the copied `availability.yaml`
    has `evening_must_end_by` overridden to "19:00", and the plan is a
    single 90-minute Tuesday (2026-09-08) ride. 90 minutes is exactly
    Tuesday's availability cap, so it passes every guardrail; 90 is over
    `morning_max_minutes` (75), so it goes to the evening; it starts at
    18:30 and ends at 20:00, which is past the overridden 19:00 limit, so it
    genuinely warns. Asserted unconditionally — no `if report.ok:` guard.
    """
    availability_path = repo / "policy" / "availability.yaml"
    overridden = availability_path.read_text().replace(
        'evening_must_end_by: "22:00"', 'evening_must_end_by: "19:00"')
    assert overridden != availability_path.read_text(), \
        "override did not match the availability.yaml text"
    availability_path.write_text(overridden)

    def evening_overrun_plan():
        step = Step(duration_s=90 * 60, distance_m=None, target="65-75%", cadence=None)
        return WeekPlan(sessions=(Session(
            date=date(2026, 9, 8), sport=Sport.BIKE, name="Tuesday ride",
            intensity=Intensity.ENDURANCE,
            blocks=(Block("Main", 1, (step,)),), notes=""),))

    report = run_weekly(**_kwargs(repo, FakeClient(), FakeLlm(evening_overrun_plan()),
                                  dry_run=True, notifier=lambda t, b: None))

    assert report.ok is True
    assert report.warnings, "a 90min evening ride past the 19:00 cutoff should warn"
    log = (repo / "logs" / f"{TODAY.isoformat()}-weekly.md").read_text()
    assert "Warnings" in log


def test_a_dry_run_notification_says_it_was_a_dry_run(repo):
    seen = []
    run_weekly(**_kwargs(repo, FakeClient(), FakeLlm(good_plan()),
                         dry_run=True, notifier=lambda t, b: seen.append((t, b))))
    assert "DRY RUN" in seen[0][1]


def test_a_failed_dry_run_notification_also_says_dry_run(repo):
    seen = []
    run_weekly(**_kwargs(repo, FakeClient(), FakeLlm(bad_plan()),
                         dry_run=True, notifier=lambda t, b: seen.append((t, b))))
    assert "DRY RUN" in seen[0][1]


def test_a_real_run_notification_does_not_say_dry_run(repo):
    seen = []
    run_weekly(**_kwargs(repo, FakeClient(), FakeLlm(good_plan()),
                         dry_run=False, notifier=lambda t, b: seen.append((t, b))))
    assert "DRY RUN" not in seen[0][1]


# --- Final review, FIX 4: a failing audit-log write must not defeat the
# "_finish always runs" invariant it is half of. -------------------------

def test_an_unwritable_audit_log_still_notifies_and_returns_a_report(
        repo, monkeypatch, caplog):
    """The success path's `_finish` is a tail call: an unguarded raise from
    `_write_audit_log` there escaped `run_weekly` altogether — no
    notification, no report, and the caller (the CLI) got a bare traceback
    for a week that had already been written to the calendar."""
    def boom(*a, **kw):
        raise OSError("Read-only file system: 'logs'")

    monkeypatch.setattr("coach.agent._write_audit_log", boom)
    seen = []
    with caplog.at_level(logging.ERROR, logger="coach.agent"):
        report = run_weekly(**_kwargs(repo, FakeClient(), FakeLlm(good_plan()),
                                      dry_run=False,
                                      notifier=lambda t, b: seen.append((t, b))))

    assert report.ok is True
    assert len(seen) == 1, f"notifier fired {len(seen)} time(s), expected once"
    assert "could not write the audit log" in caplog.text
    assert "Read-only file system" in caplog.text


def test_an_unwritable_audit_log_on_the_rejected_path_notifies_exactly_once(
        repo, monkeypatch, caplog):
    """The retry-exhausted path calls `_finish` from *inside* the try block.
    An unguarded raise there was caught by the catch-all, which called
    `_finish` a second time — a duplicate notification telling the athlete
    twice about one failed week — before the second write raised again and
    escaped anyway. Exactly one notification, and the run still returns."""
    def boom(*a, **kw):
        raise OSError("No space left on device")

    monkeypatch.setattr("coach.agent._write_audit_log", boom)
    seen = []
    with caplog.at_level(logging.ERROR, logger="coach.agent"):
        report = run_weekly(**_kwargs(repo, FakeClient(), FakeLlm(bad_plan()),
                                      dry_run=False,
                                      notifier=lambda t, b: seen.append((t, b))))

    assert report.ok is False
    assert len(seen) == 1, f"notifier fired {len(seen)} time(s), expected once"
    assert "No space left on device" in caplog.text


def test_a_construction_failure_with_an_unwritable_audit_log_still_notifies(
        tmp_path, monkeypatch, caplog):
    """`report_construction_failure` delegates to `_finish`, so it inherits
    the same guarantee: the CLI must still get its notification and must not
    turn a reported failure into an unhandled one."""
    from coach.agent import report_construction_failure

    def boom(*a, **kw):
        raise PermissionError("cannot create 'logs'")

    monkeypatch.setattr("coach.agent._write_audit_log", boom)
    seen = []
    with caplog.at_level(logging.ERROR, logger="coach.agent"):
        report_construction_failure(tmp_path / "logs", TODAY, "MissingCredentials: x",
                                    notifier=lambda t, b: seen.append((t, b)))

    assert len(seen) == 1
    assert "cannot create 'logs'" in caplog.text


# --- Coverage of last week is reported every run --------------------------

class ClientWithLastWeek(FakeClient):
    """Reports a session this system wrote last week, and no activity for it.

    The two `get_events` windows are distinguished by date: the write window
    starts at today, the coverage window ends at it.
    """

    def get_events(self, oldest, newest):
        if newest > TODAY:
            return []
        return [PlannedEvent(id="e1", date=date(2026, 9, 2), sport=Sport.BIKE,
                             name="Turbo", description="", moving_time_s=3600)]


def _own_e1(repo):
    (repo / "logs").mkdir(exist_ok=True)
    (repo / "logs" / "ledger.json").write_text(json.dumps({"e1": "2026-09-02"}))


def test_the_audit_log_reports_last_weeks_coverage(repo):
    _own_e1(repo)
    run_weekly(**_kwargs(repo, ClientWithLastWeek(), FakeLlm(good_plan()),
                         dry_run=True, notifier=lambda t, b: None))
    text = (repo / "logs" / f"{TODAY.isoformat()}-weekly.md").read_text()
    assert "## Coverage" in text
    assert "accounted for: 0/1" in text
    assert "2026-09-02 BIKE Turbo" in text


def test_coverage_is_reported_on_a_rejected_run_too(repo):
    """The reason coverage is computed before the planning loop.

    A run that refuses to plan is exactly when a distrusted ramp baseline
    matters most — if last week is invisible, the ceiling that rejected the
    plan was computed from a week with a hole in it. Reporting coverage only
    on successful runs would hide it precisely when it explains the failure.
    """
    _own_e1(repo)
    report = run_weekly(**_kwargs(repo, ClientWithLastWeek(), FakeLlm(bad_plan()),
                                  dry_run=False, notifier=lambda t, b: None))
    assert report.ok is False
    text = (repo / "logs" / f"{TODAY.isoformat()}-weekly.md").read_text()
    assert "REJECTED" in text
    assert "## Coverage" in text
    assert "2026-09-02 BIKE Turbo" in text


def test_a_covered_week_reports_no_unaccounted_sessions(repo):
    class Covered(ClientWithLastWeek):
        def get_activities(self, oldest, newest):
            # Keeps the base fixture's activity so the ramp baseline is
            # unchanged and this test fails only on what it is about.
            return super().get_activities(oldest, newest) + [
                Activity(id="a1", date=date(2026, 9, 2), sport=Sport.BIKE,
                         moving_time_s=3600, distance_m=30000,
                         training_load=60, average_hr=140, average_power_w=200)]

    _own_e1(repo)
    report = run_weekly(**_kwargs(repo, Covered(), FakeLlm(good_plan()),
                                  dry_run=True, notifier=lambda t, b: None))
    assert report.coverage.complete
    text = (repo / "logs" / f"{TODAY.isoformat()}-weekly.md").read_text()
    assert "accounted for: 1/1" in text
    assert "unaccounted for" not in text


def test_events_the_athlete_owns_are_not_counted_against_coverage(repo):
    """Same client, empty ledger: the event is theirs, so there is nothing
    for this system to account for and no alarm to raise."""
    report = run_weekly(**_kwargs(repo, ClientWithLastWeek(), FakeLlm(good_plan()),
                                  dry_run=True, notifier=lambda t, b: None))
    assert report.coverage.planned_count == 0
    text = (repo / "logs" / f"{TODAY.isoformat()}-weekly.md").read_text()
    assert "nothing to account for" in text
