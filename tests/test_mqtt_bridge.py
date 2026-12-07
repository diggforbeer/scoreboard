"""The MQTT bridge (#656) against a fake paho client: no broker, no network, no thread."""

from __future__ import annotations

import json

import pytest

from scoreboard import alerts
from scoreboard.mqtt_bridge import MqttBridge, MqttSettings, base_topic


class FakeClient:
    def __init__(self, client_id=""):
        self.client_id = client_id
        self.calls: list[tuple] = []
        self.published: list[tuple] = []
        self.subscribed: list = []
        self.will = None
        self.credentials = None
        self.tls = False
        self.on_connect = self.on_disconnect = self.on_message = None

    def username_pw_set(self, user, password):
        self.credentials = (user, password)

    def tls_set(self):
        self.tls = True

    def will_set(self, topic, payload, qos=0, retain=False):
        self.will = (topic, payload, qos, retain)

    def reconnect_delay_set(self, lo, hi):
        self.calls.append(("delay", lo, hi))

    def connect_async(self, host, port):
        self.calls.append(("connect", host, port))

    def loop_start(self):
        self.calls.append(("loop_start",))

    def loop_stop(self):
        self.calls.append(("loop_stop",))

    def disconnect(self):
        self.calls.append(("disconnect",))

    def subscribe(self, topics):
        self.subscribed = topics

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, payload, qos, retain))

        class Done:
            def wait_for_publish(self, timeout=None):
                return None

        return Done()


class Reason:
    is_failure = False


class Refused:
    is_failure = True

    def __str__(self):
        return "Not authorized"


class Harness:
    def __init__(self, **settings):
        self.client = FakeClient()
        self.submitted: list[alerts.AlertMessage] = []
        self.dismissed: list = []
        self.now = 100.0
        self.bridge = MqttBridge(
            MqttSettings(**({"host": "broker.lan"} | settings)),
            "scoreboard-ab12",
            submit=self.submitted.append,
            dismiss=self.dismissed.append,
            monotonic=lambda: self.now,
            wall=lambda: 1000.0,
            client_factory=lambda cid: self.client,
        )

    def connect(self):
        self.bridge.start()
        self.client.on_connect(self.client, None, {}, Reason(), None)

    def send(self, name, body):
        payload = body if isinstance(body, (bytes, str)) else json.dumps(body)
        self.bridge.handle_message(self.bridge.topic(name), payload)

    def errors(self):
        return [json.loads(p) for t, p, *_ in self.client.published if t.endswith("alert/error")]


def test_no_host_means_no_client_and_an_off_status():
    h = Harness(host="")
    h.bridge.start()
    assert h.client.calls == []
    assert h.bridge.status() == "off (no broker set)"


def test_start_connects_asynchronously_with_a_last_will_and_backoff():
    h = Harness(port=8883, username="ha", password="pw", tls=True)
    h.bridge.start()
    assert ("connect", "broker.lan", 8883) in h.client.calls
    assert ("loop_start",) in h.client.calls
    assert ("delay", 1, 60) in h.client.calls
    assert h.client.will == ("scoreboard/scoreboard-ab12/availability", "offline", 1, True)
    assert h.client.credentials == ("ha", "pw")
    assert h.client.tls


def test_connecting_subscribes_and_announces_online_retained():
    h = Harness()
    h.connect()
    assert h.bridge.connected
    topics = [t for t, _ in h.client.subscribed]
    assert topics == [
        "scoreboard/scoreboard-ab12/alert/set",
        "scoreboard/scoreboard-ab12/alert/dismiss",
        "scoreboard/scoreboard-ab12/tile/set",
        "scoreboard/scoreboard-ab12/tile/clear",
        "scoreboard/scoreboard-ab12/cmd/mute",
    ]
    assert h.client.published[-1] == ("scoreboard/scoreboard-ab12/availability", "online", 1, True)


