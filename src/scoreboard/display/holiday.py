"""Seasonal holiday decorations drawn over the normal scenes (#236, #237).

An overlay, not a scene: ``ScoreboardApp.draw_scene()`` draws whatever scene
is up, then hands the canvas here before swapping it, so no individual scene
needs to know holidays exist. Each holiday turns itself on only inside its
own date window; the owner only ticks which ones they want (``[holiday]``
``themes``), never dates.

Everything draws through ``SetPixel`` (CLAUDE.md's one-code-path rule), and
every animated position is a pure function of the monotonic time passed in,
so a test can freeze a fly-by mid-crossing and snapshot it like any scene.
"""

from __future__ import annotations

import dataclasses
import math
import random
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from .teams import TEAM_COLORS
from .teams import team_color as hockey_team_color
from .teams import team_secondary_color as hockey_team_secondary_color

RGB = tuple[int, int, int]

#: Whose team colours the decorations use (#430): hockey's by default; football mode draws its in
#: ``use_sport("football")``, so a team-coloured egg or ornament takes the football table instead of
#: looking a football abbreviation up in the hockey one.
_SPORT: ContextVar[str] = ContextVar("holiday_sport", default="hockey")


@contextmanager
def use_sport(sport: str) -> Iterator[None]:
    """Draw the decorations in ``sport``'s team colours (``hockey`` or ``football``)."""
    token = _SPORT.set(sport)
    try:
        yield
    finally:
        _SPORT.reset(token)


def team_color(abbrev: str) -> RGB:
    if _SPORT.get() == "football":
        from ..football.teams import team_color as football_color

        return football_color(abbrev)
    return hockey_team_color(abbrev)


def team_secondary_color(abbrev: str) -> RGB:
    if _SPORT.get() == "football":
        from ..football.teams import team_secondary_color as football_secondary

        return football_secondary(abbrev)
    return hockey_team_secondary_color(abbrev)


def team_codes() -> tuple[str, ...]:
    """Every team abbreviation of the current sport."""
    if _SPORT.get() == "football":
        from ..football.teams import TEAMS

        return tuple(TEAMS)
    return tuple(TEAM_COLORS)


#: The scoring moments and the Wi-Fi setup screens stay clean: a ghost
#: crossing "GOAL" or a QR code someone is trying to scan helps nobody.
NO_OVERLAY_SCENES = frozenset(
    {
        "goal",
        "goal_detail",
        "three_stars",
        "penalty",
        "blowout",
        "ap_setup",
        "wifi_join",
        "fb_upset",
        "fb_champion",
        "score_news",
    }
)
#: Idle scenes with empty corners for a holiday's static decoration. Not
#: countdown/preview: their 32px logos fill both edges, same reason the
#: game scene gets none.
CORNER_SCENES = frozenset({"clock", "no_games"})
#: Gap between a corner decoration and the panel edge.
CORNER_INSET = 4


@dataclass(frozen=True, slots=True)
class Drop:
    """A small sprite a fly-by leaves behind on the bottom edge."""

    rows: tuple[str, ...]
    palette: tuple[tuple[str, RGB], ...]


@dataclass(frozen=True, slots=True)
class Flyby:
    """Something that crosses the panel right to left now and then."""

    #: Animation frames, cycled every ``frame_seconds``. Every frame the same size.
    frames: tuple[tuple[str, ...], ...]
    #: Sprite character -> colour, as pairs so the dataclass stays hashable.
    palette: tuple[tuple[str, RGB], ...]
    #: Pixels per second.
    speed: float
    frame_seconds: float
    #: Vertical bob amplitude (px) and period (s); 0 for something walking.
    bob_pixels: float = 0.0
    bob_period: float = 1.0
    #: "middle" floats through the centre; "bottom" walks along the bottom edge.
    align: str = "middle"
    #: Bounding instead of walking (Easter's bunny, #250): with "bottom",
    #: each ``hop_period`` seconds is one arc up to ``hop_pixels`` and down.
    hop_pixels: int = 0
    hop_period: float = 0.6
    #: Things left on the ground behind it (Santa's presents, #240): one
    #: dropped every ``drop_spacing`` px travelled, from sprite column
    #: ``drop_column``, cycling through ``drops``. They stay put until the
    #: pass ends, ``linger_seconds`` after the sprite itself has left.
    drops: tuple[Drop, ...] = ()
    drop_spacing: int = 0
    drop_column: int = 0
    linger_seconds: float = 0.0
    #: The reverse: the same items lie on the ground from the start, at the
    #: same spots, and each vanishes as ``drop_column`` reaches it (the
    #: leprechaun's coins, #249 -- dropped behind a walker at ground level,
    #: they read as something else entirely). ``sparkle`` flashes where one
    #: was just collected.
    collects: bool = False
    sparkle: RGB | None = None

    @property
    def width(self) -> int:
        return len(self.frames[0][0])

    @property
    def height(self) -> int:
        return len(self.frames[0])

    def draw(
        self, canvas: Any, elapsed: float, width: int, height: int, day: date | None = None
    ) -> bool:
        """Draw the pass ``elapsed`` seconds in; False once it's over."""
        travelled = round(elapsed * self.speed)
        x = width - travelled
        if x + self.width + round(self.linger_seconds * self.speed) <= 0:
            return False
        if self.drops:
            self._draw_drops(canvas, travelled, width, height, sparkles=False)
        if self.align == "bottom":
            arc = abs(math.sin(math.pi * elapsed / self.hop_period)) if self.hop_pixels else 0.0
            y = height - self.height - round(self.hop_pixels * arc)
        else:
            bob = self.bob_pixels * math.sin(2 * math.pi * elapsed / self.bob_period)
            y = (height - self.height) // 2 + round(bob)
        frame = self.frames[int(elapsed / self.frame_seconds) % len(self.frames)]
        draw_sprite(canvas, frame, dict(self.palette), x, y, width, height)
        if self.collects and self.sparkle:
            # Over the sprite, not under it: the pickup happens at its feet.
            self._draw_drops(canvas, travelled, width, height, sparkles=True)
        return True

    def _draw_drops(
        self, canvas: Any, travelled: int, width: int, height: int, *, sparkles: bool
    ) -> None:
        """The items on the ground, as a pure function of distance travelled.

        Item ``i`` belongs at the x ``drop_column`` is at once ``(i + 1) *
        drop_spacing`` px are covered (only while that's on-panel). Dropping:
        it appears from then on. Collecting: it's there until then, and
        sparkles for a moment as it's taken.
        """
        sparkle_px = round(self.speed * SPARKLE_SECONDS)
        i = 0
        while (distance := (i + 1) * self.drop_spacing) <= width + self.drop_column:
            drop = self.drops[i % len(self.drops)]
            drop_w, drop_h = len(drop.rows[0]), len(drop.rows)
            drop_x = width - distance + self.drop_column
            i += 1
            if not 0 <= drop_x <= width - drop_w:
                continue
            reached = travelled >= distance
            if not sparkles and reached != self.collects:
                y = height - drop_h
                draw_sprite(canvas, drop.rows, dict(drop.palette), drop_x, y, width, height)
            elif sparkles and reached and travelled - distance < sparkle_px:
                cx, cy = drop_x + drop_w // 2, height - drop_h // 2 - 1
                for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (0, -2), (0, 2)):
                    _set(canvas, cx + dx, cy + dy, self.sparkle, width, height)


#: How long a collected item's sparkle lasts.
SPARKLE_SECONDS = 0.3


@dataclass(frozen=True, slots=True)
class Rocket:
    """One firework: launched ``launch`` seconds into the show from ``x``
    (a fraction of the panel width), bursting at row ``burst_y``."""

    launch: float
    x: float
    burst_y: int
    colour: RGB


