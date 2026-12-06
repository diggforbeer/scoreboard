"""The MQTT bridge (#656, docs/integrations-design.md section 9): the board's one link to a broker.

A shell module (``tests/test_engine.py`` keeps it out of the drawing and data code): it owns a paho
client whose network thread only ever *queues* work (``submit`` / ``dismiss`` callbacks, which the
app hands to its render thread) and publishes status. Nothing here touches app state.

* Topics live under ``scoreboard/<device-id>/`` (``base_topic`` overrides): ``availability``
  (retained, last-will ``offline``), ``alert/set`` and ``alert/dismiss`` in, ``alert/error`` out;
  ``tile/set`` and ``tile/clear`` in, ``tile/error`` out (#661).
* No host configured means no client and no thread. A broker that is down is a status line, never
  an error: paho reconnects with backoff on its own.
* paho is imported lazily and optional; without it the status says so and the board carries on.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from . import alerts, tiles

log = logging.getLogger(__name__)

ONLINE = "online"
OFFLINE = "offline"
RECONNECT_MIN_SECONDS = 1
RECONNECT_MAX_SECONDS = 60
REASON_MAX = 120


@dataclass(slots=True, frozen=True)
class MqttSettings:
    """What the bridge reads from ``[mqtt]`` (see ``config.MqttConfig``)."""

    host: str = ""
    port: int = 1883
    username: str = ""
    password: str = ""
    tls: bool = False
    discovery_prefix: str = "homeassistant"
    base_topic: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.host.strip())


def base_topic(settings: MqttSettings, device_id: str) -> str:
    """``scoreboard/<device-id>`` unless the owner chose a base topic."""
    return settings.base_topic.strip().strip("/") or f"scoreboard/{device_id}"


def _default_client_factory(client_id: str) -> Any:
    import paho.mqtt.client as paho  # lazy: optional dependency

    version = getattr(paho, "CallbackAPIVersion", None)
    if version is None:  # paho 1.x (Debian's package): the callbacks below take both shapes
        return paho.Client(client_id=client_id)
    return paho.Client(version.VERSION2, client_id=client_id)


#: Tile updates allowed per window: a progress readout re-sends every few seconds.
TILE_RATE_LIMIT = 60
TILE_RATE_WINDOW_SECONDS = 60.0


class MqttBridge:
    """Connects, subscribes, validates what arrives and hands it to the app."""

    def __init__(
        self,
        settings: MqttSettings,
        device_id: str,
        *,
        submit: Callable[[alerts.AlertMessage], None],
        dismiss: Callable[[str | None], None],
        command: Callable[[str, str], None] = lambda name, payload: None,
        tile_set: Callable[[tiles.Tile], None] = lambda tile: None,
        tile_clear: Callable[[str | None], None] = lambda ident: None,
        monotonic: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        client_factory: Callable[[str], Any] = _default_client_factory,
    ) -> None:
        self.settings = settings
        self.device_id = device_id
        self._submit = submit
        self._dismiss = dismiss
        self._command = command
        self._tile_set = tile_set
        self._tile_clear = tile_clear
        self._announce = False
        self._monotonic = monotonic
        self._wall = wall
        self._client_factory = client_factory
        self._client: Any = None
        self._limiter = alerts.RateLimiter()
        #: A progress readout is re-sent every few seconds, so tiles get a roomier limit.
        self._tile_limiter = alerts.RateLimiter(TILE_RATE_LIMIT, TILE_RATE_WINDOW_SECONDS)
        self._lock = threading.Lock()
        self._connected = False
        self._since: float | None = None  # wall time of the last connect / disconnect
        self._error = ""
        self._received = 0
        self._rejected = 0

    # -- topics ------------------------------------------------------------------------------

    @property
    def base(self) -> str:
        return base_topic(self.settings, self.device_id)

    def topic(self, name: str) -> str:
        return f"{self.base}/{name}"

    # -- lifecycle ---------------------------------------------------------------------------

    def start(self) -> None:
        """Open the client and return at once; paho connects and reconnects in its own thread."""
        if not self.settings.configured or self._client is not None:
            return
        try:
            client = self._client_factory(f"scoreboard-{self.device_id}")
        except ImportError:
            self._error = "paho-mqtt is not installed"
            log.warning("MQTT is configured but paho-mqtt is not installed")
            return
        except Exception as exc:  # a broken install must never stop the board
            self._error = f"could not create the client: {exc}"
            log.warning("MQTT client failed: %s", exc)
            return
        s = self.settings
        if s.username:
            client.username_pw_set(s.username, s.password or None)
        if s.tls:
            client.tls_set()
        client.will_set(self.topic("availability"), OFFLINE, qos=1, retain=True)
        client.reconnect_delay_set(RECONNECT_MIN_SECONDS, RECONNECT_MAX_SECONDS)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        self._client = client
        self._since = self._wall()
        try:
            client.connect_async(s.host.strip(), int(s.port))
            client.loop_start()
        except Exception as exc:
            self._error = f"could not start: {exc}"
            log.warning("MQTT start failed: %s", exc)

    def stop(self) -> None:
        client, self._client = self._client, None
        if client is None:
            return
        try:
            if self._connected:
                client.publish(
                    self.topic("availability"), OFFLINE, qos=1, retain=True
                ).wait_for_publish(2)
            client.disconnect()
            client.loop_stop()
        except Exception as exc:
            log.debug("MQTT stop: %s", exc)
        self._connected = False

    def configure(self, settings: MqttSettings) -> None:
        """Apply a reloaded config: restart only when the connection's own settings changed."""
        if settings == self.settings:
            return
        self.stop()
        self.settings = settings
        self._error = ""
        self.start()

    # -- paho callbacks (its network thread) ---------------------------------------------------

    def _on_connect(
        self, client: Any, _userdata: Any, _flags: Any, reason: Any, *_rest: Any
    ) -> None:
        # paho 2 hands a ReasonCode; paho 1 a bare int where 0 is success
        failed = reason.is_failure if hasattr(reason, "is_failure") else reason not in (0, None)
        if failed:
            self._error = f"refused by the broker: {reason}"
            log.warning("MQTT connect refused: %s", reason)
            return
        with self._lock:
            self._connected = True
            self._since = self._wall()
            self._error = ""
        log.info("MQTT connected to %s:%s as %s", self.settings.host, self.settings.port, self.base)
        client.subscribe(
            [
                (self.topic("alert/set"), 1),
                (self.topic("alert/dismiss"), 1),
                (self.topic("tile/set"), 1),
                (self.topic("tile/clear"), 1),
                (self.topic("cmd/mute"), 1),
            ]
        )
        self._announce = True
        client.publish(self.topic("availability"), ONLINE, qos=1, retain=True)

    def _on_disconnect(self, _client: Any, _userdata: Any, *args: Any) -> None:
        with self._lock:
            was = self._connected
            self._connected = False
            self._since = self._wall()
        reason = args[-2] if len(args) >= 2 else None
        if was:
            log.warning("MQTT disconnected (%s); reconnecting", reason)

    def _on_message(self, _client: Any, _userdata: Any, message: Any) -> None:
        self.handle_message(message.topic, message.payload)

    # -- inbound -------------------------------------------------------------------------------

    def handle_message(self, topic: str, payload: bytes | str) -> None:
        """Validate one inbound message. A bad one is answered on ``alert/error``, never raised."""
        self._received += 1
        if topic == self.topic("alert/set"):
            self._handle_alert(payload)
        elif topic == self.topic("alert/dismiss"):
            self._handle_dismiss(payload)
        elif topic == self.topic("tile/set"):
            self._handle_tile(payload)
        elif topic == self.topic("tile/clear"):
            self._handle_tile_clear(payload)
        elif topic == self.topic("cmd/mute"):
            text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else payload
            self._command("mute", text.strip()[:16])

    def _handle_alert(self, payload: bytes | str) -> None:
        ident: str | None = None
        try:
            raw = alerts.decode_payload(payload)
            raw_id = raw.get("id")
            ident = str(raw_id) if raw_id is not None else None
            if not self._limiter.allow(self._monotonic()):
                raise alerts.AlertError("too many alerts; slow down")
            message = alerts.parse_message(raw)
        except alerts.AlertError as exc:
            self._reject(str(exc), ident)
            return
        self._submit(message)

    def _handle_dismiss(self, payload: bytes | str) -> None:
        ident: str | None = None
        if payload:
            try:
                raw = alerts.decode_payload(payload)
            except alerts.AlertError as exc:
                self._reject(str(exc), None)
                return
            value = raw.get("id")
            ident = str(value) if value is not None else None
        self._dismiss(ident)

    def _handle_tile(self, payload: bytes | str) -> None:
        ident: str | None = None
        try:
            raw = alerts.decode_payload(payload)
            raw_id = raw.get("id")
            ident = str(raw_id) if raw_id is not None else None
            if not self._tile_limiter.allow(self._monotonic()):
                raise tiles.TileError("too many tile updates; slow down")
            tile = tiles.parse_tile(raw)
        except alerts.AlertError as exc:
            self._reject(str(exc), ident, topic="tile/error")
            return
        self._tile_set(tile)

    def _handle_tile_clear(self, payload: bytes | str) -> None:
        """``tile/clear`` with ``{"id": ...}`` removes that tile; an empty body removes them all."""
        ident: str | None = None
        if payload:
            try:
                raw = alerts.decode_payload(payload)
            except alerts.AlertError as exc:
                self._reject(str(exc), None, topic="tile/error")
                return
            value = raw.get("id")
            ident = str(value) if value is not None else None
        self._tile_clear(ident)

    def _reject(self, reason: str, ident: str | None, topic: str = "alert/error") -> None:
        self._rejected += 1
        log.info("MQTT %s rejected: %s", "tile" if topic == "tile/error" else "alert", reason)
        body: dict[str, Any] = {"reason": reason[:REASON_MAX]}
        if ident:
            body["id"] = ident
        self.publish(topic, json.dumps(body))

    # -- outbound ------------------------------------------------------------------------------

    def publish(self, name: str, payload: str, *, retain: bool = False, qos: int = 0) -> bool:
        """Publish under the base topic; ``False`` (and nothing sent) while not connected."""
        client = self._client
        if client is None or not self._connected:
            return False
        try:
            client.publish(self.topic(name), payload, qos=qos, retain=retain)
        except Exception as exc:
            log.debug("MQTT publish failed: %s", exc)
            return False
        return True

    def publish_absolute(
        self, topic: str, payload: str, *, retain: bool = True, qos: int = 1
    ) -> bool:
        """Publish outside the base topic (Home Assistant's discovery prefix)."""
        client = self._client
        if client is None or not self._connected:
            return False
        try:
            client.publish(topic, payload, qos=qos, retain=retain)
        except Exception as exc:
            log.debug("MQTT publish failed: %s", exc)
            return False
        return True

    def take_announce(self) -> bool:
        """True once after each (re)connect: the render thread then republishes discovery and
        every state, since a restarted broker may have lost the retained ones."""
        pending, self._announce = self._announce, False
        return pending and self._connected

    # -- status --------------------------------------------------------------------------------

    @property
    def connected(self) -> bool:
        return self._connected

    def status(
        self, fmt_time: Callable[[float], str] = lambda t: time.strftime("%H:%M", time.localtime(t))
    ) -> str:
        """One line for the Board status card; never includes the user name or password."""
        if not self.settings.configured:
            return "off (no broker set)"
        where = f"{self.settings.host.strip()}:{self.settings.port}"
        if self._error and self._client is None:
            return self._error
        if self._connected:
            since = fmt_time(self._since) if self._since else "?"
            return f"connected to {where} since {since}"
        since = fmt_time(self._since) if self._since else "?"
        tail = f" ({self._error})" if self._error else ""
        return f"disconnected from {where} since {since}{tail}"
