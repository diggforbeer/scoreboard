"""Render every scene to ASCII, print it, and check it.

Two layers of checking:

* A snapshot compare against ``tests/snapshots/<scene>.txt``. Regenerate with
  ``pytest --update-snapshots`` after an intentional layout change, then read
  the diff in git before committing it.
* Structural assertions that hold regardless of snapshot: nothing drawn off
  the panel, status text centred, scores right-aligned, colours as expected.

Run with ``pytest -s tests/test_render.py`` to see every frame.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scoreboard.display.ascii import AsciiCanvas, BBox
from scoreboard.display.fonts import FontSet, text_width
from scoreboard.display.logos import LogoLibrary
from scoreboard.display.renderer import (
    ACCENT,
    DIM,
    FINAL,
    INTERMISSION,
    LIVE,
    LOSS,
    PLAYOFF_LINE,
    PREGAME,
    SUBDUED,
    WHITE,
    Renderer,
)
from scoreboard.display.teams import (
    TEAM_COLORS,
    TEAM_NAMES,
    team_color,
    team_name,
    team_secondary_color,
)
from scoreboard.hockey.models import (
    AssistDetail,
    Game,
    GoalEvent,
    GoalieLine,
    MeetingResult,
    SeasonSeriesRecord,
    Situation,
    SkaterLine,
    StandingsRow,
    Star,
    Streak,
    TeamLeaders,
)
from scoreboard.scorenews import ScoreNote

graphics = pytest.importorskip("RGBMatrixEmulator").graphics

W, H = 128, 32
HALF = W // 2
TZ = ZoneInfo("America/Chicago")
SNAPSHOTS = Path(__file__).parent / "snapshots"

# Layout constants the renderer uses; asserting on them keeps the two honest.
SCORE_BASELINE = 13
RULE_Y = 19  # preview/countdown/goal only -- _draw_upcoming/draw_goal, untouched by #70
STATUS_TOP = RULE_Y + 1
GOAL_TOP, GOAL_BOTTOM = 3, 25  # the animated goal light: GOAL at 2x, name below
GOAL_BASELINE = 11  # goal screen's GOAL line; the team name sits below it (#265)
TEXT_LEFT = 3
TEXT_RIGHT_PAD = 3
# The live-game rule/indicator band moved to row 20 for #70 (one more blank
# row above the PP/SOG line than PR #42 already added), independent of the
# RULE_Y=19 above -- that one belongs to _draw_upcoming/draw_goal, which
# didn't change.
GAME_RULE_Y = 20
INDICATOR_TOP, INDICATOR_BOTTOM = SCORE_BASELINE + 2, GAME_RULE_Y
# Old STATUS_TOP (=20) now collides with GAME_RULE_Y (also 20) -- the game
# layout's status-line sampling needs its own boundary one row further down.
GAME_STATUS_TOP = GAME_RULE_Y + 1
LOGO = 32
MID_LEFT, MID_RIGHT = LOGO, W - LOGO  # the column between the logos
AWAY_CX, HOME_CX = MID_LEFT + 16, MID_RIGHT - 16
FIXTURE_TEAMS = ("SEA", "CGY", "CAR", "FLA", "NYI", "NJD", "WSH", "BOS", "TOR", "MTL", "EDM", "NSH")


# --------------------------------------------------------------------------
# fixtures
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def games() -> dict[str, Game]:
    payload = json.loads((Path(__file__).parent / "fixtures" / "score.json").read_text())
    by_away = {g["awayTeam"]["abbrev"]: Game.from_api(g) for g in payload["games"]}
    return {
        "live": by_away["SEA"],  # 1ST 05:05
        "intermission": by_away["CAR"],  # INT2
        "final": by_away["NYI"],  # FINAL
        "shootout": by_away["WSH"],  # FINAL/SO
        "pregame": by_away["TOR"],  # 7:00P
    }


@pytest.fixture
def big_score_game(games) -> Game:
    """A blowout: two-digit scores must still fit beside the abbreviations."""
    live = games["live"]
    return Game(
        **{
            **{f: getattr(live, f) for f in live.__dataclass_fields__},
            "away": live.away.__class__(abbrev="EDM", name="Oilers", score=12, sog=40),
            "home": live.home.__class__(abbrev="CGY", name="Flames", score=10, sog=38),
        }
    )


@pytest.fixture(scope="module")
def synthetic_logos(tmp_path_factory) -> LogoLibrary:
    """A filled circle per team in its colour: deterministic, and no hockey artwork."""
    from PIL import Image, ImageDraw

    root = tmp_path_factory.mktemp("logos")
    for abbrev in FIXTURE_TEAMS:
        im = Image.new("RGBA", (LOGO, LOGO), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse((2, 2, LOGO - 3, LOGO - 3), fill=(*team_color(abbrev), 255))
        im.save(root / f"{abbrev}.png")
    return LogoLibrary([root])


def make_renderer(logos: LogoLibrary | None = None) -> Renderer:
    return Renderer(
        graphics=graphics,
        fonts=FontSet(graphics),
        width=W,
        height=H,
        tz=TZ,
        logos=logos,
    )


def canvas() -> AsciiCanvas:
    return AsciiCanvas(W, H)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def show(name: str, c: AsciiCanvas) -> str:
    art = c.render()
    print(f"\n[{name}]\n{art}")
    return art


def check_snapshot(name: str, art: str, update: bool) -> None:
    path = SNAPSHOTS / f"{name}.txt"
    if update or not path.exists():
        path.write_text(art + "\n")
        if not update:
            pytest.fail(f"Wrote new snapshot {path.name}; re-run to verify it", pytrace=False)
        return
    expected = path.read_text().rstrip("\n")
    assert art == expected, (
        f"{name} rendering changed. If intentional: pytest --update-snapshots, "
        f"then review the diff of {path.relative_to(SNAPSHOTS.parent.parent)}"
    )


def assert_centered(c: AsciiCanvas, y0: int, y1: int, what: str, tolerance: float = 1.0) -> None:
    box = c.bbox(0, y0, W - 1, y1)
    assert box is not None, f"{what}: nothing drawn in rows {y0}-{y1}"
    assert abs(box.center_x - (W - 1) / 2) <= tolerance, (
        f"{what} not centred: spans x={box.x0}..{box.x1}, centre {box.center_x}"
    )


def assert_game_layout(c: AsciiCanvas, game: Game) -> None:
    assert not c.out_of_bounds, f"drew outside the panel at {c.out_of_bounds[:5]}"
    # TeamSide.sog is always present, so the indicator band always shows
    # SOG here rather than a plain rule (#70) -- unless a situation (PP/EN)
    # is active, which none of this helper's callers set up.
    assert_sog(c, TEXT_LEFT, W - 4, allow={DIM})
    assert all((HALF - 1, y) in c.pixels for y in range(2, GAME_RULE_Y - 3)), "divider missing"

    for x0, side in ((0, game.away), (HALF, game.home)):
        # Stop short of the divider column, which sits at HALF - 1.
        top = c.bbox(x0, 0, x0 + HALF - 2, SCORE_BASELINE)
        assert top is not None, f"nothing drawn for {side.abbrev}"
        assert top.x0 == x0 + TEXT_LEFT, f"{side.abbrev} not at the block's left margin"
        right_edge = x0 + HALF - 1 - TEXT_RIGHT_PAD
        assert right_edge - 1 <= top.x1 <= right_edge, f"{side.abbrev} score not right-aligned"

        # Abbreviation and score must not touch: the 7x13B abbreviation spans
        # about 21px from the margin, a two-digit score about 14px from the
        # right, leaving a gap that must stay empty.
        gap = c.lit(x0 + 26, 0, x0 + HALF - 1 - TEXT_RIGHT_PAD - 16, SCORE_BASELINE)
        assert not gap, f"{side.abbrev}: abbreviation and score collide"

        abbrev_colors = c.colors(x0 + TEXT_LEFT, 0, x0 + 24, SCORE_BASELINE)
        assert team_color(side.abbrev) in abbrev_colors, f"{side.abbrev} not in its team colour"

        # Sampled right of the abbreviation/score gap already checked above.
        score_colors = c.colors(x0 + 26, 0, right_edge, SCORE_BASELINE)
        assert score_colors == {WHITE}, f"{side.abbrev} score should be white, got {score_colors}"

    assert_centered(c, GAME_STATUS_TOP, H - 1, "status line")


def assert_logo_layout(c: AsciiCanvas, game: Game) -> None:
    assert not c.out_of_bounds, f"drew outside the panel at {c.out_of_bounds[:5]}"

    for x0, side in ((0, game.away), (MID_RIGHT, game.home)):
        region = c.lit(x0, 0, x0 + LOGO - 1, H - 1)
        assert region, f"no logo drawn for {side.abbrev}"
        assert team_color(side.abbrev) in set(region.values()), f"{side.abbrev} logo colour wrong"

    # Scores sit centred in each half of the middle column.
    for cx, side in ((AWAY_CX, game.away), (HOME_CX, game.home)):
        box = c.bbox(cx - 12, 0, cx + 12, SCORE_BASELINE)
        assert box is not None, f"no score drawn for {side.abbrev}"
        assert abs(box.center_x - cx) <= 1, f"{side.abbrev} score off-centre: {box.center_x}"
        score_colors = c.colors(cx - 12, 0, cx + 12, SCORE_BASELINE)
        assert score_colors == {WHITE}, f"{side.abbrev} score should be white, got {score_colors}"

    mid = (MID_LEFT + MID_RIGHT) // 2
    assert all((mid - 1, y) in c.pixels for y in range(3, SCORE_BASELINE + 1)), "divider missing"
    # TeamSide.sog is always present, so the indicator band always shows
    # SOG here rather than a plain rule (#70) -- unless a situation (PP/EN)
    # is active, which none of this helper's callers set up.
    assert_sog(c, MID_LEFT + 3, MID_RIGHT - 4)

    box = c.bbox(MID_LEFT, GAME_STATUS_TOP, MID_RIGHT - 1, H - 1)
    assert box is not None, "status line missing"
    assert abs(box.center_x - (mid - 0.5)) <= 1, f"status not centred: {box.center_x}"


def status_color(c: AsciiCanvas, x0: int = 0, x1: int = W - 1, y0: int = STATUS_TOP) -> set:
    return c.colors(x0, y0, x1, H - 1)


# --------------------------------------------------------------------------
# game scenes
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scene", "expected_color"),
    [
        ("live", LIVE),
        ("intermission", INTERMISSION),
        ("final", FINAL),
        ("shootout", FINAL),
        ("pregame", PREGAME),
    ],
)
def test_text_layout(games, scene, expected_color, update_snapshots):
    """Fallback layout, used when a logo is unavailable."""
    game = games[scene]
    c = canvas()
    make_renderer().draw_game(c, game)

    art = show(
        f"{scene}: {game.away.abbrev} {game.away.score} @ "
        f"{game.home.abbrev} {game.home.score} [{game.status_label(TZ)}]",
        c,
    )

    assert_game_layout(c, game)
    assert status_color(c, y0=GAME_STATUS_TOP) == {expected_color}
    check_snapshot(f"text_{scene}", art, update_snapshots)


def test_text_layout_two_digit_scores(big_score_game, update_snapshots):
    c = canvas()
    make_renderer().draw_game(c, big_score_game)
    art = show("text, big score: EDM 12 @ CGY 10", c)
    assert_game_layout(c, big_score_game)
    check_snapshot("text_big_score", art, update_snapshots)


# --------------------------------------------------------------------------
# logo layout
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scene", "expected_color"),
    [
        ("live", LIVE),
        ("intermission", INTERMISSION),
        ("final", FINAL),
        ("shootout", FINAL),
        ("pregame", PREGAME),
    ],
)
def test_logo_layout(games, synthetic_logos, scene, expected_color, update_snapshots):
    game = games[scene]
    c = canvas()
    make_renderer(synthetic_logos).draw_game(c, game)

    art = show(
        f"logos, {scene}: {game.away.abbrev} {game.away.score} @ "
        f"{game.home.abbrev} {game.home.score} [{game.status_label(TZ)}]",
        c,
    )
    assert_logo_layout(c, game)
    assert status_color(c, MID_LEFT, MID_RIGHT - 1, y0=GAME_STATUS_TOP) == {expected_color}
    check_snapshot(f"logo_{scene}", art, update_snapshots)


def test_logo_layout_two_digit_scores(big_score_game, synthetic_logos, update_snapshots):
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_game(c, big_score_game)
    art = show("logos, big score: EDM 12 @ CGY 10", c)
    assert_logo_layout(c, big_score_game)
    check_snapshot("logo_big_score", art, update_snapshots)


def test_missing_logo_falls_back_to_text(games, synthetic_logos, tmp_path):
    """One side without artwork means the whole frame uses the text layout."""
    from PIL import Image

    only_away = tmp_path / "partial"
    only_away.mkdir()
    Image.open(synthetic_logos.path_for("SEA")).save(only_away / "SEA.png")
    c = canvas()
    make_renderer(logos=LogoLibrary([only_away])).draw_game(c, games["live"])
    assert_game_layout(c, games["live"])  # full-width rule etc: the text layout's signature


# --------------------------------------------------------------------------
# non-game scenes
# --------------------------------------------------------------------------


def test_clock_scene(update_snapshots):
    c = canvas()
    # 23:05 UTC on 2026-09-20 is 6:05 PM CDT: exercises both time and date lines.
    make_renderer().draw_clock(c, datetime(2026, 9, 20, 23, 5, tzinfo=UTC))
    art = show("clock", c)

    assert not c.out_of_bounds
    assert_centered(c, 0, 16, "time")
    assert_centered(c, 20, H - 1, "date")
    assert c.colors(0, 0, W - 1, 16) == {WHITE}
    assert c.colors(0, 20, W - 1, H - 1) == {SUBDUED}
    check_snapshot("clock", art, update_snapshots)


def test_clock_scene_favourite(update_snapshots):
    """A favourite configured colours the clock; #123."""
    c = canvas()
    make_renderer().draw_clock(c, datetime(2026, 9, 20, 23, 5, tzinfo=UTC), favourite="NSH")
    art = show("clock, favourite NSH", c)

    assert not c.out_of_bounds
    assert_centered(c, 0, 16, "time")
    assert_centered(c, 20, H - 1, "date")
    assert c.colors(0, 0, W - 1, 16) == {team_color("NSH")}
    assert c.colors(0, 20, W - 1, H - 1) == {Renderer._dim(team_secondary_color("NSH"))}
    check_snapshot("clock_favourite", art, update_snapshots)


@pytest.mark.parametrize(
    ("name", "title", "subtitle"),
    [
        ("message_connecting", "HOCKEY", "CONNECTING"),
        ("message_no_data", "NO DATA", "CHECK NETWORK"),
        ("message_no_games", "NO GAMES", ""),
    ],
)
def test_message_scene(name, title, subtitle, update_snapshots):
    c = canvas()
    make_renderer().draw_message(c, title, subtitle)
    art = show(name, c)

    assert not c.out_of_bounds
    if subtitle:
        assert_centered(c, 0, 14, "title")
        assert_centered(c, 20, H - 1, "subtitle")
        assert status_color(c) == {SUBDUED}
    else:
        assert_centered(c, 0, H - 1, "title")
    check_snapshot(name, art, update_snapshots)


# --------------------------------------------------------------------------
# AP setup (#131 follow-up): SSID/password + join QR code
# --------------------------------------------------------------------------


def test_ap_setup_scene_wpa(update_snapshots):
    """A deliberately small, hand-built matrix -- qrcode's own output is
    exercised at the app.py level; this only needs *some* module grid to
    check the renderer positions and colours it correctly."""
    c = canvas()
    qr_matrix = tuple(tuple((x + y) % 3 == 0 for x in range(21)) for y in range(21))
    make_renderer().draw_ap_setup(c, "Scoreboard-Setup", "scoreboard", qr_matrix)
    art = show("ap_setup_wpa", c)

    assert not c.out_of_bounds
    # The QR's white background fill covers the entire right half exactly --
    # confined there so it never straddles the seam between the two chained
    # 64x32 panels at x=64. Dark QR modules are pure black, which
    # AsciiCanvas (like the real SetPixel binding) treats as "off"/unlit,
    # not a second tracked colour -- so the right half reads as solid WHITE
    # here even though the QR pattern is visible in the snapshot's ASCII art.
    box = c.bbox(HALF, 0, W - 1, H - 1)
    assert box is not None
    assert (box.x0, box.y0, box.x1, box.y1) == (HALF, 0, W - 1, H - 1)
    assert c.colors(HALF, 0, W - 1, H - 1) == {WHITE}
    # Left half: SSID/password text only, never spilling into the QR's own
    # half (that would show up as an unexpected colour above).
    assert c.colors(0, 0, HALF - 1, H - 1) <= {WHITE, SUBDUED}
    check_snapshot("ap_setup_wpa", art, update_snapshots)


def test_ap_setup_scene_open_network_shows_no_password(update_snapshots):
    c = canvas()
    make_renderer().draw_ap_setup(c, "TestNet", None, None)
    art = show("ap_setup_open", c)

    assert not c.out_of_bounds
    assert c.colors(0, 0, HALF - 1, H - 1) <= {WHITE, SUBDUED}
    # No QR matrix given (e.g. qrcode failed) -- the right half must stay
    # untouched rather than half-drawing a background with nothing on it.
    assert c.bbox(HALF, 0, W - 1, H - 1) is None
    check_snapshot("ap_setup_open", art, update_snapshots)


def test_ap_setup_scene_oversized_qr_degrades_to_text_only(update_snapshots, caplog):
    """Caught live: the qrcode library's own default quiet zone alone was
    enough to blow a 29x29-module code out to 37x37, past the panel's 32px
    height, with nothing raising anywhere -- app.py's border=0 fix is the
    real fix, but the renderer must also never half-draw a background with
    no QR on it, and must say why out loud instead of failing silently."""
    caplog.set_level(logging.WARNING)
    c = canvas()
    too_big = tuple(tuple(True for _ in range(37)) for _ in range(37))
    make_renderer().draw_ap_setup(c, "TestNet", "hunter2", too_big)
    art = show("ap_setup_oversized_qr", c)

    assert not c.out_of_bounds
    assert c.bbox(HALF, 0, W - 1, H - 1) is None
    assert "doesn't fit" in caplog.text
    check_snapshot("ap_setup_oversized_qr", art, update_snapshots)


def test_ap_setup_scene_long_ssid_never_overflows_its_half(update_snapshots):
    """The default SSID is 23 characters -- 92px at 4px/char on the tiny
    font, against only ~62px available on one panel half. Pins down that
    _fit_text actually engages instead of DrawText silently overflowing
    into the QR's half or off the panel entirely."""
    c = canvas()
    make_renderer().draw_ap_setup(c, "Scoreboard-Setup", "scoreboard", None)
    art = show("ap_setup_long_ssid", c)

    assert not c.out_of_bounds
    box = c.bbox(0, 0, HALF - 1, H - 1)
    assert box is not None
    assert box.x1 < HALF
    check_snapshot("ap_setup_long_ssid", art, update_snapshots)


