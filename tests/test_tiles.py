"""Tiles (#661): the pure rules, the MQTT topics, the rotation in both sports, the drawing."""

# ruff: noqa: F811  (the imported `day` / `fake_backend` fixtures are used by name)
from __future__ import annotations

import json
from zoneinfo import ZoneInfo

import pytest

from scoreboard import tiles
from scoreboard.display.ascii import AsciiCanvas
from scoreboard.display.fonts import FontSet
from scoreboard.display.renderer import Renderer
from scoreboard.tiles import Tile, TileError, TileStore, TileView, parse_tile
from test_flow import day, fake_backend  # noqa: F401
from test_football_idle_selection import BASE, build, kinds, pregame, register, stand_ins  # noqa: F401
from test_mqtt_bridge import Harness

graphics = pytest.importorskip("RGBMatrixEmulator").graphics

# -- parse_tile ---------------------------------------------------------------------------------


def test_a_full_tile_parses_with_its_fields():
    t = parse_tile(
        {
            "id": "p1s.progress",
            "label": "printing",
            "value": "62%",
            "progress": 62,
            "icon": "printer",
            "color": "#3cdc5a",
            "ttl_seconds": 30,
        }
    )
    assert t == Tile("p1s.progress", "PRINTING", "62%", 62.0, "printer", (60, 220, 90), 30.0)


def test_only_id_and_label_are_required_and_the_rest_default():
    t = parse_tile({"id": "a", "label": "x"})
    assert (t.value, t.progress, t.icon, t.ttl_seconds) == ("", None, "info", tiles.TTL_DEFAULT)


@pytest.mark.parametrize(
    ("raw", "needle"),
    [
        ({"label": "X"}, "id is required"),
        ({"id": "  ", "label": "X"}, "id is required"),
        ({"id": "a b", "label": "X"}, "id must be"),
        ({"id": "a" * 41, "label": "X"}, "id must be"),
        ({"id": "a"}, "label is required"),
        ({"id": "a", "label": "X" * 17}, "label is over 16"),
        ({"id": "a", "label": "X", "value": "9" * 15}, "value is over 14"),
        ({"id": "a", "label": "X<"}, "label can't use"),
        ({"id": "a", "label": "X", "progress": "half"}, "progress"),
        ({"id": "a", "label": "X", "progress": True}, "progress"),
        ({"id": "a", "label": "X", "ttl_seconds": "soon"}, "ttl_seconds"),
        ({"id": "a", "label": "X", "icon": "rocket"}, "icon must be one of"),
        ({"id": "a", "label": "X", "color": "red"}, "must look like #rrggbb"),
    ],
)
def test_a_bad_tile_is_refused_naming_the_field(raw, needle):
    with pytest.raises(TileError) as info:
        parse_tile(raw)
    assert needle in str(info.value)


def test_progress_and_ttl_are_clamped_not_refused():
    t = parse_tile({"id": "a", "label": "X", "progress": 140, "ttl_seconds": 1})
    assert (t.progress, t.ttl_seconds) == (100.0, tiles.TTL_MIN)
    t = parse_tile({"id": "a", "label": "X", "progress": -5, "ttl_seconds": 10**6})
    assert (t.progress, t.ttl_seconds) == (0.0, tiles.TTL_MAX)


# -- the store ----------------------------------------------------------------------------------


class Time:
    t = 0.0

    def __call__(self):
        return self.t


def tile(ident, label="L", ttl=60.0, **kw):
    return Tile(ident, label, ttl_seconds=ttl, **kw)


def test_tiles_show_in_arrival_order_and_expire_after_their_ttl():
    clock = Time()
    store = TileStore(clock)
    store.set(tile("a", "A", ttl=10))
    store.set(tile("b", "B", ttl=30))
    assert [v.label for v in store.views()] == ["A", "B"]
    clock.t = 9.9
    assert len(store) == 2
    clock.t = 10.0
    assert [v.label for v in store.views()] == ["B"]
    clock.t = 30.0
    assert store.views() == ()


def test_the_same_id_replaces_in_place_and_restarts_its_ttl():
    clock = Time()
    store = TileStore(clock)
    store.set(tile("a", "OLD", ttl=10))
    store.set(tile("b", "B", ttl=100))
    clock.t = 8.0
    store.set(tile("a", "NEW", ttl=10))
    clock.t = 15.0  # past the first ttl, inside the restarted one
    assert [v.label for v in store.views()] == ["NEW", "B"]


def test_past_the_cap_the_oldest_id_makes_room_but_a_replace_never_does():
    store = TileStore(Time(), cap=3)
    for ident in "abc":
        store.set(tile(ident, ident.upper()))
    store.set(tile("b", "B2"))
    assert [v.label for v in store.views()] == ["A", "B2", "C"]
    store.set(tile("d", "D"))
    assert [v.label for v in store.views()] == ["B2", "C", "D"]


