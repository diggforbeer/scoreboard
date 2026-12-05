"""What the college idle screens show (#551 and its siblings): plain data, built from the cached
polls and the slate, with no drawing. ``idle_screens.py`` registers each builder as a screen's
``should_show``; ``display/college_idle.py`` draws the view it returns."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from ..config import CFP_FIELD_DEFAULT
from .bowls import ARMY_NAVY_HEADLINE, BowlName, bowl_name
from .college_rankings import POLL_AP, POLL_CFP, POLL_NAMES
from .college_standings import ConferenceRow, short_conference
from .rivalries import in_rivalry_window

if TYPE_CHECKING:
    from .idle_screens import IdleContext
    from .models import FbGame


#: ``FbGame.season_type`` of a bowl or Playoff game.
POSTSEASON = 3


@dataclass(frozen=True, slots=True)
class PollRow:
    rank: int
    abbrev: str
    record: str
    #: Places gained since the last poll (negative = fell); ``None`` for a team new to the poll.
    movement: int | None
    #: The voting points (0 where the poll has none).
    points: int
    #: A first-place vote count above zero, shown beside the points.
    firsts: int
    #: The team's conference, short (``SEC``, ``B1G``); the committee's rankings carry it, the AP's
    #: do not.
    conference: str = ""


@dataclass(frozen=True, slots=True)
class PollView:
    """A ranking poll as a scrolling table."""

    key: str
    #: ``AP TOP 25``.
    title: str
    #: The three short lines the label block at the left of the table shows.
    label: tuple[str, str, str]
    rows: tuple[PollRow, ...]
    #: The lead college team, highlighted when it is in the poll.
    team: str
    #: A line is drawn after this many rows (the playoff cut on the committee's screen); 0 draws
    #: none, as for the AP.
    cut: int = 0

    @property
    def scroll_rows(self) -> int:
        """How many rows the slot has to scroll past (``football.scroll``)."""
        return len(self.rows)


#: The label block's lines for each poll's screen.
POLL_LABELS = {POLL_AP: ("AP", "TOP", "25"), POLL_CFP: ("CFP", "RANK", "25")}


def build_poll(ctx: IdleContext, key: str, cut: int = 0) -> PollView | None:
    """The poll ``key`` as a view, or ``None`` when there is no fresh copy of it: not fetched yet,
    or older than ``FRESH_DAYS`` (out of season), so the screen is skipped rather than shown blank.
    ``chosen()`` is not used: the AP's screen is the AP's whatever ``college_poll`` says."""
    polls = ctx.idle.polls()
    poll = polls.get(key, ctx.utc) if polls is not None else None
    if poll is None or not poll.entries:
        return None
    rows = tuple(
        PollRow(
            rank=e.rank,
            abbrev=e.abbrev,
            record=e.record,
            movement=e.movement,
            points=int(e.points),
            firsts=e.first_place_votes,
            conference=short_conference(e.conference),
        )
        for e in poll.entries
    )
    return PollView(
        key=key,
        title=POLL_NAMES[key].upper(),
        label=POLL_LABELS[key],
        rows=rows,
        team=ctx.config.favourite_team.strip().upper(),
        cut=cut,
    )


def build_ap(ctx: IdleContext) -> PollView | None:
    return build_poll(ctx, POLL_AP)


def build_cfp(ctx: IdleContext) -> PollView | None:
    """The Playoff Committee's rankings (#552), only once they exist for this season: they start
    around week 10, so before that ESPN sends none (``None``), and last season's last table is
    older than ``FRESH_DAYS`` by the time the next season has begun."""
    return build_poll(ctx, POLL_CFP, cut=getattr(ctx.config, "cfp_field", CFP_FIELD_DEFAULT))


@dataclass(frozen=True, slots=True)
class ConferenceView:
    """The lead team's conference as a scrolling table (#553)."""

    #: ``Southeastern Conference``.
    name: str
    #: ``SEC``, for the label block.
    short: str
    rows: tuple[ConferenceRow, ...]
    #: The lead college team, highlighted.
    team: str

    @property
    def scroll_rows(self) -> int:
        return len(self.rows)


def build_conference(ctx: IdleContext) -> ConferenceView | None:
    """The lead team's conference, or ``None`` (skip, never blank) when the standings are not
    fetched yet or stale, the team is in none, or no team in it has played a game (the table is
    all zeros before the season)."""
    standings = ctx.idle.college_standings(ctx.now)
    team = ctx.config.favourite_team.strip().upper()
    table = standings.conference_of(team) if standings is not None and team else None
    if table is None or not table.played:
        return None
    return ConferenceView(table.name, table.short, table.rows, team)


# -- the scores grid (#556) -----------------------------------------------------------------------

#: Games on one frame of the grid: four 32px columns across the 128px chain (idle screens are 128px
#: only), the same as hockey's ``scores_grid``.
SCORES_PER_PAGE = 4


