"""The LLM planner: ask for one week of coaching judgment, parse it strictly.

Division of labour with the rest of the pipeline:

* ``build_prompt`` is the *asking* half. It tells the model everything it
  needs to produce a plan that ``coach.validate`` will accept — the athlete,
  the goal, current fitness, the exact seven dates to fill, every hard limit
  the validator enforces (tagged with the validator's own rule names so retry
  feedback maps straight back), and the output contract.
* ``coach.validate`` is the *enforcing* half. Nothing in this module checks
  policy; a plan that breaches a limit is parsed faithfully so the validator
  can refuse it and its violations can be fed back here as ``feedback``.
* ``parse_plan`` is strict about *shape* (unknown enum values, missing
  ``sessions``, unparseable dates and numbers are ``PlannerError``) and
  lenient about *prose* (the JSON may be fenced or surrounded by text).

The subprocess runner is injected so tests never spawn ``claude``.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from typing import Callable, Sequence, TypeVar

from coach.models import (Block, Intensity, Session, Sport, Step, TrainingState,
                          WeekPlan, WellnessSummary, Zones)
from coach.policy import Athlete, Policy, Principles, Race, WEEKDAYS
from coach.validate import (Violation, long_run_jump_cap_s, ramp_allowance_s,
                            ramp_baseline_s, weekly_cap_s)

Runner = Callable[[str], str]
_E = TypeVar("_E", Intensity, Sport)
PLAN_DAYS = 7          # the validator's rest-day and plan-span rules assume this

_ALLOWED_SPORTS = (Sport.BIKE, Sport.RUN, Sport.STRENGTH)
_ALLOWED_INTENSITIES = tuple(i for i in Intensity if i is not Intensity.REST)


class PlannerError(RuntimeError):
    pass


OUTPUT_CONTRACT = """\
Reply with a single JSON object and nothing else, in exactly this shape:

{"sessions": [
  {"date": "YYYY-MM-DD",
   "sport": "BIKE" | "RUN" | "STRENGTH",
   "name": "short session name",
   "intensity": "RECOVERY" | "ENDURANCE" | "TEMPO" | "THRESHOLD" | "VO2MAX" | "LONG",
   "notes": "one line of coaching context for the athlete",
   "blocks": [
     {"label": "Warmup" | "Main" | "Cooldown",
      "repeat": 1,
      "steps": [{"duration_s": 900, "distance_m": null,
                 "target": "65-75%", "cadence": null}]}
   ]}
]}

Rules for blocks:
- Every session needs at least one block, and every block needs at least one
  step. A session with no blocks, or with blocks that carry no steps, has
  nothing for the device to execute and is rejected.

Rules for steps:
- "duration_s" is REQUIRED on every step, as a POSITIVE whole number of seconds
  — never 0, never negative. The duration is what makes a session auditable: a
  session's length is the sum of its steps (times "repeat"), and every limit
  above — weekly ramp, long-run cap, long-run share, daily time budget — is
  evaluated on that sum. A step without duration_s cannot be audited, and a
  zero or negative one makes the audited length disagree with what the device
  executes; either way the whole plan is rejected.
- "distance_m" is optional and supplementary. Add it alongside duration_s when a
  distance target is meaningful (often the case for running: a 16 km long run
  is "duration_s": 5400, "distance_m": 16000). Never set distance_m alone, and
  when it is set it must be positive. The device executes the duration; the
  distance is carried alongside it as context.
