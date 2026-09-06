from datetime import date
from coach.compiler import compile_session, format_duration
from coach.models import Block, Intensity, Session, Sport, Step


def s(**kw):
    kw.setdefault("distance_m", None)
    kw.setdefault("cadence", None)
    kw.setdefault("duration_s", None)
    return Step(**kw)


def test_format_duration_uses_intervals_icu_units():
    assert format_duration(45) == "45s"
    assert format_duration(600) == "10m"
    assert format_duration(330) == "5m30s"
    assert format_duration(3600) == "1h"
    assert format_duration(5400) == "1h30m"


def test_compiles_a_full_threshold_bike_session():
    session = Session(
        date=date(2026, 9, 8), sport=Sport.BIKE, name="Threshold 4x8",
        intensity=Intensity.THRESHOLD,
        blocks=(
            Block("Warmup", 1, (s(duration_s=900, target="60-70%"),)),
            Block("Main", 4, (s(duration_s=480, target="95-105%", cadence=90),
                              s(duration_s=240, target="55%"))),
            Block("Cooldown", 1, (s(duration_s=600, target="55%"),)),
        ),
        notes="",
    )
    assert compile_session(session) == (
        "Warmup\n"
        "- 15m 60-70%\n"
        "\n"
        "Main\n"
        "4x\n"
        "- 8m 95-105% 90rpm\n"
        "- 4m 55%\n"
        "\n"
        "Cooldown\n"
        "- 10m 55%"
    )


def test_single_repeat_block_omits_the_repeat_line():
    session = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Easy",
                      intensity=Intensity.ENDURANCE,
                      blocks=(Block("Main", 1, (s(duration_s=2700, target="65-75%"),)),),
                      notes="")
    assert "1x" not in compile_session(session)


def test_a_step_with_a_distance_still_emits_the_validated_duration():
    """The validator bounds the week on duration_s (weekly ramp, long-run cap,
    availability). The compiler used to render the distance *instead of* the
    duration whenever both were set — and the prompt actively teaches setting
    both — so in essentially every marathon week the long run was validated as
    90 minutes and executed as 16 km, a number no guardrail had checked.
    The duration is now the target; the distance rides along as context."""
    session = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Long",
                      intensity=Intensity.LONG,
                      blocks=(Block("Main", 1,
                                    (s(duration_s=5400, distance_m=16000, target="70%"),)),),
                      notes="")
    out = compile_session(session)
    # The step line is exactly the duration form already proven against the
    # real hub; the distance is prose in the trailing block, where it cannot
    # be re-parsed as a competing target for the step.
    assert out.splitlines()[1] == "- 1h30m 70%"
    assert "16 km" in out


def test_a_distance_never_displaces_the_duration_target():
    duration_only = Session(
        date=date(2026, 9, 8), sport=Sport.RUN, name="Long", intensity=Intensity.LONG,
        blocks=(Block("Main", 1, (s(duration_s=5400, target="70%"),)),), notes="")
    with_distance = Session(
        date=date(2026, 9, 8), sport=Sport.RUN, name="Long", intensity=Intensity.LONG,
        blocks=(Block("Main", 1, (s(duration_s=5400, distance_m=16000, target="70%"),)),),
        notes="")
    # Adding a distance must only ever *append* context, never change the
    # amount the device is told to execute.
    assert compile_session(with_distance).startswith(compile_session(duration_only))
    assert compile_session(duration_only) == "Main\n- 1h30m 70%"


def test_distance_and_cadence_both_render_on_the_step_line():
    session = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Long",
                      intensity=Intensity.LONG,
                      blocks=(Block("Main", 1,
                                    (s(duration_s=1800, distance_m=6500,
                                       target="70%", cadence=180),)),),
                      notes="")
    assert compile_session(session) == (
        "Main\n- 30m 70% 180rpm\n\nDistance guide: about 6.5 km.")


def test_notes_are_appended_as_a_trailing_comment_block():
    session = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Easy",
                      intensity=Intensity.ENDURANCE,
                      blocks=(Block("Main", 1, (s(duration_s=1800, target="65%"),)),),
                      notes="Keep it truly easy, legs are cooked from Saturday.")
    out = compile_session(session)
    assert out.endswith("Keep it truly easy, legs are cooked from Saturday.")
    assert "\n\n" in out


def test_a_session_with_no_distances_gets_no_distance_note():
    session = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Easy",
                      intensity=Intensity.ENDURANCE,
                      blocks=(Block("Main", 1, (s(duration_s=1800, target="65%"),)),),
                      notes="")
    assert compile_session(session) == "Main\n- 30m 65%"


def test_distances_across_blocks_are_summed_in_the_note():
    session = Session(
        date=date(2026, 9, 8), sport=Sport.RUN, name="Long", intensity=Intensity.LONG,
        blocks=(Block("Warmup", 1, (s(duration_s=600, distance_m=2000, target="60%"),)),
                Block("Main", 1, (s(duration_s=3600, distance_m=12000, target="70%"),))),
        notes="")
    assert "about 14 km" in compile_session(session)


def test_distance_note_multiplies_by_the_blocks_repeat():
    """A repeated block executes its steps `repeat` times — `Session.duration_s`
    already accounts for this (`Block.duration_s` multiplies by `repeat`) — so
    the distance note must sum `repeat * distance_m`, not `distance_m` alone.
    4 x (8 min, 1600 m) is 6.4 km of work, not 1.6 km."""
    session = Session(date=date(2026, 9, 8), sport=Sport.RUN, name="Intervals",
                      intensity=Intensity.THRESHOLD,
                      blocks=(Block("Main", 4,
                                    (s(duration_s=480, distance_m=1600, target="95%"),)),),
                      notes="")
    out = compile_session(session)
    assert out == (
        "Main\n"
        "4x\n"
        "- 8m 95%\n"
        "\n"
        "Distance guide: about 6.4 km."
    )


def test_the_distance_note_precedes_the_athletes_own_notes():
    session = Session(
        date=date(2026, 9, 8), sport=Sport.RUN, name="Long", intensity=Intensity.LONG,
        blocks=(Block("Main", 1, (s(duration_s=3600, distance_m=12000, target="70%"),)),),
        notes="Fuel every 30 minutes.")
    out = compile_session(session)
    assert out.index("Distance guide") < out.index("Fuel every 30 minutes.")
    assert out.endswith("Fuel every 30 minutes.")
