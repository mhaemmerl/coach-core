import dataclasses
import json
import os
from datetime import date, timedelta
from datetime import time as _time
from pathlib import Path

import pytest

from coach.compiler import compile_session
from coach.models import (Block, Intensity, PlannedEvent, Session, Sport, Step,
                          WeekPlan)
from coach.writer import (BlastRadiusExceeded, Change, DuplicateSlot, Ledger,
                          LedgerError, apply_changes, plan_changes)

TODAY = date(2026, 9, 5)
WINDOW = 14


def session(day, name="Easy", sport=Sport.RUN, minutes=60):
    step = Step(duration_s=minutes * 60, distance_m=None, target="65-75%", cadence=None)
    return Session(date=day, sport=sport, name=name, intensity=Intensity.ENDURANCE,
                   blocks=(Block("Main", 1, (step,)),), notes="")


def event(eid, day, name="Easy", sport=Sport.RUN, description=None, minutes=60):
    return PlannedEvent(id=eid, date=day, sport=sport, name=name,
                        description=description if description is not None
                        else compile_session(session(day, name, sport, minutes)),
                        moving_time_s=minutes * 60)


class FakeClient:
    def __init__(self):
        self.created, self.updated, self.deleted = [], [], []
        self._next = 100

    def create_event(self, day, sport, name, description, moving_time_s,
                     start_time=None):
        self._next += 1
        self.created.append((day, name))
        return str(self._next)

    def update_event(self, event_id, day, sport, name, description, moving_time_s,
                     start_time=None):
        self.updated.append((event_id, day, name))

    def delete_event(self, event_id):
        self.deleted.append(event_id)


def test_ledger_roundtrips_through_disk(tmp_path):
    p = tmp_path / "ledger.json"
    led = Ledger.load(p)
    led.add("42", date(2026, 9, 8))
    led.save(p)
    assert Ledger.load(p).owns("42")
    assert not Ledger.load(p).owns("99")


def test_missing_ledger_file_loads_empty(tmp_path):
    assert Ledger.load(tmp_path / "nope.json").owns("1") is False


def test_creates_sessions_that_do_not_exist():
    plan = WeekPlan(sessions=(session(date(2026, 9, 8)),))
    changes = plan_changes(plan, [], Ledger(), TODAY, WINDOW)
    assert [c.action for c in changes] == ["create"]


def test_never_touches_an_event_it_does_not_own():
    athlete_event = event("777", date(2026, 9, 8), name="My own ride")
    changes = plan_changes(WeekPlan(sessions=()), [athlete_event], Ledger(), TODAY, WINDOW)
    assert changes == []


def test_deletes_its_own_orphaned_event():
    led = Ledger()
    led.add("777", date(2026, 9, 8))
    orphan = event("777", date(2026, 9, 8))
    changes = plan_changes(WeekPlan(sessions=()), [orphan], led, TODAY, WINDOW)
    assert [c.action for c in changes] == ["delete"]
    assert changes[0].event_id == "777"


def test_updates_when_the_workout_text_changed():
    led = Ledger()
    led.add("777", date(2026, 9, 8))
    stale = event("777", date(2026, 9, 8), description="Main\n- 20m 60%")
    plan = WeekPlan(sessions=(session(date(2026, 9, 8)),))
    changes = plan_changes(plan, [stale], led, TODAY, WINDOW)
    assert [c.action for c in changes] == ["update"]


def test_is_idempotent_when_nothing_changed():
    led = Ledger()
    led.add("777", date(2026, 9, 8))
    existing = event("777", date(2026, 9, 8))
    plan = WeekPlan(sessions=(session(date(2026, 9, 8)),))
    assert plan_changes(plan, [existing], led, TODAY, WINDOW) == []


def test_ignores_events_outside_the_write_window():
    led = Ledger()
    far = TODAY + timedelta(days=WINDOW + 5)
    led.add("777", far)
    changes = plan_changes(WeekPlan(sessions=()), [event("777", far)], led, TODAY, WINDOW)
    assert changes == []


