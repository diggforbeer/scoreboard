"""scoreboard.admin_server (#178): real app state flows across a real
WebSocket connection, in both directions.

Plain `asyncio.run()` inside ordinary test functions rather than adding
pytest-asyncio as a new dev dependency -- this is the only async code in the
project so far, and a handful of self-contained tests don't need a plugin
for that.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import http.client
import json

import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.sync.client import connect as sync_connect

from scoreboard import admin_server, updater
from scoreboard.config import Settings


@pytest.fixture
def app_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "APP_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def config_path(tmp_path, monkeypatch):
    path = tmp_path / "scoreboard.toml"
    path.write_text("")
    monkeypatch.setattr(admin_server, "CONFIG_PATH", str(path))
    return path


@pytest.fixture
def state_file(tmp_path, monkeypatch):
    path = tmp_path / "update-state.json"
    monkeypatch.setattr(updater, "STATE_FILE", path)
    return path


@pytest.fixture
def fake_systemctl(monkeypatch):
    calls = []
    monkeypatch.setattr(
        admin_server.subprocess, "run", lambda *args, **kwargs: calls.append(args[0])
    )
    return calls


@pytest.fixture
def admin_dir(tmp_path, monkeypatch):
    """A real ADMIN_DIR with a built-looking index.html + one asset, for
    the static-file-serving tests (#178 story 10) -- never the real
    frontend/dist, just enough to exercise _static_response's own logic."""
    directory = tmp_path / "admin"
    directory.mkdir()
    (directory / "index.html").write_text("<!doctype html><title>admin</title>")
    (directory / "app.js").write_text("console.log('hi')")
    monkeypatch.setattr(admin_server, "ADMIN_DIR", directory)
    return directory


async def _serve_and_run(scenario):
    async with serve(admin_server._handle, "localhost", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with connect(f"ws://localhost:{port}/") as client:
            return await scenario(client)


async def _serve_and_get(path):
    """Same shape as _serve_and_run, but a plain HTTP GET through
    _process_request -- the static-file half of story 10, not the
    WebSocket half."""
    async with serve(
        admin_server._handle, "localhost", 0, process_request=admin_server._process_request
    ) as server:
        port = server.sockets[0].getsockname()[1]

        def _get():
            conn = http.client.HTTPConnection("localhost", port, timeout=5)
            try:
                conn.request("GET", path)
                resp = conn.getresponse()
                return resp.status, dict(resp.getheaders()), resp.read()
            finally:
                conn.close()

        return await asyncio.to_thread(_get)


async def _skip_initial(client, n=18):
    """Drain the version/audio/scoreboard/status/panel/night_mode/wifi/
    rotation/update/horn_list/snapshot/holiday/football/football_rotation/teams/dates/
    college_teams/stocks/integrations messages every connection opens with."""
    for _ in range(n):
        await client.recv()


# -- story 1: version on connect --------------------------------------------


def test_sends_the_installed_version_on_connect(app_dir, config_path):
    (app_dir / "VERSION").write_text("v2026.09.29.4\n")

    async def scenario(client):
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {"type": "version", "value": "v2026.09.29.4"}


def test_falls_back_to_unknown_with_no_version_file(app_dir, config_path):
    async def scenario(client):
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {"type": "version", "value": "unknown (factory image)"}


def test_connection_stays_open_after_the_initial_messages(app_dir, config_path):
    """The whole point of this over a one-shot HTTP response: the socket is
    still open afterward, ready to keep exchanging messages on."""

    async def scenario(client):
        await _skip_initial(client)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(client.recv(), timeout=0.2)
        return client.state.name == "OPEN"

    assert asyncio.run(_serve_and_run(scenario))


# -- story 2: the Audio section ----------------------------------------------


def test_sends_the_current_audio_config_on_connect(app_dir, config_path):
    config_path.write_text('[audio]\nenabled = false\ndevice = "hw:1,0"\n')

    async def scenario(client):
        await client.recv()  # version
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {
        "type": "config",
        "section": "audio",
        "data": {
            "enabled": False,
            "device": "hw:1,0",
            "horn_dir": "",
            "volume": 100,
            "ding": True,
            "wah_wah": True,
        },
    }


def test_save_writes_the_file_and_confirms_with_fresh_config(app_dir, config_path):
    # enabled=False here, so _apply_audio_volume's own enabled-gate skips
    # the mixer call -- this test needs no fake amixer runner at all, same
    # "disabled short-circuits before any subprocess" invariant as
    # test_horn_test_reports_not_played_when_audio_disabled below.
    async def scenario(client):
        await _skip_initial(client)
        await client.send(
            json.dumps(
                {
                    "type": "save",
                    "section": "audio",
                    "data": {
                        "enabled": False,
                        "device": "hw:1,0",
                        "horn_dir": "",
                        "volume": 75,
                        "ding": False,
                        "wah_wah": False,
                    },
                }
            )
        )
        return await client.recv(), await client.recv()

    saved, fresh = asyncio.run(_serve_and_run(scenario))
    assert json.loads(saved) == {"type": "saved", "section": "audio"}
    assert json.loads(fresh) == {
        "type": "config",
        "section": "audio",
        "data": {
            "enabled": False,
            "device": "hw:1,0",
            "horn_dir": "",
            "volume": 75,
            "ding": False,
            "wah_wah": False,
        },
    }
    assert 'device = "hw:1,0"' in config_path.read_text()


def test_save_applies_volume_to_the_mixer_immediately_when_enabled(
    app_dir, config_path, monkeypatch
):
    calls = []
    monkeypatch.setattr(
        admin_server.GoalHornPlayer,
        "_amixer",
        staticmethod(lambda cmd: calls.append(cmd) or True),
    )

    async def scenario(client):
        await _skip_initial(client)
        await client.send(
            json.dumps(
                {"type": "save", "section": "audio", "data": {"enabled": True, "volume": 65}}
            )
        )
        return await client.recv(), await client.recv()

    asyncio.run(_serve_and_run(scenario))
    assert calls == [["amixer", "-q", "sset", "PCM", "65%"]]


def test_save_rejects_an_unknown_field_without_writing_the_file(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "save", "section": "audio", "data": {"bogus": "x"}}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "bogus" in message["message"]
    assert config_path.read_text() == ""


def test_save_rejects_the_wrong_type_without_writing_the_file(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(
            json.dumps({"type": "save", "section": "audio", "data": {"enabled": "not a bool"}})
        )
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "enabled" in message["message"]
    assert config_path.read_text() == ""


def test_save_rejects_an_unknown_section(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "save", "section": "bogus-section", "data": {}}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "bogus-section" in message["message"]


def test_unknown_message_type_gets_an_error_not_a_crash(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "not-a-real-type"}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received)["type"] == "error"


def test_invalid_json_gets_an_error_not_a_crash(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        await client.send("not json at all")
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received)["type"] == "error"


# -- story 3: the idle rotation list ------------------------------------------


def test_sends_the_current_rotation_on_connect(app_dir, config_path):
    config_path.write_text(
        '[[rotation]]\nscreen = "standings"\nseconds = 12\n\n'
        '[[rotation]]\nscreen = "clock"\nseconds = 8\n'
    )

    async def scenario(client):
        await client.recv()  # version
        await client.recv()  # audio
        await client.recv()  # scoreboard
        await client.recv()  # status
        await client.recv()  # panel
        await client.recv()  # night_mode
        await client.recv()  # wifi
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {
        "type": "config",
        "section": "rotation",
        "data": [
            {"screen": "standings", "seconds": 12.0},
            {"screen": "clock", "seconds": 8.0},
        ],
    }


def test_rotation_save_writes_the_list_in_the_given_order(app_dir, config_path):
    rows = [{"screen": "clock", "seconds": 5}, {"screen": "standings", "seconds": 15}]

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "save", "section": "rotation", "data": rows}))
        return await client.recv(), await client.recv()

    saved, fresh = asyncio.run(_serve_and_run(scenario))
    assert json.loads(saved) == {"type": "saved", "section": "rotation"}
    assert json.loads(fresh)["data"] == [
        {"screen": "clock", "seconds": 5.0},
        {"screen": "standings", "seconds": 15.0},
    ]
    # Order in the file matches the order sent -- no separate "order" field
    # to sort by (#151's HTML version needed one; this doesn't).
    text = config_path.read_text()
    assert text.index('screen = "clock"') < text.index('screen = "standings"')


def test_rotation_save_rejects_an_unknown_screen(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = [{"screen": "bogus-screen", "seconds": 5}]
        await client.send(json.dumps({"type": "save", "section": "rotation", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "row 1" in message["message"]
    assert config_path.read_text() == ""


def test_rotation_save_accepts_college_screens_and_rejects_unknown_ones(app_dir, config_path):
    """#579: the college football screens are their own names (and a sport of their own)."""

    async def scenario(client, rows):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "save", "section": "rotation", "data": rows}))
        return json.loads(await client.recv())

    good = [{"screen": "cfb_ap", "seconds": 8}, {"screen": "cfb_preview", "seconds": 6}]
    assert asyncio.run(_serve_and_run(lambda c: scenario(c, good))) == {
        "type": "saved",
        "section": "rotation",
    }
    assert 'screen = "cfb_ap"' in config_path.read_text()
    bad = asyncio.run(_serve_and_run(lambda c: scenario(c, [{"screen": "cfb_nope", "seconds": 8}])))
    assert bad["type"] == "error" and "row 1" in bad["message"]


@pytest.mark.parametrize("seconds", [0, -5, "five", True])
def test_rotation_save_rejects_non_positive_or_non_numeric_seconds(app_dir, config_path, seconds):
    async def scenario(client):
        await _skip_initial(client)
        data = [{"screen": "clock", "seconds": seconds}]
        await client.send(json.dumps({"type": "save", "section": "rotation", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert config_path.read_text() == ""


def test_rotation_save_rejects_more_than_the_row_cap(app_dir, config_path):
    rows = [{"screen": "clock", "seconds": 5}] * (admin_server.ROTATION_MAX_ROWS + 1)

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "save", "section": "rotation", "data": rows}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert str(admin_server.ROTATION_MAX_ROWS) in message["message"]
    assert config_path.read_text() == ""


def test_rotation_save_rejects_a_non_list_payload(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {"screen": "clock", "seconds": 5}  # a single row, not wrapped in a list
        await client.send(json.dumps({"type": "save", "section": "rotation", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received)["type"] == "error"


def test_rotation_save_accepts_an_empty_list(app_dir, config_path):
    """Empty is valid -- falls back to the built-in default rotation, same
    as config.py's own _parse_rotation treats an absent/empty [[rotation]]."""

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "save", "section": "rotation", "data": []}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {"type": "saved", "section": "rotation"}


# -- story 4: Software update and Reboot -------------------------------------


def test_sends_the_current_update_config_on_connect(app_dir, config_path, state_file):
    state_file.write_text(
        json.dumps(
            {
                "installed": "v2026.09.29",
                "latest": "v2026.09.30",
                "checked_at": "2026-09-30T00:00:00+00:00",
                "available": True,
                "applicable": True,
            }
        )
    )

    async def scenario(client):
        await client.recv()  # version
        await client.recv()  # audio
        await client.recv()  # scoreboard
        await client.recv()  # status
        await client.recv()  # panel
        await client.recv()  # night_mode
        await client.recv()  # wifi
        await client.recv()  # rotation
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {
        "type": "config",
        "section": "update",
        "data": {
            "installed": "v2026.09.29",
            "latest": "v2026.09.30",
            "checked_at": "2026-09-30T00:00:00+00:00",
            "error": "",
            "reason": "",
            "available": True,
            "applicable": True,
            "last_apply": "",
            "image_changes": None,
            "branch": "main",
            "auto_apply": False,
            "channels": ["main"],
        },
    }


def test_update_check_acks_immediately_and_starts_the_check_unit(
    app_dir, config_path, fake_systemctl
):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "update_check"}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {"type": "checking"}
    assert fake_systemctl == [["systemctl", "start", "--no-block", "scoreboard-update-now.service"]]


def test_update_apply_acks_immediately_and_starts_the_apply_unit(
    app_dir, config_path, fake_systemctl
):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "update_apply"}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {"type": "applying"}
    assert fake_systemctl == [
        ["systemctl", "start", "--no-block", "scoreboard-update-apply.service"]
    ]


def test_reboot_acks_immediately_and_calls_systemctl_reboot(app_dir, config_path, fake_systemctl):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "reboot"}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {"type": "rebooting"}
    assert fake_systemctl == [["systemctl", "reboot"]]


def test_shutdown_acks_and_calls_systemctl_poweroff(app_dir, config_path, fake_systemctl):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "shutdown"}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {"type": "shutting_down"}
    assert fake_systemctl == [["systemctl", "poweroff"]]


def test_horn_test_reports_not_played_when_audio_disabled(app_dir, config_path):
    """enabled=False short-circuits before GoalHornPlayer ever touches a
    subprocess, so this needs no fake runner at all."""
    config_path.write_text("[audio]\nenabled = false\n")

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "test_horn"}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {"type": "horn_tested", "played": False, "reason": ""}


