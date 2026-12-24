"""Holiday decorations (#237): calendar, config, fly-by timing, app wiring.

What the decorations look like is snapshotted in ``test_render.py``
alongside every other scene; this file is the logic around them.
"""

from __future__ import annotations

import logging
import random
from datetime import UTC, date, datetime, timedelta

import pytest

from scoreboard.app import ANIMATION_FRAME_INTERVAL, FRAME_INTERVAL, Scene, ScoreboardApp
from scoreboard.config import HolidayConfig, Settings
from scoreboard.display.ascii import AsciiCanvas
from scoreboard.display.holiday import (
    BUNNY,
    CANADA_FIREWORKS,
    CLOUD,
    COIN_GOLD,
    CONFETTI,
    FIREWORKS,
    FLAG_BLUE,
    FLAG_RED,
    FLYBY_SPEED,
    GHOST_BODY,
    GHOST_WIDTH,
    GROUNDHOG,
    GROUNDHOG_FUR,
    GROUNDHOG_SHADOW,
    HEART,
    HEART_OUTLINE,
    HEART_PINK,
    HEART_RED,
    HOLIDAY_NAMES,
    HOLIDAYS,
    LEPRECHAUN,
    LEPRECHAUN_FRAMES,
    NO_OVERLAY_SCENES,
    PRESENT_COLOURS,
    PUMPKIN,
    SANTA,
    SLEIGH,
    SLEIGH_GAP_SECONDS,
    SMALL_PRESENT,
    SNOW,
    SNOW_BAND,
    SUN,
    TURKEY,
    US_FIREWORKS,
    HolidayOverlay,
    active_holiday,
    christmas_countdown,
    easter_sunday,
    egg_teams,
    is_sleigh_night,
    thanksgiving_countdown,
)
from scoreboard.display.matrix import Backend
from scoreboard.display.teams import TEAM_COLORS, team_color, team_secondary_color
from test_app import FakeClient, FakeClockSource, FakeGraphics, FakeMatrix, FakeOptions

W, H = 128, 32
HALLOWEEN = HOLIDAYS["halloween"]
CROSSING_SECONDS = (W + GHOST_WIDTH) / FLYBY_SPEED


def draw(
    overlay: HolidayOverlay,
    now: float,
    kind: str = "game",
    holiday=HALLOWEEN,
    gap=(60, 60),
    day: date | None = None,
):
    canvas = AsciiCanvas(W, H)
    moving = overlay.draw(
        canvas,
        scene_kind=kind,
        holiday=holiday,
        now=now,
        width=W,
        height=H,
        min_gap_seconds=gap[0],
        max_gap_seconds=gap[1],
        day=day,
    )
    return moving, canvas


def ghost_pixels(canvas: AsciiCanvas) -> dict:
    return {p: c for p, c in canvas.pixels.items() if c == GHOST_BODY}


# -- calendar -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 9, 30), None),
        (date(2026, 10, 1), "halloween"),
        (date(2026, 10, 31), "halloween"),
        (date(2026, 11, 1), "thanksgiving"),
    ],
)
def test_halloween_window_is_all_of_october(day, expected):
    found = active_holiday(HOLIDAY_NAMES, day)
    assert (found.name if found else None) == expected


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 10, 31), None),
        (date(2026, 11, 1), "thanksgiving"),
        (date(2026, 11, 26), "thanksgiving"),
        (date(2026, 11, 27), None),
        (date(2026, 12, 1), None),
        (date(2025, 11, 27), "thanksgiving"),
    ],
)
def test_us_thanksgiving_runs_from_november_first_to_the_day(day, expected):
    found = active_holiday(["thanksgiving"], day)
    assert (found.name if found else None) == expected


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        # 2026: 2nd Monday of October is the 12th, so Fri 9th - Mon 12th.
        (date(2026, 10, 8), None),
        (date(2026, 10, 9), "thanksgiving_ca"),
        (date(2026, 10, 12), "thanksgiving_ca"),
        (date(2026, 10, 13), None),
        # 2025: Mon Oct 13, so Fri 10th - Mon 13th.
        (date(2025, 10, 9), None),
        (date(2025, 10, 13), "thanksgiving_ca"),
    ],
)
def test_canadian_thanksgiving_is_the_long_weekend(day, expected):
    found = active_holiday(["thanksgiving_ca"], day)
    assert (found.name if found else None) == expected


@pytest.mark.parametrize(
    ("themes", "day", "expected"),
    [
        (HOLIDAY_NAMES, date(2026, 10, 10), "thanksgiving_ca"),
        (HOLIDAY_NAMES, date(2026, 10, 13), "halloween"),
        (["halloween"], date(2026, 10, 10), "halloween"),
    ],
)
def test_canadian_thanksgiving_wins_its_weekend_over_halloween(themes, day, expected):
    assert active_holiday(themes, day).name == expected


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 11, 30), None),
        (date(2026, 12, 1), "christmas"),
        (date(2026, 12, 26), "christmas"),
        (date(2026, 12, 27), None),
    ],
)
def test_christmas_runs_december_first_to_boxing_day(day, expected):
    found = active_holiday(HOLIDAY_NAMES, day)
    assert (found.name if found else None) == expected


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 12, 26), "christmas"),
        (date(2026, 12, 30), None),
        (date(2026, 12, 31), "new_year"),
        (date(2027, 1, 1), "new_year"),
        (date(2027, 1, 2), None),
    ],
)
def test_new_years_wraps_the_year(day, expected):
    found = active_holiday(HOLIDAY_NAMES, day)
    assert (found.name if found else None) == expected


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2027, 2, 6), None),
        (date(2027, 2, 7), "valentines"),
        (date(2027, 2, 14), "valentines"),
        (date(2027, 2, 15), None),
    ],
)
def test_valentines_is_the_week_up_to_the_fourteenth(day, expected):
    found = active_holiday(HOLIDAY_NAMES, day)
    assert (found.name if found else None) == expected


@pytest.mark.parametrize(
    ("day", "expected"),
    [(date(2027, 2, 1), None), (date(2027, 2, 2), "groundhog"), (date(2027, 2, 3), None)],
)
def test_groundhog_day_is_one_day(day, expected):
    found = active_holiday(HOLIDAY_NAMES, day)
    assert (found.name if found else None) == expected


#: Fixed by the year seed (see GROUNDHOG.sees_shadow); pinned here so a
#: change to the seed is a deliberate, visible test change.
SHADOW_YEAR, SPRING_YEAR = date(2027, 2, 2), date(2026, 2, 2)


def test_shadow_is_decided_once_per_year_and_varies_between_years():
    assert GROUNDHOG.sees_shadow(SHADOW_YEAR) is True
    assert GROUNDHOG.sees_shadow(SPRING_YEAR) is False
    verdicts = {GROUNDHOG.sees_shadow(date(y, 2, 2)) for y in range(2025, 2035)}
    assert verdicts == {True, False}


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2027, 3, 13), None),
        (date(2027, 3, 14), "st_patricks"),
        (date(2027, 3, 17), "st_patricks"),
        (date(2027, 3, 18), None),
    ],
)
def test_st_patricks_is_the_days_up_to_the_seventeenth(day, expected):
    found = active_holiday(HOLIDAY_NAMES, day)
    assert (found.name if found else None) == expected


@pytest.mark.parametrize(
    ("year", "expected"),
    [
        (2024, date(2024, 3, 31)),
        (2025, date(2025, 4, 20)),
        (2026, date(2026, 4, 5)),
        (2027, date(2027, 3, 28)),
        (2038, date(2038, 4, 25)),  # the latest Easter can fall
        (2285, date(2285, 3, 22)),  # the earliest
    ],
)
def test_easter_sunday(year, expected):
    assert easter_sunday(year) == expected


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2027, 3, 21), None),
        (date(2027, 3, 22), "easter"),
        (date(2027, 3, 28), "easter"),
        (date(2027, 3, 29), None),
        (date(2025, 4, 14), "easter"),
        (date(2025, 4, 13), None),
    ],
)
def test_easter_is_the_week_up_to_easter_sunday(day, expected):
    found = active_holiday(HOLIDAY_NAMES, day)
    assert (found.name if found else None) == expected


