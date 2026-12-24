"""The football screens between games (#423-#429), 128px only (decided; see
``screens_not_during_games.md``). Each is a pure function of the data and the clock.

``football/idle_screens.py`` decides when one is chosen; this draws it.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from ..football.models import FbGame
from ..football.teams import is_team, team_color
from .fonts import text_width
from .football_champion import GOLD, GOLD_LIGHT, TROPHY_MINI, draw_trophy
from .football_scenes import DIM, LIVE, RANK_COLOR, RED_ZONE, UNKNOWN_TEAM, WHITE

if TYPE_CHECKING:
    from .renderer import Renderer

LOGO_SIZE = 16
#: A wide crest on the preview (Oklahoma State's mark is about twice as wide as tall, so the 16px
#: square leaves it 8 rows high) is taken at this size, 12 rows high, if its file is there: the
#: columns beside the text have room for 24px. A crest that is not wide, or a board without the
#: size, keeps the 16px one.
WIDE_LOGO_SIZE = 24
WIDE_ASPECT = 1.5
#: Centre of the left and right logo, as the halftime card has them.
LEFT_X, RIGHT_DX = 14, 15
LOGO_CY = 13
#: The baseline of a ranked team's number under its crest on the final (the crest ends on row 19,
#: the recap line starts on row 26).
RANK_BASELINE = 25


def _dimmed(color: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
    return (int(color[0] * factor), int(color[1] * factor), int(color[2] * factor))


def _is_wide(logo: Any) -> bool:
    """Whether the lit part of ``logo`` is at least ``WIDE_ASPECT`` times wider than tall."""
    xs = [dx for dx, _, _ in logo.pixels]
    ys = [dy for _, dy, _ in logo.pixels]
    if not xs:
        return False
    return (max(xs) - min(xs) + 1) >= WIDE_ASPECT * (max(ys) - min(ys) + 1)


def draw_side_logo(
    r: Renderer,
    canvas: Any,
    abbrev: str,
    x: int,
    cy: int = LOGO_CY,
    dim: float = 1.0,
    wide_ok: bool = False,
) -> None:
    """``abbrev``'s 16px crest centred on ``x``, else the abbreviation in its colour.
    ``dim`` (0-1) darkens it: the loser of a final. ``wide_ok`` lets a wide crest use the
    larger ``WIDE_LOGO_SIZE`` file (the preview only: the other screens have no room)."""
    known = is_team(abbrev)
    logo = (
        r.football_logos.get(abbrev, LOGO_SIZE) if r.football_logos is not None and known else None
    )
    if wide_ok and logo is not None and r.football_logos is not None:
        big = r.football_logos.get(abbrev, WIDE_LOGO_SIZE)
        if big is not None and _is_wide(big):
            logo = big
    if logo is None:
        color = _dimmed(team_color(abbrev) if known else UNKNOWN_TEAM, dim)
        r.text_center(canvas, r.fonts.small, x, cy + 3, color, abbrev)
        return
    ox, oy = x - logo.width // 2, cy - logo.height // 2
    for dx, dy, color in logo.pixels:
        red, green, blue = _dimmed(color, dim)
        canvas.SetPixel(ox + dx, oy + dy, red, green, blue)


def countdown_text(seconds: float) -> str:
    """``0:42:15``: hours, minutes, seconds, never negative."""
    total = max(int(seconds), 0)
    return f"{total // 3600}:{total % 3600 // 60:02d}:{total % 60:02d}"


def kickoff_line(game: FbGame, r: Renderer) -> str:
    """``SUN 12:00 PM  FOX``: the local day and time, then the broadcast if the feed gave one."""
    if game.start_utc is None:
        return ""
    local = game.start_utc.astimezone(r.tz)
    when = f"{local:%a} {local:%I:%M %p}".replace(" 0", " ").upper()
    return f"{when}  {game.broadcasts[0].upper()}" if game.broadcasts else when


def draw_fb_countdown(r: Renderer, canvas: Any, game: FbGame, now: datetime) -> None:
    """Kickoff is close: both crests and records at the edges, ``KICKOFF IN`` over the
    countdown in the large face, the day, time and broadcast under it.

    A record or broadcast the feed did not give is left out. At 0:00:00 it holds there until
    the game is live and the board hands over to it.
    """
    canvas.Clear()
    cx = r.width // 2
    away, home = game.away, game.home
    draw_side_logo(r, canvas, away.abbrev, LEFT_X)
    draw_side_logo(r, canvas, home.abbrev, r.width - RIGHT_DX)
    r.text_center(canvas, r.fonts.tiny, cx, 7, DIM, "KICKOFF IN")
    remaining = (game.start_utc - now).total_seconds() if game.start_utc is not None else 0.0
    r.text_center(canvas, r.fonts.large, cx, 21, WHITE, countdown_text(remaining))
    line = r._fit_text(r.fonts.tiny, kickoff_line(game, r), r.width - 58)
    if line:
        r.text_center(canvas, r.fonts.tiny, cx, 31, DIM, line)
    for side, x in ((away, LEFT_X), (home, r.width - RIGHT_DX)):
        draw_record_line(r, canvas, x, side.record, side.rank)


AMBER = (255, 170, 0)


def draw_record_line(r: Renderer, canvas: Any, x: int, record: str, rank: int | None) -> None:
    """The line under a crest: the record, with a ranked college team's number in front of it in
    the badge colour (``3  9-1``), centred on ``x`` as a whole. Either may be missing; with neither
    nothing is drawn (the NFL has no ranks, so its line is just the record, as it always was)."""
    font = r.fonts.tiny
    badge = str(rank) if rank else ""
    if not badge:
        if record:
            r.text_center(canvas, font, x, 31, DIM, record)
        return
    gap = 4 if record else 0
    left = x - (text_width(font, badge) + gap + text_width(font, record)) // 2
    r.text(canvas, font, left, 31, RANK_COLOR, badge)
    if record:
        r.text(canvas, font, left + text_width(font, badge) + gap, 31, DIM, record)


#: How long the preview's top line holds the bowl's name before showing its city and network.
DETAIL_SECONDS = 3
#: The city and network line: lighter than the dim of a status line, which was hard to read.
DETAIL_COLOR = (150, 150, 150)


def preview_top_line(r: Renderer, view: Any, room: int) -> str:
    """``THU NIGHT  WEEK 12`` if it fits ``room`` px, else the tag alone, else the week."""
    tags = [f"{view.tag}  {view.week}".strip(), view.tag, view.week] if view.tag else [view.week]
    for text in tags:
        if text and text_width(r.fonts.tiny, text) <= room:
            return text
    return r._fit_text(r.fonts.tiny, tags[-1], room)


def draw_fb_preview(r: Renderer, canvas: Any, view: Any, now: datetime) -> None:
    """The favourite's next game: both crests with their records at the edges, the week (and
    a primetime or holiday tag in amber) over the day, and the kickoff time in the large face.
    Away is on the left. A record the feed did not give is left out."""
    canvas.Clear()
    cx = r.width // 2
    draw_side_logo(r, canvas, view.away, LEFT_X, wide_ok=True)
    draw_side_logo(r, canvas, view.home, r.width - RIGHT_DX, wide_ok=True)
    room = r.width - 48
    top = preview_top_line(r, view, room)
    detail = getattr(view, "detail", "")
    color = (
        AMBER if view.tag or getattr(view, "major", False) else (DETAIL_COLOR if detail else DIM)
    )
    if detail and int(now.timestamp() // DETAIL_SECONDS) % 2:
        # A postseason game's city and network take the bowl's line in turn.
        top, color = r._fit_text(r.fonts.tiny, detail, room), DETAIL_COLOR
    rivalry = getattr(view, "rivalry", "")
    if rivalry and not int(now.timestamp() // DETAIL_SECONDS) % 2:
        # A rivalry game's name leads the top line, in amber, and the week takes its turn (#561).
        top, color = r._fit_text(r.fonts.tiny, rivalry, room), AMBER
    title = bool(getattr(view, "title", False))
    if title and top and top == view.week:
        # The championship game's name shimmers gold with a small trophy either side (#641).
        color = GOLD if int(now.timestamp()) % 2 else GOLD_LIGHT
    if top:
        r.text_center(canvas, r.fonts.tiny, cx, 7, color, top)
        if title and top == view.week:
            half = text_width(r.fonts.tiny, top) // 2 + 3
            draw_trophy(canvas, TROPHY_MINI, cx - half - 5, 2)
            draw_trophy(canvas, TROPHY_MINI, cx + half, 2)
    local = view.start_utc.astimezone(r.tz)
    day = getattr(view, "day", "") or f"{local:%a} {local.month}/{local.day}".upper()
    r.text_center(canvas, r.fonts.small, cx, 16, WHITE, day)
    # A placeholder kickoff (a bowl not slotted yet) would draw a time that is not real.
    when = f"{local:%I:%M %p}".lstrip("0") if getattr(view, "time_known", True) else "TBD"
    r.text_center(canvas, r.fonts.large, cx, 28, WHITE, when)
    sides = (
        (view.away_record, getattr(view, "away_rank", None), LEFT_X),
        (view.home_record, getattr(view, "home_rank", None), r.width - RIGHT_DX),
    )
    for record, rank, x in sides:
        draw_record_line(r, canvas, x, record, rank)


def next_game_line(view: Any, team: str, r: Renderer) -> str:
    """``SUN 11/22 AT DAL`` (away) or ``SUN 11/22 VS DAL`` (home), in the board's zone."""
    local = view.start_utc.astimezone(r.tz)
    day = f"{local:%a} {local.month}/{local.day}".upper()
    if view.away == team:
        return f"{day} AT {view.home}"
    return f"{day} VS {view.away}"


