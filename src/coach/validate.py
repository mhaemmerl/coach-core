"""Deterministic guardrails between the LLM planner and the athlete's calendar.

Design principle: guardrails are validation code that rejects output, not
instructions in a prompt. ``validate_plan`` never raises on a policy breach —
it returns every violation it finds so a caller (``coach.agent``'s retry
loop) can feed them back to the planner and force a retry.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from coach.models import Session, Sport, TrainingState, WeekPlan
from coach.policy import Availability, Principles


@dataclass(frozen=True)
class Violation:
    rule: str
    detail: str


def validate_plan(plan: WeekPlan, state: TrainingState, principles: Principles,
                  availability: Availability, today: date) -> list[Violation]:
    """Return every way ``plan`` breaches policy. Empty list means acceptable.

    Never raises on a policy breach — callers decide what to do with violations.
    """
    v: list[Violation] = []
    if not plan.sessions:
        return v
    v += _dates(plan, principles, today)
    v += _duplicate_slot(plan)
    v += _empty_session(plan)
    v += _undetermined_duration(plan)
    v += _non_positive_amount(plan)
    v += _unusable_target(plan)
    v += _mixed_target_family(plan)
    v += _pace_target_without_threshold(plan, state)
    v += _plan_span(plan)
    v += _ramp(plan, state, principles)
    v += _weekly_cap(plan, principles)
    v += _rest_days(plan, principles)
    v += _consecutive_hard(plan, principles)
    v += _long_run(plan, state, principles)
    v += _availability(plan, availability)
    return v


def _dates(plan: WeekPlan, principles: Principles, today: date) -> list[Violation]:
    out = []
    horizon = today + timedelta(days=principles.write_window_days)
    for s in plan.sessions:
        if s.date <= today:
            out.append(Violation("past_date",
                                 f"{s.name} on {s.date} is not after today ({today})"))
        elif s.date > horizon:
            out.append(Violation("write_window",
                                 f"{s.name} on {s.date} is beyond the write window ending {horizon}"))
    return out


def _duplicate_slot(plan: WeekPlan) -> list[Violation]:
    """Refuse a plan with more than one session for the same (date, sport).

    ``coach.writer.plan_changes`` keys its diff by ``(date, sport)``; a
    second session for the same slot would collide there and either be
    silently dropped or (after the writer's own defensive fix) raise. Either
    way this is a planner mistake, not something the writer should have to
    resolve — catch it here so ``detail`` can guide the planner to a retry
    (see ``coach.agent``'s retry loop) instead of aborting the whole week.
    """
    counts: dict[tuple[date, Sport], int] = {}
    for s in plan.sessions:
        key = (s.date, s.sport)
        counts[key] = counts.get(key, 0) + 1
    out = []
    for (day, sport), count in sorted(counts.items(), key=lambda kv: kv[0][0]):
        if count > 1:
            out.append(Violation(
                "duplicate_slot",
                f"{count} sessions planned for {sport.value} on {day}; only one "
                f"session per sport per day is supported"))
    return out


def _empty_session(plan: WeekPlan) -> list[Violation]:
    """Refuse a session with no blocks at all, or whose blocks carry no steps
    — equivalently, a session whose computed ``duration_s`` is zero because
    there is nothing to sum in the first place.

    ``Block("Main", 1, ())`` leaves ``_undetermined_duration`` and
    ``_non_positive_amount`` nothing to act on: there is no step with a
    missing ``duration_s``, and no amount (duration, distance, repeat) to
    reject as non-positive. ``Session.duration_s`` silently sums to 0, every
    duration-based rule below evaluates against that zero and passes
    vacuously, and the writer would create a genuine zero-length event on
    the athlete's calendar and device.

    Checked structurally (no blocks, or no block has any steps) rather than
    via ``duration_s == 0`` directly: every *other* way the total could land
    on zero — a step with no ``duration_s``, an explicit zero or negative
    duration, a zero or negative ``repeat`` — is already refused by
    ``_undetermined_duration`` or ``_non_positive_amount``. A step must exist
    for either of those to have anything to inspect, so this rule (which
    requires the *absence* of any step) never fires alongside them for the
    same session — no confusing double message, ever.
    """
    out = []
    for s in plan.sessions:
        if not any(b.steps for b in s.blocks):
            out.append(Violation(
                "empty_session",
                f"{s.name} on {s.date} has no steps in any block (duration_s "
                f"computes to 0); every session must have at least one block "
                f"with at least one step, or the writer would create a "
                f"zero-length calendar event"))
    return out


def _undetermined_duration(plan: WeekPlan) -> list[Violation]:
    """Refuse any session with a step that has no ``duration_s``.

    A step may legitimately carry ``distance_m`` alongside ``duration_s`` (the
    compiler renders a distance target to the device), but every step must
    still set ``duration_s`` — otherwise ``Session.duration_s`` silently
    computes as 0 and every duration-based rule below (``_ramp``, ``_long_run``,
    ``_availability``) evaluates against zero and passes vacuously.
    """
    out = []
    for s in plan.sessions:
        if any(step.duration_s is None for b in s.blocks for step in b.steps):
            out.append(Violation(
                "undetermined_duration",
                f"{s.name} on {s.date} has a step with no duration_s set; every "
                f"step must set duration_s (distance_m may additionally be set) "
                f"so duration-based limits like the weekly ramp, long-run cap and "
                f"daily availability can be evaluated"))
    return out


def _non_positive_amount(plan: WeekPlan) -> list[Violation]:
    """Refuse zero or negative durations, distances and block repeats.

    Sibling of ``_undetermined_duration``: that rule catches a step with *no*
    duration, this one catches a duration (or repeat, or distance) that is
    present but not a real quantity. Both are the same bypass in different
    clothing — a number the validator sums to something harmless while the
    device receives something else entirely:

    * ``repeat=0`` zeroes ``Block.duration_s``, so the block is validated as
      0 minutes; but ``coach.compiler`` only emits the ``Nx`` marker when
      ``repeat > 1``, so the device executes the block **once at full
      length**.
    * a negative ``duration_s`` *subtracts* from the weekly total, so
      7200 s + (-7000 s) validates as 200 s and compiles to a nonsense step.
    * a zero or negative ``distance_m`` is not an executable target.

    Enforced here rather than in the parser on the project's own principle:
    guardrails are validation code that rejects output, so a breach comes
    back as a violation the planner can be asked to fix.
    """
    out = []
    for s in plan.sessions:
        for b in s.blocks:
            if b.repeat < 1:
                out.append(Violation(
                    "non_positive_amount",
                    f"{s.name} on {s.date} has a block ({b.label}) with "
                    f"repeat={b.repeat}; repeat must be at least 1"))
            for step in b.steps:
                if step.duration_s is not None and step.duration_s <= 0:
                    out.append(Violation(
                        "non_positive_amount",
                        f"{s.name} on {s.date} has a step with "
                        f"duration_s={step.duration_s}; every duration must be "
                        f"a positive whole number of seconds"))
                if step.distance_m is not None and step.distance_m <= 0:
                    out.append(Violation(
                        "non_positive_amount",
                        f"{s.name} on {s.date} has a step with "
                        f"distance_m={step.distance_m}; when distance_m is set "
                        f"it must be positive"))
    return out


_NUM = r"\d+(?:\.\d+)?"
_TIME = r"\d{1,2}:\d{2}"
_PCT = rf"(?:{_NUM}-{_NUM}|{_NUM})%"
_WATTS = rf"(?:{_NUM}-{_NUM}|{_NUM})[Ww]"
_ZONE = r"Z\d+(?:-Z\d+)?"
_PACE_ABS = rf"(?:{_TIME}/(?:km|mi)|{_TIME}-{_TIME}/km)"
_PCT_SUFFIX = r"(?:HR|LTHR|Pace)"        # % FTP / % threshold pace, plus HR/LTHR/Pace anchors
_ZONE_SUFFIX = r"(?:HR|Pace)"            # "Z2 LTHR" is not a verified form

_TARGET_RE = re.compile(
    rf"^(?:"
    rf"{_PCT}(?:\s+{_PCT_SUFFIX})?"      # "65-75%", "75-85% Pace", "70-80% HR", "80-88% LTHR"
    rf"|{_WATTS}"                        # "200-240w"
    rf"|{_ZONE}(?:\s+{_ZONE_SUFFIX})?"   # "Z2", "Z3-Z4", "Z2 HR", "Z2 Pace"
    rf"|{_PACE_ABS}(?:\s+Pace)?"         # "4:58/km", "4:58/km Pace", "4:45-5:00/km Pace"
    rf")$",
    re.IGNORECASE,
)


def target_family(target: str) -> str | None:
    """Classify a step's ``target`` string as ``"power"``, ``"hr"`` or ``"pace"``.

    Returns ``None`` when ``target`` does not match ``_TARGET_RE`` at all —
    i.e. it is already unusable and ``_unusable_target`` refuses it on its
    own terms, so callers that only care about family need not special-case
    invalid input themselves.

    Shared by ``_unusable_target`` (which only needs to know *whether* a
    target is one of the verified forms) and ``_mixed_target_family`` (which
    needs to know *which* form) so the two rules cannot drift onto separate
    ideas of what a target string means — both are built on the one grammar
    in ``_TARGET_RE``.

    A suffix of " Pace" (on a percentage or a zone) or a bare absolute pace
    like ``"4:58/km"`` is the pace family; a suffix of " HR" or " LTHR" is
    the hr family; a bare percentage, bare watts or bare zone (no suffix) is
    the power family — the only form runnable on a bike, so bike targets
    always come back as power.
    """
    t = target.strip()
    if not _TARGET_RE.fullmatch(t):
        return None
    lower = t.lower()
    if lower.endswith(" pace") or re.fullmatch(_PACE_ABS, t, re.IGNORECASE):
        return "pace"
    if lower.endswith(" hr") or lower.endswith(" lthr"):
        return "hr"
    return "power"


def _unusable_target(plan: WeekPlan) -> list[Violation]:
    """Refuse any step whose ``target`` is not a syntax intervals.icu parses.

    intervals.icu understands a specific, narrow grammar for step targets —
    confirmed by probing the live API and reading back the parsed
    ``workout_doc``: percentages of FTP or watts or power zones for bike,
    absolute pace / percentage of threshold pace / pace zones / heart-rate
    percentages and zones for run. Anything else, most importantly an
    absolute bpm range like ``"142-152bpm"``, is *silently discarded*: the
    parser reads the step's duration and drops the target with no error, so
    the workout reaches the athlete's watch as a bare duration with no HR or
    pace guidance at all. A prompt instruction asking the model not to do
    this is a suggestion the model can ignore under retry pressure; this is
    the constraint that actually stops it from reaching the calendar.

    ``cadence`` is deliberately not considered here — it is a separate
    ``Step`` field, appended by ``coach.compiler`` after the target, and
    never needs to appear inside ``target`` for a step to validate.
    """
    out = []
    for s in plan.sessions:
        if s.sport is Sport.STRENGTH:
            continue
        for b in s.blocks:
            for step in b.steps:
                if target_family(step.target) is not None:
                    continue
                if s.sport is Sport.RUN:
                    example = ('"4:58/km Pace" (absolute pace), "75-85% Pace" '
                               '(% of threshold pace), or "70-80% HR"')
                else:
                    example = '"65-75%" (% of FTP) or "200-240w" (absolute watts)'
                out.append(Violation(
                    "unusable_target",
                    f"{s.name} on {s.date} has a step with target {step.target!r}, "
                    f"which intervals.icu does not parse into a device target — it "
                    f"is silently discarded, leaving the step with no HR or pace "
                    f"guidance at all. Use a verified form instead, e.g. {example}."))
    return out


def _mixed_target_family(plan: WeekPlan) -> list[Violation]:
    """Refuse a session whose steps do not all use the same target family.

    Documented third-party limitation, not a guess: an intervals.icu forum
    thread reports a session combining ``"22m Z2 HR"`` with ``"Strides 20s
    Z4-Z5 Pace"`` reaching Garmin as a workout with "No targets" for every
    structured step, and a contributor explained why — intervals.icu does
    not send FIT workouts to Garmin (Garmin doesn't permit it), it sends a
    script over the Garmin API instead, and "intervals hasn't figured out
    yet how to send workouts over the Garmin API with multiple targets".
    The thread ends unresolved, so this is a hard limitation to plan around,
    not a transient bug to wait out.

    The failure is silent in exactly the same way ``_unusable_target``'s is:
    the workout is created successfully, ``workout_doc`` parses correctly on
    intervals.icu, and only the watch reveals that every target vanished —
    including the targets on steps whose family, taken alone, is perfectly
    valid. That is why this is a separate rule from ``_unusable_target``
    rather than a case of it: every individual ``target`` string here passes
    ``_TARGET_RE``, and only the combination is the problem.

    A step with no usable family (already refused by ``_unusable_target``)
    is skipped rather than compared, so a session never earns *two*
    violations for the same broken step.
    """
    out = []
    for s in plan.sessions:
        if s.sport is Sport.STRENGTH:
            continue
        families: dict[str, str] = {}
        for b in s.blocks:
            for step in b.steps:
                fam = target_family(step.target)
                if fam is None:
                    continue
                families.setdefault(fam, step.target)
        if len(families) > 1:
            examples = ", ".join(f"{fam} (e.g. {tgt!r})"
                                 for fam, tgt in sorted(families.items()))
            out.append(Violation(
                "mixed_target_family",
                f"{s.name} on {s.date} mixes target families: {examples}. "
                f"intervals.icu can only forward a session to Garmin when every "
                f"step in it uses the SAME target family (power, hr or pace) — "
                f"mixing families silently drops every target on the watch, "
                f"showing 'No targets' for the whole session. Rewrite every "
                f"step in this session to use one family."))
    return out


def _pace_target_without_threshold(plan: WeekPlan, state: TrainingState) -> list[Violation]:
    """Refuse any pace-family target when no run threshold pace is configured.

    Diagnosed live, not theorised: with ``threshold_pace_s_per_km`` unset on
    intervals.icu, the Garmin export silently drops every pace target from
    the workout — it falls back to HR, and since there is no HR target
    either on a pace-only step, the step reaches the athlete's watch as a
    bare duration with no guidance at all. ``workout_doc`` shows the pace
    ranges parsed correctly the whole time, the API returns 200, and
    ``push_errors`` stays null — nothing in the chain reports the failure;
    only the watch would have revealed it, and by then the session is
    already in progress.

    This is worse to discover after the fact than ``unusable_target`` or
    ``mixed_target_family``: fixing threshold pace after the workout was
    created does not retroactively fix it — intervals.icu requires deleting
    and recreating the event to retrigger a correct export (a plain update
    is not enough). So this rule refuses the plan before creation, while a
    retry can still change course, rather than after — reusing
    ``target_family`` (the same helper ``_unusable_target`` and
    ``_mixed_target_family`` use) so all three rules agree on what "pace"
    means.
    """
    if state.zones.threshold_pace_s_per_km is not None:
        return []
    out = []
    for s in plan.sessions:
        if s.sport is Sport.STRENGTH:
            continue
        has_pace = any(target_family(step.target) == "pace"
                       for b in s.blocks for step in b.steps)
        if has_pace:
            out.append(Violation(
                "pace_target_without_threshold",
                f"{s.name} on {s.date} has a pace target, but no run threshold "
                f"pace is configured in intervals.icu — with threshold_pace "
                f"unset, intervals.icu silently strips pace targets from the "
                f"Garmin export (it falls back to HR), so the step reaches the "
                f"watch as a bare duration with no guidance at all, and no "
                f"error appears anywhere in the chain. Configure a run "
                f"threshold pace in intervals.icu first, or use heart-rate "
                f"targets instead (e.g. '80-88% LTHR' or 'Z2 HR') until it is "
                f"set."))
    return out


def _plan_span(plan: WeekPlan) -> list[Violation]:
    """Refuse a plan whose sessions span more than 7 calendar days.

    ``_rest_days`` assumes a 7-day week; this rule makes that assumption
    sound instead of merely assumed, since the 14-day write window would
    otherwise allow a longer span to miscount rest days.
    """
    dates = [s.date for s in plan.sessions]
    earliest, latest = min(dates), max(dates)
    span_days = (latest - earliest).days + 1
    if span_days > 7:
        return [Violation(
            "plan_span",
            f"plan spans {span_days} days ({earliest} to {latest}), but the "
            f"planner is instructed to plan a single 7-day week")]
    return []


def ramp_baseline_s(state: TrainingState) -> int:
    """Weekly seconds the ramp cap is measured against.

    The most recent complete week (``weekly_duration_s`` is oldest-first, so
    the last entry), falling back to the largest recorded week when that one
    is empty. Returns 0 when there is no history at all, which means the ramp
    rule cannot apply.

    Shared with ``coach.planner._ramp_line`` so the ceiling stated in the
    prompt and the ceiling enforced here cannot drift apart — a divergence
    would silently make the prompt lie to the model.
    """
    baseline = state.weekly_duration_s[-1] if state.weekly_duration_s else 0
    if baseline == 0:
        baseline = max(state.weekly_duration_s, default=0)
    return baseline


def ramp_allowance_s(state: TrainingState, principles: Principles) -> float | None:
    """Maximum total weekly seconds the ramp cap permits.

    ``None`` when the rule cannot apply: it is disabled in the policy, or
    there is no history to ramp from.
    """
    if principles.max_weekly_ramp_pct is None:
        return None
    baseline = ramp_baseline_s(state)
    if baseline == 0:
        return None
    return baseline * (1 + principles.max_weekly_ramp_pct / 100)


def _ramp(plan: WeekPlan, state: TrainingState, principles: Principles) -> list[Violation]:
    allowed = ramp_allowance_s(state, principles)
    if allowed is None:
        return []          # disabled, or no history to ramp from
    baseline = ramp_baseline_s(state)
    if plan.total_duration_s > allowed:
        return [Violation(
            "weekly_ramp",
            f"planned {plan.total_duration_s // 60}min exceeds "
            f"{allowed / 60:.0f}min ({principles.max_weekly_ramp_pct}% above the "
            f"most recent complete week's {baseline // 60}min)")]
    return []


def weekly_cap_s(principles: Principles) -> float | None:
    """Maximum total weekly seconds, or ``None`` when no cap is set.

    Shared with ``coach.planner`` so the prompt states the cap enforced here.
    """
    if principles.max_weekly_hours is None:
        return None
    return principles.max_weekly_hours * 3600


def _weekly_cap(plan: WeekPlan, principles: Principles) -> list[Violation]:
    cap = weekly_cap_s(principles)
    if cap is None:
        return []
    total_s = (
        plan.total_duration_s if principles.count_strength_in_weekly_cap
        else sum(s.duration_s for s in plan.sessions if s.sport is not Sport.STRENGTH)
    )
    if total_s <= cap:
        return []
    return [Violation(
        "weekly_cap",
        f"planned {total_s // 60}min exceeds the weekly cap of "
        f"{cap / 60:.0f}min ({principles.max_weekly_hours:g} h)")]


def _rest_days(plan: WeekPlan, principles: Principles) -> list[Violation]:
    training_days = {s.date for s in plan.sessions}
    span_days = 7
    rest = span_days - len(training_days)
    if rest < principles.min_rest_days_per_week:
        return [Violation("rest_days",
                          f"{rest} rest day(s) planned, minimum is "
                          f"{principles.min_rest_days_per_week}")]
    return []


def _consecutive_hard(plan: WeekPlan, principles: Principles) -> list[Violation]:
    hard_days = sorted({s.date for s in plan.sessions if s.intensity.is_hard})
    run, prev = 0, None
    for d in hard_days:
        run = run + 1 if prev is not None and d - prev == timedelta(days=1) else 1
        if run > principles.max_consecutive_hard_days:
            return [Violation("consecutive_hard",
                              f"{run} consecutive hard days ending {d}, maximum is "
                              f"{principles.max_consecutive_hard_days}")]
        prev = d
    return []


def long_run_jump_cap_s(state: TrainingState, principles: Principles) -> float | None:
    """Maximum single-run seconds allowed above the 28-day longest run, or None."""
    pct = principles.long_run.max_single_jump_pct
    if pct is None or state.longest_run_s_28d <= 0:
        return None
    return state.longest_run_s_28d * (1 + pct / 100)


def _long_run(plan: WeekPlan, state: TrainingState, principles: Principles) -> list[Violation]:
    runs = [s for s in plan.sessions if s.sport is Sport.RUN]
    if not runs:
        return []
    longest = max(runs, key=lambda s: s.duration_s)
    out = []
    cap_s = principles.long_run.max_duration_min * 60
    if longest.duration_s > cap_s:
        out.append(Violation("long_run_duration",
                             f"long run {longest.duration_s // 60}min exceeds cap "
                             f"{principles.long_run.max_duration_min}min"))
    jump_cap = long_run_jump_cap_s(state, principles)
    if jump_cap is not None and longest.duration_s > jump_cap:
        out.append(Violation(
            "long_run_jump",
            f"long run {longest.duration_s // 60}min exceeds {jump_cap / 60:.0f}min "
            f"({principles.long_run.max_single_jump_pct:g}% above the 28-day longest "
            f"run of {state.longest_run_s_28d // 60}min)"))
    # Controller ruling (overrides the brief): the share-of-weekly-run-time
    # check only makes sense when there is more than one run to share among.
    # With a single run, share is trivially 1.0, which would reject every
    # single-run week — including every taper week and every week where
    # running is the secondary sport. The absolute duration cap above still
    # catches an oversized single run, so skipping the share check here does
    # not open a loophole.
    if len(runs) >= 2:
        total_run_s = sum(s.duration_s for s in runs)
        share = longest.duration_s / total_run_s if total_run_s else 0
        if share > principles.long_run.max_share_of_weekly_run_time:
            out.append(Violation("long_run_share",
                                 f"long run is {share:.0%} of weekly run time, cap is "
                                 f"{principles.long_run.max_share_of_weekly_run_time:.0%}"))
    return out


def _availability(plan: WeekPlan, availability: Availability) -> list[Violation]:
    by_day: dict[date, int] = {}
    for s in plan.sessions:
        by_day[s.date] = by_day.get(s.date, 0) + s.duration_s
    out = []
    for day, seconds in sorted(by_day.items()):
        slot = availability.for_weekday(day.weekday())
        if not slot.available:
            out.append(Violation("availability", f"{day} is not an available day"))
        elif seconds / 60 > slot.max_minutes:
            out.append(Violation(
                "availability",
                f"{day} plans {seconds // 60}min but only {slot.max_minutes}min is available"))
    return out