def test_st_patricks_wins_the_rare_overlap_with_easter_week():
    # 2008: Easter Sunday was Mar 23, so its week began on the 17th.
    assert active_holiday(HOLIDAY_NAMES, date(2008, 3, 17)).name == "st_patricks"
    assert active_holiday(HOLIDAY_NAMES, date(2008, 3, 18)).name == "easter"


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2027, 6, 30), None),
        (date(2027, 7, 1), "canada_day"),
        (date(2027, 7, 2), None),
        (date(2027, 7, 4), "july_4th"),
        (date(2027, 7, 5), None),
    ],
)
def test_canada_day_and_july_4th(day, expected):
    found = active_holiday(HOLIDAY_NAMES, day)
    assert (found.name if found else None) == expected


def test_canada_day_is_opt_in_like_canadian_thanksgiving():
    assert "canada_day" not in Settings().holiday.themes
    assert active_holiday(Settings().holiday.themes, date(2027, 7, 1)) is None


def test_flag_fireworks_reuse_the_new_year_show_in_flag_colours():
    for show in (US_FIREWORKS, CANADA_FIREWORKS):
        assert [r.x for r in show.rockets] == [r.x for r in FIREWORKS.rockets]
        assert show.duration == FIREWORKS.duration
    us = {r.colour for r in US_FIREWORKS.rockets}
    ca = {r.colour for r in CANADA_FIREWORKS.rockets}
    assert FLAG_RED in us and any(c[2] > 200 and c[0] < 100 for c in us), "red, white and blue"
    assert ca == {FLAG_RED, (255, 255, 255)}, "red and white"


@pytest.mark.parametrize("name", ["july_4th", "canada_day"])
def test_a_flag_flies_either_side_of_the_clock(name):
    _, canvas = draw(HolidayOverlay(), 0.0, kind="clock", holiday=HOLIDAYS[name])
    reds = [x for (x, _), c in canvas.pixels.items() if c == FLAG_RED]
    assert min(reds) < 25 and max(reds) > W - 25
    blue = FLAG_BLUE in canvas.pixels.values()
    assert blue is (name == "july_4th"), "only the US flag has a blue canton"


def test_both_thanksgivings_share_the_turkey():
    assert HOLIDAYS["thanksgiving"].flyby is HOLIDAYS["thanksgiving_ca"].flyby is TURKEY


def test_an_unticked_holiday_never_shows_in_its_window():
    assert active_holiday([], date(2026, 10, 15)) is None


# -- config -------------------------------------------------------------------


def test_off_by_default_with_every_default_on_holiday_ticked():
    cfg = Settings().holiday
    assert cfg.enabled is False
    assert cfg.themes == [
        "halloween",
        "thanksgiving",
        "christmas",
        "new_year",
        "groundhog",
        "valentines",
        "st_patricks",
        "easter",
        "july_4th",
    ]
    assert "thanksgiving_ca" in HOLIDAY_NAMES, "known, just not ticked unasked"


def test_unknown_theme_warns_and_is_dropped(caplog):
    with caplog.at_level(logging.WARNING):
        cfg = HolidayConfig(themes=["Halloween", "arbor_day", "halloween"])
    assert cfg.themes == ["halloween"]
    assert "arbor_day" in caplog.text


def test_a_bare_string_theme_is_treated_as_a_one_item_list():
    assert HolidayConfig(themes="halloween").themes == ["halloween"]


def test_flyby_frequency_defaults_to_occasional():
    assert HolidayConfig().flyby_frequency == "occasional"
    assert HolidayConfig().flyby_gap_minutes == (10.0, 30.0)


@pytest.mark.parametrize(
    ("frequency", "gap"),
    [("rare", (30.0, 90.0)), ("occasional", (10.0, 30.0)), ("frequent", (5.0, 15.0))],
)
def test_each_flyby_frequency_is_half_to_one_and_a_half_times_its_average(frequency, gap):
    cfg = HolidayConfig(flyby_frequency=frequency)
    assert cfg.flyby_gap_minutes == gap
    low, high = gap
    assert high == 3 * low


def test_unknown_flyby_frequency_warns_and_falls_back(caplog):
    with caplog.at_level(logging.WARNING):
        cfg = HolidayConfig(flyby_frequency="constantly")
    assert cfg.flyby_frequency == "occasional"
    assert "constantly" in caplog.text


def test_flyby_frequency_is_case_insensitive():
    assert HolidayConfig(flyby_frequency=" Rare ").flyby_frequency == "rare"


def test_parsed_from_toml_section():
    settings = Settings.from_dict(
        {"holiday": {"enabled": True, "themes": ["halloween"], "flyby_frequency": "rare"}}
    )
    assert settings.holiday.enabled
    assert settings.holiday.flyby_frequency == "rare"


def test_old_flyby_minute_keys_are_ignored_and_logged_once(caplog, monkeypatch):
    """Retired, not typos (#277): one INFO line per process, never a warning."""
    from scoreboard import config

    monkeypatch.setattr(config, "_retired_logged", set())
    raw = {"holiday": {"flyby_min_minutes": 5, "flyby_max_minutes": 20}}
    with caplog.at_level(logging.INFO, logger="scoreboard.config"):
        settings = Settings.from_dict(raw)
        Settings.from_dict(raw)
    assert settings.holiday.flyby_frequency == "occasional"
    retired = [r for r in caplog.records if "retired config key" in r.getMessage()]
    assert sorted(r.args[0] for r in retired) == ["flyby_max_minutes", "flyby_min_minutes"]
    assert all(r.levelno == logging.INFO for r in retired)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_a_holiday_save_drops_the_old_flyby_minute_keys(tmp_path):
    path = tmp_path / "scoreboard.toml"
    path.write_text(
        "[holiday]\n"
        "enabled = true\n"
        "flyby_min_minutes = 5\n"
        "flyby_max_minutes = 20\n"
        "\n"
        "[scoreboard]\n"
        "rotate_seconds = 12\n"
    )
    Settings.load(path).save({"holiday": {"flyby_frequency": "rare"}})
    text = path.read_text()
    assert "flyby_min_minutes" not in text
    assert "flyby_max_minutes" not in text
    reloaded = Settings.load(path)
    assert reloaded.holiday.enabled
    assert reloaded.holiday.flyby_frequency == "rare"
    assert reloaded.scoreboard.rotate_seconds == 12


def test_saving_another_section_leaves_retired_holiday_keys_alone(tmp_path):
    """Only the section being saved is cleaned; nothing else is touched."""
    path = tmp_path / "scoreboard.toml"
    path.write_text("[holiday]\nflyby_min_minutes = 5\n")
    Settings.load(path).save({"scoreboard": {"favourite_team": "TOR"}})
    assert "flyby_min_minutes = 5" in path.read_text()


def test_a_typo_still_warns_every_time(caplog):
    with caplog.at_level(logging.WARNING):
        Settings.from_dict({"holiday": {"flyby_frequncy": "rare"}})
        Settings.from_dict({"holiday": {"flyby_frequncy": "rare"}})
    assert caplog.text.count("Ignoring unknown config key 'flyby_frequncy'") == 2


# -- fly-by timing ------------------------------------------------------------


def test_first_flyby_waits_a_random_gap_inside_the_configured_range():
    overlay = HolidayOverlay(random.Random(7))
    assert draw(overlay, 0.0, gap=(300, 1200))[0] is False
    due = overlay._next_flyby_at
    assert 300 <= due <= 1200
    assert draw(overlay, due - 0.01)[0] is False
    assert draw(overlay, due)[0] is True


def test_flyby_crosses_right_to_left_then_schedules_the_next():
    overlay = HolidayOverlay(random.Random(1))
    overlay.start_flyby(0.0)
    xs = []
    t = 0.0
    while t < CROSSING_SECONDS + 1:
        moving, canvas = draw(overlay, t, gap=(300, 300))
        assert canvas.out_of_bounds == [], f"off-panel write at t={t}"
        if not moving:
            break
        if ghost := ghost_pixels(canvas):  # the first frame is still just off the edge
            xs.append(min(x for x, _ in ghost))
        t += ANIMATION_FRAME_INTERVAL
    assert xs == sorted(xs, reverse=True), "always moving left"
    assert xs[0] > W - GHOST_WIDTH and xs[-1] == 0, "enters and leaves off the edges"
    assert t == pytest.approx(CROSSING_SECONDS, abs=0.1)
    assert overlay._next_flyby_at == pytest.approx(t + 300)


@pytest.mark.parametrize("kind", sorted(NO_OVERLAY_SCENES))
def test_nothing_draws_on_scoring_or_setup_scenes(kind):
    overlay = HolidayOverlay()
    overlay.start_flyby(0.0)
    moving, canvas = draw(overlay, 2.0, kind=kind)
    assert moving is False
    assert canvas.pixels == {}