def draw_fb_bye(r: Renderer, canvas: Any, view: Any, now: datetime) -> None:
    """The favourite's bye week: its crest, ``BYE WEEK`` in its colour and, when the schedule
    knows it, ``NEXT GAME`` over the day and opponent. Without a next game the title is centred
    on its own."""
    canvas.Clear()
    draw_side_logo(r, canvas, view.team, LEFT_X, 16)
    left = LEFT_X + 14
    cx = (left + r.width - 4) // 2
    color = team_color(view.team) if is_team(view.team) else WHITE
    if view.next_game is None:
        r.text_center(canvas, r.fonts.large, cx, 21, color, "BYE WEEK")
        return
    r.text_center(canvas, r.fonts.large, cx, 15, color, "BYE WEEK")
    r.text_center(canvas, r.fonts.tiny, cx, 24, DIM, "NEXT GAME")
    line = r._fit_text(
        r.fonts.small, next_game_line(view.next_game, view.team, r), r.width - left - 4
    )
    r.text_center(canvas, r.fonts.small, cx, 31, WHITE, line)


#: The loser's crest, as a fraction of its brightness.
LOSER_DIM = 0.4
RECAP_GAP = 2  # px between recap entries (on top of the font's own spacing)


def recap_segments(r: Renderer, view: Any, room: int) -> list[tuple[str, tuple[int, int, int]]]:
    """The recap entries that fit ``room`` px as (text, colour), best first. A surname too long
    for the row on its own is cut to fit; no leaders at all gives the margin line instead."""
    font = r.fonts.tiny
    segments = [(f"{line.surname} {line.yards} YD", team_color(line.team)) for line in view.recap]
    if not segments:
        return [(view.margin, DIM)]
    chosen: list[tuple[str, tuple[int, int, int]]] = []
    used = 0
    for text, color in segments:
        width = text_width(font, text) + (RECAP_GAP * 2 if chosen else 0)
        if used + width > room:
            break
        chosen.append((text, color))
        used += width
    if not chosen:
        text, color = segments[0]
        chosen.append((r._fit_text(font, text, room), color))
    return chosen


