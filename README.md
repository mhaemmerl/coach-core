# coach

Weekly endurance training planner: an LLM proposes a week, a deterministic
validator refuses anything that breaches your policy, and structured
workouts land on your Garmin via intervals.icu.

## Why this exists

Plenty of tools will ask a model for a training week. The difference here is
that the model does not get the last word: `policy/principles.yaml` holds your
limits — weekly ramp rate, minimum rest days, long-run caps, availability
windows — and `src/coach/validate.py` **rejects** any plan that breaches them,
records why, and retries. Nothing reaches your calendar that has not passed.

The rules are yours to edit, the enforcement is code you can read, and every
refusal is logged.

## Prerequisites

- An [intervals.icu](https://intervals.icu) account.
- **Your activities must reach intervals.icu directly from your device
  platform — Garmin, Wahoo, Zwift, Polar, COROS or Suunto — not via Strava.**
  Since November 2024, Strava-sourced activities are not exposed through the
  intervals.icu API, so if Strava is your only connection this tool sees no
  training history and will plan against nothing. Connect your device account
  directly under intervals.icu Settings.
- Python 3.12 or newer.
- An LLM provider. `claude-cli` is the only provider that currently ships:
  `coach` shells out to Anthropic's `claude` CLI, which must be installed and
  authenticated (run `claude` once and sign in) before `coach plan` or
  `coach run` will work. `COACH_LLM` selects the provider and today accepts
  only `claude-cli`; anything else is rejected at startup. An API-backed
  provider is a small addition — implement the `LlmProvider` protocol in
  `src/coach/llm.py` and register it in `provider_from_env`.

## Setup

    python3 -m venv .venv && . .venv/bin/activate
    pip install -e '.[dev]'
    coach init                       # interactive onboarding wizard

Or follow [`docs/onboarding.md`](docs/onboarding.md) for a guided AI-agent
onboarding interview (or manual `cp -r policy.example policy && cp .env.example .env`).
See [`docs/training-science.md`](docs/training-science.md) for the peer-reviewed
evidence base behind the planner's guardrails and coaching defaults.

`coach` reads `.env` and `policy/` from its project root: `COACH_ROOT` if set,
otherwise the current working directory.

## Commands

    coach init              # interactive setup wizard for policy/ and .env
    coach state             # current fitness, fatigue, form, 28d volume & 7-day wellness trends
    coach plan              # show what it would do, write nothing
    coach run               # plan and write the coming week
    coach run --dry-run     # same as `coach plan`
    coach ics [--out PATH]  # write the planned window as an .ics file (default: logs/training.ics)
    coach doctor [--days N] # what the intervals.icu API actually shows this system

### `coach doctor`

A read-only diagnostic for one question the rest of the system cannot ask on
its own: **is the training you did visible to this tool at all?**

Planning reads your activities through the intervals.icu API, and an activity
that reaches intervals.icu by a route the API does not expose — Strava is the
known case — is invisible here while looking perfectly present in the web UI.
A week of training that arrives that way silently understates the ramp
baseline, and every week planned afterwards is smaller than it should be. See
[docs/indoor-training.md](docs/indoor-training.md).

`coach doctor` prints your configured zones, how much of last week's planned
training came back as activities, the activities the API returned, and the
union of JSON field names those activities actually carry. That last section
is deliberately a discovery rather than a lookup: which field identifies an
activity's origin is not yet established, and guessing a name would print a
confident `None` instead of an answer.

The diagnosis is the comparison between that output and the sessions you know
you trained. Only you can make it.

## How it decides

Training intent lives in `policy/`. To correct the planner's judgment, edit
`policy/principles.yaml` — ramp rate, rest days, long-run caps, write window,
and blast radius. Those limits are enforced by `src/coach/validate.py`, which
rejects any plan breaching them; they are not suggestions in a prompt.

### Guardrails

The planner must satisfy seventeen rules before writing a plan:

1. **past_date** — All sessions must be after today
2. **write_window** — All sessions must be within the write window (default 14 days, adjustable: `write_window_days`)
3. **duplicate_slot** — Only one session per sport per day
4. **empty_session** — Every session must have at least one block with at least one step (otherwise it would create a zero-length calendar event)
5. **undetermined_duration** — Every step must set `duration_s`; distance targets are optional
6. **non_positive_amount** — Every `duration_s` and any `distance_m` must be positive, and every block `repeat` at least 1 (a zero repeat validates as 0 min but executes at full length; a negative duration subtracts from the weekly total)
7. **unusable_target** — Every step's `target` must be a syntax intervals.icu actually parses into a device target (percentages, watts, zones, absolute or percentage-of-threshold pace, HR percentages and zones) — anything else is silently discarded, leaving the step with no guidance at all
8. **mixed_target_family** — Every step in one session must share the same target family (power, HR or pace); intervals.icu can only forward one family per workout to Garmin, and mixing silently drops every target in the session
9. **pace_target_without_threshold** — No pace-family target is allowed while the athlete has no run threshold pace configured in intervals.icu (see "Getting targets onto the watch" below)
10. **plan_span** — Sessions must span 7 calendar days or fewer
11. **weekly_ramp** — Weekly volume cannot exceed the most recent COMPLETE week by more than 10% (adjustable: `max_weekly_ramp_pct`); the most recently finished week as of `today` is the baseline. Set `max_weekly_ramp_pct: null` to switch the rule off
12. **weekly_cap** — Optional: weekly volume cannot exceed a fixed number of hours (`max_weekly_hours`, off when absent). Useful instead of the ramp rule when the athlete sets the volume directly
13. **rest_days** — Minimum 1 rest day per week (adjustable: `min_rest_days_per_week`)
14. **consecutive_hard** — Maximum 2 consecutive hard days (adjustable: `max_consecutive_hard_days`)
15. **long_run_duration** — Long runs capped at 180 min (adjustable: `long_run.max_duration_min`)
16. **long_run_share** — When more than one run is planned that week, the long run is capped at 60% of weekly run time (adjustable: `long_run.max_share_of_weekly_run_time`)
17. **availability** — Sessions must fit within daily availability slots

**Blast radius cap:** `max_changes_per_run` (currently 16) limits the total
number of calendar mutations (creates, updates, deletes) in a single run. A
typical week contains up to 7 sessions, and a full weekly replanning can
require up to 14 changes (7 deletes + 7 creates). Setting this to 16 permits
legitimate operation while catching runaway behaviour. This is a second line of
defence: the writer structurally bounds itself by only touching events recorded
in `logs/ledger.json` as its own, within the write window.

Policy values are read from `policy/principles.yaml` at runtime.

### Event ownership

`logs/ledger.json` records the calendar event IDs this system created. Anything
not listed there is yours and is never modified or deleted. The ledger is
persisted after every individual change so a crash cannot orphan an event, and
each save is atomic (temp file + rename) so a crash mid-save cannot truncate it.

`logs/` ships with only a `.gitkeep`; your own ledger and weekly audit logs
are created there at runtime and are not tracked by this repository — back
them up yourself if you want that history to persist.

Anything on your calendar that this client cannot parse — a note, a race, a
hand-made event with an unusual shape — is skipped rather than aborting the
run, and the number skipped is recorded in that week's audit log so a real
schema change is visible rather than silent.

## Known limitations

### Getting targets onto the watch

For a run's pace targets to reach the athlete's device at all, a run
threshold pace must be configured in **intervals.icu Settings → Sport
Settings (Run)** *before* the workout is created. If it is unset at creation
time, intervals.icu silently strips the pace targets from the Garmin export
(it falls back to HR) — the step still parses correctly in `workout_doc` on
intervals.icu's own side, the write returns success, and `push_errors` stays
null, but the watch shows a bare duration with no guidance. Setting the
threshold pace afterwards does not fix events already created: intervals.icu
requires the event to be deleted and recreated to retrigger a correct
export — a plain update is not enough. The `pace_target_without_threshold`
guardrail (above) refuses to create such a session in the first place.

Separately, a single workout cannot mix target families (power, hr, pace):
intervals.icu forwards workouts to Garmin as a script over the Garmin API,
not as a FIT file, and that script format cannot express more than one
target type per workout. Mixing families in one session makes Garmin show
"No targets" for every step in it, not just the mismatched ones — this is
enforced by the `mixed_target_family` guardrail. See `docs/api-notes.md` for
the full operational writeup, including the verified target grammar.

### Run pace targets require manual setup

If run threshold pace is not set in your intervals.icu profile, running
targets fall back to heart-rate based ones. To use pace targets, set your
run threshold pace in **intervals.icu Settings → Sport Settings (Run)**.

### Weekly ramp cap rejects recovery weeks

The weekly ramp cap is measured against the most recent COMPLETE week — the
week whose last day has already passed as of `today`. If your recent training
included an unusually large week, a light week followed by a return to normal
volume can fail the 10% ramp check, and the planner will abort with "planner
could not produce a compliant week". This fails safely (nothing is written)
and is logged. To allow recovery weeks, raise `max_weekly_ramp_pct` in
`policy/principles.yaml`, or set it to `null` and bound the week with
`max_weekly_hours` instead.

### The week boundary is Sunday, and the hour you run it matters

Weeks run Monday to Sunday, and `coach` assumes it is invoked once a week,
typically on a **Sunday evening** — after that week's training has happened.
On a Sunday it therefore treats the week ending today as complete and uses it
as the ramp baseline.

Run it on a Sunday *morning* instead and that baseline still contains the day
still ahead of you: the long run you have not done yet is not in the totals,
the baseline week looks smaller than it really was, and the 10% ramp allowance
computed from it is correspondingly tighter than your policy intends. It fails
conservatively — you get a slightly smaller week, never a bigger one — so the
behaviour is left as is. Run on any other weekday, the in-progress week is
excluded and the baseline is last week, as expected.

No scheduler ships with this repo. Wire `coach run` into `cron`, `launchd`,
`systemd` or whatever you already use, and capture its stderr: warnings about
undeliverable notifications go there and nowhere else.

### Notifications are macOS-only

The end-of-run notification shells out to `osascript`, so it only appears on
macOS. On Linux or Windows the run is unaffected — it just logs a warning to
stderr each time instead. The portable channel is the audit log: every run
writes `logs/<date>-weekly.md` saying what was planned, what was written,
why anything was refused, and — under `## Coverage` — how much of last week's
planned training actually came back as activities. That file is the record to
read; the notification is only a nudge to go and read it.

## Attribution

Activity data reaching intervals.icu from a Garmin device is Garmin-sourced.
If you build something on this that displays such data, the intervals.icu API
terms require you to display Garmin attribution per Garmin's brand guidelines.
The `device_name` field identifies Garmin-sourced activities.

## Licence

MIT — see [LICENSE](LICENSE).