@dataclass(frozen=True, slots=True)
class ScoresView:
    """The slate for the scores grid, ranked games first, in pages of ``SCORES_PER_PAGE``."""

    games: tuple[FbGame, ...]

    @property
    def pages(self) -> int:
        return max(-(-len(self.games) // SCORES_PER_PAGE), 1)

    def page(self, number: int) -> tuple[FbGame, ...]:
        start = number * SCORES_PER_PAGE
        return self.games[start : start + SCORES_PER_PAGE]


def _best_rank(game: FbGame) -> int:
    ranks = [t.rank for t in (game.away, game.home) if t.rank]
    return min(ranks) if ranks else 99


def scores_order(games: Sequence[FbGame], ranked_only: bool) -> tuple[FbGame, ...]:
    """Games with a ranked team first (best rank leading), then the rest; each group in kickoff
    order, so the order is steady while a game's score changes. ``ranked_only`` drops the rest."""
    far = datetime.max.replace(tzinfo=UTC)
    picked = [g for g in games if _best_rank(g) < 99 or not ranked_only]
    return tuple(sorted(picked, key=lambda g: (_best_rank(g), g.start_utc or far, g.id)))


def build_scores(ctx: IdleContext) -> ScoresView | None:
    """The scoreboard already polled, filtered by ``football.college_scores``; ``None`` with
    nothing to list (the slot is skipped, never shown blank)."""
    games = scores_order(ctx.games, getattr(ctx.config, "college_scores", "all") == "ranked")
    return ScoresView(games) if games else None


# -- the bowl schedule (cfb_bowls) ----------------------------------------------------------------

#: Rows the bowl schedule holds besides a ranked-list team's own games, which are always all in:
#: eight scroll past in about 8 seconds (``football.scroll``), so the slot stays short.
BOWL_FILL_ROWS = 8
#: The most rivalry games the recap holds (a full rivalry Saturday has about twenty).
RIVALRY_ROWS = 16


@dataclass(frozen=True, slots=True)
class BowlRow:
    """One postseason game of the schedule."""

    game: FbGame
    #: A team of the ranked list plays in it: the row is drawn white with a bar beside it.
    mine: bool
    name: BowlName


@dataclass(frozen=True, slots=True)
class BowlsView:
    """The bowl schedule as a scrolling table: the ranked list's own bowls first (live, then by
    date, results last), then the next bowls still to be played in date order."""

    rows: tuple[BowlRow, ...]

    @property
    def scroll_rows(self) -> int:
        return len(self.rows)


def _postseason_games(ctx: IdleContext) -> list[FbGame]:
    """Every postseason game the board has, de-duplicated by id: today's slate (the freshest, a live
    game's score) over the week's games over the whole postseason slate."""
    week, bowls = ctx.idle.week(ctx.now), ctx.idle.bowls(ctx.now)
    pools = (ctx.games, week.games if week is not None else (), bowls.games if bowls else ())
    seen: dict[int, FbGame] = {}
    for pool in pools:
        for game in pool:
            if (
                game.season_type == POSTSEASON or game.headline == ARMY_NAVY_HEADLINE
            ) and game.id not in seen:
                seen[game.id] = game
    return list(seen.values())


def build_bowls(ctx: IdleContext) -> BowlsView | None:
    """The bowl schedule, or ``None`` (skip, never blank) when the board has no postseason games.

    The ranked list's teams are featured: every game one of them plays (the favourite and the
    followed teams) is in, whatever its state, and the rest of the slate fills the table with the
    bowls still to be played. Nothing is drawn for a bowl that has been played unless a team of
    the list was in it."""
    games = _postseason_games(ctx)
    if not games:
        return None
    team_list = {
        t.strip().upper()
        for t in (ctx.config.favourite_team, *getattr(ctx.config, "followed_teams", ()))
        if t
    }
    mine = sorted(
        (g for g in games if any(g.involves(t) for t in team_list)), key=lambda g: g.sort_key()
    )
    mine_ids = {g.id for g in mine}
    rest = sorted(
        (g for g in games if g.id not in mine_ids and g.is_pregame),
        key=lambda g: (g.start_utc or datetime.max.replace(tzinfo=UTC), g.id),
    )[:BOWL_FILL_ROWS]
    rows = tuple(BowlRow(g, g.id in mine_ids, bowl_name(g.headline)) for g in (*mine, *rest))
    return BowlsView(rows) if rows else None


# -- the rivalry games (cfb_rivalries) ------------------------------------------------------------


def build_rivalries(ctx: IdleContext) -> BowlsView | None:
    """The rivalry games of rivalry week as the bowl schedule's table (#651): today's slate, the
    week's games and the finals the mode remembered, whose pair is in ``rivalries.RIVALRIES``.
    The ranked list's own games lead, in the list's order, then live, upcoming and finished; each
    row is named for its rivalry, in amber. Only in rivalry week and Army-Navy's weekend
    (``in_rivalry_window``); ``None`` (skip, never blank) outside it or with none."""
    if not in_rivalry_window(ctx.utc):
        return None
    week = ctx.idle.week(ctx.now)
    seen: dict[int, FbGame] = {}
    for pool in (ctx.games, week.games if week is not None else (), ctx.remembered):
        for game in pool:
            if game.rivalry and game.id not in seen:
                seen[game.id] = game
    listed = [
        t.strip().upper()
        for t in (ctx.config.favourite_team, *getattr(ctx.config, "followed_teams", ()))
        if t
    ]

    def place(game: FbGame) -> int | None:
        found = [i for i, t in enumerate(listed) if game.involves(t)]
        return min(found) if found else None

    games = sorted(seen.values(), key=lambda g: g.sort_key())
    mine = sorted(
        (g for g in games if place(g) is not None), key=lambda g: (place(g), g.sort_key())
    )
    rest = [g for g in games if place(g) is None]
    rows = tuple(
        BowlRow(g, place(g) is not None, BowlName(g.rivalry, False, True))
        for g in (*mine, *rest)[:RIVALRY_ROWS]
    )
    return BowlsView(rows) if rows else None