def draw_fb_final(r: Renderer, canvas: Any, view: Any, now: datetime) -> None:
    """The favourite's final, held after the game: both crests (the loser's dimmed), ``FINAL``
    over the score in the large face, and the recap across the bottom -- the game's top
    passer, rusher and receiver as far as they fit, each in his team's colour, else the margin."""
    canvas.Clear()
    game = view.game
    cx = r.width // 2
    away_dim = LOSER_DIM if game.away.winner is False or game.away.score < game.home.score else 1.0
    home_dim = LOSER_DIM if game.home.winner is False or game.home.score < game.away.score else 1.0
    draw_side_logo(r, canvas, game.away.abbrev, LEFT_X, 12, away_dim)
    draw_side_logo(r, canvas, game.home.abbrev, r.width - RIGHT_DX, 12, home_dim)
    # A ranked college team's number under its crest (#550), dimmed with the loser's crest. Just the
    # number, like every other badge: a mockup of ``#3`` in the 4x6 face read as a blob.
    for side, x, dim in ((game.away, LEFT_X, away_dim), (game.home, r.width - RIGHT_DX, home_dim)):
        if side.rank:
            r.text_center(
                canvas, r.fonts.tiny, x, RANK_BASELINE, _dimmed(RANK_COLOR, dim), str(side.rank)
            )
    r.text_center(canvas, r.fonts.tiny, cx, 7, DIM, view.status)
    r.text_center(canvas, r.fonts.large, cx, 21, WHITE, f"{game.away.score} - {game.home.score}")
    segments = recap_segments(r, view, r.width - 4)
    total = sum(text_width(r.fonts.tiny, t) for t, _ in segments) + RECAP_GAP * 2 * (
        len(segments) - 1
    )
    x = (r.width - total) // 2
    for text, color in segments:
        r.text(canvas, r.fonts.tiny, x, 31, color, text)
        x += text_width(r.fonts.tiny, text) + RECAP_GAP * 2