def test_a_refused_connection_is_a_status_not_a_crash():
    h = Harness()
    h.bridge.start()
    h.client.on_connect(h.client, None, {}, Refused(), None)
    assert not h.bridge.connected
    assert "Not authorized" in h.bridge.status()


def test_a_valid_alert_is_handed_to_the_app():
    h = Harness()
    h.connect()
    h.send("alert/set", {"text": "print done", "profile": "success", "id": "p1"})
    assert [(m.text, m.profile, m.id) for m in h.submitted] == [("PRINT DONE", "success", "p1")]
    assert h.errors() == []


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("not json", "not valid JSON"),
        ("[1]", "must be a JSON object"),
        ({"profile": "info"}, "text"),
        ({"text": "x" * 40}, "text"),
        (b"{" + b" " * 2000 + b"}", "bytes"),
    ],
)
def test_a_bad_alert_is_rejected_whole_and_answered_on_the_error_topic(body, reason):
    h = Harness()
    h.connect()
    h.send("alert/set", body)
    assert h.submitted == []
    [err] = h.errors()
    assert reason in err["reason"]


def test_the_error_names_the_id_when_the_sender_gave_one():
    h = Harness()
    h.connect()
    h.send("alert/set", {"id": "job7", "profile": "Bad Profile!", "text": "hi"})
    [err] = h.errors()
    assert err["id"] == "job7"


def test_a_flood_is_rate_limited_and_recovers():
    h = Harness()
    h.connect()
    for _ in range(alerts.RATE_LIMIT + 5):
        h.send("alert/set", {"text": "spam"})
    assert len(h.submitted) == alerts.RATE_LIMIT
    assert len(h.errors()) == 5
    h.now += alerts.RATE_WINDOW_SECONDS + 1
    h.send("alert/set", {"text": "calm"})
    assert len(h.submitted) == alerts.RATE_LIMIT + 1


def test_dismiss_with_no_body_ends_the_current_alert_and_with_an_id_that_one():
    h = Harness()
    h.connect()
    h.send("alert/dismiss", b"")
    h.send("alert/dismiss", {"id": "p1"})
    h.send("alert/dismiss", {})
    assert h.dismissed == [None, "p1", None]


def test_a_malformed_dismiss_is_an_error_not_a_dismiss_all():
    h = Harness()
    h.connect()
    h.send("alert/dismiss", "garbage")
    assert h.dismissed == []
    assert len(h.errors()) == 1


def test_other_topics_are_ignored():
    h = Harness()
    h.connect()
    h.bridge.handle_message("somewhere/else", b'{"text":"x"}')
    assert h.submitted == []


def test_a_base_topic_override_moves_every_topic():
    s = MqttSettings(host="h", base_topic="/home/board/")
    assert base_topic(s, "x") == "home/board"
    h = Harness(base_topic="home/board")
    h.connect()
    assert h.client.will[0] == "home/board/availability"


def test_status_reports_connection_and_never_the_credentials():
    h = Harness(username="ha-user", password="s3cret")
    h.bridge.start()
    status = h.bridge.status(lambda t: "12:00")
    assert status == "disconnected from broker.lan:1883 since 12:00"
    h.client.on_connect(h.client, None, {}, Reason(), None)
    assert h.bridge.status(lambda t: "12:00") == "connected to broker.lan:1883 since 12:00"
    h.client.on_disconnect(h.client, None, {}, Reason(), None)
    assert "disconnected" in h.bridge.status()
    for text in (h.bridge.status(), repr(h.bridge.status())):
        assert "s3cret" not in text and "ha-user" not in text


def test_publish_does_nothing_while_disconnected_and_works_once_connected():
    h = Harness()
    h.bridge.start()
    assert h.bridge.publish("state/scene", "clock", retain=True) is False
    h.client.on_connect(h.client, None, {}, Reason(), None)
    assert h.bridge.publish("state/scene", "clock", retain=True) is True
    assert h.client.published[-1] == ("scoreboard/scoreboard-ab12/state/scene", "clock", 0, True)


