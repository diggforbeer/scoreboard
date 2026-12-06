"""How the app uses the MQTT bridge (#656): dismiss from another thread, status, reload, config."""

from __future__ import annotations

import threading
from datetime import timedelta

import pytest

from scoreboard.alerts import AlertMessage
from scoreboard.config import MqttConfig, Settings
from scoreboard.mqtt_bridge import MqttBridge, MqttSettings
from test_flow import (  # noqa: F401  # noqa: I001
    FAV,
    NEXT_DROP,
    PUCK_DROP,
    Clock,
    FlowClient,
    fake_backend,
    game,
    make_app,
)


class StubClient:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *a, **k: self.calls.append((name, a))


@pytest.fixture
def app(fake_backend):  # noqa: F811
    client = FlowClient()
    tonight = game(1, "TBL", FAV, PUCK_DROP)
    client.today = [tonight]
    client.season = [tonight, game(2, FAV, "CAR", NEXT_DROP)]
    app = make_app(fake_backend, Clock(PUCK_DROP - timedelta(hours=6)), client)
    app.refresh()
    return app


def test_dismiss_from_another_thread_ends_the_showing_alert_on_the_next_drain(app):
    app.submit_alert(AlertMessage("ONE", id="a"))
    app._drain_alerts()
    app.alerts.advance(can_show=True, live_game=False, night=False)
    assert app.alerts.showing is not None
    worker = threading.Thread(target=lambda: app.dismiss_alert(None))
    worker.start()
    worker.join()
    assert app.alerts.showing is not None, "nothing mutates off the render thread"
    app._drain_alerts()
    assert app.alerts.showing is None


def test_dismiss_by_id_also_clears_waiting_alerts_with_that_id(app):
    for text, ident in (("A", "x"), ("B", "y"), ("C", "x")):
        app.submit_alert(AlertMessage(text, id=ident))
    app._drain_alerts()
    app.alerts.advance(can_show=False, live_game=False, night=False)
    app.dismiss_alert("x")
    app._drain_alerts()
    assert [a.id for a in app.alerts.queue] == ["y"]


def test_the_status_reads_off_with_no_bridge_and_the_bridge_line_with_one(app):
    assert app.status_snapshot()["MQTT"] == "off"
    app.settings.mqtt = MqttConfig(host="broker.lan")
    app.mqtt_bridge = app.make_mqtt_bridge()
    assert app.status_snapshot()["MQTT"].startswith("disconnected from broker.lan:1883")


def test_the_bridge_is_built_from_the_config_and_wired_to_the_app(app):
    app.settings.mqtt = MqttConfig(host="h", port=8883, username="u", password="p", tls=True)
    bridge = app.make_mqtt_bridge()
    assert (bridge.settings.host, bridge.settings.port, bridge.settings.tls) == ("h", 8883, True)
    bridge.handle_message(bridge.topic("alert/set"), '{"text": "hello"}')
    app._drain_alerts()
    assert [
        a.text
        for a in app.alerts.queue + ([app.alerts.showing.alert] if app.alerts.showing else [])
    ] == ["HELLO"]


def test_a_disabled_section_builds_a_bridge_that_never_connects(app):
    app.settings.mqtt = MqttConfig(enabled=False, host="h")
    assert not app.make_mqtt_bridge().settings.configured


def test_a_config_reload_reconfigures_the_bridge(app):
    stub = StubClient()
    app.mqtt_bridge = MqttBridge(
        MqttSettings(host="a"),
        "dev",
        submit=app.submit_alert,
        dismiss=app.dismiss_alert,
        client_factory=lambda cid: stub,
    )
    app.mqtt_bridge.start()
    new = Settings()
    new.mqtt = MqttConfig(host="b")
    app.settings.mqtt = MqttConfig(host="a")
    app._apply_reloaded_settings(new)
    assert app.mqtt_bridge.settings.host == "b"
    assert ("connect_async", ("b", 1883)) in stub.calls


def test_mqtt_config_defaults_and_clamps_a_bad_port():
    cfg = MqttConfig()
    assert (cfg.enabled, cfg.host, cfg.port) == (True, "", 1883)
    assert MqttConfig(port=0).port == 1883
    assert MqttConfig(port="abc").port == 1883
    assert MqttConfig(host="  h  ").host == "h"


def test_the_toml_section_loads(tmp_path):
    path = tmp_path / "s.toml"
    path.write_text('[mqtt]\nhost = "ha.local"\nport = 1884\ntls = true\nbogus = 1\n')
    settings = Settings.from_toml(path)
    assert (settings.mqtt.host, settings.mqtt.port, settings.mqtt.tls) == ("ha.local", 1884, True)
