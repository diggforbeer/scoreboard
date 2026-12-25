"""Which idle screen the football board picks (#422): the ladder in ``FootballMode._idle_kind``.

The screens themselves arrive in #423-#429, so these tests register stand-ins in
``IDLE_SCREENS`` (restored after each test)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from scoreboard.config import FootballConfig, RotationEntry, Settings
from scoreboard.football import idle
from scoreboard.football.idle_screens import IDLE_SCREENS
from scoreboard.football.mode import FootballMode
from teamcfg import fcfg
from test_football_idle import Clock, pregame
from test_football_idle import IdleFeed as _IdleFeed
from test_football_scenes import game

BASE = 960.0  # a multiple of 24 and 30, so rotation offsets read straight off the clock
KICKOFF = datetime(2026, 11, 22, 18, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def stand_ins():
    saved = dict(IDLE_SCREENS)
    IDLE_SCREENS.clear()
    yield IDLE_SCREENS
    IDLE_SCREENS.clear()
    IDLE_SCREENS.update(saved)


def register(*names, show=True):
    for name in names:
        IDLE_SCREENS[name] = lambda ctx, show=show: show


class IdleFeed(_IdleFeed):
    def plays(self, game_id):
        return []

    def core_plays(self, game_id):
        return None


class Utc:
    def __init__(self, at=KICKOFF):
        self.at = at

    def __call__(self):
        return self.at


def build(
    games,
    *,
    favourite="NYG",
    follow=(),
    rotation=(),
    wide=True,
    utc=None,
    clock=None,
    dates=(),
    stocks=(),
    tiles=(),
    **cfg,
):
    clock = clock or Clock(BASE)
    config = fcfg(
        favourite_team=favourite,
        also_follow=list(follow),
        rotation=[{"screen": s, "seconds": sec} for s, sec in rotation],
        **cfg,
    )
    feed = IdleFeed(games)
    mode = FootballMode(
        client_factory=lambda: feed,
        monotonic=clock,
        football=lambda: config,
        utc_now=utc or Utc(),
        wide=lambda: wide,
        dates=lambda: list(dates),
        stocks=lambda: (tuple(stocks), 20.0),
        tiles=lambda: list(tiles),
    )
    mode.worker.poll_once()
    return mode, clock


def kinds(mode, clock, seconds):
    out = []
    for t in seconds:
        clock.t = BASE + t
        out.append(mode.scene().kind)
    return out


def nyg_game(state="pre", **kw):
    if state == "pre":
        return game("DAL", "NYG", "pre", short="x", start="2026-11-22T18:00Z", game_id=7, **kw)
    if state == "post":
        return game("DAL", "NYG", "post", 20, 17, short="Final", game_id=7, **kw)
    return game("DAL", "NYG", "in", 3, 0, game_id=7, **kw)


def test_the_default_rotation_is_preview_standings_week_schedule_clock():
    cfg = fcfg()
    assert [(e.screen, e.seconds) for e in cfg.idle_rotation] == [
        ("fb_preview", 8.0), ("fb_standings", 8.0), ("fb_week", 10.0),
        ("fb_schedule", 8.0), ("clock", 6.0),
    ]  # fmt: skip


def test_a_live_followed_game_beats_everything():
    register("fb_countdown", "fb_final", "fb_preview")
    mode, _ = build([nyg_game("in"), nyg_game("pre")])
    assert mode.scene().kind in ("fb_field", "fb_scores")


def test_the_favourites_pregame_inside_the_window_is_the_countdown():
    register("fb_countdown", "fb_preview")
    utc = Utc(datetime(2026, 11, 22, 17, 5, tzinfo=UTC))
    mode, _ = build([nyg_game("pre")], utc=utc)
    scene = mode.scene()
    assert scene.kind == "fb_countdown" and scene.fb_game.id == 7
    utc.at = datetime(2026, 11, 22, 16, 59, tzinfo=UTC)  # 61 minutes out
    assert mode.scene().kind != "fb_countdown"


def test_the_countdown_window_is_configurable():
    register("fb_countdown")
    utc = Utc(datetime(2026, 11, 22, 16, 0, tzinfo=UTC))
    mode, _ = build([nyg_game("pre")], utc=utc, countdown_minutes=180)
    assert mode.scene().kind == "fb_countdown"


def test_a_game_seen_live_then_final_holds_for_the_hold_then_rotates():
    register("fb_final", "fb_preview")
    clock = Clock(BASE)
    feed = IdleFeed([nyg_game("in")])
    config = fcfg(favourite_team="NYG", rotation=[{"screen": "fb_preview", "seconds": 5}])
    mode = FootballMode(client_factory=lambda: feed, monotonic=clock, football=lambda: config)
    mode.worker.poll_once()
    mode.scene()  # seen live
    feed.games = [nyg_game("post")]
    mode.worker.poll_once()
    assert mode.scene().kind == "fb_final"
    for _ in range(59):  # a poll a minute keeps the feed fresh
        clock.t += 60
        mode.worker.poll_once()
    assert mode.scene().kind == "fb_final"
    for _ in range(2):
        clock.t += 60
        mode.worker.poll_once()
    assert mode.scene().kind == "fb_preview"


def test_a_board_that_joins_after_the_end_gets_no_hold():
    register("fb_final", "fb_preview")
    mode, _ = build([nyg_game("post")], rotation=[("fb_preview", 5)])
    assert mode.scene().kind == "fb_preview"


def test_rotation_slots_follow_the_clock_and_the_clock_counts_with_company():
    register("fb_preview", "fb_week")
    mode, clock = build([pregame()], rotation=[("fb_preview", 8), ("fb_week", 10), ("clock", 6)])
    assert kinds(mode, clock, [0, 7.9, 8, 17.9, 18, 23.9, 24]) == [
        "fb_preview", "fb_preview", "fb_week", "fb_week", "clock", "clock", "fb_preview",
    ]  # fmt: skip


def test_the_rotation_starts_at_the_idle_origin_the_app_sets():
    """Under a ranked list the sports take turns (epic #470); the app sets the origin so football's
    rotation starts at the top of its turn, not wherever the clock happens to be."""
    register("fb_preview", "fb_week")
    mode, clock = build([pregame()], rotation=[("fb_preview", 8), ("fb_week", 10), ("clock", 6)])
    mode.idle_origin = 8.0  # the turn began 8 seconds before the clock's zero
    assert kinds(mode, clock, [8, 15.9, 16, 25.9, 26, 31.9, 32]) == [
        "fb_preview", "fb_preview", "fb_week", "fb_week", "clock", "clock", "fb_preview",
    ]  # fmt: skip


def test_screens_without_data_drop_out_and_a_lone_clock_is_not_a_rotation():
    register("fb_week")
    IDLE_SCREENS["fb_preview"] = lambda ctx: False
    mode, clock = build([pregame()], rotation=[("fb_preview", 8), ("fb_week", 10), ("clock", 6)])
    assert set(kinds(mode, clock, range(0, 16))) == {"fb_week", "clock"}
    IDLE_SCREENS["fb_week"] = lambda ctx: False
    # nothing resolved: the board falls through to the game pool, never a bare clock rotation
    assert kinds(mode, clock, [0, 3])[0] == "fb_scores"


def test_unregistered_screens_are_skipped_so_the_board_behaves_as_before():
    mode, _ = build([pregame()])
    assert mode.scene().kind == "fb_scores"


def test_a_bye_week_adds_the_bye_screen():
    register("fb_bye", "fb_week")
    mode, clock = build([pregame()], favourite="CHI", rotation=[("fb_week", 10)])
    assert set(kinds(mode, clock, range(0, 20))) == {"fb_week", "fb_bye"}
    mode, clock = build([pregame()], favourite="NYG", rotation=[("fb_week", 10)])
    assert set(kinds(mode, clock, range(0, 20))) == {"fb_week"}


def test_no_favourite_means_no_idle_rotation():
    register("fb_preview", "fb_week")
    mode, _ = build([pregame()], favourite="")
    assert mode.scene().kind == "fb_scores"


def test_an_empty_slate_shows_the_clock_or_no_games():
    mode, _ = build([], favourite="")
    assert mode.scene().kind == "clock"
    mode, _ = build([], rotation=[("fb_week", 10)])
    assert mode.scene().kind == "fb_no_games"


def test_a_64px_panel_skips_the_idle_screens():
    register("fb_countdown", "fb_preview", "fb_final")
    utc = Utc(datetime(2026, 11, 22, 17, 30, tzinfo=UTC))
    mode, _ = build([nyg_game("pre")], utc=utc, wide=False)
    assert mode.scene().kind == "fb_scores"
    mode, _ = build([], wide=False)
    assert mode.scene().kind == "clock"
    mode, _ = build([], wide=False, rotation=[("fb_week", 10)])
    assert mode.scene().kind == "fb_no_games"


def test_a_live_game_nobody_follows_does_not_stop_the_idle_rotation():
    register("fb_preview")
    other = game("MIA", "IND", "in", 3, 3, game_id=2)
    mode, _ = build([other, pregame()], rotation=[("fb_preview", 5)])
    assert mode.scene().kind == "fb_preview"


def test_football_screens_live_in_the_one_rotation_list_and_round_trip_through_the_file(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text("[football]\nshow_bye = false\n")
    Settings.load(path).save(
        {
            "rotation": [
                {"screen": "fb_week", "seconds": 5},
                {"screen": "standings", "seconds": 8},
                {"screen": "clock", "seconds": 4},
            ],
            "football": {"final_hold_minutes": 30},
        }
    )
    settings = Settings.load(path)
    assert settings.rotation == [
        RotationEntry("fb_week", 5.0),
        RotationEntry("standings", 8.0),
        RotationEntry("clock", 4.0),
    ]
    assert (settings.football.final_hold_minutes, settings.football.show_bye) == (30.0, False)
    assert "[[rotation]]" in path.read_text() and "football.rotation" not in path.read_text()


def test_the_old_football_rotation_list_is_retired_with_a_warning(tmp_path, caplog):
    import logging

    path = tmp_path / "c.toml"
    path.write_text('[[football.rotation]]\nscreen = "fb_week"\nseconds = 5\n')
    with caplog.at_level(logging.WARNING):
        settings = Settings.load(path)
    assert settings.rotation == []
    assert any(
        "rotation" in r.getMessage() and "[[rotation]]" in r.getMessage() for r in caplog.records
    )


def test_bad_minutes_fall_back():
    cfg = FootballConfig(final_hold_minutes=-5, countdown_minutes="soon")
    assert (cfg.final_hold_minutes, cfg.countdown_minutes) == (60.0, 60.0)
    assert idle  # the module under test imports cleanly


# -- the screens the board adds by itself can be turned off (#443) -----------------------------


def test_the_countdown_can_be_turned_off():
    register("fb_countdown", "fb_preview")
    utc = Utc(datetime(2026, 11, 22, 17, 5, tzinfo=UTC))
    mode, _ = build([nyg_game("pre")], utc=utc, rotation=[("fb_preview", 5)], show_countdown=False)
    assert mode.scene().kind == "fb_preview"
    on, _ = build([nyg_game("pre")], utc=utc, rotation=[("fb_preview", 5)])
    assert on.scene().kind == "fb_countdown"


def test_the_final_hold_can_be_turned_off():
    register("fb_final", "fb_preview")
    for show, expected in ((True, "fb_final"), (False, "fb_preview")):
        clock = Clock(BASE)
        feed = IdleFeed([nyg_game("in")])
        feed.plays = lambda game_id: []
        feed.core_plays = lambda game_id: None
        cfg = fcfg(
            favourite_team="NYG", rotation=[{"screen": "fb_preview", "seconds": 5}], show_final=show
        )
        mode = FootballMode(
            client_factory=lambda feed=feed: feed, monotonic=clock, football=lambda cfg=cfg: cfg
        )
        mode.worker.poll_once()
        mode.scene()
        feed.games = [nyg_game("post")]
        mode.worker.poll_once()
        assert mode.scene().kind == expected, show


def test_the_bye_screen_can_be_turned_off():
    register("fb_bye", "fb_week")
    mode, clock = build([pregame()], favourite="CHI", rotation=[("fb_week", 10)], show_bye=False)
    assert set(kinds(mode, clock, range(0, 20))) == {"fb_week"}


# -- the shared "dates" screen (#524) -----------------------------------------------------------
# Two 12s rows make a 24s turn, which divides BASE like the other rotation tests' do.


def test_the_dates_screen_joins_the_football_rotation_while_a_date_is_near():
    from scoreboard.important_dates import DateView

    register("fb_preview")
    mom = DateView("MOM", "cake", 3, 8)
    mode, clock = build([pregame()], rotation=[("fb_preview", 12), ("dates", 12)], dates=[mom])
    assert kinds(mode, clock, [0, 11.9, 12, 23.9, 24]) == [
        "fb_preview", "fb_preview", "dates", "dates", "fb_preview",
    ]  # fmt: skip
    clock.t = BASE + 13
    assert mode.scene().date_views == (mom,)


def test_the_dates_screen_shares_its_seconds_between_dates_nearest_first():
    from scoreboard.important_dates import DateView

    register("fb_preview")
    first, second = DateView("MOM", "cake", 0), DateView("ANNIV", "heart", 4)
    mode, clock = build(
        [pregame()], rotation=[("fb_preview", 12), ("dates", 12)], dates=[first, second]
    )
    clock.t = BASE + 13
    assert mode.scene().date_views == (first,)
    clock.t = BASE + 19
    assert mode.scene().date_views == (second,)


def test_the_dates_screen_drops_out_with_nothing_near():
    register("fb_preview")
    mode, clock = build([pregame()], rotation=[("fb_preview", 12), ("dates", 12)])
    assert set(kinds(mode, clock, range(0, 30))) == {"fb_preview"}


# -- the shared "stocks" screen: painted in full, then scrolling left ------------------------


def test_the_stocks_screen_starts_painted_then_scrolls_left_until_its_slot_ends():
    from scoreboard.stocks import HOLD_SECONDS, StockView

    register("fb_preview")
    shown = tuple(
        StockView(sym, "123.45", "+1.00%", True) for sym in ("AAPL", "TSLA", "MSFT", "GOOG", "AMZN")
    )
    mode, clock = build([pregame()], rotation=[("fb_preview", 12), ("stocks", 12)], stocks=shown)

    def at(offset):
        clock.t = BASE + 12 + offset
        return mode.scene()

    first = at(0.1)
    assert first.kind == "stocks" and first.stock_views == shown
    assert first.scroll_px == 0 and not first.scrolling  # painted in full, resting
    moving = at(HOLD_SECONDS + 3)
    assert moving.scroll_px == 60 and moving.scrolling  # 3s at 20 px/s
    last = at(11.9)
    assert last.scrolling and last.scroll_px > moving.scroll_px  # still going when the slot ends
    assert at(12.1).kind == "fb_preview"  # then the turn moves on


def test_the_stocks_screen_drops_out_with_no_quotes():
    register("fb_preview")
    mode, clock = build([pregame()], rotation=[("fb_preview", 12), ("stocks", 12)])
    assert set(kinds(mode, clock, range(0, 30))) == {"fb_preview"}


def test_the_clock_keeps_its_place_in_the_list():
    """It used to be moved to the end of the turn."""
    register("fb_preview")
    mode, clock = build([pregame()], rotation=[("clock", 6), ("fb_preview", 8), ("clock", 6)])
    assert kinds(mode, clock, [0, 5.9, 6, 13.9, 14]) == [
        "clock",
        "clock",
        "fb_preview",
        "fb_preview",
        "clock",
    ]
