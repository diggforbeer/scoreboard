"""Outbound events (#658): the pure model, then each one against the running app."""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime, timedelta

import pytest

from scoreboard import events
from scoreboard.alerts import AlertMessage
from scoreboard.config import IntegrationsConfig
from scoreboard.events import EventBus, EventSettings
from test_flow import (  # noqa: F401
    FAV,
    PUCK_DROP,
    Clock,
    FlowClient,
    fake_backend,
    game,
    make_app,
    score,
    tick,
)  # fmt: skip

NOW = datetime(2026, 12, 6, 20, 0, 5, tzinfo=UTC)


# -- the pure model ---------------------------------------------------------------------------


def test_the_settings_allow_everything_by_default():
    s = EventSettings()
    assert all(s.allows(name, True) for name in events.EVENTS)
    assert not s.allows("not_an_event", True)


def test_the_master_switch_and_per_event_switches():
    assert not EventSettings(enabled=False).allows("goal", True)
    s = EventSettings(disabled=["goal", "bogus"])
    assert not s.allows("goal", True) and s.allows("final", True)
    assert s.disabled == ["goal"], "unknown names are dropped"


def test_lead_only_filters_team_events_but_not_alert_events():
    s = EventSettings(lead_only=True)
    assert s.allows("goal", True)
    assert not s.allows("goal", False)
    assert not s.allows("goal", None)
    assert s.allows("alert_shown", None), "an alert has no team to be the lead of"


def test_the_payload_has_the_header_drops_nones_and_formats_time_in_utc():
    payload = events.build_payload("goal", "b-1", NOW, {"team": "NSH", "opponent": None})
    assert payload == {
        "v": events.PAYLOAD_VERSION,
        "event": "goal",
        "event_type": "goal",
        "id": "b-1",
        "ts": "2026-12-06T20:00:05Z",
        "team": "NSH",
    }
    assert events.color_hex((255, 0, 16)) == "#ff0010"


class Sink:
    def __init__(self, ok=True):
        self.sent: list[tuple[str, dict]] = []
        self.ok = ok

    def __call__(self, topic, body):
        self.sent.append((topic, json.loads(body)))
        return self.ok


def bus(sink, settings=None):
    settings = settings or EventSettings()
    return EventBus(sink, lambda: settings, lambda: NOW, lambda: "scoreboard-ab12")


def test_ids_are_unique_and_events_go_to_their_own_topic():
    sink = Sink()
    b = bus(sink)
    b.emit("goal", lead=True, team="NSH")
    b.emit("goal", lead=True, team="NSH")
    assert [t for t, _ in sink.sent] == ["event/goal", "event/goal"]
    first, second = (p["id"] for _, p in sink.sent)
    assert first != second and first.startswith("scoreboard-ab12-")
    assert sink.sent[0][1]["lead"] is True


def test_a_filtered_event_is_neither_sent_nor_numbered_nor_logged():
    sink = Sink()
    b = bus(sink, EventSettings(disabled=["goal"]))
    assert b.emit("goal", lead=True) is False
    assert sink.sent == [] and b.recent == []


def test_an_unsent_event_is_logged_as_unsent_and_the_log_is_bounded():
    b = bus(Sink(ok=False))
    for _ in range(EventBus.RECENT_KEPT + 5):
        assert b.emit("alert_shown") is False
    assert len(b.recent) == EventBus.RECENT_KEPT
    assert b.recent[0]["sent"] is False


def test_the_integrations_section_loads(tmp_path):
    from scoreboard.config import Settings

    path = tmp_path / "s.toml"
    path.write_text('[integrations]\nlead_only = true\ndisabled = ["penalty"]\nbogus = 1\n')
    cfg = Settings.from_toml(path).integrations
    assert isinstance(cfg, IntegrationsConfig)
    assert cfg.lead_only and cfg.disabled == ["penalty"] and cfg.enabled


# -- the running app --------------------------------------------------------------------------


class FakeBridge:
    def __init__(self):
        self.published: list[tuple[str, dict, int]] = []
        self.up = True

    def publish(self, name, payload, *, retain=False, qos=0):
        if not self.up:
            return False
        self.published.append((name, json.loads(payload), qos))
        return True

    def named(self, event):
        return [p for n, p, _ in self.published if n == f"event/{event}"]


@pytest.fixture
def day(fake_backend):  # noqa: F811
    client = FlowClient()
    tonight = game(1, "TBL", FAV, PUCK_DROP)
    client.today = [tonight]
    client.season = [tonight, game(2, FAV, "CAR", NEXT)]
    clock = Clock(PUCK_DROP - timedelta(hours=6))
    app = make_app(fake_backend, clock, client)
    app.mqtt_bridge = FakeBridge()
    app.refresh()
    return app, clock, client


