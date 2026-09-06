from datetime import date, datetime, time

from coach.icsfeed import build_ics
from coach.models import PlannedEvent, Sport

NOW = datetime(2026, 9, 6, 12, 0, 0)


def ev(**kw) -> PlannedEvent:
    base = dict(id="1", date=date(2026, 9, 8), sport=Sport.RUN, name="Easy Run",
                description="Main\n- 45m 5:45-6:15/km Pace", moving_time_s=2700,
                start_time=time(7, 30))
    base.update(kw)
    return PlannedEvent(**base)


def test_produces_a_valid_calendar_envelope():
    out = build_ics([ev()], "Europe/Berlin", NOW)
    assert out.startswith("BEGIN:VCALENDAR\r\n")
    assert out.rstrip().endswith("END:VCALENDAR")
    assert "VERSION:2.0" in out
    assert "PRODID:" in out


def test_uses_crlf_line_endings_throughout():
    out = build_ics([ev()], "Europe/Berlin", NOW)
    assert "\r\n" in out
    bare = out.replace("\r\n", "")
    assert "\n" not in bare


def test_converts_local_time_to_utc():
    # 07:30 Berlin in September is CEST (UTC+2) -> 05:30Z
    out = build_ics([ev()], "Europe/Berlin", NOW)
    assert "DTSTART:20260908T053000Z" in out
    # 45 minutes later
    assert "DTEND:20260908T061500Z" in out


def test_handles_winter_time_correctly():
    # 07:30 Berlin in January is CET (UTC+1) -> 06:30Z
    out = build_ics([ev(date=date(2027, 1, 12))], "Europe/Berlin", NOW)
    assert "DTSTART:20270112T063000Z" in out


def test_an_event_without_a_time_becomes_all_day():
    out = build_ics([ev(start_time=None)], "Europe/Berlin", NOW)
    assert "DTSTART;VALUE=DATE:20260908" in out


def test_a_timed_event_with_no_moving_time_omits_dtend():
    # RFC 5545 requires DTEND to be strictly later than DTSTART for a
    # DATE-TIME value; with no known duration the correct move is to omit
    # DTEND entirely rather than emit DTEND == DTSTART.
    out = build_ics([ev(moving_time_s=None)], "Europe/Berlin", NOW)
    vevent = out.split("BEGIN:VEVENT", 1)[1]
    assert "DTSTART:" in vevent
    assert "DTEND:" not in vevent


def test_a_timed_event_with_zero_moving_time_omits_dtend():
    out = build_ics([ev(moving_time_s=0)], "Europe/Berlin", NOW)
    vevent = out.split("BEGIN:VEVENT", 1)[1]
    assert "DTSTART:" in vevent
    assert "DTEND:" not in vevent


def test_uid_is_stable_across_calls():
    a = build_ics([ev()], "Europe/Berlin", NOW)
    b = build_ics([ev()], "Europe/Berlin", datetime(2027, 1, 1, 0, 0, 0))
    uid_a = [l for l in a.split("\r\n") if l.startswith("UID:")][0]
    uid_b = [l for l in b.split("\r\n") if l.startswith("UID:")][0]
    assert uid_a == uid_b


def test_uids_differ_between_events():
    out = build_ics([ev(id="1"), ev(id="2", sport=Sport.BIKE, name="Ride")],
                    "Europe/Berlin", NOW)
    uids = [l for l in out.split("\r\n") if l.startswith("UID:")]
    assert len(uids) == 2 and uids[0] != uids[1]


def test_escapes_special_characters_in_text():
    out = build_ics([ev(name="Tempo; hard, fast\\now")], "Europe/Berlin", NOW)
    assert "\\;" in out and "\\," in out


def test_newlines_in_description_become_escaped_n():
    out = build_ics([ev()], "Europe/Berlin", NOW)
    assert "\\n" in out
    assert "DESCRIPTION:" in out


def test_long_lines_are_folded_at_75_octets():
    out = build_ics([ev(description="x" * 400)], "Europe/Berlin", NOW)
    for line in out.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75, f"unfolded line: {line[:90]}"


def test_folded_continuation_lines_start_with_a_space():
    out = build_ics([ev(description="y" * 400)], "Europe/Berlin", NOW)
    lines = out.split("\r\n")
    folded = [l for l in lines if l.startswith(" ")]
    assert folded, "nothing was folded"


def test_summary_includes_the_duration_suffix():
    out = build_ics([ev()], "Europe/Berlin", NOW)
    assert "SUMMARY:" in out
    summary = [l for l in out.split("\r\n") if l.startswith("SUMMARY:")][0]
    assert "Easy Run" in summary
    assert "(45 min)" in summary


def test_empty_event_list_still_produces_a_valid_calendar():
    out = build_ics([], "Europe/Berlin", NOW)
    assert "BEGIN:VCALENDAR" in out and "END:VCALENDAR" in out
    assert "BEGIN:VEVENT" not in out


def test_long_multibyte_utf8_lines_fold_on_character_boundaries():
    # Test with genuinely multi-byte UTF-8 characters: é (2 bytes) and → (3 bytes)
    # A long string that forces folding but must never split multi-byte characters
    long_desc = "é" * 50 + "→" * 50
    out = build_ics([ev(description=long_desc)], "Europe/Berlin", NOW)

    # 1. Every line must be at most 75 octets
    for line in out.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75, f"unfolded line exceeds 75 octets: {len(line.encode('utf-8'))} bytes"

    # 2. The output must round-trip: unfolding and re-decoding yields original text
    # RFC 5545 unfold rule: remove every "\r\n " sequence (CRLF followed by space)
    unfolded = out.replace("\r\n ", "")
    # Now decode and check that our long description appears intact
    assert long_desc in unfolded, "original multi-byte text lost or corrupted during fold/unfold"
