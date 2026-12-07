"""The alert pop-in's drawing (#655): the band, the card, their slides, and both panel widths.

A snapshot per look (``tests/snapshots/alert_*.txt``; ``--update-snapshots`` regenerates them,
then read the diff) plus structural assertions: nothing off the panel at any age, the band stays
below the scoreboard, the card clears the panel, text fits.
"""

from __future__ import annotations

from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scoreboard import alerts
from scoreboard.alerts import AlertManager, AlertMessage, profiles_by_name
from scoreboard.display import alert_icons, alert_overlay
from scoreboard.display.ascii import AsciiCanvas
from scoreboard.display.fonts import FontSet
from scoreboard.display.renderer import Renderer

graphics = pytest.importorskip("RGBMatrixEmulator").graphics

SNAPSHOTS = Path(__file__).parent / "snapshots"
TZ = ZoneInfo("America/Chicago")
H = 32
HOLD = 4.0
SETTLED = alerts.SLIDE_SECONDS + 1.0


def renderer(width: int = 128) -> Renderer:
    return Renderer(graphics=graphics, fonts=FontSet(graphics), width=width, height=H, tz=TZ)


def make_alert(text="PRINT DONE: BENCHY", title="", profile="success", **kw):
    manager = AlertManager(lambda: 0.0, profiles_by_name(()))
    return manager.resolve(AlertMessage(text, profile, title, seconds=HOLD, **kw))


def check_snapshot(name: str, art: str, update: bool) -> None:
    path = SNAPSHOTS / f"{name}.txt"
    if update or not path.exists():
        path.write_text(art + "\n")
        if not update:
            pytest.fail(f"Wrote new snapshot {path.name}; re-run to verify it", pytrace=False)
        return
    assert art == path.read_text().rstrip("\n"), (
        f"{name} rendering changed. If intentional: pytest --update-snapshots, then review the diff"
    )


def drawn(alert, presentation, age, width=128, underneath=None) -> AsciiCanvas:
    canvas = AsciiCanvas(width, H)
    if underneath is not None:
        for xy in underneath:
            canvas.SetPixel(*xy, 200, 200, 200)
    alert_overlay.draw(renderer(width), canvas, alert, presentation, age)
    return canvas


def full_panel(width=128):
    """A lit pixel on every spot: what the scene underneath looks like at its busiest."""
    return [(x, y) for x in range(width) for y in range(H)]


# -- snapshots --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "alert", "presentation", "width"),
    [
        ("alert_band", make_alert(), alerts.BAND, 128),
        ("alert_band_title", make_alert("SPAGHETTI", "FAILED", "error"), alerts.BAND, 128),
        ("alert_band_64", make_alert("PRINT DONE"), alerts.BAND, 64),
        ("alert_card", make_alert("BENCHY"), alerts.CARD, 128),
        ("alert_card_title", make_alert("BENCHY", "PRINT DONE"), alerts.CARD, 128),
        ("alert_card_64", make_alert("FRONT DOOR", profile="doorbell"), alerts.CARD, 64),
    ],
)
def test_settled_looks(name, alert, presentation, width, update_snapshots):
    canvas = drawn(alert, presentation, SETTLED, width)
    check_snapshot(name, canvas.render(), update_snapshots)


def test_mid_slide_looks(update_snapshots):
    age = alerts.SLIDE_SECONDS * 0.5
    check_snapshot(
        "alert_band_sliding", drawn(make_alert(), alerts.BAND, age).render(), update_snapshots
    )
    check_snapshot(
        "alert_card_sliding", drawn(make_alert(), alerts.CARD, age).render(), update_snapshots
    )


# -- structure --------------------------------------------------------------------------------


@pytest.mark.parametrize("width", [128, 64])
@pytest.mark.parametrize("presentation", [alerts.BAND, alerts.CARD])
def test_nothing_is_drawn_off_the_panel_at_any_age(width, presentation):
    alert = make_alert("A" * alerts.TEXT_MAX, "T" * alerts.TITLE_MAX)
    for step in range(0, int(alerts.total_seconds(HOLD) * 20) + 3):
        canvas = drawn(alert, presentation, step / 20, width)
        assert not canvas.out_of_bounds, f"off-panel at age {step / 20}: {canvas.out_of_bounds[:3]}"


@pytest.mark.parametrize("presentation", [alerts.BAND, alerts.CARD])
def test_nothing_before_it_starts_or_after_it_ends(presentation):
    alert = make_alert()
    base = full_panel()
    for age in (-1.0, 0.0, alerts.total_seconds(HOLD), alerts.total_seconds(HOLD) + 5):
        canvas = drawn(alert, presentation, age, underneath=base)
        assert len(canvas.pixels) == len(base), f"changed the scene at age {age}"


def test_the_band_covers_only_the_bottom_rows_and_leaves_the_score_alone():
    alert = make_alert()
    canvas = drawn(alert, alerts.BAND, SETTLED, underneath=full_panel())
    top = H - alert_overlay.BAND_HEIGHT
    for y in range(top):
        assert all((x, y) in canvas.pixels for x in range(128)), f"row {y} above the band was hit"
    assert all(canvas.pixels.get((x, top)) == alert.color for x in range(128)), (
        "the accent rule runs the full width"
    )
    # the band's own rows are black wherever nothing is drawn: it hides what was under it
    below = [(x, y) for y in range(top + 1, H) for x in range(128)]
    lit = [p for p in below if p in canvas.pixels]
    assert len(lit) < len(below) / 2