# --------------------------------------------------------------------------
# WiFi join outcome (#133)
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "status", "ssid", "expect_color"),
    [
        ("wifi_join_attempting", "attempting", "HomeNetwork", WHITE),
        ("wifi_join_connected", "connected", "HomeNetwork", LIVE),
        ("wifi_join_failed", "failed", "HomeNetwork", ACCENT),
    ],
)
def test_wifi_join_scene(name, status, ssid, expect_color, update_snapshots):
    c = canvas()
    make_renderer().draw_wifi_join(c, status, ssid)
    art = show(name, c)

    assert not c.out_of_bounds
    # tolerance=2: text_center's integer division of an odd pixel width can
    # land a wider string like "CONNECTED!" up to ~1.5px off perfect centre
    # -- same font-glyph-width allowance CLAUDE.md documents elsewhere, not
    # a real layout bug.
    assert_centered(c, 0, 16, "title", tolerance=2.0)
    assert_centered(c, 20, H - 1, "subtitle", tolerance=2.0)
    assert expect_color in c.colors(0, 0, W - 1, 16)
    check_snapshot(name, art, update_snapshots)


def test_wifi_join_failed_rendering_does_not_depend_on_ssid():
    """The AP's real name might not be the default -- ap_setup's own scene
    (about to show next once this one's display window ends) is the one
    place that names it, from its own state file. Naming it here too would
    just be a second place it could go stale, so the "failed" message is
    fixed text regardless of which ssid is passed -- proven here by two
    wildly different ssids rendering identically."""
    renderer = make_renderer()
    first = canvas()
    renderer.draw_wifi_join(first, "failed", "SomeSpecificNetworkName")
    second = canvas()
    renderer.draw_wifi_join(second, "failed", "AnEntirelyDifferentNetwork")
    assert first.pixels == second.pixels


def test_wifi_join_long_ssid_never_overflows_the_panel():
    c = canvas()
    make_renderer().draw_wifi_join(c, "attempting", "A" * 60)
    assert not c.out_of_bounds


# --------------------------------------------------------------------------
# special teams
# --------------------------------------------------------------------------


def with_situation(game: Game, away=(), home=(), away_strength=5, home_strength=5, time="1:23"):
    return dataclasses.replace(
        game,
        situation=Situation.from_api(
            {
                "awayTeam": {"strength": away_strength, "situationDescriptions": list(away)},
                "homeTeam": {"strength": home_strength, "situationDescriptions": list(home)},
                "timeRemaining": time,
                "secondsRemaining": 83,
            }
        ),
    )


def with_sog(game: Game, away_sog: int, home_sog: int) -> Game:
    """Distinct SOG values, via TeamSide.sog -- always present on a real
    Game already (#70 turned out to be able to use it directly, straight
    from the score feed, rather than a separate fetch)."""
    return dataclasses.replace(
        game,
        away=dataclasses.replace(game.away, sog=away_sog),
        home=dataclasses.replace(game.home, sog=home_sog),
    )


def assert_indicator(c: AsciiCanvas, side: str, x0: int, x1: int, allow=frozenset()) -> None:
    """Amber text in the indicator band, hugging the given side; no rule.

    ``allow`` lists other colours that may legitimately share the band -- the
    text layout's vertical divider runs through it.
    """
    band = {xy: rgb for xy, rgb in c.lit(x0, INDICATOR_TOP, x1, INDICATOR_BOTTOM).items()}
    amber = {xy for xy, rgb in band.items() if rgb == ACCENT}
    assert amber, "indicator not drawn"
    colours = set(band.values())
    assert colours <= {ACCENT, *allow}, f"unexpected colours in band: {colours}"
    xs = [x for x, _ in amber]
    # Glyphs in the 4x6 face can have a blank edge column, hence the 1px slack.
    if side == "away":
        assert x0 <= min(xs) <= x0 + 1, f"away indicator should start at x={x0}, got {min(xs)}"
    else:
        assert x1 - 1 <= max(xs) <= x1, f"home indicator should end at x={x1}, got {max(xs)}"


def assert_sog(c: AsciiCanvas, x0: int, x1: int, allow=frozenset()) -> None:
    """Plain white, centred text in the indicator band (#70) -- never amber,
    so it can't be mistaken for the PP/EN indicator it's a fallback for."""
    band = {xy: rgb for xy, rgb in c.lit(x0, INDICATOR_TOP, x1, INDICATOR_BOTTOM).items()}
    white = {xy for xy, rgb in band.items() if rgb == WHITE}
    assert white, "SOG not drawn"
    colours = set(band.values())
    assert colours <= {WHITE, *allow}, f"unexpected colours in SOG band: {colours}"
    xs = [x for x, _ in white]
    centre = (x0 + x1) // 2
    assert abs((min(xs) + max(xs)) / 2 - centre) <= 2, f"SOG not centred: got {xs}"


@pytest.mark.parametrize(
    ("name", "kwargs", "side"),
    [
        ("pp_home", {"home": ["PP"], "away_strength": 4}, "home"),
        ("pp_away", {"away": ["PP"], "home_strength": 4}, "away"),
        ("pp_5v3", {"home": ["PP"], "away_strength": 3}, "home"),
        ("empty_net", {"away": ["EN"], "away_strength": 6}, "away"),
    ],
)
def test_logo_layout_special_teams(games, synthetic_logos, name, kwargs, side, update_snapshots):
    game = with_situation(games["live"], **kwargs)
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_game(c, game)
    art = show(f"logos, {name}: {game.situation.label()} ({side})", c)

    assert not c.out_of_bounds
    assert_indicator(c, side, MID_LEFT + 3, MID_RIGHT - 4)
    # Scores and status are untouched by the indicator.
    for cx in (AWAY_CX, HOME_CX):
        assert WHITE in c.colors(cx - 12, 0, cx + 12, SCORE_BASELINE)
    assert status_color(c, MID_LEFT, MID_RIGHT - 1, y0=GAME_STATUS_TOP) == {LIVE}
    check_snapshot(f"logo_{name}", art, update_snapshots)


def test_text_layout_special_teams(games, update_snapshots):
    game = with_situation(games["live"], home=["PP"], away_strength=4)
    c = canvas()
    make_renderer().draw_game(c, game)
    art = show("text, pp_home: PP 1:23", c)

    assert not c.out_of_bounds
    assert_indicator(c, "home", TEXT_LEFT, W - 4, allow={DIM})
    assert status_color(c, y0=GAME_STATUS_TOP) == {LIVE}
    check_snapshot("text_pp_home", art, update_snapshots)


def test_logo_layout_sog(games, synthetic_logos, update_snapshots):
    """5v5, no PP/EN -- shots on goal fill the indicator band instead (#70)."""
    game = with_sog(games["live"], away_sog=18, home_sog=14)
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_game(c, game)
    art = show(f"logos, sog: {game.away.sog}-{game.home.sog}", c)

    assert not c.out_of_bounds
    assert_sog(c, MID_LEFT + 3, MID_RIGHT - 4)
    for cx in (AWAY_CX, HOME_CX):
        assert WHITE in c.colors(cx - 12, 0, cx + 12, SCORE_BASELINE)
    assert status_color(c, MID_LEFT, MID_RIGHT - 1, y0=GAME_STATUS_TOP) == {LIVE}
    check_snapshot("logo_sog", art, update_snapshots)


def test_text_layout_sog(games, update_snapshots):
    game = with_sog(games["live"], away_sog=18, home_sog=14)
    c = canvas()
    make_renderer().draw_game(c, game)
    art = show(f"text, sog: {game.away.sog}-{game.home.sog}", c)

    assert not c.out_of_bounds
    assert_sog(c, TEXT_LEFT, W - 4, allow={DIM})
    assert status_color(c, y0=GAME_STATUS_TOP) == {LIVE}
    check_snapshot("text_sog", art, update_snapshots)


def test_sog_suppressed_when_situation_is_active(games, synthetic_logos):
    """PP always wins over SOG, even when both are available (#70)."""
    game = with_sog(with_situation(games["live"], home=["PP"], away_strength=4), 18, 14)
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_game(c, game)
    assert_indicator(c, "home", MID_LEFT + 3, MID_RIGHT - 4)
    band = c.lit(MID_LEFT + 3, INDICATOR_TOP, MID_RIGHT - 4, INDICATOR_BOTTOM)
    assert WHITE not in band.values(), "SOG should not appear alongside an active PP"


def test_sog_shown_at_4_on_4(games, synthetic_logos):
    """4-on-4 is a Situation with no indicator code -- falls through to SOG,
    same as plain even strength (#70 removed the old "draws nothing
    special" case entirely: TeamSide.sog is always present now)."""
    game = with_sog(with_situation(games["live"], away_strength=4, home_strength=4), 10, 11)
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_game(c, game)
    assert_sog(c, MID_LEFT + 3, MID_RIGHT - 4, allow={DIM})


# --------------------------------------------------------------------------
# preview and countdown (favourite mode)
# --------------------------------------------------------------------------

PUCK_DROP = datetime(2026, 9, 23, 0, 0, tzinfo=UTC)  # 7:00 PM Chicago
UPCOMING = Game.from_api(
    {
        "id": 77,
        "gameState": "FUT",
        "startTimeUTC": "2026-09-23T00:00:00Z",
        "awayTeam": {"abbrev": "TOR"},
        "homeTeam": {"abbrev": "MTL"},
    }
)


@pytest.mark.parametrize(
    ("name", "method", "now", "top", "bottom", "bottom_color"),
    [
        (
            "preview_tonight",
            "draw_preview",
            PUCK_DROP - timedelta(hours=9),
            "TONIGHT",
            "8:00P",
            WHITE,
        ),
        (
            "preview_tomorrow",
            "draw_preview",
            PUCK_DROP - timedelta(days=1, hours=4),
            "TOMORROW",
            "8:00P",
            WHITE,
        ),
        (
            "preview_date",
            "draw_preview",
            PUCK_DROP - timedelta(days=5),
            "TUE SEP 22",
            "8:00P",
            WHITE,
        ),
        (
            "countdown_hours",
            "draw_countdown",
            PUCK_DROP - timedelta(hours=1, minutes=29),
            "8:00P",
            "IN 1H 29M",
            ACCENT,
        ),
        (
            "countdown_minutes",
            "draw_countdown",
            PUCK_DROP - timedelta(minutes=12, seconds=34),
            "8:00P",
            "IN 12:34",
            ACCENT,
        ),
    ],
)
def test_upcoming_logo_layout(
    synthetic_logos, name, method, now, top, bottom, bottom_color, update_snapshots
):
    c = canvas()
    getattr(make_renderer(logos=synthetic_logos), method)(c, UPCOMING, now)
    art = show(f"logos, {name}: {top} / {bottom}", c)

    assert not c.out_of_bounds
    for x0, side in ((0, UPCOMING.away), (MID_RIGHT, UPCOMING.home)):
        assert team_color(side.abbrev) in c.colors(x0, 0, x0 + LOGO - 1, H - 1), (
            f"{side.abbrev} logo"
        )
    top_box = c.bbox(MID_LEFT, 0, MID_RIGHT - 1, RULE_Y - 1)
    assert top_box and abs(top_box.center_x - (W - 1) / 2) <= 1, "top line not centred"
    assert c.colors(MID_LEFT, 0, MID_RIGHT - 1, RULE_Y - 2) == {WHITE}
    assert c.lit(MID_LEFT + 3, RULE_Y, MID_RIGHT - 4, RULE_Y), "rule missing"
    assert_centered(c, STATUS_TOP, H - 1, "bottom line")
    assert status_color(c, MID_LEFT, MID_RIGHT - 1) == {bottom_color}
    check_snapshot(f"logo_{name}", art, update_snapshots)


@pytest.mark.parametrize(
    ("name", "method", "now", "bottom_color"),
    [
        ("preview_tonight", "draw_preview", PUCK_DROP - timedelta(hours=9), WHITE),
        ("countdown_hours", "draw_countdown", PUCK_DROP - timedelta(hours=1, minutes=29), ACCENT),
    ],
)
def test_upcoming_text_layout(name, method, now, bottom_color, update_snapshots):
    c = canvas()
    getattr(make_renderer(), method)(c, UPCOMING, now)
    art = show(f"text, {name}", c)

    assert not c.out_of_bounds
    matchup = c.colors(0, 0, W - 1, RULE_Y - 1)
    assert {team_color("TOR"), team_color("MTL"), SUBDUED} <= matchup, "matchup colours"
    assert_centered(c, 0, RULE_Y - 1, "matchup")
    assert c.row_is_solid(RULE_Y)
    assert_centered(c, STATUS_TOP, H - 1, "bottom line")
    assert status_color(c) == {bottom_color}
    check_snapshot(f"text_{name}", art, update_snapshots)


# --------------------------------------------------------------------------
# the favourite's streak, set into the rule on preview/countdown (#333)
# --------------------------------------------------------------------------

STREAK_TOP, STREAK_BOTTOM = RULE_Y - 3, RULE_Y + 2  # rows the tag may use (16-21)
WIN_STREAK, LOSS_STREAK = Streak("W", 4), Streak("L", 12)


def outside_streak_band(c: AsciiCanvas, x0: int = 0, x1: int = W) -> dict:
    """Every lit pixel except the tag's own band, to prove nothing else moved."""
    return {
        xy: rgb
        for xy, rgb in c.pixels.items()
        if not (x0 <= xy[0] < x1 and STREAK_TOP <= xy[1] <= STREAK_BOTTOM)
    }


def tag_pixels(c: AsciiCanvas, color: tuple[int, int, int]) -> list[tuple[int, int]]:
    return [xy for xy, rgb in c.pixels.items() if rgb == color and STREAK_TOP <= xy[1] <= 21]


@pytest.mark.parametrize(
    ("name", "method", "now", "streak", "color"),
    [
        (
            "countdown_streak_win",
            "draw_countdown",
            PUCK_DROP - timedelta(hours=1, minutes=29),
            WIN_STREAK,
            LIVE,
        ),
        (
            "preview_streak_loss",
            "draw_preview",
            PUCK_DROP - timedelta(hours=9),
            LOSS_STREAK,
            LOSS,
        ),
    ],
)
def test_upcoming_streak_logo_layout(
    synthetic_logos, name, method, now, streak, color, update_snapshots
):
    renderer = make_renderer(logos=synthetic_logos)
    plain = canvas()
    getattr(renderer, method)(plain, UPCOMING, now)
    c = canvas()
    getattr(renderer, method)(c, UPCOMING, now, streak)
    art = show(f"logos, {name}: {streak.label}", c)

    assert not c.out_of_bounds
    assert outside_streak_band(c, MID_LEFT, MID_RIGHT) == outside_streak_band(
        plain, MID_LEFT, MID_RIGHT
    ), "the lines above and below the rule, and the logos, are unchanged"
    box = tag_pixels(c, color)
    assert box, "tag missing or the wrong colour"
    xs = [x for x, _ in box]
    assert abs((min(xs) + max(xs)) / 2 - (W - 1) / 2) <= 1, "tag not centred"
    assert min(y for _, y in box) >= STREAK_TOP and max(y for _, y in box) <= STREAK_BOTTOM
    assert c.colors(MID_LEFT, STREAK_TOP, MID_RIGHT - 1, STREAK_BOTTOM) <= {color, DIM}
    assert c.lit(MID_LEFT + 3, RULE_Y, MID_LEFT + 8, RULE_Y), "rule's left end missing"
    assert c.lit(MID_RIGHT - 9, RULE_Y, MID_RIGHT - 4, RULE_Y), "rule's right end missing"
    assert all(c.pixels.get((x, RULE_Y)) != DIM for x in range(min(xs) - 2, max(xs) + 3)), (
        "the rule runs through the tag"
    )
    check_snapshot(f"logo_{name}", art, update_snapshots)


def test_upcoming_streak_text_layout(update_snapshots):
    renderer = make_renderer()
    when = PUCK_DROP - timedelta(hours=9)
    plain = canvas()
    renderer.draw_preview(plain, UPCOMING, when)
    c = canvas()
    renderer.draw_preview(c, UPCOMING, when, WIN_STREAK)
    art = show("text, preview_streak_win", c)

    assert not c.out_of_bounds
    assert outside_streak_band(c) == outside_streak_band(plain)
    xs = [x for x, _ in tag_pixels(c, LIVE)]
    assert xs and abs((min(xs) + max(xs)) / 2 - (W - 1) / 2) <= 1, "tag not centred"
    check_snapshot("text_preview_streak_win", art, update_snapshots)


def test_no_streak_leaves_the_rule_whole(synthetic_logos):
    """The default (and every streak under the threshold) draws exactly the old screen."""
    renderer = make_renderer(logos=synthetic_logos)
    when = PUCK_DROP - timedelta(hours=9)
    a, b = canvas(), canvas()
    renderer.draw_preview(a, UPCOMING, when)
    renderer.draw_preview(b, UPCOMING, when, None)
    assert a.pixels == b.pixels
    assert a.lit(MID_LEFT + 3, RULE_Y, MID_RIGHT - 4, RULE_Y)


def test_streak_is_dropped_where_it_would_not_fit_the_rule(synthetic_logos):
    """A 64px panel's rule is ~25px wide; a streak that can't sit in it is left off."""
    renderer = make_narrow_renderer(synthetic_logos)
    when = PUCK_DROP - timedelta(hours=9)
    plain, c = AsciiCanvas(NARROW_W, H), AsciiCanvas(NARROW_W, H)
    renderer.draw_preview(plain, UPCOMING, when)
    renderer.draw_preview(c, UPCOMING, when, Streak("W", 1000))
    assert c.pixels == plain.pixels


def test_streak_fits_a_single_panel(synthetic_logos):
    renderer = make_narrow_renderer(synthetic_logos)
    c = AsciiCanvas(NARROW_W, H)
    renderer.draw_preview(c, UPCOMING, PUCK_DROP - timedelta(hours=9), LOSS_STREAK)
    assert not c.out_of_bounds
    assert tag_pixels(c, LOSS), "L12 fits the narrow panel's rule"


# --------------------------------------------------------------------------
# matchup: season-series tally for the upcoming game (#157)
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "record", "tally"),
    [
        ("matchup", SeasonSeriesRecord(away_wins=2, home_wins=1), "2-1"),
        ("matchup_preseason", SeasonSeriesRecord(away_wins=0, home_wins=0), "0-0"),
    ],
)
def test_matchup_logo_layout(synthetic_logos, name, record, tally, update_snapshots):
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_matchup(c, UPCOMING, record)
    art = show(f"logos, {name}: {tally} / SEASON SERIES", c)

    assert not c.out_of_bounds
    for x0, side in ((0, UPCOMING.away), (MID_RIGHT, UPCOMING.home)):
        assert team_color(side.abbrev) in c.colors(x0, 0, x0 + LOGO - 1, H - 1), (
            f"{side.abbrev} logo"
        )
    tally_box = c.bbox(MID_LEFT, 0, MID_RIGHT - 1, RULE_Y - 1)
    assert tally_box and abs(tally_box.center_x - (W - 1) / 2) <= 1, "tally not centred"
    assert c.colors(MID_LEFT, 0, MID_RIGHT - 1, RULE_Y - 1) == {WHITE}
    assert c.lit(MID_LEFT + 3, RULE_Y, MID_RIGHT - 4, RULE_Y), "rule missing"
    assert_centered(c, STATUS_TOP, H - 1, "caption")
    assert status_color(c, MID_LEFT, MID_RIGHT - 1) == {SUBDUED}
    check_snapshot(f"logo_{name}", art, update_snapshots)


