"""The only module in this project that knows intervals.icu's JSON shape.

Every other module works with the domain types in ``coach.models``. The
field names below were confirmed empirically against a live account during
the project this engine was extracted from. This repo does not ship the
script that hit that live account; ``scripts/generate_fixtures.py`` is a
seeded generator that never contacts the API and reproduces those observed
shapes synthetically as ``tests/fixtures/*.json``. See ``docs/api-notes.md``
for what was observed.
"""
from __future__ import annotations

from datetime import date, datetime, time
from typing import Any, Iterable

import httpx

from coach.config import Settings
from coach.models import Activity, PlannedEvent, Sport, WellnessEntry, Zones

# Pinned to the names actually observed in the recorded payload (see
# docs/api-notes.md). The original guessed fallbacks `sport`, `training_load`,
# `icu_average_hr` and `average_watts` were removed: none of them exists in the
# real payload, so they could never fire on good data — they could only mask a
# real schema change by quietly resolving a renamed field to a stale synonym,
# or to None, instead of surfacing it.
_ACTIVITY_KEYS = {
    "id": ("id",),
    "date": ("start_date_local", "start_date"),
    "type": ("type",),
    "moving_time": ("moving_time", "elapsed_time"),
    "distance": ("distance",),
    "load": ("icu_training_load",),
    "hr": ("average_heartrate",),
    "power": ("icu_average_watts",),
}


class IcuError(RuntimeError):
    pass


def _first(d: dict[str, Any], names: Iterable[str]) -> Any:
    for n in names:
        if d.get(n) is not None:
            return d[n]
    return None


def _as_date(value: Any) -> date:
    """Parse a naive local ISO datetime. Always ``IcuError``, never ``ValueError``.

    A raw ``ValueError`` from ``fromisoformat`` is not one of the exception
    types the fail-closed weekly run recognises, so it used to escape as an
    uncaught crash instead of a clean, reportable failure.
    """
    if not isinstance(value, str):
        raise IcuError(f"Unparseable date: {value!r}")
    try:
        return datetime.fromisoformat(value.replace("Z", "")).date()
    except ValueError as exc:
        raise IcuError(f"Unparseable date: {value!r} ({exc})") from exc


def _sport_settings_entry(raw: dict[str, Any], icu_type: str) -> dict[str, Any] | None:
    """Find the sportSettings entry whose ``types`` list covers ``icu_type``.

    Real zone data (FTP, HR, LTHR, threshold pace) lives per-sport under the
    top-level ``sportSettings`` list, not on the flat athlete object — see
    docs/api-notes.md. Returns None if the key is missing, isn't a list, or no
    entry's ``types`` contains ``icu_type``.
    """
    settings = raw.get("sportSettings")
    if not isinstance(settings, list):
        return None
    for entry in settings:
        if isinstance(entry, dict) and icu_type in (entry.get("types") or []):
            return entry
    return None


def _pace_s_per_km(value: Any) -> float | None:
    """Convert a stored threshold pace (metres/second) to seconds/kilometre.

    UNVERIFIED against real data: no athlete on the recorded fixture has a run
    threshold pace set, so this conversion path has only been exercised with a
    synthetic payload in tests/test_icu.py. See docs/api-notes.md.
    """
    if not isinstance(value, (int, float)) or value <= 0:
        return None
    return 1000.0 / value