- "target" must be one of the exact syntaxes intervals.icu parses into a
  device target. Anything else is SILENTLY DISCARDED — intervals.icu reads
  the step's duration, drops the target with no error, and the workout
  reaches the athlete's watch as a bare duration with no HR or pace guidance
  at all. A deterministic validator (rule "unusable_target") refuses any
  step that does not match one of these forms, so use them exactly:
  - BIKE: a percentage of FTP ("65-75%"), absolute watts ("200-240w"), or a
    power zone ("Z2", "Z3-Z4").
  - RUN: prefer absolute pace when the athlete's threshold pace is known —
    e.g. "4:58/km Pace" (mm:ss/km or mm:ss/mi, or a range like
    "4:45-5:00/km Pace") — since a literal pace on the watch is what the
    athlete rehearses race pace against. A percentage of threshold pace also
    works ("75-85% Pace"), as does a pace zone ("Z2 Pace"). When threshold
    pace is not set, use heart rate instead: a percentage of LTHR
    ("80-88% LTHR"), a percentage of max HR ("70-80% HR"), or an HR zone
    ("Z2 HR").
  - STRENGTH: descriptive prescription (e.g. "3x6RM" or "RPE 8"); device
    power/HR/pace target rules do not apply to STRENGTH sessions.
  - NEVER an absolute bpm range such as "142-152bpm" — intervals.icu does
    not recognise it, for BIKE or RUN.
  The Zones section above says which anchors (FTP, threshold pace, LTHR, max
  HR) are actually set for this athlete, so pick the form that matches.
- Every step within a SINGLE SESSION must use the same target family — power
  (FTP percentage, watts or a power zone), HR (LTHR/max-HR percentage or an HR
  zone) or pace (absolute pace or a pace percentage/zone) — never mix families
  within one session. This is a hard external limitation, not a style choice:
  intervals.icu forwards a workout to Garmin as a script rather than a FIT
  file, and it cannot send that script with more than one target family, so a
  mixed session reaches the watch with every target silently dropped (rule
  "mixed_target_family"). Prefer pace targets for RUN sessions and power
  targets for BIKE sessions — these are what the athlete's watch and head unit
  support best.
- "cadence" is rpm or null.
- Use "repeat" for interval sets rather than listing the same steps many times.
  "repeat" must be at least 1 (use 1, not 0, for a block done once).
Rules for sessions:
- "date" must be one of the seven dates listed under "Week to plan".
- "intensity" is the label the hard-day rule counts: TEMPO, THRESHOLD, VO2MAX and
  LONG are hard; RECOVERY and ENDURANCE are not. Label the long run LONG.
- Do not emit REST sessions and do not invent other sports — a rest day is
  simply a date with no session. "REST" and "OTHER" are rejected.
- "name" is short (it is the calendar title); "notes" is one line (it is shown
  on the device).
