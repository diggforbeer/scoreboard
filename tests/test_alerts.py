"""The alert core (#655): what a sender may say, the profiles, and the queue. All pure."""

from __future__ import annotations

import json

import pytest

from scoreboard import alerts
from scoreboard.alerts import (
    BAND,
    CARD,
    QUEUE_CAP,
    AlertError,
    AlertManager,
    AlertMessage,
    RateLimiter,
    decode_payload,
    parse_message,
    parse_profiles,
    profiles_by_name,
)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def manager() -> tuple[AlertManager, Clock]:
    clock = Clock()
    return AlertManager(clock), clock


def msg(text="HELLO", **kw) -> AlertMessage:
    return AlertMessage(text=text, **kw)


# -- messages -------------------------------------------------------------------------------------


def test_a_minimal_message_is_cleaned_to_the_panels_font():
    message = parse_message({"text": "  print   done "})
    assert message.text == "PRINT DONE"
    assert message.profile == "default"
    assert message.title == ""
    assert message.seconds is None
    assert message.ttl_seconds == alerts.TTL_DEFAULT


def test_every_field_is_read():
    message = parse_message(
        {
            "profile": "Success",
            "title": "Print done",
            "text": "benchy",
            "id": "printer-1:job.42",
            "seconds": 7,
            "ttl_seconds": 60,
            "icon": "printer",
            "color": "#00FF88",
            "source": "homeassistant",
        }
    )
    assert (message.profile, message.title, message.text) == ("success", "PRINT DONE", "BENCHY")
    assert message.id == "printer-1:job.42"
    assert message.seconds == 7
    assert message.ttl_seconds == 60
    assert message.icon == "printer"
    assert message.color == (0, 255, 136)
    assert message.source == "homeassistant"


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        ({}, "text is required"),
        ({"text": ""}, "text is required"),
        ({"text": "   "}, "text is required"),
        ({"text": ["a"]}, "text must be text"),
        ({"text": True}, "text must be text"),
        ({"text": "A" * (alerts.TEXT_MAX + 1)}, "over 22 characters"),
        ({"text": "café"}, "can't use"),
        ({"text": "OK", "title": "T" * (alerts.TITLE_MAX + 1)}, "title is over"),
        ({"text": "OK", "profile": "Bad Name"}, "profile must be"),
        ({"text": "OK", "profile": "../etc"}, "profile must be"),
        ({"text": "OK", "id": "a b"}, "id must be"),
        ({"text": "OK", "id": "x" * 41}, "id must be"),
        ({"text": "OK", "seconds": "soon"}, "seconds must be a number"),
        ({"text": "OK", "seconds": True}, "seconds must be a number"),
        ({"text": "OK", "ttl_seconds": None, "icon": "skull"}, "icon must be one of"),
        ({"text": "OK", "color": "red"}, "colour"),
        ({"text": "OK", "color": "#12"}, "colour"),
    ],
)
def test_a_bad_field_rejects_the_whole_message_with_a_reason(raw, why):
    with pytest.raises(AlertError, match=why):
        parse_message(raw)


def test_unknown_keys_are_ignored_so_a_newer_sender_still_works():
    assert parse_message({"text": "OK", "flavour": "mint"}).text == "OK"


def test_seconds_and_ttl_are_clamped_not_rejected():
    long = parse_message({"text": "OK", "seconds": 999, "ttl_seconds": 99999})
    short = parse_message({"text": "OK", "seconds": 0, "ttl_seconds": 0})
    assert long.seconds == alerts.SECONDS_MAX
    assert long.ttl_seconds == alerts.TTL_MAX
    assert short.seconds == alerts.SECONDS_MIN
    assert short.ttl_seconds == alerts.TTL_MIN


def test_a_dark_colour_is_lifted_so_it_does_not_read_as_black():
    assert max(parse_message({"text": "OK", "color": "#101010"}).color) >= 110
    assert parse_message({"text": "OK", "color": "#000000"}).color == (110, 110, 110)
    assert parse_message({"text": "OK", "color": "#ff0000"}).color == (255, 0, 0)


def test_a_payload_is_json_and_small():
    assert decode_payload(b'{"text": "OK"}') == {"text": "OK"}
    assert decode_payload('{"text": "OK"}') == {"text": "OK"}
    for bad in (b"not json", b"[1, 2]", b'"text"', b"\xff\xfe"):
        with pytest.raises(AlertError):
            decode_payload(bad)
    big = json.dumps({"text": "OK", "pad": "x" * alerts.PAYLOAD_MAX_BYTES})
    with pytest.raises(AlertError, match="bytes"):
        decode_payload(big)


