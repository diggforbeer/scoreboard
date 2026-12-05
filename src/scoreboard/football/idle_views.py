"""What the football idle screens show, as plain data (#424 onward).

Pure functions from the cached feed data and the clock to a small frozen view: no drawing, no
fetching. ``idle_screens.py`` registers them; ``display/football_idle.py`` draws them.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from .bowls import TITLE_NAME, bowl_name, game_day
from .rivalries import game_rivalry
from .teams import active_directory, is_team, team, team_by_id

if TYPE_CHECKING:
    from .idle import CalendarEntry, StandingsRow
    from .idle_screens import IdleContext
    from .models import FbGame

#: Primetime is a network's idea; the league's is Eastern time.
EASTERN = ZoneInfo("America/New_York")
#: A game starting at or after this Eastern hour on a Thursday or Monday is a night game.
NIGHT_HOUR = 19

#: The feed's short postseason labels, in the board's wording.
ROUND_LABELS = {
    "Wild Card": "WILD CARD",
    "Div Rd": "DIVISIONAL",
    "Conf Champ": "CONF CHAMP",
    "Super Bowl": "SUPER BOWL",
}
PRESEASON, REGULAR, POSTSEASON = 1, 2, 3


def is_thanksgiving(day: date) -> bool:
    """The fourth Thursday of November."""
    return day.month == 11 and day.weekday() == 3 and 22 <= day.day <= 28


def game_holiday(start_utc: datetime | None, tz: tzinfo) -> str | None:
    """``thanksgiving`` or ``christmas`` for a game on that day in the board's own zone, else
    ``None``: the only two days a game screen gets a holiday decoration."""
    if start_utc is None:
        return None
    day = start_utc.astimezone(tz).date()
    if is_thanksgiving(day):
        return "thanksgiving"
    return "christmas" if day.month == 12 and day.day == 25 else None


def game_tag(start_utc: datetime | None, season_type: int | None = None) -> str:
    """``THANKSGIVING``, ``CHRISTMAS``, ``THU NIGHT``, ``MON NIGHT`` or ``''``, by the game's
    Eastern date and hour. Preseason games carry none."""
    if start_utc is None or season_type == PRESEASON:
        return ""
    local = start_utc.astimezone(EASTERN)
    day = local.date()
    if is_thanksgiving(day):
        return "THANKSGIVING"
    if day.month == 12 and day.day == 25:
        return "CHRISTMAS"
    if local.hour >= NIGHT_HOUR:
        return {3: "THU NIGHT", 0: "MON NIGHT"}.get(day.weekday(), "")
    return ""


def week_label(
    season_type: int | None,
    week: int | None,
    start_utc: datetime | None,
    calendar: tuple[CalendarEntry, ...] = (),
) -> str:
    """``WEEK 11``, ``PRESEASON WK 2``, or the playoff round (``WILD CARD``, ``DIVISIONAL``,
    ``CONF CHAMP``, ``SUPER BOWL``) read from the calendar entry the game's date falls in."""
    if season_type == POSTSEASON:
        for entry in calendar:
            if (
                entry.season_type == POSTSEASON
                and start_utc is not None
                and entry.start is not None
                and entry.end is not None
                and entry.start <= start_utc < entry.end
            ):
                return ROUND_LABELS.get(entry.short_label, entry.short_label.upper())
        return "PLAYOFFS"
    if week is None:
        return ""
    return f"PRESEASON WK {week}" if season_type == PRESEASON else f"WEEK {week}"


@dataclass(frozen=True, slots=True)
class PreviewView:
    """The favourite's next game."""

    away: str
    home: str
    start_utc: datetime
    #: ``''`` or ``THU NIGHT`` / ``MON NIGHT`` / ``THANKSGIVING`` / ``CHRISTMAS``.
    tag: str
    #: ``WEEK 11``, ``WILD CARD``... may be empty.
    week: str
    #: ``5-3-1``; empty when the game is not in a scoreboard the board has.
    away_record: str = ""
    home_record: str = ""
    #: A college team's number in the chosen poll (#554); ``None`` unranked, and always for the NFL.
    away_rank: int | None = None
    home_rank: int | None = None
    #: A postseason game's ``ARLINGTON  ABC``: the venue's city and the network, which the top line
    #: shows in turn with the bowl's name. Empty for any other game and when the feed has neither.
    detail: str = ""
    #: ``False`` when the kickoff is a placeholder (a bowl not yet slotted): the large line says
    #: ``TBD`` and ``day`` replaces the weekday and date, which a placeholder time would get wrong.
    time_known: bool = True
    day: str = ""
    #: A Playoff game or a major bowl: its name is drawn in amber.
    major: bool = False
    #: The national championship game: the preview gets the trophy (#641).
    title: bool = False
    #: A rivalry game's panel name (``PALMETTO BOWL``), which the top line shows in turn with the
    #: week (#561). Empty for any other game.
    rivalry: str = ""


