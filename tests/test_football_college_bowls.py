"""The bowl schedule (``cfb_bowls``), the bowl names and the bowl preview.

Hermetic: games are the postseason fixture's real event with its teams, headline, venue, network and
time swapped in (the feed names a bowl in ``notes[].headline`` and carries its city and network).
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from scoreboard.config import COLLEGE_SCREENS, DEFAULT_COLLEGE_ROTATION, VALID_ROTATION_SCREENS
from scoreboard.display import college_idle as ci
from scoreboard.display.ascii import AsciiCanvas
from scoreboard.display.football_scenes import LIVE, WHITE
from scoreboard.football.bowls import MAX_CHARS, bowl_name, game_day
from scoreboard.football.college_views import BOWL_FILL_ROWS, BowlsView, build_bowls
from scoreboard.football.idle import Cached, IdleSnapshot, Scoreboard
from scoreboard.football.idle_screens import IDLE_SCREENS, IdleContext
from scoreboard.football.idle_views import build_college_preview
from scoreboard.football.teams import use_directory
from teamcfg import fcfg
from test_football_college import _fbs_directory
from test_football_college_ap import college_mode
from test_football_college_preview import bowl as raw_bowl
from test_football_scenes import H, check_snapshot, renderer

FBS = _fbs_directory()
UGA, TEX, ND, OSU, MIA = 61, 251, 87, 194, 2390
DEC = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
RIVALRY_SAT = datetime(2026, 11, 28, 22, 0, tzinfo=UTC)  # Thanksgiving was the 26th
CENTRAL = ZoneInfo("America/Chicago")
AMBER = ci.AMBER


def post(away, home, headline, start, *, state="pre", a=0, h=0, city="", net="", valid=True, gid=1):
    """A postseason game: the fixture's bowl with these teams, name, time, city and network."""
    ids = {"UGA": UGA, "TEX": TEX, "ND": ND, "OSU": OSU, "MIA": MIA}
    with use_directory(FBS):
        built = raw_bowl(
            away=(away, ids.get(away, -2)) if away != "TBD" else ("TBD", -2),
            home=(home, ids.get(home, -2)) if home != "TBD" else ("TBD", -2),
            headline=headline,
        )
    detail = "Final" if state == "post" else f"{start:%-m/%-d} - TBD"
    return dataclasses.replace(
        built,
        id=gid,
        state=state,
        start_utc=start,
        away=dataclasses.replace(built.away, score=a),
        home=dataclasses.replace(built.home, score=h),
        venue_city=city,
        broadcasts=(net,) if net else (),
        time_valid=valid,
        detail=detail,
        short_detail=detail,
    )


def at(day, hour=17):
    return datetime(2026, 12, day, hour, 0, tzinfo=UTC)


def ctx(games=(), *, week=(), bowls=(), favourite="UGA", followed=(), now=DEC):
    snap = IdleSnapshot(
        week_cached=Cached(Scoreboard(games=tuple(week), season_type=3), 0.0) if week else None,
        bowls_cached=Cached(Scoreboard(games=tuple(bowls), season_type=3), 0.0) if bowls else None,
    )
    cfg = fcfg(favourite_team=favourite, also_follow=followed)
    return IdleContext(0.0, now, list(games), snap, cfg)


