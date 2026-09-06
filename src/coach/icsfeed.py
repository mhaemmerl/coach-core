"""Render planned events as RFC 5545 iCalendar.

Pure: no I/O, no clock. This is the ONLY place in the codebase where a
timezone exists — local wall-clock times from the domain are converted to UTC
here and emitted as ``...Z`` timestamps, which every calendar client
interprets correctly without a VTIMEZONE block.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from typing import Sequence
from zoneinfo import ZoneInfo

from coach.models import PlannedEvent

PRODID = "-//coach//training planner//EN"
_MAX_OCTETS = 75


def build_ics(events: Sequence[PlannedEvent], tz: str, now: datetime) -> str:
    """Render events as an iCalendar document.

    ``now`` supplies DTSTAMP and is injected so the output is deterministic
    under test.
    """
    zone = ZoneInfo(tz)
    stamp = _utc(now, zone)
    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Training",
    ]
    for e in events:
        lines.extend(_vevent(e, zone, stamp))
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"


def _vevent(e: PlannedEvent, zone: ZoneInfo, stamp: str) -> list[str]:
    out = ["BEGIN:VEVENT", f"UID:{_uid(e)}", f"DTSTAMP:{stamp}"]
    if e.start_time is None:
        out.append(f"DTSTART;VALUE=DATE:{e.date.strftime('%Y%m%d')}")
        out.append(f"DTEND;VALUE=DATE:{(e.date + timedelta(days=1)).strftime('%Y%m%d')}")
    else:
        start = datetime.combine(e.date, e.start_time)
        out.append(f"DTSTART:{_utc(start, zone)}")
        # RFC 5545 3.6.1 requires DTEND to be strictly later than DTSTART
        # for a DATE-TIME value. With no (or zero) moving_time we don't know
        # a real duration, so omit DTEND rather than emit DTEND == DTSTART,
        # which strict importers (the whole reason the .ics fallback exists)
        # can reject outright.
        if e.moving_time_s:
            end = start + timedelta(seconds=e.moving_time_s)
            out.append(f"DTEND:{_utc(end, zone)}")
    minutes = (e.moving_time_s or 0) // 60
    summary = f"{e.name} ({minutes} min)" if minutes else e.name
    out.append(f"SUMMARY:{_escape(summary)}")
    if e.description:
        out.append(f"DESCRIPTION:{_escape(e.description)}")
    out.append("TRANSP:OPAQUE")
    out.append("END:VEVENT")
    return out


def _uid(e: PlannedEvent) -> str:
    seed = f"{e.id}|{e.date.isoformat()}|{e.sport.value}"
    return f"{hashlib.sha1(seed.encode()).hexdigest()}@coach.local"


def _utc(naive_local: datetime, zone: ZoneInfo) -> str:
    aware = naive_local.replace(tzinfo=zone)
    return aware.astimezone(ZoneInfo("UTC")).strftime("%Y%m%dT%H%M%SZ")


def _escape(text: str) -> str:
    return (text.replace("\\", "\\\\")
                .replace(";", "\\;")
                .replace(",", "\\,")
                .replace("\r\n", "\\n")
                .replace("\n", "\\n"))


def _fold(line: str) -> str:
    """Fold to 75 octets per RFC 5545, breaking on UTF-8 character boundaries."""
    raw = line.encode("utf-8")
    if len(raw) <= _MAX_OCTETS:
        return line
    chunks: list[str] = []
    current = b""
    for ch in line:
        enc = ch.encode("utf-8")
        limit = _MAX_OCTETS if not chunks else _MAX_OCTETS - 1
        if len(current) + len(enc) > limit:
            chunks.append(current.decode("utf-8"))
            current = b""
        current += enc
    if current:
        chunks.append(current.decode("utf-8"))
    return "\r\n ".join(chunks)
