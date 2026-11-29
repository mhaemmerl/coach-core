"""The unattended weekly job: plan, validate, write, log — no human in the loop.

Expected to run once a week, typically on a Sunday evening, with nobody
watching — this repo ships no scheduler, so wiring that up is the operator's
job. Because nobody is watching, the governing rule is fail closed: any
uncertainty means no write. A missed week costs the athlete nothing; a
corrupted or wiped calendar costs trust.

The retry loop lives here: plan, validate, and if there are violations
(including an empty plan, or a ``PlannerError`` from a malformed reply),
re-plan with them as feedback. ``MAX_ATTEMPTS`` attempts, then abort
without writing.

An empty plan (``{"sessions": []}``) parses cleanly and ``validate_plan``
returns no violations for it — it short-circuits before any rule runs. If
that were accepted as a valid week, ``coach.writer.plan_changes`` would
diff it against the calendar and emit a DELETE for every ledger-owned event
in the write window, wiping the athlete's whole planned week because a
model returned an empty list. So an empty plan is treated here as a
failed attempt, exactly like a validator violation or a ``PlannerError``:
it is retried with feedback, and if every attempt comes back empty the run
aborts without ever calling ``plan_changes``.

Two invariants hold whatever goes wrong:

* ``_finish`` always runs, and always reaches the notifier. The outer
  handler catches ``Exception``, not a list of known types — an unlisted
  exception used to escape before the audit log was written and before the
  notification was sent, so a run that crashed on unexpected planner output
  left literally no trace anywhere the athlete would look. Both of
  ``_finish``'s own two side effects are therefore best-effort and
  independent: writing the audit log touches the filesystem (a read-only
  volume, a full disk, an uncreatable ``logs/``) and is far more failure-prone
  than the notifier, so a raise from it is logged and swallowed rather than
  allowed to take the notification down with it. Left unguarded it did
  exactly that: from the tail call the exception escaped ``run_weekly``
  entirely, and from the in-``try`` call the catch-all re-entered ``_finish``
  and notified the athlete twice before failing anyway.
* ``report.changes`` always reflects what actually landed on the calendar,
  including when a write failed part-way through. It is populated
  incrementally by ``apply_changes``' ``on_applied`` hook rather than only
  from its return value.
"""
from __future__ import annotations

import logging
import subprocess
import traceback
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

from coach.config import MissingCredentials
from coach.coverage import CoverageReport, assess_coverage
from coach.coverage import describe as describe_coverage
from coach.datasource import TrainingDataSource
from coach.icu import IcuError
from coach.llm import LlmProvider
from coach.models import WeekPlan
from coach.planner import PlannerError, plan_week
from coach.policy import PolicyError, PolicySource
from coach.schedule import schedule_week
from coach.state import (HISTORY_DAYS, WELLNESS_DAYS, derive_state,
                         last_complete_week_end)
from coach.validate import Violation, validate_plan
from coach.writer import (BlastRadiusExceeded, Change, DuplicateSlot,
                          LedgerError, LedgerStore, apply_changes, plan_changes)

MAX_ATTEMPTS = 3

# Guardrail failures we recognise and can describe plainly. Anything else is
# a bug, reported with its type name and a traceback in the audit log — but
# still reported, never escaping past `_finish`.
_KNOWN_FAILURES = (IcuError, PolicyError, PlannerError, BlastRadiusExceeded,
                   DuplicateSlot, LedgerError, MissingCredentials)

log = logging.getLogger(__name__)

# An `on run argv` handler, so the title and body are passed as *arguments*
# rather than interpolated into the script source. AppleScript has no
# single-quoted string literal, so the previous `repr()`-based interpolation
# produced `display notification 'x' with title 'y'` — a syntax error (-2741)
# on every single run, which `check=False` plus a bare `except: pass` hid
# completely. Passing them as argv also means an apostrophe, a double quote
# or a newline in a session name can neither break the script nor inject
# AppleScript into it.
_NOTIFY_SCRIPT = (
    "on run argv",
    "display notification (item 2 of argv) with title (item 1 of argv)",
    "end run",
)


