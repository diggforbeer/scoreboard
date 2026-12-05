"""The college demo steps (#559): drawn in the demo's own FBS directory and the college logo set."""

from __future__ import annotations

import os
from datetime import UTC, datetime

import pytest

from scoreboard.app import DEMO_SCENE_SECONDS, Scene
from scoreboard.demo import DemoStep
from scoreboard.football import teams as nfl
from scoreboard.football.college_demo import _POLL, DEMO_DIRECTORY, college_demo_steps
from scoreboard.football.demo import football_demo_steps
from test_app import (
    TICKS_PER_SCENE,
    demo_app,
    run_demo_for_frames,
    stub_renderer,
)
from test_app import fake_backend as fake_backend  # fixtures, re-exported
from test_app import games as games

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


def test_the_steps_are_college_ones_with_unique_college_names():
    steps = college_demo_steps(NOW)
    assert steps and all(s.college for s in steps)
    names = [s.name for s in steps]
    assert len(names) == len(set(names)) and all(n.startswith("cfb_") for n in names)


def test_the_football_demo_ends_with_them_and_the_nfl_steps_are_not_college():
    steps = football_demo_steps(NOW)
    tail = steps[-len(college_demo_steps(NOW)) :]
    assert [s.name for s in tail] == [s.name for s in college_demo_steps(NOW)]
    assert not any(s.college for s in steps[: -len(tail)])


def test_the_directory_is_the_fbs_one_and_holds_every_team_the_demo_names():
    assert DEMO_DIRECTORY.league == "college-football"
    for abbrev, *_ in _POLL:
        assert DEMO_DIRECTORY.by_abbrev.get(abbrev), abbrev
    for step in college_demo_steps(NOW):
        game = step.scene.fb_game
        if game is not None:
            assert DEMO_DIRECTORY.by_abbrev.get(game.away.abbrev), step.name
            assert DEMO_DIRECTORY.by_abbrev.get(game.home.abbrev), step.name


def test_a_college_step_is_drawn_with_the_college_logos_in_the_demo_directory(fake_backend, games):
    app, _ = demo_app(fake_backend, games)
    nfl_set, college_set = object(), object()
    app.renderer.football_logos = nfl_set
    app.renderer.college_logos = college_set
    seen = {}

    def spy(scene):
        seen["logos"] = app.renderer.football_logos
        seen["directory"] = nfl.active_directory()

    app._draw_scene = spy
    app._demo_drawing = True  # as both demo loops set it
    app._demo_college = True
    app.draw_scene(Scene("fb_scores"))
    assert seen["logos"] is college_set and seen["directory"] is DEMO_DIRECTORY
    assert app.renderer.football_logos is nfl_set and nfl.active_directory() is nfl.NFL_DIRECTORY
    app._demo_college = False
    app.draw_scene(Scene("fb_scores"))
    assert seen["logos"] is nfl_set and seen["directory"] is nfl.NFL_DIRECTORY


def test_the_demo_loop_marks_each_step_college_or_not(fake_backend, games, monkeypatch):
    plain = DemoStep(Scene("fb_no_games"), name="plain")
    college = DemoStep(Scene("fb_no_games"), name="college", college=True)
    monkeypatch.setattr(
        "scoreboard.football.demo.football_demo_steps", lambda now: [plain, college, plain]
    )
    app, src = demo_app(fake_backend, games)
    app._sport = "football"
    stub_renderer(app)
    flags = []
    app._draw_scene = lambda scene: flags.append(app._demo_college)
    run_demo_for_frames(app, src, 3 * TICKS_PER_SCENE)
    assert flags[:3] == [False, True, False]


def test_a_college_top_team_gets_the_football_demo_not_hockeys(fake_backend, games):
    # _initial_sport gives "college" for a board whose first team is a college one; the
    # step list used to test == "football" only and fell through to hockey's.
    app, _ = demo_app(fake_backend, games)
    for sport in ("football", "college"):
        app._sport = sport
        names = [s.name for s in app._demo_step_list()]
        assert names == [s.name for s in football_demo_steps(app.clock())]
        assert any(s.college for s in app._demo_step_list())