def test_matchup_text_layout(update_snapshots):
    c = canvas()
    make_renderer().draw_matchup(c, UPCOMING, SeasonSeriesRecord(2, 1))
    art = show("text, matchup: TOR 2-1 MTL / SEASON SERIES", c)

    assert not c.out_of_bounds
    top = c.colors(0, 0, W - 1, RULE_Y - 1)
    assert top == {team_color("TOR"), team_color("MTL"), WHITE}, "abbrevs in colour, tally white"
    assert_centered(c, 0, RULE_Y - 1, "tally line")
    assert c.row_is_solid(RULE_Y)
    assert_centered(c, STATUS_TOP, H - 1, "caption")
    assert status_color(c) == {SUBDUED}
    # Away on the left, like every other scene: TOR's colour sits left of MTL's.
    tor_x = [x for (x, _y), rgb in c.pixels.items() if rgb == team_color("TOR")]
    mtl_x = [x for (x, _y), rgb in c.pixels.items() if rgb == team_color("MTL")]
    assert max(tor_x) < min(mtl_x)
    check_snapshot("text_matchup", art, update_snapshots)


def test_matchup_missing_logo_falls_back_to_text(synthetic_logos):
    game = dataclasses.replace(UPCOMING, home=dataclasses.replace(UPCOMING.home, abbrev="ZZZ"))
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_matchup(c, game, SeasonSeriesRecord(1, 1))
    assert not c.out_of_bounds
    assert c.row_is_solid(RULE_Y), "text layout's full-width rule"


# --------------------------------------------------------------------------
# matchup_meetings: the finished meetings behind the tally (#168)
# --------------------------------------------------------------------------

#: From the favourite's side: a regulation win, an OT loss, a shootout win.
MEETINGS = (
    MeetingResult(datetime(2025, 10, 4).date(), True, 4, 1, ""),
    MeetingResult(datetime(2025, 11, 18).date(), False, 2, 3, "OT"),
    MeetingResult(datetime(2026, 1, 9).date(), True, 3, 2, "SO"),
)
MEETING_COLORS = {ACCENT, SUBDUED, LIVE, LOSS, WHITE}


def meeting_rows(c: AsciiCanvas, x0: int, x1: int) -> list:
    """Bounding boxes of the title and each meeting line, top to bottom."""
    bands = ((1, 5), (8, 12), (14, 18), (20, 24), (26, 30))
    return [c.bbox(x0, y0, x1, y1) for y0, y1 in bands]


def test_matchup_meetings_logo_layout(synthetic_logos, update_snapshots):
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_matchup_meetings(c, UPCOMING, MEETINGS)
    art = show("logos, matchup meetings: OCT 4 W 4-1 / NOV 18 L 2-3 OT / JAN 9 W 3-2 SO", c)

    assert not c.out_of_bounds
    for x0, side in ((0, UPCOMING.away), (MID_RIGHT, UPCOMING.home)):
        assert team_color(side.abbrev) in c.colors(x0, 0, x0 + LOGO - 1, H - 1)
    middle = c.colors(MID_LEFT, 0, MID_RIGHT - 1, H - 1)
    assert middle == MEETING_COLORS, "date, W/L, score and suffix each in their colour"
    title, *rows = meeting_rows(c, MID_LEFT, MID_RIGHT - 1)
    assert title and abs(title.center_x - (W - 1) / 2) <= 1, "title centred between the logos"
    assert c.colors(MID_LEFT, 0, MID_RIGHT - 1, 5) == {ACCENT}
    assert [r is not None for r in rows] == [True, True, True, False], "one row per meeting"
    assert len({r.x0 for r in rows if r}) == 1, "rows share a left edge"
    assert LOSS in c.colors(MID_LEFT, 14, MID_RIGHT - 1, 18), "the OT loss is the second row"
    check_snapshot("logo_matchup_meetings", art, update_snapshots)


def test_matchup_meetings_text_layout(update_snapshots):
    c = canvas()
    make_renderer().draw_matchup_meetings(c, UPCOMING, MEETINGS)
    art = show("text, matchup meetings", c)

    assert not c.out_of_bounds
    assert c.colors(0, 0, W - 1, H - 1) == MEETING_COLORS
    title, *rows = meeting_rows(c, 0, W - 1)
    assert title and abs(title.center_x - (W - 1) / 2) <= 1
    block = [r for r in rows if r]
    assert len(block) == 3 and len({r.x0 for r in block}) == 1
    check_snapshot("text_matchup_meetings", art, update_snapshots)


def test_matchup_meetings_shows_the_latest_four(synthetic_logos):
    """A fifth meeting can't happen in one regular season, but never overflows."""
    oldest_loss = MeetingResult(datetime(2025, 10, 1).date(), False, 1, 5, "")
    wins = tuple(MeetingResult(datetime(2025, 11, d).date(), True, 3, 1, "") for d in (1, 2, 3, 4))
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_matchup_meetings(c, UPCOMING, (oldest_loss, *wins))
    assert not c.out_of_bounds
    assert all(meeting_rows(c, MID_LEFT, MID_RIGHT - 1))
    assert LOSS not in c.colors(0, 0, W - 1, H - 1), "the oldest meeting is the one dropped"


def test_matchup_meetings_narrow_panel_drops_the_date(synthetic_logos, update_snapshots):
    c = AsciiCanvas(NARROW_W, H)
    make_narrow_renderer(synthetic_logos).draw_matchup_meetings(c, UPCOMING, MEETINGS)
    art = show("narrow logos, matchup meetings: W 4-1 / L 2-3 / W 3-2", c)

    assert not c.out_of_bounds
    away_px = {xy for xy, rgb in c.pixels.items() if rgb == team_color(UPCOMING.away.abbrev)}
    assert away_px and max(x for x, _ in away_px) < NARROW_LEFT
    content = c.colors(NARROW_LEFT, 0, NARROW_RIGHT - 1, H - 1)
    assert SUBDUED not in content, "no room for the date or the OT/SO suffix"
    assert {LIVE, LOSS, WHITE, ACCENT} <= content
    assert all(r is not None for r in meeting_rows(c, NARROW_LEFT, NARROW_RIGHT - 1)[:4])
    check_snapshot("logo_narrow_matchup_meetings", art, update_snapshots)


# --------------------------------------------------------------------------
# goal celebration
# --------------------------------------------------------------------------


def test_logo_layout_goal(games, synthetic_logos, update_snapshots):
    game = games["live"]  # SEA 2 @ CGY 1
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_goal(c, game, "SEA")
    art = show(f"logos, SEA goal: {game.away.abbrev} {game.away.score}-{game.home.score}", c)

    assert not c.out_of_bounds
    for x0, side in ((0, game.away), (MID_RIGHT, game.home)):
        logo_colors = c.colors(x0, 0, x0 + LOGO - 1, H - 1)
        assert team_color(side.abbrev) in logo_colors, f"{side.abbrev} logo"
    goal_box = c.bbox(MID_LEFT, 0, MID_RIGHT - 1, RULE_Y - 1)
    assert goal_box is not None, "GOAL text missing"
    assert abs(goal_box.center_x - (W - 1) / 2) <= 1, "GOAL not centred"
    assert c.colors(MID_LEFT, 0, MID_RIGHT - 1, RULE_Y - 1) == {team_color("SEA")}, (
        "GOAL and the team name in the scorer's colour only (#265)"
    )
    name_box = c.bbox(MID_LEFT, GOAL_BASELINE + 2, MID_RIGHT - 1, RULE_Y)
    assert name_box is not None, "team name missing"
    assert abs(name_box.center_x - (W - 1) / 2) <= 1, "team name not centred"
    # No rule, no power-play band: this frame owns the whole panel.
    assert not c.row_is_solid(RULE_Y)
    assert_centered(c, STATUS_TOP, H - 1, "score line")
    assert status_color(c, MID_LEFT, MID_RIGHT - 1) == {WHITE}
    check_snapshot("logo_goal", art, update_snapshots)


def test_text_layout_goal(games, update_snapshots):
    game = games["live"]
    c = canvas()
    make_renderer().draw_goal(c, game, "CGY")
    art = show(f"text, CGY goal: {game.away.abbrev} {game.away.score}-{game.home.score}", c)

    assert not c.out_of_bounds
    goal_box = c.bbox(0, 0, W - 1, RULE_Y - 1)
    assert goal_box is not None
    assert c.colors(0, 0, W - 1, RULE_Y - 1) == {team_color("CGY")}, "scorer's colour only"
    assert abs(goal_box.center_x - (W - 1) / 2) <= 1, "GOAL not centred"
    assert_centered(c, STATUS_TOP, H - 1, "score line")
    assert status_color(c) == {WHITE}
    check_snapshot("text_goal", art, update_snapshots)


# -- the favourite's goal light (goal_light.py) -----------------------------

GOAL_LIGHT_FRAMES = {
    "flash": 0.05,  # the white wash, big lamp lit
    "beams": 0.6,  # beams sweeping, big lamp strobing
    "handoff": 1.8,  # lamp sliding left, first letters dropping
    "landed": 2.8,  # GOAL down, both edge lamps lit, name fading in
    "shimmer": 3.3,  # settled, with the white shimmer mid-GOAL
}


def goal_light(age: float, width: int = W, abbrev: str = "NSH") -> AsciiCanvas:
    c = AsciiCanvas(width, H)
    r = Renderer(graphics, FontSet(graphics), width, H, TZ)
    r.draw_goal(c, None, abbrev, age)  # the game is only for the static screen
    return c


@pytest.mark.parametrize("name,age", GOAL_LIGHT_FRAMES.items())
def test_goal_light_snapshots(name, age, update_snapshots):
    art = show(f"goal light, NSH, {age}s", goal_light(age))
    check_snapshot(f"goal_light_{name}", art, update_snapshots)


@pytest.mark.parametrize("width", [128, 64])
def test_goal_light_stays_on_the_panel_at_every_age(width):
    """The letters drop in from above the panel and the beams cross all of it:
    every frame, on both panel sizes, must be clipped before it is drawn."""
    for tenth in range(0, 90):
        c = goal_light(tenth / 10, width)
        assert not c.out_of_bounds, f"{tenth / 10}s drew off-panel"
        assert c.pixels, f"{tenth / 10}s is a blank frame"


class PanelOnlyGraphics:
    """The emulator's graphics, but ``DrawText``/``DrawLine`` refuse any canvas
    that isn't the panel's own -- as the C++ binding does ("Argument 'c' has
    incorrect type (expected rgbmatrix.core.Canvas, got AsciiCanvas)"), which
    the pure-Python emulator never complains about."""

    def __init__(self, panel: AsciiCanvas) -> None:
        self._panel = panel

    def __getattr__(self, name):
        real = getattr(graphics, name)
        if name not in ("DrawText", "DrawLine"):
            return real

        def guarded(canvas, *args):
            assert canvas is self._panel, f"{name} was handed a scratch canvas, not the panel's"
            return real(canvas, *args)

        return guarded


@pytest.mark.parametrize("age", [0.05, 1.8, 2.8, 3.6, 5.0])
def test_goal_light_only_draws_text_on_the_real_canvas(age):
    c = AsciiCanvas(W, H)
    fonts = FontSet(graphics)
    r = Renderer(PanelOnlyGraphics(c), fonts, W, H, TZ)
    r.draw_goal(c, None, "NSH", age)
    assert c.pixels


def test_goal_light_is_a_pure_function_of_age():
    assert goal_light(2.3).pixels == goal_light(2.3).pixels
    assert goal_light(2.3).pixels != goal_light(2.4).pixels


def test_goal_light_letters_land_centred_in_the_scoring_teams_colour():
    team = team_color("NSH")
    c = goal_light(2.8)  # past the drops, before the shimmer
    letters = {
        p for p, rgb in c.lit(MID_LEFT, GOAL_TOP, MID_RIGHT - 1, GOAL_BOTTOM).items() if rgb == team
    }
    box = BBox(
        min(x for x, _ in letters), min(y for _, y in letters),
        max(x for x, _ in letters), max(y for _, y in letters),
    )  # fmt: skip
    assert abs(box.center_x - (W - 1) / 2) <= 1, "GOAL not centred"
    assert box.width >= 50, "GOAL is 2x the 7x13 font"
    other = goal_light(2.8, abbrev="CGY")
    assert team_color("CGY") in other.colors(MID_LEFT, GOAL_TOP, MID_RIGHT - 1, GOAL_BOTTOM)
    assert WHITE not in c.colors(MID_LEFT, GOAL_TOP, MID_RIGHT - 1, GOAL_BOTTOM), "no shimmer yet"
    assert WHITE in goal_light(3.3).colors(MID_LEFT, GOAL_TOP, MID_RIGHT - 1, GOAL_BOTTOM) or any(
        min(rgb) > team_color("NSH")[2] + 60
        for rgb in goal_light(3.3).lit(MID_LEFT, GOAL_TOP, MID_RIGHT - 1, GOAL_BOTTOM).values()
    ), "the shimmer lifts letters towards white"


def test_goal_light_letters_drop_in_one_at_a_time():
    team = team_color("NSH")

    def landed(age):
        c = goal_light(age)
        return sum(1 for rgb in c.lit(30, 0, 97, GOAL_BOTTOM).values() if rgb == team)

    assert landed(1.7) < landed(1.9) < landed(2.8), "letters should arrive one after another"


def test_goal_light_has_a_lamp_at_each_edge_once_landed():
    c = goal_light(2.8)
    for x0, x1 in ((0, 28), (W - 29, W - 1)):
        assert c.lit(x0, 0, x1, H - 1), "edge lamp missing"
    left, right = c.lit(0, 0, 31, H - 1), c.lit(W - 32, 0, W - 1, H - 1)
    mirrored = {(W - 1 - x, y): v for (x, y), v in right.items()}
    assert left != mirrored, "the two lamps pulse in alternation, not in step"


def test_goal_light_names_the_team_below_the_letters_and_secondary_to_them():
    c = goal_light(3.6)
    name = c.bbox(MID_LEFT, GOAL_BOTTOM + 1, MID_RIGHT - 1, H - 1)
    assert name is not None, "team name missing"
    assert abs(name.center_x - (W - 1) / 2) <= 1, "name not centred"
    assert name.height <= 7, "the name is the small font"
    assert goal_light(2.0).lit(MID_LEFT, GOAL_BOTTOM + 1, MID_RIGHT - 1, H - 1) == {}, (
        "the name waits for the letters"
    )


def test_goal_light_has_no_logos_and_no_score(games, synthetic_logos):
    c = AsciiCanvas(W, H)
    r = make_renderer(logos=synthetic_logos)
    r.draw_goal(c, games["live"], "SEA", 3.6)
    assert not c.colors(0, 0, 2, H - 1) - {team_color("SEA")}, "the logo's colour isn't on screen"
    assert WHITE not in c.colors(MID_LEFT, GOAL_BOTTOM + 1, MID_RIGHT - 1, H - 1), "no score line"


def test_goal_light_on_a_single_panel_skips_the_edge_lamps():
    c = goal_light(2.8, width=64)
    letters = c.bbox(0, GOAL_TOP, 63, GOAL_BOTTOM)
    assert letters is not None and abs(letters.center_x - 31.5) <= 1


def test_every_team_has_a_goal_screen_name_that_fits_between_the_logos():
    """#265: the full name on the two-panel board; only a 64px panel abbreviates."""
    fonts = FontSet(graphics)
    assert set(TEAM_COLORS) <= set(TEAM_NAMES)
    for abbrev in TEAM_COLORS:
        assert text_width(fonts.small, team_name(abbrev)) <= MID_RIGHT - MID_LEFT, abbrev


def test_goal_screen_names_the_scoring_team(games, synthetic_logos):
    game = games["live"]
    sea, cgy = canvas(), canvas()
    make_renderer(logos=synthetic_logos).draw_goal(sea, game, "SEA")
    make_renderer(logos=synthetic_logos).draw_goal(cgy, game, "CGY")
    middle = (MID_LEFT, GOAL_BASELINE + 2, MID_RIGHT - 1, RULE_Y)
    assert sea.lit(*middle) != cgy.lit(*middle), "SEATTLE and CALGARY must differ"
    assert sea.colors(*middle) == {team_color("SEA")}
    assert cgy.colors(*middle) == {team_color("CGY")}


def test_goal_score_reflects_the_current_score(games, synthetic_logos):
    """A distinct score from the fixture must actually show up, not a stale one."""
    game = dataclasses.replace(
        games["live"],
        home=dataclasses.replace(games["live"].home, score=9),
        away=dataclasses.replace(games["live"].away, score=7),
    )
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_goal(c, game, "SEA")
    # "9-7" and "2-1" (the un-doctored score) are different widths/shapes;
    # a bbox-based smoke check that something in the score band changed
    # would be weak, so instead render the real score for comparison.
    c2 = canvas()
    make_renderer(logos=synthetic_logos).draw_goal(c2, games["live"], "SEA")
    assert c.pixels != c2.pixels


def standings_row(abbrev: str, seq: int, points: int, record=(10, 5, 2)) -> StandingsRow:
    wins, losses, otl = record
    return StandingsRow(
        abbrev=abbrev,
        conference="W",
        division="C",
        division_sequence=1,
        wildcard_sequence=0,
        conference_sequence=seq,
        clinch_indicator="",
        points=points,
        games_played=sum(record),
        wins=wins,
        losses=losses,
        ot_losses=otl,
    )


STANDINGS_ROW_HEIGHT = 6
FAVOURITE_WINDOW = [
    standings_row("STL", 4, 45),
    standings_row("WPG", 5, 43),
    standings_row("NSH", 6, 42),
    standings_row("DAL", 7, 40),
    standings_row("COL", 8, 38),
]


def assert_standings_layout(
    c: AsciiCanvas, rows: list[StandingsRow], favourite: str, *, logo_width: int = 0
) -> None:
    assert not c.out_of_bounds, f"drew outside the panel at {c.out_of_bounds[:5]}"
    if logo_width:
        logo_region = c.lit(0, 0, logo_width - 1, H - 1)
        assert logo_region, "no logo drawn for the favourite"
        assert team_color(favourite) in set(logo_region.values()), "favourite logo colour wrong"
    for i, row in enumerate(rows):
        y0, y1 = i * STANDINGS_ROW_HEIGHT, i * STANDINGS_ROW_HEIGHT + STANDINGS_ROW_HEIGHT - 1
        band = c.bbox(logo_width, y0, W - 1, y1)
        assert band is not None, f"row {i} ({row.abbrev}) not drawn"
        colors = c.colors(logo_width, y0, W - 1, y1)
        highlight = ACCENT if row.abbrev == favourite else WHITE
        assert colors <= {highlight, team_color(row.abbrev)}, (
            f"row {i} ({row.abbrev}) has unexpected colours: {colors}"
        )
        assert team_color(row.abbrev) in colors, f"row {i} ({row.abbrev}) not in its team colour"


