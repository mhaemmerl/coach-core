"""Generate synthetic intervals.icu fixtures for the test suite.

Deliberately NOT recorded from a live account. The shapes below reproduce the
quirks observed in a real payload and documented in docs/api-notes.md:

* ``id`` is a string with an ``i`` prefix, not an int.
* ``start_date_local`` is a naive local wall-clock datetime (no offset, no Z).
* ``icu_average_watts`` exists only for ``type == "Ride"``; every other sport
  has it as None. There is no running-power field.
* ``distance`` is None for non-distance activities such as ``"Workout"``.
* ``icu_training_load`` is occasionally None.
* Zone data lives per-sport under the top-level ``sportSettings`` list, not on
  the flat athlete object.

Run:  python scripts/generate_fixtures.py
"""
from __future__ import annotations

import json
import random
from datetime import date, datetime, time, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures"

# Fixed so regeneration is reproducible and diffs stay reviewable.
SEED = 20260906
ANCHOR = date(2026, 9, 5)      # the "today" the fixtures are built around
DAYS = 120

_PATTERN = [
    ("Ride", 3600, 30000.0),
    ("Run", 2700, 8000.0),
    ("Ride", 5400, 45000.0),
    ("Workout", 2400, None),
    ("Run", 1800, 5000.0),
    ("Ride", 7200, 60000.0),
    ("Walk", 1800, 2000.0),
]


def build_activities(seed: int = SEED) -> list[dict]:
    rng = random.Random(seed)
    out: list[dict] = []
    for i in range(48):
        sport, base_time, base_dist = _PATTERN[i % len(_PATTERN)]
        day = ANCHOR - timedelta(days=(DAYS - 1) - i * 2)
        start = datetime.combine(day, time(rng.randint(6, 18), rng.randint(0, 59)))
        moving = base_time + rng.randint(-300, 300)
        out.append({
            "id": f"i{100000000 + i}",
            "start_date_local": start.isoformat(),
            "type": sport,
            "moving_time": moving,
            "elapsed_time": moving + rng.randint(0, 600),
            "distance": None if base_dist is None else round(base_dist + rng.randint(-2000, 2000), 1),
            # Null for exactly one activity, mirroring the real payload where
            # 1 of 58 had no training load.
            "icu_training_load": None if i == 11 else rng.randint(30, 140),
            "average_heartrate": rng.randint(120, 165),
            # Power only on rides. Never on Run/Walk/Workout.
            "icu_average_watts": rng.randint(150, 240) if sport == "Ride" else None,
            "average_cadence": rng.randint(70, 95),
        })
    return out


def build_athlete() -> dict:
    """A minimal athlete payload carrying only what ``get_zones`` reads.

    The real payload is large and mostly integration settings we never touch;
    including them would only add noise and risk leaking account detail.
    """
    return {
        "id": "i1",
        "sportSettings": [
            {"types": ["Ride", "VirtualRide", "GravelRide"],
             "ftp": 200, "max_hr": 190, "lthr": 160, "threshold_pace": None},
            {"types": ["Run", "VirtualRun", "TrailRun"],
             "ftp": None, "max_hr": 190, "lthr": 170, "threshold_pace": None},
        ],
    }


def build_events() -> list[dict]:
    """Empty, matching the recorded fixture: the parse path and its test both
    tolerate an empty list."""
    return []


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, payload in (
        ("activities.json", build_activities()),
        ("athlete.json", build_athlete()),
        ("events.json", build_events()),
    ):
        (OUT / name).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        print(f"wrote {OUT / name}")


if __name__ == "__main__":
    main()