def test_clear_removes_one_or_all_and_says_how_many():
    store = TileStore(Time())
    for ident in "abc":
        store.set(tile(ident, ident.upper()))
    assert store.clear("b") == 1
    assert store.clear("zzz") == 0
    assert [v.label for v in store.views()] == ["A", "C"]
    assert store.clear() == 2
    assert store.views() == ()


def test_the_view_drops_the_ttl_and_id():
    store = TileStore(Time())
    store.set(Tile("a", "L", "V", 5.0, "bell", (1, 2, 3)))
    assert store.views() == (TileView("L", "V", 5.0, "bell", (1, 2, 3)),)


def test_pick_shares_the_slot_evenly_and_never_runs_off_the_end():
    views = [TileView(n, "", None, "info", (0, 0, 0)) for n in "ABC"]
    assert [tiles.pick(views, o, 9.0).label for o in (0, 2.9, 3, 5.9, 6, 8.99, 20)] == list(
        "AABBCCC"
    )
    assert tiles.pick(views, 1.0, 0).label == "A"
    with pytest.raises(ValueError):
        tiles.pick([], 0, 1)


# -- the bridge ---------------------------------------------------------------------------------


class TileHarness(Harness):
    def __init__(self):
        super().__init__()
        self.set_calls: list[Tile] = []
        self.clear_calls: list = []
        self.bridge._tile_set = self.set_calls.append
        self.bridge._tile_clear = self.clear_calls.append

    def tile_errors(self):
        return [json.loads(p) for t, p, *_ in self.client.published if t.endswith("tile/error")]


def test_the_bridge_subscribes_to_the_tile_topics():
    h = TileHarness()
    h.connect()
    topics = {t for t, _ in h.client.subscribed}
    assert {h.bridge.topic("tile/set"), h.bridge.topic("tile/clear")} <= topics


def test_a_good_tile_reaches_the_app_and_a_bad_one_is_answered_on_tile_error():
    h = TileHarness()
    h.connect()
    h.send("tile/set", {"id": "p1", "label": "Printing", "progress": 40})
    assert [t.id for t in h.set_calls] == ["p1"]
    h.send("tile/set", {"id": "p1", "label": "X", "icon": "nope"})
    h.send("tile/set", b"not json")
    errors = h.tile_errors()
    assert errors[0]["id"] == "p1" and "icon must be one of" in errors[0]["reason"]
    assert "not valid JSON" in errors[1]["reason"]
    assert h.errors() == [], "tile mistakes never land on alert/error"
    assert len(h.set_calls) == 1


def test_clear_names_a_tile_or_empties_them_all():
    h = TileHarness()
    h.connect()
    h.send("tile/clear", {"id": "p1"})
    h.send("tile/clear", "")
    h.send("tile/clear", "[1]")
    assert h.clear_calls == ["p1", None]
    assert "must be a JSON object" in h.tile_errors()[0]["reason"]


def test_tile_updates_have_their_own_roomier_limit_than_alerts():
    h = TileHarness()
    h.connect()
    for _ in range(tiles_limit := 60):
        h.send("tile/set", {"id": "p1", "label": "X"})
    assert len(h.set_calls) == tiles_limit
    h.send("tile/set", {"id": "p1", "label": "X"})
    assert len(h.set_calls) == tiles_limit
    assert "slow down" in h.tile_errors()[-1]["reason"]
    h.send("alert/set", {"text": "STILL WORKS"})
    assert h.submitted, "the alert limiter is separate"


# -- hockey's rotation --------------------------------------------------------------------------


def test_the_tiles_screen_is_skipped_with_none_live_and_shares_its_slot(day):
    app, _, _ = day
    assert app._rotation_screen_scene("tiles", None, None) is None
    app.tiles.set(Tile("a", "ONE", ttl_seconds=600))
    app.tiles.set(Tile("b", "TWO", ttl_seconds=600))
    scene = app._rotation_screen_scene("tiles", None, None)
    assert scene.kind == "tiles" and [v.label for v in scene.tile_views] == ["ONE", "TWO"]
    assert [v.label for v in app._split_slot(scene, 0.0, 10.0).tile_views] == ["ONE"]
    assert [v.label for v in app._split_slot(scene, 5.0, 10.0).tile_views] == ["TWO"]


def test_a_tile_disappears_when_its_source_goes_quiet(day):
    app, clock, _ = day
    app.tiles.set(Tile("a", "ONE", ttl_seconds=30))
    assert app._rotation_screen_scene("tiles", None, None) is not None
    clock.advance(seconds=31)
    assert app._rotation_screen_scene("tiles", None, None) is None