def test_the_band_has_the_icon_on_the_left_and_the_text_beside_it():
    alert = make_alert("OK")
    canvas = drawn(alert, alerts.BAND, SETTLED)
    icon_box = canvas.bbox(0, H - alert_icons.SIZE, alert_overlay.BAND_TEXT_X - 2, H - 1)
    text_box = canvas.bbox(alert_overlay.BAND_TEXT_X, H - 8, 127, H - 1)
    assert icon_box is not None and icon_box.x0 >= alert_overlay.BAND_ICON_X
    assert text_box is not None and text_box.x0 >= alert_overlay.BAND_TEXT_X
    colours = {rgb for (x, y), rgb in canvas.pixels.items() if y >= H - alert_icons.SIZE and x < 11}
    assert colours == {alert.color}, "the icon is the profile's colour"


def test_the_band_leads_with_the_title_in_the_accent_colour_when_both_fit():
    alert = make_alert("SPAGHETTI", "FAILED", "error")
    canvas = drawn(alert, alerts.BAND, SETTLED)
    colours = {rgb for (x, y), rgb in canvas.pixels.items() if y == H - 3 and x > 12}
    assert alert.color in colours and (255, 255, 255) in colours


def test_the_band_drops_the_title_when_both_will_not_fit():
    alert = make_alert("A" * 22, "TITLE")
    canvas = drawn(alert, alerts.BAND, SETTLED)
    row = {rgb for (x, y), rgb in canvas.pixels.items() if y >= H - 8 and x > 12}
    assert alert.color not in row, "text only, all white"


def test_the_card_clears_the_panel_under_it_once_settled():
    canvas = drawn(make_alert("OK"), alerts.CARD, SETTLED, underneath=full_panel())
    lit = len(canvas.pixels)
    assert lit < 128 * H / 3, "the scene under the card is gone"


def test_the_card_text_is_inside_its_column_and_centred_there():
    canvas = drawn(make_alert("BENCHY"), alerts.CARD, SETTLED)
    left = alert_overlay.CARD_ICON_X + alert_icons.SIZE * alert_overlay.CARD_ICON_SCALE + 6
    box = canvas.bbox(left, 3, 127, H - 4)
    assert box is not None
    centre = left + (128 - left - 2) // 2
    assert abs(box.center_x - centre) <= 2


def test_the_card_has_no_icon_on_a_single_panel_and_still_shows_the_text():
    alert = make_alert("OK")
    canvas = drawn(alert, alerts.CARD, SETTLED, width=64)
    assert canvas.bbox(0, 2, 63, H - 3) is not None
    box = canvas.bbox(0, 2, 63, H - 3)
    assert abs(box.center_x - 31.5) <= 2


def test_a_long_text_is_cut_to_fit_and_never_overflows():
    for width in (128, 64):
        canvas = drawn(make_alert("W" * alerts.TEXT_MAX), alerts.CARD, SETTLED, width)
        assert not canvas.out_of_bounds


def test_the_icon_rides_up_with_the_band_and_never_pokes_above_its_rule():
    alert = make_alert()
    for step in range(1, 6):
        age = alerts.SLIDE_SECONDS * step / 6
        canvas = drawn(alert, alerts.BAND, age)
        rows = sorted({y for (x, y) in canvas.pixels})
        assert rows, f"nothing drawn at age {age}"
        rule = rows[0]
        assert all(canvas.pixels.get((x, rule)) == alert.color for x in range(128)), (
            f"the topmost lit row at age {age} should be the accent rule"
        )


def test_text_waits_for_the_slide_to_finish():
    mid = drawn(make_alert(), alerts.BAND, alerts.SLIDE_SECONDS * 0.6)
    assert mid.bbox(alert_overlay.BAND_TEXT_X, H - 8, 127, H - 1) is None or all(
        rgb != (255, 255, 255) for rgb in mid.pixels.values()
    ), "no white text while the band is still moving"


# -- icons ------------------------------------------------------------------------------------


def test_every_icon_is_a_nine_by_nine_shape_and_has_pixels():
    assert set(alert_icons.ICON_ROWS) == set(alerts.ICONS)
    for name, rows in alert_icons.ICON_ROWS.items():
        assert len(rows) == alert_icons.SIZE, name
        assert all(len(row) == alert_icons.SIZE and set(row) <= {"#", "."} for row in rows), name
        assert any("#" in row for row in rows), name


def test_an_unknown_icon_is_the_info_icon_and_scaling_doubles_it():
    assert alert_icons.rows_for("nope") == alert_icons.ICON_ROWS["info"]
    doubled = alert_icons.rows_for("check", 2)
    assert len(doubled) == alert_icons.SIZE * 2
    assert all(len(row) == alert_icons.SIZE * 2 for row in doubled)
