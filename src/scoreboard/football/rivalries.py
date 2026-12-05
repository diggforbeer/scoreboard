"""Which college games are rivalries, and what the panel calls them.

ESPN marks nothing (``notes`` is empty for Clemson-South Carolina and for Army-Navy), so the board
keeps a table of FBS pairs built from Wikipedia's list of rivalry games
(``scripts/build-rivalries.py`` -> ``rivalry_data.py``), keyed by ESPN team id: abbreviations are
not unique across divisions and the NFL shares ids with the FBS, so this is for college games only.
Pure; the game itself is never changed by it.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .rivalry_data import RIVALRIES

#: The league's own zone, as the night slots use: a Saturday night game is still Saturday.
LEAGUE_ZONE = ZoneInfo("America/New_York")

#: ``FbGame.season_type`` of the regular season: a bowl rematch of two rivals is not "the rivalry".
REGULAR_SEASON = 2


def rivalry_name(away_id: int | None, home_id: int | None) -> str:
    """The panel name of the rivalry between two FBS teams (``PALMETTO BOWL``, ``RIVALRY`` when
    the pair has no name of its own), or ``""`` when they are not rivals."""
    if away_id is None or home_id is None:
        return ""
    return RIVALRIES.get((min(away_id, home_id), max(away_id, home_id)), "")


def game_rivalry(away_id: int | None, home_id: int | None, season_type: int | None) -> str:
    """:func:`rivalry_name`, for a regular-season game only."""
    return rivalry_name(away_id, home_id) if season_type == REGULAR_SEASON else ""


def thanksgiving(year: int) -> date:
    """The 4th Thursday of November."""
    first = date(year, 11, 1)
    return first + timedelta(days=(3 - first.weekday()) % 7 + 21)


#: Days after US Thanksgiving the recap is up: rivalry Saturday (+2) and its results through the
#: Wednesday, then Army-Navy's weekend, which is +16 days in every year of the last several
#: (2023-2025; the Saturday after the conference title games).
RIVALRY_WINDOWS = ((0, 6), (15, 17))


def in_rivalry_window(moment: datetime) -> bool:
    """Whether ``moment`` falls in rivalry week or Army-Navy's weekend (league time)."""
    day = moment.astimezone(LEAGUE_ZONE).date()
    offset = (day - thanksgiving(day.year)).days
    return any(lo <= offset <= hi for lo, hi in RIVALRY_WINDOWS)


__all__ = ["game_rivalry", "in_rivalry_window", "rivalry_name", "thanksgiving"]