# -- profiles -------------------------------------------------------------------------------------


def test_the_shipped_profiles_cover_the_common_kinds():
    names = {p.name for p in alerts.DEFAULT_PROFILES}
    assert {"default", "info", "success", "warning", "error", "doorbell"} <= names
    for profile in alerts.DEFAULT_PROFILES:
        assert profile.icon in alerts.ICONS
        assert alerts.SECONDS_MIN <= profile.seconds <= alerts.SECONDS_MAX
        assert not profile.night_mode, (
            "alerts stay out of the night window unless a profile opts in"
        )


def test_a_configured_profile_replaces_a_shipped_one_of_the_same_name():
    mine = parse_profiles([{"name": "success", "icon": "star", "color": "#ffffff", "seconds": 9}])
    merged = profiles_by_name(mine)
    assert merged["success"].icon == "star"
    assert merged["success"].seconds == 9
    assert merged["error"].icon == "error", "the others are still there"


def test_a_bad_profile_row_is_dropped_never_fatal():
    rows = [
        {"name": "ok", "icon": "bell"},
        {"name": "Bad Name"},
        {"name": "x", "icon": "skull"},
        {"name": "y", "color": "blue"},
        {"name": "z", "seconds": "slow"},
        {"name": "w", "night_mode": "yes"},
        {"name": "ok"},  # a repeat keeps the first
        "not a table",
    ]
    profiles = parse_profiles(rows)
    assert [p.name for p in profiles] == ["ok"]
    assert profiles[0].icon == "bell"
    assert parse_profiles("nope") == []


def test_a_profile_sound_is_none_ding_or_a_slot_slug():
    assert parse_profiles([{"name": "a", "sound": "none"}])[0].sound == "none"
    assert parse_profiles([{"name": "a", "sound": "alert_a"}])[0].sound == "alert_a"
    assert parse_profiles([{"name": "a", "sound": "../x.wav"}]) == []


def test_profile_rows_are_capped():
    rows = [{"name": f"p{i}"} for i in range(alerts.PROFILES_MAX + 5)]
    assert len(parse_profiles(rows)) == alerts.PROFILES_MAX


# -- the timeline ---------------------------------------------------------------------------------


def test_an_alert_slides_in_holds_and_slides_out():
    seconds = 4.0
    assert alerts.shown_fraction(-1, seconds) == 0
    assert alerts.shown_fraction(0, seconds) == 0
    mid = alerts.shown_fraction(alerts.SLIDE_SECONDS / 2, seconds)
    assert 0 < mid < 1
    assert alerts.shown_fraction(alerts.SLIDE_SECONDS, seconds) == 1
    assert alerts.shown_fraction(alerts.SLIDE_SECONDS + seconds - 0.01, seconds) == 1
    out = alerts.shown_fraction(alerts.SLIDE_SECONDS + seconds + alerts.SLIDE_SECONDS / 2, seconds)
    assert 0 < out < 1
    assert alerts.shown_fraction(alerts.total_seconds(seconds), seconds) == 0


def test_the_loop_runs_fast_only_while_it_slides():
    seconds = 4.0
    assert alerts.is_sliding(0.1, seconds)
    assert not alerts.is_sliding(1.0, seconds)
    assert alerts.is_sliding(alerts.SLIDE_SECONDS + seconds + 0.1, seconds)
    assert not alerts.is_sliding(alerts.total_seconds(seconds) + 1, seconds)


# -- the queue ------------------------------------------------------------------------------------


def advance(m: AlertManager, *, can_show=True, live=False, night=False):
    return m.advance(can_show=can_show, live_game=live, night=night)


def test_an_alert_shows_as_a_band_over_a_live_game_and_a_card_otherwise():
    m, _ = manager()
    m.submit(msg("ONE"))
    assert advance(m, live=True).presentation == BAND
    m2, _ = manager()
    m2.submit(msg("ONE"))
    assert advance(m2, live=False).presentation == CARD


def test_the_presentation_is_decided_once_at_the_start():
    m, clock = manager()
    m.submit(msg("ONE"))
    assert advance(m, live=False).presentation == CARD
    clock.now += 1
    assert advance(m, live=True).presentation == CARD, "a game starting mid-alert changes nothing"


def test_alerts_take_turns_one_at_a_time_in_order():
    m, clock = manager()
    m.submit(msg("ONE", seconds=2))
    m.submit(msg("TWO", seconds=2))
    assert advance(m).alert.text == "ONE"
    clock.now += 1
    assert advance(m).alert.text == "ONE"
    clock.now += alerts.total_seconds(2) - 1
    assert advance(m).alert.text == "TWO", "ONE is over, TWO starts"
    clock.now += alerts.total_seconds(2)
    assert advance(m) is None