def _known(abbrev: str) -> bool:
    return is_team(abbrev)


def _find_event(ctx: IdleContext, away: str, home: str, start: datetime) -> FbGame | None:
    """The scoreboard's own event for this game (it has the records), if the board has one."""
    pools = [ctx.games]
    week = ctx.idle.week(ctx.now)
    if week is not None:
        pools.append(week.games)
    for pool in pools:
        for game in pool:
            if (
                game.away.abbrev == away
                and game.home.abbrev == home
                and game.start_utc is not None
                and abs(game.start_utc - start) < timedelta(days=1)
            ):
                return game
    return None


def build_preview(ctx: IdleContext) -> PreviewView | None:
    """The favourite's next game, or None (no favourite, nothing scheduled, a game not yet set).

    Candidates are the favourite's not-yet-started game on the scoreboard (the only place a
    preseason or playoff game appears) and the next unplayed game of its season schedule; the
    earlier wins. A ``TBD @ TBD`` playoff game is skipped until its teams are known. Records come
    from the scoreboard event when the board has one, and are left out otherwise.
    """
    favourite = ctx.config.favourite_team
    if not favourite or not _known(favourite):
        return None
    now = ctx.utc
    found: list[tuple[datetime, str, str, int | None, int | None]] = []
    for g in ctx.games:
        playable = (
            g.involves(favourite)
            and g.is_pregame
            and g.start_utc is not None
            and g.start_utc >= now
        )
        if playable and _known(g.away.abbrev) and _known(g.home.abbrev):
            found.append((g.start_utc, g.away.abbrev, g.home.abbrev, g.season_type, g.week))
    schedule = ctx.idle.schedule(team(favourite).espn_id, ctx.now)
    upcoming = schedule.next_game(now) if schedule is not None else None
    if upcoming is not None and upcoming.start_utc is not None:
        found.append(
            (upcoming.start_utc, upcoming.away, upcoming.home, upcoming.season_type, upcoming.week)
        )
    if not found:
        return None
    # Earliest first; on a tie the scoreboard's entry (listed first) wins.
    start, away, home, season_type, week = min(found, key=lambda f: f[0])
    event = _find_event(ctx, away, home, start)
    calendar = ctx.idle.scoreboard.calendar if ctx.idle.scoreboard is not None else ()
    if event is not None:
        season_type = event.season_type if event.season_type is not None else season_type
        week = event.week if event.week is not None else week
    return PreviewView(
        away=away,
        home=home,
        start_utc=start,
        tag=game_tag(start, season_type),
        week=week_label(season_type, week, start, calendar),
        away_record=event.away.record if event is not None else "",
        home_record=event.home.record if event is not None else "",
    )


#: What ESPN calls a team that is not decided yet (a bowl before its teams are chosen).
PLACEHOLDERS = frozenset({"", "TBD", "TBA"})


def _decided(abbrev: str) -> bool:
    return abbrev.strip().upper() not in PLACEHOLDERS


def _rank_in(ctx: IdleContext, abbrev: str) -> int | None:
    """``abbrev``'s number in the chosen poll, from the cached polls (``None``: unranked, no
    poll, or a team the directory does not know)."""
    from ..config import COLLEGE_POLL_DEFAULT

    polls = ctx.idle.polls()
    if polls is None or not _known(abbrev):
        return None
    choice = getattr(ctx.config, "college_poll", COLLEGE_POLL_DEFAULT)
    return polls.rank_of(team(abbrev).espn_id, choice, ctx.utc)


def _bye_next_week(ctx: IdleContext, schedule: Any, favourite: str) -> int | None:
    """The week the team plays next if **this** week is its bye, else ``None``.

    ESPN's college schedule has no ``byeWeek``: a bye is a week with no game of the team between
    two that it has. It is this week's bye when the scoreboard says which week it is (a regular
    season one) and the schedule holds no game that week but one after it."""
    board = ctx.idle.scoreboard
    week = board.week if board is not None else None
    if schedule is None or week is None or (board.season_type or REGULAR) != REGULAR:
        return None
    weeks = {g.week for g in schedule.games if g.week is not None and g.season_type == REGULAR}
    later = sorted(w for w in weeks if w > week)
    if week in weeks or not later or not any(w < week for w in weeks):
        return None
    return later[0]