def test_stop_marks_the_board_offline_and_closes_the_client():
    h = Harness()
    h.connect()
    h.bridge.stop()
    assert h.client.published[-1] == ("scoreboard/scoreboard-ab12/availability", "offline", 1, True)
    assert ("disconnect",) in h.client.calls and ("loop_stop",) in h.client.calls
    h.bridge.stop()  # twice is fine


def test_configure_restarts_only_when_the_settings_changed():
    h = Harness()
    h.connect()
    before = len(h.client.calls)
    h.bridge.configure(MqttSettings(host="broker.lan"))
    assert len(h.client.calls) == before
    h.bridge.configure(MqttSettings(host="other.lan"))
    assert ("connect", "other.lan", 1883) in h.client.calls


def test_a_missing_paho_is_a_status_line_and_the_board_carries_on():
    def boom(_cid):
        raise ImportError("no paho")

    bridge = MqttBridge(
        MqttSettings(host="h"),
        "d",
        submit=lambda m: None,
        dismiss=lambda i: None,
        client_factory=boom,
    )
    bridge.start()
    assert "not installed" in bridge.status()
    bridge.stop()


def test_the_real_default_factory_builds_a_paho_v2_client():
    pytest.importorskip("paho.mqtt.client")
    from scoreboard.mqtt_bridge import _default_client_factory

    client = _default_client_factory("scoreboard-test")
    assert hasattr(client, "connect_async") and hasattr(client, "loop_start")


def test_a_mute_command_is_handed_on_trimmed_and_a_reconnect_asks_for_a_re_announce():
    seen: list[tuple[str, str]] = []
    h = Harness()
    h.bridge._command = lambda name, payload: seen.append((name, payload))
    assert h.bridge.take_announce() is False
    h.connect()
    h.send("cmd/mute", b" ON\n")
    assert seen == [("mute", "ON")]
    assert h.bridge.take_announce() is True
    assert h.bridge.take_announce() is False, "once per connect"
    h.client.on_disconnect(h.client, None, {}, Reason(), None)
    h.client.on_connect(h.client, None, {}, Reason(), None)
    assert h.bridge.take_announce() is True


def test_publish_absolute_reaches_outside_the_base_topic_only_when_connected():
    h = Harness()
    h.bridge.start()
    assert h.bridge.publish_absolute("homeassistant/x/config", "{}") is False
    h.client.on_connect(h.client, None, {}, Reason(), None)
    assert h.bridge.publish_absolute("homeassistant/x/config", "{}") is True
    assert h.client.published[-1] == ("homeassistant/x/config", "{}", 1, True)


def test_paho_1x_style_int_return_codes_are_understood():
    # Debian ships paho 1.x: on_connect gets (client, userdata, flags, rc) with rc an int
    h = Harness()
    h.bridge.start()
    h.client.on_connect(h.client, None, {}, 5)
    assert not h.bridge.connected
    h.client.on_connect(h.client, None, {}, 0)
    assert h.bridge.connected


def test_the_default_factory_builds_a_paho_1x_client_without_callback_api_version(monkeypatch):
    import sys
    import types

    made = {}

    class Client:
        def __init__(self, *args, **kwargs):
            made["args"], made["kwargs"] = args, kwargs

    paho = types.ModuleType("paho.mqtt.client")
    paho.Client = Client
    monkeypatch.setitem(sys.modules, "paho", types.ModuleType("paho"))
    monkeypatch.setitem(sys.modules, "paho.mqtt", types.ModuleType("paho.mqtt"))
    monkeypatch.setitem(sys.modules, "paho.mqtt.client", paho)
    sys.modules["paho.mqtt"].client = paho
    from scoreboard.mqtt_bridge import _default_client_factory

    _default_client_factory("x")
    assert made == {"args": (), "kwargs": {"client_id": "x"}}