# -- the names ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("headline", "short", "major"),
    [
        ("Valero Alamo Bowl", "ALAMO", False),
        ("CURE Auto Insurance Boca Raton Bowl", "BOCA RATON", False),
        ("StaffDNA Cure Bowl", "CURE", False),
        ("Frisco Football Classic", "FRISCO CLASSIC", False),
        ("Frisco Bowl", "FRISCO", False),
        ("Pop-Tarts Bowl", "POP-TARTS", False),
        ("Duke's Mayo Bowl", "DUKE'S MAYO", False),
        ("Sheraton Hawai\u02bbi Bowl", "HAWAII", False),
        ("Kinder's Texas Bowl", "TEXAS", False),
        ("Tony the Tiger Sun Bowl", "SUN", False),
        ("Cricket Celebration Bowl", "CRICKET CELEBRATION", False),
        ("Rose Bowl", "ROSE BOWL", True),
        ("College Football Playoff First Round Game", "CFP FIRST ROUND", True),
        ("College Football Playoff Quarterfinal at the Vrbo Fiesta Bowl", "CFP QF FIESTA", True),
        (
            "College Football Playoff Quarterfinal at the Rose Bowl Presented by Prudential",
            "CFP QF ROSE",
            True,
        ),
        (
            "College Football Playoff Semifinal at the Capital One Orange Bowl",
            "CFP SF ORANGE",
            True,
        ),
        (
            "College Football Playoff National Championship Presented by AT&T",
            "CFP CHAMPIONSHIP",
            True,
        ),
        ("Allstate Sugar Bowl - Semifinal", "CFP SF SUGAR", True),
        ("", "POSTSEASON", False),
    ],
)
def test_a_bowl_is_named_in_the_boards_few_characters(headline, short, major):
    name = bowl_name(headline)
    assert (name.short, name.major) == (short, major)
    assert name.cfp == short.startswith("CFP")
    assert len(name.short) <= MAX_CHARS


def test_an_unknown_bowl_keeps_its_name_and_a_long_one_loses_its_last_word():
    assert bowl_name("Brand New Bowl").short == "BRAND NEW BOWL"
    assert bowl_name("Some Very Long Sponsored Name Bowl").short == "SOME VERY LONG SPONSORED NAME"


def test_a_sponsor_change_does_not_change_the_name():
    assert bowl_name("Brand X Alamo Bowl").short == bowl_name("Valero Alamo Bowl").short


def test_a_game_with_a_placeholder_time_is_dated_by_its_detail_not_its_start():
    placeholder = post(
        "TBD", "TBD", "Rose Bowl", datetime(2027, 1, 1, 5, 0, tzinfo=UTC), valid=False
    )
    placeholder = dataclasses.replace(placeholder, detail="1/1 - TBD")
    assert game_day(placeholder, CENTRAL) == (1, 1), "05:00Z is Dec 31 in Chicago"
    real = dataclasses.replace(placeholder, time_valid=True)
    assert game_day(real, CENTRAL) == (12, 31)
    assert game_day(dataclasses.replace(real, start_utc=None), CENTRAL) is None


def test_the_game_carries_its_city_and_whether_its_time_is_real():
    from scoreboard.football.models import FbGame

    raw = {
        "id": "9",
        "date": "2027-01-01T05:00Z",
        "season": {"year": 2026, "type": 3},
        "week": {"number": 1},
        "competitions": [
            {
                "timeValid": False,
                "startDate": "2027-01-01T05:00Z",
                "venue": {"fullName": "AT&T Stadium", "address": {"city": "Arlington"}},
                "broadcasts": [{"names": ["ABC"]}],
                "notes": [{"headline": "Goodyear Cotton Bowl Classic"}],
                "status": {"type": {"state": "pre", "name": "STATUS_SCHEDULED"}},
                "competitors": [
                    {"homeAway": "away", "id": "-2", "team": {"id": "-2", "abbreviation": "TBD"}},
                    {"homeAway": "home", "id": "-2", "team": {"id": "-2", "abbreviation": "TBD"}},
                ],
            }
        ],
    }
    game = FbGame.from_api(raw)
    assert (game.venue_city, game.broadcasts, game.time_valid) == ("Arlington", ("ABC",), False)
    del raw["competitions"][0]["timeValid"], raw["competitions"][0]["venue"]
    bare = FbGame.from_api(raw)
    assert (bare.venue_city, bare.time_valid) == ("", True), "absent means real and unknown"


# -- the view -------------------------------------------------------------------------------------


