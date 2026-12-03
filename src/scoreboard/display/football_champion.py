"""The national champion screen and the title game's trophy (#641).

When the Playoff's championship game goes final, ``NATIONAL CHAMPIONS`` in gold over the winner in
its own colours, a trophy at each edge and confetti twinkling, then the score line. The same trophy
(small) sits beside the title game's name on its preview. Everything is a pure function of the game
and the seconds the screen has been up; the confetti steps twice a second like the date screen's.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..football.bowls import winner_of
from ..football.models import FbGame
from . import football_scenes as fs
from .fonts import text_width

if TYPE_CHECKING:
    from .renderer import Renderer

GOLD = (255, 200, 40)
GOLD_LIGHT = (255, 235, 150)
GOLD_DARK = (170, 120, 10)
WHITE = (255, 255, 255)

#: ``#`` body, ``h`` highlight, ``d`` shade; 11 wide.
TROPHY = (
    ".#########.",
    "###hh######",
    "#.#hh####.#",
    "#.#h#####.#",
    ".##h####d#.",
    "...#####d..",
    "....###d...",
    ".....#d....",
    ".....#.....",
    "...#####...",
    "..#######..",
)
#: The little one beside the preview's top line; 5 wide.
TROPHY_MINI = (
    "#####",
    "#h###",
    ".###.",
    "..#..",
    ".###.",
)
CONFETTI = ((255, 80, 80), (80, 200, 255), (255, 230, 80), (120, 255, 120), (255, 255, 255))


def draw_trophy(canvas: Any, art: tuple[str, ...], x: int, y: int, shimmer: bool = False) -> None:
    for dy, row in enumerate(art):
        for dx, ch in enumerate(row):
            if ch == ".":
                continue
            color = {"h": GOLD_LIGHT, "d": GOLD_DARK}.get(ch, GOLD)
            if shimmer and ch == "h":
                color = WHITE
            canvas.SetPixel(x + dx, y + dy, *color)


def draw_fb_champion(r: Renderer, canvas: Any, game: FbGame, seconds: float) -> None:
    canvas.Clear()
    cx = r.width // 2
    tick = int(seconds * 2)
    twinkle = tick % 2 == 0
    _confetti(r, canvas, tick)
    for x in (4, r.width - 4 - len(TROPHY[0])):
        draw_trophy(canvas, TROPHY, x, 10, shimmer=twinkle)
    header = "NATIONAL CHAMPIONS"
    font = r.fonts.small if text_width(r.fonts.small, header) <= r.width - 36 else r.fonts.tiny
    r.text_center(canvas, font, cx, 8, GOLD if twinkle else GOLD_LIGHT, header)
    winner = winner_of(game)
    if winner is None:
        r.text_center(canvas, r.fonts.large, cx, 22, WHITE, "CFP CHAMPIONSHIP")
        return
    r.text_center(canvas, r.fonts.large, cx, 22, fs.side_color(winner), winner.abbrev)
    loser = game.home if winner is game.away else game.away
    line = f"{winner.abbrev} {winner.score}  {loser.abbrev} {loser.score}"
    r.text_center(canvas, r.fonts.tiny, cx, 31, WHITE, line)


def _confetti(r: Renderer, canvas: Any, tick: int) -> None:
    """Pixels in the edge bands that move every half second, a fixed pattern per step."""
    for i in range(14):
        x = (i * 37 + tick * 11) % 22
        x = x if i % 2 == 0 else r.width - 1 - x
        y = (i * 11 + tick * 7) % 32
        canvas.SetPixel(x, y, *CONFETTI[(i + tick) % len(CONFETTI)])
