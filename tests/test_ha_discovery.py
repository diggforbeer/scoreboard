"""Home Assistant discovery (#659): the config messages, then the app publishing state."""

from __future__ import annotations

import dataclasses
import json
from datetime import timedelta

import pytest

from scoreboard import ha_discovery as ha
from scoreboard.events import EVENTS
from test_flow import (  # noqa: F401
    FAV,
    PUCK_DROP,
    Clock,
    FlowClient,
    fake_backend,
    game,
    make_app,
    tick,
)  # fmt: skip

DEVICE = ha.Device("scoreboard-ab12", "scoreboard/scoreboard-ab12", "homeassistant", "2026.12.06")


def messages(device=DEVICE):
    return {t: json.loads(p) for t, p in ha.discovery_messages(device)}


def test_one_device_with_every_entity_under_the_prefix():
    msgs = messages()
    assert all(t.startswith("homeassistant/") and t.endswith("/config") for t in msgs)
    components = {t.split("/")[1] for t in msgs}
    assert components == {"event", "sensor", "binary_sensor", "switch", "button"}
    assert sum(1 for t in msgs if "/event/" in t) == len(EVENTS)
    identifiers = {tuple(p["device"]["identifiers"]) for p in msgs.values()}
    assert identifiers == {("scoreboard_scoreboard_ab12",)}
    assert all(p["device"]["sw_version"] == "2026.12.06" for p in msgs.values())


def test_unique_ids_are_unique_and_every_entity_follows_availability():
    msgs = messages()
    ids = [p["unique_id"] for p in msgs.values()]
    assert len(ids) == len(set(ids))
    for p in msgs.values():
        assert p["availability_topic"] == "scoreboard/scoreboard-ab12/availability"
        assert p["payload_available"] == "online" and p["payload_not_available"] == "offline"


def test_event_entities_read_the_event_topics_and_declare_their_type():
    msgs = messages()
    goal = msgs["homeassistant/event/scoreboard_scoreboard_ab12/goal/config"]
    assert goal["state_topic"] == "scoreboard/scoreboard-ab12/event/goal"
    assert goal["event_types"] == ["goal"]
    # No template: the payload carries event_type, so HA keeps team, score and lead as attributes.
    assert "value_template" not in goal


def test_the_switch_and_button_command_topics_are_ones_the_board_listens_to():
    msgs = messages()
    switch = msgs["homeassistant/switch/scoreboard_scoreboard_ab12/mute/config"]
    assert switch["command_topic"] == "scoreboard/scoreboard-ab12/cmd/mute"
    assert (switch["payload_on"], switch["payload_off"]) == ("ON", "OFF")
    button = msgs["homeassistant/button/scoreboard_scoreboard_ab12/dismiss_alert/config"]
    assert button["command_topic"] == "scoreboard/scoreboard-ab12/alert/dismiss"
    assert json.loads(button["payload_press"]) == {}


def test_every_state_topic_is_one_the_app_publishes():
    published = {
        ha.STATE_SCENE, ha.STATE_BRIGHTNESS, ha.STATE_MUTED,
        ha.STATE_NIGHT, ha.STATE_LEAD_GAME, ha.STATE_ALERT,
    }  # fmt: skip
    for p in messages().values():
        topic = p.get("state_topic", "")
        if not topic or "/event/" in topic:
            continue
        assert topic.removeprefix("scoreboard/scoreboard-ab12/") in published


def test_no_prefix_means_no_discovery_and_a_removal_is_empty_payloads():
    off = dataclasses.replace(DEVICE, prefix="")
    assert ha.discovery_messages(off) == [] and ha.removal_messages(off) == []
    assert all(payload == "" for _, payload in ha.removal_messages(DEVICE))


# -- the app ----------------------------------------------------------------------------------


class FakeBridge:
    base = "scoreboard/scoreboard-ab12"

    def __init__(self):
        self.connected = True
        self.announce = True
        self.states: list[tuple[str, str, bool]] = []
        self.absolute: list[tuple[str, str]] = []

    def take_announce(self):
        pending, self.announce = self.announce, False
        return pending

    def publish(self, name, payload, *, retain=False, qos=0):
        self.states.append((name, payload, retain))
        return True

    def publish_absolute(self, topic, payload, *, retain=True, qos=1):
        self.absolute.append((topic, payload))
        return True

    def last(self, name):
        return [v for n, v, _ in self.states if n == name][-1]