#: The most characters of the preview's top line that fit between the two crests (the tiny face).
TOP_LINE_CHARS = 20


def _bowl_label(headline: str) -> str:
    """The bowl's name for the top line (``football/bowls.py``: the sponsor dropped from a name it
    knows, a Playoff game as ``CFP QF FIESTA``, any other name in capitals with a trailing ``BOWL``
    cut when it is too long). ``POSTSEASON`` when the feed named no game."""
    return bowl_name(headline).short


def _bowl_detail(game: FbGame | None) -> str:
    """``ARLINGTON  ABC``: the city and the network, whichever the feed gave."""
    if game is None:
        return ""
    network = game.broadcasts[0] if game.broadcasts else ""
    return "  ".join(part.upper() for part in (game.venue_city, network) if part)


def build_college_preview(ctx: IdleContext) -> PreviewView | None:
    """The lead college team's next game (#554), or ``None`` (skip, never blank).

    Candidates: its not-yet-started game on the scoreboard, in the week's games (a bowl once its
    teams are chosen) and the next of its season schedule; the earliest wins. Unlike the NFL's, an
    opponent the FBS table does not know (an FCS team, a Division II one) is a real game, drawn by
    its abbreviation: only a **placeholder** (``TBD``) side is skipped, so a bowl whose teams are
    not chosen yet is never shown as if it were a matchup. A postseason game is labelled with its
    bowl; the week before a bye says so; both teams' poll numbers ride along (``rank_of``).
    """
    favourite = ctx.config.favourite_team
    if not favourite or not _known(favourite):
        return None
    now = ctx.utc
    week_board = ctx.idle.week(ctx.now)
    pools = [ctx.games, week_board.games if week_board is not None else ()]
    found: list[tuple[datetime, str, str, int | None, int | None, str]] = []
    for pool in pools:
        for g in pool:
            if (
                g.involves(favourite)
                and g.is_pregame
                and g.start_utc is not None
                and g.start_utc >= now
                and _decided(g.away.abbrev)
                and _decided(g.home.abbrev)
            ):
                found.append(
                    (g.start_utc, g.away.abbrev, g.home.abbrev, g.season_type, g.week, g.headline)
                )
    schedule = ctx.idle.schedule(team(favourite).espn_id, ctx.now)
    upcoming = schedule.next_game(now) if schedule is not None else None
    if (
        upcoming is not None
        and upcoming.start_utc is not None
        and _decided(upcoming.away)
        and _decided(upcoming.home)
    ):
        found.append(
            (
                upcoming.start_utc,
                upcoming.away,
                upcoming.home,
                upcoming.season_type,
                upcoming.week,
                "",
            )
        )
    if not found:
        return None
    start, away, home, season_type, week, headline = min(found, key=lambda f: f[0])
    event = _find_event(ctx, away, home, start)
    if event is not None:
        season_type = event.season_type if event.season_type is not None else season_type
        week = event.week if event.week is not None else week
        headline = headline or event.headline
    tag = game_tag(start, season_type)
    detail, day, time_known, major, title = "", "", True, False, False
    if season_type == POSTSEASON:
        name = bowl_name(headline)
        label, major, title = name.short, name.major, name.short == TITLE_NAME
        detail = _bowl_detail(event)
        if event is not None and not event.time_valid:
            time_known = False
            when = game_day(event, ZoneInfo("UTC"))
            day = f"{when[0]}/{when[1]}" if when else ""
    else:
        label = f"WEEK {week}" if week is not None else ""
        resumes = _bye_next_week(ctx, schedule, favourite)
        if resumes is not None and week == resumes:
            tag, label = "BYE WEEK", f"NEXT WK {week}"
    return PreviewView(
        away=away,
        home=home,
        start_utc=start,
        tag=tag,
        week=label,
        away_record=event.away.record if event is not None else "",
        home_record=event.home.record if event is not None else "",
        away_rank=_rank_in(ctx, away),
        home_rank=_rank_in(ctx, home),
        detail=detail,
        time_known=time_known,
        day=day,
        major=major,
        title=title,
        rivalry=(
            game_rivalry(team(away).espn_id, team(home).espn_id, season_type)
            if active_directory().league == "college-football"  # the NFL shares ESPN ids
            and _known(away)
            and _known(home)  # an FCS opponent is in no directory
            and tag != "BYE WEEK"  # that line already says what the week is
            else ""
        ),
    )