def test_a_due_flyby_waits_for_an_allowed_scene_to_start():
    overlay = HolidayOverlay(random.Random(3))
    draw(overlay, 0.0, gap=(60, 60))
    assert draw(overlay, 61.0, kind="goal")[0] is False
    assert overlay._flyby_started is None, "must not start under a goal"
    assert draw(overlay, 62.0, kind="game")[0] is True
    assert overlay._flyby_started == 62.0


def test_out_of_season_forgets_the_schedule():
    overlay = HolidayOverlay()
    overlay.start_flyby(0.0)
    moving, canvas = draw(overlay, 1.0, holiday=None)
    assert (moving, canvas.pixels) == (False, {})
    assert overlay._flyby_started is None
    assert overlay._next_flyby_at is None


def test_turkey_walks_along_the_bottom_edge_without_leaving_the_panel():
    overlay = HolidayOverlay()
    overlay.start_flyby(0.0)
    turkey = HOLIDAYS["thanksgiving"]
    t, rows = 0.0, set()
    while True:
        moving, canvas = draw(overlay, t, holiday=turkey)
        assert canvas.out_of_bounds == [], f"off-panel write at t={t}"
        if not moving:
            break
        rows |= {y for _, y in canvas.pixels}
        t += ANIMATION_FRAME_INTERVAL
    assert max(rows) == H - 1, "feet on the bottom row"
    assert min(rows) == H - TURKEY.height
    assert t == pytest.approx((W + TURKEY.width) / TURKEY.speed, abs=0.1)


def presents_on(canvas: AsciiCanvas) -> int:
    """How many dropped presents are on the ground.

    By box colour on the bottom row: each present's "CCrCC" base has four
    box pixels there, and Santa (boots on that row) shares none of them --
    unlike the bow row, which his body crosses in matching red and gold.
    """
    boxes = {dict(colours)["C"] for colours in PRESENT_COLOURS}
    bottom = [c for (_, y), c in canvas.pixels.items() if y == H - 1 and c in boxes]
    return len(bottom) // (len(SMALL_PRESENT[-1]) - 1)


def test_santa_drops_presents_behind_him_and_they_linger_after_he_leaves():
    overlay = HolidayOverlay()
    overlay.start_flyby(0.0)
    christmas = HOLIDAYS["christmas"]
    t, counts, santa_gone_at = 0.0, [], None
    while True:
        moving, canvas = draw(overlay, t, holiday=christmas)
        assert canvas.out_of_bounds == [], f"off-panel write at t={t}"
        if not moving:
            break
        counts.append(presents_on(canvas))
        if santa_gone_at is None and W - round(t * SANTA.speed) + SANTA.width <= 0:
            santa_gone_at = t
        t += ANIMATION_FRAME_INTERVAL
    assert counts[0] == 0, "nothing on the ground before he's walked anywhere"
    assert counts == sorted(counts), "presents only ever accumulate during a pass"
    assert counts[-1] >= 4
    assert t - santa_gone_at == pytest.approx(SANTA.linger_seconds, abs=0.1)


def test_snow_falls_only_in_the_side_bands_and_keeps_moving():
    overlay = HolidayOverlay()
    christmas = HOLIDAYS["christmas"]
    frames = [draw(overlay, t, kind="clock", holiday=christmas)[1] for t in (0.0, 0.5, 1.0)]
    for canvas in frames:
        flakes = [p for p, c in canvas.pixels.items() if c == SNOW]
        assert flakes, "some snow on screen"
        assert all(x <= SNOW_BAND + 1 or x >= W - SNOW_BAND - 1 for x, _ in flakes)
    snow = [{p for p, c in f.pixels.items() if c == SNOW} for f in frames]
    assert snow[0] != snow[1] != snow[2], "it actually falls"


def test_snow_alone_never_speeds_up_the_loop():
    overlay = HolidayOverlay()
    moving, _ = draw(overlay, 0.0, kind="clock", holiday=HOLIDAYS["christmas"], gap=(600, 600))
    assert moving is False


def test_fireworks_show_bursts_every_rocket_then_schedules_the_next():
    overlay = HolidayOverlay(random.Random(5))
    overlay.start_flyby(0.0)
    new_year = HOLIDAYS["new_year"]
    t, seen = 0.0, set()
    while True:
        moving, canvas = draw(overlay, t, holiday=new_year, gap=(300, 300))
        assert canvas.out_of_bounds == [], f"off-panel write at t={t}"
        if not moving:
            break
        seen |= set(canvas.pixels.values())
        t += ANIMATION_FRAME_INTERVAL
    assert t == pytest.approx(FIREWORKS.duration, abs=0.1)
    for rocket in FIREWORKS.rockets:
        assert rocket.colour in seen, f"{rocket.colour} never burst at full colour"
    assert overlay._next_flyby_at == pytest.approx(t + 300)


def test_confetti_twinkles_in_the_side_bands_without_the_fast_loop():
    overlay = HolidayOverlay()
    new_year = HOLIDAYS["new_year"]
    frames = []
    for t in (0.0, 0.5, 1.0):
        moving, canvas = draw(overlay, t, kind="clock", holiday=new_year, gap=(600, 600))
        assert moving is False
        frames.append({p for p, c in canvas.pixels.items() if c in CONFETTI})
    assert all(frames), "some confetti lit every frame"
    assert frames[0] != frames[1] != frames[2], "it twinkles"
    for dots in frames:
        assert all(x <= SNOW_BAND + 1 or x >= W - SNOW_BAND - 1 for x, _ in dots)


def test_flying_heart_is_outlined_so_it_shows_over_a_red_logo():
    for frame in HEART.frames:
        rows = list(frame)
        for y, row in enumerate(rows):
            for x, ch in enumerate(row):
                if ch == "R":
                    neighbours = [
                        rows[y + dy][x + dx] for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
                    ]
                    assert "." not in neighbours, f"red pixel at {x},{y} touches the background"
    assert dict(HEART.palette)["o"] == HEART_OUTLINE


def test_heart_floats_across_without_leaving_the_panel():
    overlay = HolidayOverlay()
    overlay.start_flyby(0.0)
    t = 0.0
    while True:
        moving, canvas = draw(overlay, t, holiday=HOLIDAYS["valentines"])
        assert canvas.out_of_bounds == [], f"off-panel write at t={t}"
        if not moving:
            break
        t += ANIMATION_FRAME_INTERVAL
    assert t == pytest.approx((W + HEART.width) / HEART.speed, abs=0.1)


def test_corner_hearts_beat_out_of_step_without_the_fast_loop():
    overlay = HolidayOverlay()
    sizes = []
    for t in (0.0, 0.5):
        moving, canvas = draw(overlay, t, kind="clock", holiday=HOLIDAYS["valentines"])
        assert moving is False
        red = sum(1 for c in canvas.pixels.values() if c == HEART_RED)
        pink = sum(1 for c in canvas.pixels.values() if c == HEART_PINK)
        sizes.append((red, pink))
    (red0, pink0), (red1, pink1) = sizes
    assert red0 != red1 and pink0 != pink1, "both beat"
    assert (red0 > red1) != (pink0 > pink1), "out of step"


def run_groundhog(day: date) -> tuple[float, bool, int]:
    """(how long it lasted, whether a shadow ever appeared, lowest fur row)."""
    overlay = HolidayOverlay()
    overlay.start_flyby(0.0)
    t, saw_shadow, lowest = 0.0, False, 0
    while True:
        moving, canvas = draw(overlay, t, holiday=HOLIDAYS["groundhog"], day=day)
        assert canvas.out_of_bounds == [], f"off-panel write at t={t}"
        if not moving:
            return t, saw_shadow, lowest
        colours = canvas.pixels.items()
        saw_shadow |= any(c == GROUNDHOG_SHADOW for _, c in colours)
        lowest = max([lowest, *(y for (_, y), c in colours if c == GROUNDHOG_FUR)])
        t += ANIMATION_FRAME_INTERVAL


def test_shadow_year_startles_and_ducks_fast():
    lasted, saw_shadow, lowest = run_groundhog(SHADOW_YEAR)
    assert saw_shadow
    assert lasted == pytest.approx(GROUNDHOG.duration(True), abs=0.1)
    assert lowest < H - len(GROUNDHOG.mound), "never drawn in front of the mound"


def test_spring_year_has_no_shadow_and_stays_up_longer():
    lasted, saw_shadow, _ = run_groundhog(SPRING_YEAR)
    assert not saw_shadow
    assert lasted == pytest.approx(GROUNDHOG.duration(False), abs=0.1)
    assert GROUNDHOG.duration(False) > GROUNDHOG.duration(True)


