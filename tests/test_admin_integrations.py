"""The admin page's Integrations tab (#660): the broker, alert profiles and event switches."""

import asyncio
import json
import tomllib

import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from scoreboard import admin_server, alerts, events


@pytest.fixture
def config_path(tmp_path, monkeypatch):
    path = tmp_path / "scoreboard.toml"
    path.write_text("")
    monkeypatch.setattr(admin_server, "CONFIG_PATH", str(path))
    return path


async def _serve_and_run(scenario):
    async with serve(admin_server._handle, "localhost", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with connect(f"ws://localhost:{port}/") as client:
            return await scenario(client)


async def _skip_initial(client, n=18):
    """Drain every section the connection opens with (the Integrations tab's is the 18th)."""
    for _ in range(n):
        await client.recv()


def _send(client, **message):
    return client.send(json.dumps(message))


async def _recv(client):
    return json.loads(await client.recv())


def _toml(config_path):
    return tomllib.loads(config_path.read_text())


def test_the_tab_is_sent_last_on_connect_without_the_password(config_path):
    config_path.write_text('[mqtt]\nhost = "ha.local"\nusername = "board"\npassword = "hunter2"\n')

    async def scenario(client):
        await _skip_initial(client, n=17)
        return await client.recv()

    raw = asyncio.run(_serve_and_run(scenario))
    message = json.loads(raw)
    assert message["section"] == "integrations"
    mqtt = message["data"]["mqtt"]
    assert mqtt["host"] == "ha.local"
    assert mqtt["username"] == "board"
    assert mqtt["password_set"] is True
    assert "hunter2" not in raw
    assert "password" not in mqtt
    assert message["data"]["events"]["disabled"] == []
    names = [p["name"] for p in message["data"]["alerts"]["profiles"]]
    assert names[:2] == ["default", "info"]
    assert message["available"]["events"][0] == "goal"


def test_saving_the_broker_writes_it_and_keeps_the_old_password(config_path):
    config_path.write_text('[mqtt]\nhost = "old"\npassword = "keep-me"\n')

    async def scenario(client):
        await _skip_initial(client)
        await _send(
            client,
            type="save",
            section="mqtt",
            data={"host": " ha.local ", "port": 8883, "tls": True, "username": "u"},
        )
        saved = await _recv(client)
        echo = await _recv(client)
        return saved, echo

    saved, echo = asyncio.run(_serve_and_run(scenario))
    assert saved == {"type": "saved", "section": "mqtt"}
    mqtt = _toml(config_path)["mqtt"]
    assert (mqtt["host"], mqtt["port"], mqtt["tls"], mqtt["username"]) == (
        "ha.local",
        8883,
        True,
        "u",
    )
    assert mqtt["password"] == "keep-me"
    assert echo["data"]["mqtt"]["password_set"] is True


def test_a_new_password_replaces_and_clear_removes_it(config_path):
    config_path.write_text('[mqtt]\nhost = "h"\npassword = "old"\n')

    async def scenario(client):
        await _skip_initial(client)
        await _send(client, type="save", section="mqtt", data={"password": "new"})
        await _recv(client)
        await _recv(client)
        first = _toml(config_path)["mqtt"]["password"]
        await _send(client, type="save", section="mqtt", data={"clear_password": True})
        await _recv(client)
        await _recv(client)
        return first

    first = asyncio.run(_serve_and_run(scenario))
    assert first == "new"
    assert _toml(config_path)["mqtt"]["password"] == ""


@pytest.mark.parametrize(
    "data",
    [
        {"port": 0},
        {"port": 70000},
        {"port": "1883"},
        {"port": True},
        {"host": "http://ha.local/"},
        {"host": "has space"},
        {"tls": "yes"},
        {"discovery_prefix": "home/#"},
        {"base_topic": "a b"},
        {"host": 5},
    ],
)
def test_a_bad_broker_setting_is_rejected_and_nothing_is_written(config_path, data):
    async def scenario(client):
        await _skip_initial(client)
        await _send(client, type="save", section="mqtt", data=data)
        return await _recv(client)

    reply = asyncio.run(_serve_and_run(scenario))
    assert reply["type"] == "error"
    assert reply["section"] == "mqtt"
    assert config_path.read_text() == ""


def test_event_switches_save_and_keep_catalogue_order(config_path):
    async def scenario(client):
        await _skip_initial(client)
        await _send(
            client,
            type="save",
            section="integrations",
            data={"enabled": True, "lead_only": True, "disabled": ["penalty", "goal"]},
        )
        await _recv(client)
        return await _recv(client)

    echo = asyncio.run(_serve_and_run(scenario))
    assert _toml(config_path)["integrations"]["disabled"] == ["goal", "penalty"]
    assert echo["data"]["events"] == {
        "enabled": True,
        "lead_only": True,
        "disabled": ["goal", "penalty"],
    }


@pytest.mark.parametrize(
    "data", [{"disabled": ["nope"]}, {"disabled": "goal"}, {"enabled": 1}, {"lead_only": "x"}]
)
def test_bad_event_settings_are_rejected(config_path, data):
    async def scenario(client):
        await _skip_initial(client)
        await _send(client, type="save", section="integrations", data=data)
        return await _recv(client)

    assert asyncio.run(_serve_and_run(scenario))["type"] == "error"
    assert config_path.read_text() == ""


def _profile(**over):
    row = {
        "name": "printer",
        "icon": "printer",
        "color": "#3cdc5a",
        "seconds": 6,
        "sound": "none",
        "night_mode": False,
    }
    row.update(over)
    return row


def test_profiles_save_as_rows_and_a_shipped_row_left_alone_is_not_written(config_path):
    shipped = next(p for p in alerts.DEFAULT_PROFILES if p.name == "success")
    unchanged = {
        "name": shipped.name,
        "icon": shipped.icon,
        "color": events.color_hex(shipped.color),
        "seconds": shipped.seconds,
        "sound": shipped.sound,
        "night_mode": shipped.night_mode,
    }

    async def scenario(client):
        await _skip_initial(client)
        await _send(
            client,
            type="save",
            section="alerts",
            data={"enabled": False, "profiles": [unchanged, _profile()]},
        )
        await _recv(client)
        return await _recv(client)

    echo = asyncio.run(_serve_and_run(scenario))
    written = _toml(config_path)["alerts"]
    assert written["enabled"] is False
    assert [row["name"] for row in written["profiles"]] == ["printer"]
    assert written["profiles"][0]["color"] == "#3cdc5a"
    rows = {p["name"]: p for p in echo["data"]["alerts"]["profiles"]}
    assert rows["printer"]["custom"] is True and rows["printer"]["shipped"] is False
    assert rows["success"]["custom"] is False and rows["success"]["shipped"] is True


def test_changing_a_shipped_profile_overrides_it_and_removing_the_row_restores_it(config_path):
    async def scenario(client):
        await _skip_initial(client)
        await _send(
            client,
            type="save",
            section="alerts",
            data={"profiles": [_profile(name="error", icon="error", seconds=9, sound="none")]},
        )
        await _recv(client)
        changed = await _recv(client)
        await _send(client, type="save", section="alerts", data={"profiles": []})
        await _recv(client)
        restored = await _recv(client)
        return changed, restored

    changed, restored = asyncio.run(_serve_and_run(scenario))
    error = next(p for p in changed["data"]["alerts"]["profiles"] if p["name"] == "error")
    assert error["custom"] is True and error["seconds"] == 9 and error["sound"] == "none"
    error = next(p for p in restored["data"]["alerts"]["profiles"] if p["name"] == "error")
    assert error["custom"] is False and error["seconds"] == 6.0 and error["sound"] == "ding"
    assert "profiles" not in _toml(config_path).get("alerts", {})


@pytest.mark.parametrize(
    "rows",
    [
        [_profile(name="Bad Name")],
        [_profile(icon="nope")],
        [_profile(color="#12")],
        [_profile(sound="a b")],
        [_profile(night_mode="yes")],
        [_profile(), _profile()],
        "profiles",
        [5],
        [_profile(name=f"p{i}") for i in range(alerts.PROFILES_MAX + 1)],
    ],
)
def test_a_bad_profile_list_is_rejected_whole(config_path, rows):
    async def scenario(client):
        await _skip_initial(client)
        await _send(client, type="save", section="alerts", data={"profiles": rows})
        return await _recv(client)

    reply = asyncio.run(_serve_and_run(scenario))
    assert reply["type"] == "error" and reply["section"] == "alerts"
    assert config_path.read_text() == ""


def test_the_status_request_returns_the_live_line_and_recent_events(config_path, monkeypatch):
    live = {"mqtt_status": "connected to ha:1883 since 10:00", "recent": [{"event": "goal"}]}
    monkeypatch.setattr(admin_server, "INTEGRATIONS_PROVIDER", lambda: live)

    async def scenario(client):
        await _skip_initial(client)
        await _send(client, type="integrations_status")
        return await _recv(client)

    reply = asyncio.run(_serve_and_run(scenario))
    assert reply == {"type": "integrations_status", "data": live}


def test_with_no_live_board_the_status_is_empty_and_a_test_alert_is_refused(config_path):
    async def scenario(client):
        await _skip_initial(client)
        await _send(client, type="integrations_status")
        status = await _recv(client)
        await _send(client, type="alert_test", text="HI")
        return status, await _recv(client)

    status, reply = asyncio.run(_serve_and_run(scenario))
    assert status["data"] == {"mqtt_status": "", "recent": []}
    assert reply == {"type": "error", "section": "alert_test", "message": "no live scoreboard"}


def test_a_test_alert_goes_to_the_board_with_the_page_as_its_source(config_path, monkeypatch):
    seen = []
    monkeypatch.setattr(admin_server, "ALERT_SUBMITTER", lambda fields: seen.append(fields))

    async def scenario(client):
        await _skip_initial(client)
        await _send(client, type="alert_test", profile="success", title="Print", text="done")
        return await _recv(client)

    assert asyncio.run(_serve_and_run(scenario)) == {"type": "alert_test_sent"}
    assert seen == [
        {"profile": "success", "title": "Print", "text": "done", "source": "admin page"}
    ]


def test_a_refused_test_alert_says_why(config_path, monkeypatch):
    monkeypatch.setattr(admin_server, "ALERT_SUBMITTER", lambda fields: "text is too long")

    async def scenario(client):
        await _skip_initial(client)
        await _send(client, type="alert_test", text="X")
        return await _recv(client)

    reply = asyncio.run(_serve_and_run(scenario))
    assert reply == {"type": "error", "section": "alert_test", "message": "text is too long"}


def test_an_empty_password_never_overwrites_the_stored_one(config_path):
    config_path.write_text('[mqtt]\nhost = "h"\npassword = "keep-me"\n')

    async def scenario(client):
        await _skip_initial(client)
        await _send(client, type="save", section="mqtt", data={"host": "h2", "password": ""})
        await _recv(client)
        return await _recv(client)

    echo = asyncio.run(_serve_and_run(scenario))
    assert _toml(config_path)["mqtt"] == {"host": "h2", "password": "keep-me"}
    assert echo["data"]["mqtt"]["password_set"] is True
