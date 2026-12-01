"""The streaker (#333): a victory lap after a win that makes a streak.

Right after the favourite wins its fifth game in a row (or more), a little person in the
favourite's jersey -- and nothing below it -- sprints across the bottom of the panel, arms up.
Right after a third loss in a row (or more) a mopey one shuffles across instead, head down.
Silly and not anatomically anything: a jersey hem, then bare legs.

Not a holiday: it has its own trigger (``ScoreboardApp``'s streak bookkeeping) and no setting.
It reuses the holiday fly-by's machinery, a ``Flyby`` (sprite rows plus a palette, drawn
clipped, ``align="bottom"`` along the bottom edge) -- built per pass, since the jersey takes
the favourite's colour and a ``Flyby``'s palette is fixed.
"""

from __future__ import annotations

from .holiday import Flyby, _outlined
from .teams import team_color, team_secondary_color

RGB = tuple[int, int, int]

HAPPY = "happy"
MOPEY = "mopey"
KINDS = (HAPPY, MOPEY)

SKIN = (255, 200, 150)
HAIR = (150, 90, 40)
EYE = (0, 0, 0)
#: Unlit LEDs. A jersey in the team's colour vanishes over that team's own logo (the lesson of
#: the Valentine's heart, the leprechaun and the bunny), and bare skin over a pale one; a black
#: outline cuts the figure out of whatever is behind it and is invisible on the dark panel.
OUTLINE = (0, 0, 0)
TEAR = (120, 190, 255)
WHITE = (255, 255, 255)

# Facing left, 9 wide. 'H' hair, 'S' skin, 'e' eye, 'J' jersey, 'T' its trim stripe. Nothing
# below the hem but skin: that is the joke, and the whole of it.
_HAPPY_TOP = (
    ".S.HHH.S.",
    ".S.eSS.S.",
    ".S.SSS.S.",
    ".S..S..S.",
    ".JJJJJJJ.",
    "..JJJJJ..",
    "..TTTTT..",
    "..JJJJJ..",
    "..JJJJJ..",
)
#: Two frames, the legs scissoring: apart, then together.
HAPPY_FRAMES = (
    (*_HAPPY_TOP, "...S.S...", "..S...S..", ".S.....S.", ".S.....S."),
    (*_HAPPY_TOP, "...S.S...", "...S.S...", "...S.S...", "..SS.SS.."),
)

# Slumped: head hung forward and low, arms dangling, a tear on the way down.
_MOPEY_TOP = (
    ".........",
    "..HHH....",
    "..eSS....",
    "..SSS....",
    ".JJJJJJ..",
    "SJJJJJJS.",
    "S.TTTT.S.",
    "S.JJJJ.S.",
    "S.JJJJ.S.",
)
MOPEY_FRAMES = (
    (
        *_MOPEY_TOP[:3],
        "..SSSb...",
        *_MOPEY_TOP[4:],
        "..S..S...",
        "..S..S...",
        "..S..S...",
        ".SS.SS...",
    ),
    (
        *_MOPEY_TOP[:3],
        "..SSS....",
        *_MOPEY_TOP[4:],
        "...S.S...",
        "...S.S...",
        "...S.S...",
        "..SS.SS..",
    ),
)

#: Pixels per second and seconds per frame. He sprints (the whole panel in about three and a
#: half seconds, bouncing); the mopey one trudges (about ten).
HAPPY_SPEED, HAPPY_FRAME_SECONDS = 38.0, 0.15
MOPEY_SPEED, MOPEY_FRAME_SECONDS = 13.0, 0.5
HAPPY_HOP_PIXELS, HAPPY_HOP_PERIOD = 2, 0.3


def jersey_colours(favourite: str) -> tuple[RGB, RGB]:
    """The jersey and its trim for ``favourite``: its primary colour and its secondary, or
    white when a team's two are the same."""
    jersey = team_color(favourite)
    trim = team_secondary_color(favourite)
    return jersey, WHITE if trim == jersey else trim


def streaker(kind: str, favourite: str) -> Flyby:
    """The streaker of ``kind`` in ``favourite``'s jersey, ready to ``draw``."""
    jersey, trim = jersey_colours(favourite)
    palette = (
        ("o", OUTLINE),
        ("H", HAIR),
        ("S", SKIN),
        ("e", EYE),
        ("J", jersey),
        ("T", trim),
        ("b", TEAR),
    )
    if kind == HAPPY:
        return Flyby(
            frames=tuple(_outlined(frame) for frame in HAPPY_FRAMES),
            palette=palette,
            speed=HAPPY_SPEED,
            frame_seconds=HAPPY_FRAME_SECONDS,
            align="bottom",
            hop_pixels=HAPPY_HOP_PIXELS,
            hop_period=HAPPY_HOP_PERIOD,
        )
    if kind == MOPEY:
        return Flyby(
            frames=tuple(_outlined(frame) for frame in MOPEY_FRAMES),
            palette=palette,
            speed=MOPEY_SPEED,
            frame_seconds=MOPEY_FRAME_SECONDS,
            align="bottom",
        )
    raise ValueError(f"unknown streaker {kind!r}")


def lap_seconds(kind: str, panel_width: int) -> float:
    """How long a lap across a ``panel_width`` panel takes, off one edge to the other."""
    mover = streaker(kind, "")
    return (panel_width + mover.width) / mover.speed
