"""Drawing the scoreboard onto a matrix canvas.

The layout targets the default 128x32 chain (two 64x32 panels) but is
computed from the canvas size, so a 64x32 or 128x64 panel still renders
sensibly -- just with less or more breathing room.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

from .. import blowout
from ..hockey.models import (
    Game,
    GameStats,
    GoalEvent,
    MeetingResult,
    SeasonSeriesRecord,
    Shootout,
    ShootoutState,
    ShotMap,
    StandingsRow,
    Star,
    Streak,
    TeamLeaders,
)
from ..important_dates import DateView, countdown_text, years_text
from ..stocks import DETAIL_CHAR_WIDTH, GAP, StockView, block_width, scrolls, strip_width
from ..tiles import TileView
from . import alert_icons, date_icons, goal_light
from . import penalty as penalty_screen
from .fonts import FontSet, text_width
from .logos import Logo, LogoLibrary, LogoSet
from .teams import team_color, team_name

log = logging.getLogger(__name__)

WHITE = (255, 255, 255)
DIM = (48, 48, 48)
LIVE = (0, 235, 90)
INTERMISSION = (255, 170, 0)
FINAL = (150, 150, 150)
PREGAME = (90, 180, 255)
ACCENT = (255, 210, 0)
SUBDUED = (110, 110, 110)
#: The playoff line (#298): visible, but quieter than any text beside it.
PLAYOFF_LINE = (150, 40, 40)
#: A past meeting lost (#168); a win reuses LIVE's green.
LOSS = (235, 50, 50)
#: The GOAL screen's two coloured lines (#265): GOAL, then the scoring team.
GOAL_BASELINE = 11
GOAL_TEAM_BASELINE = 19


#: An inclusive pixel box: (x0, y0, x1, y1).
Rect = tuple[int, int, int, int]


class Renderer:
    #: Blank columns kept either side of the streak tag where it breaks the rule (#333).
    STREAK_GAP = 2

    def __init__(
        self,
        graphics: Any,
        fonts: FontSet,
        width: int,
        height: int,
        tz: ZoneInfo,
        logos: LogoLibrary | None = None,
    ) -> None:
        self.g = graphics
        self.fonts = fonts
        self.width = width
        self.height = height
        self.tz = tz
        self.logos = logos
        #: The football's logos at several sizes (#349), kept apart from the hockey's because the
        #: abbreviations overlap. ``None`` with logos switched off or in hockey mode.
        self.football_logos: LogoSet | None = None
        #: The FBS's crests (#541), swapped in for ``football_logos`` while a college scene is
        #: drawn.
        self.college_logos: LogoSet | None = None
        self._colors: dict[tuple[int, int, int], Any] = {}
        #: goal_light's GOAL letters, rasterised once.
        self.goal_glyphs: dict[str, Any] = {}

    # -- primitives ------------------------------------------------------

    def color(self, rgb: tuple[int, int, int]) -> Any:
        """Cache Color objects; the backend allocates on construction."""
        if rgb not in self._colors:
            self._colors[rgb] = self.g.Color(*rgb)
        return self._colors[rgb]

    def text(
        self, canvas: Any, font: Any, x: int, y: int, rgb: tuple[int, int, int], s: str
    ) -> int:
        return self.g.DrawText(canvas, font, x, y, self.color(rgb), s)

    def text_right(self, canvas: Any, font: Any, right: int, y: int, rgb, s: str) -> int:
        return self.text(canvas, font, right - text_width(font, s), y, rgb, s)

    def text_center(self, canvas: Any, font: Any, cx: int, y: int, rgb, s: str) -> int:
        return self.text(canvas, font, cx - text_width(font, s) // 2, y, rgb, s)

    def hline(self, canvas: Any, x0: int, x1: int, y: int, rgb: tuple[int, int, int]) -> None:
        self.g.DrawLine(canvas, x0, y, x1, y, self.color(rgb))

    def vline(self, canvas: Any, x: int, y0: int, y1: int, rgb: tuple[int, int, int]) -> None:
        self.g.DrawLine(canvas, x, y0, x, y1, self.color(rgb))

    def draw_logo(
        self, canvas: Any, logo: Logo, x: int, y: int, *, skip_left: int = 0, skip_right: int = 0
    ) -> None:
        """Draw ``logo`` at ``(x, y)``, optionally cropping columns off one edge.

        ``skip_left``/``skip_right`` drop that many source columns from the
        logo's centre-facing edge, so it can stay flush against the panel's
        outer edge while cropped -- see ``_logo_span`` (#38).
        """
        lo, hi = skip_left, logo.width - skip_right
        for dx, dy, (r, g, b) in logo.pixels:
            if lo <= dx < hi:
                canvas.SetPixel(x + dx, y + dy, r, g, b)

    #: Minimum width reserved for the score/divider/status column between
    #: the two logos. A 128-wide panel (two chained 64x32 panels) has ample
    #: room and this never binds -- both logos draw in full, same as always.
    #: A single 64x32 panel doesn't: two full 32px logos would leave zero
    #: room for scores, so each logo crops its centre-facing edge instead of
    #: shrinking, down to half its width and no further (#38).
    _LOGO_MIN_MIDDLE = 32

    def _logo_span(self, away: Logo, home: Logo) -> tuple[int, int, int, int]:
        """How much of each logo to show, and the resulting middle column.

        Returns ``(away_visible, home_visible, left, right)``. Each logo
        stays flush against its panel edge; only its centre-facing edge is
        cropped, so what's lost is the part nearest the score column, not
        the recognisable outer silhouette.
        """
        per_side = (self.width - self._LOGO_MIN_MIDDLE) // 2
        away_visible = max(away.width // 2, min(away.width, per_side))
        home_visible = max(home.width // 2, min(home.width, per_side))
        return away_visible, home_visible, away_visible, self.width - home_visible

    def _draw_logos(self, canvas: Any, away: Logo, home: Logo) -> tuple[int, int]:
        """Draw both logos flush to their edges, cropped per ``_logo_span``.

        Returns ``(left, right)``: the x-range left over for everything else.
        """
        away_visible, home_visible, left, right = self._logo_span(away, home)
        self.draw_logo(
            canvas,
            away,
            0,
            (self.height - away.height) // 2,
            skip_right=away.width - away_visible,
        )
        self.draw_logo(
            canvas,
            home,
            self.width - home.width,
            (self.height - home.height) // 2,
            skip_left=home.width - home_visible,
        )
        return left, right

    # -- what the Grinch can take (the Christmas egg, see display/holiday.py) --------------

    def _both_logos(self, game: Game) -> tuple[Logo, Logo] | None:
        if self.logos is None:
            return None
        away, home = self.logos.get(game.away.abbrev), self.logos.get(game.home.abbrev)
        return (away, home) if away is not None and home is not None else None

    def logo_rects(self, game: Game) -> tuple[Rect, Rect] | None:
        """Where the away and home logos land on the panel, as inclusive ``(x0, y0, x1, y1)``
        pixel boxes, matching ``_draw_logos``; ``None`` in the text layout (no artwork)."""
        logos = self._both_logos(game)
        if logos is None:
            return None
        away, home = logos
        away_visible, home_visible, _left, _right = self._logo_span(away, home)
        away_top = (self.height - away.height) // 2
        home_top = (self.height - home.height) // 2
        return (
            (0, away_top, away_visible - 1, away_top + away.height - 1),
            (self.width - home_visible, home_top, self.width - 1, home_top + home.height - 1),
        )

    def score_rects(self, game: Game) -> tuple[Rect, Rect] | None:
        """Where the logo layout's two scores are drawn (``_draw_game_with_logos``), as inclusive
        pixel boxes a pixel wider than the digits; ``None`` in the text layout."""
        logos = self._both_logos(game)
        if logos is None:
            return None
        _, _, left, right = self._logo_span(*logos)
        quarter = (right - left) // 4
        rects = []
        for score, cx in ((game.away.score, left + quarter), (game.home.score, right - quarter)):
            width = text_width(self.fonts.large, str(score))
            x = cx - width // 2
            rects.append((x - 1, 0, x + width, 14))
        return rects[0], rects[1]

    # -- scenes ----------------------------------------------------------

    def draw_game(self, canvas: Any, game: Game) -> None:
        """Logos flanking the scores when both are available, else text."""
        if self.logos is not None:
            away = self.logos.get(game.away.abbrev)
            home = self.logos.get(game.home.abbrev)
            if away is not None and home is not None:
                self._draw_game_with_logos(canvas, game, away, home)
                return
        self._draw_game_text(canvas, game)

    def _draw_game_with_logos(self, canvas: Any, game: Game, away: Logo, home: Logo) -> None:
        """``[logo] 3   2 [logo]`` with the status line under the scores.

        Logos take the full panel height at each edge; everything else lives
        in the column between them.
        """
        canvas.Clear()
        score_baseline = 13
        # One extra blank row above the PP/SOG line (#70) beyond the row
        # PR #42 already added, so it centers better in the gap before the
        # status line rather than sitting right under the scores.
        rule_y = 20
        status_baseline = self.height - 2

        left, right = self._draw_logos(canvas, away, home)
        span = right - left
        quarter = span // 4
        centre = left + span // 2

        self._draw_score(canvas, game.away.abbrev, game.away.score, left + quarter, score_baseline)
        self._draw_score(canvas, game.home.abbrev, game.home.score, right - quarter, score_baseline)

        self.vline(canvas, centre - 1, 3, score_baseline, DIM)
        self._draw_situation(canvas, game, left + 3, right - 4, rule_y)
        self.text_center(
            canvas,
            self.fonts.small,
            centre,
            status_baseline,
            self._status_color(game),
            game.status_label(self.tz),
        )

    def _draw_situation(self, canvas: Any, game: Game, x0: int, x1: int, baseline: int) -> None:
        """Power play / empty net indicator, or shots on goal as a fallback (#70).

        Always draws something -- TeamSide.sog is always present (defaults
        to 0, straight from the same score feed already polled every
        cycle), so there's no "nothing to show" case left the way there
        was before SOG existed; the plain rule this band used to fall
        back to is unreachable now and was removed from both callers.

        PP/EN always wins when present -- a penalty needs the room, SOG can
        wait. 4-on-4 arrives as a Situation but carries neither code (see
        Situation.indicator_side), so it falls through to SOG same as even
        strength. PP/EN drawn in the tiny font, amber, aligned to the side
        of the team it applies to; SOG in the same font, plain white and
        centred, so it doesn't compete for attention with the indicator
        colour.
        """
        font = self.fonts.tiny
        situation = game.situation
        if situation is not None:
            side = situation.indicator_side()
            label = situation.label()
            if side is not None and label:
                if side == "away":
                    self.text(canvas, font, x0, baseline, ACCENT, label)
                else:
                    self.text_right(canvas, font, x1 + 1, baseline, ACCENT, label)
                return
        self.text_center(
            canvas,
            font,
            (x0 + x1) // 2,
            baseline,
            WHITE,
            f"SOG {game.away.sog}-{game.home.sog}",
        )

    def _draw_score(self, canvas: Any, abbrev: str, score: int, cx: int, y: int) -> None:
        text = str(score)
        width = text_width(self.fonts.large, text)
        x = cx - width // 2
        self.text(canvas, self.fonts.large, x, y, WHITE, text)

    def _draw_game_text(self, canvas: Any, game: Game) -> None:
        """Fallback when a logo is missing: abbreviation and score per side."""
        canvas.Clear()
        half = self.width // 2
        score_baseline = 13
        # One extra blank row above the PP/SOG line (#70), matching
        # _draw_game_with_logos.
        rule_y = 20
        status_baseline = self.height - 2

        self._draw_side(canvas, game.away.abbrev, game.away.score, 0, half, score_baseline)
        self._draw_side(canvas, game.home.abbrev, game.home.score, half, half, score_baseline)

        self.vline(canvas, half - 1, 2, rule_y - 3, DIM)
        self._draw_situation(canvas, game, 3, self.width - 4, rule_y)

        self.text_center(
            canvas,
            self.fonts.small,
            self.width // 2,
            status_baseline,
            self._status_color(game),
            game.status_label(self.tz),
        )

    def _draw_side(self, canvas: Any, abbrev: str, score: int, x0: int, span: int, y: int) -> None:
        self.text(canvas, self.fonts.large, x0 + 3, y, team_color(abbrev), abbrev)
        self.text_right(canvas, self.fonts.large, x0 + span - 3, y, WHITE, str(score))

    #: Shootout grid (#259): a row per team (away on top), a column per
    #: attempt. Cells are 9px discs/crosses on an 11px pitch.
    _SO_ROW_CENTRES = (8, 20)
    _SO_CELL_RADIUS = 4
    _SO_CELL_PITCH = 11
    _SO_CELLS_LEFT = 34
    _SO_MIN_CELLS = 3
    #: Newest-attempt animation, in seconds since the attempt first showed
    #: up. SHOOTOUT_ANIM_SECONDS is the whole window (the app runs its fast
    #: loop for exactly that long); a goal grows 0-0.9s then flashes a
    #: white ring until 1.3s, a miss draws its two strokes over 0-1.2s.
    SHOOTOUT_ANIM_SECONDS = 1.5
    _SO_GROW_SECONDS = 0.9
    _SO_FLASH_SECONDS = 1.3
    _SO_STROKE_SECONDS = 0.6
    #: How long, and how fast, a changed tally blinks.
    _SO_TALLY_FLASH_SECONDS = 1.0
    _SO_TALLY_BLINK_SECONDS = 0.25
    #: Period of the "must score" outline's slow breathe.
    _SO_PULSE_SECONDS = 3.0

    def draw_shootout(
        self,
        canvas: Any,
        game: Game,
        now: float = 0.0,
        ages: Mapping[int, float] | None = None,
    ) -> None:
        """Away row over home row, one cell per attempt: green disc = goal, red X = miss.

        Cells not yet taken are dim rings; the grid grows past three in
        sudden death and, once it outgrows the panel, shows the most recent
        attempts that fit. Rows are found by abbreviation (the first shooter
        varies), so a team with one more attempt than the other just has one
        more filled cell. No logos: the grid needs the width.

        ``ages`` maps an attempt's ``sequence`` to seconds since it first
        appeared; attempts younger than ``SHOOTOUT_ANIM_SECONDS`` animate,
        everything else (and ``ages=None``) is the static look. ``now`` is a
        monotonic time that only drives the "must score" outline's breathe.
        The bottom label follows ``Shootout.state()``: ``MUST SCORE`` /
        ``SUDDEN DEATH``, else ``SHOOTOUT``, or ``FINAL/SO`` once over.
        """
        canvas.Clear()
        shootout = game.shootout
        finished = game.is_final
        ages = ages or {}
        winner = None
        if finished and shootout is not None and shootout.away_goals != shootout.home_goals:
            winner = "away" if shootout.away_goals > shootout.home_goals else "home"
        state = (
            shootout.state(game.away.abbrev, game.home.abbrev)
            if shootout is not None
            else ShootoutState("open")
        )

        sides = (("away", game.away), ("home", game.home))
        results = [
            shootout.results_for(side.abbrev) if shootout is not None else () for _, side in sides
        ]
        goals = (shootout.away_goals, shootout.home_goals) if shootout is not None else (0, 0)
        capacity = max(1, (self.width - self._SO_CELLS_LEFT - 2) // self._SO_CELL_PITCH)
        rounds = max(self._SO_MIN_CELLS, *(len(r) for r in results))
        first = max(0, rounds - capacity)

        for (key, side), row, total, centre_y in zip(
            sides, results, goals, self._SO_ROW_CENTRES, strict=True
        ):
            font = self.fonts.small
            baseline = centre_y + 3
            row_ages = self._attempt_ages(shootout, side.abbrev, ages)
            self.text(canvas, font, 2, baseline, team_color(side.abbrev), side.abbrev)
            tally_colour = ACCENT if winner == key else WHITE
            if self._tally_flashing(shootout, side.abbrev, ages):
                tally_colour = ACCENT if winner != key else WHITE
            self.text_right(
                canvas, font, self._SO_CELLS_LEFT - 5, baseline, tally_colour, str(total)
            )
            for column, index in enumerate(range(first, min(rounds, first + capacity))):
                cx = self._SO_CELLS_LEFT + self._SO_CELL_RADIUS + column * self._SO_CELL_PITCH
                if index >= len(row):
                    self._draw_cell_pending(canvas, cx, centre_y)
                    if (
                        state.kind == "must_score"
                        and state.team == side.abbrev
                        and index == len(row)
                    ):
                        self._draw_cell_outline(canvas, cx, centre_y, now)
                    continue
                age = row_ages[index]
                if row[index]:
                    self._draw_cell_goal(canvas, cx, centre_y, age)
                else:
                    self._draw_cell_miss(canvas, cx, centre_y, age)

        if finished:
            label, colour = "FINAL/SO", FINAL
        elif state.kind == "must_score":
            label, colour = "MUST SCORE", INTERMISSION
        elif state.kind == "sudden_death":
            label, colour = "SUDDEN DEATH", INTERMISSION
        else:
            label, colour = "SHOOTOUT", LIVE
        self.text_center(canvas, self.fonts.tiny, self.width // 2, self.height - 1, colour, label)

    @staticmethod
    def _attempt_ages(
        shootout: Shootout | None, abbrev: str, ages: Mapping[int, float]
    ) -> list[float | None]:
        """Age of each of ``abbrev``'s attempts in order, None once static."""
        if shootout is None:
            return []
        return [ages.get(a.sequence) for a in shootout.attempts if a.team_abbrev == abbrev]

    def _tally_flashing(
        self, shootout: Shootout | None, abbrev: str, ages: Mapping[int, float]
    ) -> bool:
        """Blink the tally while ``abbrev``'s newest goal is still fresh."""
        if shootout is None:
            return False
        for a in shootout.attempts:
            age = ages.get(a.sequence)
            fresh = age is not None and 0 <= age < self._SO_TALLY_FLASH_SECONDS
            if a.team_abbrev == abbrev and a.scored and fresh:
                return int(age / self._SO_TALLY_BLINK_SECONDS) % 2 == 0
        return False

    def _draw_cell_goal(self, canvas: Any, cx: int, cy: int, age: float | None = None) -> None:
        r = self._SO_CELL_RADIUS
        if age is None or age >= self.SHOOTOUT_ANIM_SECONDS:
            grow = 1.0
        else:
            grow = min(1.0, max(0.0, age) / self._SO_GROW_SECONDS)
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if dx * dx + dy * dy <= (r * grow) ** 2 + 2 * grow:
                    canvas.SetPixel(cx + dx, cy + dy, *LIVE)
        if age is not None and self._SO_GROW_SECONDS <= age < self._SO_FLASH_SECONDS:
            self._draw_ring(canvas, cx, cy, r + 1, WHITE)

    def _draw_ring(self, canvas: Any, cx: int, cy: int, radius: int, rgb) -> None:
        lo, hi = (radius - 0.5) ** 2, (radius + 0.5) ** 2
        for dy in range(-radius, radius + 1):
            for dx in range(-radius, radius + 1):
                if lo <= dx * dx + dy * dy <= hi:
                    canvas.SetPixel(cx + dx, cy + dy, *rgb)

    def _draw_cell_outline(self, canvas: Any, cx: int, cy: int, now: float) -> None:
        """The "must score" ring around a pending cell, breathing slowly."""
        phase = (now % self._SO_PULSE_SECONDS) / self._SO_PULSE_SECONDS
        level = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(2 * math.pi * phase))
        rgb = tuple(round(c * level) for c in INTERMISSION)
        self._draw_ring(canvas, cx, cy, self._SO_CELL_RADIUS + 1, rgb)

    def _draw_cell_pending(self, canvas: Any, cx: int, cy: int) -> None:
        r = self._SO_CELL_RADIUS
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if (r - 1) ** 2 <= dx * dx + dy * dy <= r * r + 2:
                    canvas.SetPixel(cx + dx, cy + dy, *SUBDUED)

    def _draw_cell_miss(self, canvas: Any, cx: int, cy: int, age: float | None = None) -> None:
        """The red X; while fresh its two strokes are drawn one after the other."""
        reach = self._SO_CELL_RADIUS - 1
        span = 2 * reach + 1
        if age is None or age >= self.SHOOTOUT_ANIM_SECONDS:
            first = second = 1.0
        else:
            stroke = self._SO_STROKE_SECONDS
            first = min(1.0, max(0.0, age) / stroke)
            second = min(1.0, max(0.0, age - stroke) / stroke)
        for i in range(-reach, -reach + math.ceil(span * first)):
            canvas.SetPixel(cx + i, cy + i, *LOSS)
        for i in range(-reach, -reach + math.ceil(span * second)):
            canvas.SetPixel(cx + i, cy - i, *LOSS)

    def draw_goal(self, canvas: Any, game: Game, scorer: str, age: float | None = None) -> None:
        """A goal celebration: GOAL and the scoring team's name in its colour (#265).

        With ``age`` (seconds since the goal) it is the favourite's animated
        goal light instead (``goal_light``): the whole panel, no logos and no
        score -- that is the goal-detail screen's job. Without it, the quick
        static screen below, which a followed team's goal gets.

        ``scorer`` is the scoring team's abbreviation -- the favourite's, or
        an ``also_follow`` team's (#260) -- so a red-zone goal from another
        game says who scored. The current score sits on the bottom line.
        """
        if age is not None:
            goal_light.draw(self, canvas, scorer, age)
            return
        if self.logos is not None:
            away = self.logos.get(game.away.abbrev)
            home = self.logos.get(game.home.abbrev)
            if away is not None and home is not None:
                canvas.Clear()
                left, right = self._draw_logos(canvas, away, home)
                score = f"{game.away.score}-{game.home.score}"
                self._draw_goal_lines(canvas, scorer, left, right, score)
                return
        canvas.Clear()
        matchup = f"{game.away.abbrev} {game.away.score}-{game.home.score} {game.home.abbrev}"
        self._draw_goal_lines(canvas, scorer, 0, self.width, matchup)

    def draw_score_news(self, canvas: Any, note: Any) -> None:
        """A followed team scored in another sport: who, what and the score (``scorenews``)."""
        canvas.Clear()
        centre = self.width // 2
        name = note.team
        while name and text_width(self.fonts.small, name) > self.width:
            name = name[:-1]
        self.hline(canvas, 0, self.width - 1, 0, note.color)
        self.text_center(canvas, self.fonts.large, centre, GOAL_BASELINE, note.color, note.label)
        self.text_center(canvas, self.fonts.small, centre, GOAL_TEAM_BASELINE, note.color, name)
        self.text_center(canvas, self.fonts.small, centre, self.height - 3, WHITE, note.line)

    def draw_penalty(self, canvas: Any, penalty: Any, age: float) -> None:
        """The penalty announcement (#340): see ``display/penalty.py``."""
        penalty_screen.draw(self, canvas, penalty, age)

    def _draw_goal_lines(self, canvas: Any, scorer: str, left: int, right: int, score: str) -> None:
        centre = (left + right) // 2
        rgb = team_color(scorer)
        self.text_center(canvas, self.fonts.large, centre, GOAL_BASELINE, rgb, "GOAL")
        name = team_name(scorer)
        if text_width(self.fonts.small, name) > right - left:
            name = scorer
        self.text_center(canvas, self.fonts.small, centre, GOAL_TEAM_BASELINE, rgb, name)
        self.text_center(canvas, self.fonts.small, centre, self.height - 3, WHITE, score)

    def draw_goal_detail(self, canvas: Any, game: Game, event: GoalEvent) -> None:
        """Who scored: name, season goal total, assist(s) -- #122 phase 2.

        Only ever fires for a followed team's own goal (see
        ScoreboardApp.refresh_goal_details), so ``event.team_abbrev`` is
        always one of ``game``'s two sides. Reuses
        draw_goal's own two-logo layout and its narrow-panel crop
        (_logo_span, #38) rather than a new single-logo layout with no such
        guarantee: the reserved middle column (_LOGO_MIN_MIDDLE, 32px even
        on the narrowest supported panel) keeps every line here off the
        panel edge. Unlike "GOAL" or a score, a scorer/assister's name has
        no fixed max length, so on the narrowest panel a long one can still
        visually run into the cropped logo art beside it -- accepted rather
        than truncating names (#122 explicitly wants no truncation logic).
        """
        canvas.Clear()
        if self.logos is not None:
            away = self.logos.get(game.away.abbrev)
            home = self.logos.get(game.home.abbrev)
            if away is not None and home is not None:
                left, right = self._draw_logos(canvas, away, home)
                self._draw_goal_detail_content(canvas, event, left, right)
                return
        self._draw_goal_detail_content(canvas, event, 0, self.width)

    def _draw_goal_detail_content(
        self, canvas: Any, event: GoalEvent, left: int, right: int
    ) -> None:
        cx = (left + right) // 2
        name_baseline = 9
        self.text_center(
            canvas, self.fonts.small, cx, name_baseline, ACCENT, self._scorer_line(event)
        )
        if event.strength != "ev":
            self.text_right(
                canvas, self.fonts.tiny, right, name_baseline, ACCENT, event.strength.upper()
            )
        self.text_center(
            canvas,
            self.fonts.tiny,
            cx,
            17,
            WHITE,
            self._goal_line(event),
        )
        lines = self._assist_lines(event)
        baselines = (25,) if len(lines) == 1 else (23, 30)
        for baseline, line in zip(baselines, lines, strict=True):
            self.text_center(canvas, self.fonts.tiny, cx, baseline, SUBDUED, line)

    @staticmethod
    def _scorer_line(event: GoalEvent) -> str:
        """Jersey number prefixed when known (#124) -- None until
        ScoreboardApp's roster fetch fills it in, or permanently if that
        fetch ever fails; the name alone is still a complete line either
        way, same graceful-degradation precedent as the rest of this app.
        """
        if event.scorer_sweater_number is None:
            return event.scorer_name
        return f"#{event.scorer_sweater_number} {event.scorer_name}"

    @staticmethod
    def _goal_line(event: GoalEvent) -> str:
        """Season points appended when known (#124) -- see _scorer_line."""
        if event.scorer_points is None:
            return f"GOAL #{event.scorer_goals_to_date}"
        return f"GOAL #{event.scorer_goals_to_date} - {event.scorer_points} PTS"

    @staticmethod
    def _assist_lines(event: GoalEvent) -> tuple[str, ...]:
        if not event.assists:
            return ("UNASSISTED",)
        return tuple(f"#{a.sweater_number} {a.name} {a.assists_to_date}" for a in event.assists)

    #: Tiny-face baselines of the intermission table's rows, and of its rows under a header line.
    _INTERMISSION_BASELINES = (6, 12, 18, 24, 30)
    _INTERMISSION_HEADED_BASELINES = (12, 18, 24, 30)
    _INTERMISSION_LABEL = (150, 150, 150)
    #: The side behind on a row shows its number in the label's grey: dimmer was unreadable.
    _INTERMISSION_TRAILING = _INTERMISSION_LABEL

    def _intermission_layout(
        self, game: Game, stats: GameStats | None, shots: ShotMap | None
    ) -> tuple[Any, int, int, bool, list[Any], bool]:
        """What the intermission screen is made of on this panel: the logos (or ``None``), the
        table's left and right edges, whether it is headed by abbreviations, the stat tables a page
        each, and whether the shot map is offered."""
        from . import shotmap

        logos = None
        left, right = 0, self.width
        if self.logos is not None and self.width >= 128:
            away = self.logos.get(game.away.abbrev)
            home = self.logos.get(game.home.abbrev)
            if away is not None and home is not None:
                logos = (away, home)
                _, _, left, right = self._logo_span(away, home)
        headed = logos is None
        baselines = self._INTERMISSION_HEADED_BASELINES if headed else self._INTERMISSION_BASELINES
        size = len(baselines)
        flat = [line for page in stats.pages for line in page] if stats is not None else []
        tables = [flat[i : i + size] for i in range(0, len(flat), size)]
        has_map = shots is not None and shotmap.fits(self.width)
        return logos, left, right, headed, tables, has_map

    def intermission_page_count(
        self, game: Game, stats: GameStats | None, shots: ShotMap | None
    ) -> int:
        """How many pages ``draw_intermission`` cycles through here (0: nothing to draw)."""
        _, _, _, _, tables, has_map = self._intermission_layout(game, stats, shots)
        return len(tables) + (1 if has_map else 0)

    def draw_intermission(
        self,
        canvas: Any,
        game: Game,
        stats: GameStats | None,
        tick: int = 0,
        shots: ShotMap | None = None,
    ) -> None:
        """The favourite's game stats in place of an empty game scene during an intermission.

        Away on the left, home on the right, a stat's name between them in the tiny face; whoever
        leads a row shows it in their team colour and the other side dims (a tie keeps both lit).
        With both logos (the 128px layout) they sit at the edges as on the game scene and the table
        fills the middle five rows a page. Without them (a 64px panel, or a missing logo) the
        two abbreviations head the table and four rows fit a page. The last page is the shot map
        (``display.shotmap``) when there are shots and the panel is wide enough for the rink. The
        pages take turns by ``tick`` (a clock count, one per page-length) and a row of dots at the
        bottom says which.
        """
        from . import shotmap

        canvas.Clear()
        logos, left, right, headed, tables, has_map = self._intermission_layout(game, stats, shots)
        total = len(tables) + (1 if has_map else 0)
        if total == 0:
            return
        page = tick % total
        if page < len(tables):
            if logos is not None:
                self._draw_logos(canvas, *logos)
            self._draw_intermission_table(canvas, game, tables[page], left, right, headed)
        else:
            shotmap.draw_shot_map(self, canvas, game, shots)
        if total > 1:
            x0 = self.width // 2 - (total * 4 - 2) // 2
            for i in range(total):
                shade = WHITE if i == page else (45, 45, 45)
                for dx in range(2):
                    canvas.SetPixel(x0 + i * 4 + dx, self.height - 1, *shade)

    def _draw_intermission_table(
        self, canvas: Any, game: Game, rows: Sequence[Any], left: int, right: int, headed: bool
    ) -> None:
        away_colour, home_colour = team_color(game.away.abbrev), team_color(game.home.abbrev)
        baselines = self._INTERMISSION_HEADED_BASELINES if headed else self._INTERMISSION_BASELINES
        cx = (left + right) // 2
        if headed:
            self.text(canvas, self.fonts.tiny, left + 1, 6, away_colour, game.away.abbrev)
            self.text_right(canvas, self.fonts.tiny, right - 1, 6, home_colour, game.home.abbrev)
        for line, baseline in zip(rows, baselines, strict=False):
            self.text_center(
                canvas, self.fonts.tiny, cx, baseline, self._INTERMISSION_LABEL, line.label
            )
            away_on = self._INTERMISSION_TRAILING if line.leader == "home" else away_colour
            home_on = self._INTERMISSION_TRAILING if line.leader == "away" else home_colour
            self.text(canvas, self.fonts.tiny, left + 1, baseline, away_on, line.away)
            self.text_right(canvas, self.fonts.tiny, right - 1, baseline, home_on, line.home)

    def draw_three_stars(self, canvas: Any, game: Game, stars: Sequence[Star]) -> None:
        """The three stars of a finished favourite game (#156), all on one frame.

        Same two-logo layout and narrow-panel crop (_logo_span, #38) as
        draw_goal_detail, text-only when either logo is missing. One line
        per star in the tiny face: rank, name in that player's team colour
        (a star can come from either side -- nothing here filters by the
        favourite), and this game's own G/A, not a season total. Unlike
        goal_detail there are three names to fit, not one, so a name that
        doesn't fit its slot falls back to the surname alone, then to a
        truncated one, rather than running into the stat or the logo.
        """
        canvas.Clear()
        if self.logos is not None:
            away = self.logos.get(game.away.abbrev)
            home = self.logos.get(game.home.abbrev)
            if away is not None and home is not None:
                left, right = self._draw_logos(canvas, away, home)
                self._draw_three_stars_content(canvas, stars, left, right)
                return
        self._draw_three_stars_content(canvas, stars, 0, self.width)

    #: Baselines of the title and the (up to) three star lines, tiny face.
    _THREE_STARS_TITLE_BASELINE = 6
    _THREE_STARS_BASELINES = (14, 22, 30)

    def _draw_three_stars_content(
        self, canvas: Any, stars: Sequence[Star], left: int, right: int
    ) -> None:
        font = self.fonts.tiny
        cx = (left + right) // 2
        self.text_center(canvas, font, cx, self._THREE_STARS_TITLE_BASELINE, ACCENT, "3 STARS")
        rank_x = left + 1
        name_x = rank_x + text_width(font, "0") + 2
        for baseline, star in zip(self._THREE_STARS_BASELINES, stars, strict=False):
            self.text(canvas, font, rank_x, baseline, ACCENT, str(star.star))
            stat = self._star_stat(star)
            stat_x = right - 1 - text_width(font, stat)
            if stat:
                self.text(canvas, font, stat_x, baseline, WHITE, stat)
            name_room = (stat_x - 3 if stat else right - 1) - name_x
            self.text(
                canvas,
                font,
                name_x,
                baseline,
                team_color(star.team_abbrev),
                self._fit_name(font, star.name, name_room),
            )

    @staticmethod
    def _star_stat(star: Star) -> str:
        """One short stat: ``2G``, ``1A``, or ``3P`` when it's both goals and assists.

        Deliberately one token, not ``2G 1A``: between two logos the name
        only gets what the stat leaves over, and the long form cost a
        typical multi-point star's surname its last few letters. Empty for
        a goalie or a pointless skater -- a goalie's star carries goalie
        stats instead, which aren't modelled.
        """
        if star.goals and star.assists:
            return f"{star.points or star.goals + star.assists}P"
        if star.goals:
            return f"{star.goals}G"
        if star.assists:
            return f"{star.assists}A"
        return ""

    @classmethod
    def _fit_name(cls, font: Any, name: str, max_width: int) -> str:
        """``F. Lastname`` if it fits, else ``Lastname``, else a truncated surname."""
        if text_width(font, name) <= max_width:
            return name
        _, sep, surname = name.partition(". ")
        if sep and surname:
            name = surname
        return cls._fit_text(font, name, max_width)

    def draw_preview(
        self, canvas: Any, game: Game, now: datetime, streak: Streak | None = None
    ) -> None:
        """The favourite's next game: who, which day, what time."""
        self._draw_upcoming(
            canvas,
            game,
            top=game.day_label(now, self.tz),
            bottom=game.start_label(self.tz),
            streak=streak,
        )

    def draw_countdown(
        self, canvas: Any, game: Game, now: datetime, streak: Streak | None = None
    ) -> None:
        """Same frame as the preview, but the clock is running."""
        self._draw_upcoming(
            canvas,
            game,
            top=game.start_label(self.tz),
            bottom=game.countdown_label(now),
            bottom_color=ACCENT,
            streak=streak,
        )

    def _rule_with_streak(
        self, canvas: Any, x0: int, x1: int, y: int, streak: Streak | None
    ) -> None:
        """The divider rule, with the favourite's streak set into a gap in it (#333).

        ``W4`` in green or ``L3`` in red, in the tiny face, centred in the rule so it needs
        no room beside the lines above and below (the countdown text already fills its
        line at 128px). The tag sits on rows 16-21 around the rule's row, clear of both
        lines. Dropped, leaving the plain rule, when it won't fit between ``x0`` and ``x1``.
        """
        font = self.fonts.tiny
        if streak is None or text_width(font, streak.label) + 2 * (self.STREAK_GAP + 4) > (
            x1 - x0 + 1
        ):
            self.hline(canvas, x0, x1, y, DIM)
            return
        width = text_width(font, streak.label)
        left = (x0 + x1 + 1) // 2 - width // 2
        self.hline(canvas, x0, left - self.STREAK_GAP - 1, y, DIM)
        self.hline(canvas, left + width + self.STREAK_GAP, x1, y, DIM)
        color = LIVE if streak.code == "W" else LOSS
        self.text(canvas, font, left, y + 3, color, streak.label)

    def _draw_upcoming(
        self,
        canvas: Any,
        game: Game,
        top: str,
        bottom: str,
        bottom_color: tuple[int, int, int] = WHITE,
        streak: Streak | None = None,
    ) -> None:
        canvas.Clear()
        rule_y = 19
        top_baseline = 12
        bottom_baseline = self.height - 2

        away = home = None
        if self.logos is not None:
            away, home = self.logos.get(game.away.abbrev), self.logos.get(game.home.abbrev)

        if away is not None and home is not None:
            left, right = self._draw_logos(canvas, away, home)
            centre = (left + right) // 2
            self.text_center(canvas, self.fonts.medium, centre, top_baseline, WHITE, top)
            self._rule_with_streak(canvas, left + 3, right - 4, rule_y, streak)
            self.text_center(
                canvas, self.fonts.small, centre, bottom_baseline, bottom_color, bottom
            )
            return

        # No artwork: the matchup itself becomes the top line, and the day
        # joins the bottom line when the two fit side by side.
        self._draw_matchup(canvas, game, top_baseline + 1)
        self._rule_with_streak(canvas, 0, self.width - 1, rule_y, streak)
        combined = f"{top} {bottom}"
        fits = text_width(self.fonts.small, combined) <= self.width - 4
        self.text_center(
            canvas,
            self.fonts.small,
            self.width // 2,
            bottom_baseline,
            bottom_color,
            combined if fits else bottom,
        )

    def _draw_matchup(self, canvas: Any, game: Game, y: int) -> None:
        """``NSH @ TBL`` in the large face, each abbreviation in its colour."""
        font = self.fonts.large
        parts = (
            (game.away.abbrev, team_color(game.away.abbrev)),
            (" @ ", SUBDUED),
            (game.home.abbrev, team_color(game.home.abbrev)),
        )
        x = self.width // 2 - sum(text_width(font, t) for t, _ in parts) // 2
        for text, color in parts:
            x += self.text(canvas, font, x, y, color, text)

    def draw_matchup(self, canvas: Any, game: Game, record: SeasonSeriesRecord) -> None:
        """Head-to-head wins this season for the upcoming game (#157).

        Same frame as ``_draw_upcoming`` -- the big line above the rule, a
        caption below it -- so it reads as a sibling of the preview it
        rotates with. The tally is away-home, matching the game scene's own
        left/right order. Only the win tally: the meetings behind it are
        ``draw_matchup_meetings``, the other half of the slot (#168).
        """
        canvas.Clear()
        rule_y = 19
        tally = f"{record.away_wins}-{record.home_wins}"
        bottom_baseline = self.height - 2

        away = home = None
        if self.logos is not None:
            away, home = self.logos.get(game.away.abbrev), self.logos.get(game.home.abbrev)

        if away is not None and home is not None:
            left, right = self._draw_logos(canvas, away, home)
            centre = (left + right) // 2
            self.text_center(canvas, self.fonts.large, centre, 13, WHITE, tally)
            self.hline(canvas, left + 3, right - 4, rule_y, DIM)
            font, caption = self._series_caption(right - left - 2)
            self.text_center(canvas, font, centre, bottom_baseline, SUBDUED, caption)
            return

        # No artwork: the abbreviations flank the tally instead, in the large
        # face when it fits (always at 128px) and the small one otherwise.
        parts = (
            (f"{game.away.abbrev} ", team_color(game.away.abbrev)),
            (tally, WHITE),
            (f" {game.home.abbrev}", team_color(game.home.abbrev)),
        )
        max_w = self.width - 4
        font = self.fonts.large
        if sum(text_width(font, t) for t, _ in parts) > max_w:
            font = self.fonts.small
        x = self.width // 2 - sum(text_width(font, t) for t, _ in parts) // 2
        for text, color in parts:
            x += self.text(canvas, font, x, 13, color, text)
        self.hline(canvas, 0, self.width - 1, rule_y, DIM)
        font, caption = self._series_caption(max_w)
        self.text_center(canvas, font, self.width // 2, bottom_baseline, SUBDUED, caption)

    #: Tiny-face baselines: the title, then up to four meetings -- the most
    #: one regular season schedules between two teams.
    _MEETINGS_TITLE_BASELINE = 6
    _MEETINGS_BASELINES = (13, 19, 25, 31)

    def draw_matchup_meetings(
        self, canvas: Any, game: Game, meetings: Sequence[MeetingResult]
    ) -> None:
        """This season's finished meetings, from the favourite's side (#168).

        The second half of the matchup slot, after the tally: same two logos
        (or none, full width), one tiny-face row per meeting, oldest first --
        ``OCT 14 W 4-1``, with ``OT``/``SO`` after a non-regulation finish.
        Every row drops the same parts when the column is narrow (the date,
        then the suffix) so the rows still line up.
        """
        canvas.Clear()
        left, right = 0, self.width
        if self.logos is not None:
            away, home = self.logos.get(game.away.abbrev), self.logos.get(game.home.abbrev)
            if away is not None and home is not None:
                left, right = self._draw_logos(canvas, away, home)
        font = self.fonts.tiny
        room = right - left - 2
        cx = (left + right) // 2
        title = next(
            (t for t in ("THIS SEASON", "SERIES") if text_width(font, t) <= room), "SERIES"
        )
        self.text_center(canvas, font, cx, self._MEETINGS_TITLE_BASELINE, ACCENT, title)

        shown = list(meetings)[-len(self._MEETINGS_BASELINES) :]
        for with_date, with_suffix in ((True, True), (False, True), (False, False)):
            rows = [self._meeting_parts(m, with_date, with_suffix) for m in shown]
            width = max((sum(text_width(font, t) for t, _ in r) for r in rows), default=0)
            if width <= room:
                break
        x0 = cx - width // 2
        for baseline, parts in zip(self._MEETINGS_BASELINES, rows, strict=False):
            x = x0
            for text, color in parts:
                x += self.text(canvas, font, x, baseline, color, text)

    @staticmethod
    def _meeting_parts(
        meeting: MeetingResult, with_date: bool, with_suffix: bool
    ) -> list[tuple[str, tuple[int, int, int]]]:
        parts: list[tuple[str, tuple[int, int, int]]] = []
        if with_date:
            day = meeting.game_date
            parts.append((f"{day.strftime('%b').upper()} {day.day:>2} ", SUBDUED))
        parts.append(("W " if meeting.won else "L ", LIVE if meeting.won else LOSS))
        parts.append((meeting.score_label(), WHITE))
        if with_suffix and meeting.decided_in:
            parts.append((f" {meeting.decided_in}", SUBDUED))
        return parts

    def _series_caption(self, max_width: int) -> tuple[Any, str]:
        """The widest "season series" label that fits: small face, then tiny, then short."""
        for font, caption in (
            (self.fonts.small, "SEASON SERIES"),
            (self.fonts.tiny, "SEASON SERIES"),
        ):
            if text_width(font, caption) <= max_width:
                return font, caption
        return self.fonts.small, "SERIES"

    #: Column offsets relative to the content area's left edge (past the
    #: favourite's logo, when there is one), so values of different widths
    #: (a 1- vs 2-digit rank, a 5- vs 7-char W-L-OT record) still line up
    #: between rows instead of drifting with their own width.
    _STANDINGS_RANK_DX = 2
    _STANDINGS_ABBREV_DX = 13
    _STANDINGS_RECORD_DX = 29
    #: Right edges are measured from the panel's own right edge instead,
    #: since they don't move when a logo appears on the left.
    _STANDINGS_GP_RIGHT_PAD = 20
    _STANDINGS_POINTS_RIGHT_PAD = 1

    def draw_standings(
        self,
        canvas: Any,
        rows: Sequence[StandingsRow],
        favourite: str,
        cut: int | None = None,
    ) -> None:
        """The favourite's conference neighbourhood: logo, rank, abbrev, record, GP, points.

        The favourite's own logo anchors the left edge -- full panel height,
        same treatment as the game scene -- freeing the row content to widen
        into a games-played column that a bare table had no room for. Falls
        back to no logo (columns shifted flush left) if the library has none
        for the favourite, same fallback precedent as the game scene's text
        layout. One row per team, tightest face (``4x6``) so up to five rows
        fit the panel height.
        """
        canvas.Clear()
        logo = self.logos.get(favourite) if self.logos is not None else None
        if logo is not None:
            self.draw_logo(canvas, logo, 0, (self.height - logo.height) // 2)
            left = logo.width
        else:
            left = 0
        self._draw_standings_rows(canvas, rows, favourite, left, cut=cut)

    #: Below this, the fixed rank/abbrev/record/GP/points column offsets
    #: _draw_standings_rows uses have nowhere to put a 32px label column
    #: without overflowing (confirmed empirically: 190 out-of-bounds pixels
    #: at 64px, 55 at 80px, 0 at 96px and up) -- a single 64x32 panel
    #: (chain_length=1) skips the label rather than draw off-panel.
    _CONFERENCE_LABEL_MIN_WIDTH = 96

    #: Seconds the scroll rests at the top and at the bottom of the list.
    SCROLL_HOLD_SECONDS = 2.0
    #: Fastest the list may scroll, about a row every 1.2s: any quicker
    #: and it can't be read, however short the configured slot.
    SCROLL_MAX_PX_PER_SECOND = 5.0
    _STANDINGS_ROW_HEIGHT = 6

    def standings_scroll_range(self, row_count: int) -> int:
        """Pixels the list overflows the panel by (0 when it all fits)."""
        return max(0, row_count * self._STANDINGS_ROW_HEIGHT + 1 - self.height)

    def standings_scroll_seconds(self, row_count: int, minimum: float) -> float:
        """The slot length a table needs: ``minimum``, or longer if scrolling it
        at no more than ``SCROLL_MAX_PX_PER_SECOND`` takes more than that."""
        overflow = self.standings_scroll_range(row_count)
        if overflow <= 0:
            return minimum
        needed = 2 * self.SCROLL_HOLD_SECONDS + overflow / self.SCROLL_MAX_PX_PER_SECOND
        return max(minimum, needed)

    def standings_scroll_px(self, row_count: int, offset: float, seconds: float) -> int:
        """How far the list has scrolled ``offset`` seconds into a ``seconds`` dwell.

        A pure function of time so the loop and the tests agree: rest at the
        top, scroll evenly, rest at the bottom. The scroll speed is derived
        from the dwell, so a longer slot scrolls slower and never overruns.
        """
        overflow = self.standings_scroll_range(row_count)
        hold = min(self.SCROLL_HOLD_SECONDS, seconds / 4)
        travel = seconds - 2 * hold
        if overflow <= 0 or travel <= 0:
            return 0
        progress = min(1.0, max(0.0, (offset - hold) / travel))
        return round(progress * overflow)

    def draw_conference_leaders(
        self,
        canvas: Any,
        rows: Sequence[StandingsRow],
        favourite: str,
        scroll: int = 0,
        cut: int | None = None,
    ) -> None:
        """One whole conference (#200): "WEST"/"EAST" label in the logo's slot, then the rows.

        ``scroll`` shifts the rows up by that many pixels (the label stays
        put), so the app can scroll all of them past the panel.

        Same columns as ``draw_standings``; the label stands where the
        favourite's logo would, so the conference is named without costing a
        row of the five that fit. The favourite is highlighted if present.
        Too narrow for that label column (see _CONFERENCE_LABEL_MIN_WIDTH):
        drop it and draw the rows flush left, same graceful-degradation
        precedent as a missing team logo elsewhere in this file.
        """
        conference = rows[0].conference if rows else ""
        label = {"W": "WEST", "E": "EAST"}.get(conference, conference)
        self._draw_labelled_table(canvas, rows, favourite, scroll, label, cut=cut)

    #: Short enough for the 32px label block at the 5x7 face.
    _DIVISION_LABELS: ClassVar[dict[str, str]] = {"A": "ATL", "M": "METRO", "C": "CENT", "P": "PAC"}

    def draw_division(
        self,
        canvas: Any,
        rows: Sequence[StandingsRow],
        favourite: str,
        scroll: int = 0,
        cut: int | None = None,
    ) -> None:
        """The favourite's division (#296): same table and scroll as the conference
        screens, ranked within the division, with its name in the label block."""
        division = rows[0].division if rows else ""
        label = self._DIVISION_LABELS.get(division, division)
        self._draw_labelled_table(
            canvas, rows, favourite, scroll, label, rank="division_sequence", cut=cut
        )

    def draw_wildcard(
        self,
        canvas: Any,
        rows: Sequence[StandingsRow],
        favourite: str,
        scroll: int = 0,
        cut: int | None = None,
    ) -> None:
        """The wild-card race (#298): the conference's teams outside the top 3 of a
        division, ranked by wild-card position, with the line after the last in."""
        self._draw_labelled_table(
            canvas, rows, favourite, scroll, "WILD", rank="wildcard_sequence", cut=cut
        )

    def _draw_labelled_table(
        self,
        canvas: Any,
        rows: Sequence[StandingsRow],
        favourite: str,
        scroll: int,
        label: str,
        *,
        rank: str = "conference_sequence",
        cut: int | None = None,
    ) -> None:
        canvas.Clear()
        left = 32 if self.width >= self._CONFERENCE_LABEL_MIN_WIDTH else 0
        if left:
            self.text_center(
                canvas, self.fonts.small, left // 2, self.height // 2 + 3, WHITE, label
            )
        self._draw_standings_rows(canvas, rows, favourite, left, scroll, rank=rank, cut=cut)

    def _draw_standings_rows(
        self,
        canvas: Any,
        rows: Sequence[StandingsRow],
        favourite: str,
        left: int,
        scroll: int = 0,
        *,
        rank: str = "conference_sequence",
        cut: int | None = None,
    ) -> None:
        font = self.fonts.tiny
        row_height = 6
        rank_x = left + self._STANDINGS_RANK_DX
        abbrev_x = left + self._STANDINGS_ABBREV_DX
        record_x = left + self._STANDINGS_RECORD_DX
        gp_right = self.width - self._STANDINGS_GP_RIGHT_PAD
        points_right = self.width - self._STANDINGS_POINTS_RIGHT_PAD

        for i, row in enumerate(rows):
            y = 1 + i * row_height + (row_height - 2) - scroll
            if y < 0 or y - row_height >= self.height:
                continue  # scrolled clear of the panel
            color = ACCENT if row.abbrev == favourite else WHITE
            self.text(canvas, font, rank_x, y, color, f"{getattr(row, rank):>2}")
            self.text(canvas, font, abbrev_x, y, team_color(row.abbrev), row.abbrev)
            self.text(canvas, font, record_x, y, color, row.record_label())
            self.text_right(canvas, font, gp_right, y, color, str(row.games_played))
            self.text_right(canvas, font, points_right, y, color, str(row.points))

        if cut is not None and 0 < cut < len(rows):
            # The spacer pixel row under the last team in: no row shifts for it.
            line_y = cut * row_height - 1 - scroll
            if 0 <= line_y < self.height:
                for x in range(left, self.width):
                    canvas.SetPixel(x, line_y, *PLAYOFF_LINE)

    def draw_leaders(self, canvas: Any, leaders: TeamLeaders, favourite: str) -> None:
        """The favourite's own top players (#201): goals, points, then top two goalies.

        The favourite's logo anchors the left edge, full height, exactly like
        ``draw_standings`` (and is dropped the same way when the library has
        none); everything else fills the rest of the width. Tiny face, five
        rows at the standings scene's pitch: a title, then one row each of
        ``G`` (goals leader), ``P`` (points leader), and up to two goalies
        (``GK``: record and save %). A row with nobody to show is skipped and
        the rest close up. Names are in the team's colour and truncated to fit.
        """
        canvas.Clear()
        font = self.fonts.tiny
        logo = self.logos.get(favourite) if self.logos is not None else None
        if logo is not None:
            self.draw_logo(canvas, logo, 0, (self.height - logo.height) // 2)
            left = logo.width
        else:
            left = 0
        right = self.width - 1
        cx = (left + self.width) // 2
        color = team_color(favourite)
        rows: list[tuple[str, str, str]] = []
        if leaders.goals is not None:
            rows.append(("G", leaders.goals.name, f"{leaders.goals.goals}G"))
        if leaders.points is not None:
            p = leaders.points
            rows.append(("P", p.name, f"{p.goals}G {p.assists}A"))
        for g in leaders.goalies:
            rows.append(("GK", g.name, f"{g.record_label()} {g.save_pct_label()}"))

        row_height = 6
        self.text_center(canvas, font, cx, row_height - 1, ACCENT, f"{favourite} LEADERS".strip())
        label_x = left + 1
        name_x = label_x + text_width(font, "GK") + 2
        for i, (label, name, stat) in enumerate(rows, start=1):
            y = 1 + i * row_height + (row_height - 2)
            self.text(canvas, font, label_x, y, ACCENT, label)
            stat_x = right - text_width(font, stat)
            self.text(canvas, font, stat_x, y, WHITE, stat)
            room = stat_x - 3 - name_x
            self.text(canvas, font, name_x, y, color, self._fit_name(font, name, room))

    #: Width of one game's column on the scores grid (#269): four across the
    #: default 128px chain, two on a single 64px panel.
    SCORES_COLUMN_WIDTH = 32
    _SCORES_AWAY_BASELINE = 7
    _SCORES_HOME_BASELINE = 15
    _SCORES_STATUS_BASELINE = 24
    _SCORES_DETAIL_BASELINE = 31

    def scores_per_page(self) -> int:
        """How many games one frame of the scores grid holds."""
        return max(1, self.width // self.SCORES_COLUMN_WIDTH)

    def draw_scores(self, canvas: Any, games: Sequence[Game]) -> None:
        """Several games at once (#269): one 32px column each, away over home.

        ``5x7`` face so it reads across a room: abbreviation (team colour)
        and score per row, then the status in the state's colour with the
        period in tiny text under it. A short last page is centred rather
        than left-aligned. No situation or SOG -- those stay scoped to the
        single-game scene.
        """
        canvas.Clear()
        games = list(games)[: self.scores_per_page()]
        if not games:
            return
        width = self.SCORES_COLUMN_WIDTH
        left = (self.width - len(games) * width) // 2
        for i, game in enumerate(games):
            x0 = left + i * width
            if i:
                self.vline(canvas, x0 - 1, 1, self.height - 2, DIM)
            # One blank column each side of the divider.
            self._draw_scores_column(canvas, game, x0, x0 + width - 2)

    def _draw_scores_column(self, canvas: Any, game: Game, x0: int, right: int) -> None:
        font = self.fonts.small
        for side, baseline in (
            (game.away, self._SCORES_AWAY_BASELINE),
            (game.home, self._SCORES_HOME_BASELINE),
        ):
            self.text(canvas, font, x0 + 1, baseline, team_color(side.abbrev), side.abbrev)
            if not game.is_pregame:
                self.text_right(canvas, font, right, baseline, WHITE, str(side.score))
        status, detail = self._scores_status(game)
        color = self._status_color(game)
        cx = (x0 + right) // 2
        self.text_center(canvas, font, cx, self._SCORES_STATUS_BASELINE, color, status)
        if detail:
            self.text_center(
                canvas, self.fonts.tiny, cx, self._SCORES_DETAIL_BASELINE, self._dim(color), detail
            )

    def _scores_status(self, game: Game) -> tuple[str, str]:
        """``(status, detail)`` sized for a 32px column; ``status_label`` is too wide."""
        if game.is_pregame:
            return game.start_label(self.tz), ""
        if game.is_final:
            return "FINAL", game.period_label() if game.period_type in ("OT", "SO") else ""
        if game.period_type == "SO":
            return "SO", ""
        if game.in_intermission:
            return "INT", game.period_label()
        return game.clock_time, game.period_label()

    def draw_clock(self, canvas: Any, now: datetime, favourite: str | None = None) -> None:
        """Idle scene: the time, for when there is no hockey to show.

        Coloured with the favourite team's colours when one is configured
        (#123); otherwise WHITE/SUBDUED exactly as before, same
        graceful-fallback precedent as every other favourite-scoped feature.
        The date line uses the secondary colour dimmed rather than at full
        saturation, to keep the same "time leads, date is deemphasized"
        hierarchy that SUBDUED gave it -- a straight colour swap would have
        both lines competing for attention instead.
        """
        from .holiday import team_color as sport_color
        from .holiday import team_secondary_color as sport_secondary

        canvas.Clear()
        local = now.astimezone(self.tz)
        # The colour lookups follow the sport the caller set (``holiday.use_sport``): a football
        # team's colours under a ranked list whose first team is a football team (epic #470).
        time_color = sport_color(favourite) if favourite else WHITE
        date_color = self._dim(sport_secondary(favourite)) if favourite else SUBDUED
        self.text_center(
            canvas, self.fonts.large, self.width // 2, 15, time_color, local.strftime("%-I:%M %p")
        )
        self.text_center(
            canvas,
            self.fonts.small,
            self.width // 2,
            self.height - 2,
            date_color,
            local.strftime("%a %b %-d").upper(),
        )

    def draw_christmas_tree(
        self,
        canvas: Any,
        now: datetime,
        favourite: str,
        egg: tuple[str, float] | None = None,
    ) -> None:
        """The holiday rotation screen in December (#243): a twinkling tree in
        the favourite's colours on the left, the countdown to the 25th right.

        ``egg`` is a rare extra (#509), ``(kind, age)`` from ``ScoreboardApp._tree_egg``: the
        ``quote`` replaces the countdown's words, the ``squirrel`` pops out of the tree and the
        ``fire`` burns it down to twigs.
        """
        from .holiday import (
            TREE_QUOTE,
            TREE_WIDTH,
            christmas_countdown,
            draw_burning_tree,
            draw_christmas_tree,
            draw_tree_squirrel,
        )

        canvas.Clear()
        local = now.astimezone(self.tz)
        tick = int(now.timestamp() * 2)
        lines = christmas_countdown(local.date())
        left = TREE_WIDTH + 6  # the text column starts here
        room = self.width - left - 2
        fits = lines is not None and all(
            text_width(font, line) <= room
            for font, line in zip((self.fonts.large, self.fonts.medium), lines, strict=True)
        )
        if not fits:
            # A single 64px panel has no room beside the tree: just the tree.
            x = (self.width - TREE_WIDTH) // 2
            draw_christmas_tree(canvas, x, 1, tick, favourite, self.width, self.height)
            return
        if egg is not None and egg[0] == "fire":
            draw_burning_tree(canvas, 3, 1, egg[1], tick, favourite, self.width, self.height)
        else:
            draw_christmas_tree(canvas, 3, 1, tick, favourite, self.width, self.height)
        if egg is not None and egg[0] == "squirrel":
            draw_tree_squirrel(canvas, 3, 1, egg[1], self.width, self.height)
        top, bottom = lines
        if egg is not None and egg[0] == "quote":
            quote = (
                text_width(self.fonts.large, TREE_QUOTE[0]) <= room
                and text_width(self.fonts.medium, TREE_QUOTE[1]) <= room
            )
            if quote:
                top, bottom = TREE_QUOTE
        centre = (left + self.width) // 2
        top_colour = team_color(favourite) if favourite else (220, 0, 30)
        self.text_center(canvas, self.fonts.large, centre, 14, top_colour, top)
        self.text_center(canvas, self.fonts.medium, centre, self.height - 4, (0, 200, 60), bottom)

    def draw_thanksgiving(
        self,
        canvas: Any,
        now: datetime,
        favourite: str,
        egg: tuple[str, float] | None = None,
    ) -> None:
        """The holiday rotation screen in November (like the December tree): a turkey on the
        left, the countdown to Thanksgiving on the right, the top line in the favourite's colour.
        On Thanksgiving Day itself the bird is dinner: a steaming roast on a
        platter, and no turkey run (#626, an egg: not in the guide or the demo).

        ``egg`` is the turkey run (#516), ``("turkey", age)`` from ``ScoreboardApp._turkey_egg``.
        """
        from .holiday import (
            THANKSGIVING_DAY_LINES,
            THANKSGIVING_TEXT,
            TURKEY_RUN_SECONDS,
            TURKEY_SCREEN_HEIGHT,
            TURKEY_SCREEN_WIDTH,
            draw_thanksgiving_roast,
            draw_thanksgiving_turkey,
            draw_turkey_run,
            thanksgiving_countdown,
            turkey_patches,
            turkey_text_shake,
        )

        canvas.Clear()
        local = now.astimezone(self.tz)
        tick = int(now.timestamp() * 2)
        lines = thanksgiving_countdown(local.date())
        day = lines == THANKSGIVING_DAY_LINES
        draw_bird = draw_thanksgiving_roast if day else draw_thanksgiving_turkey
        top = (self.height - TURKEY_SCREEN_HEIGHT) // 2
        left = TURKEY_SCREEN_WIDTH + 6  # the text column starts here
        room = self.width - left - 2
        fits = lines is not None and all(
            text_width(font, line) <= room
            for font, line in zip((self.fonts.large, self.fonts.medium), lines, strict=True)
        )
        if not fits:
            # A single 64px panel has no room beside the turkey: just the turkey.
            x = (self.width - TURKEY_SCREEN_WIDTH) // 2
            draw_bird(canvas, x, top, tick, self.width, self.height)
            return
        run = egg[1] if egg is not None and egg[0] == "turkey" and not day else None
        if run is not None and run >= TURKEY_RUN_SECONDS:
            run = None
        if run is None:
            draw_bird(canvas, 3, top, tick, self.width, self.height)
        first, second = lines
        centre = (left + self.width) // 2
        first_colour = team_color(favourite) if favourite else THANKSGIVING_TEXT
        shake_x, shake_y = turkey_text_shake(run) if run is not None else (0, 0)
        self.text_center(
            canvas, self.fonts.large, centre + shake_x, 14 + shake_y, first_colour, first
        )
        self.text_center(
            canvas,
            self.fonts.medium,
            centre + shake_x,
            self.height - 4 + shake_y,
            THANKSGIVING_TEXT,
            second,
        )
        if run is not None:
            for px, py in turkey_patches(run, self.width):
                for dy in range(5):
                    for dx in range(4):
                        if 0 <= px + dx < self.width and 0 <= py + dy < self.height:
                            canvas.SetPixel(px + dx, py + dy, 0, 0, 0)
            draw_turkey_run(canvas, run, tick, top, self.width, self.height)

    def draw_blowout(self, canvas: Any, game: Game, favourite: str) -> None:
        """The blowout Easter egg (#326): see blowout.py. A toilet at each edge
        where the logos go, the caption between, the score from the loser's side.
        A single 64px panel has no room beside the caption: one toilet, centred."""
        canvas.Clear()
        mine, theirs = (
            (game.home, game.away) if game.home.abbrev == favourite else (game.away, game.home)
        )
        top = (self.height - blowout.HEIGHT) // 2
        if self.width < 128:
            blowout.draw_toilet(canvas, (self.width - blowout.WIDTH) // 2, top)
            return
        blowout.draw_toilet(canvas, 8, top)
        blowout.draw_toilet(canvas, self.width - 8 - blowout.WIDTH, top, flip=True)
        cx = self.width // 2
        self.text_center(canvas, self.fonts.large, cx, 14, (255, 40, 40), "BLOWOUT")
        line = f"{mine.abbrev} {mine.score} - {theirs.score} {theirs.abbrev}"
        self.text_center(canvas, self.fonts.small, cx, self.height - 5, WHITE, line)

    def draw_fb_scores(self, canvas: Any, game: Any) -> None:
        """The plain football scoreboard for one game (#352); see ``football_scenes``."""
        from . import football_scenes

        football_scenes.draw_fb_scores(self, canvas, game)

    def draw_fb_field(self, canvas: Any, game: Any) -> None:
        """The resting football field (#359); see ``football_scenes``."""
        from . import football_scenes

        football_scenes.draw_fb_field(self, canvas, game)

    def draw_fb_halftime(self, canvas: Any, game: Any) -> None:
        """The halftime card (#388); see ``football_scenes``."""
        from . import football_scenes

        football_scenes.draw_fb_halftime(self, canvas, game)

    def draw_fb_countdown(self, canvas: Any, game: Any, now: Any) -> None:
        """The football kickoff countdown (#423); see ``football_idle``."""
        from . import football_idle

        football_idle.draw_fb_countdown(self, canvas, game, now)

    def draw_fb_redzone(self, canvas: Any, game: Any, seconds: float) -> None:
        """The red zone alert over the idle screens; see ``football_idle``."""
        from . import football_idle

        football_idle.draw_fb_redzone(self, canvas, game, seconds)

    def draw_fb_upset(self, canvas: Any, game: Any, upset: Any, seconds: float) -> None:
        """The upset alert: a ranked college team losing to a lower-ranked one (#557)."""
        from . import football_upset

        football_upset.draw_fb_upset(self, canvas, game, upset, seconds)

    def draw_fb_champion(self, canvas: Any, game: Any, seconds: float) -> None:
        """The national champion, once the title game is final (#641)."""
        from . import football_champion

        football_champion.draw_fb_champion(self, canvas, game, seconds)

    def draw_fb_preview(self, canvas: Any, view: Any, now: Any) -> None:
        """The football next-game preview (#424); see ``football_idle``."""
        from . import football_idle

        football_idle.draw_fb_preview(self, canvas, view, now)

    def draw_fb_bye(self, canvas: Any, view: Any, now: Any) -> None:
        """The football bye-week screen (#425); see ``football_idle``."""
        from . import football_idle

        football_idle.draw_fb_bye(self, canvas, view, now)

    def draw_fb_final(self, canvas: Any, view: Any, now: Any) -> None:
        """The held football final with its recap (#426); see ``football_idle``."""
        from . import football_idle

        football_idle.draw_fb_final(self, canvas, view, now)

    def draw_fb_standings(self, canvas: Any, view: Any, page: int = 0) -> None:
        """The football division and conference standings (#427); see ``football_idle``."""
        from . import football_idle

        football_idle.draw_fb_standings(self, canvas, view, page)

    def draw_fb_week(self, canvas: Any, view: Any, page: int = 0) -> None:
        """The league's week as a grid of scores (#428); see ``football_idle``."""
        from . import football_idle

        football_idle.draw_fb_week(self, canvas, view, page)

    def draw_fb_schedule(self, canvas: Any, view: Any, now: Any) -> None:
        """The favourite's next three games (#429); see ``football_idle``."""
        from . import football_idle

        football_idle.draw_fb_schedule(self, canvas, view, now)

    def draw_fb_play_scene(self, canvas: Any, scene: Any) -> None:
        """A football play, its text, or an event on screen (#377); see ``football_plays``."""
        from . import football_plays

        football_plays.draw(self, canvas, scene)

    def draw_message(self, canvas: Any, title: str, subtitle: str = "") -> None:
        canvas.Clear()
        if subtitle:
            self.text_center(canvas, self.fonts.medium, self.width // 2, 13, WHITE, title)
            self.text_center(
                canvas, self.fonts.small, self.width // 2, self.height - 3, SUBDUED, subtitle
            )
        else:
            self.text_center(
                canvas, self.fonts.medium, self.width // 2, self.height // 2 + 4, WHITE, title
            )

    def draw_ap_setup(
        self,
        canvas: Any,
        ssid: str,
        password: str | None,
        qr_matrix: Sequence[Sequence[bool]] | None,
    ) -> None:
        """First-boot WiFi setup (#131 follow-up): SSID/password as text on
        the left half, a join QR code on the right half.

        The QR is confined to one physical panel half, never centred across
        the full width -- centring it would straddle the seam between the
        two chained 64x32 panels at x=64, breaking a pattern a scanner
        needs contiguous. Verified live on real hardware: dark modules on a
        light background is required (a strict validator rejected the
        inverse), and 1px-per-module is the only size that fits this
        panel's 32px height at all -- which is also why there is no quiet
        zone drawn beyond what already surrounds it; there is no height to
        spare for one.

        ``password is None`` means the AP came up open (no passphrase
        needed), not WPA2-protected -- shown and encoded differently, never
        as an empty-string password.
        """
        canvas.Clear()
        half = self.width // 2

        if qr_matrix:
            h = len(qr_matrix)
            w = len(qr_matrix[0]) if h else 0
            if w <= self.width - half and h <= self.height:
                for y in range(self.height):
                    for x in range(half, self.width):
                        canvas.SetPixel(x, y, *WHITE)
                ox = half + (self.width - half - w) // 2
                oy = (self.height - h) // 2
                for y, row in enumerate(qr_matrix):
                    for x, val in enumerate(row):
                        if val:
                            canvas.SetPixel(ox + x, oy + y, 0, 0, 0)
            else:
                # Not just theoretical: caught live when app.py's QR builder
                # didn't pass border=0 -- the library's own default quiet
                # zone alone was enough to blow past 32px with no exception
                # raised anywhere, so nothing else would have explained a
                # panel with text but no QR without this.
                log.warning(
                    "AP setup QR (%dx%d modules) doesn't fit one panel half "
                    "(%dx%d available); showing SSID/password text only",
                    w,
                    h,
                    self.width - half,
                    self.height,
                )

        # Left half only, same seam-avoidance reasoning as the QR above --
        # the default SSID does not fit even alone at this width (20 chars
        # vs. ~15 that fit in 62px on the tiny font), so this leans on
        # _fit_text rather than promising every SSID renders in full.
        max_w = half - 2
        self.text(
            canvas,
            self.fonts.tiny,
            1,
            7,
            WHITE,
            self._fit_text(self.fonts.tiny, "WIFI SETUP", max_w),
        )
        self.text(canvas, self.fonts.tiny, 1, 14, SUBDUED, "SSID:")
        self.text(
            canvas, self.fonts.tiny, 1, 21, WHITE, self._fit_text(self.fonts.tiny, ssid, max_w)
        )
        if password is None:
            self.text(
                canvas,
                self.fonts.tiny,
                1,
                28,
                SUBDUED,
                self._fit_text(self.fonts.tiny, "OPEN NETWORK", max_w),
            )
        else:
            self.text(canvas, self.fonts.tiny, 1, 28, SUBDUED, "PW:")
            self.text(
                canvas,
                self.fonts.tiny,
                16,
                28,
                WHITE,
                self._fit_text(self.fonts.tiny, password, max_w - 15),
            )

    def draw_date(self, canvas: Any, view: DateView, now: datetime) -> None:
        """The ``dates`` rotation screen (#524): one important date's icon on the left, the owner's
        label over a big countdown (``12 DAYS``, ``TOMORROW``) on the right, and when the date
        counts years a small ``TURNS 8`` / ``8 YEARS`` line under it.

        On the day itself the big line is a greeting that cycles colours, the icon bobs and
        confetti twinkles, all a pure function of the half-second tick (the normal 2fps loop, never
        the fast one). With no room beside the icon (a single 64px panel) the text is centred alone.
        """
        canvas.Clear()
        tick = int(now.timestamp() * 2)
        today = view.days <= 0
        big = countdown_text(view)
        years = years_text(view)
        box_w, box_h = date_icons.ICON_BOX
        left = 3 + box_w + 5
        room = self.width - left - 2
        icon = (
            text_width(self.fonts.large, big) <= room or text_width(self.fonts.medium, big) <= room
        ) and text_width(self.fonts.medium, view.text[:6]) <= room
        if icon:
            centre = (left + self.width) // 2
        else:
            centre, room = self.width // 2, self.width - 4
        label = self._cut_text(self.fonts.medium, view.text, room)
        big_font = next(
            (f for f in (self.fonts.large, self.fonts.medium) if text_width(f, big) <= room),
            self.fonts.small,
        )
        label_rgb = date_icons.ICON_COLOURS.get(view.icon, ACCENT)
        big_rgb = date_icons.CONFETTI[tick % len(date_icons.CONFETTI)] if today else WHITE
        if years:
            label_y, big_y, years_y = 9, 21, self.height - 2
        else:
            label_y, big_y, years_y = 12, 26, 0
        if icon:
            date_icons.draw_icon(
                canvas,
                view.icon,
                3,
                (self.height - box_h) // 2,
                self.width,
                self.height,
                bob=tick % 2 if today else 0,
            )
        self.text_center(canvas, self.fonts.medium, centre, label_y, label_rgb, label)
        self.text_center(canvas, big_font, centre, big_y, big_rgb, big)
        if years:
            self.text_center(
                canvas,
                self.fonts.tiny,
                centre,
                years_y,
                SUBDUED if not today else WHITE,
                self._cut_text(self.fonts.tiny, years, room),
            )
        if today:
            edge = [(self.width - 7, 0, self.width, self.height)]
            if icon:
                edge.append((0, 0, 3, self.height))
            else:
                edge.append((0, 0, 7, self.height))
            date_icons.draw_confetti(canvas, tick, edge, self.width, self.height)

    #: A tile's progress bar: three rows at the foot of the panel, its right end at the edge.
    TILE_BAR_ROWS = 3
    TILE_ICON_SCALE = 2

    def draw_tile(self, canvas: Any, view: TileView) -> None:
        """The ``tiles`` rotation screen (#661): one readout, the icon on the left, the label over
        the value on the right and, when the sender gave a ``progress``, a bar along the bottom.

        Static, so it runs at the normal 2fps loop. With no room beside the icon (a single 64px
        panel) the text is centred alone. The bar is one pixel of outline round a fill in the
        tile's colour; the fill is whole pixels, rounded down, so 100% is the only full bar.
        """
        canvas.Clear()
        icon_px = alert_icons.SIZE * self.TILE_ICON_SCALE
        has_icon = self.width >= 128
        left = 3 + icon_px + 5 if has_icon else 2
        room = self.width - left - 2
        centre = left + room // 2
        if has_icon:
            alert_icons.draw_icon(
                canvas,
                view.icon,
                view.color,
                3,
                (self.height - icon_px) // 2 - (2 if view.progress is not None else 0),
                self.width,
                self.height,
                self.TILE_ICON_SCALE,
            )
        label = self._cut_text(self.fonts.medium, view.label, room)
        bar = view.progress is not None
        label_y, value_y = (10, 22) if bar else (12, 26)
        self.text_center(canvas, self.fonts.medium, centre, label_y, view.color, label)
        if view.value:
            font = next(
                (
                    f
                    for f in (self.fonts.large, self.fonts.medium)
                    if text_width(f, view.value) <= room
                ),
                self.fonts.small,
            )
            self.text_center(
                canvas, font, centre, value_y, WHITE, self._cut_text(font, view.value, room)
            )
        if bar:
            self._draw_tile_bar(canvas, left, self.width - 3, view)

    def _draw_tile_bar(self, canvas: Any, x0: int, x1: int, view: TileView) -> None:
        rows = self.TILE_BAR_ROWS
        top = self.height - rows - 1
        inner = x1 - x0 - 1
        filled = int(inner * (view.progress or 0.0) / 100.0)
        for y in range(top, top + rows):
            self.hline(canvas, x0, x1, y, DIM)
        self.vline(canvas, x0, top, top + rows - 1, SUBDUED)
        self.vline(canvas, x1, top, top + rows - 1, SUBDUED)
        if filled > 0:
            for y in range(top, top + rows):
                self.hline(canvas, x0 + 1, x0 + filled, y, view.color)

    @staticmethod
    def _cut_text(font: Any, text: str, room: int) -> str:
        """``text`` cut from the end until it is no wider than ``room`` pixels."""
        while text and text_width(font, text) > room:
            text = text[:-1]
        return text.rstrip()

    def draw_stocks(self, canvas: Any, views: tuple[StockView, ...], px: int) -> None:
        """The ``stocks`` rotation screen: every stock side by side in one strip, ``px`` pixels
        scrolled left (0 is the strip fully painted from the left edge: the first stocks on the
        panel). The strip is a loop: it is drawn twice, back to back, so as the last stock leaves
        on the left the first is already coming round behind it. A strip that fits the panel stays
        still (``stocks.scrolls``) and is drawn once: a second copy would only repeat it beside
        itself (one stock showed twice, one per panel).

        A stock is its symbol over its price and the day's change, the change green up and red down
        (grey when flat or when the feed has nothing: ``NO DATA``). Blocks wholly off the panel are
        not drawn. The widths are ``stocks.block_width``'s, so the slot's length matches the strip.
        """
        canvas.Clear()
        loop = strip_width(views)
        for start in (-px, loop - px) if scrolls(views, self.width) else (0,):
            x = start
            for view in views:
                width = block_width(view)
                if x + width > 0 and x < self.width:
                    self._draw_stock(canvas, view, x, width)
                x += width

    def _draw_stock(self, canvas: Any, view: StockView, x: int, width: int) -> None:
        colour = {True: LIVE, False: LOSS, None: SUBDUED}[view.up]
        x += 2
        self.text(canvas, self.fonts.medium, x, 11, ACCENT, view.symbol)
        if view.change:
            after = x + text_width(self.fonts.medium, view.symbol) + DETAIL_CHAR_WIDTH
            self.text(canvas, self.fonts.small, after, 11, colour, view.change)
        self.text(canvas, self.fonts.large, x, 27, WHITE if view.change else SUBDUED, view.price)
        self.vline(canvas, x - 2 + width - GAP // 2, 5, self.height - 6, DIM)

    def draw_address(
        self,
        canvas: Any,
        ip: str | None,
        port: int,
        qr_matrix: Sequence[Sequence[bool]] | None,
        name: str | None = None,
    ) -> None:
        """Where to reach the admin page (#293): the name (#292) and IP as
        text on the left half, a QR code to the full URL on the right.

        With a ``name`` (``kitchen.local``) it leads and the IP is the
        fallback line; one too wide for the half drops its ``.local``, then
        truncates. Without one the layout is the original IP-only one.

        Same layout rules as ``draw_ap_setup``: the QR stays inside one
        physical panel half so it never straddles the seam, dark modules on
        white, 1px per module. On a panel too narrow for readable text next
        to it (a single 64px one) the QR is centred alone -- it carries the
        whole URL anyway. The port is its own line rather than ``:8080`` on
        the IP's, which wouldn't fit the half; port 80 is omitted.
        """
        canvas.Clear()
        half = self.width // 2
        text_wide = half >= 56
        box_x0 = half if text_wide else 0
        box_w = self.width - box_x0
        if qr_matrix:
            h = len(qr_matrix)
            w = len(qr_matrix[0]) if h else 0
            if w <= box_w and h <= self.height:
                if text_wide:
                    for y in range(self.height):
                        for x in range(box_x0, self.width):
                            canvas.SetPixel(x, y, *WHITE)
                ox = box_x0 + (box_w - w) // 2
                oy = (self.height - h) // 2
                if not text_wide:
                    # No half-panel backdrop here: a white square just
                    # around the code, so the rest of the panel stays dark.
                    for y in range(oy - 1, oy + h + 1):
                        for x in range(ox - 1, ox + w + 1):
                            if 0 <= x < self.width and 0 <= y < self.height:
                                canvas.SetPixel(x, y, *WHITE)
                for y, row in enumerate(qr_matrix):
                    for x, val in enumerate(row):
                        if val:
                            canvas.SetPixel(ox + x, oy + y, 0, 0, 0)
            else:
                log.warning(
                    "Admin address QR (%dx%d modules) doesn't fit (%dx%d available)",
                    w,
                    h,
                    box_w,
                    self.height,
                )
        if not text_wide:
            return
        max_w = half - 2
        tiny = self.fonts.tiny
        if name:
            shown = name
            if text_width(tiny, shown) > max_w:
                shown = shown.removesuffix(".local")
            title = "ADMIN PAGE" if port == 80 else f"ADMIN :{port}"
            self.text(canvas, tiny, 1, 7, SUBDUED, self._fit_text(tiny, title, max_w))
            self.text(canvas, tiny, 1, 15, WHITE, self._fit_text(tiny, shown, max_w))
            self.text(canvas, tiny, 1, 22, WHITE, self._fit_text(tiny, ip or "NO NETWORK", max_w))
            self.text(canvas, tiny, 1, 30, SUBDUED, self._fit_text(tiny, "SCAN TO OPEN", max_w))
            return
        self.text(canvas, tiny, 1, 7, WHITE, self._fit_text(tiny, "ADMIN PAGE", max_w))
        self.text(canvas, tiny, 1, 15, WHITE, self._fit_text(tiny, ip or "NO NETWORK", max_w))
        if ip and port != 80:
            self.text(canvas, tiny, 1, 22, SUBDUED, self._fit_text(tiny, f"PORT {port}", max_w))
        self.text(canvas, tiny, 1, 30, SUBDUED, self._fit_text(tiny, "SCAN TO OPEN", max_w))

    def draw_wifi_join(self, canvas: Any, status: str | None, ssid: str | None) -> None:
        """WiFi join outcome (#133): shown while scoreboard.wifi_join is
        attempting a network submitted via the setup page, or briefly after,
        before falling through to whatever's next (normal game data if
        actually online, or the ap_setup SSID/QR scene again if a failed
        attempt brought the AP back).

        No SSID named in the "failed" case deliberately: the AP's real name
        might not be the default, and ap_setup's own scene (about to show
        next, once this one's display window ends) already names it
        correctly from its own state file -- duplicating that name here
        would just be a second place it could go stale.
        """
        canvas.Clear()
        cx = self.width // 2
        max_w = self.width - 4
        if status == "connected":
            title, color, subtitle = "CONNECTED!", LIVE, ssid or ""
        elif status == "failed":
            title, color, subtitle = "COULD NOT CONNECT", ACCENT, "REJOINING SETUP MODE..."
        else:
            title, color, subtitle = "JOINING...", WHITE, ssid or ""
        self.text_center(
            canvas,
            self.fonts.medium,
            cx,
            13,
            color,
            self._fit_text(self.fonts.medium, title, max_w),
        )
        self.text_center(
            canvas,
            self.fonts.small,
            cx,
            self.height - 3,
            SUBDUED,
            self._fit_text(self.fonts.small, subtitle, max_w),
        )

    # -- helpers ---------------------------------------------------------

    @staticmethod
    def _fit_text(font: Any, text: str, max_width: int) -> str:
        """Truncate ``text`` with a trailing "..." so it never exceeds
        ``max_width`` -- the off-panel-text guarantee everywhere else in
        this renderer holds for arbitrary, user-configured AP SSIDs/
        passwords too, not just the fixed strings the rest of the app
        draws.
        """
        if text_width(font, text) <= max_width:
            return text
        truncated = text
        while truncated and text_width(font, truncated + "...") > max_width:
            truncated = truncated[:-1]
        return f"{truncated}..." if truncated else text[:1]

    @staticmethod
    def _dim(color: tuple[int, int, int], factor: float = 0.5) -> tuple[int, int, int]:
        r, g, b = color
        return (round(r * factor), round(g * factor), round(b * factor))

    @staticmethod
    def _status_color(game: Game) -> tuple[int, int, int]:
        if game.in_intermission:
            return INTERMISSION
        if game.is_live:
            return LIVE
        if game.is_final:
            return FINAL
        return PREGAME
