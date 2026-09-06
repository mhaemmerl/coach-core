from __future__ import annotations

from coach.models import Block, Session, Step


def format_duration(seconds: int) -> str:
    """Render seconds in intervals.icu's h/m/s notation, omitting zero units."""
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    parts = []
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if secs or not parts:
        parts.append(f"{secs}s")
    return "".join(parts)


def _format_step(step: Step) -> str:
    """Render one step. ``duration_s`` is always the amount the device executes.

    This module used to render ``distance_m`` *instead of* the duration
    whenever both were set, which broke the chain the whole design rests on:
    the validator bounds the week on ``duration_s`` (weekly ramp, long-run
    cap, daily availability), so a distance-only step handed the device a
    number no guardrail had ever checked — a long run validated as 90 minutes
    and executed as 16 km. The prompt actively teaches setting both, so this
    applied to essentially every marathon week.

    The step line therefore carries only the bounded quantity, in exactly the
    ``- <duration> <target> [<cadence>rpm]`` form already proven against the
    real hub. The distance is not discarded: it is summarised by
    ``_distance_note`` in the trailing free-text block, which intervals.icu
    treats as prose rather than as a step. Keeping it off the step line means
    a distance can never be re-parsed as a competing target for the step.
    """
    bits = ["-", format_duration(step.duration_s or 0), step.target]
    if step.cadence is not None:
        bits.append(f"{step.cadence}rpm")
    return " ".join(bits)


def _format_block(block: Block) -> str:
    lines = [block.label]
    if block.repeat > 1:
        lines.append(f"{block.repeat}x")
    lines.extend(_format_step(s) for s in block.steps)
    return "\n".join(lines)


def _distance_note(session: Session) -> str:
    """Summarise any distance targets as prose, or "" when there are none.

    ``distance_m`` is supplementary context for the athlete, never the
    executed target (see ``_format_step``). It is surfaced here, in the same
    trailing free-text region as ``notes``, so the information survives
    without competing with the duration the validator bounded.

    Each step's ``distance_m`` is multiplied by its block's ``repeat``, the
    same way ``Session.duration_s`` multiplies each step's ``duration_s``
    (see ``Block.duration_s`` in ``models.py``) — a repeated block executes
    its steps ``repeat`` times, so a distance summary that ignored ``repeat``
    would understate the work by that same factor.
    """
    total_m = sum(b.repeat * s.distance_m for b in session.blocks for s in b.steps
                  if s.distance_m is not None)
    if not total_m:
        return ""
    return f"Distance guide: about {total_m / 1000:g} km."


def compile_session(session: Session) -> str:
    """Render a session as intervals.icu workout text."""
    body = "\n\n".join(_format_block(b) for b in session.blocks)
    for trailer in (_distance_note(session), session.notes):
        if trailer:
            body = f"{body}\n\n{trailer}"
    return body
