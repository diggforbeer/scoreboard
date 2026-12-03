"""The college bowl-season slots (#640): CFP, NY6 and BOWLS rank in the college list as TNF/SNF/MNF
follow a night, and several live games of one slot take turns. Hermetic."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta

from scoreboard.config import Settings, TeamEntry, team_exists
from scoreboard.football.teams import COLLEGE_SLOTS, is_slot_entry
from scoreboard.priority import SLOT_TURN_SECONDS, Kind, Priority, Windows
from test_football_college_bowls import FBS, at, post  # noqa: F401
from test_priority import WINDOWS as BASE_WINDOWS

NOW = datetime(2026, 12, 30, 20, 0, tzinfo=UTC)
WINDOWS = {**BASE_WINDOWS, "college": Windows(timedelta(hours=1), timedelta(minutes=30))}

ALAMO = "Valero Alamo Bowl"
FIESTA = "College Football Playoff Quarterfinal at the Vrbo Fiesta Bowl"
PEACH = "Chick-fil-A Peach Bowl"


def game(headline, away="UGA", home="TEX", state="in", gid=1, season=3):
    built = post(away, home, headline, at(30), state="post" if state == "post" else "pre", gid=gid)
    return dataclasses.replace(
        built, state=state, season_type=season, headline=headline if season == 3 else ""
    )


def board(*rows):
    return Priority([TeamEntry(s, t) for s, t in rows])


def test_slots_are_recognised_and_accepted_in_the_list():
    assert set(COLLEGE_SLOTS) == {"CFP", "NY6", "BOWLS"}
    assert is_slot_entry("college", "CFP") and not is_slot_entry("college", "UGA")
    assert not is_slot_entry("football", "CFP") and is_slot_entry("football", "SNF")
    assert team_exists("college", "BOWLS") and team_exists("college", "NY6")
    settings = Settings.from_dict({"teams": [{"sport": "college", "team": "CFP"}]})
    assert settings.teams == [TeamEntry("college", "CFP")]
    assert settings.teams_for("college") == [], "a slot is not a team"


def test_each_slot_matches_its_own_games():
    playoff, major, minor = game(FIESTA), game(PEACH, gid=2), game(ALAMO, gid=3)
    regular = game(ALAMO, gid=4, season=2)
    assert [g.in_slot("CFP") for g in (playoff, major, minor, regular)] == [
        True,
        False,
        False,
        False,
    ]
    assert [g.in_slot("NY6") for g in (playoff, major, minor, regular)] == [
        True,
        True,
        False,
        False,
    ]
    assert [g.in_slot("BOWLS") for g in (playoff, major, minor, regular)] == [
        True,
        True,
        True,
        False,
    ]
    assert [g.bowl_tier for g in (playoff, major, minor)] == [0, 1, 2]


def test_a_slot_shows_its_game_and_a_ranked_team_in_it_is_the_side_to_favour():
    alamo = game(ALAMO)
    moment = board(("college", "BOWLS")).owner({"college": [alamo]}, NOW, WINDOWS)
    assert moment.kind is Kind.LIVE and moment.sport == "college" and moment.team == "TEX"
    both = board(("college", "BOWLS"), ("college", "UGA"))
    assert both.owner({"college": [alamo]}, NOW, WINDOWS).team == "UGA"
    assert board(("college", "CFP")).owner({"college": [alamo]}, NOW, WINDOWS) is None


def test_a_team_ranked_above_a_slot_wins_and_one_below_does_not():
    bowl = game(ALAMO, "UGA", "TEX", gid=1)
    mine = game("Other Bowl", "ND", "OSU", gid=2)
    above = board(("college", "ND"), ("college", "BOWLS"))
    assert above.owner({"college": [bowl, mine]}, NOW, WINDOWS).game is mine
    below = board(("college", "BOWLS"), ("college", "ND"))
    assert below.owner({"college": [bowl, mine]}, NOW, WINDOWS).game.involves("ND")


def test_several_live_games_take_turns_and_the_biggest_tier_only():
    a = game(ALAMO, "UGA", "TEX", gid=1)
    b = game("Cure Bowl", "ND", "OSU", gid=2)
    c = game("Holiday Bowl", "MIA", "IU", gid=3)
    priority = board(("college", "BOWLS"))
    seen = []
    for step in range(6):
        t = NOW + timedelta(seconds=step * SLOT_TURN_SECONDS)
        seen.append(priority.owner({"college": [a, b, c]}, t, WINDOWS).game.id)
    assert sorted(set(seen)) == [1, 2, 3] and seen[0] != seen[1], "all three, one at a time"
    # inside one turn the game does not change
    t = NOW + timedelta(seconds=1)
    assert (
        priority.owner({"college": [a, b, c]}, t, WINDOWS).game.id
        == priority.owner({"college": [a, b, c]}, t + timedelta(seconds=2), WINDOWS).game.id
    )
    # a Playoff game beats the minor bowls for the whole time it is live
    playoff = game(FIESTA, "UGA", "TEX", gid=9)
    for step in range(5):
        t = NOW + timedelta(seconds=step * SLOT_TURN_SECONDS)
        assert priority.owner({"college": [a, b, playoff]}, t, WINDOWS).game is playoff


def test_a_game_with_a_ranked_list_team_comes_before_the_bigger_bowls():
    minor = game("Cure Bowl", "ND", "OSU", gid=1)
    major = game(PEACH, "UGA", "TEX", gid=2)
    priority = board(("college", "BOWLS"), ("college", "ND"))
    for step in range(4):
        t = NOW + timedelta(seconds=step * SLOT_TURN_SECONDS)
        assert priority.owner({"college": [major, minor]}, t, WINDOWS).game is minor


def test_upcoming_slot_games_count_down_soonest_first_and_a_team_is_unaffected():
    later = dataclasses.replace(
        game(ALAMO, gid=1, state="pre"), start_utc=NOW + timedelta(minutes=50)
    )
    sooner = dataclasses.replace(
        game("Cure Bowl", "ND", "OSU", gid=2, state="pre"), start_utc=NOW + timedelta(minutes=20)
    )
    moment = board(("college", "BOWLS")).owner({"college": [later, sooner]}, NOW, WINDOWS)
    assert moment.kind is Kind.COUNTDOWN and moment.game is sooner