@pytest.mark.parametrize(
    ("day", "verdict", "other"), [(SHADOW_YEAR, SUN, CLOUD), (SPRING_YEAR, CLOUD, SUN)]
)
def test_clock_shows_the_verdict(day, verdict, other):
    _, canvas = draw(HolidayOverlay(), 0.0, kind="clock", holiday=HOLIDAYS["groundhog"], day=day)
    colours = set(canvas.pixels.values())
    assert verdict in colours and other not in colours


def test_leprechaun_is_outlined_against_green_logos():
    """No green pixel of the walker touches the background directly."""
    for rows in LEPRECHAUN.frames:
        for y, row in enumerate(rows):
            for x, ch in enumerate(row):
                if ch in "GHC":
                    neighbours = [
                        rows[y + dy][x + dx] for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
                    ]
                    assert "." not in neighbours, f"{ch} at {x},{y} touches the background"
    assert len(LEPRECHAUN.frames[0]) == len(LEPRECHAUN_FRAMES[0]) + 2


def test_leprechaun_collects_a_row_of_gold_coins_with_a_sparkle():
    """Reverse of Santa: the coins start on the ground and only disappear.

    Counted on the ground alone -- with him drawn over them, his alternating
    legs cover a coin he's standing near by a pixel more or less per frame.
    """
    counts = []
    for travelled in range(0, W + LEPRECHAUN.width + 1):
        canvas = AsciiCanvas(W, H)
        LEPRECHAUN._draw_drops(canvas, travelled, W, H, sparkles=False)
        counts.append(list(canvas.pixels.values()).count(COIN_GOLD))
    assert counts[0] > 0, "a row of coins waiting from the start"
    assert counts == sorted(counts, reverse=True), "coins only ever get picked up"
    assert counts[-1] == 0, "he collects every one"

    # A sparkle right after the first pickup, gone shortly after.
    first = LEPRECHAUN.drop_spacing
    for travelled, expected in ((first, True), (first + 2, True), (first + 10, False)):
        canvas = AsciiCanvas(W, H)
        LEPRECHAUN._draw_drops(canvas, travelled, W, H, sparkles=True)
        assert bool(canvas.pixels) is expected, f"sparkle at travelled={travelled}"

    overlay = HolidayOverlay()
    overlay.start_flyby(0.0)
    t = 0.0
    while True:
        moving, canvas = draw(overlay, t, holiday=HOLIDAYS["st_patricks"])
        assert canvas.out_of_bounds == [], f"off-panel write at t={t}"
        if not moving:
            break
        t += ANIMATION_FRAME_INTERVAL


def test_bunny_hops_along_the_bottom_and_is_outlined_in_black():
    for rows in BUNNY.frames:
        for y, row in enumerate(rows):
            for x, ch in enumerate(row):
                if ch in "WPT":
                    neighbours = [
                        rows[y + dy][x + dx] for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
                    ]
                    assert "." not in neighbours, f"{ch} at {x},{y} touches the background"
    assert dict(BUNNY.palette)["o"] == (0, 0, 0), "an unlit LED, not a colour"

    overlay = HolidayOverlay()
    overlay.start_flyby(0.0)
    t, tops = 0.0, set()
    while True:
        moving, canvas = draw(overlay, t, holiday=HOLIDAYS["easter"])
        assert canvas.out_of_bounds == [], f"off-panel write at t={t}"
        if not moving:
            break
        x = W - round(t * BUNNY.speed)
        if 0 <= x <= W - BUNNY.width:  # whole bunny on-panel, not half-entered
            tops.add(min(y for _, y in canvas.pixels))
        t += ANIMATION_FRAME_INTERVAL
    ground = H - BUNNY.height + 1  # its top row when standing (the outline is unlit)
    assert max(tops) == ground, "lands on the ground"
    assert ground - min(tops) >= 4, "and actually leaves it, by a visible amount"


def test_easter_basket_is_the_favourite_plus_three_teams_that_change_daily():
    days = [date(2027, 3, d) for d in range(22, 29)]
    baskets = [egg_teams("NSH", d) for d in days]
    for basket in baskets:
        assert basket[0] == "NSH", "the favourite's egg comes first"
        assert len(set(basket)) == 4 and "NSH" not in basket[1:]
        assert all(team in TEAM_COLORS for team in basket)
    assert len({b[1:] for b in baskets}) > 1, "a different trio on different days"
    assert egg_teams("NSH", days[0]) == egg_teams("NSH", days[0]), "steady within a day"
    assert len(set(egg_teams("", days[0]))) == 4, "no favourite: four teams, no repeats"


def test_eggs_are_drawn_in_team_colours_either_side_of_the_clock():
    day = date(2027, 3, 27)
    overlay = HolidayOverlay()
    canvas = AsciiCanvas(W, H)
    overlay.draw(
        canvas,
        scene_kind="clock",
        holiday=HOLIDAYS["easter"],
        now=0.0,
        width=W,
        height=H,
        min_gap_seconds=600,
        max_gap_seconds=600,
        day=day,
        favourite="NSH",
    )
    nsh = [x for (x, _), c in canvas.pixels.items() if c == team_color("NSH")]
    assert nsh and max(nsh) < 20, "the Preds egg, gold, on the far left"
    assert team_secondary_color("NSH") in canvas.pixels.values(), "with its blue pattern"
    others = egg_teams("NSH", day)[1:]
    right = {c for (x, _), c in canvas.pixels.items() if x > W - 20}
    assert {team_color(t) for t in others[1:]} <= right


def test_pumpkins_only_on_idle_scenes():
    overlay = HolidayOverlay()
    _, clock = draw(overlay, 0.0, kind="clock")
    _, game = draw(overlay, 0.0, kind="game")
    assert PUMPKIN in clock.pixels.values()
    assert PUMPKIN not in game.pixels.values()


# -- app wiring ---------------------------------------------------------------


@pytest.fixture
def holiday_app():
    src = FakeClockSource()
    settings = Settings()
    settings.holiday = HolidayConfig(enabled=True)
    now = {"t": datetime(2026, 10, 10, 18, 0, tzinfo=UTC)}
    app = ScoreboardApp(
        settings,
        client=FakeClient([]),
        backend=Backend("fake", FakeMatrix, FakeOptions, FakeGraphics),
        clock=lambda: now["t"],
        monotonic=src.monotonic,
        sleep=src.sleep,
    )
    app.holiday_overlay = HolidayOverlay(random.Random(0))
    return app, src, now


def test_active_only_when_enabled_and_in_season(holiday_app):
    app, _src, now = holiday_app
    assert app.active_holiday() is HALLOWEEN
    app.settings.holiday.enabled = False
    assert app.active_holiday() is None
    app.settings.holiday.enabled = True
    now["t"] = datetime(2026, 12, 28, 18, 0, tzinfo=UTC)
    assert app.active_holiday() is None


def test_season_follows_the_board_timezone_not_utc(holiday_app):
    app, _src, now = holiday_app
    # 02:00 UTC on Nov 1 is still the evening of Oct 31 in Chicago.
    now["t"] = datetime(2026, 11, 1, 2, 0, tzinfo=UTC)
    assert app.active_holiday() is HALLOWEEN


def test_loop_speeds_up_only_while_a_flyby_is_crossing(holiday_app):
    app, src, _now = holiday_app
    app.renderer.draw_message = lambda *a: None
    app.draw_scene(Scene("no_games"))
    assert app.frame_interval() == FRAME_INTERVAL

    app.holiday_overlay.start_flyby(src.now)
    app.draw_scene(Scene("no_games"))
    assert app.frame_interval() == ANIMATION_FRAME_INTERVAL

    src.sleep(CROSSING_SECONDS + 1)
    app.draw_scene(Scene("no_games"))
    assert app.frame_interval() == FRAME_INTERVAL


@pytest.mark.parametrize(
    ("frequency", "gap_seconds"),
    [("rare", (1800, 5400)), ("occasional", (600, 1800)), ("frequent", (300, 900))],
)
def test_overlay_gets_the_chosen_frequencys_gap(holiday_app, frequency, gap_seconds):
    app, _src, _now = holiday_app
    app.renderer.draw_message = lambda *a: None
    app.settings.holiday.flyby_frequency = frequency
    seen = {}
    real_draw = app.holiday_overlay.draw

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return real_draw(*args, **kwargs)

    app.holiday_overlay.draw = spy
    app.draw_scene(Scene("no_games"))
    assert (seen["min_gap_seconds"], seen["max_gap_seconds"]) == gap_seconds