def test_leaders_layout_labels_conference_and_fits_five_rows(update_snapshots):
    names = ["COL", "DAL", "NSH", "STL", "WPG"]
    rows = [standings_row(a, i, 60 - i) for i, a in enumerate(names, 1)]
    c = canvas()
    make_renderer().draw_conference_leaders(c, rows, "NSH")
    art = show("leaders, west, favourite present", c)
    assert not c.out_of_bounds
    label = c.lit(0, 0, 31, H - 1)
    assert label, "conference label missing"
    assert set(label.values()) == {WHITE}
    for i, row in enumerate(rows):
        y0 = i * STANDINGS_ROW_HEIGHT
        colors = c.colors(32, y0, W - 1, y0 + STANDINGS_ROW_HEIGHT - 1)
        assert team_color(row.abbrev) in colors
        assert colors <= {ACCENT if row.abbrev == "NSH" else WHITE, team_color(row.abbrev)}
    check_snapshot("leaders_west", art, update_snapshots)


WEST16 = [
    "WPG", "DAL", "VGK", "LAK", "COL", "NSH", "EDM", "MIN",
    "STL", "CGY", "VAN", "UTA", "ANA", "SEA", "CHI", "SJS",
]  # fmt: skip


def test_conference_scroll_is_a_pure_function_of_time():
    r = make_renderer()
    overflow = r.standings_scroll_range(16)
    assert overflow == 16 * STANDINGS_ROW_HEIGHT + 1 - H
    assert r.standings_scroll_range(5) == 0
    seconds = 20
    assert r.standings_scroll_px(16, 0, seconds) == 0
    assert r.standings_scroll_px(16, r.SCROLL_HOLD_SECONDS, seconds) == 0
    assert r.standings_scroll_px(16, seconds - r.SCROLL_HOLD_SECONDS, seconds) == overflow
    assert r.standings_scroll_px(16, seconds, seconds) == overflow
    steps = [r.standings_scroll_px(16, t / 10, seconds) for t in range(seconds * 10)]
    assert steps == sorted(steps), "scroll must never move back up"
    assert max(b - a for a, b in pairwise(steps)) <= 1, "smooth: one pixel at a time"
    assert r.standings_scroll_px(5, 5, seconds) == 0


def test_conference_scroll_never_runs_faster_than_readable():
    r = make_renderer()
    needed = r.standings_scroll_seconds(16, 8)
    assert needed > 8, "an 8s slot is too short for 16 teams"
    assert needed == 2 * r.SCROLL_HOLD_SECONDS + 65 / r.SCROLL_MAX_PX_PER_SECOND
    assert r.standings_scroll_seconds(16, 60) == 60, "a longer slot is kept (and scrolls slower)"
    assert r.standings_scroll_seconds(5, 8) == 8, "a table that fits has nothing to scroll"
    px_per_s = max(
        r.standings_scroll_px(16, (t + 1) / 10, needed) - r.standings_scroll_px(16, t / 10, needed)
        for t in range(int(needed * 10))
    )
    assert px_per_s <= 1  # per 0.1s: at most 10 px/s even with rounding, 5 on average


def test_conference_scroll_reaches_every_team(update_snapshots):
    rows = [standings_row(a, i, 90 - i) for i, a in enumerate(WEST16, 1)]
    r = make_renderer()
    overflow = r.standings_scroll_range(len(rows))
    seen: set[str] = set()
    for scroll in range(overflow + 1):
        c = canvas()
        r.draw_conference_leaders(c, rows, "NSH", scroll)
        for i, row in enumerate(rows):
            top = i * STANDINGS_ROW_HEIGHT - scroll
            if (
                top >= 0
                and top + STANDINGS_ROW_HEIGHT <= H
                and (
                    team_color(row.abbrev)
                    in c.colors(32, top, W - 1, top + STANDINGS_ROW_HEIGHT - 1)
                )
            ):
                seen.add(row.abbrev)
        assert c.lit(0, 0, 31, H - 1), "conference label scrolled away"
    assert seen == set(WEST16)
    bottom = canvas()
    r.draw_conference_leaders(bottom, rows, "NSH", overflow)
    check_snapshot(
        "leaders_west_scrolled_bottom",
        show("west, scrolled to the end", bottom),
        update_snapshots,
    )


def test_division_ranks_within_the_division_and_names_it(update_snapshots):
    names = ["WPG", "DAL", "NSH", "STL", "COL", "MIN", "UTA", "CHI"]
    rows = [
        dataclasses.replace(standings_row(a, i, 80 - i), division="C", division_sequence=i)
        for i, a in enumerate(names, 1)
    ]
    # Conference rank differs from division rank, so the wrong column would show.
    rows = [dataclasses.replace(r, conference_sequence=r.division_sequence + 3) for r in rows]
    r = make_renderer()
    c = canvas()
    r.draw_division(c, rows, "NSH")
    art = show("division, central", c)
    assert c.lit(0, 0, 31, H - 1), "division label missing"
    for i, row in enumerate(rows[:5]):
        top = i * STANDINGS_ROW_HEIGHT
        assert team_color(row.abbrev) in c.colors(32, top, W - 1, top + STANDINGS_ROW_HEIGHT - 1)
    overflow = r.standings_scroll_range(len(rows))
    assert 0 < overflow < 20
    bottom = canvas()
    r.draw_division(bottom, rows, "NSH", overflow)
    assert team_color("CHI") in bottom.colors(32, H - STANDINGS_ROW_HEIGHT - 2, W - 1, H - 1)
    check_snapshot("division_central", art, update_snapshots)


def _pixels_in_row(c: AsciiCanvas, y: int, x0: int = 32) -> set:
    return set(c.lit(x0, y, W - 1, y).values())


def test_playoff_line_sits_in_the_spacer_row_after_the_cut(update_snapshots):
    names = ["WPG", "DAL", "VGK", "LAK", "NSH"]
    rows = [standings_row(a, i, 60 - i) for i, a in enumerate(names, 1)]
    plain, lined = canvas(), canvas()
    r = make_renderer()
    r.draw_conference_leaders(plain, rows, "NSH")
    r.draw_conference_leaders(lined, rows, "NSH", cut=2)
    art = show("west, playoff line after 2nd", lined)
    line_y = 2 * STANDINGS_ROW_HEIGHT - 1
    assert not lined.out_of_bounds
    assert _pixels_in_row(lined, line_y) == {PLAYOFF_LINE}
    assert len(lined.lit(32, line_y, W - 1, line_y)) == W - 32
    # Only the spacer row differs: no text moved to make room for the line.
    assert {p for p in lined.pixels if lined.pixels[p] != plain.pixels.get(p)} == {
        (x, line_y) for x in range(32, W)
    }
    check_snapshot("playoff_line_west", art, update_snapshots)


def test_playoff_line_scrolls_with_the_table_and_is_absent_without_a_cut():
    rows = [standings_row(a, i, 90 - i) for i, a in enumerate(WEST16, 1)]
    r = make_renderer()
    c = canvas()
    r.draw_conference_leaders(c, rows, "NSH", 10, 4)
    assert _pixels_in_row(c, 4 * STANDINGS_ROW_HEIGHT - 1 - 10) == {PLAYOFF_LINE}
    off = canvas()
    r.draw_conference_leaders(off, rows, "NSH", 40, 2)  # line scrolled off the top
    assert PLAYOFF_LINE not in set(off.pixels.values())
    none = canvas()
    r.draw_conference_leaders(none, rows, "NSH")
    assert PLAYOFF_LINE not in set(none.pixels.values())


def test_wildcard_ranks_by_wildcard_position_and_names_itself(update_snapshots):
    names = ["MIN", "UTA", "STL", "CHI", "SEA"]
    rows = [
        dataclasses.replace(
            standings_row(a, i + 3, 70 - i), division_sequence=4, wildcard_sequence=i
        )
        for i, a in enumerate(names, 1)
    ]
    c = canvas()
    make_renderer().draw_wildcard(c, rows, "NSH", cut=2)
    art = show("wildcard, west", c)
    assert not c.out_of_bounds
    assert c.lit(0, 0, 31, H - 1), "WILD label missing"
    for i, row in enumerate(rows):
        top = i * STANDINGS_ROW_HEIGHT
        assert team_color(row.abbrev) in c.colors(32, top, W - 1, top + STANDINGS_ROW_HEIGHT - 1)
    assert _pixels_in_row(c, 2 * STANDINGS_ROW_HEIGHT - 1) == {PLAYOFF_LINE}
    check_snapshot("wildcard_west", art, update_snapshots)


def test_standings_logo_layout_favourite_centred(synthetic_logos, update_snapshots):
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_standings(c, FAVOURITE_WINDOW, "NSH")
    art = show("standings w/ logo, favourite centred (NSH 6th)", c)

    assert_standings_layout(c, FAVOURITE_WINDOW, "NSH", logo_width=LOGO)
    assert ACCENT in c.colors(LOGO, 2 * STANDINGS_ROW_HEIGHT, W - 1, 3 * STANDINGS_ROW_HEIGHT - 1)
    check_snapshot("standings_logo_favourite_centred", art, update_snapshots)


def test_standings_logo_layout_favourite_clamped_to_top(synthetic_logos, update_snapshots):
    window = [
        standings_row("NSH", 1, 50),
        standings_row("WPG", 2, 48),
        standings_row("DAL", 3, 46),
        standings_row("STL", 4, 44),
        standings_row("COL", 5, 42),
    ]
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_standings(c, window, "NSH")
    art = show("standings w/ logo, favourite 1st (extra rows below)", c)

    assert_standings_layout(c, window, "NSH", logo_width=LOGO)
    assert ACCENT in c.colors(LOGO, 0, W - 1, STANDINGS_ROW_HEIGHT - 1)
    check_snapshot("standings_logo_favourite_top", art, update_snapshots)


def test_standings_text_layout_no_logo_library(update_snapshots):
    """No ``LogoLibrary`` at all -- same fallback precedent as the game scene."""
    c = canvas()
    make_renderer().draw_standings(c, FAVOURITE_WINDOW, "NSH")
    art = show("standings, no logo library", c)

    assert_standings_layout(c, FAVOURITE_WINDOW, "NSH")
    check_snapshot("standings_text_fallback", art, update_snapshots)


def test_standings_missing_favourite_logo_falls_back_to_text(synthetic_logos, tmp_path):
    """A library that just doesn't have the favourite's crest: same fallback."""
    from PIL import Image

    without_nsh = tmp_path / "partial"
    without_nsh.mkdir()
    Image.open(synthetic_logos.path_for("SEA")).save(without_nsh / "SEA.png")
    c = canvas()
    make_renderer(logos=LogoLibrary([without_nsh])).draw_standings(c, FAVOURITE_WINDOW, "NSH")
    assert_standings_layout(c, FAVOURITE_WINDOW, "NSH")  # logo_width=0: the text layout's signature


def test_standings_layout_only_favourite_is_highlighted(synthetic_logos):
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_standings(c, FAVOURITE_WINDOW, "NSH")
    for i, row in enumerate(FAVOURITE_WINDOW):
        y0, y1 = i * STANDINGS_ROW_HEIGHT, i * STANDINGS_ROW_HEIGHT + STANDINGS_ROW_HEIGHT - 1
        colors = c.colors(LOGO, y0, W - 1, y1)
        if row.abbrev == "NSH":
            assert ACCENT in colors
        else:
            assert ACCENT not in colors


def test_standings_layout_no_favourite_uses_no_accent():
    """Shouldn't happen in practice, but nothing should crash or highlight wrongly."""
    c = canvas()
    make_renderer().draw_standings(c, FAVOURITE_WINDOW, "ZZZ")
    assert ACCENT not in c.colors()


def test_goal_scene_ignores_situation(games, synthetic_logos):
    """draw_goal never reads game.situation -- there is no room for a
    power-play band on the celebration screen."""
    game = games["live"]
    with_situation = dataclasses.replace(
        game,
        situation=Situation.from_api(
            {
                "awayTeam": {"strength": 4},
                "homeTeam": {"strength": 5, "situationDescriptions": ["PP"]},
                "timeRemaining": "1:23",
            }
        ),
    )
    c1, c2 = canvas(), canvas()
    r = make_renderer(logos=synthetic_logos)
    r.draw_goal(c1, game, "SEA")
    r.draw_goal(c2, with_situation, "SEA")
    assert c1.pixels == c2.pixels


# --------------------------------------------------------------------------
# goal detail (#122 phase 2): scorer + season goals, assister(s) + season assists
# --------------------------------------------------------------------------


def goal_event(
    team: str, scorer="F. FORSBERG", goals=12, assists=(), strength="ev", player_id=8480000
) -> GoalEvent:
    return GoalEvent(
        team_abbrev=team,
        scorer_name=scorer,
        scorer_goals_to_date=goals,
        scorer_player_id=player_id,
        assists=tuple(
            AssistDetail(name=n, assists_to_date=a, sweater_number=0) for n, a in assists
        ),
        strength=strength,
    )


def assert_goal_detail_layout(c: AsciiCanvas, left: int, right: int) -> None:
    assert not c.out_of_bounds, f"drew outside the panel at {c.out_of_bounds[:5]}"
    cx = (left + right) // 2

    name_box = c.bbox(left, 0, right - 1, 8)
    assert name_box is not None, "scorer name missing"
    assert abs(name_box.center_x - cx) <= 2, f"scorer name not centred: {name_box.center_x}"
    assert ACCENT in c.colors(left, 0, right - 1, 8), "scorer name should be amber"

    assert c.bbox(left, 12, right - 1, 16) is not None, "season goal total missing"
    assert c.colors(left, 12, right - 1, 16) == {WHITE}

    assist_region = c.lit(left, 18, right - 1, H - 1)
    assert assist_region, "assist line missing"
    assert set(assist_region.values()) == {SUBDUED}


@pytest.mark.parametrize(
    ("name", "assists"),
    [
        ("unassisted", ()),
        ("one_assist", (("J. SMITH", 5),)),
        ("two_assists", (("J. SMITH", 5), ("B. JOHNSON", 9))),
    ],
)
def test_logo_layout_goal_detail(games, synthetic_logos, name, assists, update_snapshots):
    game = games["live"]  # SEA 2 @ CGY 1
    event = goal_event(game.home.abbrev, assists=assists)
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_goal_detail(c, game, event)
    art = show(f"logos, goal detail ({name}): {event.scorer_name} #{event.scorer_goals_to_date}", c)

    assert_goal_detail_layout(c, MID_LEFT, MID_RIGHT)
    for x0, side in ((0, game.away), (MID_RIGHT, game.home)):
        logo_colors = c.colors(x0, 0, x0 + LOGO - 1, H - 1)
        assert team_color(side.abbrev) in logo_colors, f"{side.abbrev} logo"
    check_snapshot(f"logo_goal_detail_{name}", art, update_snapshots)


def test_text_layout_goal_detail(games, update_snapshots):
    game = games["live"]
    event = goal_event(game.home.abbrev, assists=(("J. SMITH", 5),))
    c = canvas()
    make_renderer().draw_goal_detail(c, game, event)
    art = show(f"text, goal detail: {event.scorer_name} #{event.scorer_goals_to_date}", c)

    assert_goal_detail_layout(c, 0, W)
    check_snapshot("text_goal_detail", art, update_snapshots)


def test_goal_detail_strength_badge_only_shown_when_not_even_strength(games, synthetic_logos):
    game = games["live"]
    ev = goal_event(game.home.abbrev, scorer="T. NOVAK", strength="ev")
    pp = goal_event(game.home.abbrev, scorer="T. NOVAK", strength="pp")
    r = make_renderer(logos=synthetic_logos)

    c_ev = canvas()
    r.draw_goal_detail(c_ev, game, ev)
    # Same scorer name in both cases -> the name's own pixels land in the
    # same place regardless of strength; the badge (if any) is to its right.
    name_box = c_ev.bbox(MID_LEFT, 0, MID_RIGHT - 1, 8)
    assert c_ev.colors(name_box.x1 + 1, 0, MID_RIGHT - 1, 8) == set(), "no badge at even strength"

    c_pp = canvas()
    r.draw_goal_detail(c_pp, game, pp)
    assert ACCENT in c_pp.colors(name_box.x1 + 1, 0, MID_RIGHT - 1, 8), "PP badge missing"


def test_goal_detail_falls_back_to_text_when_a_logo_is_missing(games, synthetic_logos, tmp_path):
    """Same fallback precedent as draw_game/draw_standings: a library missing
    just one side's crest still gets the text layout, not a crash."""
    from PIL import Image

    game = games["live"]
    event = goal_event(game.home.abbrev)
    without_home = tmp_path / "partial"
    without_home.mkdir()
    Image.open(synthetic_logos.path_for(game.away.abbrev)).save(
        without_home / f"{game.away.abbrev}.png"
    )
    c = canvas()
    make_renderer(logos=LogoLibrary([without_home])).draw_goal_detail(c, game, event)
    assert_goal_detail_layout(c, 0, W)  # full width: the text layout's signature


def test_goal_detail_reflects_the_actual_event(games, synthetic_logos):
    """A distinct scorer/assist must actually show up, not a stale one."""
    game = games["live"]
    c1 = canvas()
    make_renderer(logos=synthetic_logos).draw_goal_detail(
        c1, game, goal_event(game.home.abbrev, scorer="A. AHO", goals=30)
    )
    c2 = canvas()
    make_renderer(logos=synthetic_logos).draw_goal_detail(
        c2, game, goal_event(game.home.abbrev, scorer="J. TKACHUK", goals=2)
    )
    assert c1.pixels != c2.pixels


# --------------------------------------------------------------------------
# three stars (#156): title + one line per star, all on one frame
# --------------------------------------------------------------------------

# Rows each part of the frame owns: title, then star 1/2/3 (tiny face,
# baselines 6/14/22/30 in the renderer).
THREE_STARS_TITLE_ROWS = (0, 7)
THREE_STARS_LINE_ROWS = ((8, 15), (16, 23), (24, 31))


def a_star(rank: int, team: str, name: str, goals: int = 0, assists: int = 0, pos="C") -> Star:
    return Star(
        star=rank,
        player_id=8470000 + rank,
        team_abbrev=team,
        name=name,
        sweater_no=rank,
        position=pos,
        goals=goals,
        assists=assists,
        points=goals + assists,
    )


def three_stars_for(game: Game) -> tuple[Star, ...]:
    """Both teams represented, a multi-point skater, and a goalie with no skater stat."""
    return (
        a_star(1, game.home.abbrev, "N. Kadri", goals=2, assists=1),
        a_star(2, game.away.abbrev, "J. Eberle", goals=1),
        a_star(3, game.home.abbrev, "D. Vladar", pos="G"),
    )


def assert_three_stars_layout(c: AsciiCanvas, stars, left: int, right: int) -> None:
    assert not c.out_of_bounds, f"drew outside the panel at {c.out_of_bounds[:5]}"
    cx = (left + right) // 2
    top, bottom = THREE_STARS_TITLE_ROWS
    title = c.bbox(left, top, right - 1, bottom)
    assert title is not None, "title missing"
    assert abs(title.center_x - cx) <= 2, f"title not centred: {title.center_x}"
    assert c.colors(left, top, right - 1, bottom) == {ACCENT}

    for (y0, y1), s in zip(THREE_STARS_LINE_ROWS, stars, strict=False):
        line = c.bbox(left, y0, right - 1, y1)
        assert line is not None, f"star {s.star} line missing"
        assert line.x0 >= left and line.x1 < right, f"star {s.star} spills out of its column"
        # Rank leads the line, in amber.
        assert c.colors(left, y0, left + 4, y1) == {ACCENT}, f"star {s.star} rank"
        colors = c.colors(left, y0, right - 1, y1)
        assert team_color(s.team_abbrev) in colors, f"star {s.star} name not in team colour"
        has_stat = bool(s.goals or s.assists)
        assert (WHITE in colors) == has_stat, f"star {s.star} stat shown iff it has points"


