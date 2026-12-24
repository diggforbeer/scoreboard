"""A wide crest on the preview takes the 24px file (Oklahoma State's mark is ~2x wide as tall)."""

from __future__ import annotations

from scoreboard.display.ascii import AsciiCanvas
from scoreboard.display.football_idle import LEFT_X, draw_side_logo
from test_football_scenes import H, renderer


class Art:
    def __init__(self, size, w, h):
        self.width = self.height = size
        x0, y0 = (size - w) // 2, (size - h) // 2
        self.pixels = tuple((x0 + x, y0 + y, (200, 100, 0)) for x in range(w) for y in range(h))


class Sized:
    """``{size: (lit width, lit height)}``; a size not listed was never fetched."""

    def __init__(self, shapes):
        self.shapes = shapes

    def get(self, abbrev, size):
        shape = self.shapes.get(size)
        return Art(size, *shape) if shape else None


def lit_box(shapes, **kwargs):
    r = renderer(128)
    r.football_logos = Sized(shapes)
    canvas = AsciiCanvas(128, H)
    draw_side_logo(r, canvas, "DAL", LEFT_X, **kwargs)
    box = canvas.bbox()
    return box.width, box.height


def test_a_wide_crest_takes_the_24px_file_on_the_preview():
    assert lit_box({16: (16, 8), 24: (24, 12)}, wide_ok=True) == (24, 12)


def test_other_screens_keep_the_16px_crest():
    assert lit_box({16: (16, 8), 24: (24, 12)}) == (16, 8)


def test_a_square_crest_keeps_the_16px_file():
    assert lit_box({16: (16, 16), 24: (24, 24)}, wide_ok=True) == (16, 16)


def test_a_board_without_the_24px_files_keeps_the_16px_crest():
    assert lit_box({16: (16, 8)}, wide_ok=True) == (16, 8)


def test_the_wide_crest_stays_clear_of_the_panel_edge_and_the_text_column():
    r = renderer(128)
    r.football_logos = Sized({16: (16, 8), 24: (24, 12)})
    canvas = AsciiCanvas(128, H)
    draw_side_logo(r, canvas, "DAL", LEFT_X, wide_ok=True)
    box = canvas.bbox()
    assert box.x0 >= 0 and box.x1 < 28
    assert not canvas.out_of_bounds