def slate():
    return [
        post("TBD", "TBD", "Cure Bowl", at(15), gid=1),
        post("UGA", "TEX", "Valero Alamo Bowl", at(30), gid=2),
        post("TBD", "TBD", "Pinstripe Bowl", at(26), gid=3),
        post("OSU", "MIA", "Peach Bowl", at(18), state="post", a=31, h=24, gid=4),
        post("ND", "TBD", "Pop-Tarts Bowl", at(29), gid=5),
    ]


def test_the_lists_own_bowls_come_first_then_the_next_ones_by_date():
    view = build_bowls(ctx(week=slate(), followed=("OSU",)))
    assert [(r.game.id, r.mine) for r in view.rows] == [
        (2, True),
        (4, True),  # the list's own, live first then by sort key (a final goes last)
        (1, False),
        (3, False),
        (5, False),
    ]


def test_a_played_bowl_of_nobody_s_is_left_out_and_a_live_one_of_mine_leads():
    games = slate()
    games[3] = dataclasses.replace(games[3], state="post")
    live = dataclasses.replace(games[1], state="in")
    view = build_bowls(ctx(week=[games[0], live, games[2], games[3]], favourite="UGA"))
    assert next(r.game.id for r in view.rows) == 2 and 4 not in [r.game.id for r in view.rows]


def test_the_fill_is_capped_but_the_lists_own_games_are_all_in():
    many = [post("TBD", "TBD", f"Bowl {n}", at(10 + n % 20), gid=100 + n) for n in range(30)]
    view = build_bowls(ctx(week=[*many, slate()[1]]))
    assert len(view.rows) == 1 + BOWL_FILL_ROWS
    mine = [post("UGA", "TEX", "Alamo Bowl", at(30), gid=900)]
    assert len(build_bowls(ctx(week=many, bowls=mine)).rows) == 1 + BOWL_FILL_ROWS


def test_todays_slate_beats_the_week_which_beats_the_whole_postseason():
    stale = post("UGA", "TEX", "Alamo Bowl", at(30), gid=2)
    live = dataclasses.replace(stale, state="in", away=dataclasses.replace(stale.away, score=7))
    view = build_bowls(ctx(games=[live], week=[stale], bowls=[stale, slate()[0]]))
    assert [(r.game.id, r.game.state) for r in view.rows] == [(2, "in"), (1, "pre")]


def test_the_whole_postseason_slate_alone_is_enough():
    assert build_bowls(ctx(bowls=slate())) is not None


def test_no_postseason_games_means_the_screen_is_skipped_not_blank():
    assert build_bowls(ctx()) is None
    regular = dataclasses.replace(slate()[0], season_type=2)
    assert build_bowls(ctx(week=[regular])) is None
    played = [dataclasses.replace(g, state="post") for g in slate() if g.id != 4]
    assert build_bowls(ctx(week=played, favourite="NOBODY")) is None


def test_the_screen_is_registered_college_s_and_in_the_default_rotation():
    assert "cfb_bowls" in IDLE_SCREENS and "cfb_bowls" in COLLEGE_SCREENS
    assert "cfb_bowls" in VALID_ROTATION_SCREENS
    assert "cfb_bowls" in [name for name, _ in DEFAULT_COLLEGE_ROTATION]
    assert isinstance(IDLE_SCREENS["cfb_bowls"](ctx(week=slate())), BowlsView)
    assert not IDLE_SCREENS["cfb_bowls"](ctx())


# -- the drawing ----------------------------------------------------------------------------------


def draw(view, scroll=0):
    c = AsciiCanvas(128, H)
    with use_directory(FBS):
        ci.draw_cfb_bowls(renderer(), c, view, scroll)
    return c


def lit(c, x0, x1, y0, y1, color):
    return any(c.pixels.get((x, y)) == color for x in range(x0, x1) for y in range(y0, y1))


def view_for(**kw):
    with use_directory(FBS):
        return build_bowls(ctx(week=slate(), **kw))