@pytest.mark.parametrize("layout", ["logo", "text"])
def test_three_stars(games, synthetic_logos, layout, update_snapshots):
    game = games["live"]  # SEA @ CGY
    stars = three_stars_for(game)
    c = canvas()
    make_renderer(logos=synthetic_logos if layout == "logo" else None).draw_three_stars(
        c, game, stars
    )
    art = show(f"{layout}, three stars: {', '.join(s.name for s in stars)}", c)

    if layout == "logo":
        assert_three_stars_layout(c, stars, MID_LEFT, MID_RIGHT)
        for x0, side in ((0, game.away), (MID_RIGHT, game.home)):
            assert team_color(side.abbrev) in c.colors(x0, 0, x0 + LOGO - 1, H - 1)
    else:
        assert_three_stars_layout(c, stars, 0, W)
    check_snapshot(f"{layout}_three_stars", art, update_snapshots)


def test_three_stars_all_from_one_team_are_all_drawn(games):
    """Whoever the hockey named -- nothing filters stars to the favourite's side."""
    game = games["live"]
    stars = tuple(a_star(i, game.away.abbrev, f"P. Away{i}", goals=1) for i in (1, 2, 3))
    c = canvas()
    make_renderer().draw_three_stars(c, game, stars)
    assert_three_stars_layout(c, stars, 0, W)
    for y0, y1 in THREE_STARS_LINE_ROWS:
        assert team_color(game.home.abbrev) not in c.colors(0, y0, W - 1, y1)


def test_three_stars_long_name_falls_back_to_the_surname_between_logos(games, synthetic_logos):
    game = games["live"]
    long = a_star(1, game.home.abbrev, "R. Nugent-Hopkins", goals=1)
    r = make_renderer(logos=synthetic_logos)

    c = canvas()
    r.draw_three_stars(c, game, (long,))
    assert_three_stars_layout(c, (long,), MID_LEFT, MID_RIGHT)
    # The stat (white) keeps its own slot at the column's right edge: the
    # rank and name (everything else on the line) never run into it.
    y0, y1 = THREE_STARS_LINE_ROWS[0]
    line = {x: rgb for (x, y), rgb in c.lit(MID_LEFT, y0, MID_RIGHT - 1, y1).items()}
    others = [x for x, rgb in line.items() if rgb != WHITE]
    stat = [x for x, rgb in line.items() if rgb == WHITE]
    assert stat and max(others) < min(stat), "name overlaps the stat"

    tiny = r.fonts.tiny
    assert Renderer._fit_name(tiny, "N. Kadri", 40) == "N. Kadri", "fits: kept whole"
    assert Renderer._fit_name(tiny, "R. Nugent-Hopkins", 56) == "Nugent-Hopkins"
    assert Renderer._fit_name(tiny, "R. Nugent-Hopkins", 44) == "Nugent-H..."


def test_three_stars_stat_is_one_token():
    assert Renderer._star_stat(a_star(1, "NSH", "A", goals=2)) == "2G"
    assert Renderer._star_stat(a_star(1, "NSH", "A", assists=1)) == "1A"
    assert Renderer._star_stat(a_star(1, "NSH", "A", goals=2, assists=1)) == "3P"
    assert Renderer._star_stat(a_star(1, "NSH", "A", pos="G")) == ""


def test_three_stars_falls_back_to_text_when_a_logo_is_missing(games, synthetic_logos, tmp_path):
    from PIL import Image

    game = games["live"]
    stars = three_stars_for(game)
    without_home = tmp_path / "partial"
    without_home.mkdir()
    Image.open(synthetic_logos.path_for(game.away.abbrev)).save(
        without_home / f"{game.away.abbrev}.png"
    )
    c = canvas()
    make_renderer(logos=LogoLibrary([without_home])).draw_three_stars(c, game, stars)
    assert_three_stars_layout(c, stars, 0, W)  # full width: the text layout's signature


# --------------------------------------------------------------------------
# narrow panel: a single 64x32 (chain_length=1), not the default 128x32
# chain -- #38. Two full 32px logos would meet with zero room left for the
# score column, so each logo crops its centre-facing edge (Renderer.
# _logo_span) instead of shrinking. NARROW_VISIBLE mirrors that: half the
# full logo, the floor the renderer never crops past.
# --------------------------------------------------------------------------

NARROW_W = 64
NARROW_VISIBLE = LOGO // 2
NARROW_LEFT, NARROW_RIGHT = NARROW_VISIBLE, NARROW_W - NARROW_VISIBLE
NARROW_CENTRE = (NARROW_LEFT + NARROW_RIGHT) // 2


def make_narrow_renderer(logos: LogoLibrary | None = None) -> Renderer:
    return Renderer(
        graphics=graphics, fonts=FontSet(graphics), width=NARROW_W, height=H, tz=TZ, logos=logos
    )


def assert_narrow_logo_layout(c: AsciiCanvas, game: Game) -> None:
    assert not c.out_of_bounds, f"drew outside the panel at {c.out_of_bounds[:5]}"

    away_px = {xy for xy, rgb in c.pixels.items() if rgb == team_color(game.away.abbrev)}
    home_px = {xy for xy, rgb in c.pixels.items() if rgb == team_color(game.home.abbrev)}
    assert away_px, f"no logo drawn for {game.away.abbrev}"
    assert home_px, f"no logo drawn for {game.home.abbrev}"
    # The crop must actually hold: nothing of either logo may reach into the
    # column reserved for scores, unlike a full 32px logo at this width.
    assert max(x for x, _ in away_px) < NARROW_LEFT, "away logo bleeds past its cropped edge"
    assert min(x for x, _ in home_px) >= NARROW_RIGHT, "home logo bleeds past its cropped edge"

    away_box = c.bbox(NARROW_LEFT, 0, NARROW_CENTRE - 1, SCORE_BASELINE)
    home_box = c.bbox(NARROW_CENTRE, 0, NARROW_RIGHT - 1, SCORE_BASELINE)
    assert away_box is not None, f"no score drawn for {game.away.abbrev}"
    assert home_box is not None, f"no score drawn for {game.home.abbrev}"
    assert away_box.x1 < home_box.x0, "scores collide on a narrow panel"


def test_logo_layout_narrow_panel(games, synthetic_logos, update_snapshots):
    game = games["live"]  # SEA 2 @ CGY 1
    c = AsciiCanvas(NARROW_W, H)
    make_narrow_renderer(synthetic_logos).draw_game(c, game)
    art = show(
        f"narrow logos, live: {game.away.abbrev} {game.away.score} @ "
        f"{game.home.abbrev} {game.home.score}",
        c,
    )
    assert_narrow_logo_layout(c, game)
    box = c.bbox(NARROW_LEFT, STATUS_TOP, NARROW_RIGHT - 1, H - 1)
    assert box is not None, "status line missing"
    assert abs(box.center_x - (NARROW_CENTRE - 0.5)) <= 1, f"status not centred: {box.center_x}"
    check_snapshot("logo_narrow_live", art, update_snapshots)


def test_logo_layout_narrow_panel_two_digit_scores(
    big_score_game, synthetic_logos, update_snapshots
):
    """The tightest case: two-digit scores must still clear each other (#38)."""
    c = AsciiCanvas(NARROW_W, H)
    make_narrow_renderer(synthetic_logos).draw_game(c, big_score_game)
    art = show("narrow logos, big score: EDM 12 @ CGY 10", c)
    assert_narrow_logo_layout(c, big_score_game)
    check_snapshot("logo_narrow_big_score", art, update_snapshots)


def test_logo_layout_narrow_panel_goal(games, synthetic_logos, update_snapshots):
    game = games["live"]
    c = AsciiCanvas(NARROW_W, H)
    make_narrow_renderer(synthetic_logos).draw_goal(c, game, "SEA")
    art = show(f"narrow logos, SEA goal: {game.away.abbrev} {game.away.score}-{game.home.score}", c)

    assert not c.out_of_bounds
    assert team_color(game.away.abbrev) in c.colors(0, 0, NARROW_LEFT - 1, H - 1)
    assert team_color(game.home.abbrev) in c.colors(NARROW_RIGHT, 0, NARROW_W - 1, H - 1)
    assert c.colors(NARROW_LEFT, 0, NARROW_RIGHT - 1, RULE_Y) == {team_color("SEA")}
    goal_box = c.bbox(NARROW_LEFT, 0, NARROW_RIGHT - 1, RULE_Y - 1)
    assert goal_box is not None, "GOAL text missing"
    name_box = c.bbox(NARROW_LEFT, GOAL_BASELINE + 2, NARROW_RIGHT - 1, RULE_Y)
    assert name_box is not None and name_box.width <= NARROW_RIGHT - NARROW_LEFT, (
        "SEATTLE doesn't fit the 32px column: the abbreviation instead"
    )
    check_snapshot("logo_narrow_goal", art, update_snapshots)


def test_upcoming_logo_layout_narrow_panel(synthetic_logos, update_snapshots):
    c = AsciiCanvas(NARROW_W, H)
    make_narrow_renderer(synthetic_logos).draw_preview(c, UPCOMING, PUCK_DROP - timedelta(hours=9))
    art = show("narrow logos, preview: TONIGHT / 8:00P", c)

    assert not c.out_of_bounds
    away_px = {xy for xy, rgb in c.pixels.items() if rgb == team_color(UPCOMING.away.abbrev)}
    home_px = {xy for xy, rgb in c.pixels.items() if rgb == team_color(UPCOMING.home.abbrev)}
    assert away_px and max(x for x, _ in away_px) < NARROW_LEFT
    assert home_px and min(x for x, _ in home_px) >= NARROW_RIGHT
    top_box = c.bbox(NARROW_LEFT, 0, NARROW_RIGHT - 1, RULE_Y - 1)
    assert top_box is not None, "top line missing"
    check_snapshot("logo_narrow_preview", art, update_snapshots)


def test_matchup_logo_layout_narrow_panel(synthetic_logos, update_snapshots):
    c = AsciiCanvas(NARROW_W, H)
    make_narrow_renderer(synthetic_logos).draw_matchup(c, UPCOMING, SeasonSeriesRecord(2, 1))
    art = show("narrow logos, matchup: 2-1 / SERIES", c)

    assert not c.out_of_bounds
    away_px = {xy for xy, rgb in c.pixels.items() if rgb == team_color(UPCOMING.away.abbrev)}
    home_px = {xy for xy, rgb in c.pixels.items() if rgb == team_color(UPCOMING.home.abbrev)}
    assert away_px and max(x for x, _ in away_px) < NARROW_LEFT
    assert home_px and min(x for x, _ in home_px) >= NARROW_RIGHT
    tally_box = c.bbox(NARROW_LEFT, 0, NARROW_RIGHT - 1, RULE_Y - 1)
    assert tally_box is not None, "tally missing"
    caption = c.bbox(NARROW_LEFT, STATUS_TOP, NARROW_RIGHT - 1, H - 1)
    assert caption is not None, "caption missing"
    assert c.colors(NARROW_LEFT, STATUS_TOP, NARROW_RIGHT - 1, H - 1) == {SUBDUED}
    check_snapshot("logo_narrow_matchup", art, update_snapshots)


def test_matchup_text_layout_narrow_panel(update_snapshots):
    """The large face doesn't fit "TOR 2-1 MTL" in 64px; the small one does."""
    c = AsciiCanvas(NARROW_W, H)
    make_narrow_renderer().draw_matchup(c, UPCOMING, SeasonSeriesRecord(2, 1))
    art = show("narrow text, matchup: TOR 2-1 MTL / SEASON SERIES", c)

    assert not c.out_of_bounds
    top = c.colors(0, 0, NARROW_W - 1, RULE_Y - 1)
    assert {team_color("TOR"), team_color("MTL"), WHITE} <= top
    caption = c.bbox(0, STATUS_TOP, NARROW_W - 1, H - 1)
    assert caption is not None and abs(caption.center_x - (NARROW_W - 1) / 2) <= 1
    check_snapshot("text_narrow_matchup", art, update_snapshots)


def test_goal_detail_narrow_panel_stays_on_panel(games, synthetic_logos):
    """No dedicated crop guarantee for this scene's text the way _logo_span
    gives game/goal/preview (#38): a scorer/assister name has no fixed max
    length the way a score or "GOAL" does. This only promises no off-panel
    pixels on the narrowest supported panel, not zero visual overlap with
    the cropped logo art beside it for an unusually long name."""
    game = games["live"]
    event = goal_event(
        game.home.abbrev, scorer="F. FORSBERG", assists=(("B. JOHNSON", 9),), strength="pp"
    )
    c = AsciiCanvas(NARROW_W, H)
    make_narrow_renderer(synthetic_logos).draw_goal_detail(c, game, event)
    assert not c.out_of_bounds


def test_three_stars_narrow_panel_stays_in_the_middle_column(games, synthetic_logos):
    """At 64px the column between cropped logos is 32px: names shrink to a
    truncated surname, but nothing leaves the column or the panel (#38)."""
    game = games["live"]
    stars = three_stars_for(game)
    c = AsciiCanvas(NARROW_W, H)
    make_narrow_renderer(synthetic_logos).draw_three_stars(c, game, stars)
    assert not c.out_of_bounds
    for y0, y1 in THREE_STARS_LINE_ROWS:
        line = c.bbox(NARROW_LEFT, y0, NARROW_RIGHT - 1, y1)
        assert line is not None
        assert line.x0 >= NARROW_LEFT and line.x1 < NARROW_RIGHT


# --------------------------------------------------------------------------
# leaders: the favourite's top players (#201)
# --------------------------------------------------------------------------

LEADERS = TeamLeaders(
    goals=SkaterLine(1, "F. Forsberg", 14, 9, 23),
    points=SkaterLine(2, "R. Oreilly", 9, 17, 26),
    goalies=(
        GoalieLine(3, "J. Saros", 22, 13, 7, 2, 0.915),
        GoalieLine(4, "J. Wright", 9, 4, 3, 1, 0.902),
    ),
)


def assert_leaders_layout(c: AsciiCanvas, rows: int, *, logo_width: int = 0) -> None:
    assert not c.out_of_bounds, f"drew outside the panel at {c.out_of_bounds[:5]}"
    if logo_width:
        assert team_color("NSH") in c.colors(0, 0, logo_width - 1, H - 1), "favourite logo missing"
    assert c.bbox(logo_width, 0, W - 1, 5) is not None, "title missing"
    for i in range(1, rows + 1):
        y0 = i * STANDINGS_ROW_HEIGHT
        band = c.bbox(logo_width, y0, W - 1, y0 + STANDINGS_ROW_HEIGHT - 1)
        assert band is not None, f"row {i} not drawn"
    assert c.bbox(logo_width, (rows + 1) * STANDINGS_ROW_HEIGHT, W - 1, H - 1) is None


def test_leaders_logo_layout(synthetic_logos):
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_leaders(c, LEADERS, "NSH")
    show("leaders w/ logo", c)
    assert_leaders_layout(c, 4, logo_width=LOGO)


def test_leaders_text_layout_no_logo_library():
    c = canvas()
    make_renderer().draw_leaders(c, LEADERS, "NSH")
    show("leaders, no logo library", c)
    assert_leaders_layout(c, 4)


def test_leaders_missing_rows_close_up(synthetic_logos):
    c = canvas()
    only_goalie = TeamLeaders(goals=None, points=None, goalies=LEADERS.goalies[:1])
    make_renderer(logos=synthetic_logos).draw_leaders(c, only_goalie, "NSH")
    assert_leaders_layout(c, 1, logo_width=LOGO)


def test_leaders_long_name_never_leaves_the_panel(synthetic_logos):
    c = canvas()
    long = TeamLeaders(
        goals=SkaterLine(1, "A. Wolfeschlegelsteinhausen", 10, 0, 10),
        points=None,
        goalies=(),
    )
    make_renderer(logos=synthetic_logos).draw_leaders(c, long, "NSH")
    assert not c.out_of_bounds


# --------------------------------------------------------------------------
# holiday overlay (#237)
# --------------------------------------------------------------------------


def bbox_of(c: AsciiCanvas, rgb: tuple[int, int, int]) -> BBox:
    xs = [x for (x, _), v in c.pixels.items() if v == rgb]
    ys = [y for (_, y), v in c.pixels.items() if v == rgb]
    return BBox(min(xs), min(ys), max(xs), max(ys))


def draw_halloween(
    c: AsciiCanvas,
    kind: str,
    flyby_at: float | None,
    holiday: str = "halloween",
    day=None,
) -> bool:
    from scoreboard.display.holiday import HOLIDAYS, HolidayOverlay

    overlay = HolidayOverlay()
    if flyby_at is not None:
        overlay.start_flyby(0.0)
    return overlay.draw(
        c,
        scene_kind=kind,
        holiday=HOLIDAYS[holiday],
        now=flyby_at or 0.0,
        width=W,
        height=H,
        min_gap_seconds=600,
        max_gap_seconds=600,
        day=day,
    )


def test_halloween_ghost_over_live_game(games, synthetic_logos, update_snapshots):
    from scoreboard.display.holiday import GHOST_BODY, GHOST_HEIGHT

    game = games["live"]
    plain = canvas()
    make_renderer(synthetic_logos).draw_game(plain, game)
    c = canvas()
    make_renderer(synthetic_logos).draw_game(c, game)
    # 3s in: mid-panel, right over the score column.
    assert draw_halloween(c, "game", flyby_at=3.0)
    art = show("halloween ghost over live game", c)

    assert not c.out_of_bounds
    ghost = bbox_of(c, GHOST_BODY)
    assert ghost.height == GHOST_HEIGHT
    assert MID_LEFT < ghost.center_x < MID_RIGHT
    # Everything outside the ghost's box is the untouched game scene.
    outside = {
        p: rgb
        for p, rgb in plain.pixels.items()
        if not (ghost.x0 <= p[0] <= ghost.x1 and ghost.y0 <= p[1] <= ghost.y1)
    }
    assert all(c.pixels.get(p) == rgb for p, rgb in outside.items())
    check_snapshot("holiday_halloween_ghost", art, update_snapshots)


def test_halloween_pumpkins_frame_the_clock(update_snapshots):
    from scoreboard.display.holiday import PUMPKIN

    now = datetime(2026, 10, 10, 23, 5, tzinfo=UTC)
    plain = canvas()
    make_renderer().draw_clock(plain, now)
    c = canvas()
    make_renderer().draw_clock(c, now)
    assert draw_halloween(c, "clock", flyby_at=None) is False
    art = show("halloween pumpkins, clock", c)

    assert not c.out_of_bounds
    text = plain.bbox()
    pumpkins = bbox_of(c, PUMPKIN)
    assert pumpkins.x0 < text.x0 and pumpkins.x1 > text.x1, "one either side of the text"
    assert c.lit(text.x0, 0, text.x1, H - 1) == plain.pixels, "the clock itself untouched"
    check_snapshot("holiday_halloween_clock", art, update_snapshots)


