"""The national champion screen and the title game's trophy (#641). Hermetic."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from types import SimpleNamespace

from scoreboard.config import FootballConfig
from scoreboard.display.ascii import AsciiCanvas
from scoreboard.football.bowls import is_title_game, winner_of
from scoreboard.football.mode import FootballMode
from scoreboard.football.teams import use_directory
from scoreboard.football.worker import FeedSnapshot
from test_football_college_ap import college_mode
from test_football_college_bowls import FBS, at, draw_preview, post, preview_of
from test_football_scenes import check_snapshot, renderer

TITLE = "College Football Playoff National Championship"


def final_title(a=31, h=24, winner=True):
    game = post("UGA", "TEX", TITLE, at(20), state="post", a=a, h=h)
    if winner:
        game = dataclasses.replace(
            game,
            away=dataclasses.replace(game.away, winner=a > h),
            home=dataclasses.replace(game.home, winner=h > a),
        )
    return game


def test_the_title_game_is_told_from_the_rest():
    assert is_title_game(TITLE)
    assert is_title_game("CFP National Championship presented by AT&T")
    assert not is_title_game("College Football Playoff Semifinal at the Vrbo Fiesta Bowl")
    assert not is_title_game("Valero Alamo Bowl")


def test_the_winner_is_the_feeds_flag_else_the_higher_score():
    game = final_title()
    assert winner_of(game).abbrev == "UGA"
    unflagged = final_title(winner=False)
    assert winner_of(unflagged).abbrev == "UGA"
    assert winner_of(post("UGA", "TEX", TITLE, at(20), a=3, h=3)) is None  # not final
    assert winner_of(final_title(14, 14, winner=False)) is None  # tied


def test_the_title_game_preview_carries_the_trophy_flag_and_draws_it(update_snapshots):
    title = preview_of(post("UGA", "TEX", TITLE, at(20)))
    assert title.title is True and title.week == "CFP CHAMPIONSHIP"
    assert preview_of(post("UGA", "TEX", "Valero Alamo Bowl", at(30))).title is False
    canvas = draw_preview(title, datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC))
    assert not canvas.out_of_bounds
    check_snapshot("cfb_preview_title", canvas.render(), update_snapshots)
    plain = draw_preview(
        preview_of(post("UGA", "TEX", "Valero Alamo Bowl", at(30))),
        datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC),
    )
    assert canvas.render() != plain.render()


def test_the_champion_screen(update_snapshots):
    r = renderer()
    frames = []
    for seconds in (0.0, 0.5):
        canvas = AsciiCanvas(128, 32)
        with use_directory(FBS):
            r.draw_fb_champion(canvas, final_title(), seconds)
        assert not canvas.out_of_bounds
        frames.append(canvas.render())
    assert frames[0] != frames[1], "the confetti and the shimmer move"
    check_snapshot("cfb_champion_0", frames[0], update_snapshots)
    check_snapshot("cfb_champion_1", frames[1], update_snapshots)


def champion_mode(monkeypatch, cfg, game, since=0.0):
    sounds = []
    mode, clock = college_mode()
    mode._on_champion = lambda g: sounds.append(g.id)
    mode._football = lambda: cfg
    snap = FeedSnapshot(games=(game,))
    monkeypatch.setattr(FootballMode, "snapshot", property(lambda self: snap))
    mode._final_since[game.id] = clock["mono"] - since
    return mode, clock, sounds


def cfg_for(**kw):
    return SimpleNamespace(
        champion_screen=True, favourite_team="UGA", final_hold_minutes=30.0, **kw
    )


def test_the_screen_holds_for_the_final_hold_then_goes(monkeypatch):
    mode, clock, _ = champion_mode(monkeypatch, cfg_for(), final_title(), since=10.0)
    scene = mode.champion_scene()
    assert scene.kind == "fb_champion" and 9.0 < scene.fb_elapsed < 11.0
    clock["mono"] += 30 * 60
    assert mode.champion_scene() is None


def test_it_is_off_with_the_setting_and_never_for_another_game(monkeypatch):
    off = SimpleNamespace(champion_screen=False, favourite_team="UGA", final_hold_minutes=30.0)
    mode, _, _ = champion_mode(monkeypatch, off, final_title())
    assert mode.champion_scene() is None
    other = post("UGA", "TEX", "Valero Alamo Bowl", at(30), state="post", a=3, h=0)
    mode, _, _ = champion_mode(monkeypatch, cfg_for(), other)
    assert mode.champion_scene() is None


def test_the_sound_plays_once_and_only_if_the_lead_team_wins(monkeypatch):
    mode, _, sounds = champion_mode(monkeypatch, cfg_for(), final_title(31, 24))
    mode._note_champion()
    mode._note_champion()
    assert sounds == [1], "once"
    mode, _, sounds = champion_mode(monkeypatch, cfg_for(), final_title(10, 24))
    mode._note_champion()
    assert sounds == [], "the lead team lost: silent"
    mode, _, sounds = champion_mode(
        monkeypatch,
        SimpleNamespace(champion_screen=False, favourite_team="UGA", final_hold_minutes=30.0),
        final_title(),
    )
    mode._note_champion()
    assert sounds == [], "the option is off"


def test_the_setting_defaults_on_and_is_a_bool():
    assert FootballConfig().champion_screen is True
    assert FootballConfig(champion_screen=0).champion_screen is False