def _team_ink(abbrev: str, factor: float) -> tuple[int, int, int]:
    return _dimmed(team_color(abbrev) if is_team(abbrev) else UNKNOWN_TEAM, factor)


def _table_header(r: Renderer, canvas: Any, title: str, sub: str) -> None:
    r.text(canvas, r.fonts.tiny, 3, 6, AMBER, title)
    if sub:
        r.text_right(canvas, r.fonts.tiny, r.width - 3, 6, DIM, sub)


def _marker(r: Renderer, canvas: Any, abbrev: str, x: int, y: int) -> None:
    """The little team-colour chip beside a row."""
    for dy in (-4, -3, -2):
        r.hline(canvas, x, x + 2, y + dy, _team_ink(abbrev, 1.0))


def draw_fb_standings(r: Renderer, canvas: Any, view: Any, page: int = 0) -> None:
    """Page 0: the favourite's division (rank, team, record, streak, points for-against).
    Page 1: the conference's seven seeds with the cut line and the first team out. The favourite
    is white with a bar at the edge; the others are dimmed team colours. A view without seeds
    has the division page only."""
    canvas.Clear()
    if page == 1 and view.seeds:
        _draw_conference(r, canvas, view)
    else:
        _draw_division(r, canvas, view)


def _draw_division(r: Renderer, canvas: Any, view: Any) -> None:
    _table_header(r, canvas, view.division_name, view.week)
    font = r.fonts.tiny
    for i, row in enumerate(view.division[:4]):
        y = 13 + i * 6
        mine = row.team == view.team
        ink = WHITE if mine else DIM
        _marker(r, canvas, row.team, 7, y)
        r.text(canvas, font, 14, y, ink, str(i + 1))
        r.text(canvas, font, 24, y, _team_ink(row.team, 1.0 if mine else 0.7), row.team)
        r.text(canvas, font, 48, y, ink, row.overall)
        streak = (LIVE if row.streak.startswith("W") else RED_ZONE) if row.streak else ink
        r.text(canvas, font, 80, y, streak, row.streak)
        r.text(canvas, font, 94, y, ink, f"{row.points_for}-{row.points_against}")
        if mine:
            r.vline(canvas, 3, y - 5, y, WHITE)
    if len(view.seeds) > 0:
        r.hline(canvas, 60, 61, r.height - 1, DIM)  # page 1 of 2
        r.hline(canvas, 66, 67, r.height - 1, _dimmed(DIM, 0.35))


