"""Alert pop-ins in the running app (#655): queueing from another thread, band over a live game,
card over everything else, held back by goal screens, the night window, the switch, the demo."""

from __future__ import annotations

import dataclasses
import threading
from datetime import timedelta

import pytest

from scoreboard import alerts
from scoreboard.alerts import AlertMessage
from scoreboard.config import AlertsConfig
from scoreboard.display import alert_overlay
from scoreboard.scene import Scene
from test_flow import (  # noqa: F401  # noqa: I001
    FAV,
    NEXT_DROP,
    PUCK_DROP,
    Clock,
    FlowClient,
    fake_backend,
    game,
    make_app,
    score,
    tick,
)


@pytest.fixture
def day(fake_backend):  # noqa: F811
    """A game day, six hours before the favourite's puck drop (as in test_flow)."""
    client = FlowClient()
    tonight = game(1, "TBL", FAV, PUCK_DROP)
    client.today = [tonight]
    client.season = [tonight, game(2, FAV, "CAR", NEXT_DROP)]
    clock = Clock(PUCK_DROP - timedelta(hours=6))
    app = make_app(fake_backend, clock, client)
    app.refresh()
    return app, clock, client


@pytest.fixture
def drawn(monkeypatch):
    """Every overlay draw call: (alert, presentation, age)."""
    calls: list[tuple] = []
    monkeypatch.setattr(
        alert_overlay,
        "draw",
        lambda r, canvas, alert, presentation, age: calls.append((alert, presentation, age)),
    )
    return calls


def go_live(app, clock, client):
    client.today[0] = dataclasses.replace(client.today[0], state="LIVE", period=1)
    tick(app, clock, hours=6)
    assert app.select_scene().kind == "game"


def test_an_alert_is_a_card_over_the_idle_screens(day, drawn):
    app, _, _ = day
    app.submit_alert(AlertMessage("PRINT DONE", "success"))
    app._drain_alerts()
    scene = app.select_scene()
    assert scene.kind in ("preview", "countdown", "clock", "no_games")
    app.draw()
    assert len(drawn) == 1
    alert, presentation, age = drawn[0]
    assert (alert.text, presentation) == ("PRINT DONE", alerts.CARD)
    assert age == 0


def test_an_alert_is_the_band_over_a_live_game(day, drawn):
    app, clock, client = day
    go_live(app, clock, client)
    app.submit_alert(AlertMessage("PRINT DONE", "success"))
    app._drain_alerts()
    app.draw()
    assert [d[1] for d in drawn] == [alerts.BAND]


def test_the_alert_lives_through_its_hold_then_is_gone(day, drawn):
    app, clock, _ = day
    app.submit_alert(AlertMessage("OK", "success", seconds=3))
    app._drain_alerts()
    app.draw()
    clock.advance(seconds=2)
    app.draw()
    assert len(drawn) == 2, "still up two seconds in"
    clock.advance(seconds=alerts.total_seconds(3))
    app.draw()
    assert len(drawn) == 2, "gone after its slide out"
    assert app.alerts.showing is None


def test_a_goal_screen_is_never_covered_and_the_alert_waits_for_it(day, drawn):
    app, clock, client = day
    go_live(app, clock, client)
    client.today[0] = score(client.today[0], home=1)
    tick(app, clock, seconds=1)
    assert app.select_scene().kind == "goal"
    app.submit_alert(AlertMessage("OK", "success"))
    app._drain_alerts()
    app.draw()
    assert drawn == [], "no alert over the goal light"
    clock.advance(seconds=app.settings.scoreboard.goal_flash_seconds + 1)
    assert app.select_scene().kind != "goal"
    app.draw()
    assert len(drawn) == 1 and drawn[0][1] == alerts.BAND


def test_an_alert_already_showing_is_not_drawn_over_a_goal_that_arrives(day, drawn):
    app, clock, client = day
    go_live(app, clock, client)
    app.submit_alert(AlertMessage("OK", "success", seconds=15))
    app._drain_alerts()
    app.draw()
    clock.advance(seconds=1)
    app.draw()
    assert len(drawn) == 2, "showing over the live game"
    client.today[0] = score(client.today[0], home=1)
    tick(app, clock, seconds=1)
    assert app.select_scene().kind == "goal"
    app.draw()
    assert len(drawn) == 2, "the goal light is clean: nothing drawn over it"
    clock.advance(seconds=app.settings.scoreboard.goal_flash_seconds + 1)
    app.draw()
    assert len(drawn) == 3, "and the alert carries on once the goal is over"


