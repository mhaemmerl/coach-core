# Indoor training platforms

How planned sessions written by `coach` reach an indoor training platform
(MyWhoosh, Zwift and others), and what breaks when they do.

## Epistemic status

**Nothing in this document has been verified against a live account.**
`docs/api-notes.md` is a record of things observed empirically during a
diagnostic session; this file is not that. It is a design note, assembled
from vendor announcements, platform documentation and forum reports, and
every load-bearing claim in it carries an explicit note about how to
confirm it. Treat it as a map of the problem, not as findings.

The distinction matters because the most important claim here — that
completed indoor rides may be invisible to the intervals.icu API — would,
if true, silently corrupt the ramp baseline. It is exactly the class of
failure that api-notes.md exists to record, and it deserves the same
standard of proof before anything is built on it.

## The fan-out already exists

`compile_session` in `src/coach/compiler.py` renders a session as
intervals.icu workout text; intervals.icu parses it into `workout_doc`;
and `workout_doc` is where every downstream consumer reads from:

- **Garmin** — a script over the Garmin Training API, reaching the head
  unit through the Garmin Connect calendar (see the Garmin export section
  of `docs/api-notes.md`).
- **MyWhoosh** — a native intervals.icu integration, enabled in MyWhoosh's
  own settings, which pulls planned workouts onto its calendar.
- **Zwift** — the same arrangement.
- **Anything else** — intervals.icu's own workout download (`.zwo`, `.erg`,
  `.mrc`, `.fit`).

The consequence is the main design conclusion of this note: **`coach` should
not grow a MyWhoosh exporter, or an exporter for any other platform.** It
writes one event to one hub, and the hub fans out. A platform that
intervals.icu does not yet support is intervals.icu's problem to add, not a
reason for a second workout representation inside this repo that would have
to be kept in sync with the first.

The work that *is* required lives in three other places, below.

## The return path

This is the one that would actually bite, and it follows directly from the
constraint already recorded in the README: **Strava-sourced activities are
not exposed through the intervals.icu API.**

`coach` plans against `TrainingState.weekly_duration_s`, which
`src/coach/state.py` builds from activities pulled through that API. If a
platform's only route back to intervals.icu is Strava, then for a winter
week:

1. The session is ridden on the trainer, and the platform pushes it to Strava.
2. Strava syncs it to intervals.icu, where it appears **in the web UI** — so
   a human checking the calendar sees everything working.
3. `GET /athlete/{id}/activities` does not return it. `coach state` sees zero
   seconds for that day.
4. Sunday's `ramp_baseline_s` is computed from a week missing most of its
   volume.
5. The 10% allowance is computed off that hole, and the coming week is
   planned smaller than it should be.
6. Repeat weekly, and the plan detrains the athlete while every guardrail
   reports compliance.

Two properties make this worse than the comparable issues already documented
under "Known limitations". First, it is not a rounding error: in a winter
where most volume is indoor, it removes most of the baseline. Second,
`missed_session_policy` cannot compensate, because **an invisible session and
a skipped session are indistinguishable** to the current code — both present
as an empty day.

Whether this actually happens depends on a fact not established here:
MyWhoosh is reported to export activities to Strava and not to Garmin
Connect, but whether the intervals.icu integration also carries completed
activities back directly — which would make them intervals.icu-native and
therefore API-visible — is unconfirmed. See "Probe" below.

### Options, if the probe confirms the problem

**(a) Record on the Edge while the platform provides the screen.** The Edge
530 pairs to the same trainer over ANT+ FE-C and can run the workout in ERG
itself, so it can record the session while MyWhoosh renders it. The activity
becomes Garmin-sourced: API-visible, and with `device_name` populated for the
Garmin attribution requirement noted in the README. It needs no code at all.
The risk to check is double-counting — if the platform's Strava copy ever
does become API-visible, the same ride is counted twice and the ramp baseline
inflates instead of shrinking, which fails in the dangerous direction rather
than the safe one.

**(b) Upload the platform's FIT file to intervals.icu directly.** This makes
the activity intervals.icu-native rather than Strava-sourced. It is the
platform-agnostic option: any platform that writes a FIT file goes through
the same path, so it covers whatever replaces MyWhoosh next winter without
further work. It is also the only platform-adjacent code worth owning in
this repo, precisely because it is not platform-specific.

**(c) Detect the blindness instead of fixing it.** Cross-reference the
events in `logs/ledger.json` against the activities the API actually returns
for the same window, and record the discrepancy in `logs/<date>-weekly.md`.
"Wrote 5 sessions last week, can see 1" is the signal that the baseline is
untrustworthy, and there is a reasonable argument that the run should refuse
to plan rather than ramp off a baseline it has reason to distrust. This is
worth doing regardless of what the probe finds — it is the same instinct as
`IcuClient.skipped_events`, which exists to make a silent hole loud.

**(d) Upload by hand.** Works, and will not survive a real winter.

### Probe

One ride decides all of the above. Complete a short session on the platform,
then read that day back from `GET /athlete/{id}/activities` and check:

- whether the activity is returned at all;
- if it is, what `type` it carries (`VirtualRide` is already mapped to
  `Sport.BIKE` by `Sport.from_icu`, so no change is needed there);
- whether `moving_time` and `icu_training_load` are populated;
- whether a second, duplicate copy of the same ride is also returned.

Record the answer in `docs/api-notes.md` — that is where confirmed
observations belong — and reduce this section to whichever option it selects.

## The weekly ramp measures the wrong quantity indoors