def test_a_waiting_alert_waits_out_a_scene_that_forbids_overlays():
    m, clock = manager()
    m.submit(msg("ONE"))
    assert advance(m, can_show=False) is None
    clock.now += 5
    assert advance(m, can_show=False) is None
    assert advance(m, can_show=True).alert.text == "ONE"


def test_one_nobody_saw_in_time_is_dropped_not_shown_late():
    m, clock = manager()
    m.submit(msg("STALE", ttl_seconds=10))
    clock.now += 11
    assert advance(m, can_show=True) is None
    assert m.dropped == 1


def test_the_same_id_replaces_a_waiting_alert_in_place():
    m, _ = manager()
    m.submit(msg("ONE", id="a"))
    m.submit(msg("TWO", id="b"))
    m.submit(msg("ONE AGAIN", id="a"))
    assert [a.text for a in m.queue] == ["ONE AGAIN", "TWO"]


def test_the_same_id_restarts_the_alert_that_is_showing():
    m, clock = manager()
    m.submit(msg("30%", id="print", seconds=4))
    shown = advance(m)
    clock.now += 2
    m.submit(msg("60%", id="print", seconds=4))
    again = advance(m)
    assert again.alert.text == "60%"
    assert again.started == clock.now
    assert again.presentation == shown.presentation
    assert not m.queue


def test_the_queue_is_capped_and_the_oldest_waiting_alert_goes():
    m, _ = manager()
    for i in range(QUEUE_CAP + 3):
        m.submit(msg(f"A{i}"))
    assert len(m.queue) == QUEUE_CAP
    assert m.queue[0].text == "A3"
    assert m.dropped == 3


def test_dismiss_ends_the_showing_alert_or_removes_waiting_ones_by_id():
    m, _ = manager()
    m.submit(msg("ONE", id="a"))
    m.submit(msg("TWO", id="b"))
    m.submit(msg("THREE", id="b"))
    advance(m)
    assert m.dismiss("b") is None, "b is waiting, not showing: it is removed, nothing was showing"
    assert [a.text for a in m.queue] == []
    assert m.dismiss() is not None and m.showing is None
    assert m.dismiss() is None


def test_dismiss_by_the_showing_id_ends_it():
    m, _ = manager()
    m.submit(msg("ONE", id="a"))
    advance(m)
    assert m.dismiss("other") is None
    assert m.showing is not None
    ended = m.dismiss("a")
    assert ended is not None and ended.text == "ONE"
    assert m.showing is None


def test_night_window_drops_waiting_alerts_unless_the_profile_opts_in():
    m, _ = manager()
    m.profiles = profiles_by_name(parse_profiles([{"name": "late", "night_mode": True}]))
    m.submit(msg("QUIET"))
    m.submit(msg("LOUD", profile="late"))
    shown = advance(m, night=True)
    assert shown.alert.text == "LOUD"
    assert m.dropped == 1


def test_an_unknown_profile_falls_back_to_default():
    m, _ = manager()
    alert = m.submit(msg("OK", profile="nope"))
    assert alert.profile == "default"
    assert alert.icon == "info"


def test_a_message_overrides_its_profiles_icon_colour_and_seconds_but_not_its_sound():
    m, _ = manager()
    alert = m.submit(msg("OK", profile="success", icon="star", color=(1, 2, 3), seconds=9))
    assert (alert.icon, alert.color, alert.seconds) == ("star", (1, 2, 3), 9)
    assert alert.sound == profiles_by_name(())["success"].sound


def test_started_alerts_are_reported_once_for_their_sounds():
    m, clock = manager()
    m.submit(msg("ONE", seconds=2))
    advance(m)
    assert [a.text for a in m.pop_started()] == ["ONE"]
    assert m.pop_started() == []
    clock.now += 1
    advance(m)
    assert m.pop_started() == []


def test_clear_forgets_everything():
    m, _ = manager()
    m.submit(msg("ONE"))
    advance(m)
    m.submit(msg("TWO"))
    m.clear()
    assert m.showing is None and not m.queue


def test_the_rate_limiter_allows_a_burst_then_a_trickle():
    limiter = RateLimiter(limit=3, window=10)
    assert [limiter.allow(t) for t in (0, 1, 2)] == [True, True, True]
    assert not limiter.allow(3)
    assert not limiter.allow(9.9)
    assert limiter.allow(10.0), "the first one has left the window"