def test_nothing_is_drawn_off_the_panel():
    assert not draw(view_for(followed=("OSU",))).out_of_bounds
    # a scrolled frame clips rows at the edges by design (they are drawn partly off the panel)
    for scroll in (7, 30):
        c = draw(view_for(followed=("OSU",)), scroll)
        assert all(x in range(128) for x, _ in c.out_of_bounds)


def test_the_lists_bowls_are_white_with_a_bar_and_the_rest_grey():
    c = draw(view_for())
    # row 0 is UGA's Alamo Bowl: white bar at the left edge, white name; row 1+ have no bar
    assert all(c.pixels.get((0, y)) == WHITE for y in range(1, 6))
    assert not any((0, y) in c.pixels for y in range(7, 30))
    assert lit(c, ci.BOWL_NAME_X, 70, 1, 6, WHITE)
    assert lit(c, ci.BOWL_NAME_X, 70, 7, 12, ci.GREY)


def test_a_playoff_or_major_bowl_is_named_in_amber():
    games = [
        post(
            "TBD",
            "TBD",
            "College Football Playoff Semifinal at the Capital One Orange Bowl",
            at(15),
        )
    ]
    with use_directory(FBS):
        view = build_bowls(ctx(week=games))
    assert lit(draw(view), ci.BOWL_NAME_X, 90, 1, 6, AMBER)
    plain = [post("TBD", "TBD", "Cure Bowl", at(15))]
    with use_directory(FBS):
        view = build_bowls(ctx(week=plain))
    assert not lit(draw(view), 0, 128, 0, 32, AMBER)


def test_a_game_to_come_says_the_date_and_v_a_live_one_says_live_a_final_its_score():
    with use_directory(FBS):
        upcoming = build_bowls(ctx(week=[post("UGA", "TEX", "Alamo Bowl", at(30))]))
        live = build_bowls(
            ctx(week=[post("UGA", "TEX", "Alamo Bowl", at(30), state="in", a=7, h=3)])
        )
        final = build_bowls(
            ctx(week=[post("UGA", "TEX", "Alamo Bowl", at(30), state="post", a=31, h=24)])
        )
    c = draw(upcoming)
    assert lit(c, 80, 128, 1, 6, ci.UNDECIDED), "the small v between the teams"
    assert lit(draw(live), 0, 30, 1, 6, LIVE)
    assert lit(draw(final), 100, 128, 1, 6, WHITE), "the scores, white"


def test_a_name_too_long_for_its_room_is_cut_not_overdrawn():
    games = [
        post("UGA", "TEX", "College Football Playoff Quarterfinal at the Vrbo Fiesta Bowl", at(30))
    ]
    with use_directory(FBS):
        view = build_bowls(ctx(week=games))
    c = draw(view)
    assert not c.out_of_bounds
    name_pixels = [x for (x, y) in c.pixels if 1 <= y < 6 and ci.BOWL_NAME_X <= x < 70]
    assert name_pixels and max(name_pixels) < 80


def test_snapshots(update_snapshots):
    check_snapshot("college_bowls", draw(view_for(followed=("OSU",))).render(), update_snapshots)
    check_snapshot("college_bowls_scrolled", draw(view_for(), 12).render(), update_snapshots)


# -- the preview ----------------------------------------------------------------------------------


def preview_of(game, **kw):
    snap = IdleSnapshot(week_cached=Cached(Scoreboard(games=(game,), season_type=3), 0.0))
    with use_directory(FBS):
        return build_college_preview(
            IdleContext(0.0, DEC, [], snap, fcfg(favourite_team="UGA", **kw))
        )


def test_a_bowl_preview_has_the_name_the_city_and_the_network():
    view = preview_of(
        post("UGA", "TEX", "Valero Alamo Bowl", at(30), city="San Antonio", net="ESPN")
    )
    assert (view.week, view.detail, view.time_known, view.major) == (
        "ALAMO",
        "SAN ANTONIO  ESPN",
        True,
        False,
    )
    only_city = preview_of(post("UGA", "TEX", "Alamo Bowl", at(30), city="San Antonio"))
    assert only_city.detail == "SAN ANTONIO"
    assert preview_of(post("UGA", "TEX", "Alamo Bowl", at(30))).detail == ""