`ramp_baseline_s` in `src/coach/validate.py` measures volume in **seconds**.
Outdoors that is a defensible proxy: coasting, descending, junctions and
traffic all dilute a ride, and they do so fairly consistently week to week.
On a trainer there is no coasting, so an indoor hour carries materially more
stress than an outdoor one.

The consequence is a guardrail that goes quiet exactly when the mix changes.
A November week with the same seconds as October, but ridden indoors instead
of out, is a significant step up in load — and `weekly_ramp` passes it,
because the seconds are flat. In spring the error inverts and the rule
over-restricts instead.

`Activity.training_load` is already parsed from `icu_training_load` in
`src/coach/models.py` and is currently unused. Three ways to spend it:

| Approach | Argument for | Argument against |
|---|---|---|
| Ramp on load instead of duration | Measures the thing the rule is actually about | `icu_training_load` was observed null for at least one real activity (`docs/api-notes.md`), so it needs a documented fallback |
| Ramp on **both**, take the tighter ceiling | Keeps the current rule and its explanation intact; adds a second bound where the data exists | Two numbers to explain in the audit log |
| Weight indoor duration (an indoor hour counts as more than one outdoor hour) | Trivial to implement and to explain | A fudge factor, and it needs the indoor flag below to know which sessions to weight |

The second is the best fit for this repo's disposition: the failure mode
that matters is letting too much through, `min(duration_ceiling,
load_ceiling)` catches it, and the existing rule still stands unchanged when
load data is missing.

## Modelling "indoor" in the domain

Ingest already handles it — `Sport.from_icu` maps `VirtualRide` to
`Sport.BIKE`. Planning does not: nothing in `Session` lets the planner say a
session is on the trainer, and several behaviours want to know.

| Consequence | Why |
|---|---|
| Target family must be power | ERG needs power. `mixed_target_family` already forces a single family per session for Garmin-API reasons, so indoors that rule costs nothing and gains consistency. |
| `_distance_note` should be suppressed | "Distance guide: about 40 km" is meaningless on a trainer. |
| A separate duration ceiling | Tolerance for three hours outdoors and three hours on a trainer are not the same number, and `long_run` has no bike-indoor sibling. |
| Load weighting, if that option is taken | Needs to know which sessions are indoor. |
| Ramped warmups | The intervals.icu DSL supports them and `_format_block` currently emits square steps only. Nice to have, not load-bearing. |

The cheapest thing that carries all of it is one field — `Session.indoor:
bool`, or an `Environment` enum if a treadmill is ever in scope — set by the
planner, read by the validator, branched on by the compiler.

Inferring it from availability windows instead (a 06:00 weekday slot in
January is presumably indoor) is cheaper still and wrong the first week the
athlete rides outdoors in February. Prefer the explicit field.

### Absolute watts or percentage of FTP

A genuine tension with no clean answer, worth stating so it is not
rediscovered later.

`docs/api-notes.md` recommends absolute forms over percentage-of-threshold
forms for Garmin compatibility. Indoors there is a second argument for
absolute watts: **each platform carries its own FTP setting**, which drifts
from the one in intervals.icu, so a `%FTP` target can silently resolve to
different watts on the trainer than the planner intended. Against that,
absolute watts stop tracking the athlete's fitness and go stale as FTP moves.

Absolute is probably still right, for the same compatibility reason as
outdoors. What matters is that the choice is deliberate rather than
incidental.

There is also a gap in the current rules here: `pace_target_without_threshold`
refuses a pace target when no run threshold pace is configured, but there is
no equivalent rule refusing a `%FTP` target when the Ride sport settings
carry no FTP. Whether `%FTP` fails the same silent way pace does is
unconfirmed, and it is the natural thing to check alongside the probe above,
since indoor sessions are the ones that lean on `%FTP` hardest.

## Staying platform-agnostic

The arrangement that survives switching platforms mid-winter is to
**integrate with nothing**. intervals.icu holds the integrations; MyWhoosh
and Zwift pull from it; anything else it supports is gained for free. In
particular:

- `policy/` does not need a `platform:` key. The platform is not a training
  decision and nothing in `src/coach/validate.py` would read it.
- A `coach export --zwo` command is not worth building. It re-implements a
  download intervals.icu already offers, and creates a second workout
  representation that has to stay consistent with `workout_doc`.
- The FIT ingestion in option (b) is the one exception, and it is worth
  owning *because* it is generic: it is not a MyWhoosh feature, it is a
  "platform that writes FIT files" feature.

## Suggested sequence

1. **Probe the return path** against a live account. It decides items 2 and 5
   and costs one ride. Record what it finds in `docs/api-notes.md`.
2. **Coverage check in the audit log** — ledger-written events versus
   activities actually returned. Worth doing whatever the probe says.
3. **`Session.indoor`**, and what it drives: power-family enforcement, an
   indoor duration cap, suppressing the distance note. The missing
   `power_target_without_ftp` rule folds in naturally here.
4. **Ramp on `min(duration, load)`**.
5. **FIT uploader**, only if the probe shows it is needed.

## Open questions

Each of these is a claim this document leans on that has not been verified:

- Does a completed MyWhoosh ride reach intervals.icu in a form the API
  returns, or only through Strava?
- If both a Garmin recording and a platform upload of the same session exist,
  does the API return one activity or two?
- Does intervals.icu strip `%FTP` targets from an export when the Ride sport
  settings carry no FTP, the way it strips pace targets when run threshold
  pace is unset?
- Does the free-text trailer that `_distance_note` and `Session.notes` add to
  the workout body survive the platform integrations cleanly, or does it
  interfere with parsing the way an unrecognised step line would?
