"""Custom alert icons: a picture reduced to a 9x9 shape, stored per profile, drawn and uploaded."""

import asyncio
import base64
import io
import json

import pytest
from PIL import Image, ImageDraw
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from scoreboard import admin_server, alert_icon_store, alerts
from scoreboard.display import alert_icons


@pytest.fixture(autouse=True)
def icon_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOREBOARD_ALERT_ICON_DIR", str(tmp_path / "icons"))
    return tmp_path / "icons"


def _png(draw, size=(64, 64), mode="RGBA", background=(0, 0, 0, 0)):
    image = Image.new(mode, size, background)
    draw(ImageDraw.Draw(image))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def _plus_on_transparent():
    return _png(
        lambda d: (
            d.rectangle((28, 8, 36, 56), fill="white"),
            d.rectangle((8, 28, 56, 36), fill="white"),
        )
    )


def test_a_transparent_cutout_keeps_its_shape():
    rows = alert_icon_store.rows_from_image(_plus_on_transparent())
    assert len(rows) == 9 and all(len(r) == 9 for r in rows)
    assert rows[4] == "#########"  # the horizontal bar, edge to edge
    assert rows[0][4] == "#" and rows[8][4] == "#"
    assert rows[0][0] == "." and rows[8][8] == "."


def test_a_dark_shape_on_a_plain_background_keeps_its_shape():
    raw = _png(
        lambda d: d.ellipse((8, 8, 56, 56), fill=(10, 10, 10)),
        mode="RGB",
        background=(250, 250, 250),
    )
    rows = alert_icon_store.rows_from_image(raw)
    assert rows[4][4] == "#" and rows[0][0] == "."


def test_a_small_shape_is_scaled_up_to_fill_the_grid():
    raw = _png(lambda d: d.rectangle((30, 30, 33, 33), fill="white"))
    assert alert_icon_store.rows_from_image(raw) == ("#########",) * 9


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"not an image at all",
        _png(lambda d: None),
        _png(lambda d: None, mode="RGB", background=(9, 9, 9)),
    ],
)
def test_pictures_with_nothing_to_draw_are_refused(raw):
    with pytest.raises(ValueError):
        alert_icon_store.rows_from_image(raw)


def test_an_oversized_upload_is_refused():
    with pytest.raises(ValueError, match="too large"):
        alert_icon_store.rows_from_image(b"x" * (alert_icon_store.MAX_UPLOAD_BYTES + 1))


def test_store_round_trip_and_bad_names_never_reach_a_path(icon_dir):
    rows = alert_icon_store.rows_from_image(_plus_on_transparent())
    alert_icon_store.save("washer2", rows)
    assert alert_icon_store.load("washer2") == rows
    assert alert_icon_store.list_icons() == {"washer2": rows}
    for bad in ("../x", "A", "", "a/b", "x" * 21):
        assert alert_icon_store.load(bad) is None
        with pytest.raises(ValueError):
            alert_icon_store.save(bad, rows)
    assert alert_icon_store.delete("washer2") is True
    assert alert_icon_store.delete("washer2") is False
    assert alert_icon_store.load("washer2") is None


def test_a_link_out_of_the_icon_directory_is_never_followed(icon_dir, tmp_path):
    outside = tmp_path / "elsewhere.txt"
    outside.write_text("keep me\n")
    icon_dir.mkdir(parents=True, exist_ok=True)
    (icon_dir / "sneaky.txt").symlink_to(outside)
    assert alert_icon_store.load("sneaky") is None
    with pytest.raises(ValueError):
        alert_icon_store.delete("sneaky")
    assert outside.read_text() == "keep me\n"


def test_a_hand_damaged_file_is_ignored(icon_dir):
    icon_dir.mkdir()
    (icon_dir / "bad.txt").write_text("###\n")
    assert alert_icon_store.load("bad") is None
    assert alert_icon_store.list_icons() == {}