"""


def build_prompt(policy: Policy, state: TrainingState, today: date,
                 feedback: Sequence[Violation] = ()) -> str:
    """Assemble the planning prompt for ``today``.

    ``feedback`` carries the validator's violations from a rejected attempt;
    when non-empty the prompt ends with a section demanding each be fixed.
    """
    race = policy.goals.next_race(today)
    p = policy.principles
    athlete = policy.athlete
    lines = [
        "You are an experienced endurance coach planning ONE week of training for "
        "an athlete you coach remotely. Your plan is written straight to the "
        "athlete's calendar and synced to their bike computer and watch as "
        "structured workouts, with no human review in between. A deterministic "
        "validator checks it against the hard limits below and rejects the whole "
        "plan if any is breached, so plan within them rather than at their edge.",
        "",
        "## Athlete",
        f"Primary sport: {athlete.sport_priority_primary.value}. "
        f"Secondary: {athlete.sport_priority_secondary.value}.",
        f"Power meter: {'yes' if athlete.equipment_power_meter else 'no'}. "
        f"Indoor bike acceptable: {'yes' if athlete.bike_indoor_ok else 'no'}."
        + (" Trainer ERG-only (no shifting): yes."
           if athlete.equipment_trainer_erg_only else ""),
        f"Preferred long run day: {athlete.long_run_day}. "
        f"Preferred quality run days: {', '.join(athlete.quality_run_days)}.",
        "",
        "## Goal",
    ]
    if race:
        days = (race.date - today).days
        weeks, rem = divmod(days, 7)
        lines.append(f"{race.name} ({race.sport.value}) on {race.date.isoformat()} — "
                     f"{days} days away ({_plural(weeks, 'week')}, "
                     f"{_plural(rem, 'day')}), "
                     f"priority {race.priority}.")
        if race.notes:
            lines.append(race.notes.strip())
    else:
        lines.append("No goal race scheduled. Maintain general fitness.")

    lines += ["", "## Zones (read live from intervals.icu)"] + _zone_lines(state.zones)
    lines += _run_target_preference_lines(athlete, state.zones)

    weeks_min = [s // 60 for s in state.weekly_duration_s]
    lines += [
        "",
        "## Current state",
        f"Today is {today.isoformat()} ({WEEKDAYS[today.weekday()].capitalize()}).",
        f"Fitness (CTL) {_num(state.ctl)}, fatigue (ATL) {_num(state.atl)}, "
        f"form (TSB) {_num(state.form)}.",
        f"Training time in the last {len(weeks_min)} complete weeks, oldest first: "
        f"{', '.join(f'{m} min' for m in weeks_min) or 'none recorded'}.",
        f"Last 28 days: {state.bike_hours_28d:.1f} h cycling, "
        f"{state.run_km_28d:.1f} km running.",
        f"Longest run in the last 28 days: {state.longest_run_km_28d:.1f} km"
        + (f" ({state.longest_run_s_28d // 60} min)."
           if state.longest_run_s_28d > 0 else "."),
        *_wellness_lines(state.wellness),
        "",
        "## Week to plan",
        f"Plan exactly these {PLAN_DAYS} dates, {_iso(today + timedelta(days=1))} "
        f"to {_iso(today + timedelta(days=PLAN_DAYS))}. Every session date must be "
        f"one of them. Each line gives the day's total time budget across all "
        f"sports and any constraint on it:",
    ]
    for d in (today + timedelta(days=i) for i in range(1, PLAN_DAYS + 1)):
        lines.append(_day_line(d, policy))

    lines += [
        "",
        "## Hard limits — the validator rejects the whole plan if any is breached",
        "Each limit is tagged with the validator's rule name; if your plan is "
        "rejected you will see these names in the feedback.",
        *_volume_lines(state, p),
        f"- [rest_days] At least {p.min_rest_days_per_week} of the {PLAN_DAYS} days "
        f"must have no session at all.",
        f"- [consecutive_hard] At most {p.max_consecutive_hard_days} consecutive hard "
        f"days (max_consecutive_hard_days = {p.max_consecutive_hard_days}). A day is "
        f"hard if any session on it is TEMPO, THRESHOLD, VO2MAX or LONG.",
        f"- [long_run_duration] The longest RUN of the week is at most "
        f"{p.long_run.max_duration_min} minutes.",
        *_long_run_jump_lines(state, p),
        f"- [long_run_share] When the week has two or more runs, the longest run is at "
        f"most {p.long_run.max_share_of_weekly_run_time:.0%} of total running time — "
        f"so a long run needs enough other running around it.",
        "- [availability] Every session falls on an available date, and the sum of all "
        "sessions on a date fits that date's time budget listed above.",
        "- [duplicate_slot] At most one session per sport per day. A bike and a run on "
        "the same day is fine; two runs on one day is not.",
        f"- [past_date] [write_window] [plan_span] Dates strictly after "
        f"{_iso(today)}, within {p.write_window_days} days of it, spanning at most "
        f"{PLAN_DAYS} calendar days — satisfied automatically by using only the "
        f"{PLAN_DAYS} dates listed above.",
        "- [empty_session] Every session has at least one block with at least "
        "one step — a session with no blocks, or blocks with no steps, has "
        "nothing for the device to execute.",
        "- [undetermined_duration] Every step sets duration_s (see the output rules).",
        "- [non_positive_amount] Every duration_s is positive, every distance_m (when "
        "set) is positive, and every block repeat is at least 1. Zero and negative "
        "values are rejected: they make a session's audited length disagree with what "
        "the device would actually execute.",
        "",
        "## Coaching guidance (judgment, not validated)",
        *_race_guidance(race, athlete),
        f"- Put the long run on the preferred day ({athlete.long_run_day}) and quality "
        f"runs on the preferred days ({', '.join(athlete.quality_run_days)}) when the "
        f"budget allows.",
        "- Treat CTL/ATL/TSB as load bookkeeping, not a standalone recovery trigger. "
        "Weigh 7-day wellness trends (HRV, resting HR, sleep) and subjective readiness "
        "above single-day outliers or TSB, and watch for 'false fitness' (lower HR "
        "paired with higher RPE during overreaching).",
        "- Under time pressure or short sleep, preserve minimal-dose intensity rather "
        "than dropping to zero; downgrade intensity if needed rather than skipping "
        "outright.",
        "- For rides of 150 min or longer, include an explicit carbohydrate fuelling "
        "reminder in the session notes line.",
        *(["- Because the indoor trainer is ERG-only (no shifting), prefer 30/15 short "
           "intervals as the primary indoor VO2max format (noting manual +/-2-5% "
           "ERG-bias adjustment) and avoid free all-out indoor time trials."]
          if athlete.equipment_trainer_erg_only else []),
        "- Every hard session has a Warmup, a Main block and a Cooldown. Easy sessions "
        "can be a single Main block.",
        "",
        "## Output",
        OUTPUT_CONTRACT,
    ]

    if feedback:
        lines += ["", "## Your previous attempt was rejected",
                  "The validator refused it for the reasons below. Fix every one of "
                  "them and reply with a complete corrected plan (the same JSON shape, "
                  "not a diff):"]
        lines += [f"- [{v.rule}] {v.detail}" for v in feedback]

    return "\n".join(lines)


def _race_guidance(race: Race | None, athlete: Athlete) -> list[str]:
    """Judgment hints that follow from the goal, phrased from the policy, not hardcoded."""
    if race is None:
        return ["- With no race scheduled, keep the week balanced across both sports."]
    out = [f"- Everything this week serves {race.name}; read the goal notes above as "
           f"the athlete's own framing of what matters."]
    if race.sport is not athlete.sport_priority_primary:
        out.append(
            f"- The race is a {race.sport.value} event while the athlete's primary "
            f"sport is {athlete.sport_priority_primary.value}. Build the "
            f"{race.sport.value} block progressively from the recent history above; "
            f"do not jump {race.sport.value} volume or the longest session, and let "
            f"{athlete.sport_priority_primary.value} carry easy aerobic support.")
    return out


def _plural(n: int, unit: str) -> str:
    return f"{n} {unit}{'' if n == 1 else 's'}"


def _iso(d: date) -> str:
    return d.isoformat()


def _num(x: float | None) -> str:
    return "unknown" if x is None else f"{x:.0f}"


def _pace(s_per_km: float) -> str:
    minutes, seconds = divmod(int(round(s_per_km)), 60)
    return f"{minutes}:{seconds:02d}/km"


def _zone_lines(z: Zones) -> list[str]:
    """Describe each anchor, saying which target formats it supports.

    Never prints a bare ``None``: a missing anchor is named as *not set* and
    the model is told which target format to use instead, because the
    target string is passed to the device verbatim.
    """
    out = [
        f"- FTP: {f'{z.ftp_w} W' if z.ftp_w is not None else 'not set'} — "
        + ("bike targets as % of FTP, absolute watts, or a power zone."
           if z.ftp_w is not None
           else "no power anchor; bike targets as a heart-rate percentage "
                "or zone (e.g. \"70-80% HR\" or \"Z2 HR\")."),
        f"- Max HR: {f'{z.max_hr} bpm' if z.max_hr is not None else 'not set'}.",
        f"- Run LTHR (lactate threshold HR): "
        f"{f'{z.run_lthr} bpm' if z.run_lthr is not None else 'not set'}.",
    ]
    if z.threshold_pace_s_per_km is not None:
        pace = _pace(z.threshold_pace_s_per_km)
        out.append(f"- Run threshold pace: {pace} — prefer absolute pace targets for "
                   f"runs (e.g. \"{pace} Pace\", or a range around it); a percentage "
                   f"of this threshold pace (\"75-85% Pace\") also works when a range "
                   f"of effort is more useful than one number.")
    else:
        anchor = (f"run LTHR {z.run_lthr} bpm" if z.run_lthr is not None
                  else f"max HR {z.max_hr} bpm" if z.max_hr is not None
                  else "conservative general zones, keeping every run easy")
        out.append("- Run threshold pace: not set in intervals.icu — do NOT use "
                   "pace targets for runs; express every run target as a "
                   "percentage of LTHR or an HR zone instead (e.g. \"80-88% LTHR\" "
                   f"or \"Z2 HR\"), anchored on {anchor}. Never a bare bpm range.")
    return out


def _run_target_preference_lines(athlete: Athlete, zones: Zones) -> list[str]:
    """State the athlete's explicit run-target preference (pace vs heart rate).

    The athlete was explicitly asked and chose pace targets on every run, to
    rehearse race pace on every session, accepting that Garmin's pace alerts
    fire off average pace and are hypersensitive early in a step (so easy
    runs may alert more than they would under HR). That preference must not
    be honoured when it would ask the validator to reject the plan: the
    ``pace_target_without_threshold`` rule refuses any pace target when no
    run threshold pace is configured in intervals.icu, so pace is only
    instructed when a threshold pace is actually set. Otherwise — the
    athlete prefers HR, or no threshold pace exists — heart rate remains the
    instruction, matching the automatic fallback the rest of the prompt
    already describes.
    """
    if athlete.run_target_type == "pace" and zones.threshold_pace_s_per_km is not None:
        return ["- Athlete preference: this athlete has explicitly chosen pace "
                "targets over heart rate for running. Every RUN step must use a "
                "pace target (absolute pace, a percentage of threshold pace, or "
                "a pace zone) — never heart rate."]
    return ["- Athlete preference: every RUN step must use a heart-rate target "
            "(a percentage of LTHR or max HR, or an HR zone) — never pace."]


def _day_line(d: date, policy: Policy) -> str:
    name = WEEKDAYS[d.weekday()]
    slot = policy.availability.for_weekday(d.weekday())
    line = f"- {_iso(d)} ({name.capitalize()}): "
    if not slot.available:
        return line + "unavailable — plan nothing."
    line += f"up to {slot.max_minutes} min"
    if not slot.indoor_ok:
        line += ", outdoor only"
    tags = []
    if name == policy.athlete.long_run_day:
        tags.append("preferred long run day")
    if name in policy.athlete.quality_run_days:
        tags.append("preferred quality run day")
    return line + (f" — {'; '.join(tags)}" if tags else "") + "."


def _volume_lines(state: TrainingState, p: Principles) -> list[str]:
    """The weekly-volume limits that are switched on in the policy."""
    lines = []
    if p.max_weekly_ramp_pct is not None:
        lines.append(_ramp_line(state, p))
    cap = weekly_cap_s(p)
    if cap is not None:
        scope = ("" if p.count_strength_in_weekly_cap
                 else " (excluding STRENGTH sessions)")
        lines.append(f"- [weekly_cap] Total planned time across all sessions{scope} "
                     f"must not exceed {int(cap // 60)} min ({p.max_weekly_hours:g} h).")
    return lines


def _long_run_jump_lines(state: TrainingState, p: Principles) -> list[str]:
    jump_cap = long_run_jump_cap_s(state, p)
    if jump_cap is None:
        return []
    return [
        f"- [long_run_jump] The longest RUN must not exceed {int(jump_cap // 60)} min "
        f"({p.long_run.max_single_jump_pct:g}% above the 28-day longest run of "
        f"{state.longest_run_s_28d // 60} min)."
    ]


def _wellness_lines(w: WellnessSummary | None) -> list[str]:
    if w is None:
        return []
    parts = []
    if w.hrv_7d is not None:
        base = (f" vs 60d {w.hrv_baseline:.1f}±{w.hrv_baseline_sd:.1f}"
                if w.hrv_baseline is not None and w.hrv_baseline_sd is not None
                else f" vs 60d {w.hrv_baseline:.1f}" if w.hrv_baseline is not None else "")
        parts.append(f"HRV 7d {w.hrv_7d:.1f}{base}")
    if w.rhr_7d is not None:
        base = f" vs 60d {w.rhr_baseline:.1f}" if w.rhr_baseline is not None else ""
        parts.append(f"RHR 7d {w.rhr_7d:.1f}{base}")
    if w.sleep_h_7d is not None:
        base = f" vs 60d {w.sleep_h_baseline:.2f}h" if w.sleep_h_baseline is not None else ""
        parts.append(f"sleep 7d {w.sleep_h_7d:.2f}h{base}")
    if w.readiness_7d is not None:
        parts.append(f"readiness 7d {w.readiness_7d:.1f}")
    if w.fatigue_7d is not None:
        parts.append(f"fatigue 7d {w.fatigue_7d:.1f}")
    if not parts:
        return []
    return [f"Wellness (7-day trend, n={w.days_7d}d): {'; '.join(parts)}."]


def _ramp_line(state: TrainingState, p: Principles) -> str:
    """State the ramp ceiling the validator will enforce, not the sum.

    Computed from ``coach.validate``'s own helpers rather than a second copy
    of the arithmetic, so the number promised to the model is by construction
    the number ``_ramp`` checks against.
    """
    allowed = ramp_allowance_s(state, p)
    if allowed is None:
        return ("- [weekly_ramp] No training history, so the ramp rule cannot apply "
                "this week — be conservative anyway.")
    baseline = ramp_baseline_s(state)
    return (f"- [weekly_ramp] Total planned time across all sessions must not exceed "
            f"{int(allowed // 60)} min: the most recent complete week was "
            f"{baseline // 60} min and the ramp limit is "
            f"{p.max_weekly_ramp_pct:g}% above it.")


_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _extract_json(raw: str) -> dict:
    """Find the plan object in ``raw``, tolerating fences and surrounding prose."""
    fenced = _FENCE.search(raw)
    candidates = [fenced.group(1)] if fenced else []
    candidates.append(raw)
    decoder = json.JSONDecoder()
    saw_brace = False
    for text in candidates:
        for m in re.finditer(r"\{", text):
            saw_brace = True
            try:
                obj, _ = decoder.raw_decode(text, m.start())
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                return obj
    if not saw_brace:
        raise PlannerError(f"planner reply contained no JSON object: {raw[:200]!r}")
    raise PlannerError(f"planner reply was not valid JSON: {raw[:200]!r}")


def _expect_dict(value: object, what: str, where: str) -> dict:
    """Require a JSON object, as a ``PlannerError`` rather than an ``AttributeError``.

    An LLM that replies ``{"sessions": ["rest day"]}`` or ``"blocks": "none"``
    used to reach ``.get`` on a ``str`` or an ``int``: the resulting
    ``AttributeError`` is not a ``PlannerError``, so it escaped the retry loop
    *and* the agent's exception handler, and the run ended with no audit log
    and no notification. Raising here makes the whole class of malformed
    structures retryable like any other parse failure.
    """
    if not isinstance(value, dict):
        raise PlannerError(f"invalid {where}: {what} must be a JSON object, got "
                           f"{type(value).__name__} {value!r}")
    return value


def _expect_list(value: object, what: str, where: str) -> list:
    """Require a JSON array (missing is an empty list), as a ``PlannerError``."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise PlannerError(f"invalid {where}: {what} must be a JSON array, got "
                           f"{type(value).__name__} {value!r}")
    return value


