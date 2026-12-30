"""The extra point: the kick after a touchdown, through the uprights or wide of them.

One screen, between the touchdown's celebration and its detail. The ball is kicked from the 15
toward the posts and the band reads ``EXTRA POINT``, then ``PAT GOOD`` or ``PAT NO GOOD`` with
the new score, scoring team first. The feed gives no direction for a miss, so it is drawn veering
wide, low under the crossbar. The favourite's made kick flashes the posts; a followed team's does
not. A pure function of the seconds since the stage began.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..football.director import EVENT
from ..football.events import ExtraPoint, Scope
from ..football.geometry import (
    AWAY,
    HOME,
    FieldLayout,
    arc_height,
    arc_point,
    drive_direction,
    lane_y,
)
from . import football_field as ff
from .fonts import text_width
from .football_fieldgoal import THROUGH, YELLOW, behind_posts, draw_posts
from .football_pass import draw_dotted_arc
from .football_plays import GAIN, LOSS, WHITE, event_screen, r_fit

if TYPE_CHECKING:
    from ..scene import Scene
    from .renderer import Renderer

KICK_START, KICK_END = 0.10, 0.55
#: Yards from the goal line the kick is taken from.
SPOT = 15


def score_line(scene: Scene) -> str:
    """``ATL 7  CIN 0``: the scoring team first."""
    game, event = scene.fb_game, scene.fb_event
    pairs = [(game.away.abbrev, event.away_score), (game.home.abbrev, event.home_score)]
    if event.team == game.home.abbrev:
        pairs.reverse()
    return "  ".join(f"{team} {score}" for team, score in pairs)


@event_screen(ExtraPoint, EVENT)
def draw_extra_point(r: Renderer, canvas: Any, scene: Scene) -> None:
    game, event = scene.fb_game, scene.fb_event
    canvas.Clear()
    layout = FieldLayout.for_panel(r.width)
    side = HOME if event.team == game.home.abbrev else AWAY
    direction = drive_direction(side)
    spot = float(100 - SPOT if side == HOME else SPOT)
    first, last = layout.end_zone_columns(AWAY if side == HOME else HOME)
    share = 1.0 if scene.fb_seconds <= 0 else max(0.0, scene.fb_elapsed / scene.fb_seconds)

    ff.draw_field(
        r, canvas, layout, game.home.abbrev, game.away.abbrev, side, logos=r.football_logos
    )
    draw_posts(r, canvas, layout, side, YELLOW, flash=False)

    y = lane_y("middle", direction, layout)
    start_x, upright_x = layout.x(spot), float((first + last) // 2)
    far_x = start_x + (upright_x - start_x) / THROUGH
    height = min(arc_height(abs(upright_x - start_x)) * 1.4, y - layout.top - 3)
    t = min(1.0, max(0.0, (share - KICK_START) / (KICK_END - KICK_START)))
    x, by = arc_point(start_x, far_x, y, height, t)
    end_y = y
    if event.good:
        x = behind_posts(layout, side, x)
    else:  # it veers low, under the crossbar, as a missed field goal does
        far_x, end_y = upright_x - direction * 2, float(layout.bottom - 2)
        x = start_x + (far_x - start_x) * t
        by = y - height * 4 * t * (1 - t) + (end_y - y) * t
    if 0.0 < t < 1.0:
        draw_dotted_arc(canvas, layout, spot, layout.yard_at(far_x), y, end_y, height, t)
    ball = ff.BALL if event.good else LOSS
    ff.draw_ball(canvas, layout, layout.yard_at(x), by, ball)

    landed = share >= KICK_END
    if landed and event.good and event.scope == Scope.FULL:
        draw_posts(r, canvas, layout, side, YELLOW, flash=int(share * 12) % 2 == 0)
    font = r.fonts.tiny
    if not landed:
        r.text(canvas, font, 1, 6, WHITE, r_fit("EXTRA POINT", r.width - 2, font))
        return
    color = GAIN if event.good else LOSS
    label = "PAT GOOD" if event.good else "PAT NO GOOD"
    r.text(canvas, font, 1, 6, color, label)
    score = score_line(scene)
    if text_width(font, label) + 6 + text_width(font, score) <= r.width - 2:
        r.text_right(canvas, font, r.width - 1, 6, WHITE, score)