def test_thanksgiving_turkey_over_live_game(games, synthetic_logos, update_snapshots):
    from scoreboard.display.holiday import TURKEY, TURKEY_BODY

    game = games["live"]
    plain = canvas()
    make_renderer(synthetic_logos).draw_game(plain, game)
    c = canvas()
    make_renderer(synthetic_logos).draw_game(c, game)
    # 4.6s in at 14px/s: mid-panel, walking across the status line.
    assert draw_halloween(c, "game", flyby_at=4.6, holiday="thanksgiving")
    art = show("thanksgiving turkey over live game", c)

    assert not c.out_of_bounds
    body = bbox_of(c, TURKEY_BODY)
    assert MID_LEFT < body.center_x < MID_RIGHT
    turkey_top = H - TURKEY.height
    # Above the turkey's rows, the game scene is untouched: score and SOG intact.
    above = {p: rgb for p, rgb in plain.pixels.items() if p[1] < turkey_top}
    assert c.lit(0, 0, W - 1, turkey_top - 1) == above
    check_snapshot("holiday_thanksgiving_turkey", art, update_snapshots)


def test_thanksgiving_leaves_frame_the_clock(update_snapshots):
    from scoreboard.display.holiday import LEAF_GOLD, MAPLE

    now = datetime(2026, 11, 21, 23, 5, tzinfo=UTC)
    plain = canvas()
    make_renderer().draw_clock(plain, now)
    c = canvas()
    make_renderer().draw_clock(c, now)
    assert draw_halloween(c, "clock", flyby_at=None, holiday="thanksgiving") is False
    art = show("thanksgiving leaves, clock", c)

    assert not c.out_of_bounds
    text = plain.bbox()
    assert bbox_of(c, MAPLE).x1 < text.x0, "maple leaf left of the text"
    assert bbox_of(c, LEAF_GOLD).x0 > text.x1, "gold leaf right of the text"
    assert c.lit(text.x0, 0, text.x1, H - 1) == plain.pixels, "the clock itself untouched"
    check_snapshot("holiday_thanksgiving_clock", art, update_snapshots)


def test_christmas_santa_and_presents_over_live_game(games, synthetic_logos, update_snapshots):
    from scoreboard.display.holiday import SANTA, SANTA_RED

    game = games["live"]
    plain = canvas()
    make_renderer(synthetic_logos).draw_game(plain, game)
    c = canvas()
    make_renderer(synthetic_logos).draw_game(c, game)
    # 6.4s in at 14px/s: three presents dropped, Santa past the middle.
    assert draw_halloween(c, "game", flyby_at=6.4, holiday="christmas")
    art = show("christmas santa over live game", c)

    assert not c.out_of_bounds
    assert bbox_of(c, SANTA_RED).x0 < MID_RIGHT
    top = H - SANTA.height
    above = {p: rgb for p, rgb in plain.pixels.items() if p[1] < top}
    assert c.lit(0, 0, W - 1, top - 1) == above, "score and SOG untouched"
    check_snapshot("holiday_christmas_santa", art, update_snapshots)


def test_christmas_presents_and_snow_frame_the_clock(update_snapshots):
    from scoreboard.display.holiday import SNOW

    now = datetime(2026, 12, 12, 23, 5, tzinfo=UTC)
    plain = canvas()
    make_renderer().draw_clock(plain, now)
    c = canvas()
    make_renderer().draw_clock(c, now)
    assert draw_halloween(c, "clock", flyby_at=None, holiday="christmas") is False
    art = show("christmas presents and snow, clock", c)

    assert not c.out_of_bounds
    text = plain.bbox()
    assert all(not (text.x0 <= x <= text.x1) for (x, _), rgb in c.pixels.items() if rgb == SNOW)
    assert c.lit(text.x0, 0, text.x1, H - 1) == plain.pixels, "the clock itself untouched"
    check_snapshot("holiday_christmas_clock", art, update_snapshots)


def test_new_year_fireworks_over_live_game(games, synthetic_logos, update_snapshots):
    game = games["live"]
    c = canvas()
    make_renderer(synthetic_logos).draw_game(c, game)
    # 2.3s in: one rocket mid-burst, one just bursting, one still climbing.
    assert draw_halloween(c, "game", flyby_at=2.3, holiday="new_year")
    art = show("new year fireworks over live game", c)

    assert not c.out_of_bounds
    check_snapshot("holiday_new_year_fireworks", art, update_snapshots)


def test_new_year_champagne_and_confetti_frame_the_clock(update_snapshots):
    from scoreboard.display.holiday import CHAMPAGNE, CONFETTI

    now = datetime(2026, 12, 31, 23, 5, tzinfo=UTC)
    plain = canvas()
    make_renderer().draw_clock(plain, now)
    c = canvas()
    make_renderer().draw_clock(c, now)
    assert draw_halloween(c, "clock", flyby_at=None, holiday="new_year") is False
    art = show("new year champagne and confetti, clock", c)

    assert not c.out_of_bounds
    text = plain.bbox()
    glass = [x for (x, _), rgb in c.pixels.items() if rgb == CHAMPAGNE]
    assert min(glass) < text.x0 and max(glass) > text.x1, "a flute either side"
    assert all(not (text.x0 <= x <= text.x1) for (x, _), rgb in c.pixels.items() if rgb in CONFETTI)
    assert c.lit(text.x0, 0, text.x1, H - 1) == plain.pixels, "the clock itself untouched"
    check_snapshot("holiday_new_year_clock", art, update_snapshots)


def test_valentines_heart_over_live_game(games, synthetic_logos, update_snapshots):
    from scoreboard.display.holiday import HEART_RED

    game = games["live"]
    c = canvas()
    make_renderer(synthetic_logos).draw_game(c, game)
    # 3.7s in at 18px/s: in the score column.
    assert draw_halloween(c, "game", flyby_at=3.7, holiday="valentines")
    art = show("valentines heart over live game", c)

    assert not c.out_of_bounds
    assert MID_LEFT < bbox_of(c, HEART_RED).center_x < MID_RIGHT
    check_snapshot("holiday_valentines_heart", art, update_snapshots)


def test_valentines_hearts_frame_the_clock(update_snapshots):
    from scoreboard.display.holiday import HEART_PINK, HEART_RED

    now = datetime(2027, 2, 14, 1, 5, tzinfo=UTC)
    plain = canvas()
    make_renderer().draw_clock(plain, now)
    c = canvas()
    make_renderer().draw_clock(c, now)
    assert draw_halloween(c, "clock", flyby_at=None, holiday="valentines") is False
    art = show("valentines hearts, clock", c)

    assert not c.out_of_bounds
    text = plain.bbox()
    assert bbox_of(c, HEART_RED).x1 < text.x0, "red heart left of the text"
    assert bbox_of(c, HEART_PINK).x0 > text.x1, "pink heart right of the text"
    assert c.lit(text.x0, 0, text.x1, H - 1) == plain.pixels, "the clock itself untouched"
    check_snapshot("holiday_valentines_clock", art, update_snapshots)


def test_groundhog_sees_his_shadow_over_live_game(games, synthetic_logos, update_snapshots):
    from datetime import date

    from scoreboard.display.holiday import GROUNDHOG, GROUNDHOG_SHADOW

    game = games["live"]
    c = canvas()
    make_renderer(synthetic_logos).draw_game(c, game)
    # 2027 is a shadow year; 3.3s in he's up and has just seen it.
    assert draw_halloween(c, "game", flyby_at=3.3, holiday="groundhog", day=date(2027, 2, 2))
    art = show("groundhog sees his shadow over live game", c)

    assert not c.out_of_bounds
    shadow = bbox_of(c, GROUNDHOG_SHADOW)
    assert MID_LEFT < shadow.center_x < MID_RIGHT
    assert shadow.y1 < H - len(GROUNDHOG.mound), "the shadow stands on the ground"
    check_snapshot("holiday_groundhog_shadow", art, update_snapshots)


@pytest.mark.parametrize(("year", "name"), [(2027, "sun"), (2026, "cloud")])
def test_groundhog_burrow_and_verdict_frame_the_clock(year, name, update_snapshots):
    from datetime import date

    now = datetime(year, 2, 2, 23, 5, tzinfo=UTC)
    plain = canvas()
    make_renderer().draw_clock(plain, now)
    c = canvas()
    make_renderer().draw_clock(c, now)
    assert not draw_halloween(c, "clock", flyby_at=None, holiday="groundhog", day=date(year, 2, 2))
    art = show(f"groundhog burrow and {name}, clock", c)

    assert not c.out_of_bounds
    text = plain.bbox()
    assert c.lit(text.x0, 0, text.x1, H - 1) == plain.pixels, "the clock itself untouched"
    check_snapshot(f"holiday_groundhog_clock_{name}", art, update_snapshots)


def test_st_patricks_leprechaun_over_live_game(games, synthetic_logos, update_snapshots):
    from scoreboard.display.holiday import LEP_BEARD, LEPRECHAUN

    game = games["live"]
    c = canvas()
    make_renderer(synthetic_logos).draw_game(c, game)
    # 4.6s in at 14px/s: mid-panel, the coins behind him collected.
    assert draw_halloween(c, "game", flyby_at=4.6, holiday="st_patricks")
    art = show("st patricks leprechaun over live game", c)

    assert not c.out_of_bounds
    assert MID_LEFT < bbox_of(c, LEP_BEARD).center_x < MID_RIGHT
    top = H - LEPRECHAUN.height
    plain = canvas()
    make_renderer(synthetic_logos).draw_game(plain, game)
    above = {p: rgb for p, rgb in plain.pixels.items() if p[1] < top}
    assert c.lit(0, 0, W - 1, top - 1) == above, "score untouched above him"
    check_snapshot("holiday_st_patricks_leprechaun", art, update_snapshots)


def test_st_patricks_shamrocks_frame_the_clock(update_snapshots):
    from scoreboard.display.holiday import SHAMROCK

    now = datetime(2027, 3, 17, 23, 5, tzinfo=UTC)
    plain = canvas()
    make_renderer().draw_clock(plain, now)
    c = canvas()
    make_renderer().draw_clock(c, now)
    assert draw_halloween(c, "clock", flyby_at=None, holiday="st_patricks") is False
    art = show("st patricks shamrocks, clock", c)

    assert not c.out_of_bounds
    text = plain.bbox()
    leaves = [x for (x, _), rgb in c.pixels.items() if rgb == SHAMROCK]
    assert min(leaves) < text.x0 and max(leaves) > text.x1, "one either side"
    assert c.lit(text.x0, 0, text.x1, H - 1) == plain.pixels, "the clock itself untouched"
    check_snapshot("holiday_st_patricks_clock", art, update_snapshots)


def test_easter_bunny_over_live_game(games, synthetic_logos, update_snapshots):
    from scoreboard.display.holiday import BUNNY, BUNNY_FUR

    game = games["live"]
    plain = canvas()
    make_renderer(synthetic_logos).draw_game(plain, game)
    c = canvas()
    make_renderer(synthetic_logos).draw_game(c, game)
    # 3.3s in at 18px/s: mid-panel, mid-hop.
    assert draw_halloween(c, "game", flyby_at=3.3, holiday="easter")
    art = show("easter bunny over live game", c)

    assert not c.out_of_bounds
    assert MID_LEFT < bbox_of(c, BUNNY_FUR).center_x < MID_RIGHT
    top = H - BUNNY.height - BUNNY.hop_pixels
    above = {p: rgb for p, rgb in plain.pixels.items() if p[1] < top}
    assert c.lit(0, 0, W - 1, top - 1) == above, "the score untouched, even at the top of a hop"
    check_snapshot("holiday_easter_bunny", art, update_snapshots)


def test_easter_eggs_frame_the_clock(update_snapshots):
    now = datetime(2027, 3, 27, 23, 5, tzinfo=UTC)
    plain = canvas()
    make_renderer().draw_clock(plain, now)
    c = canvas()
    make_renderer().draw_clock(c, now)
    assert draw_halloween(c, "clock", flyby_at=None, holiday="easter") is False
    art = show("easter eggs, clock", c)

    assert not c.out_of_bounds
    text = plain.bbox()
    assert c.lit(text.x0, 0, text.x1, H - 1) == plain.pixels, "the clock itself untouched"
    check_snapshot("holiday_easter_clock", art, update_snapshots)


@pytest.mark.parametrize("name", ["july_4th", "canada_day"])
def test_flag_holidays_fireworks_and_flags_over_the_clock(name, update_snapshots):
    # July is the off-season: the clock is where these are actually seen.
    now = datetime(2027, 7, 5, 2, 30, tzinfo=UTC)
    plain = canvas()
    make_renderer().draw_clock(plain, now)
    c = canvas()
    make_renderer().draw_clock(c, now)
    assert draw_halloween(c, "clock", flyby_at=2.3, holiday=name)
    art = show(f"{name} fireworks and flags, clock", c)

    assert not c.out_of_bounds
    check_snapshot(f"holiday_{name}_clock", art, update_snapshots)


@pytest.mark.parametrize(("day", "name"), [(13, "countdown"), (25, "merry")])
def test_christmas_tree_screen(day, name, update_snapshots):
    from scoreboard.display.holiday import TREE_GREEN, TREE_WIDTH

    c = canvas()
    make_renderer().draw_christmas_tree(c, datetime(2026, 12, day, 23, 0, tzinfo=UTC), "NSH")
    art = show(f"christmas tree screen, Dec {day}", c)

    assert not c.out_of_bounds
    tree = bbox_of(c, TREE_GREEN)
    assert tree.x1 < TREE_WIDTH + 4, "the tree on the left"
    text = c.bbox(TREE_WIDTH + 6, 0)
    assert text is not None, "the countdown on the right"
    assert team_color("NSH") in c.colors(TREE_WIDTH + 6, 0), "top line in team colour"
    assert team_color("NSH") in c.colors(0, 0, TREE_WIDTH + 3), "ornaments in team colour"
    check_snapshot(f"christmas_tree_{name}", art, update_snapshots)


def test_christmas_tree_quote_replaces_the_countdown():
    from scoreboard.display.holiday import TREE_QUOTE, TREE_WIDTH

    when = datetime(2026, 12, 13, 23, 0, tzinfo=UTC)
    plain = canvas()
    make_renderer().draw_christmas_tree(plain, when, "NSH")
    c = canvas()
    make_renderer().draw_christmas_tree(c, when, "NSH", ("quote", 1.0))
    show("christmas tree screen, quote", c)

    assert not c.out_of_bounds
    assert TREE_QUOTE == ("VERY FULL,", "LOTS OF SAP")
    # The tree is untouched; only the words change, and they stay beside it.
    assert c.lit(0, 0, TREE_WIDTH + 3, H - 1) == plain.lit(0, 0, TREE_WIDTH + 3, H - 1)
    assert c.lit(TREE_WIDTH + 6, 0, W - 1, H - 1) != plain.lit(TREE_WIDTH + 6, 0, W - 1, H - 1)
    text = c.bbox(TREE_WIDTH + 6, 0)
    assert text is not None and text.x1 <= W - 1
    assert team_color("NSH") in c.colors(TREE_WIDTH + 6, 0), "top line in team colour"


@pytest.mark.parametrize(("age", "name"), [(0.4, "rising"), (2.0, "left"), (3.2, "right")])
def test_christmas_tree_squirrel(age, name):
    from scoreboard.display.holiday import SQUIRREL_BELLY, TREE_WIDTH

    when = datetime(2026, 12, 13, 23, 0, tzinfo=UTC)
    plain = canvas()
    make_renderer().draw_christmas_tree(plain, when, "NSH")
    c = canvas()
    make_renderer().draw_christmas_tree(c, when, "NSH", ("squirrel", age))
    show(f"christmas tree screen, squirrel {name}", c)

    assert not c.out_of_bounds
    assert c.lit(TREE_WIDTH + 6, 0, W - 1, H - 1) == plain.lit(TREE_WIDTH + 6, 0, W - 1, H - 1), (
        "the countdown is untouched"
    )
    assert c.pixels != plain.pixels, "a squirrel is out"
    if name != "rising":
        assert SQUIRREL_BELLY in c.colors(0, 0, TREE_WIDTH + 3)


def test_christmas_tree_squirrel_is_gone_before_and_after_its_script():
    when = datetime(2026, 12, 13, 23, 0, tzinfo=UTC)
    plain = canvas()
    make_renderer().draw_christmas_tree(plain, when, "NSH")
    for age in (0.0, 5.0, 9.0):
        c = canvas()
        make_renderer().draw_christmas_tree(c, when, "NSH", ("squirrel", age))
        assert c.pixels == plain.pixels, age


@pytest.mark.parametrize(
    ("age", "name"),
    [(0.6, "spark"), (2.0, "climbing"), (4.5, "fireball"), (7.2, "dying"), (9.0, "bare")],
)
def test_christmas_tree_fire(age, name):
    from scoreboard.display.holiday import TREE_GREEN, TREE_WIDTH

    when = datetime(2026, 12, 13, 23, 0, tzinfo=UTC)
    plain = canvas()
    make_renderer().draw_christmas_tree(plain, when, "NSH")
    c = canvas()
    make_renderer().draw_christmas_tree(c, when, "NSH", ("fire", age))
    show(f"christmas tree screen, fire {name}", c)

    assert not c.out_of_bounds
    right = (TREE_WIDTH + 6, 0, W - 1, H - 1)
    assert c.lit(*right) == plain.lit(*right), "the countdown is untouched"
    tree = plain.bbox(0, 0, TREE_WIDTH + 3)
    burning = c.bbox(0, 0, TREE_WIDTH + 3)
    assert burning is not None and tree is not None
    assert burning.x0 >= tree.x0 and burning.x1 <= tree.x1, "never wider than the tree"
    assert burning.y0 >= tree.y0 and burning.y1 <= tree.y1, "never taller than the tree"
    if name in ("fireball", "dying", "bare"):
        assert TREE_GREEN not in c.colors(0, 0, TREE_WIDTH + 3), "no needles left"
    if name == "bare":
        assert len(c.colors(0, 0, TREE_WIDTH + 3)) <= 4, "just the burnt browns and an ember"


def test_christmas_tree_fire_grows_back_to_the_plain_tree():
    from scoreboard.display.holiday import FIRE_SECONDS

    when = datetime(2026, 12, 13, 23, 0, tzinfo=UTC)
    plain = canvas()
    make_renderer().draw_christmas_tree(plain, when, "NSH")
    c = canvas()
    make_renderer().draw_christmas_tree(c, when, "NSH", ("fire", FIRE_SECONDS))
    assert c.pixels == plain.pixels, "past its script the egg draws nothing of its own"


THANKSGIVING_DAY = datetime(2026, 11, 19, 23, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "age", [0.3, 0.9, 1.5, 2.0, 2.6, 3.0, 3.6, 5.0, 6.5, 7.9], ids=lambda a: f"{a}s"
)
def test_thanksgiving_turkey_run_stays_on_the_panel(age):
    c = canvas()
    make_renderer().draw_thanksgiving(c, THANKSGIVING_DAY, "NSH", ("turkey", age))
    show(f"thanksgiving screen, turkey run {age}s", c)

    assert not c.out_of_bounds


def test_thanksgiving_turkey_leaves_the_panel_and_comes_back():
    from scoreboard.display.holiday import THANKSGIVING_TURKEY, TURKEY_FACING_RIGHT

    plain = canvas()
    make_renderer().draw_thanksgiving(plain, THANKSGIVING_DAY, "NSH")
    gone = canvas()
    make_renderer().draw_thanksgiving(gone, THANKSGIVING_DAY, "NSH", ("turkey", 3.0))
    from scoreboard.display.holiday import TURKEY_BODY

    assert TURKEY_BODY in plain.colors(0, 0, 31), "the plain screen has the turkey on its spot"
    assert TURKEY_BODY not in gone.colors(0, 0, 31), (
        "the spot it left has no turkey (feathers fall)"
    )
    # Facing right as it bolts, left as it wanders back.
    assert THANKSGIVING_TURKEY[0] != TURKEY_FACING_RIGHT[0]


