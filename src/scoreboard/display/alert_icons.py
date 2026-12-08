"""The pixel icons for alerts (#655): ten 9x9 shapes, one colour each, drawn through ``SetPixel``.

``#`` is lit, ``.`` is transparent. The band draws them as they are; the full-screen card draws them
doubled. The colour comes from the alert's profile, so the same shape serves every profile.
"""

from __future__ import annotations

from typing import Any

from .. import alert_icon_store
from .holiday import draw_sprite

RGB = tuple[int, int, int]

SIZE = 9

ICON_ROWS: dict[str, tuple[str, ...]] = {
    "check": (
        ".........",
        "........#",
        ".......##",
        "#.....##.",
        "##...##..",
        ".##.##...",
        "..###....",
        "...#.....",
        ".........",
    ),
    "warning": (
        "....#....",
        "...###...",
        "...#.#...",
        "..##.##..",
        "..#...#..",
        ".##.#.##.",
        ".#..#..#.",
        "##.....##",
        "#########",
    ),
    "error": (
        "..#####..",
        ".#.....#.",
        "#.#...#.#",
        "#..#.#..#",
        "#...#...#",
        "#..#.#..#",
        "#.#...#.#",
        ".#.....#.",
        "..#####..",
    ),
    "info": (
        "..#####..",
        ".#.....#.",
        "#...#...#",
        "#.......#",
        "#...#...#",
        "#...#...#",
        "#...#...#",
        ".#.....#.",
        "..#####..",
    ),
    "printer": (
        "..#####..",
        "..#...#..",
        "#########",
        "#.......#",
        "#.....#.#",
        "#########",
        "..#...#..",
        "..#####..",
        ".........",
    ),
    "bell": (
        "....#....",
        "...###...",
        "..#####..",
        "..#####..",
        ".#######.",
        ".#######.",
        "#########",
        "....#....",
        ".........",
    ),
    "door": (
        ".#######.",
        ".#.....#.",
        ".#.....#.",
        ".#....##.",
        ".#.....#.",
        ".#.....#.",
        ".#.....#.",
        "#########",
        ".........",
    ),
    "washer": (
        "#########",
        "#.#.....#",
        "#########",
        "#..###..#",
        "#.#...#.#",
        "#.#...#.#",
        "#..###..#",
        "#########",
        ".........",
    ),
    "heart": (
        ".##...##.",
        "####.####",
        "#########",
        "#########",
        ".#######.",
        "..#####..",
        "...###...",
        "....#....",
        ".........",
    ),
    "star": (
        "....#....",
        "....#....",
        "...###...",
        "#########",
        ".#######.",
        "..#####..",
        "..##.##..",
        ".##...##.",
        ".#.....#.",
    ),
}


def rows_for(icon: str, scale: int = 1) -> tuple[str, ...]:
    """The icon's rows, each pixel repeated ``scale`` times; unknown names are ``info``.

    ``custom:<profile>`` is the picture uploaded for that profile (``alert_icon_store``); with
    none stored it is ``info`` too, so a deleted upload never leaves a blank icon."""
    base = None
    if icon.startswith(alert_icon_store.PREFIX):
        base = alert_icon_store.load(icon[len(alert_icon_store.PREFIX) :])
    base = base or ICON_ROWS.get(icon, ICON_ROWS["info"])
    if scale == 1:
        return base
    return tuple("".join(ch * scale for ch in row) for row in base for _ in range(scale))


def draw_icon(
    canvas: Any,
    icon: str,
    colour: RGB,
    x: int,
    y: int,
    width: int,
    height: int,
    scale: int = 1,
) -> None:
    """Blit ``icon`` with its top-left at (x, y), clipped to the panel."""
    draw_sprite(canvas, rows_for(icon, scale), {"#": colour}, x, y, width, height)