def test_a_playoff_game_is_major_and_a_placeholder_time_shows_the_day_not_a_clock_time():
    game = post(
        "UGA",
        "TEX",
        "College Football Playoff Quarterfinal at the Goodyear Cotton Bowl Classic",
        datetime(2027, 1, 1, 5, 0, tzinfo=UTC),
        valid=False,
        city="Arlington",
    )
    view = preview_of(game)
    assert view.week == "CFP QF COTTON" and view.major
    assert (view.time_known, view.day) == (False, "1/1")


def test_the_regular_season_preview_is_unchanged():
    regular = dataclasses.replace(post("UGA", "TEX", "", at(20)), season_type=2, week=14)
    view = preview_of(regular)
    assert (view.detail, view.time_known, view.day, view.major) == ("", True, "", False)


def draw_preview(view, now):
    c = AsciiCanvas(128, H)
    with use_directory(FBS):
        renderer().draw_fb_preview(c, view, now)
    return c


def test_the_top_line_alternates_between_the_bowl_and_its_city_and_network(update_snapshots):
    view = preview_of(
        post("UGA", "TEX", "Valero Alamo Bowl", at(30), city="San Antonio", net="ESPN")
    )
    first = draw_preview(view, datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC))
    second = draw_preview(view, datetime(2026, 12, 8, 12, 0, 3, tzinfo=UTC))
    third = draw_preview(view, datetime(2026, 12, 8, 12, 0, 6, tzinfo=UTC))
    assert first.render() != second.render() and first.render() == third.render()
    assert not first.out_of_bounds and not second.out_of_bounds
    check_snapshot("cfb_preview_bowl_name", first.render(), update_snapshots)
    check_snapshot("cfb_preview_bowl_detail", second.render(), update_snapshots)


def test_a_placeholder_kickoff_draws_tbd_and_the_date_from_the_detail(update_snapshots):
    game = post(
        "UGA",
        "TEX",
        "College Football Playoff Quarterfinal at the Goodyear Cotton Bowl Classic",
        datetime(2027, 1, 1, 5, 0, tzinfo=UTC),
        valid=False,
    )
    c = draw_preview(preview_of(game), datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC))
    assert not c.out_of_bounds
    check_snapshot("cfb_preview_bowl_tbd_time", c.render(), update_snapshots)


# -- in the mode ----------------------------------------------------------------------------------


def test_the_postseason_slate_is_fetched_only_for_a_board_that_lists_the_bowl_schedule():
    mode, _ = college_mode(rows=(("cfb_bowls", 8.0),))
    calls = mode._client_factory().session.calls
    assert any(c[1] and c[1].get("seasontype") == "3" and c[1].get("week") == "1" for c in calls)
    assert mode.snapshot.idle.bowls_cached is not None
    other, _ = college_mode(rows=(("cfb_ap", 8.0),))
    assert not any(
        c[1] and c[1].get("seasontype") == "3" for c in other._client_factory().session.calls
    )
    assert other.snapshot.idle.bowls_cached is None


def test_the_cache_tab_lists_the_slate_and_clears_it():
    mode, _ = college_mode(rows=(("cfb_bowls", 8.0),))
    assert "football:bowls" in [i["key"] for i in mode.cache_items()]
    before = len(mode._client_factory().session.calls)
    mode.request_clear("football:bowls")
    mode.worker.poll_once()
    after = mode._client_factory().session.calls[before:]
    assert any(c[1] and c[1].get("seasontype") == "3" for c in after), "refetched afresh"
    assert mode.snapshot.idle.bowls_cached is not None