@dataclass
class RunReport:
    ok: bool
    attempts: int = 0
    changes: list[Change] = field(default_factory=list)
    violations: list[Violation] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str = ""
    dry_run: bool = False
    traceback: str = ""
    skipped_events: int = 0
    # Optional, and defaulted: `report_construction_failure` builds a bare
    # RunReport for failures that happen before any data source exists, so
    # nothing here may be required.
    coverage: CoverageReport | None = None


def notify_argv(title: str, body: str) -> list[str]:
    """The exact ``osascript`` command line ``notify`` runs.

    Split out so a test can invoke it directly and assert the process exits
    0 — the only kind of test that would have caught the notifier never
    having worked, since every other test injects a fake notifier.
    """
    argv = ["osascript"]
    for line in _NOTIFY_SCRIPT:
        argv += ["-e", line]
    return argv + [title, body]


def notify(title: str, body: str) -> None:
    """Best-effort macOS notification. Never fails the run, never fails silently.

    A notification is guardrail 7's only channel to the athlete, so a failure
    here must be visible somewhere: it is logged at WARNING, on stderr, rather
    than swallowed — whatever runs this job unattended should be capturing
    that stream. It still never propagates: a broken notifier must not turn a
    good week into a failed run. ``osascript`` is macOS-only, so on any other
    platform this logs a warning every run and the audit log in ``logs/`` is
    the athlete's only channel.
    """
    try:
        proc = subprocess.run(notify_argv(title, body), check=False,
                              capture_output=True, text=True, timeout=10)
    except Exception as exc:                       # osascript missing, timeout, ...
        log.warning("notification could not be sent: %s: %s",
                    type(exc).__name__, exc)
        return
    if proc.returncode != 0:
        log.warning("notification failed: osascript exited %d: %s",
                    proc.returncode, (proc.stderr or "").strip()[:400])


def _skipped(source: TrainingDataSource) -> int:
    """Unparseable events from the *most recent* ``get_events`` call.

    ``IcuDataSource.get_events`` assigns ``skipped_events`` rather than
    accumulating it, so a run that fetches two windows must read the count
    after each call. ``getattr`` because the count is an implementation
    detail of that adapter, not part of the ``TrainingDataSource`` port.
    """
    return int(getattr(source, "skipped_events", 0) or 0)