def test_night_blanking_drops_back_to_the_slow_loop(holiday_app):
    app, src, _now = holiday_app
    app.renderer.draw_message = lambda *a: None
    app.holiday_overlay.start_flyby(src.now)
    app.draw_scene(Scene("no_games"))
    assert app.frame_interval() == ANIMATION_FRAME_INTERVAL

    app._night_mode_active = lambda: True
    app.settings.night_mode.dim_brightness = 0
    app.draw()
    assert app.frame_interval() == FRAME_INTERVAL


# -- the Christmas tree screen (#243) ---------------------------------------------


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 11, 30), None),
        (date(2026, 12, 1), ("24 DAYS", "TO CHRISTMAS")),
        (date(2026, 12, 13), ("12 DAYS", "TO CHRISTMAS")),
        (date(2026, 12, 24), ("1 DAY", "TO CHRISTMAS")),
        (date(2026, 12, 25), ("MERRY", "CHRISTMAS")),
        (date(2026, 12, 26), None),
    ],
)
def test_christmas_countdown(day, expected):
    assert christmas_countdown(day) == expected


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 10, 31), None),
        (date(2026, 11, 1), ("25 DAYS", "TO THANKSGIVING")),
        (date(2026, 11, 19), ("7 DAYS", "TO THANKSGIVING")),
        (date(2026, 11, 25), ("1 DAY", "TO THANKSGIVING")),
        (date(2026, 11, 26), ("HAPPY", "THANKSGIVING")),
        (date(2026, 11, 27), None),
        (date(2026, 12, 1), None),
        # The 4th Thursday moves: Nov 27 in 2025, Nov 23 in 2028.
        (date(2025, 11, 27), ("HAPPY", "THANKSGIVING")),
        (date(2028, 11, 23), ("HAPPY", "THANKSGIVING")),
    ],
)
def test_thanksgiving_countdown(day, expected):
    assert thanksgiving_countdown(day) == expected


def test_the_countdown_screens_never_overlap_so_one_row_serves_both():
    day = date(2026, 11, 1)
    while day <= date(2026, 12, 31):
        assert not (thanksgiving_countdown(day) and christmas_countdown(day)), day
        day += timedelta(days=1)


def test_holiday_rotation_screen_is_the_turkey_in_november_until_thanksgiving(holiday_app):
    app, _src, now = holiday_app
    now["t"] = datetime(2026, 11, 19, 18, 0, tzinfo=UTC)
    assert app._rotation_screen_scene("holiday", None, None) == Scene("thanksgiving")
    now["t"] = datetime(2026, 11, 26, 18, 0, tzinfo=UTC)
    assert app._rotation_screen_scene("holiday", None, None) == Scene("thanksgiving")
    now["t"] = datetime(2026, 11, 27, 18, 0, tzinfo=UTC)
    assert app._rotation_screen_scene("holiday", None, None) is None, "the day after: skipped"
    now["t"] = datetime(2026, 12, 13, 18, 0, tzinfo=UTC)
    assert app._rotation_screen_scene("holiday", None, None) == Scene("christmas_tree")


@pytest.mark.parametrize(
    "switch_off",
    [
        lambda cfg: setattr(cfg, "enabled", False),
        lambda cfg: setattr(cfg, "themes", ["christmas"]),
    ],
    ids=["holiday-cheer-off", "thanksgiving-unticked"],
)
def test_the_turkey_screen_follows_the_holiday_cheer_switches(holiday_app, switch_off):
    app, _src, now = holiday_app
    now["t"] = datetime(2026, 11, 19, 18, 0, tzinfo=UTC)
    switch_off(app.settings.holiday)
    assert app._rotation_screen_scene("holiday", None, None) is None


def test_holiday_rotation_screen_is_the_tree_only_in_its_season(holiday_app):
    app, _src, now = holiday_app
    assert app._rotation_screen_scene("holiday", None, None) is None, "October: skipped"
    now["t"] = datetime(2026, 12, 13, 18, 0, tzinfo=UTC)
    assert app._rotation_screen_scene("holiday", None, None) == Scene("christmas_tree")
    now["t"] = datetime(2026, 12, 26, 18, 0, tzinfo=UTC)
    assert app._rotation_screen_scene("holiday", None, None) is None, "Boxing Day: skipped"


@pytest.mark.parametrize(
    "switch_off",
    [
        lambda cfg: setattr(cfg, "enabled", False),
        lambda cfg: setattr(cfg, "themes", ["halloween"]),
    ],
    ids=["holiday-cheer-off", "christmas-unticked"],
)
def test_holiday_rotation_screen_follows_the_holiday_cheer_switches(holiday_app, switch_off):
    app, _src, now = holiday_app
    now["t"] = datetime(2026, 12, 13, 18, 0, tzinfo=UTC)
    switch_off(app.settings.holiday)
    assert app._rotation_screen_scene("holiday", None, None) is None


def test_holiday_is_an_opt_in_rotation_screen():
    from scoreboard.config import VALID_ROTATION_SCREENS

    settings = Settings.from_dict({"rotation": [{"screen": "holiday", "seconds": 10}]})
    assert [e.screen for e in settings.rotation] == ["holiday"]
    assert "holiday" in VALID_ROTATION_SCREENS


# -- Christmas tree Easter eggs (#509) -----------------------------------------


def _tree_app(holiday_app, frequency="occasional"):
    app, src, now = holiday_app
    now["t"] = datetime(2026, 12, 13, 18, 0, tzinfo=UTC)
    app.settings.holiday.flyby_frequency = frequency
    return app, src


@pytest.mark.parametrize("frequency", ["rare", "occasional", "frequent"])
def test_tree_eggs_follow_the_holiday_frequency(holiday_app, frequency):
    from scoreboard.config import FLYBY_FREQUENCIES
    from scoreboard.display.holiday import TREE_EGGS

    app, src = _tree_app(holiday_app, frequency)
    shortest, longest = (m * 60 for m in FLYBY_FREQUENCIES[frequency].gap_minutes)
    assert app._tree_egg() is None, "nothing the moment the screen first appears"
    gap = app._tree_next_at - src.monotonic()
    assert shortest <= gap <= longest
    src.now += gap - 1
    assert app._tree_egg() is None, "not yet"
    src.now += 1
    kind, age = app._tree_egg()
    assert kind in {k for k, _w, _s in TREE_EGGS} and age == 0.0
    seconds = {k: s for k, _w, s in TREE_EGGS}[kind]
    src.now += seconds - 0.5
    assert app._tree_egg() == (kind, pytest.approx(seconds - 0.5))
    src.now += 1
    assert app._tree_egg() is None, "over after its own length"
    assert shortest <= app._tree_next_at - src.monotonic() <= longest


def test_a_rarer_setting_makes_the_tree_eggs_wait_longer(holiday_app):
    gaps = {}
    for frequency in ("frequent", "rare"):
        app, src = _tree_app(holiday_app, frequency)
        app.holiday_overlay.rng = random.Random(1)
        app._tree_next_at = None
        app._tree_egg()
        gaps[frequency] = app._tree_next_at - src.monotonic()
    assert gaps["rare"] > gaps["frequent"]


def test_the_tree_egg_waits_for_its_screen_once_it_is_due(holiday_app):
    app, src = _tree_app(holiday_app)
    app._tree_egg()
    src.now += 5 * 3600
    assert app._tree_started is None
    assert app._tree_egg()[1] == 0.0, "plays straight away when the tree comes up"


def test_the_pick_is_random_and_the_fire_is_the_rarest():
    from scoreboard.display.holiday import pick_tree_egg

    rng = random.Random(7)
    picks = [pick_tree_egg(rng) for _ in range(3000)]
    counts = {k: picks.count(k) for k in ("quote", "squirrel", "fire")}
    assert all(counts.values()), "all three come up"
    assert counts["fire"] < counts["squirrel"] < counts["quote"]


def test_squirrel_rises_looks_left_then_right_then_sinks():
    from scoreboard.display.holiday import SQUIRREL_HEIGHT, TREE_EGGS, squirrel_pose

    assert squirrel_pose(0.0) is None
    frame, rows = squirrel_pose(0.4)
    assert frame == 0 and 0 < rows < SQUIRREL_HEIGHT, "half out, looking left"
    assert squirrel_pose(1.5) == (0, SQUIRREL_HEIGHT)
    assert squirrel_pose(3.0) == (1, SQUIRREL_HEIGHT), "looking right"
    sinking = squirrel_pose(4.6)
    assert sinking is not None and sinking[1] < SQUIRREL_HEIGHT
    assert squirrel_pose(dict((k, s) for k, _w, s in TREE_EGGS)["squirrel"]) is None