NEXT = PUCK_DROP + timedelta(days=2)


def live(client, **kw):
    client.today[0] = dataclasses.replace(client.today[0], state="LIVE", period=1, **kw)


def test_a_favourite_goal_is_announced_once_with_the_game_facts(day):
    app, clock, client = day
    live(client)
    tick(app, clock, hours=6, minutes=5)
    client.today[0] = score(client.today[0], home=1)
    tick(app, clock, minutes=1)
    tick(app, clock, minutes=1)
    [goal] = app.mqtt_bridge.named("goal")
    assert goal["team"] == FAV and goal["lead"] is True and goal["followed"] is False
    assert goal["opponent"] == "TBL" and goal["score"] == {"home": 1, "away": 0}
    assert goal["sport"] == "hockey" and goal["game_id"] == 1
    assert goal["color"].startswith("#") and len(goal["color"]) == 7
    assert all(qos == 1 for _, _, qos in app.mqtt_bridge.published)


def test_the_opponents_goal_is_its_own_event_and_not_a_goal(day):
    app, clock, client = day
    live(client)
    tick(app, clock, hours=6, minutes=5)
    client.today[0] = score(client.today[0], away=1)
    tick(app, clock, minutes=1)
    assert app.mqtt_bridge.named("goal") == []
    [opp] = app.mqtt_bridge.named("opponent_goal")
    assert opp["team"] == "TBL" and opp["lead"] is False and opp["against"] == FAV


def test_nothing_is_announced_for_a_game_found_already_under_way(fake_backend):  # noqa: F811
    client = FlowClient()
    client.today = [game(1, "TBL", FAV, PUCK_DROP, "LIVE", period=2, home_score=3, away_score=1)]
    app = make_app(fake_backend, Clock(PUCK_DROP + timedelta(hours=1)), client)
    app.mqtt_bridge = FakeBridge()
    app.refresh()
    assert app.mqtt_bridge.published == [], (
        "baseline without firing: no goal, start or intermission"
    )


def test_game_start_is_announced_when_a_watched_game_goes_live(day):
    app, clock, client = day
    live(client)
    tick(app, clock, hours=6, minutes=5)
    [start] = app.mqtt_bridge.named("game_start")
    assert start["team"] == FAV and start["lead"] is True
    tick(app, clock, minutes=1)
    assert len(app.mqtt_bridge.named("game_start")) == 1


def test_an_intermission_is_announced_when_it_begins(day):
    app, clock, client = day
    live(client)
    tick(app, clock, hours=6, minutes=5)
    client.today[0] = dataclasses.replace(client.today[0], in_intermission=True)
    tick(app, clock, minutes=1)
    tick(app, clock, minutes=1)
    assert len(app.mqtt_bridge.named("intermission")) == 1


def test_a_watched_final_is_announced_with_the_result_and_an_unwatched_one_is_not(
    day,
    fake_backend,  # noqa: F811
):
    app, clock, client = day
    live(client)
    tick(app, clock, hours=6, minutes=5)
    client.today[0] = dataclasses.replace(
        score(client.today[0], home=3, away=1), state="FINAL", period=3
    )
    tick(app, clock, minutes=1)
    [final] = app.mqtt_bridge.named("final")
    assert final["result"] == "win" and final["team"] == FAV and final["lead"] is True

    other = FlowClient()
    other.today = [game(1, "TBL", FAV, PUCK_DROP, "FINAL", period=3, home_score=3, away_score=1)]
    late = make_app(fake_backend, Clock(PUCK_DROP + timedelta(hours=4)), other)
    late.mqtt_bridge = FakeBridge()
    late.refresh()
    assert late.mqtt_bridge.named("final") == [], "found already final: nothing to announce"


def test_events_wait_for_the_broadcast_delay_like_the_horn_does(day):
    app, clock, client = day
    app.settings.scoreboard.broadcast_delay_seconds = 30
    live(client)
    tick(app, clock, hours=6, minutes=5)
    client.today[0] = score(client.today[0], home=1)
    clock.advance(seconds=5)
    app.refresh()
    app.draw()
    assert app.mqtt_bridge.named("goal") == [] and app.horn.calls == []
    clock.advance(seconds=40)
    app.refresh()
    app.draw()
    assert len(app.mqtt_bridge.named("goal")) == 1 and app.horn.calls == ["horn"]