def test_a_tiles_row_in_the_idle_rotation_shows_it_and_draws_through_the_renderer(day):
    from scoreboard.config import RotationEntry

    app, _, _ = day
    app.settings.rotation = [RotationEntry("tiles", 10.0)]
    assert app._rotate_idle_scenes(None, None) is None
    app.tiles.set(Tile("a", "ONE", "5", 50.0, ttl_seconds=600))
    shown = app._rotate_idle_scenes(None, None)
    assert shown.kind == "tiles"
    drawn = []
    app.renderer.draw_tile = lambda canvas, view: drawn.append((view.label, view.progress))
    app.draw_scene(shown)
    assert drawn == [("ONE", 50.0)]


def test_the_mqtt_store_is_the_apps_own(day):
    app, _, _ = day
    bridge = app.make_mqtt_bridge()
    bridge._tile_set(Tile("a", "VIA BRIDGE", ttl_seconds=600))
    assert [v.label for v in app.tiles.views()] == ["VIA BRIDGE"]
    bridge._tile_clear("a")
    assert app.tiles.views() == ()


# -- football's rotation ------------------------------------------------------------------------


def test_the_tiles_screen_joins_football_s_rotation_while_one_is_live():
    register("fb_preview")
    live = [TileView("PRINTING", "62%", 62.0, "printer", (60, 220, 90))]
    mode, clock = build([pregame()], rotation=[("fb_preview", 12), ("tiles", 12)], tiles=live)
    assert kinds(mode, clock, [0, 11.9, 12, 23.9, 24]) == [
        "fb_preview", "fb_preview", "tiles", "tiles", "fb_preview",
    ]  # fmt: skip
    clock.t = BASE + 13
    assert mode.scene().tile_views == tuple(live)


def test_football_shares_the_slot_between_tiles_and_drops_the_screen_with_none():
    register("fb_preview")
    one, two = (TileView(n, "", None, "info", (1, 1, 1)) for n in ("ONE", "TWO"))
    mode, clock = build([pregame()], rotation=[("fb_preview", 12), ("tiles", 12)], tiles=[one, two])
    clock.t = BASE + 13
    assert mode.scene().tile_views == (one,)
    clock.t = BASE + 19
    assert mode.scene().tile_views == (two,)
    empty, clock = build([pregame()], rotation=[("fb_preview", 12), ("tiles", 12)])
    assert set(kinds(empty, clock, range(0, 30))) == {"fb_preview"}


# -- the drawing --------------------------------------------------------------------------------

W, H = 128, 32
TZ = ZoneInfo("America/Chicago")
GREEN = (60, 220, 90)


def draw(view, width=W):
    r = Renderer(graphics=graphics, fonts=FontSet(graphics), width=width, height=H, tz=TZ)
    c = AsciiCanvas(width, H)
    r.draw_tile(c, view)
    return c


@pytest.mark.parametrize("width", [128, 64])
def test_a_tile_draws_inside_the_panel(width):
    for view in (
        TileView("PRINTING", "62%", 62.0, "printer", GREEN),
        TileView("WASHER", "12 MIN LEFT", None, "washer", GREEN),
        TileView("X" * 16, "9" * 14, 100.0, "bell", GREEN),
        TileView("ONLY A LABEL", "", None, "info", GREEN),
    ):
        c = draw(view, width)
        assert not c.out_of_bounds, f"{view.label}: drew off the panel {c.out_of_bounds[:5]}"
        assert c.bbox() is not None


def test_the_bar_fills_left_to_right_in_the_tile_colour_and_only_full_at_100():
    def bar_fill(progress):
        c = draw(TileView("L", "V", progress, "info", GREEN))
        row = H - 3  # the middle of the three bar rows
        return sum(1 for x in range(W) if GREEN in c.colors(x, row, x, row))

    zero, half, almost, full = (bar_fill(p) for p in (0.0, 50.0, 99.0, 100.0))
    assert zero == 0
    assert 0 < half < almost < full
    assert abs(half - full / 2) <= 2
    assert almost == full - 1, "99% is not a full bar"


def test_no_progress_means_no_bar_and_the_text_sits_lower():
    with_bar = draw(TileView("L", "V", 10.0, "info", GREEN))
    without = draw(TileView("L", "V", None, "info", GREEN))
    assert with_bar.bbox(0, H - 4, W - 1, H - 1) is not None
    assert without.bbox(0, H - 4, W - 1, H - 1) is None


def test_the_label_takes_the_tile_colour_and_the_value_is_white():
    c = draw(TileView("LABEL", "VALUE", None, "info", GREEN))
    left = 3 + 18 + 5
    assert c.colors(left, 2, W - 1, 12) == {GREEN}
    assert c.colors(left, 14, W - 1, 28) == {(255, 255, 255)}


def test_on_a_single_panel_the_text_is_centred_with_no_icon():
    c = draw(TileView("WASHER", "9", None, "washer", GREEN), 64)
    box = c.bbox()
    assert box is not None and abs(box.center_x - 31.5) <= 2.5
