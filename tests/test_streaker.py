"""The streaker (#333): which results earn a lap, and what the sprite does on the panel."""

from __future__ import annotations

import pytest

from scoreboard.display import streaker as streaker_module
from scoreboard.display.ascii import AsciiCanvas
from scoreboard.display.streaker import (
    HAPPY,
    HAPPY_HOP_PIXELS,
    KINDS,
    MOPEY,
    OUTLINE,
    WHITE,
    jersey_colours,
    lap_seconds,
    streaker,
)
from scoreboard.display.teams import team_color, team_secondary_color
from scoreboard.hockey.models import (
    STREAKER_LOSS_GAMES,
    STREAKER_WIN_GAMES,
    Game,
    streak_after,
    streaker_for,
)

W, H = 128, 32


# --------------------------------------------------------------------------
# which results earn a lap
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "count", "result", "expected"),
    [
        ("W", 4, "W", ("W", 5)),
        ("W", 7, "W", ("W", 8)),
        ("L", 2, "L", ("L", 3)),
        # An overtime loss ends a winning streak and a regulation-loss streak alike, and
        # starts one of its own: the NHL's streakCode.
        ("W", 6, "OT", ("OT", 1)),
        ("L", 4, "OT", ("OT", 1)),
        ("OT", 2, "OT", ("OT", 3)),
        ("W", 6, "L", ("L", 1)),
        ("L", 4, "W", ("W", 1)),
        ("", 0, "W", ("W", 1)),
    ],
)
def test_streak_after_one_more_game(code, count, result, expected):
    assert streak_after(code, count, result) == expected


@pytest.mark.parametrize(
    ("code", "count", "expected"),
    [
        ("W", STREAKER_WIN_GAMES, "happy"),
        ("W", STREAKER_WIN_GAMES + 3, "happy"),
        ("W", STREAKER_WIN_GAMES - 1, None),
        ("L", STREAKER_LOSS_GAMES, "mopey"),
        ("L", STREAKER_LOSS_GAMES - 1, None),
        ("OT", 9, None),  # an extra-time-loss streak earns nothing, like the tag
        ("", 0, None),
    ],
)
def test_streaker_thresholds(code, count, expected):
    assert streaker_for(code, count) == expected


def test_the_owners_thresholds():
    assert (STREAKER_WIN_GAMES, STREAKER_LOSS_GAMES) == (5, 3)


def final(home: int, away: int, *, period: int = 3, period_type: str = "REG", state="FINAL"):
    return Game.from_api(
        {
            "id": 7,
            "gameState": state,
            "gameType": 2,
            "startTimeUTC": "2026-11-01T00:00:00Z",
            "awayTeam": {"abbrev": "TBL", "score": away},
            "homeTeam": {"abbrev": "NSH", "score": home},
            "period": period,
            "periodDescriptor": {"periodType": period_type, "number": period},
        }
    )


@pytest.mark.parametrize(
    ("game", "team", "expected"),
    [
        (final(4, 2), "NSH", "W"),
        (final(2, 4), "NSH", "L"),
        (final(2, 4, period=4, period_type="OT"), "NSH", "OT"),
        (final(2, 3, period=5, period_type="SO"), "NSH", "OT"),
        (final(3, 2, period=5, period_type="SO"), "NSH", "W"),  # a shootout win is a win
        (final(4, 2), "TBL", "L"),  # from the away side
        (final(2, 4), "tbl", "W"),
        (final(4, 2, state="LIVE"), "NSH", None),
        (final(4, 2), "DAL", None),
        (final(3, 3), "NSH", None),
    ],
)
def test_result_for(game, team, expected):
    assert game.result_for(team) == expected


# --------------------------------------------------------------------------
# the sprite
# --------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_frames_are_the_same_size_and_use_only_palette_characters(kind):
    mover = streaker(kind, "NSH")
    palette = {ch for ch, _ in mover.palette}
    sizes = {(len(frame), len(frame[0])) for frame in mover.frames}
    assert len(sizes) == 1, "every frame the same size"
    assert len(mover.frames) >= 2, "the legs move"
    for frame in mover.frames:
        assert {len(row) for row in frame} == {mover.width}
        assert set("".join(frame)) - {"."} <= palette