def run_weekly(*, policy_source: PolicySource, ledger_store: LedgerStore,
               source: TrainingDataSource, llm: LlmProvider, today: date,
               dry_run: bool = False, log_dir: Path | None = None,
               notifier: Callable[[str, str], None] = notify) -> RunReport:
    """Plan and write the coming week. Fails closed: any error means no writes.

    Every collaborator is injected. The engine resolves no paths and reads no
    environment: a server planning for many athletes constructs one of these
    per athlete, in one process, with no global state between them.

    ``log_dir``, when ``None``, skips writing the audit log entirely — but
    ``_finish`` still always runs, so the notifier is still called and
    ``report.changes`` still reflects whatever actually landed on the
    calendar, even without a file on disk to show for it.
    """
    report = RunReport(ok=False, dry_run=dry_run)
    plan: WeekPlan | None = None
    # Bound to report.changes up front so whatever lands on the calendar is
    # reported even if a later write raises — the audit log and the athlete's
    # notification must never claim "no changes written" over a partial write.
    applied: list[Change] = []
    report.changes = applied
    try:
        policy = policy_source.load()
        window = policy.principles.write_window_days

        activities = source.get_activities(today - timedelta(days=HISTORY_DAYS), today)
        zones = source.get_zones()
        existing = source.get_events(today, today + timedelta(days=window))
        skipped = _skipped(source)
        get_wellness = getattr(source, "get_wellness", None)
        wellness = (get_wellness(today - timedelta(days=WELLNESS_DAYS), today)
                    if callable(get_wellness) else ())
        state = derive_state(activities, zones, today, wellness=wellness)

        # How much of last week's planned training actually came back as
        # activities. Computed here, before the planning loop, so it is
        # reported on rejected runs too: a run that refuses to plan is
        # exactly when a distrusted ramp baseline matters most.
        #
        # The window is the last complete Mon-Sun week deliberately — that is
        # the same week `_weekly_durations` draws the ramp baseline from, so
        # the number reported is about the quantity actually at risk rather
        # than an approximation of it.
        week_end = last_complete_week_end(today)
        week_start = week_end - timedelta(days=6)
        ledger = ledger_store.load()
        past_events = source.get_events(week_start, week_end)
        # `get_events` *assigns* skipped_events rather than accumulating, so
        # each call has to be read before the next one runs. Reading it once
        # at the end would silently report only the second window's count.
        report.skipped_events = skipped + _skipped(source)
        report.coverage = assess_coverage(past_events, activities, ledger,
                                          week_start, week_end)

        feedback: list[Violation] = []
        for attempt in range(1, MAX_ATTEMPTS + 1):
            report.attempts = attempt
            try:
                plan = plan_week(policy, state, today, feedback=feedback, runner=llm)
            except PlannerError as exc:
                violations = [Violation("planner_error", str(exc))]
                report.violations = violations
                feedback = violations
                continue

            if not plan.sessions:
                # Fail closed before any validator rule runs: an empty plan
                # would otherwise sail through `validate_plan` (which
                # short-circuits on no sessions) and reach `plan_changes`,
                # which would delete every ledger-owned event in the window.
                violations = [Violation(
                    "empty_plan",
                    "the plan had zero sessions; an empty week is not "
                    "acceptable — plan at least one session or explicitly "
                    "keep sessions that are already appropriate")]
                report.violations = violations
                feedback = violations
                continue

            violations = validate_plan(plan, state, policy.principles,
                                       policy.availability, today)
            report.violations = violations
            if not violations:
                break
            feedback = violations
        else:
            report.error = "planner could not produce a compliant week"
            _finish(log_dir, today, report, plan, notifier)
            return report

        # Scheduling runs after validation and before reconciliation:
        # validation does not look at times, and schedule_week never changes
        # a date, so the guardrails stay authoritative over what gets
        # trained while this only decides when within the chosen day. It
        # never fails a run — any conflict comes back as a warning, not an
        # exception.
        plan, scheduling_warnings = schedule_week(plan, policy.availability.scheduling)
        report.warnings = scheduling_warnings

        changes = plan_changes(plan, existing, ledger, today, window)
        save = None if dry_run else (lambda: ledger_store.save(ledger))
        report.changes = apply_changes(source, changes, ledger,
                                       policy.principles.max_changes_per_run, dry_run,
                                       save=save, on_applied=applied.append)
        report.ok = True

    except _KNOWN_FAILURES as exc:
        report.error = str(exc)
        report.changes = applied
    except Exception as exc:
        # Catch-all, deliberately broad. Whatever this is — a bug here, an
        # unexpected shape from a dependency, an OSError writing the ledger —
        # the run must still produce the two artefacts the athlete relies on:
        # an audit log saying what happened, and a notification telling them
        # to look. Failing closed is only useful if the failure is visible.
        report.error = f"unexpected {type(exc).__name__}: {exc}"
        report.traceback = traceback.format_exc()
        report.changes = applied
        log.exception("weekly run failed with an unexpected exception")

    _finish(log_dir, today, report, plan, notifier)
    return report