@dataclass(frozen=True, slots=True)
class ByeView:
    """The favourite's bye week and, when the schedule knows it, the game after."""

    team: str
    #: ``None`` when the board has no schedule (or no next game) yet.
    next_game: PreviewView | None = None


def build_bye(ctx: IdleContext) -> ByeView | None:
    """The bye screen: only when the scoreboard lists the favourite among the week's teams on a
    bye. Nothing for a team that plays, with no favourite, or before the scoreboard has answered."""
    favourite = ctx.config.favourite_team
    board = ctx.idle.scoreboard
    if not favourite or not _known(favourite) or board is None or not board.on_bye(favourite):
        return None
    return ByeView(favourite.strip().upper(), build_preview(ctx))


#: Suffixes that are not a surname: ``Odell Beckham Jr.`` is BECKHAM.
_SUFFIXES = {"JR", "JR.", "SR", "SR.", "II", "III", "IV", "V"}
#: The recap's order: the game's top passer, rusher, then receiver.
RECAP_CATEGORIES = ("passingYards", "rushingYards", "receivingYards")


def surname(name: str) -> str:
    """``J.J. McCarthy`` -> ``MCCARTHY``; a trailing ``Jr.`` or ``III`` is skipped."""
    parts = [p for p in name.split() if p.upper() not in _SUFFIXES]
    return (parts[-1] if parts else name).upper()


@dataclass(frozen=True, slots=True)
class RecapLine:
    """One of the game's leaders: ``MCCARTHY 293 YD`` in his team's colour."""

    team: str
    surname: str
    yards: int
    category: str


@dataclass(frozen=True, slots=True)
class FinalView:
    """The favourite's final and what to say under the score."""

    game: FbGame
    #: ``FINAL`` or ``FINAL/OT``.
    status: str
    #: The leaders (passing, rushing, receiving), best first; empty when the feed gave none.
    recap: tuple[RecapLine, ...]
    #: The fallback line when there is no recap: ``NYG WIN BY 3`` or ``TIE GAME``.
    margin: str


def margin_line(game: FbGame) -> str:
    gap = game.home.score - game.away.score
    if gap == 0:
        return "TIE GAME"
    winner = game.home if gap > 0 else game.away
    return f"{winner.abbrev} WIN BY {abs(gap)}"


def recap_lines(game: FbGame) -> tuple[RecapLine, ...]:
    """The game's leaders with a yard count, in the recap's order, one per category. A leader
    without a readable yard count, or with a team that is not on this game, is dropped."""
    out: list[RecapLine] = []
    for category in RECAP_CATEGORIES:
        leader = next((lead for lead in game.leaders if lead.category == category), None)
        if leader is None or leader.team_id is None:
            continue
        match = re.search(r"(\d+)\s*YDS?", leader.display.upper())
        try:
            abbrev = team_by_id(leader.team_id).abbrev
        except KeyError:
            continue
        if match is None or abbrev not in (game.home.abbrev, game.away.abbrev):
            continue
        out.append(RecapLine(abbrev, surname(leader.name), int(match.group(1)), category))
    return tuple(out)


def build_final(ctx: IdleContext) -> FinalView | None:
    """The favourite's game if it is over; ``None`` otherwise. (How long it stays up is
    ``FootballMode``'s hold, not this builder's.)"""
    favourite = ctx.config.favourite_team
    game = next((g for g in ctx.games if favourite and g.involves(favourite) and g.is_final), None)
    if game is None:
        return None
    overtime = game.period > 4 or "OT" in (game.short_detail or "").upper()
    return FinalView(
        game=game,
        status="FINAL/OT" if overtime else "FINAL",
        recap=recap_lines(game),
        margin=margin_line(game),
    )


#: Seeds 1 to this are in the playoffs; the cut line is drawn under it.
PLAYOFF_SEEDS = 7