def test_thanksgiving_turkey_run_messes_up_the_lettering_then_heals_it():
    from scoreboard.display.holiday import TURKEY_SCREEN_WIDTH

    text = (TURKEY_SCREEN_WIDTH + 6, 0, W - 1, H - 1)
    plain = canvas()
    make_renderer().draw_thanksgiving(plain, THANKSGIVING_DAY, "NSH")
    messy = canvas()
    make_renderer().draw_thanksgiving(messy, THANKSGIVING_DAY, "NSH", ("turkey", 2.8))
    healed = canvas()
    make_renderer().draw_thanksgiving(healed, THANKSGIVING_DAY, "NSH", ("turkey", 7.5))

    assert messy.lit(*text) != plain.lit(*text), "the words are knocked about"
    assert len(messy.lit(*text)) < len(plain.lit(*text)), "and some of it is blanked out"
    assert healed.pixels == plain.pixels, "back on its spot, the lettering whole again"


def test_thanksgiving_turkey_run_is_gone_past_its_script():
    from scoreboard.display.holiday import TURKEY_RUN_SECONDS

    plain = canvas()
    make_renderer().draw_thanksgiving(plain, THANKSGIVING_DAY, "NSH")
    after = canvas()
    make_renderer().draw_thanksgiving(
        after, THANKSGIVING_DAY, "NSH", ("turkey", TURKEY_RUN_SECONDS)
    )
    assert after.pixels == plain.pixels


def test_thanksgiving_turkey_run_is_skipped_where_the_countdown_does_not_fit():
    r = Renderer(graphics=graphics, fonts=FontSet(graphics), width=64, height=H, tz=TZ, logos=None)
    plain, run = AsciiCanvas(64, H), AsciiCanvas(64, H)
    r.draw_thanksgiving(plain, THANKSGIVING_DAY, "NSH")
    r.draw_thanksgiving(run, THANKSGIVING_DAY, "NSH", ("turkey", 1.5))
    assert run.pixels == plain.pixels and not run.out_of_bounds


REAL_THANKSGIVING = datetime(2026, 11, 26, 23, 0, tzinfo=UTC)  # the 4th Thursday


def test_thanksgiving_day_draws_a_steaming_roast_not_the_walking_turkey():
    """#626: on the day itself the bird is dinner."""
    from scoreboard.display.holiday import (
        ROAST_FRAMES,
        ROAST_PALETTE,
        TURKEY_BODY,
        TURKEY_SCREEN_HEIGHT,
        TURKEY_SCREEN_WIDTH,
    )

    assert ROAST_FRAMES[0] != ROAST_FRAMES[1], "the steam moves"
    assert {len(f) for f in ROAST_FRAMES} == {TURKEY_SCREEN_HEIGHT}
    assert {len(row) for f in ROAST_FRAMES for row in f} == {TURKEY_SCREEN_WIDTH}, "same slot"

    day, week_before = canvas(), canvas()
    make_renderer().draw_thanksgiving(day, REAL_THANKSGIVING, "NSH")
    make_renderer().draw_thanksgiving(week_before, THANKSGIVING_DAY, "NSH")

    assert not day.out_of_bounds
    left = day.colors(0, 0, TURKEY_SCREEN_WIDTH + 3)
    assert ROAST_PALETTE["G"] in left, "the roast is on the spot the turkey had"
    assert TURKEY_BODY not in left, "and the walking turkey is gone"
    assert ROAST_PALETTE["G"] not in week_before.colors(0, 0, TURKEY_SCREEN_WIDTH + 3)
    assert ROAST_PALETTE["R"] in left, "one stray feather drifts down beside the steam"


def test_thanksgiving_roast_steams_at_two_frames_per_second():
    first, second = canvas(), canvas()
    make_renderer().draw_thanksgiving(first, REAL_THANKSGIVING, "NSH")
    make_renderer().draw_thanksgiving(second, REAL_THANKSGIVING + timedelta(seconds=0.5), "NSH")
    assert first.pixels != second.pixels and not second.out_of_bounds


def test_thanksgiving_day_has_no_turkey_run():
    plain, run = canvas(), canvas()
    make_renderer().draw_thanksgiving(plain, REAL_THANKSGIVING, "NSH")
    make_renderer().draw_thanksgiving(run, REAL_THANKSGIVING, "NSH", ("turkey", 1.5))
    assert run.pixels == plain.pixels, "the roast does not bolt"


def test_thanksgiving_roast_on_a_single_panel_is_just_the_roast_centred():
    from scoreboard.display.holiday import ROAST_PALETTE

    r = Renderer(graphics=graphics, fonts=FontSet(graphics), width=64, height=H, tz=TZ, logos=None)
    c = AsciiCanvas(64, H)
    r.draw_thanksgiving(c, REAL_THANKSGIVING, "NSH")
    assert ROAST_PALETTE["G"] in c.colors() and not c.out_of_bounds


def test_christmas_tree_quote_is_skipped_where_the_countdown_does_not_fit():
    # A single 64px panel shows just the tree; the quote must not squeeze in beside it.
    when = datetime(2026, 12, 13, 23, 0, tzinfo=UTC)
    r = Renderer(graphics=graphics, fonts=FontSet(graphics), width=64, height=H, tz=TZ, logos=None)
    plain, quoted = AsciiCanvas(64, H), AsciiCanvas(64, H)
    r.draw_christmas_tree(plain, when, "NSH")
    r.draw_christmas_tree(quoted, when, "NSH", ("quote", 1.0))
    assert quoted.pixels == plain.pixels and not quoted.out_of_bounds


@pytest.mark.parametrize(("day", "name"), [(19, "countdown"), (26, "happy")])
def test_thanksgiving_screen(day, name, update_snapshots):
    from scoreboard.display.holiday import (
        FEATHER_ORANGE,
        THANKSGIVING_TEXT,
        TURKEY_SCREEN_WIDTH,
    )

    c = canvas()
    make_renderer().draw_thanksgiving(c, datetime(2026, 11, day, 23, 0, tzinfo=UTC), "NSH")
    art = show(f"thanksgiving screen, Nov {day}", c)

    assert not c.out_of_bounds
    assert THANKSGIVING_TEXT == FEATHER_ORANGE
    turkey = c.bbox(0, 0, TURKEY_SCREEN_WIDTH + 3)
    assert turkey is not None and turkey.x1 < TURKEY_SCREEN_WIDTH + 4, "the turkey on the left"
    text = c.bbox(TURKEY_SCREEN_WIDTH + 6, 0)
    assert text is not None, "the countdown on the right"
    assert text.x1 <= W - 1, "the longest line (TO THANKSGIVING) fits beside the turkey"
    assert team_color("NSH") in c.colors(TURKEY_SCREEN_WIDTH + 6, 0), "top line in team colour"
    check_snapshot(f"thanksgiving_{name}", art, update_snapshots)


def test_thanksgiving_screen_turkey_steps_its_legs_every_half_second():
    from datetime import timedelta

    renderer = make_renderer()
    first, second = canvas(), canvas()
    start = datetime(2026, 11, 19, 23, 0, tzinfo=UTC)
    renderer.draw_thanksgiving(first, start, "NSH")
    renderer.draw_thanksgiving(second, start + timedelta(seconds=0.5), "NSH")
    assert first.pixels != second.pixels, "the legs move"
    still = canvas()
    renderer.draw_thanksgiving(still, start + timedelta(seconds=0.2), "NSH")
    assert still.pixels == first.pixels, "and only on the half second"


def test_thanksgiving_screen_on_a_single_panel_is_just_the_turkey():
    from scoreboard.display.holiday import TURKEY_SCREEN_WIDTH

    c = AsciiCanvas(64, H)
    renderer = Renderer(graphics=graphics, fonts=FontSet(graphics), width=64, height=H, tz=TZ)
    renderer.draw_thanksgiving(c, datetime(2026, 11, 19, 23, 0, tzinfo=UTC), "NSH")
    assert not c.out_of_bounds
    box = c.bbox()
    assert box is not None
    assert box.x1 - box.x0 + 1 <= TURKEY_SCREEN_WIDTH, "only the turkey, no text beside it"
    assert abs((box.x0 + box.x1) / 2 - 31.5) <= 2, "centred, no countdown beside it"


def test_christmas_tree_screen_on_a_single_panel_is_just_the_tree():
    from scoreboard.display.holiday import TREE_GREEN

    c = AsciiCanvas(64, H)
    renderer = Renderer(graphics=graphics, fonts=FontSet(graphics), width=64, height=H, tz=TZ)
    renderer.draw_christmas_tree(c, datetime(2026, 12, 13, 23, 0, tzinfo=UTC), "NSH")
    assert not c.out_of_bounds
    tree = bbox_of(c, TREE_GREEN)
    assert abs(tree.center_x - 31.5) <= 1, "centred, no countdown beside it"


# --------------------------------------------------------------------------
# scores grid (#269): several games per frame, one 32px column each
# --------------------------------------------------------------------------

SCORES_COL = 32
SCORES_AWAY_ROWS = (1, 8)
SCORES_HOME_ROWS = (9, 16)
SCORES_STATUS_ROWS = (18, 25)
SCORES_DETAIL_ROWS = (26, 31)


def scores_page(games) -> list[Game]:
    return [games[k] for k in ("live", "intermission", "final", "shootout")]


def assert_scores_layout(c: AsciiCanvas, page: list[Game], width: int = W) -> None:
    assert not c.out_of_bounds, f"drew off-panel at {c.out_of_bounds[:5]}"
    left = (width - len(page) * SCORES_COL) // 2
    for i, game in enumerate(page):
        x0, x1 = left + i * SCORES_COL, left + (i + 1) * SCORES_COL - 2
        # Nothing but the dim divider between columns.
        if i:
            assert c.colors(x0 - 1, 0, x0 - 1, H - 1) == {DIM}, f"column {i} divider"
        for side, (y0, y1) in ((game.away, SCORES_AWAY_ROWS), (game.home, SCORES_HOME_ROWS)):
            abbrev = c.bbox(x0, y0, x0 + 15, y1)
            assert abbrev is not None and abbrev.x0 <= x0 + 2, f"{side.abbrev} not left-aligned"
            assert c.colors(x0, y0, x0 + 15, y1) == {team_color(side.abbrev)}
            digits = c.bbox(x0 + 17, y0, x1, y1)
            if game.is_pregame:
                assert digits is None, "a pregame column shows no score"
            else:
                assert digits is not None and x1 - 3 <= digits.x1 <= x1, "score not right-aligned"
                assert c.colors(x0 + 17, y0, x1, y1) == {WHITE}
        status = c.bbox(x0, SCORES_STATUS_ROWS[0], x1, SCORES_STATUS_ROWS[1])
        assert status is not None, f"column {i}: no status"
        assert abs(status.center_x - (x0 + x1) / 2) <= 1.0, f"column {i} status not centred"
        expected = Renderer._status_color(game)
        assert c.colors(x0, SCORES_STATUS_ROWS[0], x1, SCORES_STATUS_ROWS[1]) == {expected}


def test_scores_grid_layout(games, update_snapshots):
    c = canvas()
    page = scores_page(games)
    make_renderer().draw_scores(c, page)
    art = show("scores grid: live / INT / FINAL / FINAL SO", c)
    assert_scores_layout(c, page)
    check_snapshot("scores_grid", art, update_snapshots)