def report_construction_failure(log_dir: Path | None, today: date, error: str,
                                notifier: Callable[[str, str], None] = notify) -> None:
    """Produce the same two artefacts as any other rejected run, for a
    failure that happens before ``run_weekly`` is even called.

    The CLI constructs every collaborator itself — ``Settings.from_env``,
    ``provider_from_env``, the adapters — before invoking ``run_weekly``, so
    none of that construction runs inside ``run_weekly``'s own try block.
    ``Settings.from_env`` raising ``MissingCredentials`` on a missing or
    stale ``.env``, or ``provider_from_env`` raising ``ValueError`` on an
    unknown ``COACH_LLM``, would otherwise crash straight past both
    invariants this module exists to guarantee: no audit log, no
    notification, nothing telling the athlete their week was not planned.

    Delegates to ``_finish`` rather than re-implementing the audit log's
    naming or formatting: a construction failure is reported as an ordinary
    REJECTED run with no attempts, no changes, and no violations.
    """
    _finish(log_dir, today, RunReport(ok=False, error=error), None, notifier)


def _finish(log_dir: Path | None, today: date, report: RunReport, plan: WeekPlan | None,
            notifier: Callable[[str, str], None]) -> None:
    """Produce the run's two artefacts. Neither can prevent the other.

    The notifier is already best-effort (``notify`` swallows and logs), and
    the audit log — which writes to a directory it may have to create, on a
    volume that may be full or read-only — is now held to the same standard.
    A failure to record what happened must not also suppress telling the
    athlete that something happened.
    """
    if log_dir is not None:
        try:
            _write_audit_log(log_dir, today, report, plan)
        except Exception:
            log.exception("could not write the audit log under %s; the run's "
                          "outcome is reported by notification only", log_dir)
    notifier("Training coach", _summary(report))


def _summary(report: RunReport) -> str:
    """One line for the notification. Says what landed, dry runs included."""
    prefix = "DRY RUN — " if report.dry_run else ""
    if report.ok:
        verb = "would apply" if report.dry_run else "applied"
        return (f"{prefix}{verb} {len(report.changes)} change(s) after "
                f"{report.attempts} attempt(s)")
    if report.changes:
        # A partial write: some sessions are already on the calendar and
        # already synced to the devices. Saying "no changes written" here
        # would actively misinform the athlete about their own week.
        return (f"{prefix}PARTIAL: {len(report.changes)} change(s) were written "
                f"before the run failed. {report.error or 'plan rejected'}")
    return f"{prefix}No changes written. {report.error or 'plan rejected'}"


def _status(report: RunReport) -> str:
    if report.ok:
        return "OK"
    return "PARTIAL" if report.changes else "REJECTED"


def _write_audit_log(log_dir: Path, today: date, report: RunReport,
                     plan: WeekPlan | None) -> None:
    path = log_dir / f"{today.isoformat()}-weekly.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"# Weekly run {today.isoformat()} — {_status(report)}", "",
             f"- attempts: {report.attempts}",
             f"- dry run: {report.dry_run}",
             f"- changes written: {len(report.changes)}"]
    if report.skipped_events:
        lines.append(f"- calendar events skipped as unparseable: "
                     f"{report.skipped_events}")
    if report.coverage is not None and report.coverage.rows:
        cov = report.coverage
        lines.append(f"- last week accounted for: {cov.seen_slots}/"
                     f"{cov.planned_count} planned session(s) seen as activities")
    if report.error:
        lines += ["", f"**Error:** {report.error}"]
    if report.traceback:
        lines += ["", "## Unexpected exception", "```",
                  report.traceback.rstrip(), "```"]
    if report.violations:
        lines += ["", "## Violations"] + [f"- [{v.rule}] {v.detail}" for v in report.violations]
    if report.warnings:
        lines += ["", "## Warnings"] + [f"- {w}" for w in report.warnings]
    if report.coverage is not None:
        lines += ["", "## Coverage"] + describe_coverage(report.coverage)
    if plan is not None:
        lines += ["", "## Planned week"]
        lines += [f"- {s.date} {s.start_time.strftime('%H:%M') if s.start_time else '--:--'} "
                  f"{s.sport.value} {s.name} "
                  f"({s.duration_s // 60}min, {s.intensity.value})" for s in plan.sessions]
    if report.changes:
        header = "## Changes" if report.ok else "## Changes written before the failure"
        lines += ["", header] + [f"- {c.describe()}" for c in report.changes]
    path.write_text("\n".join(lines) + "\n")