def test_unknown_kind_is_refused():
    with pytest.raises(ValueError, match="streaker"):
        streaker("angry", "NSH")


def test_the_jersey_is_the_favourites_colour_with_its_trim():
    jersey, trim = jersey_colours("NSH")
    assert jersey == team_color("NSH")
    assert trim == team_secondary_color("NSH")
    assert dict(streaker(HAPPY, "NSH").palette)["J"] == jersey


def test_trim_falls_back_to_white_when_a_team_has_one_colour(monkeypatch):
    monkeypatch.setattr(streaker_module, "team_secondary_color", team_color)
    assert jersey_colours("NSH") == (team_color("NSH"), WHITE)


def test_there_is_nothing_below_the_jersey_but_skin():
    """The joke, pinned: under the hem it is legs and nothing else."""
    for kind in KINDS:
        mover = streaker(kind, "NSH")
        pal = dict(mover.palette)
        for frame in mover.frames:
            hem = max(y for y, row in enumerate(frame) if "J" in row or "T" in row)
            for row in frame[hem + 1 :]:
                assert {pal[ch] for ch in row if ch not in ".o"} <= {pal["S"]}


@pytest.mark.parametrize("kind", KINDS)
def test_a_lap_stays_on_the_panel_and_ends(kind):
    mover = streaker(kind, "NSH")
    lap = lap_seconds(kind, W)
    age = 0.0
    while age < lap - 0.05:
        c = AsciiCanvas(W, H)
        assert mover.draw(c, age, W, H), f"still running at {age:.2f}s of {lap:.2f}s"
        assert not c.out_of_bounds
        age += 0.05
    assert not mover.draw(AsciiCanvas(W, H), lap + 0.5, W, H), "over once he has gone"


def test_the_happy_one_sprints_and_the_mopey_one_trudges():
    assert lap_seconds(HAPPY, W) < 5 < 8 < lap_seconds(MOPEY, W)


@pytest.mark.parametrize("kind", KINDS)
def test_he_walks_along_the_bottom_edge(kind):
    c = AsciiCanvas(W, H)
    streaker(kind, "NSH").draw(c, lap_seconds(kind, W) / 2, W, H)
    ys = [y for (_, y) in c.pixels]
    # The outline's own row is unlit, so the feet sit on row H-2; the happy one bounces.
    assert max(ys) >= H - 2 - HAPPY_HOP_PIXELS, "feet on the floor"
    assert min(ys) >= H - 18, "and not taller than the lines above the floor"


@pytest.mark.parametrize("kind", KINDS)
def test_the_outline_cuts_him_out_of_a_logo_in_his_own_colour(kind):
    """A jersey the colour of the logo behind it would vanish (the bunny's lesson): the
    outline is unlit LEDs, so a ring of dark pixels separates the two."""
    jersey = team_color("NSH")
    mover = streaker(kind, "NSH")
    c = AsciiCanvas(W, H)
    for x in range(W):
        for y in range(H):
            c.SetPixel(x, y, *jersey)
    mover.draw(c, lap_seconds(kind, W) / 2, W, H)
    unlit = [(x, y) for x in range(W) for y in range(H) if (x, y) not in c.pixels]
    assert unlit, "an outline was cut"
    assert OUTLINE == (0, 0, 0)
    # ...and the jersey itself is still drawn over the field of the same colour.
    assert any(rgb == dict(mover.palette)["T"] for rgb in c.pixels.values())


def test_the_mopey_one_cries_and_the_happy_one_does_not():
    tear = dict(streaker(MOPEY, "NSH").palette)["b"]

    def has_tear(kind):
        mover = streaker(kind, "NSH")
        pal = dict(mover.palette)
        return any(pal.get(ch) == tear for frame in mover.frames for row in frame for ch in row)

    assert has_tear(MOPEY)
    assert not has_tear(HAPPY)
