"""The alert pop-in (#655, docs/integrations-design.md section 4), drawn over the finished scene.

Two presentations of one message, chosen when the alert starts (``alerts.BAND`` / ``alerts.CARD``):

* **band**, over a live game: a strip along the bottom, icon left and the words beside it. It covers
  only the status line, so the score, the logos and the field stay readable.
* **card**, over anything else: the whole panel, the icon doubled beside the title and words.

Both slide in and out over ``alerts.SLIDE_SECONDS`` and hold still between, and both are a pure
function of ``age``. Everything is clipped to the panel, so a frame never records off-panel pixels.
Text appears only once the shape has settled: ``DrawText`` runs in C++ on the real panel and
can't be clipped here, so a half-slid line of text would write off the edge.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .. import alerts
from ..alerts import Alert
from . import alert_icons
from .fonts import text_width

if TYPE_CHECKING:
    from .renderer import Renderer

RGB = tuple[int, int, int]

WHITE: RGB = (255, 255, 255)
BLACK: RGB = (0, 0, 0)

#: The band's height: an accent rule, a blank row, then the 9px icon.
BAND_HEIGHT = 11
BAND_TEXT_BASELINE_FROM_BOTTOM = 2  # the status line's own baseline (H - 2)
BAND_ICON_X = 2
BAND_TEXT_X = BAND_ICON_X + alert_icons.SIZE + 3
CARD_ICON_SCALE = 2
CARD_ICON_X = 5


def draw(r: Renderer, canvas: Any, alert: Alert, presentation: str, age: float) -> None:
    """Draw ``alert`` at ``age`` seconds over what is already on ``canvas``."""
    fraction = alerts.shown_fraction(age, alert.seconds)
    if fraction <= 0:
        return
    if presentation == alerts.CARD:
        _card(r, canvas, alert, fraction)
    else:
        _band(r, canvas, alert, fraction)


# -- the band ------------------------------------------------------------------------------------


def _band(r: Renderer, canvas: Any, alert: Alert, fraction: float) -> None:
    width, height = r.width, r.height
    rows = round(fraction * BAND_HEIGHT)
    if rows <= 0:
        return
    top = height - rows
    for y in range(top, height):
        r.hline(canvas, 0, width - 1, y, BLACK)
    r.hline(canvas, 0, width - 1, top, alert.color)
    icon_top = top + BAND_HEIGHT - alert_icons.SIZE  # rides up with the band
    alert_icons.draw_icon(canvas, alert.icon, alert.color, BAND_ICON_X, icon_top, width, height)
    if fraction < 1:
        return
    room = width - BAND_TEXT_X - 2
    font = r.fonts.small
    baseline = height - BAND_TEXT_BASELINE_FROM_BOTTOM
    lead = f"{alert.title} " if alert.title else ""
    if lead and text_width(font, lead + alert.text) <= room:
        r.text(canvas, font, BAND_TEXT_X, baseline, alert.color, lead)
        r.text(canvas, font, BAND_TEXT_X + text_width(font, lead), baseline, WHITE, alert.text)
        return
    r.text(canvas, font, BAND_TEXT_X, baseline, WHITE, _cut(font, alert.text, room))


# -- the card ------------------------------------------------------------------------------------


def _card(r: Renderer, canvas: Any, alert: Alert, fraction: float) -> None:
    width, height = r.width, r.height
    if fraction < 1:
        # A shutter opening from the middle: black rows with an accent rule on each edge.
        rows = round(fraction * height)
        if rows <= 0:
            return
        y0 = (height - rows) // 2
        y1 = y0 + rows - 1
        for y in range(y0, y1 + 1):
            r.hline(canvas, 0, width - 1, y, BLACK)
        r.hline(canvas, 0, width - 1, y0, alert.color)
        r.hline(canvas, 0, width - 1, y1, alert.color)
        return
    canvas.Clear()
    r.hline(canvas, 0, width - 1, 0, alert.color)
    r.hline(canvas, 0, width - 1, height - 1, alert.color)
    icon_size = alert_icons.SIZE * CARD_ICON_SCALE
    has_icon = width >= 128
    if has_icon:
        alert_icons.draw_icon(
            canvas,
            alert.icon,
            alert.color,
            CARD_ICON_X,
            (height - icon_size) // 2,
            width,
            height,
            CARD_ICON_SCALE,
        )
        left = CARD_ICON_X + icon_size + 6
    else:
        left = 2
    room = width - left - 2
    centre = left + room // 2
    fonts = [r.fonts.large, r.fonts.medium, r.fonts.small]
    if alert.title:
        title = _cut(r.fonts.medium, alert.title, room)
        r.text_center(canvas, r.fonts.medium, centre, 12, alert.color, title)
        font, text = _fit(alert.text, fonts, room)
        r.text_center(canvas, font, centre, 27 if font is r.fonts.large else 26, WHITE, text)
    else:
        font, text = _fit(alert.text, fonts, room)
        r.text_center(canvas, font, centre, 22 if font is r.fonts.large else 20, WHITE, text)


# -- text helpers --------------------------------------------------------------------------------


def _cut(font: Any, text: str, room: int) -> str:
    while text and text_width(font, text) > room:
        text = text[:-1]
    return text.rstrip()


def _fit(text: str, fonts: list[Any], room: int) -> tuple[Any, str]:
    """The first (largest) font the text fits in, else the smallest with the text cut."""
    for font in fonts:
        if text_width(font, text) <= room:
            return font, text
    return fonts[-1], _cut(fonts[-1], text, room)