class IcuDataSource:
    def __init__(self, settings: Settings, timeout: float = 30.0) -> None:
        self._s = settings
        # Events in the last get_events() window that could not be parsed and
        # were skipped. Surfaced in the audit log so skipping stays visible.
        self.skipped_events = 0
        self._client = httpx.Client(
            base_url=settings.base_url,
            auth=("API_KEY", settings.api_key),
            timeout=timeout,
        )

    # ---- transport -------------------------------------------------
    def _request(self, method: str, path: str, **kw: Any) -> Any:
        try:
            r = self._client.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise IcuError(f"intervals.icu unreachable: {exc}") from exc
        if r.status_code == 401:
            raise IcuError(
                "intervals.icu rejected the credentials (401). The Basic-auth "
                "username must be the literal string API_KEY and the password "
                "your key from https://intervals.icu/settings."
            )
        if r.status_code >= 400:
            raise IcuError(f"intervals.icu returned {r.status_code} for {path}")
        if r.content:
            try:
                return r.json()
            except ValueError as exc:
                raise IcuError(f"intervals.icu returned malformed JSON for {path}: {exc}") from exc
        return None

    def _athlete_path(self, suffix: str) -> str:
        return f"/athlete/{self._s.athlete_id}{suffix}"

    # ---- reads -----------------------------------------------------
    def get_activities(self, oldest: date, newest: date) -> list[Activity]:
        raw = self._request(
            "GET", self._athlete_path("/activities"),
            params={"oldest": oldest.isoformat(), "newest": newest.isoformat()},
        ) or []
        return [self._parse_activity(a) for a in raw]

    def get_activities_raw(self, oldest: date, newest: date) -> list[dict[str, Any]]:
        """Activities as the API returns them, undecoded.

        For diagnostics only — ``coach doctor`` uses this to report which
        fields actually exist on real activities, which is a question
        ``get_activities`` cannot answer because ``_parse_activity``
        projects the payload onto ``Activity`` and discards the rest.

        Deliberately *not* on the ``TrainingDataSource`` protocol: the engine
        works in terms of ``coach.models`` types and must never grow a
        dependency on a platform's JSON shape. Only the diagnostic, which is
        about that shape, may look at this.
        """
        raw = self._request(
            "GET", self._athlete_path("/activities"),
            params={"oldest": oldest.isoformat(), "newest": newest.isoformat()},
        ) or []
        return [a for a in raw if isinstance(a, dict)]

    def get_events(self, oldest: date, newest: date) -> list[PlannedEvent]:
        """Planned events in the window, skipping any this client cannot parse.

        The window contains *everything* on the athlete's calendar — notes,
        races, and anything they created by hand — not just the workouts this
        system owns. A single one of those missing an ``id``, or carrying a
        date shape we do not understand, used to abort the entire weekly run,
        so one malformed athlete-owned event could block the job permanently.
        None of them are ledger-owned, so none of them affect the diff: they
        are irrelevant to the decision and must not be able to veto it.

        Skipping is *counted*, not silent: ``skipped_events`` holds the count
        from the most recent call and the agent surfaces it in the audit log,
        so a real schema change shows up as a suddenly large number rather
        than hiding as an empty calendar. Note the assignment below: the
        count is *replaced* per call, not accumulated. A caller that fetches
        more than one window in a run — ``coach.agent.run_weekly`` fetches
        the write window and last week — must read it after each call and sum,
        or it silently reports only the last window's skips.
        """
        raw = self._request(
            "GET", self._athlete_path("/events"),
            params={"oldest": oldest.isoformat(), "newest": newest.isoformat()},
        ) or []
        events: list[PlannedEvent] = []
        skipped = 0
        for e in raw:
            try:
                events.append(self._parse_event(e))
            except (IcuError, TypeError, AttributeError):
                skipped += 1
        self.skipped_events = skipped
        return events

    def get_zones(self) -> Zones:
        raw = self._request("GET", self._athlete_path("")) or {}
        ride = _sport_settings_entry(raw, "Ride")
        run = _sport_settings_entry(raw, "Run")
        max_hr = None
        if run is not None:
            max_hr = run.get("max_hr")
        if max_hr is None and ride is not None:
            max_hr = ride.get("max_hr")
        return Zones(
            ftp_w=ride.get("ftp") if ride is not None else None,
            threshold_pace_s_per_km=_pace_s_per_km(run.get("threshold_pace")) if run is not None else None,
            max_hr=max_hr,
            run_lthr=run.get("lthr") if run is not None else None,
        )

    def get_wellness(self, oldest: date, newest: date) -> list[WellnessEntry]:
        """Daily wellness records (HRV, resting HR, sleep, readiness, fatigue).

        Fields were verified against the live intervals.icu ``/wellness``
        endpoint: ``id`` (ISO date), ``restingHR``, ``hrv``, ``sleepSecs``,
        ``readiness``, ``fatigue``. Unparseable entries are skipped rather than
        aborting a weekly run.
        """
        raw = self._request(
            "GET", self._athlete_path("/wellness"),
            params={"oldest": oldest.isoformat(), "newest": newest.isoformat()},
        ) or []
        entries: list[WellnessEntry] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            try:
                day = _as_date(item.get("id"))
            except IcuError:
                continue
            rhr = item.get("restingHR")
            hrv = item.get("hrv")
            sleep_s = item.get("sleepSecs")
            readiness = item.get("readiness")
            fatigue = item.get("fatigue")
            entries.append(WellnessEntry(
                day=day,
                resting_hr=int(rhr) if isinstance(rhr, (int, float)) and rhr > 0 else None,
                hrv=float(hrv) if isinstance(hrv, (int, float)) and hrv > 0 else None,
                sleep_s=int(sleep_s) if isinstance(sleep_s, (int, float)) and sleep_s > 0 else None,
                readiness=float(readiness) if isinstance(readiness, (int, float)) else None,
                fatigue=int(fatigue) if isinstance(fatigue, (int, float)) else None,
            ))
        return entries

    # ---- writes ----------------------------------------------------
    def create_event(self, day: date, sport: Sport, name: str,
                     description: str, moving_time_s: int | None,
                     start_time: time | None = None) -> str:
        payload = self._event_payload(day, sport, name, description,
                                      moving_time_s, start_time)
        raw = self._request("POST", self._athlete_path("/events"), json=payload) or {}
        new_id = raw.get("id")
        if new_id is None:
            raise IcuError(f"create_event returned no id: {raw!r}")
        return str(new_id)

    def update_event(self, event_id: str, day: date, sport: Sport, name: str,
                     description: str, moving_time_s: int | None,
                     start_time: time | None = None) -> None:
        payload = self._event_payload(day, sport, name, description,
                                      moving_time_s, start_time)
        self._request("PUT", self._athlete_path(f"/events/{event_id}"), json=payload)

    def delete_event(self, event_id: str) -> None:
        self._request("DELETE", self._athlete_path(f"/events/{event_id}"))

    # ---- mapping ---------------------------------------------------
    @staticmethod
    def _event_payload(day: date, sport: Sport, name: str, description: str,
                       moving_time_s: int | None,
                       start_time: time | None = None) -> dict[str, Any]:
        at = (start_time or time(0, 0)).strftime("%H:%M:%S")
        payload: dict[str, Any] = {
            "category": "WORKOUT",
            "start_date_local": f"{day.isoformat()}T{at}",
            "type": sport.to_icu(),
            "name": name,
            "description": description,
        }
        if moving_time_s is not None:
            payload["moving_time"] = moving_time_s
        return payload

    @staticmethod
    def _parse_activity(d: dict[str, Any]) -> Activity:
        return Activity(
            id=str(_first(d, _ACTIVITY_KEYS["id"])),
            date=_as_date(_first(d, _ACTIVITY_KEYS["date"])),
            sport=Sport.from_icu(_first(d, _ACTIVITY_KEYS["type"])),
            moving_time_s=int(_first(d, _ACTIVITY_KEYS["moving_time"]) or 0),
            distance_m=_first(d, _ACTIVITY_KEYS["distance"]),
            training_load=_first(d, _ACTIVITY_KEYS["load"]),
            average_hr=_first(d, _ACTIVITY_KEYS["hr"]),
            average_power_w=_first(d, _ACTIVITY_KEYS["power"]),
        )

    @staticmethod
    def _parse_event(d: dict[str, Any]) -> PlannedEvent:
        if not isinstance(d, dict):
            raise IcuError(f"Event payload is not an object: {d!r}")
        event_id = d.get("id")
        if event_id is None:
            raise IcuError(f"Event payload missing required field 'id': {d!r}")
        raw_dt = _first(d, ("start_date_local", "start_date"))
        # Deliberately not a bare `datetime.fromisoformat` call: this must
        # raise IcuError, never a raw ValueError, for the same reason
        # `_as_date` does — get_events only catches (IcuError, TypeError,
        # AttributeError) per event, so an unwrapped ValueError here would
        # let one malformed athlete-owned event crash the entire weekly run
        # instead of being skipped and counted (see
        # test_an_event_with_an_unparseable_date_is_skipped_not_fatal).
        if not isinstance(raw_dt, str):
            raise IcuError(f"Unparseable date: {raw_dt!r}")
        try:
            parsed = datetime.fromisoformat(raw_dt.replace("Z", ""))
        except ValueError as exc:
            raise IcuError(f"Unparseable date: {raw_dt!r} ({exc})") from exc
        at = parsed.time()
        return PlannedEvent(
            id=str(event_id),
            date=parsed.date(),
            sport=Sport.from_icu(d.get("type")),
            name=d.get("name") or "",
            description=d.get("description") or "",
            moving_time_s=d.get("moving_time"),
            start_time=None if at == time(0, 0) else at,
        )
