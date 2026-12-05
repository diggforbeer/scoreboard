"""What a postseason game is called, in the board's few characters (the bowl schedule, the preview).

ESPN names a bowl in ``notes[].headline`` with its sponsor in front and sometimes a stage after
(``Valero Alamo Bowl``, ``College Football Playoff Quarterfinal at the Vrbo Fiesta Bowl``), and the
sponsors change from year to year. Everything here is pure and works from the headline alone, so
the table below is keyed on the part of a name that never changes (``alamo``), not the sponsor.
A name it does not know falls back to the headline in capitals, which is how the preview has
always shown it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any

#: The longest name the preview's top line and a schedule row hold (the tiny face).
MAX_CHARS = 20

#: A bowl's distinctive words (lower case) -> what the panel says. First match wins, so a name that
#: contains another (``CURE Auto Insurance Boca Raton Bowl`` holds ``cure``) goes first.
_SHORT: tuple[tuple[str, str], ...] = (
    ("boca raton", "BOCA RATON"),
    ("frisco football classic", "FRISCO CLASSIC"),
    ("frisco", "FRISCO"),
    ("salute to veterans", "SALUTE TO VETS"),
    ("san juan", "SAN JUAN"),
    ("gasparilla", "GASPARILLA"),
    ("myrtle beach", "MYRTLE BEACH"),
    ("idaho potato", "IDAHO POTATO"),
    ("puerto rico", "PUERTO RICO"),
    ("cure", "CURE"),
    ("independence", "INDEPENDENCE"),
    ("new orleans", "NEW ORLEANS"),
    ("armed forces", "ARMED FORCES"),
    ("poinsettia", "POINSETTIA"),
    ("new mexico", "NEW MEXICO"),
    ("hawai", "HAWAII"),
    ("pinstripe", "PINSTRIPE"),
    ("fenway", "FENWAY"),
    ("mayo", "DUKE'S MAYO"),
    ("68 ventures", "68 VENTURES"),
    ("cactus", "CACTUS"),
    ("military", "MILITARY"),
    ("holiday", "HOLIDAY"),
    ("birmingham", "BIRMINGHAM"),
    ("pop-tarts", "POP-TARTS"),
    ("alamo", "ALAMO"),
    ("gator", "GATOR"),
    ("music city", "MUSIC CITY"),
    ("reliaquest", "RELIAQUEST"),
    ("sun bowl", "SUN"),
    ("las vegas", "LAS VEGAS"),
    ("texas bowl", "TEXAS"),
    ("citrus", "CITRUS"),
    ("first responder", "FIRST RESPONDER"),
    ("arizona", "ARIZONA"),
    ("liberty", "LIBERTY"),
    ("army-navy", "ARMY-NAVY"),
)

#: Headline given to the Army-Navy game, which ESPN files as a regular-season game (type 2, week
#: 16, no notes) a week before the bowls, so the bowl schedule would never list it.
ARMY_NAVY_HEADLINE = "Army-Navy Game"

#: ``BowlName.short`` of the national championship game.
TITLE_NAME = "CFP CHAMPIONSHIP"

#: The six bowls that host the Playoff's quarterfinals and semifinals (the "New Year's Six").
MAJORS = ("fiesta", "peach", "cotton", "rose", "orange", "sugar")

#: The Playoff's rounds: a word in the headline -> the abbreviation.
_ROUNDS: tuple[tuple[str, str], ...] = (
    ("national championship", "CHAMPIONSHIP"),
    ("semifinal", "SF"),
    ("quarterfinal", "QF"),
    ("first round", "FIRST ROUND"),
)


@dataclass(frozen=True, slots=True)
class BowlName:
    """A postseason game's panel name and how special it is."""

    #: ``ALAMO``, ``CFP QF FIESTA``; ``POSTSEASON`` when the feed gave no name.
    short: str
    #: A College Football Playoff game (any round).
    cfp: bool
    #: A Playoff game or one of the six major bowls: drawn in amber on the schedule.
    major: bool


def _host(text: str) -> str | None:
    """The major bowl named in ``text``, as its panel word (``FIESTA``), else ``None``."""
    for word in MAJORS:
        if re.search(rf"\b{word}\b", text):
            return word.upper()
    return None


def _fallback(headline: str) -> str:
    """The headline in capitals; one too long for the line loses its last word ``BOWL`` first
    (``CRICKET CELEBRATION``), and the display ellipsises what still does not fit."""
    name = headline.strip().upper()
    if len(name) > MAX_CHARS and name.endswith(" BOWL"):
        name = name[: -len(" BOWL")]
    return name


def bowl_name(headline: str) -> BowlName:
    """The panel name of a postseason game from its ESPN headline."""
    text = headline.strip().lower()
    if not text:
        return BowlName("POSTSEASON", False, False)
    round_ = next((short for needle, short in _ROUNDS if needle in text), None)
    # The 2014-23 semifinals were not called a Playoff game in their headline (``Allstate Sugar
    # Bowl - Semifinal``), so a round name alone counts as long as it is not a first-round game.
    cfp = "college football playoff" in text or round_ in ("SF", "CHAMPIONSHIP")
    if cfp:
        host = _host(text)
        parts = ["CFP", round_ or "", host if round_ in ("QF", "SF") else None]
        return BowlName(" ".join(p for p in parts if p), True, True)
    for needle, short in _SHORT:
        if needle in text:
            return BowlName(short, False, False)
    host = _host(text)
    return BowlName(_fallback(headline) or "POSTSEASON", False, host is not None)


def is_army_navy(away: str, home: str) -> bool:
    """Whether two teams (ESPN abbreviations) are Army and Navy."""
    return {away.strip().upper(), home.strip().upper()} == {"ARMY", "NAVY"}


def is_title_game(headline: str) -> bool:
    """The Playoff's national championship game."""
    return bowl_name(headline).short == TITLE_NAME


def winner_of(game: Any) -> Any | None:
    """The side that won a finished game (the feed's own ``winner`` flag, else the higher score),
    ``None`` while it is live or if it is tied."""
    if not getattr(game, "is_final", False):
        return None
    sides = (game.away, game.home)
    flagged = [s for s in sides if s.winner is True]
    if len(flagged) == 1:
        return flagged[0]
    if game.away.score == game.home.score:
        return None
    return max(sides, key=lambda s: s.score)


_MONTH_DAY = re.compile(r"^\s*(\d{1,2})/(\d{1,2})\b")


def game_day(game: object, tz: tzinfo) -> tuple[int, int] | None:
    """``(month, day)`` a game is played, in the board's zone.

    A game whose time is a placeholder (``time_valid`` false) is dated by its own detail
    (``1/1 - TBD``): its ``05:00Z`` start is the evening before for a US board. ``None`` when the
    game has neither."""
    start: datetime | None = getattr(game, "start_utc", None)
    if not getattr(game, "time_valid", True):
        found = _MONTH_DAY.match(str(getattr(game, "detail", "") or ""))
        if found:
            return int(found.group(1)), int(found.group(2))
    if start is None:
        return None
    local = start.astimezone(tz)
    return local.month, local.day
