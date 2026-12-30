"""The extra point's screen, and the director finding the kick on a touchdown's text."""

from __future__ import annotations

import pytest

from scoreboard.football import director as dr
from scoreboard.football import events as ev
from scoreboard.football.playtext import parse_text
from test_football_director import started, td
from test_football_events import make_play


def bare_td(n=2):
    """The touchdown as first published: six points, no kick in the text."""
    text = "D.Singletary rush left end for 3 yards, TOUCHDOWN."
    return make_play(n, "rush_td_pat", score=(0, 6), off="NYG", text=text)


def kicks(stages):
    return [s for s in stages if isinstance(s.event, ev.ExtraPoint)]


def first():
    return make_play(1, "rush", off="WSH")


def test_the_kick_comes_between_the_celebration_and_the_detail():
    rig = started(first())
    rig.poll(first(), td(2))
    stages = rig.run()
    assert [type(s.event).__name__ for s in stages[1:4]] == ["Touchdown", "ExtraPoint", "Touchdown"]
    assert kicks(stages)[0].event.good


def test_a_followed_teams_kick_is_quick():
    rig = started(first(), favourite="PHI", follow=("NYG",))
    rig.poll(first(), td(2))
    assert [s.seconds for s in kicks(rig.run())] == [dr.PAT_QUICK_SECONDS]


def test_a_kick_added_while_the_celebration_is_up_is_slotted_in_and_on_the_detail():
    rig = started(first())
    rig.poll(first(), bare_td())
    while rig.director.current(rig.game.id).stage.stage != dr.EVENT:
        rig.clock.advance(0.25)
    rig.poll(first(), td(2))
    stages = rig.run()
    assert [type(s.event).__name__ for s in stages[:3]] == ["Touchdown", "ExtraPoint", "Touchdown"]
    assert stages[2].stage == dr.DETAIL
    assert stages[2].event.extra_point == "good" and stages[2].event.home_score == 7


def test_a_kick_added_before_the_touchdown_is_shown_is_still_found():
    rig = started(first())
    rig.poll(first(), bare_td())
    rig.poll(first(), td(2))
    assert len(kicks(rig.run())) == 1


def test_a_kick_added_after_the_screens_are_over_is_shown_once():
    rig = started(first())
    rig.poll(first(), bare_td())
    assert not kicks(rig.run())
    rig.poll(first(), td(2))
    assert len(kicks(rig.run())) == 1
    rig.poll(first(), td(2), make_play(3, "rush", off="WSH", score=(0, 7)))
    assert not kicks(rig.run())


def test_a_kick_added_too_late_is_not_shown():
    rig = started(first())
    rig.poll(first(), bare_td())
    rig.run()
    rig.clock.advance(dr.PAT_WAIT_SECONDS + 1)
    rig.poll(first(), td(2))
    assert rig.run() == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("TOUCHDOWN. G.Gano extra point is GOOD, Center-C.Kreiter.", "good"),
        ("TOUCHDOWN. T.Bass extra point is No Good, Wide Left.", "no good"),
        ("TOUCHDOWN. J.Moody extra point is Blocked (S.Kamara).", "no good"),
        ("TOUCHDOWN, clock 03:16 #48 A.Chadha kick attempt good (H: #92 K.Tijerina)", "good"),
        (
            "TOUCHDOWN, clock 12:37 #92 C.Buhr kick attempt failed ( blocked by #5 J.Pettus)",
            "no good",
        ),
        ("J. Williams run for 34 yds, for a TD (S. Harrington KICK)", "good"),
        ("I. Brown run for 27 yds, for a TD (C. Hilbert KICK) (C. Hilbert PAT MISSED)", "no good"),
        ("TOUCHDOWN #25 G.Strange kick attempt good #25 G.Strange kick attempt failed", "no good"),
        ("Jo Silver run for 2 yds, for a TD (N. Minicucci 2 pt rush GOOD)", ""),
        ("TOUCHDOWN, clock 06:14 #26 J.Lindsey rush attempt Successful", ""),
        ("(08:08) #48 A.Chadha field goal attempt from 42 yards GOOD", ""),
    ],
)
def test_every_wording_of_the_kick_is_read(text, expected):
    assert parse_text("Rushing Touchdown", text).extra_point == expected
