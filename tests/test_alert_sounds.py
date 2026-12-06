"""Alert sounds (#657): a profile names its sound, a short press or an MQTT dismiss ends it,
and the goal horn's mute does not silence it."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from scoreboard import admin_server
from scoreboard.alerts import AlertMessage, AlertProfile
from scoreboard.audio import GoalHornPlayer
from scoreboard.config import AlertsConfig
from test_app import BUTTON_PIN, button_app, tap  # noqa: F401
from test_flow import (  # noqa: F401
    FAV,
    NEXT_DROP,
    PUCK_DROP,
    Clock,
    FlowClient,
    fake_backend,
    game,
    make_app,
)  # fmt: skip


def touch(path: Path) -> Path:
    path.write_bytes(b"RIFF")
    return path


class Proc:
    def __init__(self):
        self.terminated = False

    def poll(self):
        return None if not self.terminated else 0

    def terminate(self):
        self.terminated = True


class Runner:
    def __init__(self):
        self.calls: list[list[str]] = []
        self.procs: list[Proc] = []

    def __call__(self, cmd):
        self.calls.append(cmd)
        proc = Proc()
        self.procs.append(proc)
        return proc


# -- the player -------------------------------------------------------------------------------


def test_a_profile_sound_plays_its_own_upload(tmp_path):
    touch(tmp_path / "alert_print.wav")
    touch(tmp_path / "_ding.wav")
    runner = Runner()
    assert GoalHornPlayer([tmp_path], runner=runner).play_alert("print") is True
    assert runner.calls == [["aplay", "-q", str(tmp_path / "alert_print.wav")]]


def test_a_profile_sound_with_no_upload_falls_back_to_the_ding(tmp_path):
    touch(tmp_path / "_ding.wav")
    runner = Runner()
    GoalHornPlayer([tmp_path], runner=runner).play_alert("print")
    assert runner.calls[0][-1].endswith("_ding.wav")


def test_ding_means_the_shipped_secondary_even_with_the_score_ding_switched_off(tmp_path):
    touch(tmp_path / "_ding.wav")
    runner = Runner()
    assert GoalHornPlayer([tmp_path], ding=False, runner=runner).play_alert("ding") is True
    assert len(runner.calls) == 1


def test_none_is_silence_and_so_is_disabled_audio(tmp_path):
    touch(tmp_path / "_ding.wav")
    runner = Runner()
    assert GoalHornPlayer([tmp_path], runner=runner).play_alert("none") is False
    assert GoalHornPlayer([tmp_path], enabled=False, runner=runner).play_alert("ding") is False
    assert runner.calls == []


@pytest.mark.parametrize("sound", ["../x", "A", "a/b", "", "x" * 40, "1abc"])
def test_a_sound_that_is_not_a_slug_never_reaches_a_path(tmp_path, sound):
    touch(tmp_path / "_ding.wav")
    runner = Runner()
    assert GoalHornPlayer([tmp_path], runner=runner).play_alert(sound) is False
    assert runner.calls == []


def test_stop_ends_the_sound_and_a_new_alert_replaces_the_old_one(tmp_path):
    touch(tmp_path / "_ding.wav")
    runner = Runner()
    player = GoalHornPlayer([tmp_path], runner=runner)
    player.play_alert("ding")
    player.play_alert("ding")
    assert runner.procs[0].terminated, "the first sound is cut off by the next alert"
    player.stop()
    assert runner.procs[1].terminated
    player.stop()  # nothing playing: fine


def test_stop_survives_a_runner_with_no_handle(tmp_path):
    touch(tmp_path / "_ding.wav")
    player = GoalHornPlayer([tmp_path], runner=lambda cmd: None)
    player.play_alert("ding")
    player.stop()


# -- the admin page's slots ---------------------------------------------------------------------


def test_alert_slots_are_legal_sound_keys_and_nothing_path_like_is():
    assert admin_server._horn_stem("alert_print") == "alert_print"
    for bad in ("alert_", "alert_../x", "alert_A", "alert_a/b", "alert_" + "x" * 30, "print"):
        with pytest.raises(ValueError):
            admin_server._horn_stem(bad)


def test_uploaded_alert_sounds_are_listed(tmp_path, monkeypatch):
    monkeypatch.setattr(admin_server, "upload_directory", lambda: tmp_path)
    touch(tmp_path / "alert_print.wav")
    touch(tmp_path / "alert_BAD.wav")
    listed = admin_server._list_uploaded_horns()
    assert {"team": "alert_print", "filename": "alert_print.wav"} in listed
    assert all(h["team"] != "alert_BAD" for h in listed)


# -- the app ------------------------------------------------------------------------------------


@pytest.fixture
def app(fake_backend):  # noqa: F811
    client = FlowClient()
    tonight = game(1, "TBL", FAV, PUCK_DROP)
    client.today = [tonight]
    client.season = [tonight, game(2, FAV, "CAR", NEXT_DROP)]
    app = make_app(fake_backend, Clock(PUCK_DROP - timedelta(hours=6)), client)
    app.refresh()
    return app


def start_alert(app, **kw):
    app.submit_alert(AlertMessage("PRINT DONE", **kw))
    app._drain_alerts()
    app.draw()


def test_the_profiles_sound_starts_with_the_alert(app):
    start_alert(app, profile="success")
    assert app.horn.alert_calls == ["ding"]


def test_a_profile_with_its_own_sound_and_a_silent_one(app):
    app.settings.alerts = AlertsConfig(
        profiles=[AlertProfile("quiet", "info", (1, 2, 3), 4.0, "none", False),
                  AlertProfile("loud", "bell", (1, 2, 3), 4.0, "doorbell", False)]
    )  # fmt: skip
    start_alert(app, profile="quiet")
    assert app.horn.alert_calls == []
    app.alerts.dismiss()
    start_alert(app, profile="loud")
    assert app.horn.alert_calls == ["doorbell"]


def test_the_goal_horn_mute_does_not_silence_alerts(app):
    app._horn_muted_until = app.monotonic() + 600
    start_alert(app, profile="error")
    assert app.horn.alert_calls != []


def test_a_waiting_alert_makes_no_sound_until_it_shows(app):
    start_alert(app, profile="success")
    start_alert(app, profile="error")
    assert len(app.horn.alert_calls) == 1


def test_an_mqtt_dismiss_ends_the_sound_only_when_an_alert_was_showing(app):
    app.dismiss_alert()
    app._drain_alerts()
    assert app.horn.stops == 0
    start_alert(app)
    app.dismiss_alert()
    app._drain_alerts()
    assert app.alerts.showing is None and app.horn.stops == 1


def test_a_short_press_dismisses_the_alert_and_its_sound_and_is_not_a_mute(
    fake_backend,  # noqa: F811
    mock_pins,
):
    app, _src, pin = button_app(fake_backend, [], mock_pins)
    app.submit_alert(AlertMessage("PRINT DONE"))
    app._drain_alerts()
    app.alerts.advance(can_show=True, live_game=False, night=False)
    assert app.alerts.showing is not None
    tap(pin)
    app.handle_button()
    assert app.alerts.showing is None and app.horn.stops == 1
    assert app._horn_muted_until is None, "the press that ended an alert does not start the mute"
    tap(pin)
    app.handle_button()
    assert app._horn_muted_until is not None, "the next press, with no alert, mutes as before"
