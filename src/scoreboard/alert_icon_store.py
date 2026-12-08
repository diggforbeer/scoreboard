"""Custom alert icons: an uploaded picture turned into the same 9x9 one-colour shape the shipped
icons are, stored per alert profile.

The board draws an alert icon as lit/unlit pixels in the profile's colour
(``display/alert_icons.py``), so an upload is reduced to that: a picture with transparency keeps
its shape (alpha), an opaque one keeps whatever differs from its background (the corners), then
it is cropped to the shape, fitted into the square and thresholded. What is stored is the result
as nine lines of ``#`` and ``.``, so the board never decodes a picture while drawing and the
admin page can preview exactly what it will get. A file is named after the profile (a
``PROFILE_RE`` slug, so no client text reaches a path).
"""

from __future__ import annotations

import io
import logging
import os
import re
from pathlib import Path

log = logging.getLogger(__name__)

SIZE = 9
#: A custom icon is looked up by profile name; the resolved alert carries ``custom:<profile>``.
PREFIX = "custom:"
MAX_UPLOAD_BYTES = 1024 * 1024
MAX_PIXELS = 4096 * 4096
#: A pixel counts as part of the shape from this much coverage (0-255) after fitting to the grid.
LIT_THRESHOLD = 110
#: How far from the background (0-255) an opaque pixel must be to count as the shape.
BACKGROUND_TOLERANCE = 48

_SLUG = re.compile(r"^[a-z0-9_]{1,20}$")
_ROW = re.compile(rf"^[#.]{{{SIZE}}}$")


def icon_directory() -> Path:
    """Persistent and writable, like the sound uploads (a reflash or an update keeps them)."""
    return Path(os.environ.get("SCOREBOARD_ALERT_ICON_DIR", "/var/lib/scoreboard/alert-icons"))


def valid_slug(slug: object) -> bool:
    return isinstance(slug, str) and bool(_SLUG.match(slug))


def _path(slug: str) -> Path:
    """The icon file for ``slug``. The name is checked against ``_SLUG`` and the result is also
    checked to sit inside the icon directory, so no client text can reach another path."""
    if not valid_slug(slug):
        raise ValueError("profile name must be 1-20 lowercase letters, digits or underscores")
    base = os.path.realpath(icon_directory())
    full = os.path.realpath(os.path.join(base, f"{slug}.txt"))
    if not full.startswith(base + os.sep):
        raise ValueError("invalid profile name")
    return Path(full)


def _parse(text: str) -> tuple[str, ...] | None:
    rows = tuple(line.strip() for line in text.splitlines() if line.strip())
    if len(rows) != SIZE or not all(_ROW.match(r) for r in rows):
        return None
    return rows


_cache: dict[str, tuple[float, tuple[str, ...] | None]] = {}


def load(slug: str) -> tuple[str, ...] | None:
    """The stored rows for ``slug``, or ``None`` (none uploaded, unreadable or the wrong shape).
    Re-read only when the file's mtime changes: the renderer asks every frame."""
    if not valid_slug(slug):
        return None
    try:
        path = _path(slug)
    except ValueError:
        return None
    try:
        mtime = path.stat().st_mtime
    except OSError:
        _cache.pop(slug, None)
        return None
    hit = _cache.get(slug)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        rows = _parse(path.read_text(encoding="ascii"))
    except (OSError, ValueError):
        rows = None
    _cache[slug] = (mtime, rows)
    return rows


def list_icons() -> dict[str, tuple[str, ...]]:
    """Every stored icon by profile name (for the admin page's previews)."""
    out: dict[str, tuple[str, ...]] = {}
    directory = icon_directory()
    if not directory.is_dir():
        return out
    for path in sorted(directory.glob("*.txt")):
        rows = load(path.stem)
        if rows:
            out[path.stem] = rows
    return out


def save(slug: str, rows: tuple[str, ...]) -> None:
    """Store ``rows`` atomically. Raises ``ValueError`` with a message fit to show."""
    path = _path(slug)
    if _parse("\n".join(rows)) is None:
        raise ValueError("not a 9x9 icon")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text("\n".join(rows) + "\n", encoding="ascii")
        tmp.replace(path)
    except OSError as exc:
        raise ValueError(f"could not store the icon: {exc.strerror or exc}") from None
    _cache.pop(slug, None)


def delete(slug: str) -> bool:
    """Remove ``slug``'s icon; whether there was one."""
    path = _path(slug)
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise ValueError(f"could not remove the icon: {exc.strerror or exc}") from None
    _cache.pop(slug, None)
    return True


def rows_from_image(raw: bytes) -> tuple[str, ...]:
    """Reduce a picture (PNG, JPEG, GIF, WebP, BMP) to the 9x9 icon rows.

    Raises ``ValueError`` with a message fit to show. Needs Pillow, which the board already has
    for the team logos.
    """
    if not raw:
        raise ValueError("file is empty")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ValueError(f"image is too large (max {MAX_UPLOAD_BYTES // 1024} KB)")
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError:  # pragma: no cover - the image always has Pillow
        raise ValueError("image support is not installed on this board") from None
    try:
        image = Image.open(io.BytesIO(raw))
        if image.width * image.height > MAX_PIXELS:
            raise ValueError("image is too large (max 4096 x 4096 pixels)")
        image = image.convert("RGBA")
    except UnidentifiedImageError:
        raise ValueError("not an image the board can read (try a PNG)") from None
    except (OSError, SyntaxError, Image.DecompressionBombError):
        raise ValueError("could not read the image") from None

    pixels = list(zip(*[iter(image.tobytes())] * 4, strict=True))
    alphas = [p[3] for p in pixels]
    if min(alphas) < 250:
        coverage = alphas  # a cut-out: the shape is what is not transparent
    else:
        width = image.width
        corners = [pixels[0], pixels[width - 1], pixels[-width], pixels[-1]]
        bg = tuple(sorted(c[i] for c in corners)[1] for i in range(3))  # a corner may be an outlier
        coverage = [
            255
            if max(abs(p[0] - bg[0]), abs(p[1] - bg[1]), abs(p[2] - bg[2])) > BACKGROUND_TOLERANCE
            else 0
            for p in pixels
        ]
    mask = Image.frombytes("L", image.size, bytes(coverage))
    box = mask.point(lambda v: 255 if v >= 32 else 0).getbbox()
    if box is None:
        raise ValueError("nothing to draw: the picture is blank or one flat colour")
    mask = mask.crop(box)
    side = max(mask.size)
    square = Image.new("L", (side, side), 0)
    square.paste(mask, ((side - mask.width) // 2, (side - mask.height) // 2))
    small = square.resize(
        (SIZE, SIZE), Image.Resampling.BOX if side >= SIZE else Image.Resampling.NEAREST
    )
    data = small.tobytes()
    rows = tuple(
        "".join("#" if data[y * SIZE + x] >= LIT_THRESHOLD else "." for x in range(SIZE))
        for y in range(SIZE)
    )
    if not any("#" in r for r in rows):
        raise ValueError("nothing to draw: the shape is too faint to show at 9x9")
    return rows