def test_scores_grid_short_page_is_centred(games, update_snapshots):
    c = canvas()
    page = [games["final"], games["pregame"]]
    make_renderer().draw_scores(c, page)
    art = show("scores grid, last page of two: FINAL / 6:00P", c)
    assert_scores_layout(c, page)
    # Two columns centred on the panel: the divider sits on its middle and
    # nothing is drawn in the outer quarter either side.
    assert c.colors(W // 2 - 1, 0, W // 2 - 1, H - 1) == {DIM}
    assert c.bbox(0, 0, SCORES_COL - 1, H - 1) is None
    assert c.bbox(W - SCORES_COL, 0, W - 1, H - 1) is None
    check_snapshot("scores_grid_short_page", art, update_snapshots)


def test_scores_grid_narrow_panel_holds_two(games, update_snapshots):
    renderer = make_narrow_renderer()
    assert renderer.scores_per_page() == 2
    c = AsciiCanvas(NARROW_W, H)
    page = scores_page(games)
    renderer.draw_scores(c, page)
    art = show("narrow scores grid: first two of four", c)
    assert_scores_layout(c, page[:2], width=NARROW_W)
    check_snapshot("scores_grid_narrow", art, update_snapshots)


def test_scores_grid_two_digit_scores_fit(big_score_game):
    c = canvas()
    make_renderer().draw_scores(c, [big_score_game] * 4)
    assert_scores_layout(c, [big_score_game] * 4)


@pytest.mark.parametrize(
    ("key", "status", "detail"),
    [
        ("live", "05:05", "1ST"),
        ("intermission", "INT", "2ND"),
        ("final", "FINAL", ""),
        ("shootout", "FINAL", "SO"),
        ("pregame", "6:00P", ""),
    ],
)
def test_scores_grid_status_fits_a_column(games, key, status, detail):
    r = make_renderer()
    assert r._scores_status(games[key]) == (status, detail)
    assert text_width(r.fonts.small, status) <= SCORES_COL - 2


# --------------------------------------------------------------------------
# Admin page address (#293): IP text + QR to the admin URL
# --------------------------------------------------------------------------


def _address_qr():
    return tuple(tuple((x * y + x) % 3 == 0 for x in range(25)) for y in range(25))


def test_address_scene(update_snapshots):
    c = canvas()
    make_renderer().draw_address(c, "192.168.100.100", 8080, _address_qr())
    art = show("address", c)

    assert not c.out_of_bounds
    # QR confined to the right half, never across the seam.
    assert c.colors(HALF, 0, W - 1, H - 1) == {WHITE}
    assert c.colors(0, 0, HALF - 1, H - 1) <= {WHITE, SUBDUED}
    box = c.bbox(0, 0, HALF - 1, H - 1)
    assert box is not None
    assert box.x1 <= HALF - 1
    check_snapshot("address", art, update_snapshots)


def test_address_scene_default_port_has_no_port_line(update_snapshots):
    c = canvas()
    make_renderer().draw_address(c, "10.0.0.5", 80, _address_qr())
    art = show("address_port80", c)
    assert not c.out_of_bounds
    assert c.bbox(0, 17, HALF - 1, 23) is None
    check_snapshot("address_port80", art, update_snapshots)


def test_address_scene_single_panel_shows_qr_alone(update_snapshots):
    r = Renderer(graphics=graphics, fonts=FontSet(graphics), width=64, height=H, tz=TZ, logos=None)
    c = AsciiCanvas(64, H)
    r.draw_address(c, "192.168.1.9", 8080, _address_qr())
    art = show("address_64", c)
    assert not c.out_of_bounds
    assert c.colors(0, 0, 63, H - 1) == {WHITE}
    check_snapshot("address_64", art, update_snapshots)


def test_address_scene_with_name_leads_with_it(update_snapshots):
    c = canvas()
    make_renderer().draw_address(c, "192.168.100.100", 80, _address_qr(), "scoreboard-a1b2.local")
    art = show("address_name", c)
    assert not c.out_of_bounds
    assert c.colors(HALF, 0, W - 1, H - 1) == {WHITE}
    box = c.bbox(0, 0, HALF - 1, H - 1)
    assert box is not None
    assert box.x1 <= HALF - 1
    check_snapshot("address_name", art, update_snapshots)


def test_address_name_too_wide_never_leaves_its_half():
    c = canvas()
    make_renderer().draw_address(
        c, "192.168.100.100", 8080, _address_qr(), "a-very-long-kitchen-scoreboard.local"
    )
    assert not c.out_of_bounds
    box = c.bbox(0, 0, HALF - 1, H - 1)
    assert box is not None
    assert box.x1 <= HALF - 1


# -- the intermission stats table ------------------------------------------------------------------

INT_STATS_RAW = {
    "teamGameStats": [
        {"category": "sog", "awayValue": 14, "homeValue": 19},
        {"category": "faceoffWinningPctg", "awayValue": 0.55, "homeValue": 0.45},
        {"category": "powerPlay", "awayValue": "0/1", "homeValue": "1/2"},
        {"category": "hits", "awayValue": 17, "homeValue": 12},
        {"category": "pim", "awayValue": 4, "homeValue": 2},
        {"category": "blockedShots", "awayValue": 6, "homeValue": 8},
        {"category": "giveaways", "awayValue": 5, "homeValue": 9},
        {"category": "takeaways", "awayValue": 3, "homeValue": 2},
    ],
    "shotsByPeriod": [
        {"periodDescriptor": {"number": 1}, "away": 8, "home": 9},
        {"periodDescriptor": {"number": 2}, "away": 6, "home": 10},
    ],
}
INT_ROWS = ((1, 6), (7, 12), (13, 18), (19, 24), (25, 30))  # inclusive glyph rows per line


def int_stats():
    from scoreboard.hockey.models import game_stats_from_right_rail

    return game_stats_from_right_rail(INT_STATS_RAW)


@pytest.mark.parametrize("layout,tick", [("logo", 0), ("logo", 1), ("text", 0)])
def test_intermission_stats(games, synthetic_logos, layout, tick, update_snapshots):
    game = games["live"]  # SEA @ CGY
    c = canvas()
    make_renderer(logos=synthetic_logos if layout == "logo" else None).draw_intermission(
        c, game, int_stats(), tick
    )
    art = show(f"{layout}, intermission stats, page tick {tick}", c)
    assert not c.out_of_bounds, f"drew outside the panel at {c.out_of_bounds[:5]}"
    away, home = team_color(game.away.abbrev), team_color(game.home.abbrev)
    if layout == "logo":
        for x0, colour in ((0, away), (MID_RIGHT, home)):
            assert colour in c.colors(x0, 0, x0 + LOGO - 1, H - 1)
    check_snapshot(f"{layout}_intermission_stats_{tick}", art, update_snapshots)


def test_the_leader_of_a_row_is_lit_in_their_colour_and_the_other_side_dims(games, synthetic_logos):
    game = games["live"]
    away, home = team_color(game.away.abbrev), team_color(game.home.abbrev)
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_intermission(c, game, int_stats(), 0)
    # Row 1 is shots, 14 to 19: home leads, away dims.
    rows = INT_ROWS[0]
    assert home in c.colors(MID_RIGHT - 14, rows[0], MID_RIGHT - 1, rows[1])
    assert away not in c.colors(MID_LEFT, rows[0], MID_LEFT + 14, rows[1])
    assert Renderer._INTERMISSION_TRAILING in c.colors(MID_LEFT, rows[0], MID_LEFT + 14, rows[1])
    # Row 5 is penalty minutes, 4 to 2: fewer is better, so home leads again.
    rows = INT_ROWS[4]
    assert home in c.colors(MID_RIGHT - 14, rows[0], MID_RIGHT - 1, rows[1])
    assert away not in c.colors(MID_LEFT, rows[0], MID_LEFT + 14, rows[1])


def test_a_tied_row_keeps_both_sides_lit(games, synthetic_logos):
    from scoreboard.hockey.models import game_stats_from_right_rail

    stats = game_stats_from_right_rail(
        {"teamGameStats": [{"category": "hits", "awayValue": 9, "homeValue": 9}]}
    )
    game = games["live"]
    c = canvas()
    make_renderer(logos=synthetic_logos).draw_intermission(c, game, stats, 0)
    assert team_color(game.away.abbrev) in c.colors(MID_LEFT, 1, MID_LEFT + 14, 7)
    assert team_color(game.home.abbrev) in c.colors(MID_RIGHT - 14, 1, MID_RIGHT - 1, 7)


# -- the shot map page of the intermission stats ------------------------------------------------


def a_shot_map():
    from scoreboard.hockey.models import ShotMap, ShotPoint

    away = [(-78, 6, True), (-70, -12, False), (-62, 20, False), (-55, -4, False)]
    home = [(80, 4, True), (76, -6, False), (72, 10, True), (69, -2, False), (66, 14, False)]
    return ShotMap(
        tuple(ShotPoint("away", x, y, g) for x, y, g in away)
        + tuple(ShotPoint("home", x, y, g) for x, y, g in home)
    )


def draw_map_page(game, logos=None):
    c = canvas()
    # No stats: the map is the only page, so any tick shows it.
    make_renderer(logos=logos).draw_intermission(c, game, None, 0, a_shot_map())
    return c


@pytest.mark.parametrize("layout", ["logo", "text"])
def test_intermission_shot_map(games, synthetic_logos, layout, update_snapshots):
    game = games["live"]
    logos = synthetic_logos if layout == "logo" else None
    r = make_renderer(logos=logos)
    c = canvas()
    # Table pages: 2 with logos (5 rows), 3 without (4 rows); the map is the page after them.
    tables = 2 if layout == "logo" else 3
    r.draw_intermission(c, game, int_stats(), tables, a_shot_map())
    art = show(f"{layout}, intermission shot map", c)
    assert not c.out_of_bounds, f"drew outside the panel at {c.out_of_bounds[:5]}"
    away, home = team_color(game.away.abbrev), team_color(game.home.abbrev)
    check_snapshot(f"{layout}_intermission_shot_map", art, update_snapshots)
    assert away in c.colors(0, 0, 10, H - 1) and home in c.colors(W - 11, 0, W - 1, H - 1)


RINK_LINES = {(38, 38, 52), (90, 24, 24), (70, 20, 20), (22, 30, 90)}


def glow_pixels(c, x0, x1):
    """Lit pixels in columns ``x0``..``x1`` that are not a rink line or a goal dot."""
    lit = c.lit(x0, 1, x1, H - 2)
    return {xy: rgb for xy, rgb in lit.items() if rgb not in RINK_LINES and rgb != WHITE}


def test_each_teams_shots_glow_at_the_net_it_attacks_and_goals_are_white(games):
    from scoreboard.hockey.models import ShotMap

    game = games["live"]
    x0 = (W - 75) // 2
    mid = x0 + 37
    both = draw_map_page(game)
    assert glow_pixels(both, x0 + 1, mid - 1) and glow_pixels(both, mid + 1, x0 + 73)
    assert WHITE in both.colors(x0, 1, x0 + 74, H - 2), "a goal is a white dot"

    only_away = canvas()
    make_renderer().draw_intermission(only_away, game, None, 0, ShotMap(a_shot_map().of("away")))
    assert glow_pixels(only_away, x0 + 1, mid - 1)
    assert not glow_pixels(only_away, mid + 2, x0 + 73), "away shots never light the home end"

    only_home = canvas()
    make_renderer().draw_intermission(only_home, game, None, 0, ShotMap(a_shot_map().of("home")))
    assert glow_pixels(only_home, mid + 1, x0 + 73)
    assert not glow_pixels(only_home, x0 + 1, mid - 2), "home shots never light the away end"


def test_the_shot_counts_are_the_number_of_dots_and_in_white(games):
    game = games["live"]
    c = draw_map_page(game)
    # 4 away shots and 5 home shots: a digit in white under each abbreviation.
    assert WHITE in c.colors(0, 14, 10, 22)
    assert WHITE in c.colors(W - 11, 14, W - 1, 22)


def test_a_narrow_panel_has_no_shot_map_page(games):
    game = games["live"]
    r = Renderer(graphics=graphics, fonts=FontSet(graphics), width=64, height=H, tz=TZ)
    for tick in range(6):
        c = AsciiCanvas(64, H)
        r.draw_intermission(c, game, int_stats(), tick, a_shot_map())
        assert not c.out_of_bounds
        # Never the rink: its outline colour is only drawn by the map.
        assert (38, 38, 52) not in c.colors(0, 0, 63, H - 1)


def test_the_shot_map_is_a_page_even_when_the_stats_have_not_arrived(games):
    game = games["live"]
    c = canvas()
    make_renderer().draw_intermission(c, game, None, 0, a_shot_map())
    assert (38, 38, 52) in c.colors(0, 0, W - 1, H - 1), "the rink is drawn"


def test_heat_grows_where_shots_pile_up_and_a_lone_shot_still_shows():
    from scoreboard.display.shotmap import FULL_AT, heat_grid, shade

    one = heat_grid([(60.0, 0.0)])
    many = heat_grid([(60.0, 0.0)] * 4 + [(-60.0, 20.0)])
    hot = max(max(r) for r in many)
    assert hot > max(max(r) for r in one) * 3
    assert shade(one[16][round((60 + 100) * 0.375)], (0, 200, 0), FULL_AT) is not None
    assert shade(0.0, (0, 200, 0), FULL_AT) is None
    assert shade(FULL_AT, (0, 200, 0), FULL_AT)[0] > 0, "the hottest spot is pushed towards white"


def test_the_rinks_corners_are_rounded_and_the_ice_is_clipped_to_them():
    from scoreboard.display.shotmap import CORNER, RINK_H, RINK_W, in_rink

    assert not in_rink(0, 0) and not in_rink(RINK_W - 1, 0)
    assert not in_rink(0, RINK_H - 1) and not in_rink(RINK_W - 1, RINK_H - 1)
    assert in_rink(CORNER, 0) and in_rink(0, CORNER), "the straight runs start past the curve"
    assert in_rink(RINK_W // 2, RINK_H // 2) and not in_rink(-1, 5) and not in_rink(5, RINK_H)
    # the curve is symmetric about both axes
    for px in range(CORNER):
        for py in range(CORNER):
            same = {
                in_rink(px, py),
                in_rink(RINK_W - 1 - px, py),
                in_rink(px, RINK_H - 1 - py),
                in_rink(RINK_W - 1 - px, RINK_H - 1 - py),
            }
            assert len(same) == 1


def test_the_shot_map_draws_nothing_in_the_rounded_off_corners(games):
    game = games["live"]
    c = draw_map_page(game)
    x0 = (W - 75) // 2
    for cx, cy in ((x0, 0), (x0 + 74, 0), (x0, H - 2), (x0 + 74, H - 2)):
        assert not c.lit(cx, cy, cx, cy), f"a pixel was drawn in the cut corner at {cx},{cy}"


# -- important dates (#524) ---------------------------------------------------------------------

from scoreboard.display import date_icons  # noqa: E402 - kept with the tests that use it
from scoreboard.important_dates import DateView  # noqa: E402
from scoreboard.stocks import StockView, block_width, scrolls, strip_width  # noqa: E402

DATES_NOW = datetime(2026, 11, 18, 12, 0, 0, tzinfo=UTC)
DATES_TEXT_LEFT = 3 + date_icons.ICON_BOX[0] + 5  # where the text column starts at 128px
DATES_TEXT_CENTRE = (DATES_TEXT_LEFT + W) // 2


def draw_date(view: DateView, *, width: int = W, now: datetime = DATES_NOW) -> AsciiCanvas:
    r = Renderer(graphics=graphics, fonts=FontSet(graphics), width=width, height=H, tz=TZ)
    c = AsciiCanvas(width, H)
    r.draw_date(c, view, now)
    return c


def assert_date_layout(c: AsciiCanvas, view: DateView, *, years: bool, icon: bool = True) -> None:
    assert not c.out_of_bounds, f"drew outside the panel at {c.out_of_bounds[:5]}"
    left = DATES_TEXT_LEFT if icon else 0
    right = W - 8  # the day-of confetti twinkles in the last 7 columns
    label = c.bbox(left, 2, right, 10 if years else 13)
    big = c.bbox(left, 12 if years else 15, right, 22 if years else 27)
    assert label is not None, "no label"
    assert big is not None, "no big line"
    centre = DATES_TEXT_CENTRE if icon else (W - 1) / 2
    for name, box in (("label", label), ("big line", big)):
        assert abs(box.center_x - centre) <= 2.5, f"{name} not centred: {box}"
    if icon:
        # the icon is on the left, in its own colours, and the text never reaches into it
        assert c.colors(3, 0, DATES_TEXT_LEFT - 2, H - 1) - {WHITE}, "the icon column has no colour"
        assert label.x0 >= DATES_TEXT_LEFT and big.x0 >= DATES_TEXT_LEFT
    small = c.bbox(left, 28, right, H - 1)
    assert (small is not None) == years, "the years line shows if and only if the date counts years"


# -- the stock ticker: a strip painted in full, then scrolled left -----------------------------

STOCK_VIEWS = (
    StockView("AAPL", "354.07", "+1.43%", True),
    StockView("TSLA", "384.68", "-0.62%", False),
    StockView("^GSPC", "7201.1", "0.00%", None),
    StockView("NOPE", "NO DATA", "", None),
)


def draw_stocks(px: int, views=STOCK_VIEWS, *, width: int = W) -> AsciiCanvas:
    r = Renderer(graphics=graphics, fonts=FontSet(graphics), width=width, height=H, tz=TZ)
    c = AsciiCanvas(width, H)
    r.draw_stocks(c, views, px)
    return c


@pytest.mark.parametrize(
    ("name", "share"), [("stocks_start", 0.0), ("stocks_middle", 0.4), ("stocks_wrap", 0.8)]
)
def test_stocks_scene(name, share, update_snapshots):
    c = draw_stocks(round(share * strip_width(STOCK_VIEWS)))
    art = show(name, c)
    assert not [p for p in c.out_of_bounds if not 0 <= p[1] < H], "drew above or below the panel"
    check_snapshot(name, art, update_snapshots)


def test_the_first_paint_has_the_first_stocks_filling_the_panel_from_the_left():
    box = draw_stocks(0).bbox()
    assert box is not None and box.x0 <= 3, "the first stock starts at the left edge"
    assert box.x1 >= W - 20, "and the panel is full to the right"


def test_the_strip_moves_to_the_left_as_the_offset_grows():
    """Ten more pixels of scroll is the same picture ten pixels further left."""
    start, later = draw_stocks(0), draw_stocks(10)
    shifted = {(x - 10, y) for (x, y) in start.pixels if 10 <= x < 70}
    assert shifted and shifted <= set(later.pixels)
    assert start.render() != later.render()


def test_the_strip_loops_so_a_lap_later_is_the_same_picture():
    loop = strip_width(STOCK_VIEWS)
    for px in (0, 17, loop // 2):
        assert draw_stocks(px).render() == draw_stocks(px + loop).render()


def test_the_first_stock_comes_round_behind_the_last_with_no_blank_stretch():
    """Forty pixels before the lap ends, the first stock is already entering on the right."""
    loop = strip_width(STOCK_VIEWS)
    near_the_seam = draw_stocks(loop - 40)
    first_stock_again = {(x + 40, y) for (x, y) in draw_stocks(0).pixels if x + 40 < W}
    assert first_stock_again <= set(near_the_seam.pixels)
    # and the panel is never empty, whatever the position
    assert all(draw_stocks(px).lit() for px in range(0, loop, 9))


def test_a_strip_that_fits_the_panel_is_painted_from_the_left_and_does_not_scroll():
    one = (StockView("AAPL", "354.07", "+1.43%", True),)
    assert not scrolls(one, W)
    assert draw_stocks(0, one).bbox().x0 <= 3


def test_a_strip_that_fits_is_drawn_once_not_repeated_beside_itself():
    """One stock used to show twice (once per 64px panel): the loop's second copy was always drawn,
    even when nothing scrolls."""
    one = (StockView("V", "424.97", "-0.88%", False),)
    assert not scrolls(one, W)
    box = draw_stocks(0, one).bbox()
    assert box.x1 < block_width(one[0]), f"a second copy at {box}"
    # a one-panel board is the same, and a scrolling strip still loops
    assert draw_stocks(0, one, width=64).bbox().x1 < block_width(one[0])
    assert scrolls(STOCK_VIEWS, W)


@pytest.mark.parametrize(
    ("view", "change_colour"),
    [
        (StockView("AAPL", "1.00", "+1.00%", True), "LIVE"),
        (StockView("AAPL", "1.00", "-1.00%", False), "LOSS"),
        (StockView("AAPL", "1.00", "0.00%", None), "SUBDUED"),
    ],
)
def test_a_stock_is_symbol_and_change_over_a_price_coloured_by_direction(view, change_colour):
    from scoreboard.display import renderer as rd

    r = Renderer(graphics=graphics, fonts=FontSet(graphics), width=W, height=H, tz=TZ)
    drawn: dict[str, tuple[int, int, int]] = {}
    real = r.text

    def record(canvas, font, x, y, rgb, text):
        drawn[text] = rgb
        return real(canvas, font, x, y, rgb, text)

    r.text = record
    r.draw_stocks(AsciiCanvas(W, H), (view,), 0)
    assert drawn[view.symbol] == rd.ACCENT
    assert drawn[view.change] == getattr(rd, change_colour)
    assert drawn[view.price] == rd.WHITE


DATE_SNAPSHOTS = [
    ("dates_cake", DateView("MOM", "cake", 12, 8), True),
    ("dates_cake_today", DateView("MOM", "cake", 0, 8), True),
    ("dates_balloon", DateView("LILY'S PARTY", "balloon", 5), False),
    ("dates_heart_tomorrow", DateView("NATE & EM", "heart", 1, 9), True),
    ("dates_gift", DateView("XMAS GIFTS", "gift", 21), False),
    ("dates_star_today", DateView("BIG TRIP", "star", 0), False),
]


@pytest.mark.parametrize(("name", "view", "years"), DATE_SNAPSHOTS)
def test_date_scene(name, view, years, update_snapshots):
    c = draw_date(view)
    art = show(name, c)
    assert_date_layout(c, view, years=years)
    check_snapshot(name, art, update_snapshots)


@pytest.mark.parametrize("icon", date_icons.ICON_COLOURS)
def test_every_icon_is_a_clean_sprite(icon):
    from scoreboard.display.holiday import draw_sprite

    rows, palette = date_icons._SPRITES[icon]
    assert len({len(row) for row in rows}) == 1, f"{icon}: rows differ in width"
    assert set("".join(rows)) - {"."} <= set(palette), f"{icon}: a letter has no colour"
    w, h = date_icons.icon_size(icon)
    assert w <= date_icons.ICON_BOX[0] and h <= date_icons.ICON_BOX[1]
    c = AsciiCanvas(W, H)
    draw_sprite(c, rows, palette, 0, 0, W, H)
    assert c.bbox() == BBox(0, 0, w - 1, h - 1) or c.bbox() is not None


def test_the_day_of_greeting_cycles_colours_and_the_icon_bobs_with_the_half_second():
    seen, tops = set(), set()
    for half in range(len(date_icons.CONFETTI) * 2):
        now = DATES_NOW + timedelta(seconds=half / 2)
        c = draw_date(DateView("MOM", "cake", 0, 8), now=now)
        assert not c.out_of_bounds
        seen |= c.colors(DATES_TEXT_LEFT, 12, W - 8, 22)
        box = c.bbox(3, 0, DATES_TEXT_LEFT - 2, H - 1)
        tops.add(box.y0)
    assert set(date_icons.CONFETTI) <= seen, "the greeting should pass through every colour"
    assert len(tops) == 2, f"the icon should bob between two heights, saw {sorted(tops)}"


def test_a_countdown_is_still_on_every_half_second_and_draws_nothing_but_the_text_and_icon():
    """Only the day itself sparkles: a countdown frame is the same at every tick."""
    view = DateView("MOM", "cake", 12, 8)
    frames = {draw_date(view, now=DATES_NOW + timedelta(seconds=s)).render() for s in (0, 0.5, 1)}
    assert len(frames) == 1


def test_the_day_of_confetti_stays_out_of_the_text_column():
    for half in range(8):
        now = DATES_NOW + timedelta(seconds=half / 2)
        c = draw_date(DateView("MOM", "cake", 0, 8), now=now)
        for x, y in c.pixels:
            in_text = DATES_TEXT_LEFT <= x < W - 7
            if in_text:
                assert 2 <= y <= H - 1  # text only; the confetti lives at the edges
        assert c.bbox(W - 7, 0, W - 1, H - 1) is not None, "no confetti at the right edge"


def test_the_longest_label_and_greeting_fit_beside_the_icon_at_128px():
    longest = DateView("W" * 14, "heart", 0, 99)  # 14 wide letters, the widest greeting, 2 digits
    c = draw_date(longest)
    assert not c.out_of_bounds
    text = c.bbox(DATES_TEXT_LEFT, 2, W - 8, H - 1)
    assert text is not None and text.x0 >= DATES_TEXT_LEFT and text.x1 <= W - 3


def test_a_single_panel_has_no_room_for_the_icon_so_the_text_is_centred_alone(update_snapshots):
    view = DateView("GRANDMA SUE", "cake", 12, 80)
    c = draw_date(view, width=64)
    art = show("dates_64", c)
    assert not c.out_of_bounds
    box = c.bbox(0, 0, 63, H - 1)
    assert box is not None and box.x0 >= 0 and box.x1 <= 63
    assert abs(box.center_x - 31.5) <= 2
    assert c.colors(0, 0, 63, H - 1) <= {WHITE, SUBDUED, date_icons.ICON_COLOURS["cake"]}
    check_snapshot("dates_64", art, update_snapshots)


def test_a_label_that_is_too_wide_for_a_single_panel_is_cut_not_drawn_off_it():
    c = draw_date(DateView("W" * 14, "star", 3), width=64)
    assert not c.out_of_bounds
    box = c.bbox(0, 0, 63, 13)
    assert box is not None and box.x1 <= 63


@pytest.mark.parametrize("width", [128, 64])
def test_score_news_card(width, update_snapshots):
    r = Renderer(graphics=graphics, fonts=FontSet(graphics), width=width, height=H, tz=TZ)
    c = AsciiCanvas(width, H)
    r.draw_score_news(c, ScoreNote("GOAL", "NASHVILLE", "TBL 0-1 NSH", (255, 184, 28)))
    assert c.out_of_bounds == []
    assert c.bbox(0, 0, width - 1, 0).width == width  # the accent rule
    for y0, y1, what in ((1, 14, "label"), (15, 22, "team"), (23, H - 1, "score")):
        box = c.bbox(0, y0, width - 1, y1)
        assert box is not None, what
        assert abs(box.center_x - (width - 1) / 2) <= 1.0, what
    check_snapshot(f"score_news_{width}", c.render(), update_snapshots)