def test_ignores_events_on_or_before_today():
    led = Ledger()
    led.add("777", TODAY)
    changes = plan_changes(WeekPlan(sessions=()), [event("777", TODAY)], led, TODAY, WINDOW)
    assert changes == []


def test_apply_writes_nothing_in_dry_run():
    client = FakeClient()
    plan = WeekPlan(sessions=(session(date(2026, 9, 8)),))
    changes = plan_changes(plan, [], Ledger(), TODAY, WINDOW)
    applied = apply_changes(client, changes, Ledger(), max_changes=5, dry_run=True)
    assert applied == changes
    assert client.created == []


def test_apply_records_new_ids_in_the_ledger():
    client, led = FakeClient(), Ledger()
    plan = WeekPlan(sessions=(session(date(2026, 9, 8)),))
    changes = plan_changes(plan, [], led, TODAY, WINDOW)
    apply_changes(client, changes, led, max_changes=5, dry_run=False)
    assert client.created == [(date(2026, 9, 8), "Easy")]
    assert led.owns("101")


def test_apply_forgets_deleted_ids():
    client, led = FakeClient(), Ledger()
    led.add("777", date(2026, 9, 8))
    changes = plan_changes(WeekPlan(sessions=()), [event("777", date(2026, 9, 8))],
                           led, TODAY, WINDOW)
    apply_changes(client, changes, led, max_changes=5, dry_run=False)
    assert client.deleted == ["777"]
    assert not led.owns("777")


def test_blast_radius_aborts_before_writing_anything():
    client = FakeClient()
    plan = WeekPlan(sessions=tuple(
        session(TODAY + timedelta(days=i), name=f"S{i}") for i in range(1, 8)))
    changes = plan_changes(plan, [], Ledger(), TODAY, WINDOW)
    with pytest.raises(BlastRadiusExceeded, match="7"):
        apply_changes(client, changes, Ledger(), max_changes=5, dry_run=False)
    assert client.created == []


# --- Finding 1(b): plan_changes must not silently collapse same-slot collisions ---

def test_plan_changes_raises_on_duplicate_desired_sessions():
    plan = WeekPlan(sessions=(
        session(date(2026, 9, 8), name="AM"),
        session(date(2026, 9, 8), name="PM"),
    ))
    with pytest.raises(DuplicateSlot):
        plan_changes(plan, [], Ledger(), TODAY, WINDOW)


def test_plan_changes_raises_on_duplicate_owned_events():
    led = Ledger()
    led.add("111", date(2026, 9, 8))
    led.add("222", date(2026, 9, 8))
    existing = [event("111", date(2026, 9, 8), name="AM"),
               event("222", date(2026, 9, 8), name="PM")]
    with pytest.raises(DuplicateSlot):
        plan_changes(WeekPlan(sessions=()), existing, led, TODAY, WINDOW)


# --- Finding 2: a corrupt or missing ledger must fail closed, not raise raw json errors ---

def test_ledger_load_raises_ledger_error_on_corrupt_json(tmp_path):
    p = tmp_path / "ledger.json"
    p.write_text("{not valid json")
    with pytest.raises(LedgerError, match=str(p)):
        Ledger.load(p)


def test_ledger_load_raises_ledger_error_on_non_object_json(tmp_path):
    p = tmp_path / "ledger.json"
    p.write_text("[1, 2, 3]")
    with pytest.raises(LedgerError, match=str(p)):
        Ledger.load(p)


def test_ledger_load_of_missing_file_still_returns_empty(tmp_path):
    # Not a LedgerError: a missing file is the expected first-run state.
    assert Ledger.load(tmp_path / "nope.json").owns("1") is False


# --- Finding 3: apply_changes must persist incrementally via `save`, not just in memory ---

def test_apply_calls_save_once_per_create():
    client, led = FakeClient(), Ledger()
    calls = []
    plan = WeekPlan(sessions=(
        session(date(2026, 9, 8), name="A"),
        session(date(2026, 9, 9), name="B"),
    ))
    changes = plan_changes(plan, [], led, TODAY, WINDOW)
    apply_changes(client, changes, led, max_changes=5, dry_run=False,
                  save=lambda: calls.append("saved"))
    assert len(changes) == 2
    assert len(calls) == 2


