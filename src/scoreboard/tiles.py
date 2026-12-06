"""Tiles (#661, epic #654): a small readout of something going on, kept up to date from outside.

An alert says something *happened*; a tile says what is *going on* (a print at 62%, the washer's
minutes left). A sender (Home Assistant over MQTT ``tile/set``) names a tile by ``id``, sends its
``label`` / ``value`` and optionally a ``progress`` bar, and keeps re-sending it; a tile whose
source stops reporting disappears after its ``ttl_seconds``. The opt-in ``tiles`` rotation screen
shows the live ones, sharing its slot evenly between them, and is skipped when there are none.

Everything here is pure except ``TileStore``'s lock: the MQTT thread stores a tile, the render
thread reads the live ones, and nothing else is shared between them.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .alerts import ICONS, ID_MAX, ID_RE, AlertError, _clamp, _number, _text_field, parse_color

#: How many tiles are kept; a new id past this replaces the one that has waited longest.
TILES_MAX = 8
LABEL_MAX = 16
VALUE_MAX = 14
TTL_MIN, TTL_MAX, TTL_DEFAULT = 5.0, 3600.0, 120.0
DEFAULT_ICON = "info"
DEFAULT_COLOR = (80, 160, 255)


class TileError(AlertError):
    """A tile message the board refuses; the text says which field."""


@dataclass(frozen=True, slots=True)
class Tile:
    """A validated ``tile/set`` message."""

    id: str
    label: str
    value: str = ""
    #: 0-100, or ``None`` for a tile with no bar.
    progress: float | None = None
    icon: str = DEFAULT_ICON
    color: tuple[int, int, int] = DEFAULT_COLOR
    ttl_seconds: float = TTL_DEFAULT


@dataclass(frozen=True, slots=True)
class TileView:
    """What the screen draws for one live tile."""

    label: str
    value: str
    progress: float | None
    icon: str
    color: tuple[int, int, int]


def parse_tile(raw: Mapping[str, Any]) -> Tile:
    """Validate a decoded ``tile/set`` payload; raises ``TileError`` naming the first bad field.

    Unknown keys are ignored (a sender may be newer than the board). ``id`` and ``label`` are
    required; the text is turned into capitals and must be drawable, like an alert's.
    """
    ident = raw.get("id")
    if ident is None or str(ident).strip() == "":
        raise TileError("id is required")
    ident = str(ident)
    if len(ident) > ID_MAX or not ID_RE.match(ident):
        raise TileError(f"id must be up to {ID_MAX} letters, digits or . _ : -")
    try:
        label = _text_field(raw.get("label"), "label", LABEL_MAX, required=True)
        value = _text_field(raw.get("value"), "value", VALUE_MAX, required=False)
        progress = None
        if raw.get("progress") is not None:
            progress = _clamp(_number(raw["progress"], "progress"), 0.0, 100.0)
        ttl = TTL_DEFAULT
        if raw.get("ttl_seconds") is not None:
            ttl = _clamp(_number(raw["ttl_seconds"], "ttl_seconds"), TTL_MIN, TTL_MAX)
        icon = DEFAULT_ICON
        if raw.get("icon") is not None:
            icon = str(raw["icon"]).strip().lower()
            if icon not in ICONS:
                raise TileError(f"icon must be one of {', '.join(ICONS)}")
        color = parse_color(raw["color"]) if raw.get("color") is not None else DEFAULT_COLOR
    except TileError:
        raise
    except AlertError as exc:
        raise TileError(str(exc)) from exc
    return Tile(ident, label, value, progress, icon, color, ttl)


class TileStore:
    """The live tiles, safe to call from the MQTT thread and the render thread.

    Time is injected (``monotonic``) so tests walk a tile's life without sleeping. The same ``id``
    replaces its tile in place (keeping its place in the rotation) and restarts its ttl.
    """

    def __init__(self, monotonic: Callable[[], float], cap: int = TILES_MAX) -> None:
        self._monotonic = monotonic
        self._cap = cap
        self._lock = threading.Lock()
        #: id -> (tile, expires_at), in the order the ids first arrived.
        self._tiles: dict[str, tuple[Tile, float]] = {}

    def set(self, tile: Tile) -> None:
        expires = self._monotonic() + tile.ttl_seconds
        with self._lock:
            if tile.id not in self._tiles and len(self._tiles) >= self._cap:
                # Past the cap the tile that has waited longest (the oldest id) makes room.
                del self._tiles[next(iter(self._tiles))]
            self._tiles[tile.id] = (tile, expires)

    def clear(self, ident: str | None = None) -> int:
        """Remove one tile, or every tile with ``None``; how many went."""
        with self._lock:
            if ident is None:
                gone = len(self._tiles)
                self._tiles.clear()
                return gone
            return 1 if self._tiles.pop(ident, None) is not None else 0

    def views(self) -> tuple[TileView, ...]:
        """The tiles still inside their ttl, in arrival order; expired ones are forgotten."""
        now = self._monotonic()
        with self._lock:
            for ident in [i for i, (_, expires) in self._tiles.items() if expires <= now]:
                del self._tiles[ident]
            return tuple(
                TileView(t.label, t.value, t.progress, t.icon, t.color)
                for t, _ in self._tiles.values()
            )

    def __len__(self) -> int:
        return len(self.views())


def pick(views: Sequence[TileView], offset: float, seconds: float) -> TileView:
    """Which of ``views`` is up ``offset`` seconds into a slot of ``seconds``: the dwell is shared
    evenly, in arrival order (the same shape as the dates screen's ``pick``)."""
    if not views:
        raise ValueError("no tiles to pick from")
    index = int(offset * len(views) / seconds) if seconds > 0 else 0
    return views[min(max(index, 0), len(views) - 1)]