CUT_COLOR = (153, 102, 0)  # the amber cut line, dimmed


def _draw_conference(r: Renderer, canvas: Any, view: Any) -> None:
    _table_header(r, canvas, f"{view.conference} SEEDS", view.week)
    font = r.fonts.tiny
    columns = ((view.seeds[:4], 4, 0), (view.seeds[4:], 68, 4))
    for rows, x0, first in columns:
        for i, row in enumerate(rows):
            y = 13 + i * 6
            mine = row.team == view.team
            ink = WHITE if mine else DIM
            r.text(canvas, font, x0, y, ink, str(first + i + 1))
            r.text(canvas, font, x0 + 8, y, _team_ink(row.team, 1.0 if mine else 0.7), row.team)
            r.text(canvas, font, x0 + 28, y, ink, row.overall)
            if mine:
                r.vline(canvas, x0 - 3, y - 5, y, WHITE)
    r.hline(canvas, 68, 124, 26, CUT_COLOR)
    out = view.first_out
    if out is not None:
        mine = out.team == view.team
        seed = out.seed if out.seed is not None else PLAYOFF_NEXT
        text = f"{seed} {out.team} {out.overall}"
        r.text(canvas, font, 68, 31, WHITE if mine else DIM, text)
        if mine:
            r.vline(canvas, 65, 26, 31, WHITE)
    r.hline(canvas, 60, 61, r.height - 1, _dimmed(DIM, 0.35))
    r.hline(canvas, 66, 67, r.height - 1, DIM)


PLAYOFF_NEXT = 8


CELL_W = 31
#: A cell's two lines (away over home): the baselines of the first and second row of cells.
WEEK_TOPS = (7, 24)
WEEK_RULE_Y = 17


def kickoff_hour(game: Any, r: Renderer) -> str:
    """``4P``: the kickoff hour in the board's zone; a cell is too narrow for minutes."""
    if game.start_utc is None:
        return ""
    local = game.start_utc.astimezone(r.tz)
    hour = local.hour % 12 or 12
    return f"{hour}{'A' if local.hour < 12 else 'P'}"


def _draw_cell(r: Renderer, canvas: Any, game: Any, x: int, top: int) -> None:
    font = r.fonts.tiny
    final, live = game.is_final, game.is_live
    scores = (game.away.score, game.home.score)
    for j, (side, score) in enumerate(((game.away, scores[0]), (game.home, scores[1]))):
        y = top + j * 6
        winner = final and score == max(scores) and scores[0] != scores[1]
        dim = 0.55 if final and not winner else 1.0
        r.text(canvas, font, x, y, _team_ink(side.abbrev, dim), side.abbrev)
        if final:
            r.text_right(canvas, font, x + 24, y, WHITE if winner else DIM, str(score))
        elif live:
            r.text_right(canvas, font, x + 24, y, LIVE, str(score))
    if not (final or live):
        r.text_right(canvas, font, x + 24, top, DIM, kickoff_hour(game, r))


def draw_fb_week(r: Renderer, canvas: Any, view: Any, page: int = 0) -> None:
    """The week's games, eight a page in two rows of four cells, away over home: a final with
    the winner bright and the loser dim, a live game's score in green, a game to come with its
    kickoff hour. Fewer than eight games fill from the top left."""
    canvas.Clear()
    games = view.page(min(max(page, 0), view.pages - 1))
    for i, game in enumerate(games):
        col, row = i % 4, i // 4
        _draw_cell(r, canvas, game, 3 + col * CELL_W, WEEK_TOPS[row])
    if len(games) > 4:
        r.hline(canvas, 0, r.width - 1, WEEK_RULE_Y, _dimmed(DIM, 0.35))
    if view.pages > 1:
        for n in range(view.pages):
            r.hline(
                canvas,
                60 + n * 6,
                61 + n * 6,
                r.height - 1,
                DIM if n == page else _dimmed(DIM, 0.35),
            )