def test_a_reupload_replaces_the_cached_rows(icon_dir):
    first = ("#########",) * 9
    second = ("#........",) * 9
    alert_icon_store.save("p", first)
    assert alert_icon_store.load("p") == first
    alert_icon_store.save("p", second)
    assert alert_icon_store.load("p") == second


def test_a_custom_profile_resolves_to_its_own_icon_and_draws_it():
    alert_icon_store.save("washer2", ("#........",) * 9)
    profile = alerts.profile_from_mapping({"name": "washer2", "icon": "custom"})
    manager = alerts.AlertManager(profiles={"washer2": profile}, monotonic=lambda: 0.0)
    alert = manager.resolve(alerts.AlertMessage(text="DONE", profile="washer2"))
    assert alert.icon == "custom:washer2"
    assert alert_icons.rows_for(alert.icon)[0] == "#........"
    assert alert_icons.rows_for(alert.icon, 2)[0] == "##" + "." * 16


def test_a_custom_icon_with_no_file_falls_back_to_info():
    assert alert_icons.rows_for("custom:nobody") == alert_icons.ICON_ROWS["info"]


def test_a_message_cannot_ask_for_a_custom_icon():
    with pytest.raises(alerts.AlertError):
        alerts.parse_message({"text": "HI", "icon": "custom"})


# -- the admin page ------------------------------------------------------------------------------


@pytest.fixture
def config_path(tmp_path, monkeypatch):
    path = tmp_path / "scoreboard.toml"
    path.write_text("")
    monkeypatch.setattr(admin_server, "CONFIG_PATH", str(path))
    return path


async def _session(scenario):
    async with serve(admin_server._handle, "localhost", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with connect(f"ws://localhost:{port}/") as client:
            for _ in range(18):
                await client.recv()
            return await scenario(client)


def test_uploading_and_removing_an_icon_over_the_socket(config_path):
    data = base64.b64encode(_plus_on_transparent()).decode()

    async def scenario(client):
        await client.send(
            json.dumps({"type": "upload_alert_icon", "profile": "washer2", "data": data})
        )
        saved = json.loads(await client.recv())
        config = json.loads(await client.recv())
        await client.send(json.dumps({"type": "delete_alert_icon", "profile": "washer2"}))
        removed = json.loads(await client.recv())
        after = json.loads(await client.recv())
        return saved, config, removed, after

    saved, config, removed, after = asyncio.run(_session(scenario))
    assert saved == {"type": "alert_icon_saved", "profile": "washer2"}
    assert config["available"]["custom_icons"]["washer2"][4] == "#########"
    assert removed["type"] == "alert_icon_saved"
    assert after["available"]["custom_icons"] == {}


@pytest.mark.parametrize(
    ("profile", "data", "why"),
    [
        ("../evil", base64.b64encode(b"x").decode(), "profile name"),
        ("ok", "***", "base64"),
        ("ok", base64.b64encode(b"not a picture").decode(), "image"),
    ],
)
def test_a_bad_icon_upload_says_why_and_stores_nothing(config_path, icon_dir, profile, data, why):
    async def scenario(client):
        await client.send(
            json.dumps({"type": "upload_alert_icon", "profile": profile, "data": data})
        )
        return json.loads(await client.recv())

    reply = asyncio.run(_session(scenario))
    assert reply["type"] == "error" and reply["section"] == "alert_icon"
    assert why in reply["message"]
    assert not icon_dir.exists() or not list(icon_dir.iterdir())


def test_a_profile_may_be_saved_with_the_custom_icon(config_path):
    async def scenario(client):
        row = {
            "name": "washer2",
            "icon": "custom",
            "color": "#ffffff",
            "seconds": 4,
            "sound": "none",
            "night_mode": False,
        }
        await client.send(
            json.dumps({"type": "save", "section": "alerts", "data": {"profiles": [row]}})
        )
        await client.recv()
        return await client.recv()

    asyncio.run(_session(scenario))
    assert 'icon = "custom"' in config_path.read_text()
