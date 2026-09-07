"""Coverage joins what this system planned to what the API returned.

The rule these tests pin down: only ledger-owned events inside the window
count as planned, matching is on ``(date, sport)``, and a slot with no
matching activity is *unaccounted for* — never "skipped", because the module
cannot tell a skipped session from an invisible one.
"""
from datetime import date

from coach.coverage import assess_coverage, describe
from coach.models import Activity, PlannedEvent, Sport
from coach.writer import Ledger

# A Monday-to-Sunday week, matching the window the agent passes.
START = date(2026, 8, 31)
END = date(2026, 9, 6)


def event(day: date, sport=Sport.BIKE, minutes=60, name="S", event_id="e1"):
    return PlannedEvent(id=event_id, date=day, sport=sport, name=name,
                        description="", moving_time_s=minutes * 60)


def activity(day: date, sport=Sport.BIKE, minutes=60, activity_id="a1"):
    return Activity(id=activity_id, date=day, sport=sport,
                    moving_time_s=minutes * 60, distance_m=None,
                    training_load=50, average_hr=140, average_power_w=200)


def owned(*ids: str) -> Ledger:
    return Ledger({i: START.isoformat() for i in ids})


def test_a_fully_covered_week_is_complete():
    r = assess_coverage([event(date(2026, 9, 1), event_id="e1"),
                         event(date(2026, 9, 3), event_id="e2")],
                        [activity(date(2026, 9, 1), activity_id="a1"),
                         activity(date(2026, 9, 3), activity_id="a2")],
                        owned("e1", "e2"), START, END)
    assert r.planned_count == 2
    assert r.seen_slots == 2
    assert r.complete
    assert r.unaccounted == ()


def test_a_fully_invisible_week_reports_every_slot_unaccounted():
    """The failure this module exists for: written sessions, no activities."""
    r = assess_coverage([event(date(2026, 9, 1), event_id="e1"),
                         event(date(2026, 9, 3), event_id="e2")],
                        [], owned("e1", "e2"), START, END)
    assert r.seen_slots == 0
    assert not r.complete
    assert len(r.unaccounted) == 2
    assert r.planned_s == 2 * 60 * 60
    assert r.seen_s == 0


def test_a_partially_covered_week_names_only_the_missing_slot():
    r = assess_coverage([event(date(2026, 9, 1), minutes=60, name="Ride", event_id="e1"),
                         event(date(2026, 9, 3), minutes=90, name="Turbo", event_id="e2")],
                        [activity(date(2026, 9, 1))], owned("e1", "e2"), START, END)
    assert r.seen_slots == 1
    assert [u.names for u in r.unaccounted] == [("Turbo",)]
    assert r.planned_s == 150 * 60
    assert r.seen_s == 60 * 60


def test_an_activity_in_an_unplanned_slot_is_not_coverage():
    """Riding something else does not account for the session that was planned."""
    r = assess_coverage([event(date(2026, 9, 1), event_id="e1")],
                        [activity(date(2026, 9, 2))], owned("e1"), START, END)
    assert r.seen_slots == 0
    assert r.unplanned_count == 1
    assert r.unplanned_s == 60 * 60


def test_a_different_sport_on_the_same_day_is_not_coverage():
    r = assess_coverage([event(date(2026, 9, 1), sport=Sport.BIKE, event_id="e1")],
                        [activity(date(2026, 9, 1), sport=Sport.RUN)],
                        owned("e1"), START, END)
    assert r.seen_slots == 0
    assert r.unplanned_count == 1


def test_two_activities_in_one_slot_do_not_raise_and_both_count():
    """A slot can legitimately hold more than one activity — a ride split in
    two by a dead battery, say. ``writer._index_by_slot`` raises on a duplicate
    slot; this must not, because the duplicate here is normal."""
    r = assess_coverage([event(date(2026, 9, 1), minutes=90, event_id="e1")],
                        [activity(date(2026, 9, 1), minutes=40, activity_id="a1"),
                         activity(date(2026, 9, 1), minutes=50, activity_id="a2")],
                        owned("e1"), START, END)
    assert r.rows[0].seen_count == 2
    assert r.seen_s == 90 * 60
    assert r.complete


def test_events_the_athlete_owns_are_ignored():
    """A race or a hand-made entry is not this system's to account for."""
    r = assess_coverage([event(date(2026, 9, 1), name="Their race", event_id="theirs")],
                        [], Ledger({}), START, END)
    assert r.rows == ()
    assert r.planned_count == 0
    assert r.complete


def test_events_and_activities_outside_the_window_are_ignored():
    r = assess_coverage([event(date(2026, 8, 30), event_id="e1"),
                         event(date(2026, 9, 7), event_id="e2")],
                        [activity(date(2026, 8, 30)), activity(date(2026, 9, 7))],
                        owned("e1", "e2"), START, END)
    assert r.rows == ()
    assert r.unplanned_count == 0


def test_an_empty_week_describes_itself_as_having_nothing_to_account_for():
    r = assess_coverage([], [], Ledger({}), START, END)
    assert r.complete
    text = "\n".join(describe(r))
    assert "nothing to account for" in text


def test_describe_refuses_to_say_why_a_session_is_missing():
    """The distinction the module cannot make must not be asserted in prose.

    Labelling an unaccounted-for session "missed" or "skipped" would state
    something no data here supports, and would send the athlete looking at
    their own compliance instead of at their sync. The per-slot line must
    therefore report only the observation — no activity — while the
    surrounding prose is free to name both readings precisely because it
    names them as indistinguishable.
    """
    r = assess_coverage([event(date(2026, 9, 1), name="Turbo", event_id="e1")],
                        [], owned("e1"), START, END)
    lines = describe(r)
    row = next(line for line in lines if "Turbo" in line)
    assert "no activity" in row
    assert "skipped" not in row.lower() and "missed" not in row.lower()

    # Whitespace-normalised: these assertions are about the wording, not about
    # where the prose happens to wrap for the terminal.
    text = " ".join(" ".join(lines).lower().split())
    assert "unaccounted for" in text
    assert "look identical" in text          # both readings, neither asserted
    assert "baseline is understated" in text