def test_the_fire_script_is_one_function_of_age():
    from scoreboard.display.holiday import FIRE_SECONDS, TREE_EGGS, TREE_SKELETON, fire_colour

    assert dict((k, s) for k, _w, s in TREE_EGGS)["fire"] == FIRE_SECONDS
    assert fire_colour(0.0) == (90, 0, 0) and fire_colour(1.0) == (255, 255, 200)
    assert fire_colour(-5) == fire_colour(0.0) and fire_colour(9) == fire_colour(1.0)
    assert len(TREE_SKELETON) > 60, "a trunk and a good many twigs"


def _turkey_app(holiday_app, frequency="occasional"):
    app, src, now = holiday_app
    now["t"] = datetime(2026, 11, 19, 18, 0, tzinfo=UTC)
    app.settings.holiday.flyby_frequency = frequency
    return app, src


@pytest.mark.parametrize("frequency", ["rare", "occasional", "frequent"])
def test_the_turkey_runs_at_the_holiday_frequency_like_the_flybys(holiday_app, frequency):
    from scoreboard.config import FLYBY_FREQUENCIES
    from scoreboard.display.holiday import TURKEY_RUN_SECONDS

    app, src = _turkey_app(holiday_app, frequency)
    shortest, longest = (m * 60 for m in FLYBY_FREQUENCIES[frequency].gap_minutes)

    assert app._turkey_egg() is None, "nothing the moment the screen first appears"
    gap = app._turkey_next_at - src.monotonic()
    assert shortest <= gap <= longest, "the next run is due within the fly-by gap range"

    src.now += gap - 1
    assert app._turkey_egg() is None, "not yet"
    src.now += 1
    assert app._turkey_egg() == ("turkey", 0.0), "the first draw once it is due starts the run"
    src.now += TURKEY_RUN_SECONDS - 1
    kind, age = app._turkey_egg()
    assert kind == "turkey" and 0 < age < TURKEY_RUN_SECONDS
    src.now += 1
    assert app._turkey_egg() is None, "over after its 8 seconds"
    again = app._turkey_next_at - src.monotonic()
    assert shortest <= again <= longest, "and the next is scheduled from the same range"


def test_a_rarer_setting_makes_the_turkey_wait_longer(holiday_app):
    gaps = {}
    for frequency in ("frequent", "rare"):
        app, src = _turkey_app(holiday_app, frequency)
        app.holiday_overlay.rng = random.Random(1)  # the same draw, scaled by the preset
        app._turkey_next_at = None
        app._turkey_egg()
        gaps[frequency] = app._turkey_next_at - src.monotonic()
    assert gaps["rare"] > gaps["frequent"]


def test_the_turkey_waits_for_its_screen_once_it_is_due(holiday_app):
    # The timer runs on whatever else is up; the run starts when the screen next appears.
    app, src = _turkey_app(holiday_app)
    app._turkey_egg()
    src.now += 3 * 3600  # long past due, with the Thanksgiving screen not drawn at all
    assert app._turkey_started is None
    assert app._turkey_egg() == ("turkey", 0.0), "plays straight away when it comes up"


def test_the_turkey_schedule_never_runs_in_demo_mode(holiday_app):
    app, src = _turkey_app(holiday_app)
    app._demo_drawing = True
    src.now += 24 * 3600
    assert app._turkey_egg() is None
    assert app._turkey_next_at is None and app._turkey_started is None


def test_the_turkey_bolts_right_then_wanders_back_left():
    from scoreboard.display.holiday import TURKEY_HOME_X, TURKEY_RUN_SECONDS, turkey_pose

    assert turkey_pose(0.0, 128) == (TURKEY_HOME_X, False, 0, 0)
    startled = turkey_pose(0.3, 128)
    assert startled is not None and startled[2] > 0, "a startled hop"
    xs = [turkey_pose(t / 10, 128) for t in range(6, 24)]
    assert all(p is not None and p[1] for p in xs), "facing right while it runs"
    run_x = [p[0] for p in xs]
    assert run_x == sorted(run_x) and run_x[-1] > 100, "running off the right edge"
    exit_pose = turkey_pose(2.39, 128)
    assert exit_pose is not None and exit_pose[0] >= 126, "off the right edge as the run ends"
    assert turkey_pose(3.0, 128) is None, "off the panel"
    back = [turkey_pose(t / 10, 128) for t in range(34, 72)]
    assert all(p is not None and not p[1] for p in back), "facing left on the way back"
    back_x = [p[0] for p in back]
    assert back_x == sorted(back_x, reverse=True) and back_x[0] >= 126
    assert turkey_pose(TURKEY_RUN_SECONDS - 0.2, 128) == (TURKEY_HOME_X, False, 0, None)


def test_the_turkey_sheds_feathers_and_the_lettering_heals():
    from scoreboard.display.holiday import turkey_feathers, turkey_patches, turkey_text_shake

    assert turkey_feathers(0.2, 128, 32, 3) == [], "none before it runs"
    assert len(turkey_feathers(1.8, 128, 32, 3)) > 3, "a trail of them"
    assert turkey_feathers(7.0, 128, 32, 3) == [], "all down again"
    assert turkey_patches(0.3, 128) == []
    assert len(turkey_patches(2.6, 128)) > 5, "the words are blanked once it has passed"
    assert turkey_patches(6.5, 128) == [], "and every patch has repaired"
    assert turkey_text_shake(0.2) == (0, 0) and turkey_text_shake(5.0) == (0, 0)
    assert any(turkey_text_shake(t / 30) != (0, 0) for t in range(20, 80))


def test_the_turkey_run_holds_the_fast_loop_but_only_on_its_own_screen(holiday_app):
    from scoreboard.app import ANIMATION_FRAME_INTERVAL, FRAME_INTERVAL

    app, src, now = holiday_app
    now["t"] = datetime(2026, 11, 19, 18, 0, tzinfo=UTC)
    app.draw_scene(Scene("thanksgiving"))
    assert app.frame_interval() == FRAME_INTERVAL, "the plain screen is the normal 2fps loop"
    app._turkey_started = src.monotonic()  # a run in progress
    app.draw_scene(Scene("thanksgiving"))
    assert app.frame_interval() == ANIMATION_FRAME_INTERVAL
    # A tour phase for one egg never leaks into the other screen.
    app._egg_show = ("turkey", app.monotonic())
    assert app._tree_egg() is None
    app._egg_show = ("fire", app.monotonic())
    assert app._turkey_egg() is None


def test_only_the_squirrel_and_fire_hold_the_fast_loop(holiday_app):
    from scoreboard.app import ANIMATION_FRAME_INTERVAL, FRAME_INTERVAL

    app, src = _tree_app(holiday_app)
    scene = Scene("christmas_tree")
    for kind, fast in (("squirrel", True), ("fire", True), ("quote", False)):
        app._tree_kind, app._tree_seconds = kind, 60.0
        app._tree_started = src.monotonic()
        app.draw_scene(scene)
        expected = ANIMATION_FRAME_INTERVAL if fast else FRAME_INTERVAL
        assert app.frame_interval() == expected, kind
    app._tree_started = None
    app._tree_next_at = src.monotonic() + 3600
    app.draw_scene(scene)
    assert app.frame_interval() == FRAME_INTERVAL


def test_demo_mode_never_plays_a_tree_egg(holiday_app):
    app, src = _tree_app(holiday_app)
    app._demo_drawing = True
    src.now += 24 * 3600
    assert app._tree_egg() is None
    assert app._tree_next_at is None and app._tree_started is None


# The eggs are a surprise (owner's call), same family as the blowout (#326): kept out of the
# README, the screen guide and the demo. These fail if a later pass "completes" the guide.
@pytest.mark.parametrize("path", ["README.md", "screens.md", "src/scoreboard/demo.py"])
def test_tree_eggs_are_kept_out_of_the_guide_readme_and_demo(path):
    from pathlib import Path

    text = (Path(__file__).resolve().parent.parent / path).read_text().lower()
    for word in (
        "squirrel",
        "lots of sap",
        "griswold",
        "tree_egg",
        "turkey_egg",
        "turkey_pose",
        "roast_frames",
        "thanksgiving_roast",
        "thanksgiving_day",
        "grinch",
    ):
        assert word not in text, f"{word!r} must not appear in {path}"