def test_the_horn_mute_does_not_silence_events(day):
    app, clock, client = day
    app._horn_muted_until = app.monotonic() + 24 * 3600
    live(client)
    tick(app, clock, hours=6, minutes=5)
    client.today[0] = score(client.today[0], home=1)
    tick(app, clock, minutes=1)
    assert app.horn.calls == [] and len(app.mqtt_bridge.named("goal")) == 1


def test_a_down_broker_drops_events_rather_than_queueing_them(day):
    app, clock, client = day
    app.mqtt_bridge.up = False
    live(client)
    tick(app, clock, hours=6, minutes=5)
    client.today[0] = score(client.today[0], home=1)
    tick(app, clock, minutes=1)
    app.mqtt_bridge.up = True
    tick(app, clock, minutes=1)
    assert app.mqtt_bridge.named("goal") == []
    assert any(e["event"] == "goal" and e["sent"] is False for e in app.events.recent)


def test_no_bridge_means_no_error_and_no_event(day):
    app, clock, client = day
    app.mqtt_bridge = None
    live(client)
    tick(app, clock, hours=6, minutes=5)
    client.today[0] = score(client.today[0], home=1)
    tick(app, clock, minutes=1)  # must not raise


def test_a_switched_off_event_is_not_sent(day):
    app, clock, client = day
    app.settings.integrations = IntegrationsConfig(disabled=["goal"])
    live(client)
    tick(app, clock, hours=6, minutes=5)
    client.today[0] = score(client.today[0], home=1)
    tick(app, clock, minutes=1)
    assert app.mqtt_bridge.named("goal") == []


def test_alert_shown_and_dismissed_are_announced(day):
    app, _, _ = day
    app.submit_alert(AlertMessage("PRINT DONE", profile="success", id="p1", source="homeassistant"))
    app._drain_alerts()
    app.draw()
    [shown] = app.mqtt_bridge.named("alert_shown")
    assert shown["alert_id"] == "p1" and shown["profile"] == "success"
    assert "lead" not in shown
    app.dismiss_alert("p1")
    app._drain_alerts()
    [gone] = app.mqtt_bridge.named("alert_dismissed")
    assert gone["by"] == "mqtt" and gone["alert_id"] == "p1"


def test_a_football_score_and_a_champion_are_announced_even_with_the_horn_muted(day):
    from types import SimpleNamespace

    app, _, _ = day
    app._horn_muted_until = app.monotonic() + 24 * 3600
    kick = SimpleNamespace(team="BUF", sound=True, cue="", home_score=3, away_score=0, game_id=7)
    app._on_football_sound(kick)
    [fg] = app.mqtt_bridge.named("field_goal")
    assert fg["lead"] is True and fg["followed"] is False and fg["sport"] == "football"
    assert fg["score"] == {"home": 3, "away": 0}

    ding = SimpleNamespace(
        team="KC", sound=False, cue="opponent", home_score=0, away_score=3, game_id=7
    )
    app._on_football_sound(ding, college=True)
    other = app.mqtt_bridge.named("field_goal")[1]
    assert other["lead"] is False and other["against_lead"] is True and other["sport"] == "college"

    app._on_champion(SimpleNamespace(id=99))
    [champ] = app.mqtt_bridge.named("champion")
    assert champ["lead"] is True and champ["game_id"] == 99


def test_a_new_penalty_is_announced_once_and_the_baseline_never(day):
    from scoreboard.hockey.models import Penalty

    app, clock, client = day
    live(client)
    tick(app, clock, hours=6, minutes=5)

    def pen(key, team):
        return Penalty(key, team, "SMITH", 9, "slashing", "minor", 2, 1, "05:00")

    app._detect_penalties(1, (pen("a", "TBL"),))
    assert app.mqtt_bridge.named("penalty") == [], "the first fetch is a baseline"
    app._detect_penalties(1, (pen("a", "TBL"), pen("b", "TBL")))
    app._detect_penalties(1, (pen("a", "TBL"), pen("b", "TBL")))
    [penalty] = app.mqtt_bridge.named("penalty")
    assert penalty["team"] == "TBL" and penalty["lead"] is False
    assert penalty["infraction"] == "slashing" and penalty["minutes"] == 2


def test_a_streak_milestone_is_announced(day):
    app, _, client = day
    app._streak_baseline[1] = ("W", 4)
    finished = dataclasses.replace(score(client.today[0], home=3, away=1), state="FINAL", period=3)
    app._queue_streaker(finished, watched=True)
    [streak] = app.mqtt_bridge.named("streak")
    assert streak["streak"] == {"code": "W", "count": 5} and streak["lead"] is True