@dataclass(frozen=True, slots=True)
class StandingsView:
    """The favourite's division and conference. Two pages when the conference has seeds: the
    division, then the conference (``pages`` is read by the scene's page timing)."""

    team: str
    #: ``NFC EAST``.
    division_name: str
    #: The division's teams in standings order.
    division: tuple[StandingsRow, ...]
    #: ``NFC``.
    conference: str
    #: Seeds 1 to 7, in order; empty before the feed has seeded the conference.
    seeds: tuple[StandingsRow, ...]
    #: The first team out of the playoffs (seed 8, or the best unseeded team), if any.
    first_out: StandingsRow | None
    #: ``WK 10``; empty when the scoreboard has not given the week.
    week: str

    @property
    def pages(self) -> int:
        return 2 if self.seeds else 1


def build_standings(ctx: IdleContext) -> StandingsView | None:
    """The standings pages for the favourite, or None (no favourite, no table yet, or a favourite
    the table does not list)."""
    favourite = ctx.config.favourite_team.strip().upper()
    table = ctx.idle.standings(ctx.now)
    if not favourite or table is None:
        return None
    division = table.division_of(favourite)
    conference = table.conference_of(favourite)
    if division is None or conference is None:
        return None
    seeded = conference.seeds()
    out = seeded[PLAYOFF_SEEDS] if len(seeded) > PLAYOFF_SEEDS else None
    if out is None:
        rest = conference.unseeded()
        out = rest[0] if rest else None
    board = ctx.idle.scoreboard
    week = f"WK {board.week}" if board is not None and board.week is not None else ""
    return StandingsView(
        team=favourite,
        division_name=division.name.upper(),
        division=division.rows,
        conference=conference.abbreviation.upper(),
        seeds=seeded[:PLAYOFF_SEEDS],
        first_out=out,
        week=week,
    )


#: The week grid holds eight games a page, two pages at most.
WEEK_PAGE_SIZE = 8
WEEK_MAX_GAMES = 16


@dataclass(frozen=True, slots=True)
class WeekView:
    """The week's games in the order the grid shows them."""

    games: tuple[FbGame, ...]

    @property
    def pages(self) -> int:
        return max(-(-len(self.games) // WEEK_PAGE_SIZE), 1)

    def page(self, number: int) -> tuple[FbGame, ...]:
        start = number * WEEK_PAGE_SIZE
        return self.games[start : start + WEEK_PAGE_SIZE]


def week_order(games: Sequence[FbGame]) -> tuple[FbGame, ...]:
    """Live games first (the ones to watch), then those still to come by kickoff, then the finals
    by kickoff. A game with no kickoff time goes last of its group."""
    far = datetime.max.replace(tzinfo=UTC)

    def key(game: FbGame) -> tuple[int, datetime]:
        group = 0 if game.is_live else 1 if game.is_pregame else 2
        return group, game.start_utc or far

    return tuple(sorted(games, key=key)[:WEEK_MAX_GAMES])


def build_week(ctx: IdleContext) -> WeekView | None:
    """The week's slate: the whole-week fetch when the board has one, else today's scoreboard.
    ``None`` with no games (a bye for everyone, the off-season)."""
    week = ctx.idle.week(ctx.now)
    games = week.games if week is not None and week.games else tuple(ctx.games)
    return WeekView(week_order(games)) if games else None


SCHEDULE_ROWS = 3


@dataclass(frozen=True, slots=True)
class ScheduleRow:
    week: int
    start_utc: datetime
    opponent: str
    #: True when the favourite is the home team (``VS``), else ``AT``.
    home: bool


@dataclass(frozen=True, slots=True)
class ScheduleView:
    """The favourite's next games, soonest first."""

    team: str
    rows: tuple[ScheduleRow, ...]


def build_schedule(ctx: IdleContext) -> ScheduleView | None:
    """The next three games from the favourite's schedule. A game with no week number (the feed's
    bye) or no kickoff time, or against a team not yet known, is passed over; fewer than three left
    shows what is left; nothing left (or no schedule yet) is ``None`` so the screen is skipped."""
    favourite = ctx.config.favourite_team.strip().upper()
    if not favourite or not _known(favourite):
        return None
    schedule = ctx.idle.schedule(team(favourite).espn_id, ctx.now)
    if schedule is None:
        return None
    rows = []
    for g in schedule.upcoming(ctx.utc):
        opponent = g.opponent(favourite)
        if g.week is None or g.start_utc is None or not _known(opponent):
            continue
        rows.append(ScheduleRow(g.week, g.start_utc, opponent, g.is_home(favourite)))
        if len(rows) == SCHEDULE_ROWS:
            break
    return ScheduleView(favourite, tuple(rows)) if rows else None
