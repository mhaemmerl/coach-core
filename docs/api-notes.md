# intervals.icu API notes

intervals.icu does not publish a machine-readable API spec (the Swagger page at
`/api/v1/docs` renders its spec via JavaScript). The field names below were
confirmed empirically against a live account during the project this engine
was extracted from. This repo does not ship the script that hit that live
account; `scripts/generate_fixtures.py` is a seeded generator that never
contacts the API — it reproduces those previously observed shapes
synthetically to produce `tests/fixtures/*.json` for this repo's test suite.

Base URL: `https://intervals.icu/api/v1`
Auth: HTTP Basic, username literally `API_KEY`, password is the athlete's API key
from https://intervals.icu/settings (Developer Settings).

## Endpoints recorded

- `GET /athlete/{id}` — athlete profile (huge, mostly integration settings we
  don't use; only zone-related fields matter to us).
- `GET /athlete/{id}/activities?oldest=...&newest=...` — completed activities.
- `GET /athlete/{id}/events?oldest=...&newest=...` — planned/calendar events.

At recording time, against the live account, the events window returned no
events; `scripts/generate_fixtures.py` reproduces that by shipping
`tests/fixtures/events.json` as `[]`. The parse code and its test tolerate an
empty list; the shape of a real event was not empirically confirmed here.

## Activity fields (confirmed against real recorded activities)

All of the brief's original `_ACTIVITY_KEYS` first-choice candidates turned out
to be correct — no reordering was needed. Recorded for the record:

| Concept | Real key | Notes |
|---|---|---|
| id | `id` | string, e.g. `"i100000000"` |
| date | `start_date_local` | ISO datetime, naive local wall-clock time, e.g. `"2026-09-02T17:48:17"`. `start_date` also exists but is UTC with a `Z` suffix — we deliberately use the local one so we never introduce a tz-aware datetime. |
| type | `type` | e.g. `"Ride"`, `"Run"`, `"Swim"`, `"Workout"`, `"Walk"`, `"Transition"` — fed into `Sport.from_icu`. |
| moving_time | `moving_time` | seconds, integer, never null in the sample. `elapsed_time` (wall-clock incl. stops) also exists but is not what we want. |
| distance | `distance` | meters, float. `icu_distance` is a duplicate with the same value. Null for non-distance activities (e.g. `type == "Workout"`, a gym session). |
| training load | `icu_training_load` | integer, can be null (observed null for at least one recorded activity). The candidate `training_load` (no prefix) does **not** exist in the real payload — always `None`/absent. |
| average HR | `average_heartrate` | integer bpm, present for every activity type observed including Swim/Walk/Workout. `icu_average_hr` does **not** exist in the real payload. |
| average power | `icu_average_watts` | integer watts, **present only for `type == "Ride"`** in the recorded sample. Run/Swim/Workout/Walk/Transition activities all have this as `None` — no separate running-power field was observed in the recorded payloads. The candidate `average_watts` (no `icu_` prefix) does **not** exist in the real payload. `icu_weighted_avg_watts` (normalized power) also exists but is a different metric than plain average. |

### Field names are now pinned to what was observed

`_ACTIVITY_KEYS` originally carried guessed fallback candidates alongside the
real names. Four of them — `sport`, `training_load`, `icu_average_hr` and
`average_watts` — do not exist in the real payload at all (see the table
above), so they could never fire on good data. They could only do harm: if
intervals.icu ever renamed a real field, a dead synonym sitting behind it would
let `_first` resolve quietly to `None` instead of the change surfacing. They
have been removed, and the remaining candidate lists are pinned to names
actually seen in `tests/fixtures/*.json`.

The two multi-candidate entries that remain are deliberate and both names were
observed: `start_date_local` / `start_date` and `moving_time` / `elapsed_time`.
The first name in each is the one we want; the second is a documented, real
fallback rather than a guess.

Net finding: in the recorded sample, cycling activities carried a power field
and no separate running-power field was observed for running activities; HR
was populated broadly across sports regardless of type. This describes what
was observed in that sample, not a guarantee about the API — an account with
a running power meter (e.g. a Stryd) can populate running power through
intervals.icu. The originally guessed key names were directionally right; the
real surprise was less about naming and more about *which fields were null
for which sport in the sample* (distance and power were sport-conditional, HR
and training load were not).

## Events

The live account had no upcoming planned events at record time, so the real
field names for a planned event were not empirically confirmed here.
`_parse_event` reuses the same `start_date_local`/`start_date` pattern as
activities on the assumption the calendar-event schema is consistent with it;
this should be re-verified against a populated `events.json` before anything
leans on event parsing beyond id/date/sport/name/description.

Because the real event schema is unconfirmed and the window returns
*everything* on the calendar (notes, races, hand-made entries), `get_events`
skips any entry it cannot parse instead of failing the week on it — none of
them are ledger-owned, so none of them affect the diff. The count of skipped
entries is exposed as `IcuClient.skipped_events` and recorded in the weekly
audit log, so a genuine schema change shows up as a suddenly large number
rather than hiding behind an apparently empty calendar.

## Athlete / zones

**Correction (post-report fix):** the top-level athlete object does *not*
carry zone data — that part of the original writeup was right. But the
conclusion that `get_zones()` must therefore return all-`None` was wrong. The
real location is the top-level **`sportSettings`** key: a list of per-sport
setting objects, each scoped by a `types` list of intervals.icu activity-type
strings it applies to. In one observed profile, `sportSettings` had 4 entries:

| entry (`types` includes) | `ftp` | `max_hr` | `lthr` | `threshold_pace` | `pace_units` |
|---|---|---|---|---|---|
| `Ride`, `VirtualRide`, `MountainBikeRide`, `GravelRide`, `TrackRide`, `Cyclocross` | 220 | 190 | 165 | null | null |
| `Run`, `VirtualRun`, `TrailRun` | null | 190 | 165 | **null** | `"MINS_KM"` |
| `Swim`, `OpenWaterSwim` | null | 190 | 165 | 0.8333333 | `"SECS_100M"` |
| `Other` | null | 190 | 165 | null | null |

(The `ftp`, `max_hr` and `lthr` values above are illustrative placeholders,
not from a specific account — the shape is what matters: FTP is bike-only,
HR-derived fields can be shared across sports, and threshold pace is
per-sport and frequently absent. The Swim entry's `threshold_pace: 0.8333333`
/ `pace_units: "SECS_100M"` pair is the exception: it is kept as a genuine
observed value because it demonstrates a real unit-conversion fact about the
API — see "Pace unit conversion" below — not because it identifies anyone.)

Each entry also carries `power_zones` / `hr_zones` arrays (percentages of
FTP/LTHR/max HR), not currently consumed by `get_zones()`.

`get_zones()` finds the entry whose `types` list contains the icu activity
type name (`"Ride"` for bike zones, `"Run"` for run zones) and reads:

- `ftp_w` — `ftp` from the **Ride** entry.
- `max_hr` — `max_hr` from the **Run** entry, falling back to the **Ride**
  entry if the Run entry is missing or has no `max_hr` (in the observed
  profile above, both entries carried the same value).
- `run_lthr` — `lthr` from the **Run** entry. Added as a new `Zones` field to
  support accounts that have heart-rate-based run zones configured but no run
  pace zones — for those, HR is the only usable running-intensity anchor.
- `threshold_pace_s_per_km` — see conversion below. When a Run entry's
  `threshold_pace` is absent entirely (not merely null-valued — the key can
  be missing outright), this resolves to `None`.

Every lookup degrades to `None` rather than raising: `sportSettings` missing
entirely, no entry matching the requested `types`, or the specific key absent
within a matched entry are all handled the same way (`dict.get` / helper
returning `None`), because a sparse athlete profile is expected, not
exceptional.

### Pace unit conversion — confirmed against real data

`threshold_pace` is stored in **metres per second**, not the display unit
(`pace_units`, e.g. `"MINS_KM"` or `"SECS_100M"`) — confirmed from the Swim
entry: `threshold_pace: 0.8333333` m/s is ~2:00/100m, which matches
`pace_units: "SECS_100M"` for that entry only after m/s → s/100m conversion,
not if the raw number were already in seconds or minutes.

`Zones.threshold_pace_s_per_km` is computed as `1000 / threshold_pace` (with a
guard: non-numeric, zero, or negative values are treated as absent → `None`,
to avoid a `ZeroDivisionError` or a nonsensical negative pace).

**Confirmed for running by a live write-and-read-back test.** A running
threshold pace was written to the Run sport settings with
`PUT /api/v1/athlete/{id}/sport-settings/{sportSettingsId}` and a body of
`{"threshold_pace": 3.6630037}` (= 1000/273). Reading it back returned exactly
`3.6630037`, and `1000 / 3.6630037 = 273.00 s/km = 4:33/km`. So the m/s storage
format and the `1000 / value` conversion in `IcuClient.get_zones` are correct
for running, not merely inferred by analogy with the Swim entry.

Two further observations from that write:

- A minimal PUT body containing only `threshold_pace` did NOT clobber every
  other field already set on the object. A field-by-field diff before and
  after showed exactly four changes: `threshold_pace`, the server-generated
  `updated` timestamp, and `pace_zones` / `pace_zone_names`, which
  intervals.icu derives automatically (as percentages of threshold pace) once
  a threshold pace exists.
- Sport settings are addressed by their own `id`, present on each
  `sportSettings` element and distinct from the athlete id.

### Bottom line

An account can have FTP set for cycling and HR-based zones set for running
(`max_hr`, `run_lthr`) while having no run threshold pace configured at all —
`get_zones().threshold_pace_s_per_km` resolves to `None` in that case.
Downstream run-intensity logic must be able to work off HR (`run_lthr`/
`max_hr`) rather than assume pace zones always exist.

## Garmin export — operational findings from a live diagnostic session

A run reached a Garmin device with no targets at all — every step showed as a
bare duration on the watch. This section records what was learned diagnosing
it, confirmed against an intervals.icu forum thread describing the identical
symptom and against direct probing of the live API. None of it is obvious
from the API surface itself, and every part of the failure was silent: the
write returned 200, `workout_doc` on the created event showed correctly
parsed pace ranges, and `push_errors` was null. Only the watch revealed
anything was wrong.

**Threshold pace has to be set before the workout is created, not after.**
The root cause in this case was that no run threshold pace was configured
(`threshold_pace_s_per_km` was `None` — see "Bottom line" above). With it
unset, intervals.icu silently drops the per-step pace targets from the Garmin
export and falls back to HR; since these steps carried no HR target either,
they reached the device with nothing at all. Setting the threshold pace
afterwards does not retroactively repair the events that were already
created — the export that ran at creation time already happened without pace
data, and a value set later has nothing to attach to. This is now enforced
going forward by the `pace_target_without_threshold` rule in
`src/coach/validate.py`: it refuses any session containing a pace-family
target while `state.zones.threshold_pace_s_per_km` is `None`, before the
workout ever reaches the calendar.

**A plain update does not reliably retrigger the Garmin export; delete and
recreate does.** This was verified by timeline in one diagnostic session:
events were created at 15:54, before threshold pace was set at 16:03.
Updating those same events at 16:28 (after threshold pace was already set)
left them still suspect — the watch would still have shown no targets. Only
deleting and recreating the events at 16:52 produced a fresh export that
carried correct targets. The practical rule: if a workout was created while
some precondition (threshold pace, in this case) was missing, fix the
precondition, then delete and recreate the event — do not assume an update is
equivalent.

**A single workout cannot mix target families.** intervals.icu does not ship
FIT files to Garmin (Garmin does not allow third parties to do that); it
sends a script through the Garmin API instead, and that script format cannot
express more than one target type in a single workout. A session that mixes
families — say an HR-targeted warmup with pace-targeted intervals — reaches
Garmin as a workout with "No targets" for every step, not just the mixed
ones. This is enforced by the `mixed_target_family` rule in
`src/coach/validate.py`; keep every step in a session on one family (power,
hr or pace).

**The Garmin push itself is asynchronous.** `icu_garmin_last_upload` on the
athlete object updates some seconds to minutes after a write that should
trigger a push, not synchronously with the write. Do not read an unchanged
`icu_garmin_last_upload` immediately after writing an event as evidence the
push failed — poll again after a short wait before drawing that conclusion.

**Prefer absolute pace targets over percentage-of-threshold ones.** Absolute
forms (e.g. `"4:58/km Pace"`) are more broadly compatible across Garmin and
Zwift than percentage-of-threshold forms (e.g. `"75-85% Pace"`), even though
both are verified, parseable grammar on intervals.icu. Reach for the
absolute form when compatibility matters more than the target moving
automatically as the athlete's threshold pace changes.

**`push_errors` cannot be used to detect this class of failure.** It stays
`null` on the event even when targets are silently stripped from the Garmin
export. Do not treat a null `push_errors` as confirmation that the athlete's
device will show the intended targets — it only means the write to
intervals.icu itself hit no error, which is a much weaker claim.

**Verified target grammar**, from a live probe reading back `workout_doc`
after creating workouts with each form: `"75-85% Pace"`, `"4:58/km Pace"`,
`"Z2 Pace"`, `"80-88% LTHR"`, `"Z2 HR"`, `"70-80% HR"`, `"65-75%"` (power),
`"200-240w"`, and `"Z2"` (power/zone, no suffix) all parse into real device
targets. The form `"120-135bpm"` — an absolute heart-rate range — parses to
nothing at all; it is silently discarded exactly like the `"142-152bpm"`
case already covered by `unusable_target`. Absolute bpm ranges are simply
not part of the grammar intervals.icu understands; use `% LTHR`, `Z_ HR`, or
`% HR` instead.