def test_no_tree_egg_pictures_in_the_screen_guide():
    from pathlib import Path

    docs = Path(__file__).resolve().parent.parent / "docs" / "screens"
    assert not list(docs.glob("christmas_tree_*.png")) or all(
        p.name == "christmas_tree.png" for p in docs.glob("christmas_tree_*.png")
    )


def test_no_turkey_run_on_thanksgiving_day(holiday_app):
    """The bird is in the oven (#626): a due run neither draws nor holds the fast loop."""
    from scoreboard.app import FRAME_INTERVAL

    app, src, now = holiday_app
    now["t"] = datetime(2026, 11, 26, 18, 0, tzinfo=UTC)
    app._turkey_started = src.monotonic()  # a run in progress
    app.draw_scene(Scene("thanksgiving"))
    assert app.frame_interval() == FRAME_INTERVAL


# -- The Grinch stealing the Christmas clock's presents ----------------------------------------


def _clock_app(holiday_app, frequency="occasional"):
    app, src = _tree_app(holiday_app, frequency)
    return app, src


def test_the_grinch_takes_every_present_in_order_and_leaves_bare_corners():
    from scoreboard.display.holiday import (
        _draw_presents_and_snow,
        grinch_moving,
        grinch_position,
        grinch_seconds,
        grinch_stolen,
    )

    w, h = 128, 32
    end = grinch_seconds(w)
    assert grinch_position(0.0, w) > w, "he comes in from the right edge"
    counts = [grinch_stolen(t / 10, w) for t in range(int(end * 10))]
    assert counts == sorted(counts), "presents only ever go into the sack"
    assert counts[0] == 0 and counts[-1] == 6, "none before he arrives, all six by the end"
    assert grinch_moving(5.0, w) and not grinch_moving(end - 0.1, w), "the bare beat is slow"

    plain = AsciiCanvas(w, h)
    _draw_presents_and_snow(plain, 0.0, w, h, None, "")
    bare = AsciiCanvas(w, h)
    _draw_presents_and_snow(bare, 0.0, w, h, None, "", end - 0.1)
    assert not bare.out_of_bounds and len(bare.pixels) < len(plain.pixels)
    # Not a pixel of any present left, and none of the Grinch: just the snow.
    assert set(bare.pixels.values()) == {(190, 200, 230)}


def test_the_grinch_never_draws_off_the_panel_at_any_age_or_width():
    from scoreboard.display.holiday import _draw_presents_and_snow, grinch_seconds

    for w in (64, 128):
        for tenth in range(int(grinch_seconds(w) * 10) + 1):
            canvas = AsciiCanvas(w, 32)
            _draw_presents_and_snow(canvas, 1.0, w, 32, None, "", tenth / 10)
            assert not canvas.out_of_bounds, (w, tenth / 10)


def test_without_a_heist_the_christmas_corners_are_unchanged():
    from scoreboard.display.holiday import HOLIDAYS, _draw_presents_and_snow

    a, b = AsciiCanvas(128, 32), AsciiCanvas(128, 32)
    HOLIDAYS["christmas"].corners(a, 3.0, 128, 32, None, "")
    _draw_presents_and_snow(b, 3.0, 128, 32, None, "", None)
    assert a.pixels == b.pixels


def test_the_grinch_follows_the_holiday_frequency(holiday_app):
    from scoreboard.config import FLYBY_FREQUENCIES
    from scoreboard.display.holiday import grinch_seconds

    app, src = _clock_app(holiday_app)
    shortest, longest = (m * 60 for m in FLYBY_FREQUENCIES["occasional"].gap_minutes)
    assert app._grinch_egg() is None, "nothing the moment the clock first appears"
    gap = app._grinch_next_at - src.monotonic()
    assert shortest <= gap <= longest
    src.now += gap - 1
    assert app._grinch_egg() is None, "not yet"
    src.now += 1
    assert app._grinch_egg() == 0.0
    src.now += 0.5
    assert app._grinch_egg() == pytest.approx(0.5)
    src.now += grinch_seconds(128)
    # A frame this long after the last is capped, so the run carries on rather than ending unseen.
    assert 0.5 < app._grinch_egg() <= 1.5
    for _ in range(int(grinch_seconds(128) * 2) + 2):
        src.now += 0.5
        age = app._grinch_egg()
        if age is None:
            break
    assert age is None, "over after its own length"
    assert shortest <= app._grinch_next_at - src.monotonic() <= longest


def test_a_heist_cut_short_resumes_when_the_clock_comes_back(holiday_app):
    app, src = _clock_app(holiday_app)
    app._grinch_age, app._grinch_last = 4.0, src.monotonic()
    src.now += 600  # the clock was away for ten minutes
    assert app._grinch_egg() == pytest.approx(5.0), "picks up where it left off, not past the end"


def test_the_grinch_plays_on_the_christmas_clock_only(holiday_app):
    app, src = _clock_app(holiday_app)
    app._grinch_age, app._grinch_last = 6.0, src.monotonic()
    src.now += 0.5
    app.draw_scene(Scene("clock"))
    assert app._grinch_age > 6.0, "advanced by drawing the clock"
    assert app.frame_interval() == ANIMATION_FRAME_INTERVAL, "walking holds the fast loop"
    before = app._grinch_age
    src.now += 0.5
    app.draw_scene(Scene("christmas_tree"))
    assert app._grinch_age == before, "the tree screen does not run it"
    now = holiday_app[2]
    now["t"] = datetime(2026, 12, 28, 18, 0, tzinfo=UTC)
    app.draw_scene(Scene("clock"))
    assert app._grinch_age is None and app._grinch_next_at is None, "forgotten out of season"


def test_demo_mode_never_runs_the_grinch(holiday_app):
    app, src = _clock_app(holiday_app)
    app._demo_drawing = True
    src.now += 24 * 3600
    assert app._grinch_egg() is None
    assert app._grinch_age is None and app._grinch_next_at is None


# -- The Grinch taking a logo off a countdown, or a held final's score -----------------------------


def _scoreboard_scene(app, tmp_path, name):
    """A demo scene (``countdown``, ``game_final`` or ``game_live``) on an app with circle logos, a
    renderer that really draws text (the app's fake graphics draw none) and a recording canvas."""
    from PIL import Image, ImageDraw

    from scoreboard.demo import demo_steps
    from scoreboard.display.logos import LogoLibrary
    from test_render import make_renderer

    scene = next(
        s.scene for s in demo_steps("NSH", datetime(2026, 10, 14, tzinfo=UTC)) if s.name == name
    )
    for abbrev in (scene.game.away.abbrev, scene.game.home.abbrev):
        im = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse((2, 2, 29, 29), fill=(*team_color(abbrev), 255))
        im.save(tmp_path / f"{abbrev}.png")
    app.renderer = make_renderer(LogoLibrary([tmp_path]))
    app.canvas = AsciiCanvas(128, 32)
    return scene


def _draw_base(app, scene):
    """The ordinary scene on a clean canvas, as ``_draw_scene`` leaves it before the overlay."""
    app.canvas.Clear()
    if scene.kind == "countdown":
        app.renderer.draw_countdown(app.canvas, scene.game, app.clock(), None)
    else:
        app.renderer.draw_game(app.canvas, scene.game)
    return app.canvas


def test_the_renderer_reports_where_logos_and_scores_land(holiday_app, tmp_path):
    app, _src, _now = holiday_app
    scene = _scoreboard_scene(app, tmp_path, "game_final")
    r = app.renderer
    away, home = r.logo_rects(scene.game)
    logos = AsciiCanvas(r.width, r.height)
    r._draw_logos(logos, r.logos.get(scene.game.away.abbrev), r.logos.get(scene.game.home.abbrev))
    for x, y in logos.pixels:
        box = away if x < r.width // 2 else home
        assert box[0] <= x <= box[2] and box[1] <= y <= box[3], (x, y)
    whole = _draw_base(app, scene)
    for box in r.score_rects(scene.game):
        # The digits are inside their box, and the box holds nothing else (logos, divider).
        assert whole.lit(*box), box
        assert not set(whole.lit(*box)) & set(logos.pixels)
        assert not whole.lit(box[0] - 1, 0, box[0] - 1, 14), "a clear column either side"
        assert not whole.lit(box[2] + 1, 0, box[2] + 1, 14)
    # Text layout (no artwork): nothing for him to take.
    r.logos = None
    assert r.logo_rects(scene.game) is None and r.score_rects(scene.game) is None


