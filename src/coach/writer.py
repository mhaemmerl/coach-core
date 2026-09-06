"""Ledger-guarded reconciliation between a WeekPlan and the athlete's calendar.

``logs/ledger.json`` is the authoritative record of which calendar events this
system created. An event id absent from the ledger belongs to the athlete —
a session they added by hand — and must never be modified or deleted.
``plan_changes`` is pure (no I/O, no writes); ``apply_changes`` performs the
actual writes and enforces the blast-radius cap before touching anything.

``apply_changes`` accepts an optional ``save`` callback, invoked right after
each ledger mutation, so a caller can persist the ledger incrementally
rather than only once at the end — otherwise a crash between a successful
``client.create_event`` and the caller's own save would leave a real,
synced calendar event with no ledger entry, and the next run would create
an unreconcilable duplicate for the same slot.

``Ledger.load`` raises ``LedgerError`` (not a raw ``json.JSONDecodeError``)
for a ledger file that exists but cannot be parsed as a JSON object, so the
fail-closed exception handler around the unattended weekly run (Task 9)
catches it like any other guardrail failure. A missing file still returns
an empty ledger, not an error.

``plan_changes`` raises ``DuplicateSlot`` if two sessions in the plan, or
two ledger-owned events, share the same (date, sport) key — a backstop
behind ``coach.validate``'s ``duplicate_slot`` rule, which should reject
such a plan before it reaches here.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import date, time, timedelta
from pathlib import Path
from typing import Callable, Protocol, Sequence, runtime_checkable

from coach.compiler import compile_session
from coach.models import PlannedEvent, Session, Sport, WeekPlan


class BlastRadiusExceeded(RuntimeError):
    pass


class DuplicateSlot(RuntimeError):
    """More than one session/event maps to the same (date, sport) key.

    A backstop: ``coach.validate``'s ``duplicate_slot`` rule should catch
    this before a plan ever reaches here, but ``plan_changes`` must never
    silently collapse a collision into a single dict entry and drop a
    session with no error, no log, and no ``Change``.
    """
    pass


class LedgerError(RuntimeError):
    """``logs/ledger.json`` exists but cannot be trusted.

    Deliberately a plain ``RuntimeError`` subclass (not
    ``json.JSONDecodeError``) so the fail-closed ``except`` clause around
    the unattended Sunday job (Task 9) catches it like any other guardrail
    failure instead of crashing on an uncaught parse error.
    """
    pass


@dataclass(frozen=True)
class Change:
    action: str                # "create" | "update" | "delete"
    day: date
    name: str
    event_id: str | None
    session: Session | None = None

    def describe(self) -> str:
        return f"{self.action:6} {self.day} {self.name}"


class Ledger:
    """Event ids this system created. Anything absent belongs to the athlete."""

    def __init__(self, entries: dict[str, str] | None = None) -> None:
        self._entries = dict(entries or {})

    @classmethod
    def load(cls, path: Path) -> "Ledger":
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text())
        except json.JSONDecodeError as e:
            raise LedgerError(f"ledger at {path} is not valid JSON: {e}") from e
        if not isinstance(data, dict):
            raise LedgerError(
                f"ledger at {path} must contain a JSON object mapping event "
                f"ids to dates, got {type(data).__name__}")
        return cls(data)

    def save(self, path: Path) -> None:
        """Persist the ledger atomically: write a temp file, then rename.

        ``apply_changes`` calls this after *every* individual mutation, so it
        runs repeatedly during a live write to the athlete's calendar. A plain
        ``write_text`` truncates the file first, so a crash (or a power loss)
        in the middle of one leaves a truncated — and therefore unparseable —
        ledger. That is the single artefact standing between this system and
        the athlete's own calendar events: losing it means every event this
        system created becomes unowned and unreconcilable. A rename on the
        same filesystem is atomic, so a reader sees either the whole previous
        ledger or the whole new one, never a half-written one.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._entries, indent=2, sort_keys=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())      # durable before the rename, not just buffered
            os.replace(tmp, path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def owns(self, event_id: str) -> bool:
        return event_id in self._entries

    def add(self, event_id: str, day: date) -> None:
        self._entries[event_id] = day.isoformat()

    def remove(self, event_id: str) -> None:
        self._entries.pop(event_id, None)


class _Writable(Protocol):
    def create_event(self, day: date, sport: Sport, name: str, description: str,
                     moving_time_s: int | None,
                     start_time: time | None = None) -> str: ...
    def update_event(self, event_id: str, day: date, sport: Sport, name: str,
                     description: str, moving_time_s: int | None,
                     start_time: time | None = None) -> None: ...
    def delete_event(self, event_id: str) -> None: ...


def _in_window(day: date, today: date, window_days: int) -> bool:
    return today < day <= today + timedelta(days=window_days)


def _index_by_slot(items, key_fn, kind: str) -> dict:
    """Build a (date, sport) -> item map, refusing silent collisions.

    A plain dict comprehension would let a later item overwrite an earlier
    one for the same key with no error and no trace — a planned session (or
    an owned calendar event) would simply vanish. Raise instead: this is a
    backstop behind ``coach.validate``'s ``duplicate_slot`` rule, which
    should catch a colliding plan before it ever reaches here.
    """
    out: dict = {}
    for item in items:
        key = key_fn(item)
        if key in out:
            day, sport = key
            raise DuplicateSlot(
                f"more than one {kind} for {sport.value} on {day}; only one "
                f"per sport per day is supported")
        out[key] = item
    return out


def plan_changes(plan: WeekPlan, existing: Sequence[PlannedEvent], ledger: Ledger,
                 today: date, window_days: int) -> list[Change]:
    """Diff desired plan against the calendar. Pure — performs no writes.

    Only events the ledger owns are ever considered for update/delete; an
    event absent from the ledger is invisible to this reconciliation and is
    therefore never touched.

    Raises ``DuplicateSlot`` rather than silently dropping a session if two
    sessions in ``plan`` (or two owned events in ``existing``) share the
    same (date, sport) key.
    """
    desired = _index_by_slot(
        (s for s in plan.sessions if _in_window(s.date, today, window_days)),
        lambda s: (s.date, s.sport), "planned session")
    owned = _index_by_slot(
        (e for e in existing if ledger.owns(e.id) and _in_window(e.date, today, window_days)),
        lambda e: (e.date, e.sport), "owned calendar event")

    changes: list[Change] = []
    for key, session in sorted(desired.items(), key=lambda kv: kv[0][0]):
        event = owned.get(key)
        if event is None:
            changes.append(Change("create", session.date, session.name, None, session))
        elif (event.description != compile_session(session)
              or event.name != session.name
              or event.moving_time_s != session.duration_s
              or event.start_time != session.start_time):
            changes.append(Change("update", session.date, session.name, event.id, session))
    for key, event in sorted(owned.items(), key=lambda kv: kv[0][0]):
        if key not in desired:
            changes.append(Change("delete", event.date, event.name, event.id, None))
    return changes


def apply_changes(client: _Writable, changes: Sequence[Change], ledger: Ledger,
                  max_changes: int, dry_run: bool, *,
                  save: Callable[[], None] | None = None,
                  on_applied: Callable[[Change], None] | None = None) -> list[Change]:
    """Apply changes under the blast-radius cap.

    Aborts before any write if the cap is exceeded — the check happens
    before the loop below issues a single client call.

    ``save``, if given, is invoked immediately after each individual ledger
    mutation (after each create's ``ledger.add`` and each delete's
    ``ledger.remove``) — never batched to the end. Without it, a process
    that dies mid-batch leaves an event on the athlete's calendar (already
    synced to their devices) with no corresponding ledger entry: the next
    run wouldn't see it as owned and would create a second, permanently
    unreconcilable duplicate for the same slot. ``save`` is never called in
    dry-run mode, since nothing was written.

    ``on_applied``, if given, is invoked with each change immediately after
    it has actually landed on the calendar. The return value only exists on
    the success path, so a caller that relies on it alone has no idea what
    landed when a write fails part-way through — which is how a run that
    created two real, device-synced events came to be reported to the
    athlete as "No changes written." The spec's own "crash mid-write → log
    exactly what landed" row needs this incremental signal.
    """
    if len(changes) > max_changes:
        raise BlastRadiusExceeded(
            f"{len(changes)} changes requested, cap is {max_changes}. Nothing written.")
    if dry_run:
        return list(changes)

    for c in changes:
        if c.action == "create":
            assert c.session is not None
            new_id = client.create_event(
                day=c.session.date, sport=c.session.sport, name=c.session.name,
                description=compile_session(c.session),
                moving_time_s=c.session.duration_s,
                start_time=c.session.start_time)
            ledger.add(new_id, c.session.date)
            if save is not None:
                save()
        elif c.action == "update":
            assert c.session is not None and c.event_id is not None
            client.update_event(
                event_id=c.event_id, day=c.session.date, sport=c.session.sport,
                name=c.session.name, description=compile_session(c.session),
                moving_time_s=c.session.duration_s,
                start_time=c.session.start_time)
        elif c.action == "delete":
            assert c.event_id is not None
            client.delete_event(c.event_id)
            ledger.remove(c.event_id)
            if save is not None:
                save()
        if on_applied is not None:
            on_applied(c)
    return list(changes)


@runtime_checkable
class LedgerStore(Protocol):
    """Where the record of "which events are ours" is kept.

    ``apply_changes`` saves after every individual mutation, so an
    implementation must make ``save`` durable and atomic: a crash mid-save
    that truncates the ledger would orphan calendar events, and an orphaned
    event is one the system can no longer recognise as its own — it becomes
    indistinguishable from the athlete's own.
    """

    def load(self) -> Ledger: ...

    def save(self, ledger: Ledger) -> None: ...


class JsonLedgerStore:
    """A JSON file on disk — today's behaviour, atomic save preserved."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> Ledger:
        return Ledger.load(self._path)

    def save(self, ledger: Ledger) -> None:
        ledger.save(self._path)
