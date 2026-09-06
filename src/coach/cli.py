from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date, timedelta
from pathlib import Path

from coach.agent import notify, report_construction_failure, run_weekly
from coach.config import Settings
from coach.icu import IcuDataSource
from coach.llm import provider_from_env
from coach.policy import YamlPolicySource, load_policy
from coach.state import HISTORY_DAYS, derive_state
from coach.writer import JsonLedgerStore


def resolve_root() -> Path:
    """The directory the CLI treats as project root.

    Honours COACH_ROOT when set, otherwise the current working directory.
    This lives in the CLI, not the engine: a "current directory" is a
    meaningful concept for a person running a command, and a meaningless one
    for a server planning for many athletes in a single process.
    """
    root = os.environ.get("COACH_ROOT")
    return Path(root) if root else Path.cwd()


def _fail(exc: Exception) -> int:
    """Report an interactive command's failure and give it an exit code.

    `state` and `ics` construct `Settings.from_env`, `load_policy` and
    `IcuDataSource` the same way the run/plan path does, and those raise for
    the same ordinary reasons: a stale or missing `.env`
    (`MissingCredentials`), a malformed `policy/` (`PolicyError`), an
    intervals.icu outage (`IcuError`). Left bare, each of those reached the
    terminal as a traceback — and `coach state` is the first command a new
    user runs, so it is the traceback they are most likely to hit.

    Unlike the run/plan path, these two need no audit log and no
    notification: there is a person watching, nothing is written to the
    athlete's calendar, and a rejected run is not being recorded. So they
    report the way `run` reports to *its* terminal — `FAILED: <message>` on
    stderr, exit 1 — and nothing more. `Exception` is caught rather than a
    list of known types for the same reason `run_weekly` does it: an
    unanticipated bug should still come out as a message, not a stack trace.
    """
    print(f"FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    # WARNING and above go to stderr. This command is expected to run once a
    # week unattended, typically on a Sunday evening; whatever schedules it
    # should capture that stream, because it is where a best-effort failure
    # (a notification that could not be delivered, say) ends up, and the only
    # place it is visible at all when nobody is watching.
    logging.basicConfig(level=logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="coach")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("state", help="print current training state")
    for name in ("plan", "run"):
        p = sub.add_parser(name, help="plan the coming week")
        p.add_argument("--dry-run", action="store_true",
                       help="compute changes without writing to the calendar")
    ics = sub.add_parser("ics", help="write the planned window as an iCalendar file")
    ics.add_argument("--out", default=None,
                     help="output path (default: <repo>/logs/training.ics)")
    args = parser.parse_args(argv)

    if args.command == "state":
        try:
            root = resolve_root()
            client = IcuDataSource(Settings.from_env(root))
            today = date.today()
            s = derive_state(
                client.get_activities(today - timedelta(days=HISTORY_DAYS), today),
                client.get_zones(), today)
            print(f"CTL {s.ctl}  ATL {s.atl}  form {s.form}")
            print(f"28d: {s.bike_hours_28d}h bike, {s.run_km_28d}km run, "
                  f"longest run {s.longest_run_km_28d}km")
            print(f"weekly hours (oldest first): "
                  f"{[round(x / 3600, 1) for x in s.weekly_duration_s]}")
        except Exception as exc:
            return _fail(exc)
        return 0

    if args.command == "ics":
        from datetime import datetime as _dt

        from coach.icsfeed import build_ics

        try:
            root = resolve_root()
            policy = load_policy(root)
            client = IcuDataSource(Settings.from_env(root))
            today = date.today()
            events = client.get_events(
                today, today + timedelta(days=policy.principles.write_window_days))
            text = build_ics(events, policy.availability.scheduling.timezone,
                             _dt.now())
            out = Path(args.out) if args.out else root / "logs" / "training.ics"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, newline="")
            print(f"wrote {len(events)} event(s) to {out}")
        except Exception as exc:
            return _fail(exc)
        return 0

    dry = args.dry_run or args.command == "plan"
    root = resolve_root()
    try:
        # Construction happens here, deliberately outside run_weekly's own
        # try block (moving Settings back into the engine would undo the
        # point of this refactor). But that means a missing/stale .env
        # (MissingCredentials) or an unknown COACH_LLM (ValueError) used to
        # crash straight onto stderr with no audit log and no
        # notification — exactly the failure mode `agent.py`'s invariants
        # exist to prevent. report_construction_failure reuses run_weekly's
        # own _finish so this failure produces the same shape of REJECTED
        # audit log and notification as any other rejected run.
        settings = Settings.from_env(root)
        source = IcuDataSource(settings)
        policy_source = YamlPolicySource(root)
        ledger_store = JsonLedgerStore(root / "logs" / "ledger.json")
        llm = provider_from_env()
    except Exception as exc:
        report_construction_failure(root / "logs", date.today(),
                                    f"{type(exc).__name__}: {exc}", notifier=notify)
        return 1
    report = run_weekly(policy_source=policy_source, ledger_store=ledger_store,
                        source=source, llm=llm, today=date.today(),
                        dry_run=dry, log_dir=root / "logs")
    for c in report.changes:
        print(c.describe())
    if not report.ok:
        print(f"FAILED: {report.error}", file=sys.stderr)
        for v in report.violations:
            print(f"  [{v.rule}] {v.detail}", file=sys.stderr)
        return 1
    print(f"{'Would apply' if dry else 'Applied'} {len(report.changes)} change(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