def test_apply_calls_save_once_per_delete():
    client, led = FakeClient(), Ledger()
    led.add("111", date(2026, 9, 8))
    led.add("222", date(2026, 9, 9))
    existing = [event("111", date(2026, 9, 8)), event("222", date(2026, 9, 9))]
    calls = []
    changes = plan_changes(WeekPlan(sessions=()), existing, led, TODAY, WINDOW)
    apply_changes(client, changes, led, max_changes=5, dry_run=False,
                  save=lambda: calls.append("saved"))
    assert len(changes) == 2
    assert len(calls) == 2


def test_apply_does_not_call_save_for_a_plain_update():
    client, led = FakeClient(), Ledger()
    led.add("777", date(2026, 9, 8))
    stale = event("777", date(2026, 9, 8), description="Main\n- 20m 60%")
    plan = WeekPlan(sessions=(session(date(2026, 9, 8)),))
    calls = []
    changes = plan_changes(plan, [stale], led, TODAY, WINDOW)
    apply_changes(client, changes, led, max_changes=5, dry_run=False,
                  save=lambda: calls.append("saved"))
    assert [c.action for c in changes] == ["update"]
    assert calls == []


def test_apply_never_calls_save_in_dry_run():
    client = FakeClient()
    plan = WeekPlan(sessions=(session(date(2026, 9, 8)),))
    changes = plan_changes(plan, [], Ledger(), TODAY, WINDOW)
    calls = []
    apply_changes(client, changes, Ledger(), max_changes=5, dry_run=True,
                  save=lambda: calls.append("saved"))
    assert calls == []


def test_apply_persists_incrementally_so_a_mid_batch_crash_keeps_earlier_ids(tmp_path):
    ledger_path = tmp_path / "ledger.json"

    class FlakyClient(FakeClient):
        def create_event(self, day, sport, name, description, moving_time_s,
                         start_time=None):
            if name == "B":
                raise RuntimeError("simulated crash after first create")
            return super().create_event(day, sport, name, description, moving_time_s)

    client, led = FlakyClient(), Ledger()
    plan = WeekPlan(sessions=(
        session(date(2026, 9, 8), name="A"),
        session(date(2026, 9, 9), name="B"),
    ))
    changes = plan_changes(plan, [], led, TODAY, WINDOW)
    with pytest.raises(RuntimeError, match="simulated crash"):
        apply_changes(client, changes, led, max_changes=5, dry_run=False,
                      save=lambda: led.save(ledger_path))

    # The crash happened mid-batch, but the id created before it must
    # already be durable on disk — not just in the in-memory ledger.
    persisted = Ledger.load(ledger_path)
    assert persisted.owns("101")


# --- Finding 4: idempotency must also consider moving_time_s, not just text ---

def test_updates_when_moving_time_drifted_from_the_rendered_text():
    """The diff must not be satisfied by matching description text alone.

    This test used to rely on the compiler bug that made it possible for two
    different durations to render identically (distance_m displaced
    duration_s). That bug is fixed, so the fixture now models the case that
    remains real: an event whose description matches what we would write, but
    whose stored moving_time has drifted from it. Comparing moving_time_s as
    well as text is what catches that.
    """
    led = Ledger()
    led.add("777", date(2026, 9, 8))
    step = Step(duration_s=70 * 60, distance_m=20_000, target="65-75%", cadence=None)
    new = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Easy",
                  intensity=Intensity.ENDURANCE, blocks=(Block("Main", 1, (step,)),),
                  notes="")
    existing = PlannedEvent(id="777", date=date(2026, 9, 8), sport=Sport.RUN, name="Easy",
                            description=compile_session(new),      # text matches
                            moving_time_s=60 * 60)                 # duration does not

    changes = plan_changes(WeekPlan(sessions=(new,)), [existing], led, TODAY, WINDOW)
    assert [c.action for c in changes] == ["update"]