@dataclass(frozen=True, slots=True)
class Fireworks:
    """A short show instead of a crossing sprite (New Year's, #241).

    Same contract as Flyby.draw -- a pure function of seconds since the show
    started, False once it's over -- so the overlay schedules it the same
    way and the fast loop runs only while it does.
    """

    rockets: tuple[Rocket, ...]
    #: Seconds from the ground to the burst.
    rise_seconds: float = 0.7
    #: Seconds from burst to the last spark fading out.
    burst_seconds: float = 1.6
    sparks: int = 12
    radius: float = 8.0

    @property
    def duration(self) -> float:
        return max(r.launch for r in self.rockets) + self.rise_seconds + self.burst_seconds

    def draw(
        self, canvas: Any, elapsed: float, width: int, height: int, day: date | None = None
    ) -> bool:
        if elapsed > self.duration:
            return False
        for rocket in self.rockets:
            t = elapsed - rocket.launch
            if t < 0:
                continue
            x = round(rocket.x * (width - 1))
            if t < self.rise_seconds:
                # A spark climbing from the bottom, with a dimmer one below it.
                y = round(height - 1 - (height - 1 - rocket.burst_y) * t / self.rise_seconds)
                _set(canvas, x, y, ROCKET_TRAIL_HEAD, width, height)
                _set(canvas, x, y + 1, ROCKET_TRAIL, width, height)
                continue
            p = (t - self.rise_seconds) / self.burst_seconds
            # Bright for most of the burst, then a quick fade -- and gone
            # before it's dim enough to read as a dark hole over a logo
            # (a linear fade did exactly that in a rendered preview).
            fade = 1 - p**3
            if p > 1 or fade < MIN_SPARK_FADE:
                continue
            # Ease-out expansion, sagging a little at the end.
            r = self.radius * (1 - (1 - p) ** 2)
            sag = round(2 * p * p)
            outer = _scale(rocket.colour, fade)
            inner = _scale(_tint(rocket.colour), fade)
            for ring_r, colour, count in (
                (r, outer, self.sparks),
                (r * 0.55, inner, self.sparks // 2),
            ):
                for k in range(count):
                    angle = 2 * math.pi * k / count + (math.pi / count if colour is inner else 0)
                    sx = x + round(ring_r * math.cos(angle))
                    sy = rocket.burst_y + round(ring_r * math.sin(angle)) + sag
                    _set(canvas, sx, sy, colour, width, height)
        return True


#: Below this a fading spark is dropped rather than drawn dark.
MIN_SPARK_FADE = 0.35


def _scale(colour: RGB, k: float) -> RGB:
    return (round(colour[0] * k), round(colour[1] * k), round(colour[2] * k))


def _tint(colour: RGB) -> RGB:
    """Halfway to white: the inner ring, so a burst reads as more than an outline."""
    return (
        (colour[0] + 255) // 2,
        (colour[1] + 255) // 2,
        (colour[2] + 255) // 2,
    )


def _set(canvas: Any, x: int, y: int, colour: RGB, width: int, height: int) -> None:
    if 0 <= x < width and 0 <= y < height:
        canvas.SetPixel(x, y, *colour)


@dataclass(frozen=True, slots=True)
class Popup:
    """Something that pops up out of a hole and back down (Groundhog Day, #247).

    Same draw contract as Flyby and Fireworks. Unlike them it uses ``day``:
    whether it "sees its shadow" is decided once per year (seeded by it), so
    it's the same all day, varies year to year, and stays deterministic.
    The script, in seconds: rise, look left and right, then either startle
    at its shadow and duck fast, or keep looking a while and sink slowly.
    """

    #: Looking left, looking right, startled. All the same size.
    frames: tuple[tuple[str, ...], ...]
    palette: tuple[tuple[str, RGB], ...]
    shadow_colour: RGB
    mound: tuple[str, ...]
    mound_colour: RGB
    rise_seconds: float = 0.6
    look_seconds: float = 2.4
    startle_seconds: float = 0.8
    duck_seconds: float = 0.25
    stay_seconds: float = 1.6
    sink_seconds: float = 0.9
    #: The empty hole stays this long after it's gone back down.
    linger_seconds: float = 0.5

    def sees_shadow(self, day: date | None) -> bool:
        return random.Random((day.year if day else 0) * 7919).random() < 0.5

    def duration(self, shadow: bool) -> float:
        tail = (
            self.startle_seconds + self.duck_seconds
            if shadow
            else self.stay_seconds + self.sink_seconds
        )
        return self.rise_seconds + self.look_seconds + tail + self.linger_seconds

    def draw(
        self, canvas: Any, elapsed: float, width: int, height: int, day: date | None = None
    ) -> bool:
        shadow = self.sees_shadow(day)
        if elapsed > self.duration(shadow):
            return False
        sprite_h, sprite_w = len(self.frames[0]), len(self.frames[0][0])
        mound_w = len(self.mound[0])
        ground = height - len(self.mound)
        x = (width - sprite_w) // 2
        # How far up it is (0 = hidden, 1 = fully out), and which face.
        t = elapsed - self.rise_seconds
        frame, up, startled = self.frames[0], min(1.0, elapsed / self.rise_seconds), False
        if t >= 0:
            frame = self.frames[int(t / 0.5) % 2]
            t -= self.look_seconds
            if t >= 0 and shadow:
                startled = t < self.startle_seconds + self.duck_seconds
                frame = self.frames[2]
                t -= self.startle_seconds
                up = 1.0 if t < 0 else max(0.0, 1 - t / self.duck_seconds)
            elif t >= 0:
                t -= self.stay_seconds
                up = 1.0 if t < 0 else max(0.0, 1 - t / self.sink_seconds)
        shown = round(sprite_h * up)
        top = ground - shown
        if startled and up == 1.0:
            # The shadow: its own silhouette, flat dark, just beside it.
            silhouette = {ch: self.shadow_colour for row in frame for ch in row if ch != "."}
            draw_sprite(canvas, frame, silhouette, x + sprite_w + 1, top, width, ground)
        # Clipped at the ground line, so it rises out of the hole rather
        # than sliding up in front of it.
        draw_sprite(canvas, frame[:shown], dict(self.palette), x, top, width, ground)
        mound_x = x + (sprite_w - mound_w) // 2
        draw_sprite(canvas, self.mound, {"D": self.mound_colour}, mound_x, ground, width, height)
        return True


@dataclass(frozen=True, slots=True)
class Holiday:
    name: str
    #: Human-readable, for the admin page's checkbox list (#238).
    label: str
    #: When it shows, in words, next to its admin-page checkbox (#238). Text
    #: rather than derived from is_active: Thanksgiving's window (#239) is
    #: computed per year and has no fixed dates to print.
    window: str
    is_active: Callable[[date], bool]
    #: What crosses (or, for New Year's, bursts over) the board now and then.
    flyby: Flyby | Fireworks | Popup
    #: Draws the static decoration on CORNER_SCENES: (canvas, now, width,
    #: height, local date, favourite team) -- the date matters to Groundhog
    #: Day (#247), the favourite to Easter's team-coloured eggs (#250).
    corners: Callable[[Any, float, int, int, date | None, str], None]
    #: Ticked when [holiday] themes isn't set. False for a holiday most
    #: boards wouldn't want unasked (Canadian Thanksgiving on a US board).
    default_on: bool = True
    #: Which wins when two ticked windows overlap: the higher number.
    priority: int = 0


def _between(start: tuple[int, int], end: tuple[int, int]) -> Callable[[date], bool]:
    """Inclusive (month, day) window inside a single calendar year."""

    def check(day: date) -> bool:
        return start <= (day.month, day.day) <= end

    return check


def nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The ``n``th ``weekday`` (Monday = 0) of a month, e.g. 4th Thursday of November."""
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def easter_sunday(year: int) -> date:
    """Western (Gregorian) Easter: the anonymous Gregorian algorithm."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = divmod(b, 4)
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    weekday = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * weekday) // 451
    month, day = divmod(h + weekday - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _easter_week(day: date) -> bool:
    """The 7 days up to and including Easter Sunday (#250).

    Easter falls Mar 22-Apr 25, so in the rare year it's Mar 22 or 23 this
    week reaches back into St. Patrick's (Mar 14-17); registry order breaks
    that tie, and St. Patrick's comes first.
    """
    sunday = easter_sunday(day.year)
    return sunday - timedelta(days=6) <= day <= sunday


def _us_thanksgiving_run(day: date) -> bool:
    """Nov 1 through the 4th Thursday of November (#239, widened from a week)."""
    return day.month == 11 and day <= nth_weekday(day.year, 11, 3, 4)


def _ca_thanksgiving_weekend(day: date) -> bool:
    """Friday through the 2nd Monday of October -- the long weekend (#239).

    Deliberately short: it sits inside Halloween's window and wins over it
    there (see HOLIDAYS), so every extra day here is a day less of Halloween.
    """
    monday = nth_weekday(day.year, 10, 0, 2)
    return monday - timedelta(days=3) <= day <= monday


# -- Halloween (#237) ----------------------------------------------------------

GHOST_BODY = (235, 235, 255)
EYE = (0, 0, 0)
# The face has to stand out from the shell even at the flicker's dim end:
# a first try at (255, 100, 0) shell / (255, 150, 0) dim glow read as a
# plain orange ball in a rendered preview.
PUMPKIN = (200, 60, 0)
STEM = (0, 150, 0)
GLOW_BRIGHT = (255, 235, 60)
GLOW_DIM = (255, 190, 0)

# '#' body, 'o' eye. Two frames that differ only in the hem, so the ghost
# wiggles as it floats. Faces left, the way it travels.
_GHOST_TOP = (
    "...####...",
    ".########.",
    "##########",
    "#oo##oo###",
    "#oo##oo###",
    "##########",
    "##########",
    "##########",
    "##########",
    "##########",
)
GHOST_FRAMES = (
    (*_GHOST_TOP, "##########", "#.##.##.##"),
    (*_GHOST_TOP, "##########", "##.##.##.#"),
)
GHOST = Flyby(
    frames=GHOST_FRAMES,
    palette=(("#", GHOST_BODY), ("o", EYE)),
    # ~7s to cross 128px: slow enough to read as floating.
    speed=20.0,
    frame_seconds=0.25,
    bob_pixels=1.5,
    bob_period=1.6,
)
GHOST_WIDTH = GHOST.width
GHOST_HEIGHT = GHOST.height
#: The ghost's speed, kept under its original name for the tests.
FLYBY_SPEED = GHOST.speed

# 'O' pumpkin, 'G' stem, 'Y' the carved face (lit from inside).
PUMPKIN_SPRITE = (
    ".....G.....",
    "....GG.....",
    "..OOOOOOO..",
    ".OOOOOOOOO.",
    "OOYOOOOOYOO",
    "OYYYOOOYYYO",
    "OOOOOYOOOOO",
    "OYYYYYYYYYO",
    ".OOYOYOYOO.",
    "..OOOOOOO..",
)
PUMPKIN_WIDTH = len(PUMPKIN_SPRITE[0])
PUMPKIN_HEIGHT = len(PUMPKIN_SPRITE)


def _draw_pumpkins(
    canvas: Any, now: float, width: int, height: int, day: date | None = None, favourite: str = ""
) -> None:
    # Candle flicker: mostly bright, briefly dim, the two pumpkins out of
    # step so it doesn't read as one blinking light.
    y = (height - PUMPKIN_HEIGHT) // 2
    for x, phase in ((CORNER_INSET, 0), (width - PUMPKIN_WIDTH - CORNER_INSET, 1)):
        glow = GLOW_DIM if (int(now * 2) + phase) % 3 == 0 else GLOW_BRIGHT
        palette = {"O": PUMPKIN, "G": STEM, "Y": glow}
        draw_sprite(canvas, PUMPKIN_SPRITE, palette, x, y, width, height)


# -- Thanksgiving (#239) -------------------------------------------------------

FEATHER_RED = (210, 30, 0)
FEATHER_ORANGE = (255, 110, 0)
FEATHER_GOLD = (255, 200, 0)
# Brighter than a real turkey: (140, 70, 20) all but vanished in a
# rendered preview, the same trap teams.py lifts navy/burgundy out of.
TURKEY_BODY = (180, 95, 30)
TURKEY_HEAD = (225, 165, 110)
WATTLE = (255, 0, 0)
BEAK = (255, 170, 0)
LEGS = (255, 140, 0)
MAPLE = (230, 50, 0)
LEAF_GOLD = (240, 170, 0)
LEAF_VEIN = (150, 70, 0)

# Side view facing left (the way it walks): fan of tail feathers behind,
# 'k' beak, 'w' wattle, 'e' eye, 'L' legs. Two frames that differ only in
# the legs, so it walks rather than slides.
_TURKEY_TOP = (
    ".......RRRR...",
    ".....RROOOORR.",
    "....ROOYYYYOOR",
    "..HHROYYYYYYOR",
    ".HeHROYYYYYYOR",
    "kHHBBBYYYYYYOR",
    ".wHBBBBBYYYYOR",
    ".wBBBBBBBBYOR.",
    "..BBBBBBBBBRR.",
    "...BBBBBBBB...",
    "....BBBBBB....",
)
TURKEY_FRAMES = (
    (*_TURKEY_TOP, ".....L..L.....", "....LL.LL....."),
    (*_TURKEY_TOP, "......LL......", ".....LL.L....."),
)
TURKEY = Flyby(
    frames=TURKEY_FRAMES,
    palette=(
        ("R", FEATHER_RED),
        ("O", FEATHER_ORANGE),
        ("Y", FEATHER_GOLD),
        ("B", TURKEY_BODY),
        ("H", TURKEY_HEAD),
        ("e", EYE),
        ("k", BEAK),
        ("w", WATTLE),
        ("L", LEGS),
    ),
    # A walk, not a float: slower than the ghost, no bob, along the bottom.
    speed=14.0,
    frame_seconds=0.3,
    align="bottom",
)

# 'M' maple red, 's' stem.
MAPLE_LEAF = (
    "....M....",
    "...MMM...",
    ".M.MMM.M.",
    "MMMMMMMMM",
    ".MMMMMMM.",
    "..MMMMM..",
    ".MMMMMMM.",
    "....s....",
    "....s....",
)
# 'G' gold, 'v' vein: a plain leaf lying on the diagonal.
GOLD_LEAF = (
    "......GG.",
    "....GGGGG",
    "...GGGGvG",
    "..GGGGvGG",
    ".GGGGvGG.",
    ".GGGvGGG.",
    "GGGvGGG..",
    "..vGGG...",
    ".v.......",
)
LEAF_SIZE = len(MAPLE_LEAF)


def _draw_leaves(
    canvas: Any, now: float, width: int, height: int, day: date | None = None, favourite: str = ""
) -> None:
    # Static: nothing here needs the fast frame loop.
    del now
    y = (height - LEAF_SIZE) // 2
    draw_sprite(canvas, MAPLE_LEAF, {"M": MAPLE, "s": LEAF_VEIN}, CORNER_INSET, y, width, height)
    right = width - LEAF_SIZE - CORNER_INSET
    palette = {"G": LEAF_GOLD, "v": LEAF_VEIN}
    draw_sprite(canvas, GOLD_LEAF, palette, right, y, width, height)


# -- Christmas (#240) ----------------------------------------------------------

SANTA_RED = (220, 0, 0)
SANTA_WHITE = (255, 255, 255)
SANTA_FACE = (255, 185, 140)
# Not black: (0, 0, 0) is an unlit LED, so boots and belt would read as holes.
SANTA_DARK = (70, 70, 70)
BUCKLE = (255, 210, 0)
SACK = (160, 100, 40)
SNOW = (190, 200, 230)

# Side view facing left: 'R' suit, 'W' fur trim and beard, 'F' face, 'e'
# eye, 'K' belt/boots, 'G' buckle, 'S' the sack over his shoulder. Two
# frames that differ only in the boots.
_SANTA_TOP = (
    "..RRRR........",
    ".RRRRRRW......",
    ".WWWWWW...SSS.",
    ".FeFFF...SSSSS",
    "WWFFFWW.SSSSSS",
    "WWWWWWWRSSSSSS",
    ".WWWWWRRRSSSS.",
    ".RRWWRRRRRSS..",
    ".RRRRRRRR.....",
    "KKKGKKKKK.....",
    ".RRRRRRRR.....",
    ".WWWWWWWW.....",
)
SANTA_FRAMES = (
    (*_SANTA_TOP, "..RR..RR......", ".KKK.KKK......"),
    (*_SANTA_TOP, "...RR.RR......", "..KKKKKK......"),
)


def _present(box: RGB, ribbon: RGB) -> tuple[tuple[str, RGB], ...]:
    return (("C", box), ("r", ribbon))


# Dropped as he walks: small, bow on top, ribbon cross.
SMALL_PRESENT = (
    ".r.r.",
    "CCrCC",
    "rrrrr",
    "CCrCC",
    "CCrCC",
)
# Stacked beside the clock.
BIG_PRESENT = (
    "..r.r..",
    "...r...",
    "CCCrCCC",
    "CCCrCCC",
    "rrrrrrr",
    "CCCrCCC",
    "CCCrCCC",
    "CCCrCCC",
)
PRESENT_COLOURS = (
    _present((200, 0, 0), (255, 210, 0)),
    _present((0, 160, 40), (220, 0, 0)),
    _present((40, 90, 255), (255, 255, 255)),
)
SANTA = Flyby(
    frames=SANTA_FRAMES,
    palette=(
        ("R", SANTA_RED),
        ("W", SANTA_WHITE),
        ("F", SANTA_FACE),
        ("e", EYE),
        ("K", SANTA_DARK),
        ("G", BUCKLE),
        ("S", SACK),
    ),
    speed=14.0,
    frame_seconds=0.3,
    align="bottom",
    drops=tuple(Drop(SMALL_PRESENT, colours) for colours in PRESENT_COLOURS),
    # Every ~26px: four or five presents across the panel.
    drop_spacing=26,
    # Under the sack, which hangs off his back (the right, since he walks left).
    drop_column=9,
    # Long enough to see the trail of presents once he's gone.
    linger_seconds=2.0,
)


# -- Santa's sleigh (Christmas Eve) ----------------------------------------------

#: From this local hour on Dec 24, the sleigh flies in place of the walking Santa.
SLEIGH_START_HOUR = 17
#: One night to catch it, so it flies about every five minutes whatever
#: ``flyby_frequency`` says.
SLEIGH_GAP_SECONDS = (240.0, 360.0)


def is_sleigh_night(local: datetime) -> bool:
    return (local.month, local.day) == (12, 24) and local.hour >= SLEIGH_START_HOUR


# Facing left. 'a' antlers, 'N'/'n' Rudolph's red nose and the others' dark one,
# 'B' hide, 'W' tail, 'L' legs. Two sets of legs make the gallop.
_DEER_TOP = (
    "a.a........",
    ".aa........",
    "..a........",
    ".BB........",
    "nBBB.......",
    "..BBBBBBBB.",
    "...BBBBBBBW",
)
_DEER_LEGS = (("..L.L..L.L.", ".L.L....L.L"), ("...LL..LL..", "...L....L.."))
_SLEIGH_ROWS = (
    "......RR............",
    ".....RRRRW..........",
    ".....WWWW....SSS....",
    ".....FFF....SSSSS...",
    "....WWWWW..SSSSSSS..",
    "G...RWWWRRSSSSSSSS..",
    "G..RRRRRRRRSSSSSS.G.",
    "RRRRRRRRRRRRRRRRRRR.",
    ".RRRRRRRRRRRRRRRRR..",
    "..G...........G.....",
    "GGGGGGGGGGGGGGGGGGG.",
)
_SLEIGH_PALETTE = {
    "R": SANTA_RED,
    "W": SANTA_WHITE,
    "F": SANTA_FACE,
    "S": SACK,
    "G": (255, 200, 0),
    "a": (230, 200, 140),
    "B": (170, 90, 30),
    "N": (255, 0, 0),
    "n": (90, 45, 15),
    "L": (130, 70, 25),
}
REINS = (110, 70, 20)
_SPARKLES = ((255, 210, 60), (255, 255, 255))


@dataclass(frozen=True, slots=True)
class Sleigh:
    """Three reindeer and Santa's sleigh crossing the top of the panel, right
    to left. Same ``draw`` contract as Flyby."""

    speed: float = 20.0
    #: Where each reindeer and the sleigh sit, from the leader's left edge.
    deer_x: tuple[int, ...] = (0, 13, 26)
    sleigh_x: int = 41
    trail: int = 30

    @property
    def length(self) -> int:
        return self.sleigh_x + len(_SLEIGH_ROWS[0])

    def draw(
        self, canvas: Any, elapsed: float, width: int, height: int, day: date | None = None
    ) -> bool:
        x = width - round(elapsed * self.speed)
        if x + self.length + self.trail <= 0:
            return False

        def bob(phase: float) -> int:
            return round(1.2 * math.sin(2 * math.pi * elapsed / 1.4 - phase))

        sleigh_y = 2 + bob(1.8)
        start, end = x + 9, x + self.sleigh_x
        for px in range(start, end + 1):
            k = (px - start) / (end - start)
            y = round((6 + bob(0)) * (1 - k) + (sleigh_y + 6) * k)
            _set(canvas, px, y, REINS, width, height)
        for i, dx in enumerate(self.deer_x):
            top = _DEER_TOP
            if i == 0:  # Rudolph leads
                top = tuple(row.replace("n", "N") for row in top)
            legs = _DEER_LEGS[(int(elapsed / 0.2) + i) % 2]
            self._outlined(canvas, (*top, *legs), x + dx, 1 + bob(i * 0.6), width, height)
        self._outlined(canvas, _SLEIGH_ROWS, x + self.sleigh_x, sleigh_y, width, height)
        rng = random.Random(int(elapsed * 8))  # twinkles 8 times a second
        for d in range(2, self.trail, 3):
            k = 1 - d / (self.trail + 2)
            colour = _scale(rng.choice(_SPARKLES), k)
            y = sleigh_y + 9 + rng.randint(-3, 1)
            _set(canvas, x + self.length - 1 + d, y, colour, width, height)
        return True

    @staticmethod
    def _outlined(
        canvas: Any, rows: tuple[str, ...], x: int, y: int, width: int, height: int
    ) -> None:
        """An unlit edge round the sprite, or it blends into the clock's digits."""
        for dy, row in enumerate(rows):
            for dx, ch in enumerate(row):
                if ch != ".":
                    for i in (-1, 0, 1):
                        for j in (-1, 0, 1):
                            _set(canvas, x + dx + i, y + dy + j, (0, 0, 0), width, height)
        draw_sprite(canvas, rows, _SLEIGH_PALETTE, x, y, width, height)


SLEIGH = Sleigh()


def _snowflakes(count: int, seed: int) -> tuple[tuple[int, float, float], ...]:
    """(column within its band, start offset, px per second), fixed per run.

    Seeded, not live random: the corner draw has to be a pure function of
    time so a snapshot can freeze it.
    """
    rng = random.Random(seed)
    return tuple(
        (rng.randrange(28), rng.uniform(0, 32), rng.uniform(1.5, 3.0)) for _ in range(count)
    )


#: Slow enough (1.5-3 px/s) to look right at the normal 2fps loop, so a
#: month of snow never needs the fast animation loop (#240).
SNOWFLAKES = (_snowflakes(9, 1), _snowflakes(9, 2))
#: Snow stays in a band this wide at each edge -- the real panel can't be
#: asked which pixels the clock text lit, so flakes can't weave around it.
SNOW_BAND = 30


def _present_stacks(width: int, height: int) -> list[list[tuple[str, dict[str, RGB], int, int]]]:
    """The two corner stacks, left then right, each as (sprite name, palette, x, y) in draw order:
    two big presents side by side, then a small one perched on the first."""
    red, green, blue = PRESENT_COLOURS
    y = height - len(BIG_PRESENT)
    step = len(BIG_PRESENT[0]) + 1
    stacks = []
    for x, first, second, small in (
        (CORNER_INSET, green, blue, red),
        (width - CORNER_INSET - 2 * step + 1, red, green, blue),
    ):
        stacks.append(
            [
                ("big", dict(first), x, y),
                ("big", dict(second), x + step, y),
                ("small", dict(small), x + 1, y - len(SMALL_PRESENT)),
            ]
        )
    return stacks


def _draw_presents_and_snow(
    canvas: Any,
    now: float,
    width: int,
    height: int,
    day: date | None = None,
    favourite: str = "",
    grinch_age: float | None = None,
) -> None:
    for band, flakes in enumerate(SNOWFLAKES):
        left = 1 if band == 0 else width - SNOW_BAND - 1
        for column, offset, speed in flakes:
            y = int(offset + now * speed) % height
            sway = round(math.sin(now * 0.8 + offset))
            x = min(max(left + column + sway, left), left + SNOW_BAND - 1)
            canvas.SetPixel(x, y, *SNOW)
    # Presents on top of the snow: two side by side in each corner, a
    # small one perched on the first. The Grinch's heist (below) takes them.
    gone = grinch_stolen(grinch_age, width) if grinch_age is not None else 0
    order = _heist_order(width)
    for stack in _present_stacks(width, height):
        for number, (kind, palette, x, y) in enumerate(stack):
            if order.index((stack[0][2], number)) >= gone:
                rows = SMALL_PRESENT if kind == "small" else BIG_PRESENT
                draw_sprite(canvas, rows, palette, x, y, width, height)
    if grinch_age is not None:
        draw_grinch(canvas, grinch_age, width, height)


# -- The Grinch (an Easter egg on the Christmas clock) -----------------------------
#
# Like the tree eggs (#509): the Grinch sneaks along the bottom of the clock screen, takes
# the presents from each corner into his sack, and slinks off. Paced by
# the Holiday Cheer ``flyby_frequency`` gap range, started the first time the clock is drawn once
# it is due (``ScoreboardApp._grinch_egg``). Everything here is a pure function of the run's age.
# Deliberately kept out of README.md, screens.md, demo mode and the rendered snapshots (owner's
# call, like the other eggs): ``test_holiday.py`` pins that.

GRINCH_SPEED = 16.0
#: Longest slice of one frame counted toward the run, so a run cut short by the screen changing
#: waits for the clock to come back and carries on, rather than ending unseen.
GRINCH_MAX_STEP = 1.0
#: Pause at each stack while he fills his sack, and the beat between taking presents.
GRINCH_GRAB_SECONDS = 1.8
GRINCH_PICK_SECONDS = 0.45
#: The corners stay bare this long after he has gone, so the theft is seen.
GRINCH_BARE_SECONDS = 2.5

GRINCH_GREEN = (110, 190, 40)
GRINCH_FUR = (70, 140, 30)
GRINCH_EYE = (255, 220, 0)
# Side view facing left. 'H' hat, 'W' fur trim and pompom, 'G' face, 'g' shaded fur, 'Y' eye,
# 'K' pupil / mouth / belt / boots, 'R' coat. Two frames that differ only in the legs. The sack
# is drawn separately (it grows) over columns 9-12.
_GRINCH_TOP = (
    ".........WW..",
    "......HHHH...",
    "....HHHHHHH..",
    "...WWWWWWWW..",
    "...GGGGGGGG..",
    "..GYKGGYKGG..",
    "..GGGGGGGGG..",
    "..GKGGGGKGG..",
    "...GKKKKKG...",
    "...WWWWWWW...",
    "..RRRRRRRRR..",
    "..RRWRRRRRR..",
    "..RRRRRRRRR..",
    "..KKKKKKKKK..",
)
GRINCH_FRAMES = (
    (*_GRINCH_TOP, "...gg..gg....", "..KKK..KKK..."),
    (*_GRINCH_TOP, "....gggg.....", "...KKKKKK...."),
)
GRINCH_WIDTH = len(GRINCH_FRAMES[0][0])
GRINCH_HEIGHT = len(GRINCH_FRAMES[0])
GRINCH_PALETTE = {
    "H": SANTA_RED,
    "W": SANTA_WHITE,
    "G": GRINCH_GREEN,
    "g": GRINCH_FUR,
    "Y": GRINCH_EYE,
    "K": SANTA_DARK,
    "R": SANTA_RED,
}
_GRINCH_SACK_COLUMN = 9
_GRINCH_SACK_WIDTH = 4


def _heist_order(width: int) -> list[tuple[int, int]]:
    """(stack's x, present number) in the order he takes them: the right stack, then the left,
    each small present first (it sits on top), then the two big ones."""
    left, right = (stack[0][2] for stack in _present_stacks(width, 32))
    return [(x, n) for x in (right, left) for n in (2, 0, 1)]


def _heist_stops(width: int) -> tuple[float, float]:
    """Where his sprite's left edge is while he fills the sack at each stack: left of the right
    stack with his sack against it, then right of the left stack, facing it."""
    left, right = (stack[0][2] for stack in _present_stacks(width, 32))
    stack_width = len(BIG_PRESENT[0]) * 2 + 1
    return right - GRINCH_WIDTH + _GRINCH_SACK_WIDTH, left + stack_width - 2


def _heist_timeline(
    width: int, stops: tuple[float, ...] | None = None
) -> list[tuple[float, float, float, float]]:
    """His walk as legs of (start time, end time, start x, end x); he stands still when the two x
    are equal. Entering from the right, a pause at each of ``stops`` (the presents' two stacks by
    default, or the one thing he takes off the scoreboard), then out to the left."""
    legs = []
    t = 0.0
    x = float(width + 2)
    for target in stops if stops is not None else _heist_stops(width):
        walk = (x - target) / GRINCH_SPEED
        legs.append((t, t + walk, x, target))
        t += walk
        legs.append((t, t + GRINCH_GRAB_SECONDS, target, target))
        t += GRINCH_GRAB_SECONDS
        x = target
    out = -GRINCH_WIDTH - 2
    walk = (x - out) / GRINCH_SPEED
    legs.append((t, t + walk, x, float(out)))
    return legs


def grinch_seconds(width: int, stops: tuple[float, ...] | None = None) -> float:
    """Seconds a run lasts on a panel ``width`` wide: his walk, then a beat with bare corners."""
    return _heist_timeline(width, stops)[-1][1] + GRINCH_BARE_SECONDS


def grinch_position(age: float, width: int, stops: tuple[float, ...] | None = None) -> float | None:
    """The sprite's left edge at ``age`` seconds, or ``None`` before he comes / once he is gone."""
    for start, end, x0, x1 in _heist_timeline(width, stops):
        if start <= age < end:
            return x0 + (x1 - x0) * (age - start) / (end - start)
    return None


def grinch_stolen(age: float | None, width: int) -> int:
    """How many of the six presents are in his sack at ``age``; the corners stay bare until the
    run ends (``grinch_seconds``)."""
    if age is None or age < 0:
        return 0
    # The two standing legs are the grabs: one present at once, then one every beat.
    grabs = [leg for leg in _heist_timeline(width) if leg[2] == leg[3]]
    return sum(
        min(3, int((age - start) / GRINCH_PICK_SECONDS) + 1) for start, *_ in grabs if age >= start
    )


def grinch_moving(age: float, width: int, stops: tuple[float, ...] | None = None) -> bool:
    """True while he is on the panel (the fast loop); the bare beat after is the slow one."""
    return grinch_position(age, width, stops) is not None


#: `scoreboard --eggs` names -> what the Grinch goes after (see `_grinch_scene_kind` in app.py).
GRINCH_EGG_KINDS = {"grinch": "presents", "grinch_logo": "logo", "grinch_score": "score"}
#: A thing taken off the scoreboard vanishes this long after he reaches it, as his hand closes.
THEFT_DELAY_SECONDS = 0.5
#: How full his sack looks once he has the logo or the score.
THEFT_LOOT = 3


def grinch_has_taken(age: float | None, width: int, stops: tuple[float, ...]) -> bool:
    """Whether the logo / score he came for is in his sack at ``age`` (and stays gone until the
    run ends): he has reached it and closed his hand."""
    if age is None or age < 0:
        return False
    start = _heist_timeline(width, stops)[1][0]
    return age >= start + THEFT_DELAY_SECONDS


def draw_grinch(
    canvas: Any,
    age: float,
    width: int,
    height: int,
    stops: tuple[float, ...] | None = None,
    loot: int | None = None,
) -> None:
    """The Grinch at ``age``, sack bulging with whatever he has taken so far.

    ``stops`` and ``loot`` are for a theft off the scoreboard (the stops he pauses at, and how many
    presents' worth fills the sack); by default he is robbing the clock's present stacks."""
    x = grinch_position(age, width, stops)
    if x is None:
        return
    left = round(x)
    top = height - GRINCH_HEIGHT
    # Walking: the legs swap as he goes; standing at a stack he shifts weight slowly.
    moving = any(s <= age < e and a != b for s, e, a, b in _heist_timeline(width, stops))
    frame = GRINCH_FRAMES[int(age / (0.25 if moving else 0.6)) % len(GRINCH_FRAMES)]
    stolen = grinch_stolen(age, width) if loot is None else loot
    # Sack behind his back (right of him, since he faces left): taller and fuller with each present.
    sack_rows = 3 + stolen
    boxes = [PRESENT_COLOURS[i % 3][0][1] for i in range(stolen)] if loot is None else []
    for row in range(sack_rows):
        y = top + GRINCH_HEIGHT - 2 - row
        inset = 1 if row == sack_rows - 1 else 0
        for col in range(_GRINCH_SACK_WIDTH):
            if inset and col in (0, _GRINCH_SACK_WIDTH - 1):
                continue
            px = left + _GRINCH_SACK_COLUMN + col
            if 0 <= px < width and 0 <= y < height:
                canvas.SetPixel(px, y, *SACK)
    # Gift corners poking out of the top of the sack.
    for i, colour in enumerate(boxes[-2:]):
        px = left + _GRINCH_SACK_COLUMN + 1 + i
        y = top + GRINCH_HEIGHT - 2 - sack_rows
        if 0 <= px < width and 0 <= y < height:
            canvas.SetPixel(px, y, *colour)
    draw_sprite(canvas, frame, GRINCH_PALETTE, left, top, width, height)


# -- New Year's (#241) ---------------------------------------------------------

ROCKET_TRAIL_HEAD = (255, 230, 150)
ROCKET_TRAIL = (120, 90, 40)
GLASS = (150, 170, 200)
CHAMPAGNE = (255, 200, 40)
BUBBLE = (255, 255, 220)
CONFETTI = ((255, 40, 40), (40, 220, 80), (60, 120, 255), (255, 210, 0), (255, 60, 200))

#: Spread across the panel and staggered so the bursts overlap a little --
#: a show, not four separate events.
FIREWORKS = Fireworks(
    rockets=(
        Rocket(0.0, 0.22, 8, (255, 40, 40)),
        Rocket(0.7, 0.72, 6, (60, 220, 255)),
        Rocket(1.3, 0.46, 9, (255, 210, 0)),
        Rocket(2.0, 0.88, 7, (255, 60, 200)),
        Rocket(2.4, 0.10, 6, (80, 255, 80)),
    ),
)

# 'g' glass, 'C' champagne, 'b' a bubble.
FLUTE = (
    "g.....g",
    "gCCCCCg",
    "gCbCCCg",
    "gCCCbCg",
    "gCCCCCg",
    ".gCbCg.",
    "..gCg..",
    "...g...",
    "...g...",
    "...g...",
    "...g...",
    ".ggggg.",
)
FLUTE_WIDTH = len(FLUTE[0])
FLUTE_HEIGHT = len(FLUTE)
#: (column within its band, row, colour index, phase), fixed per run like
#: the snow -- seeded so the corner draw stays a pure function of time.
_rng = random.Random(41)
CONFETTI_DOTS = tuple(
    tuple(
        (_rng.randrange(SNOW_BAND), _rng.randrange(32), _rng.randrange(len(CONFETTI)), i % 3)
        for i in range(12)
    )
    for _ in range(2)
)
del _rng


def _draw_champagne_and_confetti(
    canvas: Any, now: float, width: int, height: int, day: date | None = None, favourite: str = ""
) -> None:
    # Twinkle: each dot is lit two ticks in three, stepping at 2fps, so this
    # never needs the fast loop either.
    tick = int(now * 2)
    for band, dots in enumerate(CONFETTI_DOTS):
        left = 1 if band == 0 else width - SNOW_BAND - 1
        for column, row, colour, phase in dots:
            if (tick + phase) % 3 and row < height:
                canvas.SetPixel(left + column, row, *CONFETTI[colour])
    y = (height - FLUTE_HEIGHT) // 2
    palette = {"g": GLASS, "C": CHAMPAGNE, "b": BUBBLE}
    for x in (CORNER_INSET + 6, width - CORNER_INSET - 6 - FLUTE_WIDTH):
        draw_sprite(canvas, FLUTE, palette, x, y, width, height)


def _new_years(day: date) -> bool:
    """Dec 31 and Jan 1 -- the one window that wraps the year."""
    return (day.month, day.day) in ((12, 31), (1, 1))


# -- Valentine's Day (#242) ---------------------------------------------------

HEART_RED = (230, 0, 60)
HEART_PINK = (255, 90, 160)
HEART_SHINE = (255, 220, 235)

# 'R' heart, 'W' a highlight. Two frames, full and squeezed, so it beats.
# Both padded to the same 11x10 box so the beat doesn't shift its position.
HEART_FRAMES = (
    (
        ".RRR...RRR.",
        "RRRRR.RRRRR",
        "RRWRRRRRRRR",
        "RWRRRRRRRRR",
        "RRRRRRRRRRR",
        ".RRRRRRRRR.",
        "..RRRRRRR..",
        "...RRRRR...",
        "....RRR....",
        ".....R.....",
    ),
    (
        "...........",
        "..RR...RR..",
        ".RRRR.RRRR.",
        ".RWRRRRRRR.",
        ".RRRRRRRRR.",
        "..RRRRRRR..",
        "...RRRRR...",
        "....RRR....",
        ".....R.....",
        "...........",
    ),
)
HEART_SIZE = len(HEART_FRAMES[0][0])


def _outlined(rows: tuple[str, ...], mark: str = "o") -> tuple[str, ...]:
    """``rows`` padded by one pixel, with ``mark`` on every empty pixel that
    touches the sprite (4-neighbour)."""
    padded = ["." * (len(rows[0]) + 2), *(f".{row}." for row in rows), "." * (len(rows[0]) + 2)]
    out = []
    for y, row in enumerate(padded):
        line = []
        for x, ch in enumerate(row):
            near = any(
                0 <= y + dy < len(padded)
                and 0 <= x + dx < len(row)
                and padded[y + dy][x + dx] not in ".o"
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
            )
            line.append(mark if ch == "." and near else ch)
        out.append("".join(line))
    return tuple(out)


#: Outlined for the fly-by: a plain red heart vanished crossing a red team
#: logo in a rendered preview. The corner hearts sit on black and don't.
HEART_OUTLINE = (255, 200, 225)
HEART = Flyby(
    frames=tuple(_outlined(frame) for frame in HEART_FRAMES),
    palette=(("R", HEART_RED), ("W", HEART_SHINE), ("o", HEART_OUTLINE)),
    speed=18.0,
    frame_seconds=0.4,
    bob_pixels=2.0,
    bob_period=1.4,
)


def _draw_beating_hearts(
    canvas: Any, now: float, width: int, height: int, day: date | None = None, favourite: str = ""
) -> None:
    # One beat per second at the normal 2fps -- no fast loop -- with the
    # two hearts out of step, like the pumpkins' flicker.
    tick = int(now * 2)
    y = (height - len(HEART_FRAMES[0])) // 2
    for x, colour, phase in (
        (CORNER_INSET, HEART_RED, 0),
        (width - CORNER_INSET - HEART_SIZE, HEART_PINK, 1),
    ):
        frame = HEART_FRAMES[(tick + phase) % 2]
        draw_sprite(canvas, frame, {"R": colour, "W": HEART_SHINE}, x, y, width, height)


# -- Groundhog Day (#247) ------------------------------------------------------

GROUNDHOG_FUR = (170, 105, 50)
GROUNDHOG_BELLY = (225, 175, 115)
GROUNDHOG_NOSE = (90, 45, 20)
GROUNDHOG_SHADOW = (45, 45, 60)
DIRT = (120, 75, 30)
SUN = (255, 200, 0)
CLOUD = (190, 200, 215)

# Front-facing: 'B' fur, 'L' belly, 'e' eye, 'n' nose, 'p' paws. Frames:
# looking left, looking right, startled (eyes wide).
_GROUNDHOG_EARS = "..B....B.."


def _groundhog(eyes: str) -> tuple[str, ...]:
    return (
        _GROUNDHOG_EARS,
        ".BBBBBBBB.",
        eyes,
        "BBBBnnBBBB",
        "BBBBBBBBBB",
        ".BBLLLLBB.",
        ".BpLLLLpB.",
        ".BBLLLLBB.",
        ".BBLLLLBB.",
        ".BBBBBBBB.",
    )


GROUNDHOG = Popup(
    frames=(
        _groundhog("BeBBBBeBBB"),
        _groundhog("BBBeBBBBeB"),
        _groundhog("BeeBBBBeeB"),
    ),
    palette=(
        ("B", GROUNDHOG_FUR),
        ("L", GROUNDHOG_BELLY),
        ("e", EYE),
        ("n", GROUNDHOG_NOSE),
        ("p", GROUNDHOG_NOSE),
    ),
    shadow_colour=GROUNDHOG_SHADOW,
    mound=(
        "..DDDDDDDDDD..",
        "DDDDDDDDDDDDDD",
    ),
    mound_colour=DIRT,
)

# 'Y' sun, 'W' cloud: the verdict, beside the clock.
SUN_SPRITE = (
    "....Y....",
    ".Y.....Y.",
    "...YYY...",
    "..YYYYY..",
    "Y.YYYYY.Y",
    "..YYYYY..",
    "...YYY...",
    ".Y.....Y.",
    "....Y....",
)
CLOUD_SPRITE = (
    "...WWW.....",
    "..WWWWW.WW.",
    ".WWWWWWWWWW",
    "WWWWWWWWWWW",
    ".WWWWWWWWW.",
)


def _draw_burrow_and_verdict(
    canvas: Any, now: float, width: int, height: int, day: date | None = None, favourite: str = ""
) -> None:
    """A burrow with the groundhog peeking out on the left; the verdict on
    the right -- sun if he saw his shadow (six more weeks), cloud if not."""
    del now
    mound = GROUNDHOG.mound
    ground = (height + 10) // 2
    peek = _groundhog("BeBBBBeBBB")[:5]
    draw_sprite(canvas, peek, dict(GROUNDHOG.palette), CORNER_INSET + 2, ground - 5, width, ground)
    draw_sprite(canvas, mound, {"D": DIRT}, CORNER_INSET, ground, width, height)
    if GROUNDHOG.sees_shadow(day):
        sprite, palette = SUN_SPRITE, {"Y": SUN}
    else:
        sprite, palette = CLOUD_SPRITE, {"W": CLOUD}
    x = width - CORNER_INSET - 2 - len(sprite[0])
    draw_sprite(canvas, sprite, palette, x, (height - len(sprite)) // 2, width, height)


def _groundhog_day(day: date) -> bool:
    return (day.month, day.day) == (2, 2)


# -- St. Patrick's Day (#249) --------------------------------------------------

LEP_HAT = (0, 170, 60)
LEP_COAT = (0, 150, 50)
LEP_DARK = (60, 60, 60)
LEP_BEARD = (255, 110, 0)
SHAMROCK = (0, 200, 60)
SHAMROCK_VEIN = (0, 110, 30)
SHAMROCK_STEM = (0, 140, 40)
#: Pale gold outline on the leprechaun: green on green (DAL/MIN/SEA logos,
#: the green live-status text) all but vanished in a rendered preview --
#: the Valentine's heart's red-on-red lesson again.
LEP_OUTLINE = (255, 225, 120)

# Facing left: 'H' hat, 'K' band/belt/boots, 'Y' buckles, 'F' face and
# hands, 'e' eye, 'O' orange beard, 'C' coat. Two frames: the boots.
_LEPRECHAUN_TOP = (
    "...HHHH.....",
    "...HHHH.....",
    "...KYKK.....",
    ".HHHHHHHH...",
    "..FeFFF.....",
    ".OFFFFFO....",
    ".OOOOOOO....",
    "..OOOOO.....",
    "..CCCCCC....",
    ".FCCCCCCF...",
    ".FKKYKKKF...",
    "..CCCCCC....",
)
LEPRECHAUN_FRAMES = (
    (*_LEPRECHAUN_TOP, "..CC..CC....", ".KKK..KKK..."),
    (*_LEPRECHAUN_TOP, "...CC.CC....", "..KKK.KKK..."),
)
# 'G' leaf, 'v' vein, 's' stem.
_SHAMROCK_PALETTE = (("G", SHAMROCK), ("v", SHAMROCK_VEIN), ("s", SHAMROCK_STEM))
# Three separate round leaves around a centre, with gaps between them: the
# first version was one solid notched V -- read as a heart, not a clover.
FOUR_LEAF = (
    "..GGG.GGG...",
    ".GGGGvGGGG..",
    ".GGGGvGGGG..",
    ".GGGGvGGGG..",
    "..vvvvvvv...",
    ".GGGGvGGGG..",
    ".GGGGvGGGG..",
    ".GGGGvGGGG..",
    "..GGG.GGG...",
    "......s.....",
    ".......s....",
    "........s...",
)
THREE_LEAF = (
    "....GGG....",
    "...GGGGG...",
    "...GGGGG...",
    "....GGG....",
    ".GGGGvGGGG.",
    "GGGGGvGGGGG",
    ".GGGG.GGGG.",
    ".GGG...GGG.",
    ".....s.....",
    "......s....",
    "......s....",
)
# On the ground for him to collect: 'Y' gold, 'D' rim, 'W' shine. The
# owner swapped these in for small dropped shamrocks, which never read well
# at that size -- solid ones looked like hearts, outlined ones like acorns.
# Gold stands out against green with no outline.
COIN_GOLD = (255, 190, 0)
COIN_RIM = (190, 120, 0)
COIN_SHINE = (255, 250, 200)
GOLD_COIN = (
    ".DDDD.",
    "DYYWYD",
    "DYYYWD",
    "DYYYYD",
    "DYYYYD",
    ".DDDD.",
)
LEPRECHAUN = Flyby(
    frames=tuple(_outlined(frame) for frame in LEPRECHAUN_FRAMES),
    palette=(
        ("o", LEP_OUTLINE),
        ("H", LEP_HAT),
        ("K", LEP_DARK),
        ("Y", BUCKLE),
        ("F", SANTA_FACE),
        ("e", EYE),
        ("O", LEP_BEARD),
        ("C", LEP_COAT),
    ),
    speed=14.0,
    frame_seconds=0.3,
    align="bottom",
    # A row of gold coins already on the ground; he picks each one up as he
    # reaches it (owner's pick, #249) -- Santa's drops, run in reverse.
    drops=(Drop(GOLD_COIN, (("Y", COIN_GOLD), ("D", COIN_RIM), ("W", COIN_SHINE))),),
    drop_spacing=20,
    drop_column=2,
    collects=True,
    sparkle=COIN_SHINE,
)


def _draw_shamrocks(
    canvas: Any, now: float, width: int, height: int, day: date | None = None, favourite: str = ""
) -> None:
    """A lucky four-leaf clover on the left, a shamrock on the right."""
    del now, day
    palette = dict(_SHAMROCK_PALETTE)
    y = (height - len(FOUR_LEAF)) // 2
    draw_sprite(canvas, FOUR_LEAF, palette, CORNER_INSET, y, width, height)
    x = width - CORNER_INSET - len(THREE_LEAF[0]) - 2
    y = (height - len(THREE_LEAF)) // 2
    draw_sprite(canvas, THREE_LEAF, palette, x, y, width, height)


# -- Easter (#250) -------------------------------------------------------------

BUNNY_FUR = (215, 215, 225)
BUNNY_EAR = (255, 140, 180)
BUNNY_TAIL = (255, 255, 255)

# Facing left: 'W' fur, 'P' inner ear, 'e' eye, 'n' nose, 'T' tail.
BUNNY_SPRITE = (
    "...WW.WW.....",
    "...WP.WP.....",
    "...WP.WP.....",
    "..WWWWWW.....",
    ".WeWWWWW.....",
    "nWWWWWWWWW...",
    ".WWWWWWWWWWT.",
    "..WWWWWWWWWTT",
    "..WWWWWWWWWT.",
    "...WW...WWW..",
    "..WW....WW...",
)
BUNNY = Flyby(
    # Outlined in black -- an unlit LED. A white bunny vanished over the
    # silver/pale-teal logos (LAK, SEA) in a rendered preview; a black ring
    # cuts it out of any bright logo and is invisible on the dark panel.
    # (The red heart and green leprechaun needed the opposite: a light ring.)
    frames=(_outlined(BUNNY_SPRITE),),
    palette=(
        ("o", EYE),
        ("W", BUNNY_FUR),
        ("P", BUNNY_EAR),
        ("e", EYE),
        ("n", BUNNY_EAR),
        ("T", BUNNY_TAIL),
    ),
    speed=18.0,
    frame_seconds=1.0,
    align="bottom",
    hop_pixels=6,
    hop_period=0.6,
)

_EGG_SHAPE = (
    "..XXX..",
    ".XXXXX.",
    ".XXXXX.",
    "XXXXXXX",
    "XXXXXXX",
    "XXXXXXX",
    "XXXXXXX",
    ".XXXXX.",
    "..XXX..",
)


def _egg(kind: str) -> tuple[str, ...]:
    """The egg shape with 'S' marking its decoration."""
    rows = [list(row) for row in _EGG_SHAPE]
    for y, row in enumerate(rows):
        for x, ch in enumerate(row):
            if ch != "X":
                continue
            if (
                (kind == "stripes" and y in (3, 6))
                or (kind == "dots" and (x + y) % 3 == 0 and 2 <= y <= 7)
                or (kind == "zigzag" and (y, x % 2) in ((4, 0), (5, 1)))
            ):
                row[x] = "S"
    return tuple("".join(row) for row in rows)


#: One egg per pattern, left to right: the favourite's egg first.
EGG_PATTERNS = (_egg("stripes"), _egg("dots"), _egg("zigzag"), _egg("stripes"))
EGG_WIDTH = len(_EGG_SHAPE[0])


def egg_teams(favourite: str, day: date | None) -> tuple[str, ...]:
    """The basket (owner's idea, #250): the favourite's egg, then three other
    Hockey teams picked afresh each day -- seeded by the date, so it holds all
    day and the snapshot is deterministic. No favourite: four random teams.
    """
    others = sorted(t for t in team_codes() if t != favourite)
    picks = random.Random(day.toordinal() if day else 0).sample(others, 4)
    return (favourite, *picks[:3]) if favourite else tuple(picks)


def _draw_eggs(
    canvas: Any, now: float, width: int, height: int, day: date | None = None, favourite: str = ""
) -> None:
    """Two team-coloured eggs nestled at the bottom of each corner: the
    shell in the team's colour, the pattern in its second colour (both the
    LED-tuned values the rest of the board uses)."""
    del now
    y = height - len(_EGG_SHAPE) - 1
    step = EGG_WIDTH + 1
    left, right = CORNER_INSET, width - CORNER_INSET - 2 * step + 1
    xs = (left, left + step, right, right + step)
    for x, rows, team in zip(xs, EGG_PATTERNS, egg_teams(favourite, day), strict=True):
        palette = {"X": team_color(team), "S": team_secondary_color(team)}
        draw_sprite(canvas, rows, palette, x, y, width, height)


# -- Canada Day / July 4th (#251) ----------------------------------------------

FLAG_RED = (220, 0, 30)
FLAG_WHITE = (255, 255, 255)
FLAG_BLUE = (40, 70, 220)
FLAG_POLE = (150, 150, 150)

# 'P' pole, 'R' red, 'W' white, 'B' blue canton, 'w' its stars (sparse: a
# 50/50 checker read as a checkerboard, not blue with stars).
US_FLAG = (
    "PBwBBwBRRRRRRRRR",
    "PBBBBBBWWWWWWWWW",
    "PBBwBBwRRRRRRRRR",
    "PBBBBBBWWWWWWWWW",
    "PBwBBwBRRRRRRRRR",
    "PWWWWWWWWWWWWWWW",
    "PRRRRRRRRRRRRRRR",
    "PWWWWWWWWWWWWWWW",
    "PRRRRRRRRRRRRRRR",
    "P...............",
    "P...............",
    "P...............",
)
# 'L' the maple leaf, in the white square between the two red bars.
CANADA_FLAG = (
    "PRRRRWWWWWWWWWRRRR",
    "PRRRRWWWWLWWWWRRRR",
    "PRRRRWWLWLWLWWRRRR",
    "PRRRRWWLLLLLWWRRRR",
    "PRRRRWLLLLLLLWRRRR",
    "PRRRRWWLLLLLWWRRRR",
    "PRRRRWWWWLWWWWRRRR",
    "PRRRRWWWWLWWWWRRRR",
    "PRRRRWWWWWWWWWRRRR",
    "P.................",
    "P.................",
    "P.................",
)
_FLAG_PALETTE = {
    "P": FLAG_POLE,
    "R": FLAG_RED,
    "W": FLAG_WHITE,
    "B": FLAG_BLUE,
    "w": FLAG_WHITE,
    "L": FLAG_RED,
}


def _recoloured(show: Fireworks, colours: tuple[RGB, ...]) -> Fireworks:
    """The New Year's show, same rockets, new colours (#251)."""
    rockets = tuple(
        dataclasses.replace(rocket, colour=colours[i % len(colours)])
        for i, rocket in enumerate(show.rockets)
    )
    return dataclasses.replace(show, rockets=rockets)


US_FIREWORKS = _recoloured(FIREWORKS, (FLAG_RED, FLAG_WHITE, (60, 110, 255)))
CANADA_FIREWORKS = _recoloured(FIREWORKS, (FLAG_RED, FLAG_WHITE))


def _flags(flag: tuple[str, ...]) -> Callable[..., None]:
    def draw(
        canvas: Any,
        now: float,
        width: int,
        height: int,
        day: date | None = None,
        favourite: str = "",
    ) -> None:
        """A flag either side of the clock, pole on the outside."""
        del now, day, favourite
        y = (height - len(flag)) // 2
        draw_sprite(canvas, flag, _FLAG_PALETTE, CORNER_INSET, y, width, height)
        x = width - CORNER_INSET - len(flag[0])
        draw_sprite(canvas, flag, _FLAG_PALETTE, x, y, width, height)

    return draw


# -- The Christmas tree screen (#243) ------------------------------------------

TREE_GREEN = (0, 140, 40)
TREE_TRUNK = (120, 70, 20)
TREE_STAR = (255, 210, 0)
#: The lights cycle through these, each bulb a step out from its neighbours.
TREE_LIGHTS = ((255, 40, 40), (255, 210, 0), (60, 120, 255), (255, 255, 255))


def _build_tree() -> tuple[str, ...]:
    """'S' star, 'G' needles, 'K' trunk, 'o'/'O' ornaments (the favourite's
    two colours), '*' lights -- decorations placed by a fixed hash, so the
    tree is the same every time without hand-placing ~40 baubles."""
    width, height = 25, 31
    c = width // 2
    grid = [["."] * width for _ in range(height)]
    for x, y in ((c, 0), (c - 2, 1), (c - 1, 1), (c, 1), (c + 1, 1), (c + 2, 1), (c, 2)):
        grid[y][x] = "S"
    # Three overlapping tiers: (top row, bottom row, half-width at top, at bottom).
    for top, bottom, w0, w1 in ((3, 10, 1, 6), (9, 18, 3, 9), (16, 26, 5, 12)):
        for y in range(top, bottom + 1):
            half = round(w0 + (w1 - w0) * (y - top) / (bottom - top))
            for x in range(c - half, c + half + 1):
                grid[y][x] = "G"
    for y in range(27, 31):
        for x in range(c - 2, c + 3):
            grid[y][x] = "K"
    ornaments = 0
    for y in range(4, 27):
        for x in range(width):
            if grid[y][x] != "G":
                continue
            if (x * 7 + y * 13) % 19 == 0:
                grid[y][x] = "o" if ornaments % 2 == 0 else "O"
                ornaments += 1
            elif (x * 5 + y * 11) % 13 == 0:
                grid[y][x] = "*"
    return tuple("".join(row) for row in grid)


CHRISTMAS_TREE = _build_tree()
TREE_WIDTH = len(CHRISTMAS_TREE[0])


def draw_christmas_tree(
    canvas: Any,
    x: int,
    y: int,
    tick: int,
    favourite: str,
    width: int,
    height: int,
    only: Callable[[int, int], bool] | None = None,
) -> None:
    """The tree at (x, y); ``tick`` (half-seconds) steps the lights and star.

    Twinkles at the normal 2fps -- like the snow, a whole screen of it never
    needs the fast animation loop. ``only(dx, dy)`` limits which tree cells are drawn
    (the fire uses it for the part not yet burning, and for the tree growing back).
    """
    ornament = team_color(favourite) if favourite else (220, 0, 30)
    second = team_secondary_color(favourite) if favourite else (255, 210, 0)
    fixed = {"G": TREE_GREEN, "K": TREE_TRUNK, "o": ornament, "O": second}
    star = TREE_STAR if tick % 2 == 0 else FLAG_WHITE
    for dy, row in enumerate(CHRISTMAS_TREE):
        for dx, ch in enumerate(row):
            if ch == "." or (only is not None and not only(dx, dy)):
                continue
            if ch == "*":
                colour = TREE_LIGHTS[(tick + dx + 2 * dy) % len(TREE_LIGHTS)]
            elif ch == "S":
                colour = star
            else:
                colour = fixed[ch]
            _set(canvas, x + dx, y + dy, colour, width, height)


def christmas_countdown(day: date) -> tuple[str, str] | None:
    """The tree screen's two lines, or None outside Dec 1-25."""
    if day.month != 12 or not 1 <= day.day <= 25:
        return None
    left = 25 - day.day
    if left == 0:
        return "MERRY", "CHRISTMAS"
    return f"{left} DAY{'S' if left > 1 else ''}", "TO CHRISTMAS"


# -- Christmas tree Easter eggs (#509) -----------------------------------------
#
# Extras on the tree screen. Paced like the Thanksgiving turkey (#516): a timer drawn from
# the Holiday Cheer ``flyby_frequency`` gap range, plays one
# the first time the tree is drawn once it is due; ``pick_tree_egg`` chooses which. The board
# only drops into the fast loop while the squirrel or fire moves.
# Deliberately kept out of README.md, screens.md, demo mode and the rendered snapshots (owner's
# call): the joke is finding them. ``test_holiday.py`` pins that, as ``test_blowout.py`` does.

#: How long the fire plays, in seconds.
FIRE_SECONDS = 12.0
#: (kind, weight of the pick, seconds it plays): the fire is one in ten.
TREE_EGGS = (("quote", 6, 6.0), ("squirrel", 3, 5.0), ("fire", 1, FIRE_SECONDS))
#: The countdown's two lines, replaced for the quote's few seconds.
TREE_QUOTE = ("VERY FULL,", "LOTS OF SAP")


SQUIRREL_FUR = (170, 105, 50)
SQUIRREL_TAIL = (205, 135, 65)
SQUIRREL_BELLY = (235, 195, 140)
SQUIRREL_NOSE = (60, 30, 15)
SQUIRREL_EYE = (0, 0, 0)
#: Facing left, tail on the right; the other way is the same rows mirrored.
_SQUIRREL_LEFT = (
    "..B.B..T.",
    "..BBB.TTT",
    ".NKBBBTTT",
    "..BBBBTT.",
    "..LBBBT..",
    "..LLBBT..",
    "..LLBBT..",
    "..BBBB...",
    "..B..B...",
)
SQUIRREL_FRAMES = (
    _SQUIRREL_LEFT,
    tuple(row[::-1] for row in _SQUIRREL_LEFT),
)
SQUIRREL_PALETTE = {
    "B": SQUIRREL_FUR,
    "T": SQUIRREL_TAIL,
    "L": SQUIRREL_BELLY,
    "N": SQUIRREL_NOSE,
    "K": SQUIRREL_EYE,
}
SQUIRREL_HEIGHT = len(_SQUIRREL_LEFT)
SQUIRREL_WIDTH = len(_SQUIRREL_LEFT[0])
#: Where it pops out: the bottom edge of its sprite sits on this tree row, its left edge on this
#: tree column (the lower right of the foliage).
SQUIRREL_HOLE_ROW = 25
SQUIRREL_COLUMN = 15
_SQUIRREL_RISE_SECONDS = 0.8
_SQUIRREL_LOOK_RIGHT_AT = 2.5
_SQUIRREL_SINK_AT = 4.2


# The fire (#512): a spark at the foot, flames climbing the tree, a fireball, the flames dying to
# a bare trunk and twigs, then the tree growing back. Every phase is a function of age.
_FIRE_SPARK_END = 1.0
_FIRE_CLIMB_END = 3.5
_FIRE_BLAZE_END = 5.5
_FIRE_DYING_END = 8.0
_FIRE_CHARRED_END = 10.5
#: Flame colours from the dark red edge to the white-hot core.
FIRE_PALETTE = (
    (90, 0, 0),
    (200, 20, 0),
    (255, 90, 0),
    (255, 170, 0),
    (255, 230, 60),
    (255, 255, 200),
)
CHARRED_TRUNK = (70, 40, 15)
CHARRED_TWIG = (105, 60, 22)
EMBER = (255, 70, 0)


def _hash01(a: int, b: int, c: int = 0) -> float:
    """A fixed pseudo-random number in [0, 1] for three integers (no state, no RNG object)."""
    n = (a * 374761393 + b * 668265263 + c * 2147483647) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((n ^ (n >> 16)) & 0xFFFF) / 65535


def fire_colour(heat: float) -> RGB:
    """The flame colour at ``heat`` 0 (dark red) to 1 (white-hot)."""
    scaled = max(0.0, min(1.0, heat)) * (len(FIRE_PALETTE) - 1)
    i = min(int(scaled), len(FIRE_PALETTE) - 2)
    frac = scaled - i
    lo, hi = FIRE_PALETTE[i], FIRE_PALETTE[i + 1]
    return (
        round(lo[0] + (hi[0] - lo[0]) * frac),
        round(lo[1] + (hi[1] - lo[1]) * frac),
        round(lo[2] + (hi[2] - lo[2]) * frac),
    )


def _build_skeleton() -> frozenset[tuple[int, int]]:
    """What is left of the tree: the trunk's line up the middle and drooping twigs."""
    c = TREE_WIDTH // 2
    cells: set[tuple[int, int]] = set()
    for dy, row in enumerate(CHRISTMAS_TREE):
        if row[c] != ".":
            cells.add((c, dy))
        if dy in (7, 10, 13, 16, 19, 22, 25):
            reach = sum(1 for ch in row if ch not in ".K") // 2
            for side in (-1, 1):
                for i in range(1, reach + 1):
                    cells.add((c + side * i, dy + i // 3))
    return frozenset(cell for cell in cells if cell[1] < len(CHRISTMAS_TREE))


TREE_SKELETON = _build_skeleton()
_TREE_CELLS = tuple(
    (dx, dy) for dy, row in enumerate(CHRISTMAS_TREE) for dx, ch in enumerate(row) if ch != "."
)


def _charred(dx: int, dy: int) -> RGB | None:
    """The burnt tree's colour at a cell: the trunk block, a twig, or nothing."""
    if CHRISTMAS_TREE[dy][dx] == "K":
        return CHARRED_TRUNK
    if (dx, dy) in TREE_SKELETON:
        return CHARRED_TWIG if dx != TREE_WIDTH // 2 else CHARRED_TRUNK
    return None


def draw_burning_tree(
    canvas: Any,
    x: int,
    y: int,
    age: float,
    tick: int,
    favourite: str,
    width: int,
    height: int,
) -> None:
    """The tree at (x, y) ``age`` seconds into catching fire (see ``FIRE_SECONDS``)."""
    rows = len(CHRISTMAS_TREE)
    c = TREE_WIDTH // 2
    flicker = int(age * 12)

    def flame(dx: int, dy: int, heat: float) -> None:
        wobble = (_hash01(dx, dy, flicker) - 0.5) * 0.35
        _set(canvas, x + dx, y + dy, fire_colour(heat + wobble), width, height)

    def burnt(dx: int, dy: int) -> None:
        colour = _charred(dx, dy)
        if colour is not None:
            _set(canvas, x + dx, y + dy, colour, width, height)

    if age < _FIRE_SPARK_END:
        draw_christmas_tree(canvas, x, y, tick, favourite, width, height)
        # An ember at the foot of the tree that flares and spreads into a few flames.
        spread = age / _FIRE_SPARK_END
        for dy in range(rows - 5 - round(3 * spread), rows - 4):
            for dx in (c + 3, c + 4):
                if _hash01(dx, dy, flicker) < 0.35 + 0.5 * spread:
                    flame(dx, dy, 0.55 + 0.4 * _hash01(dy, dx, flicker + 7))
        return
    if age < _FIRE_CLIMB_END:
        front = (rows - 1) - (age - _FIRE_SPARK_END) / (_FIRE_CLIMB_END - _FIRE_SPARK_END) * (
            rows + 2
        )
        draw_christmas_tree(
            canvas, x, y, tick, favourite, width, height, only=lambda _dx, dy: dy < front - 3
        )
        for dx, dy in _TREE_CELLS:
            below = dy - front
            if below >= 0:
                heat = 0.12 + min(1.0, below / 7) * 0.3 + 0.12 * (1 - abs(dx - c) / c)
                heat += 0.2 * (_hash01(dx, 0, flicker // 2) - 0.5)  # streaks
                flame(dx, dy, heat)
            elif below > -4 and _hash01(dx, dy, flicker) < 0.35 + 0.15 * below:
                flame(dx, dy, 0.25 + 0.1 * _hash01(dy, dx, flicker))  # tongues licking ahead
        return
    if age < _FIRE_BLAZE_END:
        for dx, dy in _TREE_CELLS:
            core = 1 - abs(dx - c) / (c + 1)
            streak = 0.25 * (_hash01(dx, 1, flicker // 2) - 0.5)
            flame(dx, dy, 0.2 + 0.3 * core + 0.2 * dy / rows + streak)
        return
    if age < _FIRE_CHARRED_END:
        dying = min(1.0, (age - _FIRE_BLAZE_END) / (_FIRE_DYING_END - _FIRE_BLAZE_END))
        for dx, dy in _TREE_CELLS:
            # The tips go out first, the trunk's foot last.
            out_at = 0.55 * _hash01(dx, dy) + 0.45 * (dy / rows)
            if out_at > dying:
                flame(dx, dy, (0.4 + 0.15 * dy / rows) * (1 - dying) + 0.03)
                continue
            burnt(dx, dy)
        if dying >= 1.0 or age > _FIRE_DYING_END:
            # A few embers glow on in the bare branches.
            for dx, dy in TREE_SKELETON:
                if _hash01(dx, dy, flicker // 3) > 0.93:
                    _set(canvas, x + dx, y + dy, EMBER, width, height)
        return
    # Growing back: the bare tree, with the real one dissolving in over it.
    back = (age - _FIRE_CHARRED_END) / (FIRE_SECONDS - _FIRE_CHARRED_END)
    for dx, dy in _TREE_CELLS:
        burnt(dx, dy)
    draw_christmas_tree(
        canvas, x, y, tick, favourite, width, height, only=lambda dx, dy: _hash01(dx, dy, 99) < back
    )


def pick_tree_egg(rng: random.Random) -> str:
    """Which of the three plays when one is due: a weighted pick (``TREE_EGGS``)."""
    kinds = [kind for kind, _weight, _seconds in TREE_EGGS]
    weights = [weight for _kind, weight, _seconds in TREE_EGGS]
    return rng.choices(kinds, weights)[0]


def squirrel_pose(age: float) -> tuple[int, int] | None:
    """The squirrel at ``age`` seconds: (frame index, rows showing), or ``None`` out of sight.

    It rises out of the foliage, looks left, looks right, then sinks back in.
    """
    seconds = dict((kind, s) for kind, _odds, s in TREE_EGGS)["squirrel"]
    if not 0 <= age < seconds:
        return None
    if age < _SQUIRREL_RISE_SECONDS:
        shown = age / _SQUIRREL_RISE_SECONDS
    elif age < _SQUIRREL_SINK_AT:
        shown = 1.0
    else:
        shown = 1.0 - (age - _SQUIRREL_SINK_AT) / (seconds - _SQUIRREL_SINK_AT)
    rows = round(SQUIRREL_HEIGHT * max(0.0, min(1.0, shown)))
    if rows == 0:
        return None
    return (1 if age >= _SQUIRREL_LOOK_RIGHT_AT else 0), rows


def draw_tree_squirrel(
    canvas: Any, tree_x: int, tree_y: int, age: float, width: int, height: int
) -> None:
    """The squirrel over a tree drawn at (tree_x, tree_y); it grows out of one fixed row."""
    pose = squirrel_pose(age)
    if pose is None:
        return
    frame, rows = pose
    draw_sprite(
        canvas,
        SQUIRREL_FRAMES[frame][:rows],
        SQUIRREL_PALETTE,
        tree_x + SQUIRREL_COLUMN,
        tree_y + SQUIRREL_HOLE_ROW - rows,
        width,
        height,
    )


# -- The Thanksgiving countdown screen ----------------------------------------


def _enlarged(rows: Sequence[str], factor: int = 2) -> tuple[str, ...]:
    """Every pixel of ``rows`` drawn ``factor`` times as wide and tall."""
    return tuple("".join(ch * factor for ch in row) for row in rows for _ in range(factor))


#: The fly-by turkey at twice the size, one frame per leg position: standing on the spot, it
#: steps at the screen's 2 fps like the tree twinkles, with no fast animation loop.
THANKSGIVING_TURKEY = tuple(_enlarged(frame) for frame in TURKEY_FRAMES)
TURKEY_SCREEN_WIDTH = len(THANKSGIVING_TURKEY[0][0])
TURKEY_SCREEN_HEIGHT = len(THANKSGIVING_TURKEY[0])
#: The wording's colour under the team-coloured top line.
THANKSGIVING_TEXT = FEATHER_ORANGE


def draw_thanksgiving_turkey(
    canvas: Any, x: int, y: int, tick: int, width: int, height: int
) -> None:
    """The big turkey at (x, y); ``tick`` (half-seconds) swaps its legs."""
    draw_sprite(
        canvas,
        THANKSGIVING_TURKEY[tick % len(THANKSGIVING_TURKEY)],
        dict(TURKEY.palette),
        x,
        y,
        width,
        height,
    )


#: Thanksgiving Day itself: the turkey is dinner, so the screen draws the roast, not the bird.
#: 14 columns by 13 rows like the walking turkey (drawn at twice the size): the steam's four rows
#: on top, two wisps that swap at the screen's 2 fps, then the bird on its platter. 'b' is a
#: drumstick's bone, 'P' parsley, 'S'/'s' the platter and its shadow.
_ROAST_STEAM = (
    ("...W...W....Y.", "....W...W..YO.", "...W...W...R..", "....W...W....."),
    ("....W...W.....", "...W...W...Y..", "....W...W.YO..", "...W...W..R..."),
)
# The one stray feather (top right) drifts down and left as the steam swaps: he got away, mostly.
_ROAST_BODY = (
    ".b..........b.",
    ".bD.GGGGGG.Db.",
    "..DGGHHHGGGD..",
    "...GHHHHGGGG..",
    "..DGGHHGGGGDD.",
    "..DDGGGGGGDD..",
    ".PSSSSSSSSSSP.",
    "SSSSSSSSSSSSSS",
    ".ssssssssssss.",
)
ROAST_FRAMES = tuple(_enlarged((*steam, *_ROAST_BODY)) for steam in _ROAST_STEAM)
ROAST_PALETTE = {
    "W": (190, 190, 210),
    "G": (200, 110, 30),
    "H": (245, 175, 70),
    "D": (140, 70, 20),
    "b": (240, 235, 220),
    "S": (200, 200, 215),
    "s": (105, 105, 125),
    "P": (40, 180, 60),
    "Y": FEATHER_GOLD,
    "O": FEATHER_ORANGE,
    "R": FEATHER_RED,
}
#: The countdown's two lines on the day; ``thanksgiving_countdown`` returns exactly this.
THANKSGIVING_DAY_LINES = ("HAPPY", "THANKSGIVING")


def draw_thanksgiving_roast(
    canvas: Any, x: int, y: int, tick: int, width: int, height: int
) -> None:
    """The roast turkey at (x, y) on Thanksgiving Day; ``tick`` (half-seconds) swaps the steam."""
    draw_sprite(canvas, ROAST_FRAMES[tick % len(ROAST_FRAMES)], ROAST_PALETTE, x, y, width, height)


def thanksgiving_countdown(day: date) -> tuple[str, str] | None:
    """The turkey screen's two lines, or None outside Nov 1 through Thanksgiving Day.

    US Thanksgiving, the 4th Thursday of November (the same day the ``thanksgiving`` overlay
    theme ends on).
    """
    if day.month != 11:
        return None
    left = (nth_weekday(day.year, 11, 3, 4) - day).days
    if left < 0:
        return None
    if left == 0:
        return THANKSGIVING_DAY_LINES
    return f"{left} DAY{'S' if left > 1 else ''}", "TO THANKSGIVING"


# -- Thanksgiving turkey egg (#516) ---------------------------------------------
#
# Now and then the turkey is startled and bolts right across the countdown, shaking the lettering
# and blanking patches of it as it passes, shedding feathers that drift down over the words; the
# patches repair themselves, and it wanders back in from the right, sheepish. The run itself is a
# pure function of age like the tree eggs (see above), and kept a surprise the same way. How
# often it happens is the Holiday Cheer ``flyby_frequency``, like the fly-bys: the app keeps a
# timer drawn from the same gap range (``ScoreboardApp._turkey_egg``).

TURKEY_RUN_SECONDS = 8.0
_TR_STARTLE = 0.6
_TR_RUN_END = 2.4
_TR_RETURN = 3.4
_TR_RETURN_END = 7.2
#: The text column the lettering sits in (matches ``Renderer.draw_thanksgiving``).
TURKEY_TEXT_LEFT = TURKEY_SCREEN_WIDTH + 6
TURKEY_HOME_X = 3
TURKEY_FACING_RIGHT = tuple(tuple(row[::-1] for row in frame) for frame in THANKSGIVING_TURKEY)
_PATCHES = 30
_FEATHERS = 13
_EXCLAIM = ("YY", "YY", "YY", "..", "YY")


def _run_front(age: float, width: int) -> int:
    """How far right the bolting turkey's left edge has got (it speeds up as it goes)."""
    if age < _TR_STARTLE:
        return TURKEY_HOME_X
    progress = min(1.0, (age - _TR_STARTLE) / (_TR_RUN_END - _TR_STARTLE))
    return TURKEY_HOME_X + round((width + 2 - TURKEY_HOME_X) * progress**1.6)


def turkey_pose(age: float, width: int) -> tuple[int, bool, int, int | None] | None:
    """The turkey ``age`` seconds in: (left edge x, facing right, hop in px, leg frame).

    The leg frame is ``None`` while it is back on its spot (the screen's own 2 fps steps take
    over); the whole result is ``None`` while it is off the panel.
    """
    leg = int(age * 8) % 2
    if age < _TR_STARTLE:
        hop = round(3 * math.sin(math.pi * age / _TR_STARTLE))  # a startled jump
        return TURKEY_HOME_X, False, hop, 0
    if age < _TR_RUN_END:
        return _run_front(age, width), True, 0, leg
    if age < _TR_RETURN:
        return None
    if age < _TR_RETURN_END:
        progress = (age - _TR_RETURN) / (_TR_RETURN_END - _TR_RETURN)
        return round(width - (width - TURKEY_HOME_X) * progress), False, 0, leg
    return TURKEY_HOME_X, False, 0, None


def turkey_text_shake(age: float) -> tuple[int, int]:
    """How far the lettering is jolted (a pixel either way) while the turkey tears past."""
    if not _TR_STARTLE <= age < 3.0:
        return 0, 0
    step = int(age * 30)
    return step % 3 - 1, step // 3 % 3 - 1


def turkey_patches(age: float, width: int) -> list[tuple[int, int]]:
    """Top-left corners of the 4x5 blocks of lettering blanked out, each repairing itself.

    A block goes the moment the turkey has passed it and comes back at its own time, so the
    words heal piece by piece rather than all at once.
    """
    if age < _TR_STARTLE:
        return []
    front = _run_front(age, width)
    span = width - TURKEY_TEXT_LEFT - 6
    out = []
    for i in range(_PATCHES):
        x = TURKEY_TEXT_LEFT + int(_hash01(i, 1) * span)
        y = 2 + int(_hash01(i, 2) * 24)
        if front >= x and age < 3.2 + 3.0 * _hash01(i, 3):
            out.append((x, y))
    return out


def turkey_feathers(
    age: float, width: int, height: int, top: int
) -> list[tuple[int, int, RGB, int]]:
    """The feathers in the air: (x, y, colour, tilt), shed by the turkey as it runs."""
    colours = (FEATHER_RED, FEATHER_ORANGE, FEATHER_GOLD)
    out = []
    for i in range(_FEATHERS):
        released = _TR_STARTLE + 0.1 + i * 0.13
        life = age - released
        if not 0 <= life < 3.2:
            continue
        x = _run_front(released, width) + 12 + 3 * math.sin(life * 3 + i)
        y = top + 6 + 10 * _hash01(i, 4) + life * 9
        if 0 <= y < height:
            out.append((round(x), round(y), colours[i % 3], int(life * 4 + i) % 2))
    return out


def draw_turkey_run(canvas: Any, age: float, tick: int, top: int, width: int, height: int) -> None:
    """The turkey, its exclamation mark and its feathers, over the lettering."""
    pose = turkey_pose(age, width)
    if pose is not None:
        x, right, hop, leg = pose
        frames = TURKEY_FACING_RIGHT if right else THANKSGIVING_TURKEY
        draw_sprite(
            canvas,
            frames[tick % 2 if leg is None else leg],
            dict(TURKEY.palette),
            x,
            top - hop,
            width,
            height,
        )
    if age < _TR_STARTLE + 0.2:
        draw_sprite(canvas, _EXCLAIM, {"Y": FEATHER_GOLD}, TURKEY_HOME_X + 3, 1, width, height)
    for fx, fy, colour, tilt in turkey_feathers(age, width, height, top):
        rows = ("FF.", ".FF") if tilt else (".FF", "FF.")
        draw_sprite(canvas, rows, {"F": colour}, fx, fy, width, height)


#: In calendar order: also the order of the admin page's checkboxes.
HOLIDAYS: dict[str, Holiday] = {
    "halloween": Holiday(
        "halloween", "Halloween", "Oct 1-31", _between((10, 1), (10, 31)), GHOST, _draw_pumpkins
    ),
    "thanksgiving_ca": Holiday(
        "thanksgiving_ca",
        "Thanksgiving (Canada)",
        "Fri-Mon of the 2nd Monday in Oct",
        _ca_thanksgiving_weekend,
        TURKEY,
        _draw_leaves,
        default_on=False,
        # Its long weekend sits inside Halloween's October and wins there
        # (owner's call, #239).
        priority=1,
    ),
    "thanksgiving": Holiday(
        "thanksgiving",
        "Thanksgiving (US)",
        "Nov 1 through the 4th Thursday",
        _us_thanksgiving_run,
        TURKEY,
        _draw_leaves,
    ),
    "christmas": Holiday(
        "christmas",
        "Christmas",
        "Dec 1-26",
        _between((12, 1), (12, 26)),
        SANTA,
        _draw_presents_and_snow,
    ),
    "new_year": Holiday(
        "new_year",
        "New Year's",
        "Dec 31-Jan 1",
        _new_years,
        FIREWORKS,
        _draw_champagne_and_confetti,
    ),
    "groundhog": Holiday(
        "groundhog",
        "Groundhog Day",
        "Feb 2",
        _groundhog_day,
        GROUNDHOG,
        _draw_burrow_and_verdict,
    ),
    "valentines": Holiday(
        "valentines",
        "Valentine's Day",
        "Feb 7-14",
        _between((2, 7), (2, 14)),
        HEART,
        _draw_beating_hearts,
    ),
    "st_patricks": Holiday(
        "st_patricks",
        "St. Patrick's Day",
        "Mar 14-17",
        _between((3, 14), (3, 17)),
        LEPRECHAUN,
        _draw_shamrocks,
    ),
    "easter": Holiday(
        "easter",
        "Easter",
        "The week up to Easter Sunday",
        _easter_week,
        BUNNY,
        _draw_eggs,
    ),
    "canada_day": Holiday(
        "canada_day",
        "Canada Day",
        "Jul 1",
        _between((7, 1), (7, 1)),
        CANADA_FIREWORKS,
        _flags(CANADA_FLAG),
        # Like Canadian Thanksgiving: a US board shouldn't get it unasked.
        default_on=False,
    ),
    "july_4th": Holiday(
        "july_4th",
        "July 4th",
        "Jul 4",
        _between((7, 4), (7, 4)),
        US_FIREWORKS,
        _flags(US_FLAG),
    ),
}
HOLIDAY_NAMES = tuple(HOLIDAYS)
DEFAULT_THEMES = tuple(name for name, holiday in HOLIDAYS.items() if holiday.default_on)


def active_holiday(themes: Sequence[str], day: date) -> Holiday | None:
    """The ticked holiday whose window contains ``day``, if any.

    Overlaps go to the higher ``priority``; ties to the earlier entry.
    """
    active = [h for name, h in HOLIDAYS.items() if name in themes and h.is_active(day)]
    return max(active, key=lambda h: h.priority, default=None)


def draw_sprite(
    canvas: Any,
    rows: Sequence[str],
    palette: dict[str, RGB],
    x: int,
    y: int,
    width: int,
    height: int,
) -> None:
    """Blit ``rows`` at (x, y), clipped to the panel ('.' is transparent).

    Clipped here rather than left to the driver: the fly-by enters and
    leaves off-panel, and the test canvas records off-panel writes as bugs.
    """
    for dy, row in enumerate(rows):
        py = y + dy
        if not 0 <= py < height:
            continue
        for dx, ch in enumerate(row):
            px = x + dx
            if ch == "." or not 0 <= px < width:
                continue
            canvas.SetPixel(px, py, *palette[ch])


class HolidayOverlay:
    """Draws the active holiday's decorations and times its fly-bys.

    The only state is when the next fly-by is due and when the current one
    started. A fly-by only *starts* while a scene that allows it is up; one
    already crossing is simply not drawn over an excluded scene (a goal
    mid-pass), and its clock keeps running underneath.
    """

    def __init__(self, rng: random.Random | None = None) -> None:
        self.rng = rng or random.Random()
        self._next_flyby_at: float | None = None
        self._flyby_started: float | None = None
        self._sleigh = False

    def reset(self) -> None:
        self._next_flyby_at = None
        self._flyby_started = None

    def start_flyby(self, now: float) -> None:
        """Begin a fly-by right now -- for demo mode, which can't wait minutes."""
        self._flyby_started = now
        self._next_flyby_at = None

    def draw(
        self,
        canvas: Any,
        *,
        scene_kind: str,
        holiday: Holiday | None,
        now: float,
        width: int,
        height: int,
        min_gap_seconds: float,
        max_gap_seconds: float,
        day: date | None = None,
        favourite: str = "",
        grinch_age: float | None = None,
        sleigh: bool = False,
    ) -> bool:
        """Decorate ``canvas``; returns True while something is moving.

        ``grinch_age`` is the Christmas clock egg's run (seconds in), when one is playing.

        ``sleigh`` (Christmas Eve night) flies Santa's sleigh instead of the
        holiday's own fly-by, on its own shorter gap.

        ``day`` is the board's local date, for decorations that depend on it
        (Groundhog Day's shadow, #247); None draws them as if in year 0.
        ``favourite`` is the team the board follows, for Easter's eggs (#250).

        The caller uses that to run the frame loop fast only for the few
        seconds a fly-by is on screen, and at its normal 2fps otherwise.
        """
        if holiday is None:
            # Out of season or unticked: forget any schedule, so turning it
            # back on starts a fresh random gap instead of firing at once.
            self.reset()
            return False
        if scene_kind in NO_OVERLAY_SCENES:
            return False
        grinch_moving_now = False
        if scene_kind in CORNER_SCENES:
            if grinch_age is not None and holiday.name == "christmas":
                _draw_presents_and_snow(canvas, now, width, height, day, favourite, grinch_age)
                grinch_moving_now = grinch_moving(grinch_age, width)
            else:
                holiday.corners(canvas, now, width, height, day, favourite)
        mover = holiday.flyby
        if sleigh != self._sleigh:
            # A new night (or the morning after): neither one inherits the other's pass.
            self._sleigh = sleigh
            self.reset()
        if sleigh:
            mover = SLEIGH
            min_gap_seconds, max_gap_seconds = SLEIGH_GAP_SECONDS
        moving = self._draw_flyby(
            canvas, mover, now, width, height, min_gap_seconds, max_gap_seconds, day
        )
        return moving or grinch_moving_now

    def _draw_flyby(
        self,
        canvas: Any,
        mover: Flyby | Fireworks | Popup | Sleigh,
        now: float,
        width: int,
        height: int,
        min_gap: float,
        max_gap: float,
        day: date | None,
    ) -> bool:
        if self._flyby_started is None:
            if self._next_flyby_at is None:
                self._next_flyby_at = now + self.rng.uniform(min_gap, max_gap)
            if now < self._next_flyby_at:
                return False
            self.start_flyby(now)
        if mover.draw(canvas, now - self._flyby_started, width, height, day):
            return True
        self._flyby_started = None
        self._next_flyby_at = now + self.rng.uniform(min_gap, max_gap)
        return False