def test_the_admin_demo_shows_the_top_teams_sport_and_pins_it(fake_backend, games):
    from scoreboard.config import TeamEntry

    app, _ = demo_app(fake_backend, games)
    stub_renderer(app)
    app.settings.teams = [TeamEntry("college", "CLEM"), TeamEntry("hockey", "NSH")]
    assert app.current_mode() == "hockey"  # the app was built on the hockey favourite

    app.set_demo_mode(True)
    app.draw()
    assert app.current_mode() == "college"
    expected = [s.scene for s in football_demo_steps(app.clock())]
    assert app._demo_scene == expected[0]

    app.tick()  # the sport chooser must not pull the board back mid-demo
    assert app.current_mode() == "college"

    app.set_demo_mode(False)
    app.draw()
    assert app.current_mode() == app._desired_sport()


def test_the_nfl_demo_steps_draw_while_college_is_the_running_sport(fake_backend, games):
    # Seen on a board ranking Clemson first: the demo's NFL steps (WSH at NYG) were drawn in the
    # live college directory, which has no WSH, and the service died with UnknownTeamError.
    from scoreboard.config import TeamEntry

    app, _ = demo_app(fake_backend, games)
    app.settings.teams = [TeamEntry("college", "CLEM")]
    app.set_demo_mode(True)
    steps = football_demo_steps(app.clock())
    assert any(not s.college for s in steps)
    for _ in range(len(steps)):
        app.draw()  # every step, NFL and college, against the real renderer
        app._demo_next_step_at = 0.0
    assert app.current_mode() == "college"


@pytest.mark.parametrize(
    ("first", "mode"),
    [
        (("football", "TEN"), "football"),
        (("college", "CLEM"), "college"),
        (("hockey", "NSH"), "hockey"),
    ],
)
def test_the_admin_demo_plays_every_step_of_the_top_teams_sport(
    tmp_path, fake_backend, games, first, mode
):
    """The path a board takes: the config file is edited (the admin page saves it), the app
    reloads it, then Start demo. Every step of the sport's demo must draw, through the real
    renderer, with the live team tables in play (a crash restarts the service, which looks like
    the demo having fallen back to hockey)."""
    from scoreboard.app import ScoreboardApp
    from scoreboard.config import Settings
    from test_app import DEMO_NOW, FakeClient, FakeClockSource, RecordingHorn

    nsh = '[[teams]]\nsport = "hockey"\nteam = "NSH"\n'
    path = tmp_path / "scoreboard.toml"
    path.write_text(nsh)
    src = FakeClockSource()
    app = ScoreboardApp(
        Settings.from_toml(path),
        client=FakeClient(games),
        backend=fake_backend,
        clock=lambda: DEMO_NOW,
        monotonic=src.monotonic,
        sleep=src.sleep,
        horn=RecordingHorn(),
    )
    path.write_text(f'[[teams]]\nsport = "{first[0]}"\nteam = "{first[1]}"\n' + nsh)
    os.utime(path, (src.monotonic() + 100,) * 2)
    app.reload_config_if_changed()
    app.tick()

    drawn = []
    original = app.draw_scene
    app.draw_scene = lambda scene: (drawn.append((app.current_mode(), scene.kind)), original(scene))
    app.set_demo_mode(True)
    app.draw()  # the first frame switches to the top team's sport
    for _ in range(len(app._demo_step_list()) + 2):
        app.tick()
        app.draw()
        src.sleep(DEMO_SCENE_SECONDS)
    assert {m for m, _ in drawn} == {mode}
    kinds = {k for _, k in drawn}
    assert any(k.startswith("fb_") for k in kinds) == (mode != "hockey")