@pytest.fixture
def day(fake_backend):  # noqa: F811
    client = FlowClient()
    tonight = game(1, "TBL", FAV, PUCK_DROP)
    client.today = [tonight]
    client.season = [tonight]
    clock = Clock(PUCK_DROP - timedelta(hours=6))
    app = make_app(fake_backend, clock, client)
    app.mqtt_bridge = FakeBridge()
    app.refresh()
    return app, clock, client


def test_a_connect_publishes_discovery_and_every_state_retained(day):
    app, _, _ = day
    app._sync_mqtt_state()
    bridge = app.mqtt_bridge
    assert len(bridge.absolute) == len(ha.discovery_messages(app._discovery_device(bridge)))
    assert {n for n, _, _ in bridge.states} == {
        ha.STATE_SCENE, ha.STATE_BRIGHTNESS, ha.STATE_MUTED,
        ha.STATE_NIGHT, ha.STATE_LEAD_GAME, ha.STATE_ALERT,
    }  # fmt: skip
    assert all(retain for _, _, retain in bridge.states)
    assert bridge.last(ha.STATE_LEAD_GAME) == "pregame"
    assert bridge.last(ha.STATE_MUTED) == "OFF" and bridge.last(ha.STATE_ALERT) == "none"


def test_only_changed_states_are_published_again(day):
    app, clock, client = day
    app._sync_mqtt_state()
    sent = len(app.mqtt_bridge.states)
    app._sync_mqtt_state()
    assert len(app.mqtt_bridge.states) == sent
    client.today[0] = dataclasses.replace(client.today[0], state="LIVE", period=1)
    tick(app, clock, hours=6, minutes=5)
    app._sync_mqtt_state()
    state_changes = [s for s in app.mqtt_bridge.states[sent:] if s[0].startswith("state/")]
    assert state_changes == [(ha.STATE_LEAD_GAME, "live", True)]


def test_a_reconnect_republishes_everything(day):
    app, _, _ = day
    app._sync_mqtt_state()
    app.mqtt_bridge.announce = True
    app.mqtt_bridge.absolute.clear()
    app.mqtt_bridge.states.clear()
    app._sync_mqtt_state()
    assert app.mqtt_bridge.absolute and len(app.mqtt_bridge.states) == 6


def test_nothing_is_published_while_disconnected_or_without_a_bridge(day):
    app, _, _ = day
    app.mqtt_bridge.connected = False
    app._sync_mqtt_state()
    assert app.mqtt_bridge.states == [] and app.mqtt_bridge.absolute == []
    app.mqtt_bridge = None
    app._sync_mqtt_state()  # no error


def test_discovery_can_be_switched_off_but_states_still_flow(day):
    app, _, _ = day
    app.settings.mqtt.discovery = False
    app._sync_mqtt_state()
    assert app.mqtt_bridge.absolute == [] and app.mqtt_bridge.states


def test_the_mute_switch_from_home_assistant_mutes_and_unmutes_the_horn(day):
    app, _, _ = day
    app._mqtt_command("mute", "ON")
    assert not app._horn_muted(), "nothing changes off the render thread"
    app._drain_alerts()
    assert app._horn_muted()
    app._sync_mqtt_state()
    assert app.mqtt_bridge.last(ha.STATE_MUTED) == "ON"
    app._mqtt_command("mute", "OFF")
    app._drain_alerts()
    assert not app._horn_muted()


def test_a_junk_command_is_ignored(day):
    app, _, _ = day
    app._mqtt_command("mute", "maybe")
    app._mqtt_command("fire", "ON")
    app._drain_alerts()
    assert not app._horn_muted()


def test_no_entity_carries_the_removed_object_id_key():
    from scoreboard import ha_discovery as h

    dev = h.Device(
        device_id="scoreboard", base="scoreboard", prefix="homeassistant", sw_version="x"
    )
    for _topic, payload in h.discovery_messages(dev):
        assert "object_id" not in payload