def test_horn_test_plays_the_top_hockey_teams_horn_when_enabled(
    app_dir, config_path, tmp_path, monkeypatch
):
    # A synthetic horn_dir with both a team-specific and a default file --
    # not the repo's own real assets/horns/ (NSH.wav there is a git-
    # ignored local drop-in, never committed, so relying on it broke this
    # test in CI's clean checkout). Both files present proves this uses
    # the same team-specific-first lookup a real goal would, not just
    # "some file got played".
    horn_dir = tmp_path / "horns"
    horn_dir.mkdir()
    (horn_dir / "_default.wav").write_bytes(b"fake wav")
    config_path.write_text(
        f'[audio]\nenabled = true\nhorn_dir = "{horn_dir}"\nvolume = 33\n'
        '[[teams]]\nsport = "hockey"\nteam = "NSH"\n'
    )
    calls = []
    mixer_calls = []
    monkeypatch.setattr(
        admin_server.GoalHornPlayer, "_popen", staticmethod(lambda cmd: calls.append(cmd))
    )
    monkeypatch.setattr(
        admin_server.GoalHornPlayer,
        "_amixer",
        staticmethod(lambda cmd: mixer_calls.append(cmd) or True),
    )

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "test_horn"}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {"type": "horn_tested", "played": True, "reason": ""}
    assert len(calls) == 1
    assert calls[0][0] == "aplay"
    assert calls[0][-1].endswith("_default.wav")
    assert mixer_calls == [["amixer", "-q", "sset", "PCM", "33%"]]


def test_watcher_broadcasts_when_the_update_state_file_changes(
    app_dir, config_path, state_file, monkeypatch
):
    """The actual point of story 4: a check/apply happening out of process
    (a real board would run it via systemd, not this call) still reaches
    every connected client without anyone asking again."""
    monkeypatch.setattr(admin_server, "UPDATE_POLL_SECONDS", 0.02)

    async def scenario():
        watcher = asyncio.create_task(admin_server._watch_update_state())
        try:
            async with serve(admin_server._handle, "localhost", 0) as server:
                port = server.sockets[0].getsockname()[1]
                async with connect(f"ws://localhost:{port}/") as client:
                    await _skip_initial(client)
                    state_file.write_text(
                        json.dumps({"installed": "v1", "latest": "v2", "available": True})
                    )
                    message = await asyncio.wait_for(client.recv(), timeout=2)
                    return json.loads(message)
        finally:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher

    received = asyncio.run(scenario())
    assert received["type"] == "config"
    assert received["section"] == "update"
    assert received["data"]["installed"] == "v1"
    assert received["data"]["latest"] == "v2"
    assert received["data"]["available"] is True


def test_watcher_broadcasts_to_every_connected_client(
    app_dir, config_path, state_file, monkeypatch
):
    monkeypatch.setattr(admin_server, "UPDATE_POLL_SECONDS", 0.02)

    async def scenario():
        watcher = asyncio.create_task(admin_server._watch_update_state())
        try:
            async with serve(admin_server._handle, "localhost", 0) as server:
                port = server.sockets[0].getsockname()[1]
                async with (
                    connect(f"ws://localhost:{port}/") as client_a,
                    connect(f"ws://localhost:{port}/") as client_b,
                ):
                    await _skip_initial(client_a)
                    await _skip_initial(client_b)
                    state_file.write_text(json.dumps({"installed": "v1"}))
                    a = await asyncio.wait_for(client_a.recv(), timeout=2)
                    b = await asyncio.wait_for(client_b.recv(), timeout=2)
                    return json.loads(a), json.loads(b)
        finally:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher

    a, b = asyncio.run(scenario())
    assert a["data"]["installed"] == b["data"]["installed"] == "v1"


# -- story 5: the Scoreboard section ------------------------------------------


_DEFAULT_SCOREBOARD_DATA = {
    "timezone": "America/Chicago",
    "rotate_seconds": 8.0,
    "poll_seconds": 60.0,
    "live_poll_seconds": 15.0,
    "shootout_poll_seconds": 5.0,
    "show_clock_when_idle": True,
    "prefer_favourite": True,
    "show_logos": True,
    "logo_variant": "dark",
    "goal_flash_seconds": 6.0,
    "goal_detail_seconds": 8.0,
    "three_stars_seconds": 8.0,
    "broadcast_delay_seconds": 0.0,
    "countdown_hours": 2.0,
    "final_hold_minutes": 30.0,
    "show_standings": True,
    "show_clock_between_games": False,
    "scores_grid": False,
}

#: show_standings is a real ScoreboardConfig field (and so is in the
#: asdict payload the server sends on connect, above), but is no longer
#: one this section's own save message validates -- the Rotation
#: section's [[rotation]] list is the authoritative control for whether
#: "standings" appears in the idle rotation now (#150/#151); show_standings
#: only still feeds the *derived default* rotation for a board with no
#: explicit [[rotation]]. Every save-message test below sends this, not
#: _DEFAULT_SCOREBOARD_DATA directly, the same way the frontend's
#: saveScoreboard strips it before calling save().
_SCOREBOARD_SAVE_DATA = {k: v for k, v in _DEFAULT_SCOREBOARD_DATA.items() if k != "show_standings"}


def test_sends_the_current_scoreboard_config_on_connect(app_dir, config_path):
    async def scenario(client):
        await client.recv()  # version
        await client.recv()  # audio
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {
        "type": "config",
        "section": "scoreboard",
        "data": _DEFAULT_SCOREBOARD_DATA,
    }


def test_scoreboard_save_writes_the_file_and_confirms_with_fresh_config(app_dir, config_path):
    new_values = {**_SCOREBOARD_SAVE_DATA, "rotate_seconds": 12.0, "show_logos": False}

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "save", "section": "scoreboard", "data": new_values}))
        return await client.recv(), await client.recv()

    saved, fresh = asyncio.run(_serve_and_run(scenario))
    assert json.loads(saved) == {"type": "saved", "section": "scoreboard"}
    fresh_data = json.loads(fresh)["data"]
    assert fresh_data["rotate_seconds"] == 12.0
    assert fresh_data["show_logos"] is False
    assert "rotate_seconds = 12.0" in config_path.read_text()