def test_the_grinch_only_robs_what_is_safe_to_rob(holiday_app, tmp_path):
    app, _src = _clock_app(holiday_app)
    countdown = _scoreboard_scene(app, tmp_path, "countdown")
    final = _scoreboard_scene(app, tmp_path, "game_final")
    live = _scoreboard_scene(app, tmp_path, "game_live")
    assert app._grinch_scene_kind(Scene("clock")) == "presents"
    assert app._grinch_scene_kind(countdown) == "logo"
    assert app._grinch_scene_kind(final) == "score"
    assert app._grinch_scene_kind(live) is None, "never a live score"
    assert app._grinch_scene_kind(Scene("goal", live.game)) is None
    app.renderer.logos = None
    assert app._grinch_scene_kind(countdown) is None and app._grinch_scene_kind(final) is None


@pytest.mark.parametrize(("name", "kind"), [("countdown", "logo"), ("game_final", "score")])
def test_a_theft_blanks_only_what_he_took_and_gives_it_back(holiday_app, tmp_path, name, kind):
    from scoreboard.display.holiday import grinch_has_taken, grinch_seconds

    app, _src = _clock_app(holiday_app)
    scene = _scoreboard_scene(app, tmp_path, name)
    w = app.renderer.width
    for side in (0, 1):
        app._grinch_side = side
        stops, rects = app._grinch_route(kind, scene)
        assert len(rects) == (1 if kind == "logo" else 2)
        end = grinch_seconds(w, stops)
        taken = next(t / 10 for t in range(int(end * 10)) if grinch_has_taken(t / 10, w, stops))
        base = _draw_base(app, scene).pixels.copy()
        # He stands in the bottom 16 rows; the top half of every box is only ever the thing itself.
        top = [(x0, y0, x1, min(y1, 15)) for x0, y0, x1, y1 in rects]

        def held(canvas, top=top, base=base):
            return all(
                canvas.pixels.get(k) == v
                for box in top
                for k, v in base.items()
                if box[0] <= k[0] <= box[2] and box[1] <= k[1] <= box[3]
            )

        _draw_base(app, scene)
        app._draw_grinch_theft(taken - 0.1, stops, rects)
        assert held(app.canvas), "still there until his hand closes"
        for age in (taken + 0.3, end - 0.1):
            _draw_base(app, scene)
            app._draw_grinch_theft(age, stops, rects)
            assert not any(app.canvas.lit(*box) for box in top), (name, side, age)
        # Everything else up top is untouched while he has it (the other logo, the clock text).
        outside = {
            k: v
            for k, v in base.items()
            if not any(r[0] <= k[0] <= r[2] and r[1] <= k[1] <= r[3] for r in rects) and k[1] < 15
        }
        assert all(app.canvas.pixels.get(k) == v for k, v in outside.items())
        # The run over, he draws nothing and the scene is exactly as it was.
        _draw_base(app, scene)
        assert app._draw_grinch_theft(end + 1, stops, rects) is False
        assert app.canvas.pixels == base


def test_a_theft_never_draws_off_the_panel(holiday_app, tmp_path):
    from scoreboard.display.holiday import grinch_seconds

    app, _src = _clock_app(holiday_app)
    for name, kind in (("countdown", "logo"), ("game_final", "score")):
        scene = _scoreboard_scene(app, tmp_path, name)
        for side in (0, 1):
            app._grinch_side = side
            stops, rects = app._grinch_route(kind, scene)
            for tenth in range(int(grinch_seconds(128, stops) * 10)):
                _draw_base(app, scene)
                app._draw_grinch_theft(tenth / 10, stops, rects)
                assert not app.canvas.out_of_bounds, (name, side, tenth)


def test_a_run_waits_for_a_scene_of_its_own_kind(holiday_app, tmp_path):
    app, src = _clock_app(holiday_app)
    countdown = _scoreboard_scene(app, tmp_path, "countdown")
    app._grinch_age, app._grinch_last, app._grinch_kind = 3.0, src.monotonic(), "logo"
    src.now += 0.5
    assert app._grinch_egg(Scene("clock"), "presents") is None, "not on the clock"
    assert app._grinch_age == 3.0
    assert app._grinch_egg(countdown, "logo") == pytest.approx(3.5)


def test_the_idle_timer_starts_a_theft_on_whatever_screen_is_up(holiday_app, tmp_path):
    app, src = _clock_app(holiday_app)
    final = _scoreboard_scene(app, tmp_path, "game_final")
    assert app._grinch_egg(final, "score") is None
    src.now = app._grinch_next_at
    assert app._grinch_egg(final, "score") == 0.0 and app._grinch_kind == "score"


def test_draw_scene_runs_a_christmas_theft_and_holds_the_fast_loop(holiday_app, tmp_path):
    from scoreboard.display.holiday import grinch_has_taken

    app, src = _clock_app(holiday_app)
    scene = _scoreboard_scene(app, tmp_path, "countdown")
    app._grinch_side = 0
    stops, _rects = app._grinch_route("logo", scene)
    app._grinch_age, app._grinch_last, app._grinch_kind = 0.0, src.monotonic(), "logo"
    saw_fast = False
    for _ in range(400):
        src.now += 0.1
        app.draw_scene(scene)
        saw_fast = saw_fast or app._overlay_animating
        assert not app.canvas.out_of_bounds
        if grinch_has_taken(app._grinch_age, 128, stops):
            break
    assert saw_fast, "he is walking: the fast loop"
    assert grinch_has_taken(app._grinch_age, 128, stops), "reached the logo"


# -- Christmas Eve sleigh ------------------------------------------------------


@pytest.mark.parametrize(
    ("local", "expected"),
    [
        (datetime(2026, 12, 24, 16, 59), False),
        (datetime(2026, 12, 24, 17, 0), True),
        (datetime(2026, 12, 24, 23, 59), True),
        (datetime(2026, 12, 25, 0, 0), False),
        (datetime(2026, 12, 23, 20, 0), False),
    ],
)
def test_sleigh_night_is_christmas_eve_from_five(local, expected):
    assert is_sleigh_night(local) is expected


def test_sleigh_crosses_the_top_right_to_left_and_ends():
    xs, t = [], 0.0
    while True:
        canvas = AsciiCanvas(W, 32)
        if not SLEIGH.draw(canvas, t, W, 32):
            break
        assert canvas.out_of_bounds == [], f"off-panel write at t={t}"
        deer = [x for (x, y), c in canvas.pixels.items() if c == (230, 200, 140)]
        if deer:
            xs.append(min(deer))
        assert all(y < 16 for (x, y), c in canvas.pixels.items() if any(c))
        t += ANIMATION_FRAME_INTERVAL
    assert xs[0] > W - 8 and xs[-1] < 8
    assert t == pytest.approx((W + SLEIGH.length + SLEIGH.trail) / SLEIGH.speed, abs=0.1)


@pytest.mark.parametrize("sleigh", [False, True])
def test_the_overlay_swaps_santa_for_the_sleigh(sleigh):
    overlay = HolidayOverlay(random.Random(2))
    kwargs = dict(
        scene_kind="game",
        holiday=HOLIDAYS["christmas"],
        width=W,
        height=32,
        min_gap_seconds=1000,
        max_gap_seconds=1000,
        sleigh=sleigh,
    )
    overlay.draw(AsciiCanvas(W, 32), now=0.0, **kwargs)
    low, high = SLEIGH_GAP_SECONDS if sleigh else (1000, 1000)
    due = overlay._next_flyby_at
    assert low <= due <= high
    canvas = AsciiCanvas(W, 32)
    assert overlay.draw(canvas, now=due, **kwargs) is True
    canvas = AsciiCanvas(W, 32)
    overlay.draw(canvas, now=due + 3, **kwargs)
    assert ((230, 200, 140) in canvas.pixels.values()) is sleigh


@pytest.mark.parametrize(("hour", "expected"), [(12, False), (18, True)])
def test_the_app_flies_the_sleigh_only_on_christmas_eve_night(
    holiday_app, monkeypatch, hour, expected
):
    app, _src, now = holiday_app
    # The board is on Central time, six hours behind UTC.
    now["t"] = datetime(2026, 12, 24, hour, 0, tzinfo=UTC) + timedelta(hours=6)
    seen = []
    monkeypatch.setattr(app.holiday_overlay, "draw", lambda canvas, **kw: seen.append(kw))
    app._draw_holiday_overlay(Scene("clock"), "NSH")
    assert seen[0]["sleigh"] is expected
