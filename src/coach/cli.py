from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date, timedelta
from pathlib import Path

from coach.agent import notify, report_construction_failure, run_weekly
from coach.config import Settings
from coach.coverage import assess_coverage
from coach.coverage import describe as describe_coverage
from coach.icu import IcuDataSource
from coach.llm import provider_from_env
from coach.policy import YamlPolicySource, load_policy
from coach.state import (HISTORY_DAYS, WELLNESS_DAYS, derive_state,
                         last_complete_week_end)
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


def _pace(s_per_km: float | None) -> str:
    if not s_per_km:
        return "not set"
    return f"{int(s_per_km) // 60}:{int(s_per_km) % 60:02d}/km"


def _doctor(root: Path, today: date, days: int) -> int:
    """Report what the intervals.icu API actually shows this system.

    A read-only diagnostic for one question the rest of the system cannot ask
    on its own: *is the training I did visible here at all?* `coach` plans
    against activities read through the API, and an activity that reaches
    intervals.icu by a route the API does not expose — Strava is the known
    case — is invisible to it while looking perfectly present in the web UI.
    A week of indoor training that arrives that way silently shrinks the ramp
    baseline and every week planned after it. See `docs/indoor-training.md`.

    Nothing here is inferred. The last section prints the union of JSON keys
    the API actually returned rather than reading any particular field name:
    which field identifies an activity's origin is exactly what is not yet
    established, and guessing a name would produce a confident `None` instead
    of an answer. The diagnosis is the comparison between this output and the
    sessions you know you trained, and only you can make it.
    """
    client = IcuDataSource(Settings.from_env(root))
    week_end = last_complete_week_end(today)
    week_start = week_end - timedelta(days=6)
    listed_from = today - timedelta(days=days)

    zones = client.get_zones()
    print("Zones (intervals.icu sport settings)")
    print(f"  bike FTP            {f'{zones.ftp_w} W' if zones.ftp_w else 'not set'}")
    print(f"  run threshold pace  {_pace(zones.threshold_pace_s_per_km)}")
    if zones.threshold_pace_s_per_km is None:
        print("                      ^ while this is unset, intervals.icu strips "
              "pace targets from")
        print("                        the Garmin export and the step reaches the "
              "device bare.")
    print(f"  run LTHR            "
          f"{f'{zones.run_lthr} bpm' if zones.run_lthr else 'not set'}")
    print(f"  max HR              "
          f"{f'{zones.max_hr} bpm' if zones.max_hr else 'not set'}")

    # Activities are fetched from whichever is earlier, the listing window or
    # the coverage week, so a short --days can never make coverage report
    # sessions as missing merely because it did not ask for them.
    activities = client.get_activities(min(listed_from, week_start), today)
    ledger = JsonLedgerStore(root / "logs" / "ledger.json").load()
    report = assess_coverage(client.get_events(week_start, week_end),
                             activities, ledger, week_start, week_end)
    print("\nCoverage")
    for line in describe_coverage(report):
        print(f"  {line}")

    raw = client.get_activities_raw(listed_from, today)
    print(f"\nActivities the API returned since {listed_from}: {len(raw)}")
    for a in sorted(raw, key=lambda d: str(d.get("start_date_local") or "")):
        day = str(a.get("start_date_local") or "?")[:10]
        secs = a.get("moving_time") or 0
        print(f"  {day}  {str(a.get('type') or '?'):<14} "
              f"{secs // 60:>4} min  load {a.get('icu_training_load')}")

    keys = sorted({k for a in raw for k in a})
    if keys:
        print(f"\nFields present across those activities ({len(keys)}):")
        print(f"  {', '.join(keys)}")
    else:
        print("\nNo activities came back at all, so there are no fields to "
              "inspect. If you\ntrained in this window, none of it is reaching "
              "`coach` and every week it plans\nfrom here is built on nothing.")

    print("\nCompare the list above against what you actually trained. A session "
          "you rode\nthat is missing here is invisible to `coach` — see "
          "docs/indoor-training.md.")
    return 0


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
    doctor = sub.add_parser(
        "doctor", help="check what the intervals.icu API actually shows this system")
    doctor.add_argument("--days", type=int, default=14,
                        help="how far back to list activities (default: 14)")
    init_p = sub.add_parser(
        "init", help="interactive onboarding wizard to create policy/ and .env")
    init_p.add_argument("--force", action="store_true",
                        help="overwrite existing policy files")
    args = parser.parse_args(argv)

    if args.command == "init":
        from coach.init import run_init

        try:
            return run_init(resolve_root(), force=args.force)
        except Exception as exc:
            return _fail(exc)

    if args.command == "state":
        try:
            root = resolve_root()
            client = IcuDataSource(Settings.from_env(root))
            today = date.today()
            s = derive_state(
                client.get_activities(today - timedelta(days=HISTORY_DAYS), today),
                client.get_zones(), today,
                wellness=client.get_wellness(today - timedelta(days=WELLNESS_DAYS), today))
            print(f"CTL {s.ctl}  ATL {s.atl}  form {s.form}")
            print(f"28d: {s.bike_hours_28d}h bike, {s.run_km_28d}km run, "
                  f"longest run {s.longest_run_km_28d}km ({s.longest_run_s_28d // 60}min)")
            print(f"weekly hours (oldest first): "
                  f"{[round(x / 3600, 1) for x in s.weekly_duration_s]}")
            if s.wellness is not None:
                w = s.wellness
                bits = []
                if w.hrv_7d is not None:
                    base = (f" (60d {w.hrv_baseline}±{w.hrv_baseline_sd})"
                            if w.hrv_baseline is not None else "")
                    bits.append(f"HRV 7d {w.hrv_7d}{base}")
                if w.rhr_7d is not None:
                    base = f" (60d {w.rhr_baseline})" if w.rhr_baseline is not None else ""
                    bits.append(f"RHR 7d {w.rhr_7d}{base}")
                if w.sleep_h_7d is not None:
                    base = f" (60d {w.sleep_h_baseline}h)" if w.sleep_h_baseline is not None else ""
                    bits.append(f"sleep 7d {w.sleep_h_7d}h{base}")
                if bits:
                    print("wellness: " + "  ".join(bits))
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

    if args.command == "doctor":
        try:
            return _doctor(resolve_root(), date.today(), args.days)
        except Exception as exc:
            return _fail(exc)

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