def test_scoreboard_save_rejects_an_unknown_field_without_writing_the_file(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {**_SCOREBOARD_SAVE_DATA, "bogus": "x"}
        await client.send(json.dumps({"type": "save", "section": "scoreboard", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "bogus" in message["message"]
    assert config_path.read_text() == ""


def test_scoreboard_save_rejects_the_wrong_type(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {**_SCOREBOARD_SAVE_DATA, "rotate_seconds": "not a number"}
        await client.send(json.dumps({"type": "save", "section": "scoreboard", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "rotate_seconds" in message["message"]
    assert config_path.read_text() == ""


@pytest.mark.parametrize("seconds", [3.9, 15.5])
def test_scoreboard_save_rejects_a_goal_flash_outside_4_to_15(app_dir, config_path, seconds):
    """#338: rejected with a message rather than clamped, so the page shows
    why; the boot TOML clamps instead (test_config)."""

    async def scenario(client):
        await _skip_initial(client)
        data = {**_SCOREBOARD_SAVE_DATA, "goal_flash_seconds": seconds}
        await client.send(json.dumps({"type": "save", "section": "scoreboard", "data": data}))
        return await client.recv()

    message = json.loads(asyncio.run(_serve_and_run(scenario)))
    assert message["type"] == "error"
    assert "goal_flash_seconds" in message["message"]
    assert "between 4 and 15" in message["message"]
    assert config_path.read_text() == ""


def test_scoreboard_save_accepts_the_goal_flash_bounds_themselves(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {**_SCOREBOARD_SAVE_DATA, "goal_flash_seconds": 15}
        await client.send(json.dumps({"type": "save", "section": "scoreboard", "data": data}))
        return await client.recv()

    message = json.loads(asyncio.run(_serve_and_run(scenario)))
    assert message["type"] != "error"
    assert "goal_flash_seconds = 15" in config_path.read_text()


def test_scoreboard_save_rejects_an_invalid_logo_variant(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {**_SCOREBOARD_SAVE_DATA, "logo_variant": "purple"}
        await client.send(json.dumps({"type": "save", "section": "scoreboard", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "logo_variant" in message["message"]
    assert config_path.read_text() == ""


def test_scoreboard_save_rejects_a_non_object_payload(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "save", "section": "scoreboard", "data": [1, 2]}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received)["type"] == "error"


# -- story 6: the Status page section -----------------------------------------


def test_sends_the_current_status_config_on_connect(app_dir, config_path):
    config_path.write_text("[status]\nenabled = false\nport = 9000\n")

    async def scenario(client):
        await client.recv()  # version
        await client.recv()  # audio
        await client.recv()  # scoreboard
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["section"] == "status"
    data = message["data"]
    assert (data["enabled"], data["port"], data["alias_port"]) == (False, 9000, 8080)
    assert (data["hostname"], data["local_alias"]) == ("", True)
    assert data["board_name"]  # what the board is called right now


def test_status_save_writes_the_file_and_confirms_with_fresh_config(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {"enabled": False, "port": 9090}
        await client.send(json.dumps({"type": "save", "section": "status", "data": data}))
        return await client.recv(), await client.recv()

    saved, fresh = asyncio.run(_serve_and_run(scenario))
    assert json.loads(saved) == {"type": "saved", "section": "status"}
    fresh = json.loads(fresh)
    assert fresh["section"] == "status"
    assert (fresh["data"]["enabled"], fresh["data"]["port"]) == (False, 9090)
    assert "port = 9090" in config_path.read_text()


def test_status_save_rejects_a_non_integer_port(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {"enabled": True, "port": 8080.5}
        await client.send(json.dumps({"type": "save", "section": "status", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "port" in message["message"]
    assert "whole number" in message["message"]
    assert config_path.read_text() == ""


def test_status_save_rejects_a_boolean_port(app_dir, config_path):
    """bool is a subclass of int in Python -- True/False must not slip
    through the "must be an int" check."""

    async def scenario(client):
        await _skip_initial(client)
        data = {"enabled": True, "port": True}
        await client.send(json.dumps({"type": "save", "section": "status", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "port" in message["message"]
    assert config_path.read_text() == ""


# -- story 7: the Panel section -------------------------------------------------


#: What a legal save can contain -- every _PANEL_FIELDS key. Excludes
#: pitch_mm: it's a real PanelConfig field (so it shows up in the payload
#: the server sends), but not one _PANEL_FIELDS validates, same as
#: status_server.py's own form never exposing it either (informational
#: only, the driver never reads it).
_DEFAULT_PANEL_SAVE_DATA = {
    "rows": 32,
    "cols": 64,
    "chain_length": 2,
    "parallel": 1,
    "hardware_mapping": "regular",
    "rgb_sequence": "RBG",
    "gpio_slowdown": 4,
    "pwm_bits": 11,
    "pwm_lsb_nanoseconds": 130,
    "brightness": 60,
    "limit_refresh_rate_hz": 0,
    "disable_hardware_pulsing": False,
    "pixel_mapper": "",
    "auto_brightness": False,
    "min_brightness": 10,
    "max_brightness": 100,
    "brightness_poll_seconds": 5.0,
}


def test_sends_the_current_panel_config_on_connect(app_dir, config_path):
    async def scenario(client):
        await client.recv()  # version
        await client.recv()  # audio
        await client.recv()  # scoreboard
        await client.recv()  # status
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {
        "type": "config",
        "section": "panel",
        "data": {**_DEFAULT_PANEL_SAVE_DATA, "pitch_mm": 2.5},
    }


def test_panel_save_writes_the_file_and_confirms_with_fresh_config(app_dir, config_path):
    new_values = {**_DEFAULT_PANEL_SAVE_DATA, "brightness": 80, "hardware_mapping": "adafruit-hat"}

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "save", "section": "panel", "data": new_values}))
        return await client.recv(), await client.recv()

    saved, fresh = asyncio.run(_serve_and_run(scenario))
    assert json.loads(saved) == {"type": "saved", "section": "panel"}
    fresh_data = json.loads(fresh)["data"]
    assert fresh_data["brightness"] == 80
    assert fresh_data["hardware_mapping"] == "adafruit-hat"
    assert 'hardware_mapping = "adafruit-hat"' in config_path.read_text()


def test_panel_save_rejects_an_unknown_field_without_writing_the_file(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {**_DEFAULT_PANEL_SAVE_DATA, "pitch_mm": 3.0}
        await client.send(json.dumps({"type": "save", "section": "panel", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "pitch_mm" in message["message"]
    assert config_path.read_text() == ""


def test_panel_save_rejects_the_wrong_type(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {**_DEFAULT_PANEL_SAVE_DATA, "rows": "not an int"}
        await client.send(json.dumps({"type": "save", "section": "panel", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "rows" in message["message"]
    assert config_path.read_text() == ""


def test_panel_save_rejects_an_invalid_hardware_mapping(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {**_DEFAULT_PANEL_SAVE_DATA, "hardware_mapping": "bogus-mapping"}
        await client.send(json.dumps({"type": "save", "section": "panel", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "hardware_mapping" in message["message"]
    assert config_path.read_text() == ""


def test_panel_save_rejects_an_invalid_rgb_sequence(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {**_DEFAULT_PANEL_SAVE_DATA, "rgb_sequence": "XYZ"}
        await client.send(json.dumps({"type": "save", "section": "panel", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "rgb_sequence" in message["message"]
    assert config_path.read_text() == ""


def test_panel_save_rejects_a_non_object_payload(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "save", "section": "panel", "data": [1, 2]}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received)["type"] == "error"


# -- story 8: the Night mode section ---------------------------------------------


_DEFAULT_NIGHT_MODE_DATA = {
    "enabled": False,
    "start_time": "22:30",
    "end_time": "07:00",
    "dim_brightness": 0,
    "suppress_scope": "tracked",
    "cooldown_minutes": 15.0,
}


def test_sends_the_current_night_mode_config_on_connect(app_dir, config_path):
    async def scenario(client):
        await client.recv()  # version
        await client.recv()  # audio
        await client.recv()  # scoreboard
        await client.recv()  # status
        await client.recv()  # panel
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {
        "type": "config",
        "section": "night_mode",
        "data": _DEFAULT_NIGHT_MODE_DATA,
    }


def test_night_mode_save_writes_the_file_and_confirms_with_fresh_config(app_dir, config_path):
    new_values = {**_DEFAULT_NIGHT_MODE_DATA, "enabled": True, "suppress_scope": "all"}

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "save", "section": "night_mode", "data": new_values}))
        return await client.recv(), await client.recv()

    saved, fresh = asyncio.run(_serve_and_run(scenario))
    assert json.loads(saved) == {"type": "saved", "section": "night_mode"}
    fresh_data = json.loads(fresh)["data"]
    assert fresh_data["enabled"] is True
    assert fresh_data["suppress_scope"] == "all"
    assert "enabled = true" in config_path.read_text()


def test_night_mode_save_rejects_an_unknown_field_without_writing_the_file(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {**_DEFAULT_NIGHT_MODE_DATA, "bogus": "x"}
        await client.send(json.dumps({"type": "save", "section": "night_mode", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "bogus" in message["message"]
    assert config_path.read_text() == ""


def test_night_mode_save_rejects_the_wrong_type(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {**_DEFAULT_NIGHT_MODE_DATA, "dim_brightness": "not an int"}
        await client.send(json.dumps({"type": "save", "section": "night_mode", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "dim_brightness" in message["message"]
    assert config_path.read_text() == ""


def test_night_mode_save_rejects_an_invalid_suppress_scope(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {**_DEFAULT_NIGHT_MODE_DATA, "suppress_scope": "bogus-scope"}
        await client.send(json.dumps({"type": "save", "section": "night_mode", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "suppress_scope" in message["message"]
    assert config_path.read_text() == ""


def test_night_mode_save_rejects_a_non_object_payload(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "save", "section": "night_mode", "data": [1, 2]}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received)["type"] == "error"


# -- story 9: the Wi-Fi section -----------------------------------------------


def test_sends_the_current_wifi_config_on_connect(app_dir, config_path):
    async def scenario(client):
        await client.recv()  # version
        await client.recv()  # audio
        await client.recv()  # scoreboard
        await client.recv()  # status
        await client.recv()  # panel
        await client.recv()  # night_mode
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {
        "type": "config",
        "section": "wifi",
        "data": {"connect_timeout_seconds": 90.0},
    }


def test_wifi_save_writes_the_file_and_confirms_with_fresh_config(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {"connect_timeout_seconds": 45}
        await client.send(json.dumps({"type": "save", "section": "wifi", "data": data}))
        return await client.recv(), await client.recv()

    saved, fresh = asyncio.run(_serve_and_run(scenario))
    assert json.loads(saved) == {"type": "saved", "section": "wifi"}
    assert json.loads(fresh) == {
        "type": "config",
        "section": "wifi",
        "data": {"connect_timeout_seconds": 45.0},
    }
    assert "connect_timeout_seconds = 45" in config_path.read_text()


def test_wifi_save_does_not_disturb_ssid_or_password_in_the_file(app_dir, config_path):
    """ssid/password/country aren't modelled by _WIFI_FIELDS at all -- a
    save must only ever touch connect_timeout_seconds, never clobber the
    other keys in the same [wifi] table (config.py's Settings.save()
    patches individual keys, not the whole table, but this is the one
    section where accidentally doing the latter would be dangerous)."""
    config_path.write_text('[wifi]\nssid = "MyNetwork"\npassword = "hunter2"\n')

    async def scenario(client):
        await _skip_initial(client)
        data = {"connect_timeout_seconds": 30}
        await client.send(json.dumps({"type": "save", "section": "wifi", "data": data}))
        return await client.recv(), await client.recv()

    asyncio.run(_serve_and_run(scenario))
    text = config_path.read_text()
    assert 'ssid = "MyNetwork"' in text
    assert 'password = "hunter2"' in text
    assert "connect_timeout_seconds = 30" in text


def test_wifi_save_rejects_an_unknown_field_without_writing_the_file(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {"connect_timeout_seconds": 90, "ssid": "MyNetwork"}
        await client.send(json.dumps({"type": "save", "section": "wifi", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "ssid" in message["message"]
    assert config_path.read_text() == ""


def test_wifi_save_rejects_the_wrong_type(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = {"connect_timeout_seconds": "not a number"}
        await client.send(json.dumps({"type": "save", "section": "wifi", "data": data}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error"
    assert "connect_timeout_seconds" in message["message"]
    assert config_path.read_text() == ""


def test_wifi_save_rejects_a_non_object_payload(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "save", "section": "wifi", "data": [1, 2]}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received)["type"] == "error"


# -- story 10: static file serving, the snapshot message, AdminServer -------


def test_static_get_serves_index_html(admin_dir):
    status, headers, body = asyncio.run(_serve_and_get("/"))
    assert status == 200
    assert headers["Content-Type"] == "text/html; charset=utf-8"
    assert body == b"<!doctype html><title>admin</title>"


def test_static_get_serves_a_real_asset_with_its_content_type(admin_dir):
    status, headers, body = asyncio.run(_serve_and_get("/app.js"))
    assert status == 200
    assert headers["Content-Type"] == "text/javascript; charset=utf-8"
    assert body == b"console.log('hi')"


def test_static_get_falls_back_to_index_html_for_an_unknown_path(admin_dir):
    """A single-page app with one real route -- any other path (a client-
    side route, or just a typo) gets index.html, same as any other SPA's
    server-side fallback."""
    status, _, body = asyncio.run(_serve_and_get("/some/unknown/path"))
    assert status == 200
    assert body == b"<!doctype html><title>admin</title>"


def test_static_get_rejects_path_traversal(admin_dir):
    """A request for something outside ADMIN_DIR falls back to index.html
    (not a 500, not a real file from elsewhere on disk)."""
    status, _, body = asyncio.run(_serve_and_get("/../../../../etc/passwd"))
    assert status == 200
    assert body == b"<!doctype html><title>admin</title>"


def test_websocket_upgrade_still_works_with_process_request_installed(admin_dir):
    """The same disambiguation _process_request relies on (the Upgrade
    header, not the path) -- a real WS handshake at "/" must still work
    once static-file serving is wired onto the same port."""

    async def scenario(client):
        return await client.recv()

    async def run():
        async with serve(
            admin_server._handle,
            "localhost",
            0,
            process_request=admin_server._process_request,
        ) as server:
            port = server.sockets[0].getsockname()[1]
            async with connect(f"ws://localhost:{port}/") as client:
                return await scenario(client)

    received = asyncio.run(run())
    assert json.loads(received)["type"] == "version"


def test_sends_an_empty_snapshot_with_no_provider_configured(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client, n=10)  # everything up to but not including snapshot
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {"type": "snapshot", "data": {}}


def test_sends_the_configured_snapshot_on_connect(app_dir, config_path, monkeypatch):
    monkeypatch.setattr(admin_server, "SNAPSHOT_PROVIDER", lambda: {"scene": "game", "error": ""})

    async def scenario(client):
        await _skip_initial(client, n=10)
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {
        "type": "snapshot",
        "data": {"scene": "game", "error": ""},
    }


def test_watcher_broadcasts_a_changed_snapshot(app_dir, config_path, monkeypatch):
    """Same proven shape as _watch_update_state's own broadcast test --
    the actual point of story 10's snapshot section: a scene change reaches
    every connected client without anyone asking again."""
    monkeypatch.setattr(admin_server, "SNAPSHOT_POLL_SECONDS", 0.02)
    # A mutable dict the test flips directly, not a stateful iterator --
    # SNAPSHOT_PROVIDER is called from two independent places (the
    # connect-time send and the watcher's own poll loop), so an iterator
    # shared between them would race on which call consumes which value.
    state = {"scene": "preview"}
    monkeypatch.setattr(admin_server, "SNAPSHOT_PROVIDER", lambda: dict(state))

    async def scenario():
        watcher = asyncio.create_task(admin_server._watch_snapshot())
        try:
            async with serve(admin_server._handle, "localhost", 0) as server:
                port = server.sockets[0].getsockname()[1]
                async with connect(f"ws://localhost:{port}/") as client:
                    await _skip_initial(client, n=10)  # up to but not including the first snapshot
                    first = json.loads(await client.recv())
                    await client.recv()  # holiday, sent after the snapshot
                    await client.recv()  # football_rotation, sent after holiday
                    await client.recv()  # teams, sent after that
                    await client.recv()  # dates, sent after teams
                    await client.recv()  # college_teams
                    await client.recv()  # stocks
                    await client.recv()  # integrations, sent last
                    state["scene"] = "game"
                    second = json.loads(await asyncio.wait_for(client.recv(), timeout=2))
                    return first, second
        finally:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher

    first, second = asyncio.run(scenario())
    assert first["data"]["scene"] == "preview"
    assert second["data"]["scene"] == "game"


def test_admin_server_class_starts_and_stops(app_dir, config_path):
    server = admin_server.AdminServer(config_path=str(config_path), port=0, host="localhost")
    server.start()
    try:
        assert server.port != 0
        with sync_connect(f"ws://localhost:{server.port}/", open_timeout=5) as ws:
            message = json.loads(ws.recv(timeout=5))
            assert message["type"] == "version"
    finally:
        server.stop()


def test_admin_server_class_sets_config_path_and_snapshot_provider(app_dir, config_path, tmp_path):
    """start() repoints the module-global CONFIG_PATH/SNAPSHOT_PROVIDER at
    this instance's own values -- the same "just assign the module global"
    convention the rest of this test file already relies on, now exercised
    through the real class instead of a fixture."""
    other_config = tmp_path / "other.toml"
    other_config.write_text('[audio]\nenabled = false\ndevice = "hw:9,0"\nhorn_dir = ""\n')
    server = admin_server.AdminServer(
        config_path=str(other_config),
        port=0,
        host="localhost",
        snapshot=lambda: {"scene": "final"},
    )
    server.start()
    try:
        with sync_connect(f"ws://localhost:{server.port}/", open_timeout=5) as ws:
            messages = [json.loads(ws.recv(timeout=5)) for _ in range(14)]
        audio = next(m for m in messages if m.get("section") == "audio")
        assert audio["data"]["device"] == "hw:9,0"
        snapshot = next(m for m in messages if m["type"] == "snapshot")
        assert snapshot["data"] == {"scene": "final"}
    finally:
        server.stop()


def test_admin_server_class_port_resolves_a_requested_port_of_zero(app_dir, config_path):
    server = admin_server.AdminServer(config_path=str(config_path), port=0, host="localhost")
    assert server.port == 0  # not started yet -- still the requested value
    server.start()
    try:
        assert server.port != 0
    finally:
        server.stop()
    assert server.port == 0  # stop() clears the resolved port


# -- goal horn upload (#193) ---------------------------------------------------


def _wav_b64(frames=100):
    import base64
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
        wav.writeframes(b"\x00\x00" * frames)
    return base64.b64encode(buf.getvalue()).decode()


@pytest.fixture
def upload_dir(tmp_path, monkeypatch):
    path = tmp_path / "uploaded-horns"
    monkeypatch.setenv("SCOREBOARD_UPLOAD_HORN_DIR", str(path))
    return path


def _upload(team, data):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "upload_horn", "team": team, "data": data}))
        return json.loads(await client.recv())

    return asyncio.run(_serve_and_run(scenario))


def test_upload_horn_stores_each_slots_file(app_dir, config_path, upload_dir):
    names = {
        "default": "_default.wav",
        "fb_td": "_football_td.wav",
        "fb_fg": "_football_fg.wav",
        "cfb_td": "_college_td.wav",
        "cfb_fg": "_college_fg.wav",
        "ding": "_ding.wav",
        "wah_wah": "_wah_wah.wav",
    }
    for slot, name in names.items():
        reply = _upload(slot, _wav_b64())
        assert reply["type"] == "horn_uploaded" and reply["name"] == name
        assert (upload_dir / name).is_file()


def test_upload_horn_default_overrides_the_shipped_one(app_dir, config_path, upload_dir):
    reply = _upload("default", _wav_b64())
    assert reply["name"] == "_default.wav"
    from scoreboard.audio import GoalHornPlayer

    assert GoalHornPlayer.default().path_for() == upload_dir / "_default.wav"


def test_upload_horn_ding_overrides_the_shipped_sound_and_is_listed(
    app_dir, config_path, upload_dir
):
    reply = _upload("ding", _wav_b64())
    assert reply["name"] == "_ding.wav"
    from scoreboard.audio import GoalHornPlayer

    assert GoalHornPlayer.default().ding_path() == upload_dir / "_ding.wav"
    assert {"team": "ding", "filename": "_ding.wav"} in admin_server._list_uploaded_horns()
    assert GoalHornPlayer.default().path_for() != upload_dir / "_ding.wav"


@pytest.mark.parametrize("team", ["../evil", "XXX", "nsh", "NSH", "wah_wah2", "fb_td:BUF", None, 5])
def test_upload_horn_rejects_unknown_team(app_dir, config_path, upload_dir, team):
    reply = _upload(team, _wav_b64())
    assert reply["type"] == "error" and reply["section"] == "horn_upload"
    assert not upload_dir.exists()


def test_upload_horn_rejects_non_wav_and_bad_base64(app_dir, config_path, upload_dir):
    import base64

    not_wav = base64.b64encode(b"definitely not audio").decode()
    assert "valid WAV or MP3" in _upload("default", not_wav)["message"]
    assert "base64" in _upload("default", "!!!")["message"]
    assert "no audio" in _upload("default", _wav_b64(frames=0))["message"]
    assert not upload_dir.exists()


def _mp3_b64(id3=False):
    import base64

    frame = b"\xff\xfb\x90\x00" + b"\x00" * 100
    tag = b"ID3\x03\x00\x00\x00\x00\x00\x05" + b"\x00" * 5 if id3 else b""
    return base64.b64encode(tag + frame).decode()


def _fake_decoder(monkeypatch, wav_b64=None, missing=False):
    """Stands in for mpg123: writes a WAV to the -w path, like the real one."""
    import base64
    import subprocess

    from scoreboard import audio_normalize

    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if missing:
            raise FileNotFoundError("mpg123")
        out = cmd[cmd.index("-w") + 1]
        with open(out, "wb") as f:
            f.write(base64.b64decode(wav_b64 or _tone_b64(2000)))
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(audio_normalize, "_run", run)
    return calls


def _tone_b64(amplitude, seconds=1.0, rate=8000):
    import base64
    import io
    import math
    import struct
    import wave

    n = int(seconds * rate)
    frames = b"".join(
        struct.pack("<h", round(amplitude * math.sin(2 * math.pi * 440 * i / rate)))
        for i in range(n)
    )
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(frames)
    return base64.b64encode(buf.getvalue()).decode()


@pytest.mark.parametrize("id3", [False, True])
def test_upload_horn_decodes_mp3_and_stores_wav(app_dir, config_path, upload_dir, monkeypatch, id3):
    calls = _fake_decoder(monkeypatch)
    reply = _upload("default", _mp3_b64(id3))
    assert reply["name"] == "_default.wav" and "normalized" in reply["note"]
    assert (upload_dir / "_default.wav").is_file()
    assert not (upload_dir / "_default.mp3").exists()
    assert calls[0][0] == "mpg123"


def test_upload_horn_mp3_without_mpg123_is_rejected(app_dir, config_path, upload_dir, monkeypatch):
    _fake_decoder(monkeypatch, missing=True)
    reply = _upload("default", _mp3_b64())
    assert reply["type"] == "error" and "mpg123" in reply["message"]
    assert not upload_dir.exists()


@pytest.fixture(autouse=True)
def no_ffmpeg(monkeypatch):
    """The suite runs the mpg123/stdlib path unless a test installs ffmpeg."""
    from scoreboard import audio_normalize

    monkeypatch.setattr(audio_normalize, "_which", lambda name: None)


def _fake_ffmpeg(monkeypatch, wav_b64=None, returncode=0, timeout=False):
    import base64
    import subprocess

    from scoreboard import audio_normalize

    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if timeout:
            raise subprocess.TimeoutExpired(cmd, 1)
        if returncode == 0:
            with open(cmd[-1], "wb") as f:
                f.write(base64.b64decode(wav_b64 or _tone_b64(2000)))
        return subprocess.CompletedProcess(cmd, returncode, b"", b"")

    monkeypatch.setattr(audio_normalize, "_which", lambda name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(audio_normalize, "_run", run)
    return calls


def test_upload_horn_uses_ffmpeg_for_any_format(app_dir, config_path, upload_dir, monkeypatch):
    import base64

    calls = _fake_ffmpeg(monkeypatch)
    reply = _upload("default", base64.b64encode(b"OggS-not-really-but-ffmpeg-decides").decode())
    assert reply["name"] == "_default.wav" and "normalized" in reply["note"]
    rms, _ = _stored_levels(upload_dir / "_default.wav")
    assert abs(rms + 6.3) < 1.0
    argv = calls[0]
    assert argv[0] == "ffmpeg" and "-nostdin" in argv
    assert not any("NSH" in part for part in argv)


def test_upload_horn_ffmpeg_failure_is_a_readable_error(
    app_dir, config_path, upload_dir, monkeypatch
):
    _fake_ffmpeg(monkeypatch, returncode=1)
    reply = _upload("default", _mp3_b64())
    assert reply["type"] == "error" and "decode" in reply["message"]
    assert not upload_dir.exists()


def test_upload_horn_ffmpeg_timeout_is_a_readable_error(
    app_dir, config_path, upload_dir, monkeypatch
):
    _fake_ffmpeg(monkeypatch, timeout=True)
    assert "too long to decode" in _upload("default", _mp3_b64())["message"]


def test_upload_horn_ffmpeg_over_long_clip_is_rejected(
    app_dir, config_path, upload_dir, monkeypatch
):
    _fake_ffmpeg(monkeypatch, wav_b64=_tone_b64(3000, seconds=61, rate=4000))
    assert "too long" in _upload("default", _mp3_b64())["message"]


def test_upload_horn_without_ffmpeg_names_the_package_for_other_formats(
    app_dir, config_path, upload_dir
):
    import base64

    reply = _upload("default", base64.b64encode(b"fLaC" + b"\x00" * 50).decode())
    assert reply["type"] == "error" and "apt-get install -y ffmpeg" in reply["message"]
    assert not upload_dir.exists()


def test_upload_horn_replaces_other_format(app_dir, config_path, upload_dir):
    upload_dir.mkdir()
    (upload_dir / "_default.mp3").write_bytes(b"old")
    _upload("default", _wav_b64())
    assert (upload_dir / "_default.wav").is_file()
    assert not (upload_dir / "_default.mp3").exists()


def _stored_levels(path):
    import array
    import math
    import wave

    with wave.open(str(path)) as wav:
        data = array.array("h", wav.readframes(wav.getnframes()))
    rms = 20 * math.log10(math.sqrt(sum(x * x for x in data) / len(data)) / 32768)
    peak = 20 * math.log10(max(abs(x) for x in data) / 32768)
    return rms, peak


@pytest.mark.parametrize("amplitude", [500, 3000, 12000])
def test_upload_horn_normalizes_to_the_target(app_dir, config_path, upload_dir, amplitude):
    from scoreboard import audio_normalize

    reply = _upload("default", _tone_b64(amplitude))
    assert reply["type"] == "horn_uploaded" and reply["gain_db"] is not None
    rms, peak = _stored_levels(upload_dir / "_default.wav")
    assert peak <= audio_normalize.PEAK_CEILING_DBFS + 0.1
    # A sine's peak is 3 dB over its RMS, so the target is reachable.
    assert abs(rms - audio_normalize.TARGET_RMS_DBFS) < 1.0


def test_upload_horn_peak_ceiling_limits_gain(app_dir, config_path, upload_dir):
    import base64
    import io
    import wave

    from scoreboard import audio_normalize

    # A sparse click: tiny RMS, full-scale-ish peak, so the ceiling binds.
    frames = bytearray(b"\x00\x00" * 8000)
    frames[0:2] = (20000).to_bytes(2, "little", signed=True)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
        wav.writeframes(bytes(frames))
    reply = _upload("default", base64.b64encode(buf.getvalue()).decode())
    assert "limited by peak" in reply["note"]
    _, peak = _stored_levels(upload_dir / "_default.wav")
    assert peak <= audio_normalize.PEAK_CEILING_DBFS + 0.1


def test_upload_horn_silent_file_is_stored_unchanged(app_dir, config_path, upload_dir):
    import base64

    data = _wav_b64()
    reply = _upload("default", data)
    assert reply["gain_db"] is None and "silent" in reply["note"]
    assert (upload_dir / "_default.wav").read_bytes() == base64.b64decode(data)


def test_upload_horn_accepts_a_clip_just_under_a_minute(app_dir, config_path, upload_dir):
    reply = _upload("default", _tone_b64(3000, seconds=59, rate=4000))
    assert reply["type"] != "error", reply
    assert (upload_dir / "_default.wav").exists()


def test_upload_horn_rejects_over_long_clip(app_dir, config_path, upload_dir):
    reply = _upload("default", _tone_b64(3000, seconds=61, rate=4000))
    assert reply["type"] == "error" and "too long" in reply["message"]
    assert not upload_dir.exists()


def test_upload_horn_accepts_a_clip_up_to_30_seconds(app_dir, config_path, upload_dir):
    reply = _upload("default", _tone_b64(3000, seconds=29))
    assert reply["type"] == "horn_uploaded"


def test_upload_horn_rejects_a_corrupt_mp3(app_dir, config_path, upload_dir, monkeypatch):
    import subprocess

    from scoreboard import audio_normalize

    monkeypatch.setattr(
        audio_normalize, "_run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, b"", b"")
    )
    reply = _upload("default", _mp3_b64())
    assert reply["type"] == "error" and "decode" in reply["message"]
    assert not upload_dir.exists()


def test_upload_horn_rejects_oversize(app_dir, config_path, upload_dir, monkeypatch):
    monkeypatch.setattr(admin_server, "HORN_MAX_BYTES", 100)
    assert "too large" in _upload("default", _wav_b64(frames=500))["message"]
    assert not upload_dir.exists()


# -- follow-up: the "Custom goal horns" list (play/delete an upload) ----------


def test_sends_an_empty_horn_list_on_connect_with_no_uploads(app_dir, config_path, upload_dir):
    async def scenario(client):
        await _skip_initial(client, n=9)  # up to but not including horn_list
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {"type": "horn_list", "horns": []}


def test_sends_the_current_horn_list_on_connect(app_dir, config_path, upload_dir):
    upload_dir.mkdir()
    (upload_dir / "_default.mp3").write_bytes(b"x")
    (upload_dir / "_ding.wav").write_bytes(b"x")
    (upload_dir / "NSH.wav").write_bytes(b"x")  # an old per-team upload: not offered any more

    async def scenario(client):
        await _skip_initial(client, n=9)
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {
        "type": "horn_list",
        "horns": [
            {"team": "default", "filename": "_default.mp3"},
            {"team": "ding", "filename": "_ding.wav"},
        ],
    }


def test_upload_horn_broadcasts_the_updated_list_to_the_uploading_client(
    app_dir, config_path, upload_dir
):
    """_broadcast() iterates every connected client, including whichever one
    triggered it -- so even a single connection sees its own "horn_uploaded"
    ack followed by a fresh "horn_list" push, not just the direct reply."""

    async def scenario(client):
        await _skip_initial(client, n=9)  # up to but not including horn_list
        before = json.loads(await client.recv())  # horn_list
        await client.recv()  # snapshot
        await client.recv()  # holiday
        await client.recv()  # football_rotation
        await client.recv()  # teams
        await client.recv()  # dates
        await client.recv()  # college_teams
        await client.recv()  # stocks
        await client.recv()  # integrations, the 18th and last
        await client.send(
            json.dumps({"type": "upload_horn", "team": "default", "data": _wav_b64()})
        )
        ack = json.loads(await client.recv())
        after = json.loads(await client.recv())
        return before, ack, after

    before, ack, after = asyncio.run(_serve_and_run(scenario))
    assert before == {"type": "horn_list", "horns": []}
    assert ack["type"] == "horn_uploaded" and ack["name"] == "_default.wav"
    assert after == {
        "type": "horn_list",
        "horns": [{"team": "default", "filename": "_default.wav"}],
    }


def test_play_horn_plays_a_specific_slot_not_just_the_hockey_horn(
    app_dir, config_path, tmp_path, monkeypatch
):
    """play_horn answers "play this named slot": the NFL's touchdown, not the hockey horn."""
    horn_dir = tmp_path / "horns"
    horn_dir.mkdir()
    (horn_dir / "_football_td.wav").write_bytes(b"fake wav")
    (horn_dir / "_default.wav").write_bytes(b"fake wav")
    config_path.write_text(f'[audio]\nenabled = true\nhorn_dir = "{horn_dir}"\n')
    calls = []
    monkeypatch.setattr(
        admin_server.GoalHornPlayer, "_popen", staticmethod(lambda cmd: calls.append(cmd))
    )
    monkeypatch.setattr(admin_server.GoalHornPlayer, "_amixer", staticmethod(lambda cmd: True))

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "play_horn", "team": "fb_td"}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {
        "type": "horn_played",
        "team": "fb_td",
        "played": True,
        "reason": "",
    }
    assert len(calls) == 1 and calls[0][-1].endswith("_football_td.wav")


def test_play_horn_default_plays_the_default_stem_not_a_literal_default_file(
    app_dir, config_path, tmp_path, monkeypatch
):
    """Locks in path_for()'s own fallback behaviour (documented on
    _play_named_horn): "default" never matches a stored stem directly
    (uploads are always saved as _default.*, never DEFAULT.*), but still
    resolves to the right file via path_for()'s second-tier DEFAULT_STEM
    lookup -- this would silently start playing nothing if that fallback
    ever changed, so it's covered rather than left an accident."""
    horn_dir = tmp_path / "horns"
    horn_dir.mkdir()
    (horn_dir / "_default.wav").write_bytes(b"fake wav")
    config_path.write_text(f'[audio]\nenabled = true\nhorn_dir = "{horn_dir}"\n')
    calls = []
    monkeypatch.setattr(
        admin_server.GoalHornPlayer, "_popen", staticmethod(lambda cmd: calls.append(cmd))
    )
    monkeypatch.setattr(admin_server.GoalHornPlayer, "_amixer", staticmethod(lambda cmd: True))

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "play_horn", "team": "default"}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {
        "type": "horn_played",
        "team": "default",
        "played": True,
        "reason": "",
    }
    assert len(calls) == 1 and calls[0][-1].endswith("_default.wav")


def test_horn_test_names_the_missing_player(app_dir, config_path, tmp_path, monkeypatch):
    """A board flashed before mpg123 joined the image has no such command;
    the Test button should say so and how to fix it, not a generic message."""
    horn_dir = tmp_path / "horns"
    horn_dir.mkdir()
    (horn_dir / "_default.mp3").write_bytes(b"fake mp3")
    config_path.write_text(f'[audio]\nenabled = true\nhorn_dir = "{horn_dir}"\n')

    def missing(cmd):
        raise FileNotFoundError(2, "No such file or directory", cmd[0])

    monkeypatch.setattr(admin_server.GoalHornPlayer, "_popen", staticmethod(missing))
    monkeypatch.setattr(admin_server.GoalHornPlayer, "_amixer", staticmethod(lambda cmd: True))

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "test_horn"}))
        return await client.recv()

    reply = json.loads(asyncio.run(_serve_and_run(scenario)))
    assert reply["played"] is False
    assert "mpg123 isn't installed" in reply["reason"]
    assert "apt-get install mpg123" in reply["reason"]


def test_play_horn_reports_not_played_when_audio_disabled(app_dir, config_path):
    config_path.write_text("[audio]\nenabled = false\n")

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "play_horn", "team": "default"}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "horn_played"
    assert message["team"] == "default"
    assert message["played"] is False
    assert "disabled" in message["reason"]


def test_play_horn_reports_no_file_found_distinct_from_disabled(
    app_dir, config_path, tmp_path, monkeypatch
):
    """#213's own follow-up: a single generic "check Audio is enabled"
    message couldn't tell a disabled board apart from a missing file --
    this is the "enabled=true but genuinely nothing to play" case, which
    must say something different from the disabled case above. horn_dir
    alone isn't enough to isolate this: default_directories() always also
    searches upload_directory() and the repo's own committed
    assets/horns/ (where the real shipped _default.wav lives, and where a
    developer's own git-ignored drop-in horn can sit too) as further
    fallbacks, so default_directories() itself has to be replaced to
    guarantee nothing anywhere resolves."""
    from scoreboard import audio as audio_module

    empty_dir = tmp_path / "truly-empty"
    monkeypatch.setattr(audio_module, "default_directories", lambda override="": [empty_dir])
    config_path.write_text("[audio]\nenabled = true\n")

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "play_horn", "team": "default"}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["played"] is False
    assert "No sound file found" in message["reason"]
    assert "disabled" not in message["reason"]


def test_play_horn_reports_launch_failure_distinct_from_disabled_and_missing(
    app_dir, config_path, tmp_path, monkeypatch
):
    """The third collapsed-to-False case: enabled, a file genuinely
    exists, but the player subprocess itself couldn't launch (this
    project's own dev sandbox hit exactly this -- no aplay/mpg123 on
    PATH -- while verifying #213 live)."""
    horn_dir = tmp_path / "horns"
    horn_dir.mkdir()
    (horn_dir / "_default.wav").write_bytes(b"fake wav")
    config_path.write_text(f'[audio]\nenabled = true\nhorn_dir = "{horn_dir}"\n')
    monkeypatch.setattr(admin_server.GoalHornPlayer, "_amixer", staticmethod(lambda cmd: True))

    def _raise(cmd):
        raise OSError("aplay not found")

    monkeypatch.setattr(admin_server.GoalHornPlayer, "_popen", staticmethod(_raise))

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "play_horn", "team": "default"}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["played"] is False
    assert "player command" in message["reason"]
    assert "disabled" not in message["reason"] and "No sound file" not in message["reason"]


@pytest.mark.parametrize("team", ["../evil", "XXX", "nsh", "NSH", "wah_wah2", "fb_td:BUF", None, 5])
def test_play_horn_rejects_unknown_team(app_dir, config_path, team):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "play_horn", "team": team}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error" and message["section"] == "horn_action"


def test_delete_horn_removes_the_file_and_broadcasts_the_updated_list(
    app_dir, config_path, upload_dir
):
    _upload("default", _wav_b64())

    async def scenario(client):
        await _skip_initial(client, n=9)  # up to but not including horn_list
        before = json.loads(await client.recv())  # horn_list
        await client.recv()  # snapshot
        await client.recv()  # holiday
        await client.recv()  # football_rotation
        await client.recv()  # teams
        await client.recv()  # dates
        await client.recv()  # college_teams
        await client.recv()  # stocks
        await client.recv()  # integrations, the 18th and last
        await client.send(json.dumps({"type": "delete_horn", "team": "default"}))
        ack = json.loads(await client.recv())
        after = json.loads(await client.recv())
        return before, ack, after

    before, ack, after = asyncio.run(_serve_and_run(scenario))
    assert before == {
        "type": "horn_list",
        "horns": [{"team": "default", "filename": "_default.wav"}],
    }
    assert ack == {"type": "horn_deleted", "team": "default"}
    assert after == {"type": "horn_list", "horns": []}
    assert not (upload_dir / "_default.wav").exists()


def test_delete_horn_reverts_playback_to_the_shipped_default(app_dir, config_path, upload_dir):
    """Same verification style as test_upload_horn_default_overrides_the_shipped_one
    -- proves Delete isn't just "remove a file", it actually changes what a
    real goal would play next, by reading path_for() through GoalHornPlayer."""
    _upload("default", _wav_b64())
    from scoreboard.audio import GoalHornPlayer

    assert GoalHornPlayer.default().path_for() == upload_dir / "_default.wav"

    async def scenario(client):
        await _skip_initial(client, n=9)  # up to but not including horn_list
        await client.recv()  # the list with the override still present
        await client.recv()  # snapshot
        await client.recv()  # holiday
        await client.recv()  # football_rotation
        await client.recv()  # teams
        await client.recv()  # dates
        await client.recv()  # college_teams
        await client.recv()  # stocks
        await client.recv()  # integrations, the 18th and last
        await client.send(json.dumps({"type": "delete_horn", "team": "default"}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert json.loads(received) == {"type": "horn_deleted", "team": "default"}
    assert GoalHornPlayer.default().path_for() != upload_dir / "_default.wav"


@pytest.mark.parametrize("team", ["../evil", "XXX", "nsh", "NSH", "wah_wah2", "fb_td:BUF", None, 5])
def test_delete_horn_rejects_unknown_team(app_dir, config_path, upload_dir, team):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "delete_horn", "team": team}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    message = json.loads(received)
    assert message["type"] == "error" and message["section"] == "horn_action"


@pytest.mark.parametrize(
    ("team", "data", "filename"),
    [
        ("default", _wav_b64(), "hockey-horn.wav"),
        ("ding", _wav_b64(), "secondary-sound.wav"),
        ("wah_wah", _wav_b64(), "opponent-scores-sound.wav"),
        ("fb_fg", _wav_b64(), "football-field-goal.wav"),
        ("cfb_td", _wav_b64(), "college-touchdown.wav"),
    ],
)
def test_download_horn_round_trips_the_upload_byte_for_byte(
    app_dir, config_path, upload_dir, team, data, filename
):
    _upload(team, data)

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "download_horn", "team": team}))
        return await client.recv()

    message = json.loads(asyncio.run(_serve_and_run(scenario)))
    assert message["type"] == "horn_download"
    assert message["team"] == team and message["filename"] == filename
    assert base64.b64decode(message["data"]) == base64.b64decode(data)


def test_download_horn_without_an_upload_is_an_error(app_dir, config_path, upload_dir):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "download_horn", "team": "default"}))
        return await client.recv()

    message = json.loads(asyncio.run(_serve_and_run(scenario)))
    assert message["type"] == "error" and message["section"] == "horn_action"


@pytest.mark.parametrize("team", ["../evil", "XXX", "nsh", "NSH", "wah_wah2", "fb_td:BUF", None, 5])
def test_download_horn_rejects_unknown_team(app_dir, config_path, upload_dir, team):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "download_horn", "team": team}))
        return await client.recv()

    message = json.loads(asyncio.run(_serve_and_run(scenario)))
    assert message["type"] == "error" and message["section"] == "horn_action"


def test_demo_mode_message_calls_setter_and_broadcasts_snapshot(app_dir, config_path, monkeypatch):
    seen = []
    state = {"demo mode": "off"}

    def setter(enabled):
        seen.append(enabled)
        state["demo mode"] = "on" if enabled else "off"

    monkeypatch.setattr(admin_server, "DEMO_SETTER", setter)
    monkeypatch.setattr(admin_server, "SNAPSHOT_PROVIDER", lambda: dict(state))

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "demo_mode", "enabled": True}))
        return await client.recv()

    received = asyncio.run(_serve_and_run(scenario))
    assert seen == [True]
    assert json.loads(received) == {"type": "snapshot", "data": {"demo mode": "on"}}


def test_demo_mode_message_rejects_non_boolean_and_missing_app(app_dir, config_path, monkeypatch):
    monkeypatch.setattr(admin_server, "DEMO_SETTER", None)

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "demo_mode", "enabled": "yes"}))
        first = await client.recv()
        await client.send(json.dumps({"type": "demo_mode", "enabled": True}))
        return first, await client.recv()

    first, second = asyncio.run(_serve_and_run(scenario))
    assert json.loads(first)["type"] == "error"
    assert json.loads(second)["type"] == "error"


# -- #238: the Holidays tab ---------------------------------------------------


_DEFAULT_HOLIDAY_DATA = {
    "enabled": False,
    "themes": [
        "halloween",
        "thanksgiving",
        "christmas",
        "new_year",
        "groundhog",
        "valentines",
        "st_patricks",
        "easter",
        "july_4th",
    ],
    "flyby_frequency": "occasional",
}


async def _save_holiday(client, data):
    await _skip_initial(client)
    await client.send(json.dumps({"type": "save", "section": "holiday", "data": data}))
    return json.loads(await client.recv())


def test_sends_the_holiday_config_and_every_available_holiday_last(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client, n=11)
        return await client.recv()

    received = json.loads(asyncio.run(_serve_and_run(scenario)))
    assert received["section"] == "holiday"
    assert received["data"] == _DEFAULT_HOLIDAY_DATA
    available = received["available"]
    assert [h["name"] for h in available] == [
        "halloween",
        "thanksgiving_ca",
        "thanksgiving",
        "christmas",
        "new_year",
        "groundhog",
        "valentines",
        "st_patricks",
        "easter",
        "canada_day",
        "july_4th",
    ]
    assert available[0] == {"name": "halloween", "label": "Halloween", "window": "Oct 1-31"}
    assert received["frequencies"] == [
        {"name": "rare", "label": "Rare", "description": "about once an hour"},
        {"name": "occasional", "label": "Occasional", "description": "about every 20 minutes"},
        {"name": "frequent", "label": "Frequent", "description": "about every 10 minutes"},
    ]


def test_holiday_save_writes_the_file_and_confirms_with_fresh_config(app_dir, config_path):
    data = {**_DEFAULT_HOLIDAY_DATA, "enabled": True, "flyby_frequency": "rare"}

    async def scenario(client):
        saved = await _save_holiday(client, data)
        return saved, json.loads(await client.recv())

    saved, fresh = asyncio.run(_serve_and_run(scenario))
    assert saved == {"type": "saved", "section": "holiday"}
    assert fresh["data"]["enabled"] is True
    assert fresh["data"]["flyby_frequency"] == "rare"
    text = config_path.read_text()
    assert 'flyby_frequency = "rare"' in text
    assert "enabled = true" in text
    assert "groundhog" in text and 'themes = ["halloween"' in text


def test_holiday_save_can_untick_every_holiday(app_dir, config_path):
    async def scenario(client):
        saved = await _save_holiday(client, {**_DEFAULT_HOLIDAY_DATA, "themes": []})
        return saved, json.loads(await client.recv())

    saved, fresh = asyncio.run(_serve_and_run(scenario))
    assert saved["type"] == "saved"
    assert fresh["data"]["themes"] == []


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"themes": ["halloween", "arbor_day"]}, "arbor_day"),
        ({"themes": "halloween"}, "themes"),
        ({"flyby_frequency": "constantly"}, "flyby_frequency"),
        ({"flyby_frequency": 3}, "flyby_frequency"),
        ({"flyby_min_minutes": 5}, "flyby_min_minutes"),
        ({"enabled": "yes"}, "enabled"),
        ({"bogus": 1}, "bogus"),
    ],
)
def test_holiday_save_rejects_bad_values_without_writing_the_file(
    app_dir, config_path, change, field
):
    received = asyncio.run(
        _serve_and_run(lambda client: _save_holiday(client, {**_DEFAULT_HOLIDAY_DATA, **change}))
    )
    assert received["type"] == "error"
    assert received["section"] == "holiday"
    assert field in received["message"]
    assert config_path.read_text() == ""


# -- log noise (#254) ---------------------------------------------------------


def test_connect_reads_the_config_once(app_dir, config_path, monkeypatch):
    """Seven identical "Loaded configuration" lines per page visit, before."""
    real_load = admin_server.Settings.load
    calls = []

    def counting_load(path):
        calls.append(path)
        return real_load(path)

    monkeypatch.setattr(admin_server.Settings, "load", staticmethod(counting_load))

    async def scenario(client):
        await _skip_initial(client)

    asyncio.run(_serve_and_run(scenario))
    assert len(calls) == 1


def test_a_dropped_connection_logs_one_line_not_a_traceback(app_dir, config_path, caplog):
    """A phone locking mid-visit drops the socket with no close frame."""

    async def scenario():
        async with serve(admin_server._handle, "localhost", 0) as server:
            port = server.sockets[0].getsockname()[1]
            client = await connect(f"ws://localhost:{port}/")
            await _skip_initial(client)
            client.transport.abort()  # no close frame, like a real drop
            for _ in range(50):
                if "disconnected" in caplog.text:
                    break
                await asyncio.sleep(0.02)

    with caplog.at_level("INFO"):
        asyncio.run(scenario())
    assert "Admin page" in caplog.text and "disconnected" in caplog.text
    assert not [r for r in caplog.records if r.levelname == "ERROR"]
    assert "Traceback" not in caplog.text


def test_served_pages_are_not_logged_as_rejected_connections(admin_dir, config_path, caplog):
    with caplog.at_level("INFO"):
        status, _, _ = asyncio.run(_serve_and_get_quiet("/"))
    assert status == 200
    # The board's websockets 15 says "connection rejected (200 OK)"; newer
    # ones "HTTP response sent (200 OK)". Neither belongs in the Logs tab.
    assert not [r for r in caplog.records if r.name == admin_server._WS_LOG.name], caplog.text


async def _serve_and_get_quiet(path):
    """_serve_and_get, but with the logger the real servers pass to serve()."""
    async with serve(
        admin_server._handle,
        "localhost",
        0,
        process_request=admin_server._process_request,
        logger=admin_server._WS_LOG,
    ) as server:
        port = server.sockets[0].getsockname()[1]

        def _get():
            conn = http.client.HTTPConnection("localhost", port, timeout=5)
            try:
                conn.request("GET", path)
                resp = conn.getresponse()
                return resp.status, dict(resp.getheaders()), resp.read()
            finally:
                conn.close()

        return await asyncio.to_thread(_get)


def test_save_status_hostname_is_normalised_and_applied(app_dir, config_path, monkeypatch):
    applied = []
    monkeypatch.setattr(admin_server, "apply_hostname", applied.append)
    monkeypatch.setattr(admin_server, "current_hostname", lambda: "scoreboard-a1b2")
    config_path.write_text("[status]\nport = 9000\n")

    async def scenario(client):
        await _skip_initial(client)
        await client.send(
            json.dumps(
                {
                    "type": "save",
                    "section": "status",
                    "data": {"hostname": "Kitchen.local", "board_name": "scoreboard-a1b2"},
                }
            )
        )
        return json.loads(await client.recv())

    assert asyncio.run(_serve_and_run(scenario))["type"] == "saved"
    assert applied == ["kitchen"]
    assert 'hostname = "kitchen"' in config_path.read_text()


def test_save_status_rejects_a_bad_hostname(app_dir, config_path, monkeypatch):
    monkeypatch.setattr(admin_server, "apply_hostname", lambda name: pytest.fail(name))

    async def scenario(client):
        await _skip_initial(client)
        await client.send(
            json.dumps({"type": "save", "section": "status", "data": {"hostname": "my board"}})
        )
        return json.loads(await client.recv())

    reply = asyncio.run(_serve_and_run(scenario))
    assert reply["type"] == "error"
    assert "hostname" in reply["message"]


def test_upload_horn_ding_overrides_the_shipped_ding(app_dir, config_path, upload_dir):
    reply = _upload("ding", _wav_b64())
    assert reply["name"] == "_ding.wav"
    from scoreboard.audio import GoalHornPlayer

    assert GoalHornPlayer.default().ding_path() == upload_dir / "_ding.wav"
    assert {"team": "ding", "filename": "_ding.wav"} in admin_server._list_uploaded_horns()
    assert GoalHornPlayer.default().path_for() != upload_dir / "_ding.wav"


def test_play_horn_ding_plays_even_with_the_setting_off(
    app_dir, config_path, tmp_path, monkeypatch
):
    horn_dir = tmp_path / "horns"
    horn_dir.mkdir()
    (horn_dir / "_ding.wav").write_bytes(b"fake wav")
    config_path.write_text(f'[audio]\nenabled = true\nding = false\nhorn_dir = "{horn_dir}"\n')
    calls = []
    monkeypatch.setattr(
        admin_server.GoalHornPlayer, "_popen", staticmethod(lambda cmd: calls.append(cmd))
    )
    monkeypatch.setattr(admin_server.GoalHornPlayer, "_amixer", staticmethod(lambda cmd: True))

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "play_horn", "team": "ding"}))
        return json.loads(await client.recv())

    reply = asyncio.run(_serve_and_run(scenario))
    assert reply["played"] is True
    assert len(calls) == 1 and calls[0][-1].endswith("_ding.wav")


def test_play_horn_previews_an_alert_profiles_uploaded_sound(
    app_dir, config_path, tmp_path, monkeypatch
):
    horn_dir = tmp_path / "horns"
    horn_dir.mkdir()
    (horn_dir / "_ding.wav").write_bytes(b"fake wav")
    (horn_dir / "alert_success.wav").write_bytes(b"fake wav")
    config_path.write_text(f'[audio]\nenabled = true\nhorn_dir = "{horn_dir}"\n')
    calls = []
    monkeypatch.setattr(
        admin_server.GoalHornPlayer, "_popen", staticmethod(lambda cmd: calls.append(cmd))
    )
    monkeypatch.setattr(admin_server.GoalHornPlayer, "_amixer", staticmethod(lambda cmd: True))

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "play_horn", "team": "alert_success"}))
        return json.loads(await client.recv())

    reply = asyncio.run(_serve_and_run(scenario))
    assert reply["played"] is True
    assert len(calls) == 1 and calls[0][-1].endswith("alert_success.wav")


@pytest.mark.parametrize("status", ["match", "differs", "unknown"])
def test_update_payload_exposes_the_image_comparison(state_file, status):
    differs = status == "differs"
    changes = dict(
        status=status,
        files=["scripts/x"] if differs else [],
        packages=["mpg123"] if differs else [],
        command="sudo apt-get install -y mpg123" if differs else "",
    )
    state_file.write_text(json.dumps(dict(available=True, image_changes=changes)))
    assert admin_server._update_payload()["data"]["image_changes"] == changes


def test_save_update_branch_writes_the_file_and_reports_it(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(
            json.dumps({"type": "save", "section": "update", "data": {"branch": "Football"}})
        )
        return await client.recv(), await client.recv()

    saved, config = asyncio.run(_serve_and_run(scenario))
    assert json.loads(saved) == {"type": "saved", "section": "update"}
    assert json.loads(config)["data"]["branch"] == "football"
    assert 'branch = "football"' in config_path.read_text()


def test_save_update_auto_apply_writes_the_file_and_reports_it(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(
            json.dumps({"type": "save", "section": "update", "data": {"auto_apply": True}})
        )
        return await client.recv(), await client.recv()

    _saved, config = asyncio.run(_serve_and_run(scenario))
    assert json.loads(config)["data"]["auto_apply"] is True
    assert "auto_apply = true" in config_path.read_text()


def test_save_update_branch_rejects_a_path_like_name(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(
            json.dumps({"type": "save", "section": "update", "data": {"branch": "../etc"}})
        )
        return await client.recv()

    message = json.loads(asyncio.run(_serve_and_run(scenario)))
    assert message["type"] == "error"
    assert "branch" in message["message"]
    assert config_path.read_text() == ""


# -- [football]: Football favourite and followed teams (#348) ----------------------------


async def _next(client, timeout=5):
    """The next message, or a failure after ``timeout`` seconds instead of waiting forever."""
    return json.loads(await asyncio.wait_for(client.recv(), timeout))


# -- [football]: football's own settings (#422); its screens are in the one [[rotation]] list --


async def _save_football_rotation(client, data):
    message = {"type": "save", "section": "football_rotation", "data": data}
    await client.send(json.dumps(message))
    return await _next(client)


def test_sends_football_s_own_settings_without_a_rotation_of_its_own(app_dir, config_path):
    config_path.write_text("[football]\nfinal_hold_minutes = 30\n")

    async def scenario(client):
        await _skip_initial(client, n=12)
        return await _next(client)

    message = asyncio.run(_serve_and_run(scenario))
    assert message["section"] == "football_rotation"
    assert message["data"] == {
        "final_hold_minutes": 30.0,
        "countdown_minutes": 60.0,
        "page_seconds": 0.0,
        "timings": {
            "play": 3.0,
            "playtext": 5.0,
            "score": 6.0,
            "score_detail": 8.0,
            "quick": 4.0,
            "fg_miss": 3.0,
            "turnover": 4.0,
            "reversal": 5.0,
            "cointoss": 6.0,
            "stats": 12.0,
            "redzone": 6.0,
        },
        "show_countdown": True,
        "show_bye": True,
        "show_final": True,
        "show_redzone": True,
        "college_poll": "cfp",
        "college_scores": "all",
        "upset_alert": True,
        "upset_seconds": 8.0,
        "upset_min_gap": 1,
        "cfp_field": 12,
        "champion_screen": True,
    }
    assert "defaults" not in message and "screens" not in message
    assert message["college"] == {
        "polls": ["ap", "usa", "cfp"],
        "scores": ["all", "ranked"],
        "upset_seconds": [4.0, 15.0],
        "upset_min_gap": [1, 25],
        "cfp_field": [4, 16],
    }


def test_saving_football_s_settings_writes_the_football_section(app_dir, config_path):
    config_path.write_text("[football]\nfinal_hold_minutes = 30\n")

    async def scenario(client):
        await _skip_initial(client)
        saved = await _save_football_rotation(client, {"final_hold_minutes": 45})
        return saved, await _next(client)

    saved, echo = asyncio.run(_serve_and_run(scenario))
    assert saved == {"type": "saved", "section": "football_rotation"}
    assert echo["data"]["final_hold_minutes"] == 45.0 and "rotation" not in echo["data"]
    assert "football.rotation" not in config_path.read_text()
    assert Settings.load(config_path).football.final_hold_minutes == 45.0


def test_football_screens_save_through_the_one_rotation_list_mixed_with_hockeys(
    app_dir, config_path
):
    rows = [
        {"screen": "standings", "seconds": 8},
        {"screen": "fb_week", "seconds": 12},
        {"screen": "countdown_preview", "seconds": 8},
        {"screen": "fb_schedule", "seconds": 6},
        {"screen": "clock", "seconds": 4},
    ]

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "save", "section": "rotation", "data": rows}))
        saved = await _next(client)
        return saved, await _next(client)

    saved, echo = asyncio.run(_serve_and_run(scenario))
    assert saved == {"type": "saved", "section": "rotation"}
    assert [(r["screen"], r["seconds"]) for r in echo["data"]] == [
        (r["screen"], float(r["seconds"])) for r in rows
    ]
    text = config_path.read_text()
    assert text.count("[[rotation]]") == 5 and "football.rotation" not in text
    assert [e.screen for e in Settings.load(config_path).rotation] == [r["screen"] for r in rows]


def test_the_rotation_still_rejects_a_screen_that_belongs_to_neither_sport(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        data = [{"screen": "fb_bye", "seconds": 5}]  # added by the board itself, never listed
        await client.send(json.dumps({"type": "save", "section": "rotation", "data": data}))
        return await _next(client)

    message = asyncio.run(_serve_and_run(scenario))
    assert message["type"] == "error" and "fb_bye" not in config_path.read_text()


@pytest.mark.parametrize(
    "data",
    [
        {"final_hold_minutes": 0},
        {"countdown_minutes": 99999},
        {"final_hold_minutes": "soon"},
        {"timings": {"play": 0.5}},
        {"timings": {"score": 99}},
        {"timings": {"bogus": 3}},
        {"timings": {"play": "fast"}},
        {"timings": [3]},
        {"page_seconds": -1},
        {"page_seconds": 61},
        {"page_seconds": "slow"},
        {"show_bye": "yes"},
        {"show_final": 1},
        "nope",
    ],
)
def test_a_bad_football_rotation_save_is_rejected_and_writes_nothing(app_dir, config_path, data):
    config_path.write_text("[football]\n")

    async def scenario(client):
        await _skip_initial(client)
        return await _save_football_rotation(client, data)

    message = asyncio.run(_serve_and_run(scenario))
    assert message["type"] == "error" and message["section"] == "football_rotation"
    assert "rotation" not in config_path.read_text()
    assert Settings.load(config_path).football.final_hold_minutes == 60.0


def test_the_football_screen_toggles_save_and_reload(app_dir, config_path):
    config_path.write_text("[football]\n")

    async def scenario(client):
        await _skip_initial(client)
        saved = await _save_football_rotation(client, {"show_bye": False, "show_countdown": False})
        return saved, await _next(client)

    saved, echo = asyncio.run(_serve_and_run(scenario))
    assert saved["type"] == "saved"
    assert echo["data"]["show_bye"] is False and echo["data"]["show_final"] is True
    football = Settings.load(config_path).football
    assert (football.show_bye, football.show_countdown, football.show_final) == (False, False, True)


def test_the_football_screen_lengths_save_to_the_football_section(app_dir, config_path):
    config_path.write_text("[football]\n")

    async def scenario(client):
        await _skip_initial(client)
        saved = await _save_football_rotation(client, {"timings": {"score": 10, "play": 2.5}})
        return saved, await _next(client)

    saved, echo = asyncio.run(_serve_and_run(scenario))
    assert saved["type"] == "saved"
    assert echo["data"]["timings"]["score"] == 10.0 and echo["data"]["timings"]["play"] == 2.5
    assert echo["timing_ranges"]["score"] == [6.0, 4.0, 15.0]
    football = Settings.load(config_path).football
    assert (football.score_seconds, football.play_seconds) == (10.0, 2.5)


# -- the ranked team list (epic #470, #473) ---------------------------------------------------


async def _save_teams(client, data):
    await client.send(json.dumps({"type": "save", "section": "teams", "data": data}))
    return await _next(client)


def test_sends_the_ranked_teams_with_what_the_page_may_offer(app_dir, config_path):
    config_path.write_text(
        '[[teams]]\nsport = "hockey"\nteam = "NSH"\n\n[[teams]]\nsport = "football"\nteam = "TEN"\n'
    )

    async def scenario(client):
        await _skip_initial(client, n=13)
        return await _next(client)

    message = asyncio.run(_serve_and_run(scenario))
    assert message["section"] == "teams"
    assert message["data"] == {
        "teams": [{"sport": "hockey", "team": "NSH"}, {"sport": "football", "team": "TEN"}]
    }
    assert "NSH" in message["available"]["hockey"] and len(message["available"]["hockey"]) == 32
    football = {t["abbrev"]: t["name"] for t in message["available"]["football"]}
    assert football["TEN"] == "Tennessee Titans" and len(football) == 35
    assert football["SNF"] == "Sunday Night Football" and football["MNF"] == "Monday Night Football"
    assert football["TNF"] == "Thursday Night Football"
    # The page reads `available.college_slots`; at the top level it was undefined and the
    # whole React page crashed on load (every e2e test failed).
    assert [t["abbrev"] for t in message["available"]["college_slots"]] == ["CFP", "NY6", "BOWLS"]
    assert "college_slots" not in message
    assert message["max"] == 12


def test_an_empty_list_is_sent_as_empty(app_dir, config_path):
    config_path.write_text("")

    async def scenario(client):
        await _skip_initial(client, n=13)
        return await _next(client)

    assert asyncio.run(_serve_and_run(scenario))["data"] == {"teams": []}


def test_saving_the_teams_writes_the_list_in_order_and_echoes_it(app_dir, config_path):
    config_path.write_text("# kept\n[scoreboard]\nrotate_seconds = 9\n")
    rows = [
        {"sport": "football", "team": "tEN"},
        {"sport": "Hockey", "team": " nsh "},
        {"sport": "football", "team": "NYG"},
    ]

    async def scenario(client):
        await _skip_initial(client)
        saved = await _save_teams(client, {"teams": rows})
        return saved, await _next(client)

    saved, echo = asyncio.run(_serve_and_run(scenario))
    assert saved == {"type": "saved", "section": "teams"}
    assert echo["section"] == "teams"
    expected = [
        {"sport": "football", "team": "TEN"},
        {"sport": "hockey", "team": "NSH"},
        {"sport": "football", "team": "NYG"},
    ]
    assert echo["data"]["teams"] == expected
    text = config_path.read_text()
    assert text.count("[[teams]]") == 3 and "# kept" in text
    assert [(e.sport, e.team) for e in Settings.load(config_path).teams] == [
        (r["sport"], r["team"]) for r in expected
    ]


def test_saving_an_empty_list_clears_it(app_dir, config_path):
    config_path.write_text('[[teams]]\nsport = "hockey"\nteam = "NSH"\n')

    async def scenario(client):
        await _skip_initial(client)
        return await _save_teams(client, {"teams": []})

    assert asyncio.run(_serve_and_run(scenario))["type"] == "saved"
    assert Settings.load(config_path).teams == []
    assert "[[teams]]" not in config_path.read_text()


THIRTEEN = [
    "ARI",
    "ATL",
    "BAL",
    "BUF",
    "CAR",
    "CHI",
    "CIN",
    "CLE",
    "DAL",
    "DEN",
    "DET",
    "GB",
    "HOU",
]


@pytest.mark.parametrize(
    ("data", "why"),
    [
        ({"teams": [{"sport": "basketball", "team": "NSH"}]}, "sport must be one of"),
        ({"teams": [{"sport": "hockey", "team": "TEN"}]}, "TEN is not a hockey team"),
        ({"teams": [{"sport": "football", "team": "NSH"}]}, "NSH is not a football team"),
        ({"teams": [{"sport": "hockey", "team": ""}]}, "(blank) is not a hockey team"),
        (
            {"teams": [{"sport": "hockey", "team": "NSH"}, {"sport": "hockey", "team": "nsh"}]},
            "already in the list",
        ),
        ({"teams": ["NSH"]}, "must be an object"),
        ({"teams": "NSH"}, "must be an object with a list"),
        ({"nope": []}, "must be an object with a list"),
        ([{"sport": "hockey", "team": "NSH"}], "must be an object with a list"),
        ({"teams": [{"sport": "football", "team": t} for t in THIRTEEN]}, "at most 12 teams"),
    ],
)  # fmt: skip
def test_a_bad_teams_save_is_rejected_whole_and_writes_nothing(app_dir, config_path, data, why):
    config_path.write_text('[[teams]]\nsport = "hockey"\nteam = "NSH"\n')

    async def scenario(client):
        await _skip_initial(client)
        return await _save_teams(client, data)

    message = asyncio.run(_serve_and_run(scenario))
    assert message["type"] == "error" and message["section"] == "teams"
    assert why in message["message"]
    assert [(e.sport, e.team) for e in Settings.load(config_path).teams] == [("hockey", "NSH")]


def test_the_same_abbreviation_in_both_sports_is_two_valid_teams(app_dir, config_path):
    config_path.write_text("")

    async def scenario(client):
        await _skip_initial(client)
        return await _save_teams(
            client,
            {"teams": [{"sport": "hockey", "team": "BUF"}, {"sport": "football", "team": "BUF"}]},
        )

    assert asyncio.run(_serve_and_run(scenario))["type"] == "saved"
    assert [(e.sport, e.team) for e in Settings.load(config_path).teams] == [
        ("hockey", "BUF"),
        ("football", "BUF"),
    ]


def test_upload_football_sounds_are_stored_apart_from_the_hockey_horn(
    app_dir, config_path, upload_dir
):
    assert _upload("fb_td", _wav_b64())["name"] == "_football_td.wav"
    assert _upload("fb_fg", _wav_b64())["name"] == "_football_fg.wav"
    listed = admin_server._list_uploaded_horns()
    assert {"team": "fb_td", "filename": "_football_td.wav"} in listed
    assert {"team": "fb_fg", "filename": "_football_fg.wav"} in listed
    from scoreboard.audio import GoalHornPlayer

    player = GoalHornPlayer.default()
    assert player.football_path("td") == upload_dir / "_football_td.wav"
    assert player.football_path("fg") == upload_dir / "_football_fg.wav"
    assert player.path_for() != upload_dir / "_football_td.wav"


def test_the_college_my_team_slots_upload_list_and_are_found_by_the_player(
    app_dir, config_path, upload_dir
):
    """#612: two slots, no school in the key; the shipped football default sits behind them."""
    assert _upload("cfb_td", _wav_b64())["name"] == "_college_td.wav"
    assert _upload("cfb_fg", _wav_b64())["name"] == "_college_fg.wav"
    listed = admin_server._list_uploaded_horns()
    assert {"team": "cfb_td", "filename": "_college_td.wav"} in listed
    assert {"team": "cfb_fg", "filename": "_college_fg.wav"} in listed
    from scoreboard.audio import GoalHornPlayer

    player = GoalHornPlayer.default()
    assert player.football_path("td", college=True) == upload_dir / "_college_td.wav"
    assert player.football_path("td") != upload_dir / "_college_td.wav", "NFL never uses it"
    assert admin_server._delete_horn("cfb_td") is True
    assert not (upload_dir / "_college_td.wav").exists()


@pytest.mark.parametrize("team", ["cfb_xx", "cfb_", "cfb_td:SC", "cfb_../x"])
def test_the_college_slots_reject_any_other_key(app_dir, config_path, upload_dir, team):
    assert _upload(team, _wav_b64())["type"] == "error"


def test_play_horn_plays_the_college_slot(app_dir, config_path, tmp_path, monkeypatch):
    horn_dir = tmp_path / "horns"
    horn_dir.mkdir()
    (horn_dir / "_college_td.wav").write_bytes(b"fake wav")
    config_path.write_text(f'[audio]\nenabled = true\nhorn_dir = "{horn_dir}"\n')
    calls = []
    monkeypatch.setattr(
        admin_server.GoalHornPlayer, "_popen", staticmethod(lambda cmd: calls.append(cmd))
    )
    monkeypatch.setattr(admin_server.GoalHornPlayer, "_amixer", staticmethod(lambda cmd: True))

    async def scenario(client):
        await _skip_initial(client)
        await client.send(json.dumps({"type": "play_horn", "team": "cfb_td"}))
        return json.loads(await client.recv())

    reply = asyncio.run(_serve_and_run(scenario))
    assert reply["played"] is True and calls[0][-1].endswith("_college_td.wav")


@pytest.mark.parametrize("team", ["fb_td:ZZZ", "fb_xx", "fb_td:../x", "fb_"])
def test_upload_football_sound_rejects_unknown_keys(app_dir, config_path, upload_dir, team):
    reply = _upload(team, _wav_b64())
    assert reply["type"] == "error"


# -- important dates (#524) ---------------------------------------------------------------------


def _date_row(**changes):
    row = {
        "date": "2018-03-14",
        "text": "Mom",
        "icon": "cake",
        "repeat": True,
        "show_years": True,
        "days_before": 30,
    }
    return {**row, **changes}


async def _save_dates(client, data):
    await client.send(json.dumps({"type": "save", "section": "dates", "data": data}))
    return await _next(client)


def test_sends_the_important_dates_after_the_teams_with_the_bounds_the_page_enforces(
    app_dir, config_path
):
    config_path.write_text(
        '[[dates]]\ndate = 2018-03-14\ntext = "MOM"\nicon = "cake"\nshow_years = true\n'
    )

    async def scenario(client):
        await _skip_initial(client, n=14)
        return await _next(client)

    message = asyncio.run(_serve_and_run(scenario))
    assert message["section"] == "dates"
    assert message["data"] == {"dates": [_date_row(text="MOM")]}
    assert message["available"]["icons"] == ["cake", "balloon", "heart", "gift", "star"]
    assert message["available"]["text_max"] == 14
    assert message["available"]["days_before"] == [1, 365]
    assert message["max"] == 10


def test_saving_the_dates_writes_toml_dates_in_order_and_echoes_them(app_dir, config_path):
    config_path.write_text("# kept\n[scoreboard]\nrotate_seconds = 9\n")
    rows = [_date_row(), _date_row(date="2020-06-01", text="our day!", icon="heart", repeat=False)]

    async def scenario(client):
        await _skip_initial(client)
        saved = await _save_dates(client, {"dates": rows})
        return saved, await _next(client)

    saved, echo = asyncio.run(_serve_and_run(scenario))
    assert saved == {"type": "saved", "section": "dates"}
    # The text is capitalised on the way in.
    assert [r["text"] for r in echo["data"]["dates"]] == ["MOM", "OUR DAY!"]
    text = config_path.read_text()
    assert text.count("[[dates]]") == 2 and "# kept" in text
    assert "date = 2018-03-14" in text  # a real TOML date, not a string
    dates = Settings.load(config_path).dates
    assert [(d.text, d.icon, d.repeat) for d in dates] == [
        ("MOM", "cake", True),
        ("OUR DAY!", "heart", False),
    ]


def test_saving_no_dates_clears_the_list(app_dir, config_path):
    config_path.write_text('[[dates]]\ndate = 2018-03-14\ntext = "MOM"\n')

    async def scenario(client):
        await _skip_initial(client)
        return await _save_dates(client, {"dates": []})

    assert asyncio.run(_serve_and_run(scenario))["type"] == "saved"
    assert Settings.load(config_path).dates == []
    assert "[[dates]]" not in config_path.read_text()


@pytest.mark.parametrize(
    ("data", "why"),
    [
        ({"dates": [_date_row(date="")]}, "pick a date"),
        ({"dates": [_date_row(date="2018-02-30")]}, "pick a date"),
        ({"dates": [_date_row(date=20180314)]}, "pick a date"),
        ({"dates": [_date_row(text="  ")]}, "enter some text"),
        ({"dates": [_date_row(text="A" * 15)]}, "at most 14 characters"),
        ({"dates": [_date_row(text="MOM <3")]}, "can't use"),
        ({"dates": [_date_row(icon="rocket")]}, "icon must be one of"),
        ({"dates": [_date_row(repeat="yes")]}, "repeat must be true or false"),
        ({"dates": [_date_row(show_years=None)]}, "show_years must be true or false"),
        ({"dates": [_date_row(days_before=0)]}, "days before must be a whole number"),
        ({"dates": [_date_row(days_before=366)]}, "days before must be a whole number"),
        ({"dates": [_date_row(days_before=7.5)]}, "days before must be a whole number"),
        ({"dates": [_date_row(days_before=True)]}, "days before must be a whole number"),
        ({"dates": ["MOM"]}, "must be an object"),
        ({"dates": [_date_row()] * 11}, "at most 10 dates"),
        ({"dates": "MOM"}, "must be an object with a list"),
        ([_date_row()], "must be an object with a list"),
    ],
)  # fmt: skip
def test_a_bad_dates_save_is_rejected_whole_and_writes_nothing(app_dir, config_path, data, why):
    config_path.write_text('[[dates]]\ndate = 2018-03-14\ntext = "KEEP"\n')

    async def scenario(client):
        await _skip_initial(client)
        return await _save_dates(client, data)

    message = asyncio.run(_serve_and_run(scenario))
    assert message["type"] == "error" and message["section"] == "dates"
    assert why in message["message"]
    assert [d.text for d in Settings.load(config_path).dates] == ["KEEP"]


def test_the_dates_screen_is_a_valid_rotation_row(app_dir, config_path):
    async def scenario(client):
        await _skip_initial(client)
        await client.send(
            json.dumps(
                {
                    "type": "save",
                    "section": "rotation",
                    "data": [{"screen": "dates", "seconds": 8}],
                }
            )
        )
        return await _next(client)

    assert asyncio.run(_serve_and_run(scenario)) == {"type": "saved", "section": "rotation"}
    assert [e.screen for e in Settings.load(config_path).rotation] == ["dates"]


# -- the college settings (#565), part of the football_rotation section ---------------------------


def test_the_college_settings_save_to_the_football_section_and_come_back(app_dir, config_path):
    data = {
        "college_poll": "cfp",
        "college_scores": "ranked",
        "upset_alert": False,
        "upset_seconds": 12,
        "upset_min_gap": 5,
        "cfp_field": 8,
    }

    async def scenario(client):
        await _skip_initial(client)
        saved = await _save_football_rotation(client, data)
        return saved, await _next(client)

    saved, echo = asyncio.run(_serve_and_run(scenario))
    assert saved == {"type": "saved", "section": "football_rotation"}
    assert echo["data"]["college_poll"] == "cfp" and echo["data"]["upset_seconds"] == 12.0
    cfg = Settings.load(config_path).football
    assert (cfg.college_poll, cfg.college_scores, cfg.upset_alert) == ("cfp", "ranked", False)
    assert (cfg.upset_seconds, cfg.upset_min_gap, cfg.cfp_field) == (12.0, 5, 8)


@pytest.mark.parametrize(
    ("data", "key"),
    [
        ({"college_poll": "bcs"}, "college_poll"),
        ({"college_poll": 3}, "college_poll"),
        ({"college_scores": "top10"}, "college_scores"),
        ({"upset_alert": "yes"}, "upset_alert"),
        ({"upset_seconds": 3.9}, "upset_seconds"),
        ({"upset_seconds": 15.1}, "upset_seconds"),
        ({"upset_seconds": "8"}, "upset_seconds"),
        ({"upset_seconds": True}, "upset_seconds"),
        ({"upset_min_gap": 0}, "upset_min_gap"),
        ({"upset_min_gap": 26}, "upset_min_gap"),
        ({"upset_min_gap": 2.5}, "upset_min_gap"),
        ({"upset_min_gap": True}, "upset_min_gap"),
        ({"cfp_field": 3}, "cfp_field"),
        ({"cfp_field": 17}, "cfp_field"),
        ({"cfp_field": 12.5}, "cfp_field"),
        ({"cfp_field": "12"}, "cfp_field"),
        ({"cfp_field": True}, "cfp_field"),
    ],
)
def test_a_bad_college_setting_is_rejected_whole_and_writes_nothing(
    app_dir, config_path, data, key
):
    async def scenario(client):
        await _skip_initial(client)
        # one good field rides along: a rejected save must not write it either
        return await _save_football_rotation(client, {"college_scores": "ranked", **data})

    message = asyncio.run(_serve_and_run(scenario))
    assert message["type"] == "error" and key in message["message"]
    assert "college" not in config_path.read_text() and "upset" not in config_path.read_text()


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"upset_seconds": 4}, 4.0),
        ({"upset_seconds": 15}, 15.0),
        ({"upset_min_gap": 1}, 1),
        ({"upset_min_gap": 25}, 25),
        ({"cfp_field": 4}, 4),
        ({"cfp_field": 16}, 16),
    ],
)
def test_the_college_limits_are_inclusive(app_dir, config_path, data, expected):
    async def scenario(client):
        await _skip_initial(client)
        return await _save_football_rotation(client, data)

    assert asyncio.run(_serve_and_run(scenario))["type"] == "saved"
    cfg = Settings.load(config_path).football
    assert expected in (cfg.upset_seconds, cfg.upset_min_gap, cfg.cfp_field)


def test_a_save_without_the_college_keys_leaves_them_alone(app_dir, config_path):
    config_path.write_text('[football]\ncollege_poll = "usa"\nupset_min_gap = 7\n')

    async def scenario(client):
        await _skip_initial(client)
        return await _save_football_rotation(client, {"final_hold_minutes": 40})

    assert asyncio.run(_serve_and_run(scenario))["type"] == "saved"
    cfg = Settings.load(config_path).football
    assert (cfg.college_poll, cfg.upset_min_gap, cfg.final_hold_minutes) == ("usa", 7, 40.0)


# -- the stock ticker ---------------------------------------------------------------------------


async def _save_stocks(client, data):
    await client.send(json.dumps({"type": "save", "section": "stocks", "data": data}))
    return await _next(client)


def _stocks_data(**changes):
    return {"symbols": ["AAPL", "^GSPC"], "refresh_seconds": 120, "speed": 25, **changes}


def test_sends_the_stock_ticker_settings_last_with_the_bounds_the_page_enforces(
    app_dir, config_path
):
    config_path.write_text('[stocks]\nsymbols = ["aapl"]\nspeed = 30\n')

    async def scenario(client):
        await _skip_initial(client, n=16)
        return await _next(client)

    message = asyncio.run(_serve_and_run(scenario))
    assert message["section"] == "stocks"
    assert message["data"] == {"symbols": ["AAPL"], "refresh_seconds": 300.0, "speed": 30.0}
    assert message["available"] == {
        "max": 5,
        "symbol_max": 12,
        "refresh": [60.0, 3600.0],
        "speed": [8.0, 60.0],
    }


def test_saving_the_stock_ticker_writes_the_section_and_echoes_it(app_dir, config_path):
    config_path.write_text("# kept\n[scoreboard]\nrotate_seconds = 9\n")

    async def scenario(client):
        await _skip_initial(client)
        saved = await _save_stocks(client, _stocks_data(symbols=["aapl", " BRK-B "]))
        return saved, await _next(client)

    saved, echo = asyncio.run(_serve_and_run(scenario))
    assert saved == {"type": "saved", "section": "stocks"}
    assert echo["data"]["symbols"] == ["AAPL", "BRK-B"]  # capitalised on the way in
    text = config_path.read_text()
    assert "# kept" in text and "rotate_seconds = 9" in text
    cfg = Settings.load(config_path).stocks
    assert (cfg.symbols, cfg.refresh_seconds, cfg.speed) == (["AAPL", "BRK-B"], 120, 25)


@pytest.mark.parametrize(
    ("data", "field"),
    [
        (_stocks_data(symbols=["A", "B", "C", "D", "E", "F"]), "symbols"),
        (_stocks_data(symbols=["AAPL", ""]), "stock 2"),
        (_stocks_data(symbols=["AAPL", "bad sym"]), "stock 2"),
        (_stocks_data(symbols=["AAPL", "aapl"]), "stock 2"),
        (_stocks_data(refresh_seconds=5), "refresh_seconds"),
        (_stocks_data(speed=500), "speed"),
        (_stocks_data(speed="fast"), "speed"),
        ({"symbols": "AAPL"}, "symbols"),
    ],
)
def test_a_bad_stock_save_is_refused_whole(app_dir, config_path, data, field):
    config_path.write_text("[scoreboard]\nrotate_seconds = 9\n")

    async def scenario(client):
        await _skip_initial(client)
        return await _save_stocks(client, data)

    reply = asyncio.run(_serve_and_run(scenario))
    assert reply["type"] == "error" and reply["section"] == "stocks"
    assert field in json.loads(reply["message"])
    assert "stocks" not in config_path.read_text()
