"""A followed team scoring in the sport that is not on screen gets a short card and the ding."""

from __future__ import annotations

import pytest

from scoreboard import scorenews
from scoreboard.config import TeamEntry
from scoreboard.scorenews import ScoreNews, ScoreNote, football_label
from test_app_college import START, CollegeRig, backend  # noqa: F401
from test_flow import game

TEAMS = [TeamEntry("college", "UGA"), TeamEntry("hockey", "NSH")]
NOTE = ScoreNote("GOAL", "NASHVILLE", "TBL 0-1 NSH", (255, 200, 0))


def live(**scores):
    return game(1, "TBL", "NSH", START, "LIVE", **scores)


def test_labels():
    assert [football_label(n) for n in (0, 1, 2, 3, 6, 7, 8)] == [
        None,
        None,
        "SCORE",
        "FIELD GOAL",
        "TOUCHDOWN",
        "TOUCHDOWN",
        "TOUCHDOWN",
    ]


def test_first_sighting_and_a_repeated_score_add_nothing():
    news = ScoreNews(lambda: 0.0)
    assert news.observe("hockey", 1, "NSH", 2) == 0
    assert news.observe("hockey", 1, "NSH", 3) == 1
    assert news.observe("hockey", 1, "NSH", 2) == 0
    assert news.observe("hockey", 1, "NSH", 3) == 0


def test_a_blocked_card_waits_then_goes_stale():
    now = [0.0]
    news = ScoreNews(lambda: now[0])
    news.add(NOTE)
    assert news.current(blocked=True) is None
    assert news.current(blocked=False) == (NOTE, True)
    assert news.current(blocked=False) == (NOTE, False)
    now[0] += scorenews.CARD_SECONDS
    assert news.current(blocked=False) is None
    news.add(NOTE)
    now[0] += scorenews.STALE_AFTER + 1
    assert news.current(blocked=False) is None


class Horn:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        if name.startswith("play"):
            return lambda *a: self.calls.append(name)
        raise AttributeError(name)


@pytest.fixture
def rig(backend):  # noqa: F811
    return CollegeRig(backend, [(e.sport, e.team) for e in TEAMS])


def test_a_hockey_goal_while_college_has_the_screen(rig):
    app = rig.app
    horn = app.horn = Horn()
    rig.poll()
    assert app._sport == "college"
    app._on_scores_lite([live()], None)
    assert app.select_scene().kind != "score_news"
    app._on_scores_lite([live(home_score=1)], None)
    scene = app.select_scene()
    assert scene.kind == "score_news"
    assert (scene.news.label, scene.news.line) == ("GOAL", "TBL 0-1 NSH")
    assert horn.calls == ["play_ding"]
    app.draw()


def test_the_opponent_scoring_says_nothing(rig):
    app = rig.app
    horn = app.horn = Horn()
    rig.poll()
    app._on_scores_lite([live()], None)
    app._on_scores_lite([live(away_score=1)], None)
    assert app.select_scene().kind != "score_news"
    assert horn.calls == []


def test_a_college_touchdown_while_hockey_has_the_screen(backend):  # noqa: F811
    rig = CollegeRig(backend, [("hockey", "NSH"), ("college", "UGA")])
    app = rig.app
    app.horn = Horn()
    rig.poll()
    rig.poll(seconds=20)
    mode = app._college
    live = next(g for g in mode.snapshot.games if g.is_live and g.involves("UGA"))
    app._sport = "hockey"
    app._watch_other_scores()
    with mode.scope():
        side = live.home if live.home.abbrev == "UGA" else live.away
    before = app.score_news.observe("college", live.id, "UGA", side.score)
    assert before == 0
    app.score_news._scores[("college", live.id, "UGA")] = side.score - 7
    app._watch_other_scores()
    scene = app.select_scene()
    assert scene.kind == "score_news"
    assert scene.news.label == "TOUCHDOWN"
    assert app.horn.calls == ["play_ding"]