def test_a_duration_change_is_visible_in_the_rendered_text_even_with_a_distance():
    """Regression guard for the compiler fix: two sessions differing only in
    duration_s must never compile to the same workout text, whether or not a
    distance is also set. When they did, the device received a step no
    guardrail had bounded."""
    def sess(seconds: int) -> Session:
        step = Step(duration_s=seconds, distance_m=20_000, target="65-75%", cadence=None)
        return Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Easy",
                       intensity=Intensity.ENDURANCE,
                       blocks=(Block("Main", 1, (step,)),), notes="")

    assert compile_session(sess(60 * 60)) != compile_session(sess(70 * 60))


# --- M2: the ledger must survive a crash mid-save --------------------------

def test_the_ledger_is_written_atomically(tmp_path, monkeypatch):
    """`apply_changes` saves after EVERY mutation, so a save runs repeatedly
    during a live write. A plain write_text truncates first, so a crash
    mid-write leaves an unparseable ledger — and the ledger is the only thing
    standing between this system and the athlete's own calendar events."""
    path = tmp_path / "logs" / "ledger.json"
    ledger = Ledger({"e1": "2026-09-08"})
    ledger.save(path)
    assert json.loads(path.read_text()) == {"e1": "2026-09-08"}

    ledger.add("e2", date(2026, 9, 13))

    real_replace = os.replace

    def crash(src, dst):
        raise OSError("simulated crash between write and rename")

    monkeypatch.setattr(os, "replace", crash)
    with pytest.raises(OSError):
        ledger.save(path)
    monkeypatch.setattr(os, "replace", real_replace)

    # The previous ledger is intact — not truncated, not half-written.
    assert json.loads(path.read_text()) == {"e1": "2026-09-08"}
    # And no temp file was left behind to accumulate in logs/.
    assert [p.name for p in path.parent.iterdir()] == ["ledger.json"]


def test_an_atomically_saved_ledger_round_trips(tmp_path):
    path = tmp_path / "logs" / "ledger.json"
    ledger = Ledger()
    ledger.add("e1", date(2026, 9, 8))
    ledger.save(path)
    ledger.add("e2", date(2026, 9, 13))
    ledger.save(path)                       # overwrite an existing file
    reloaded = Ledger.load(path)
    assert reloaded.owns("e1") and reloaded.owns("e2")


def test_a_changed_start_time_triggers_an_update():
    led = Ledger()
    led.add("777", date(2026, 9, 8))
    existing = event("777", date(2026, 9, 8))
    existing = PlannedEvent(id=existing.id, date=existing.date, sport=existing.sport,
                            name=existing.name, description=existing.description,
                            moving_time_s=existing.moving_time_s,
                            start_time=_time(18, 30))
    s = session(date(2026, 9, 8))
    s = dataclasses.replace(s, start_time=_time(7, 30))
    changes = plan_changes(WeekPlan(sessions=(s,)), [existing], led, TODAY, WINDOW)
    assert [c.action for c in changes] == ["update"]


def test_an_identical_start_time_is_still_idempotent():
    import dataclasses as _dc
    led = Ledger()
    led.add("777", date(2026, 9, 8))
    s = _dc.replace(session(date(2026, 9, 8)), start_time=_time(7, 30))
    existing = PlannedEvent(id="777", date=s.date, sport=s.sport, name=s.name,
                            description=compile_session(s),
                            moving_time_s=s.duration_s, start_time=_time(7, 30))
    assert plan_changes(WeekPlan(sessions=(s,)), [existing], led, TODAY, WINDOW) == []


def test_apply_passes_the_start_time_to_the_client():
    import dataclasses as _dc

    class TimeCapturingClient(FakeClient):
        def __init__(self):
            super().__init__()
            self.times = []

        def create_event(self, day, sport, name, description, moving_time_s,
                         start_time=None):
            self.times.append(start_time)
            return super().create_event(day, sport, name, description, moving_time_s)

    client = TimeCapturingClient()
    s = _dc.replace(session(date(2026, 9, 8)), start_time=_time(7, 30))
    changes = plan_changes(WeekPlan(sessions=(s,)), [], Ledger(), TODAY, WINDOW)
    apply_changes(client, changes, Ledger(), max_changes=16, dry_run=False)
    assert client.times == [_time(7, 30)]