def test_army_navy_is_named_though_espn_files_it_as_regular_season():
    """ESPN gives it season type 2, week 16 and no note, so it is named from the two teams."""
    assert bowl_name("Army-Navy Game").short == "ARMY-NAVY"
    with use_directory(FBS):
        game = raw_bowl(away=("ARMY", 349), home=("NAVY", 2426), season_type=2)
        other = raw_bowl(away=("UGA", UGA), home=("TEX", TEX), season_type=2)
    assert (game.season_type, game.headline) == (2, "Army-Navy Game")
    assert other.headline == ""
    assert not game.in_slot("BOWLS")


def test_army_navy_fills_the_bowl_list_as_a_regular_season_game():
    with use_directory(FBS):
        game = raw_bowl(away=("ARMY", 349), home=("NAVY", 2426), season_type=2)
    game = dataclasses.replace(game, id=9, state="pre", start_utc=at(4))
    view = build_bowls(ctx(week=[game, *slate()]))
    row = next(r for r in view.rows if r.game.id == 9)
    assert row.name.short == "ARMY-NAVY"


def test_a_rivalry_game_carries_its_name_from_the_table_not_the_feed():
    """ESPN names neither (empty notes); the table is keyed by ESPN id, college games only."""
    from scoreboard.football.rivalries import game_rivalry, rivalry_name

    assert rivalry_name(228, 2579) == rivalry_name(2579, 228) == "PALMETTO BOWL"  # CLEM, SC
    assert rivalry_name(349, 2426) == "ARMY-NAVY"
    assert rivalry_name(228, 251) == ""  # Clemson, Texas: not rivals
    assert rivalry_name(None, 228) == ""
    assert game_rivalry(228, 2579, 3) == ""  # a bowl rematch is not the rivalry game
    with use_directory(FBS):
        sc = raw_bowl(away=("SC", 2579), home=("CLEM", 228), season_type=2)
        bowl = raw_bowl(away=("SC", 2579), home=("CLEM", 228), season_type=3)
        other = raw_bowl(away=("UGA", UGA), home=("TEX", TEX), season_type=2)
    assert sc.rivalry == "PALMETTO BOWL"
    assert bowl.rivalry == other.rivalry == ""
    nfl = raw_bowl(away=("SC", 2579), home=("CLEM", 228), season_type=2)  # NFL directory
    assert nfl.rivalry == ""


def test_the_rivalry_table_is_well_formed():
    from scoreboard.football.rivalry_data import RIVALRIES

    assert len(RIVALRIES) > 200
    assert all(lo < hi and name == name.upper() and name for (lo, hi), name in RIVALRIES.items())
    assert all(name.isascii() for name in RIVALRIES.values())


def rival_game(away, home, gid, *, state="post"):
    with use_directory(FBS):
        game = raw_bowl(away=away, home=home, season_type=2)
    return dataclasses.replace(game, id=gid, state=state, start_utc=at(1))


def test_the_rivalry_recap_lists_the_weeks_rivals_the_ranked_lists_first():
    sc = rival_game(("SC", 2579), ("CLEM", 228), 11)
    iron = rival_game(("ALA", 333), ("AUB", 2), 12, state="in")
    plain = rival_game(("UGA", UGA), ("TEX", TEX), 13)
    view = IDLE_SCREENS["cfb_rivalries"](
        ctx(week=[iron, plain, sc], favourite="CLEM", now=RIVALRY_SAT)
    )
    assert [(r.game.id, r.mine, r.name.short) for r in view.rows] == [
        (11, True, "PALMETTO BOWL"),
        (12, False, "IRON BOWL"),
    ]
    assert all(r.name.major for r in view.rows)  # named in amber
    assert not IDLE_SCREENS["cfb_rivalries"](ctx(week=[plain], now=RIVALRY_SAT))


def test_the_rivalry_recap_is_registered_in_the_default_rotation_and_draws_in_bounds():
    assert "cfb_rivalries" in IDLE_SCREENS and "cfb_rivalries" in COLLEGE_SCREENS
    assert "cfb_rivalries" in VALID_ROTATION_SCREENS
    assert "cfb_rivalries" in [name for name, _ in DEFAULT_COLLEGE_ROTATION]  # gated by date
    sc = rival_game(("SC", 2579), ("CLEM", 228), 11)
    canvas = AsciiCanvas(128, 32)
    ci.draw_cfb_bowls(renderer(), canvas, BowlsView((ci_row(sc),)), 0)
    assert not canvas.out_of_bounds


