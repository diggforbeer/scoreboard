"""Home Assistant MQTT discovery and the board's state topics (#659, design sections 8.4 and 9).

Pure: it builds the retained config messages that make one *device* per board appear in Home
Assistant (event entities, sensors, a mute switch, a dismiss button) and names the state topics
those entities read. The app publishes the states; the bridge publishes what this returns.
Discovery payloads follow HA's documented MQTT discovery schema; they are checked here against
that shape (``tests/test_ha_discovery.py``) but not yet against a real HA (#663).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .events import EVENTS

#: The retained state topics under the base topic and what they hold.
STATE_SCENE = "state/scene"
STATE_BRIGHTNESS = "state/brightness"
STATE_MUTED = "state/muted"
STATE_NIGHT = "state/night_mode"
STATE_LEAD_GAME = "state/lead_game"
STATE_ALERT = "state/alert"

#: Commands HA can send (not retained).
CMD_MUTE = "cmd/mute"

ON = "ON"
OFF = "OFF"

#: A readable label for each event entity.
EVENT_LABELS = {
    "goal": "Goal",
    "opponent_goal": "Opponent goal",
    "touchdown": "Touchdown",
    "field_goal": "Field goal",
    "penalty": "Penalty",
    "game_start": "Game start",
    "intermission": "Intermission",
    "final": "Final",
    "streak": "Streak",
    "champion": "Champion",
    "alert_shown": "Alert shown",
    "alert_dismissed": "Alert dismissed",
}


@dataclass(frozen=True, slots=True)
class Device:
    """Who this board is to Home Assistant."""

    device_id: str  # the hostname
    base: str  # the base topic
    prefix: str  # the discovery prefix, "" turns discovery off
    sw_version: str = ""

    @property
    def uid(self) -> str:
        return f"scoreboard_{self.device_id}".replace("-", "_")

    def info(self) -> dict[str, Any]:
        info: dict[str, Any] = {
            "identifiers": [self.uid],
            "name": f"Scoreboard {self.device_id}",
            "manufacturer": "scoreboard",
            "model": "HUB75 LED scoreboard",
        }
        if self.sw_version:
            info["sw_version"] = self.sw_version
        return info


# No "object_id": newer Home Assistant releases dropped it and reject a config that carries it,
# which silently drops every entity (the device then never appears). The id derives from the names.
def _entity(device: Device, key: str, name: str, extra: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": name,
        "unique_id": f"{device.uid}_{key}",
        "device": device.info(),
        "availability_topic": f"{device.base}/availability",
        "payload_available": "online",
        "payload_not_available": "offline",
        **extra,
    }


def config_topic(device: Device, component: str, key: str) -> str:
    return f"{device.prefix}/{component}/{device.uid}/{key}/config"


def discovery_messages(device: Device) -> list[tuple[str, str]]:
    """Every retained ``(topic, JSON payload)`` that declares the device. Empty with no prefix."""
    if not device.prefix:
        return []
    base = device.base
    out: list[tuple[str, dict[str, Any]]] = []

    for name in EVENTS:
        out.append(
            (
                config_topic(device, "event", name),
                _entity(
                    device,
                    f"event_{name}",
                    EVENT_LABELS.get(name, name),
                    {
                        "state_topic": f"{base}/event/{name}",
                        "event_types": [name],
                        "value_template": '{"event_type": "' + name + '"}',
                        "icon": "mdi:hockey-puck",
                    },
                ),
            )
        )
    sensors = {
        "scene": ("Scene", STATE_SCENE, {"icon": "mdi:television-ambient-light"}),
        "brightness": (
            "Brightness",
            STATE_BRIGHTNESS,
            {"unit_of_measurement": "%", "icon": "mdi:brightness-6", "state_class": "measurement"},
        ),
        "lead_game": ("Lead team game", STATE_LEAD_GAME, {"icon": "mdi:scoreboard"}),
        "alert": ("Alert", STATE_ALERT, {"icon": "mdi:message-alert"}),
    }
    for key, (label, topic, extra) in sensors.items():
        out.append(
            (
                config_topic(device, "sensor", key),
                _entity(device, key, label, {"state_topic": f"{base}/{topic}", **extra}),
            )
        )
    out.append(
        (
            config_topic(device, "binary_sensor", "night_mode"),
            _entity(
                device,
                "night_mode",
                "Night mode",
                {
                    "state_topic": f"{base}/{STATE_NIGHT}",
                    "payload_on": ON,
                    "payload_off": OFF,
                    "icon": "mdi:weather-night",
                },
            ),
        )
    )
    out.append(
        (
            config_topic(device, "switch", "mute"),
            _entity(
                device,
                "mute",
                "Goal horn muted",
                {
                    "state_topic": f"{base}/{STATE_MUTED}",
                    "command_topic": f"{base}/{CMD_MUTE}",
                    "payload_on": ON,
                    "payload_off": OFF,
                    "icon": "mdi:volume-off",
                },
            ),
        )
    )
    out.append(
        (
            config_topic(device, "button", "dismiss_alert"),
            _entity(
                device,
                "dismiss_alert",
                "Dismiss alert",
                {
                    "command_topic": f"{base}/alert/dismiss",
                    "payload_press": "{}",
                    "icon": "mdi:message-off",
                },
            ),
        )
    )
    return [(topic, json.dumps(payload, separators=(",", ":"))) for topic, payload in out]


def removal_messages(device: Device) -> list[tuple[str, str]]:
    """Empty retained payloads that delete the device's entities (discovery switched off)."""
    return [(topic, "") for topic, _ in discovery_messages(device)]


def bool_state(value: bool) -> str:
    return ON if value else OFF