def schedule_time(row: Any, r: Renderer) -> str:
    """``12:00P``: the kickoff in the board's zone, the AM/PM as one letter."""
    local = row.start_utc.astimezone(r.tz)
    return f"{local.hour % 12 or 12}:{local.minute:02d}{'A' if local.hour < 12 else 'P'}"


def draw_fb_schedule(r: Renderer, canvas: Any, view: Any, now: datetime) -> None:
    """The favourite's next games, one a row: week, day, ``AT``/``VS``, a chip in the
    opponent's colour and its abbreviation, and the kickoff time. The tiny font has no ``@``."""
    canvas.Clear()
    font = r.fonts.tiny
    title = f"{view.team}  NEXT"
    color = team_color(view.team) if is_team(view.team) else WHITE
    r.text(canvas, font, 3, 6, color, title)
    for i, row in enumerate(view.rows):
        y = 14 + i * 8
        local = row.start_utc.astimezone(r.tz)
        r.text(canvas, font, 4, y, DIM, f"WK{row.week}")
        r.text(canvas, font, 24, y, WHITE, f"{local:%a} {local.month}/{local.day:02d}".upper())
        r.text(canvas, font, 62, y, DIM, "VS" if row.home else "AT")
        _marker(r, canvas, row.opponent, 78, y)
        r.text(canvas, font, 84, y, _team_ink(row.opponent, 1.0), row.opponent)
        r.text_right(canvas, font, r.width - 3, y, WHITE, schedule_time(row, r))


# -- the red zone alert -------------------------------------------------------------------------

#: How long one pulse of ``RED ZONE`` lasts (bright then dim), in seconds.
RED_ZONE_PULSE = 1.0


def redzone_side(game: FbGame) -> str:
    """Which side has the ball in the red zone: ``away`` or ``home`` (``home`` if the feed does
    not say, which only happens on a game the alert would not have been made for)."""
    sit = game.situation
    if sit is not None and sit.possession_team_id == game.away.espn_id:
        return "away"
    return "home"


def draw_fb_redzone(r: Renderer, canvas: Any, game: FbGame, seconds: float) -> None:
    """A team has driven inside the 20: both crests at the edges (the attacking team's bright, the
    other's dimmed) with their scores beneath, ``RED ZONE`` pulsing over the down and distance in
    the large face, and where the ball is under that. Drawn over the idle screens, 128px only.
    """
    canvas.Clear()
    cx = r.width // 2
    away, home = game.away, game.home
    attacking = redzone_side(game)
    for side, x, name in ((away, LEFT_X, "away"), (home, r.width - RIGHT_DX, "home")):
        draw_side_logo(r, canvas, side.abbrev, x, dim=1.0 if name == attacking else 0.4)
        r.text_center(
            canvas, r.fonts.tiny, x, 31, WHITE if name == attacking else DIM, str(side.score)
        )
    pulse = (seconds % RED_ZONE_PULSE) < RED_ZONE_PULSE / 2
    r.text_center(
        canvas, r.fonts.tiny, cx, 7, RED_ZONE if pulse else _dimmed(RED_ZONE, 0.45), "RED ZONE"
    )
    sit = game.situation
    down = sit.short_down_distance_text if sit is not None else ""
    r.text_center(canvas, r.fonts.large, cx, 21, WHITE, down.upper() or "RED ZONE")
    spot = (
        f"{(away if attacking == 'away' else home).abbrev} BALL ON {sit.possession_text}"
        if sit and sit.possession_text
        else ""
    )
    spot = r._fit_text(r.fonts.tiny, spot.upper(), r.width - 58)
    if spot:
        r.text_center(canvas, r.fonts.tiny, cx, 31, _dimmed(WHITE, 0.62), spot)