def ci_row(game):
    from scoreboard.football.bowls import BowlName
    from scoreboard.football.college_views import BowlRow

    return BowlRow(game, True, BowlName(game.rivalry, False, True))


def test_the_recap_only_runs_in_rivalry_week_and_army_navy_weekend():
    from scoreboard.football.rivalries import in_rivalry_window, thanksgiving

    assert thanksgiving(2026).isoformat() == "2026-11-26"
    sc = rival_game(("SC", 2579), ("CLEM", 228), 11)
    day = datetime(2026, 11, 25, 15, 0, tzinfo=UTC)
    assert [in_rivalry_window(day.replace(day=d)) for d in (25, 26, 28, 29, 30)] == [
        False, True, True, True, True,
    ]  # fmt: skip
    assert in_rivalry_window(datetime(2026, 12, 2, 15, tzinfo=UTC))  # the Wednesday after
    assert not in_rivalry_window(datetime(2026, 12, 3, 15, tzinfo=UTC))
    assert in_rivalry_window(datetime(2026, 12, 12, 20, tzinfo=UTC))  # Army-Navy Saturday
    assert not IDLE_SCREENS["cfb_rivalries"](ctx(week=[sc], now=datetime(2026, 12, 8, tzinfo=UTC)))


def test_the_recap_orders_the_ranked_lists_games_by_the_lists_rank():
    iron = rival_game(("ALA", 333), ("AUB", 2), 12)
    palm = rival_game(("SC", 2579), ("CLEM", 228), 11, state="in")
    view = IDLE_SCREENS["cfb_rivalries"](
        ctx(week=[palm, iron], favourite="AUB", followed=("CLEM",), now=RIVALRY_SAT)
    )
    # AUB is rank 1 and CLEM rank 2: the Iron Bowl leads although the Palmetto Bowl is live.
    assert [r.name.short for r in view.rows] == ["IRON BOWL", "PALMETTO BOWL"]


def test_finals_the_mode_remembered_stay_on_the_recap_after_the_week_turns():
    sc = rival_game(("SC", 2579), ("CLEM", 228), 11)
    snap = IdleContext(0.0, RIVALRY_SAT, [], IdleSnapshot(), fcfg(favourite_team="UGA"), (sc,))
    assert [r.game.id for r in IDLE_SCREENS["cfb_rivalries"](snap).rows] == [11]


def test_a_rivalry_game_s_preview_names_the_rivalry_and_alternates_with_the_week():
    from test_football_college_preview import NOV20, view_of

    game = dataclasses.replace(
        rival_game(("SC", 2579), ("CLEM", 228), 21, state="pre"),
        start_utc=datetime(2026, 11, 28, 20, 0, tzinfo=UTC),
    )
    view = view_of(favourite="CLEM", games=[game], now=NOV20, payload=None)
    assert view.rivalry == "PALMETTO BOWL"
    plain = view_of(
        favourite="UGA",
        games=[
            dataclasses.replace(
                rival_game(("UGA", UGA), ("TEX", TEX), 22, state="pre"),
                start_utc=datetime(2026, 11, 28, 20, 0, tzinfo=UTC),
            )
        ],
        now=NOV20,
        payload=None,  # the fixture's own schedule would bring Georgia Tech
    )
    assert plain.rivalry == ""
    frames = []
    for at_ in (0.0, 3.0):  # the two 3-second phases of the top line
        canvas = AsciiCanvas(128, 32)
        with use_directory(FBS):
            renderer().draw_fb_preview(canvas, view, datetime.fromtimestamp(at_, UTC))
        assert not canvas.out_of_bounds
        frames.append(canvas.pixels if hasattr(canvas, "pixels") else str(canvas))
    assert frames[0] != frames[1]