def test_alerts_from_another_thread_are_queued_on_the_next_tick(day, drawn):
    app, _, _ = day
    worker = threading.Thread(target=lambda: app.submit_alert(AlertMessage("FROM A THREAD")))
    worker.start()
    worker.join()
    assert not app.alerts.queue, "nothing mutates until the render thread's tick"
    app.tick()
    assert [a.text for a in app.alerts.queue] == ["FROM A THREAD"]


def test_the_switch_turns_the_feature_off(day, drawn):
    app, _, _ = day
    app.settings.alerts = AlertsConfig(enabled=False)
    app.submit_alert(AlertMessage("OK"))
    app._drain_alerts()
    app.draw()
    assert drawn == [] and not app.alerts.queue


def test_a_configured_profile_is_used(day, drawn):
    app, _, _ = day
    app.settings.alerts = AlertsConfig(
        profiles=alerts.parse_profiles(
            [{"name": "print_done", "icon": "printer", "color": "#00ff88"}]
        )
    )
    app.submit_alert(AlertMessage("BENCHY", "print_done"))
    app._drain_alerts()
    app.draw()
    assert drawn[0][0].icon == "printer"
    assert drawn[0][0].color == (0, 255, 136)


def test_the_night_window_holds_back_alerts_that_do_not_opt_in(day, drawn, monkeypatch):
    app, _, _ = day
    app.settings.night_mode.dim_brightness = 20  # dimmed, not blank
    monkeypatch.setattr(app, "_night_mode_active", lambda: True)
    app.settings.alerts = AlertsConfig(
        profiles=alerts.parse_profiles([{"name": "late", "night_mode": True}])
    )
    app.submit_alert(AlertMessage("QUIET"))
    app._drain_alerts()
    app.draw()
    assert drawn == []
    assert app.alerts.dropped == 1
    app.submit_alert(AlertMessage("URGENT", "late"))
    app._drain_alerts()
    app.draw()
    assert [d[0].text for d in drawn] == ["URGENT"], "a profile that opts in still shows"


def test_a_blank_board_drops_alerts_instead_of_holding_them_for_the_morning(
    day, drawn, monkeypatch
):
    app, _, _ = day
    app.settings.night_mode.dim_brightness = 0  # zero-power blanking
    monkeypatch.setattr(app, "_night_mode_active", lambda: True)
    app.submit_alert(AlertMessage("QUIET"))
    app._drain_alerts()
    app.draw()
    assert drawn == []
    assert app.alerts.dropped == 1 and not app.alerts.queue


def test_the_loop_runs_fast_only_while_the_alert_slides(day, drawn):
    app, clock, _ = day
    app.submit_alert(AlertMessage("OK", "success", seconds=3))
    app._drain_alerts()
    app.draw()
    assert app.frame_interval() == pytest.approx(app.frame_interval()) and app._alert_animating
    clock.advance(seconds=1.5)
    app.draw()
    assert not app._alert_animating
    clock.advance(seconds=alerts.SLIDE_SECONDS + 3 - 1.5 + 0.05)
    app.draw()
    assert app._alert_animating, "sliding out"


def test_an_alert_is_part_of_the_live_views_snapshot_key(day):
    app, clock, _ = day
    app.mirror.watching = app.mirror.requested = True
    app.draw()
    first = app._mirror_key
    app.submit_alert(AlertMessage("OK", "success", seconds=3))
    app._drain_alerts()
    app.draw()  # sliding: the snapshot waits for the slide to finish
    assert app._mirror_key == first
    clock.advance(seconds=1)
    app.draw()
    assert app._mirror_key != first, "the settled alert is snapshotted"


def test_a_real_draw_of_each_presentation_does_not_raise(day):
    app, clock, client = day
    app.submit_alert(AlertMessage("BENCHY", "success", "PRINT DONE", id="job"))
    app._drain_alerts()
    clock.advance(seconds=1)
    app.draw()
    go_live(app, clock, client)
    app.submit_alert(AlertMessage("BENCHY", "error", "FAILED", id="job2"))
    app._drain_alerts()
    clock.advance(seconds=1)
    app.draw()


def test_the_demo_steps_carry_alerts_in_both_presentations():
    from datetime import UTC, datetime

    from scoreboard.demo import demo_steps

    steps = {s.name: s for s in demo_steps("NSH", datetime(2026, 10, 14, tzinfo=UTC))}
    assert steps["alert_band_success"].alert == ("success", "", "PRINT DONE: BENCHY")
    assert steps["alert_card_clock"].scene.kind == "clock"
    assert all(steps[n].alert for n in steps if n.startswith("alert_"))
    assert Scene("game").kind == "game"