def _opt_int(d: dict, key: str, where: str) -> int | None:
    v = d.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v:
        raise PlannerError(f"{where}: {key} must be a whole number, got {v!r}")
    return int(v)


def _parse_step(raw: object, where: str) -> Step:
    d = _expect_dict(raw, "each entry of steps", where)
    return Step(duration_s=_opt_int(d, "duration_s", where),
                distance_m=_opt_int(d, "distance_m", where),
                target=str(d.get("target", "")),
                cadence=_opt_int(d, "cadence", where))


def _parse_block(raw: object, where: str) -> Block:
    d = _expect_dict(raw, "each entry of blocks", where)
    repeat = _opt_int(d, "repeat", where)
    steps = _expect_list(d.get("steps"), "steps", where)
    return Block(label=str(d.get("label", "Main")),
                 repeat=1 if repeat is None else repeat,
                 steps=tuple(_parse_step(s, where) for s in steps))


def _enum(d: dict, key: str, kind: type[_E], where: str) -> _E:
    try:
        return kind(d[key])
    except (KeyError, ValueError) as exc:
        raise PlannerError(f"invalid {where}: {key} must be one of "
                           f"{[k.value for k in kind]}, got {d.get(key)!r}") from exc


def _parse_session(raw: object) -> Session:
    s = _expect_dict(raw, "each entry of sessions", "the plan's sessions list")
    where = f"session {s.get('name', '?')!r} on {s.get('date', '?')}"
    intensity = _enum(s, "intensity", Intensity, where)
    sport = _enum(s, "sport", Sport, where)
    try:
        when = date.fromisoformat(str(s["date"]))
    except (KeyError, ValueError) as exc:
        raise PlannerError(f"invalid {where}: date must be YYYY-MM-DD, "
                           f"got {s.get('date')!r}") from exc
    if intensity not in _ALLOWED_INTENSITIES:
        raise PlannerError(f"invalid {where}: intensity {intensity.value} is not "
                           f"allowed; rest days are expressed by omitting the date")
    if sport not in _ALLOWED_SPORTS:
        raise PlannerError(f"invalid {where}: sport {sport.value} is not allowed; "
                           f"use BIKE or RUN")
    return Session(
        date=when, sport=sport, name=str(s.get("name", "")), intensity=intensity,
        blocks=tuple(_parse_block(b, where)
                     for b in _expect_list(s.get("blocks"), "blocks", where)),
        notes=str(s.get("notes", "")),
    )


def parse_plan(raw: str) -> WeekPlan:
    """Parse the planner's reply into a ``WeekPlan``.

    Strict about shape, silent about policy: a plan that breaks a limit is
    returned as-is for ``coach.validate`` to refuse.
    """
    payload = _extract_json(raw)
    sessions = payload.get("sessions")
    if not isinstance(sessions, list):
        raise PlannerError(f"planner reply has no 'sessions' list: "
                           f"{sorted(payload)!r}")
    return WeekPlan(sessions=tuple(_parse_session(s) for s in sessions))


def plan_week(policy: Policy, state: TrainingState, today: date,
              feedback: Sequence[Violation] = (), *, runner: Runner) -> WeekPlan:
    """Build the prompt, run it, parse the reply. Every failure is a ``PlannerError``."""
    prompt = build_prompt(policy, state, today, feedback)
    try:
        raw = runner(prompt)
    except PlannerError:
        raise
    except Exception as exc:
        raise PlannerError(f"planner runner failed: {exc}") from exc
    return parse_plan(raw)
