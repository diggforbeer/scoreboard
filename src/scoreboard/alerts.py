"""Alerts: short pop-ins any source can put on the board (epic #654, docs/integrations-design.md).

An *alert* is a few words, an icon and a colour that slide onto whatever the board is showing, hold
a few seconds and slide off, like the red-zone marker: noticed, never in the way. Everything here
is pure (no network, no drawing, no clock of its own) so the MQTT bridge, the demo and the tests
share one rule set, and the Android ``Engine`` can use it:

* ``parse_message`` / ``decode_payload``: what a sender is allowed to say. Strict about the fields
  it knows (one bad field rejects the whole message, with a reason a person can read), forgiving
  about ones it doesn't.
* ``AlertProfile``: the look and sound of one *kind* of alert (``success``, ``error``...). A message
  names a profile; icon, colour and sound come from it, so a sender can't pick an arbitrary sound.
* ``AlertManager``: the queue. One alert shows at a time, the rest wait their turn, a message with
  the same ``id`` replaces its earlier self, and one nobody saw in time is dropped.

A sender's text is cleaned to the panel's font (capitals, one set of characters) and every limit
here is a constant, not a setting, so a misbehaving sender can't flood or blank the board.
"""

from __future__ import annotations

import json
import logging
import re
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from . import alert_icon_store

log = logging.getLogger(__name__)

RGB = tuple[int, int, int]

#: The fixed icon set (``display/alert_icons.py`` draws them). Unknown names fall back to ``info``.
ICONS = (
    "check",
    "warning",
    "error",
    "info",
    "printer",
    "bell",
    "door",
    "washer",
    "heart",
    "star",
)

#: A profile's icon may also be ``custom``: the picture uploaded for that profile
#: (``alert_icon_store``). Only a profile has it; a message can't ask for one.
CUSTOM_ICON = "custom"

#: Characters the panel's fonts draw well: letters, digits, space and a little punctuation.
TEXT_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .,'!&-?:%/#+")
TEXT_MAX = 22
TITLE_MAX = 16
ID_MAX = 40
ID_RE = re.compile(r"^[A-Za-z0-9._:-]+$")
#: A profile name is a slug: it names a sound slot later, so nothing path-like gets in.
PROFILE_RE = re.compile(r"^[a-z0-9_]{1,20}$")
PROFILE_MAX = 20
#: What a hand-edited ``[[alerts.profiles]]`` row may hold up to; the admin page has the same cap.
PROFILES_MAX = 16

SECONDS_MIN, SECONDS_MAX, SECONDS_DEFAULT = 2.0, 15.0, 4.0
TTL_MIN, TTL_MAX, TTL_DEFAULT = 5.0, 3600.0, 120.0
#: One message is at most this many bytes of JSON.
PAYLOAD_MAX_BYTES = 1024
#: Alerts waiting behind the one showing; the oldest waiting one is dropped past this.
QUEUE_CAP = 5
#: A sender may start at most this many alerts in ``RATE_WINDOW_SECONDS``.
RATE_LIMIT = 10
RATE_WINDOW_SECONDS = 60.0
#: Slide in and out, each (the hold is the alert's own ``seconds``).
SLIDE_SECONDS = 0.25

BAND = "band"
CARD = "card"

DEFAULT_PROFILE = "default"
#: The sound a profile names when it should be silent; ``ding`` is the shipped secondary sound.
SOUND_NONE = "none"
SOUND_DING = "ding"


class AlertError(ValueError):
    """A message that can't be an alert; the text says why, for the sender."""


def clean_text(raw: object) -> str:
    """The text as the panel wants it: capitals, single spaces, trimmed."""
    return " ".join(str(raw).upper().split())


def led_safe(rgb: RGB) -> RGB:
    """``rgb`` lifted so it doesn't read as black on an LED panel (scaled up, hue kept)."""
    peak = max(rgb)
    if peak >= 110:
        return rgb
    if peak == 0:
        return (110, 110, 110)
    scale = 110 / peak
    return (
        min(255, round(rgb[0] * scale)),
        min(255, round(rgb[1] * scale)),
        min(255, round(rgb[2] * scale)),
    )


def parse_color(raw: object) -> RGB:
    """``#rrggbb`` (or ``rrggbb``) as an LED-safe colour; raises ``AlertError`` otherwise."""
    text = str(raw).strip().lstrip("#")
    if len(text) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in text):
        raise AlertError(f"colour {raw!r} must look like #rrggbb")
    return led_safe((int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)))


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _number(raw: object, name: str) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise AlertError(f"{name} must be a number")
    return float(raw)


@dataclass(frozen=True, slots=True)
class AlertProfile:
    """The look and sound of one kind of alert."""

    name: str
    icon: str = "info"
    color: RGB = (80, 160, 255)
    seconds: float = SECONDS_DEFAULT
    #: A sound slot (``alert_<name>``, uploaded on the Audio tab), ``ding`` or ``none``.
    sound: str = SOUND_DING
    #: Whether this kind of alert may appear in the night-mode window; off by default.
    night_mode: bool = False


#: Shipped, so the framework is useful before anything is configured. A hand-written
#: ``[[alerts.profiles]]`` row with the same name replaces it.
DEFAULT_PROFILES: tuple[AlertProfile, ...] = (
    AlertProfile("default", "info", (80, 160, 255), 4.0, SOUND_DING),
    AlertProfile("info", "info", (80, 160, 255), 4.0, SOUND_NONE),
    AlertProfile("success", "check", (60, 220, 90), 4.0, SOUND_DING),
    AlertProfile("warning", "warning", (255, 190, 0), 5.0, SOUND_DING),
    AlertProfile("error", "error", (255, 60, 60), 6.0, SOUND_DING),
    AlertProfile("doorbell", "door", (255, 255, 255), 5.0, SOUND_DING),
)


def parse_profiles(raw: object) -> list[AlertProfile]:
    """The ``[[alerts.profiles]]`` rows of the config, forgiving like the rest of the loader: a bad
    row is dropped with a warning (never fatal, never drawn), a repeated name keeps the first."""
    profiles: list[AlertProfile] = []
    if not isinstance(raw, list):
        return profiles
    seen: set[str] = set()
    for row in raw[:PROFILES_MAX]:
        if not isinstance(row, Mapping):
            log.warning("Ignoring alert profile %r: not a table", row)
            continue
        try:
            profile = profile_from_mapping(row)
        except AlertError as exc:
            log.warning("Ignoring alert profile %r: %s", row.get("name"), exc)
            continue
        if profile.name in seen:
            log.warning("Ignoring repeated alert profile %r", profile.name)
            continue
        seen.add(profile.name)
        profiles.append(profile)
    return profiles


def profile_from_mapping(row: Mapping[str, Any]) -> AlertProfile:
    """One profile from a config/admin row; raises ``AlertError`` on the first bad field."""
    name = str(row.get("name", "")).strip().lower()
    if not PROFILE_RE.match(name):
        raise AlertError("name must be 1-20 lowercase letters, digits or underscores")
    icon = str(row.get("icon", "info")).strip().lower()
    if icon not in ICONS and icon != CUSTOM_ICON:
        raise AlertError(f"icon must be one of {', '.join((*ICONS, CUSTOM_ICON))}")
    color = parse_color(row["color"]) if "color" in row else AlertProfile(name).color
    seconds = (
        _clamp(_number(row["seconds"], "seconds"), SECONDS_MIN, SECONDS_MAX)
        if "seconds" in row
        else SECONDS_DEFAULT
    )
    sound = str(row.get("sound", SOUND_DING)).strip().lower() or SOUND_DING
    if sound not in (SOUND_NONE, SOUND_DING) and not PROFILE_RE.match(sound):
        raise AlertError("sound must be none, ding or a sound slot name")
    night = row.get("night_mode", False)
    if not isinstance(night, bool):
        raise AlertError("night_mode must be true or false")
    return AlertProfile(name, icon, color, seconds, sound, night)


def profiles_by_name(
    configured: list[AlertProfile] | tuple[AlertProfile, ...],
) -> dict[str, AlertProfile]:
    """The shipped profiles with the configured ones laid over them (same name replaces)."""
    merged = {p.name: p for p in DEFAULT_PROFILES}
    merged.update({p.name: p for p in configured})
    return merged


@dataclass(frozen=True, slots=True)
class AlertMessage:
    """What a sender asked for, validated; the profile is resolved when it is queued."""

    text: str
    profile: str = DEFAULT_PROFILE
    title: str = ""
    id: str | None = None
    seconds: float | None = None
    ttl_seconds: float = TTL_DEFAULT
    source: str = ""
    icon: str | None = None
    color: RGB | None = None


def decode_payload(payload: bytes | str) -> Mapping[str, Any]:
    """The JSON object in a raw message body; raises ``AlertError`` if it isn't one."""
    raw = payload.encode() if isinstance(payload, str) else bytes(payload)
    if len(raw) > PAYLOAD_MAX_BYTES:
        raise AlertError(f"message is over {PAYLOAD_MAX_BYTES} bytes")
    try:
        decoded = json.loads(raw)
    except (UnicodeDecodeError, ValueError) as exc:
        raise AlertError("message is not valid JSON") from exc
    if not isinstance(decoded, dict):
        raise AlertError("message must be a JSON object")
    return decoded


def _text_field(raw: object, name: str, limit: int, *, required: bool) -> str:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if required:
            raise AlertError(f"{name} is required")
        return ""
    if not isinstance(raw, (str, int, float)) or isinstance(raw, bool):
        raise AlertError(f"{name} must be text")
    text = clean_text(raw)
    if len(text) > limit:
        raise AlertError(f"{name} is over {limit} characters")
    bad = sorted({ch for ch in text if ch not in TEXT_CHARS})
    if bad:
        raise AlertError(
            f"{name} can't use {' '.join(bad)} (letters, digits and . , ' ! & - ? : % / # + only)"
        )
    return text


def parse_message(raw: Mapping[str, Any]) -> AlertMessage:
    """Validate a decoded message; raises ``AlertError`` naming the first bad field.

    Unknown keys are ignored (a sender may be newer than the board). The profile name is only
    checked to be a slug here: whether it exists is decided when the alert is queued, and an unknown
    one falls back to ``default``.
    """
    text = _text_field(raw.get("text"), "text", TEXT_MAX, required=True)
    title = _text_field(raw.get("title"), "title", TITLE_MAX, required=False)
    profile = str(raw.get("profile", DEFAULT_PROFILE)).strip().lower() or DEFAULT_PROFILE
    if not PROFILE_RE.match(profile):
        raise AlertError("profile must be 1-20 lowercase letters, digits or underscores")
    ident = raw.get("id")
    if ident is not None:
        ident = str(ident)
        if len(ident) > ID_MAX or not ID_RE.match(ident):
            raise AlertError(f"id must be up to {ID_MAX} letters, digits or . _ : -")
    seconds = None
    if raw.get("seconds") is not None:
        seconds = _clamp(_number(raw["seconds"], "seconds"), SECONDS_MIN, SECONDS_MAX)
    ttl = TTL_DEFAULT
    if raw.get("ttl_seconds") is not None:
        ttl = _clamp(_number(raw["ttl_seconds"], "ttl_seconds"), TTL_MIN, TTL_MAX)
    icon = None
    if raw.get("icon") is not None:
        icon = str(raw["icon"]).strip().lower()
        if icon not in ICONS:
            raise AlertError(f"icon must be one of {', '.join(ICONS)}")
    colour = parse_color(raw["color"]) if raw.get("color") is not None else None
    source = str(raw.get("source", ""))[:ID_MAX]
    return AlertMessage(text, profile, title, ident, seconds, ttl, source, icon, colour)


# -- the timeline of one alert -----------------------------------------------------------------


def _ease(t: float) -> float:
    t = _clamp(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def total_seconds(seconds: float) -> float:
    """How long an alert lives: slide in, hold, slide out."""
    return SLIDE_SECONDS * 2 + seconds


def shown_fraction(age: float, seconds: float) -> float:
    """How far the alert is onto the panel at ``age``: 0 not yet / gone, 1 settled."""
    if age < 0:
        return 0.0
    if age < SLIDE_SECONDS:
        return _ease(age / SLIDE_SECONDS)
    leave = SLIDE_SECONDS + seconds
    if age < leave:
        return 1.0
    return 1.0 - _ease((age - leave) / SLIDE_SECONDS)


def is_sliding(age: float, seconds: float) -> bool:
    """True while the alert moves (so the loop runs fast); the hold is still."""
    return 0 <= age < SLIDE_SECONDS or SLIDE_SECONDS + seconds <= age < total_seconds(seconds)


@dataclass(frozen=True, slots=True)
class Alert:
    """A message resolved against its profile: what the overlay draws and the sound names."""

    uid: int
    id: str | None
    profile: str
    icon: str
    color: RGB
    title: str
    text: str
    seconds: float
    sound: str
    night_mode: bool
    #: Monotonic time after which, if it still hasn't been shown, it is dropped.
    expires_at: float
    source: str = ""


@dataclass(slots=True)
class Showing:
    """The alert on screen: when it started and how it presents (``band`` over a live game,
    ``card`` over anything else, decided once at the start)."""

    alert: Alert
    started: float
    presentation: str

    def age(self, now: float) -> float:
        return now - self.started


class RateLimiter:
    """At most ``limit`` events per ``window`` seconds (a sliding window), time injected."""

    def __init__(self, limit: int = RATE_LIMIT, window: float = RATE_WINDOW_SECONDS) -> None:
        self.limit = limit
        self.window = window
        self._stamps: deque[float] = deque()

    def allow(self, now: float) -> bool:
        while self._stamps and now - self._stamps[0] >= self.window:
            self._stamps.popleft()
        if len(self._stamps) >= self.limit:
            return False
        self._stamps.append(now)
        return True


@dataclass(slots=True)
class AlertManager:
    """The queue. One alert shows at a time; the rest wait, in order, up to ``QUEUE_CAP``."""

    monotonic: Callable[[], float]
    profiles: dict[str, AlertProfile] = field(default_factory=lambda: profiles_by_name(()))
    showing: Showing | None = None
    queue: list[Alert] = field(default_factory=list)
    _next_uid: int = 1
    _started: list[Alert] = field(default_factory=list)
    #: Alerts dropped unseen (expired, night mode, queue overflow), for the status card.
    dropped: int = 0

    @staticmethod
    def _icon_of(profile: AlertProfile) -> str:
        """A custom icon is looked up by the profile's name when it is drawn."""
        if profile.icon == CUSTOM_ICON:
            return f"{alert_icon_store.PREFIX}{profile.name}"
        return profile.icon

    def resolve(self, message: AlertMessage) -> Alert:
        """``message`` against its profile (unknown: ``default``, logged) and the clock."""
        profile = self.profiles.get(message.profile)
        if profile is None:
            log.warning("Unknown alert profile %r: using %r", message.profile, DEFAULT_PROFILE)
            profile = self.profiles.get(DEFAULT_PROFILE) or DEFAULT_PROFILES[0]
        uid = self._next_uid
        self._next_uid += 1
        return Alert(
            uid=uid,
            id=message.id,
            profile=profile.name,
            icon=message.icon or self._icon_of(profile),
            color=message.color or profile.color,
            title=message.title,
            text=message.text,
            seconds=message.seconds if message.seconds is not None else profile.seconds,
            sound=profile.sound,
            night_mode=profile.night_mode,
            expires_at=self.monotonic() + message.ttl_seconds,
            source=message.source,
        )

    def submit(self, message: AlertMessage) -> Alert:
        """Queue ``message``. The same ``id`` replaces its earlier self (queued: in place;
        showing: restarted with the new words). Past ``QUEUE_CAP`` the oldest waiting alert goes."""
        alert = self.resolve(message)
        if alert.id is not None:
            if self.showing is not None and self.showing.alert.id == alert.id:
                self.showing = Showing(alert, self.monotonic(), self.showing.presentation)
                self._started.append(alert)
                return alert
            for index, waiting in enumerate(self.queue):
                if waiting.id == alert.id:
                    self.queue[index] = alert
                    return alert
        self.queue.append(alert)
        while len(self.queue) > QUEUE_CAP:
            self.queue.pop(0)
            self.dropped += 1
        return alert

    def dismiss(self, ident: str | None = None) -> Alert | None:
        """End an alert now. With no ``ident``, the one showing; with one, the showing alert if it
        matches, else every waiting alert with that id. Returns the showing alert it ended."""
        ended = None
        if self.showing is not None and (ident is None or self.showing.alert.id == ident):
            ended = self.showing.alert
            self.showing = None
        elif ident is not None:
            self.queue = [a for a in self.queue if a.id != ident]
        return ended

    def clear(self) -> None:
        """Forget everything (the feature was switched off)."""
        self.showing = None
        self.queue.clear()

    def advance(self, *, can_show: bool, live_game: bool, night: bool) -> Showing | None:
        """Move the queue on to now and return what is showing (or ``None``).

        ``can_show``: the scene on screen allows an overlay (not a goal, QR code...); a waiting
        alert simply waits, its ``ttl`` running. ``live_game``: a live game is on screen, so a new
        alert presents as the band over it, else as the full-screen card. ``night``: the night-mode
        window is dimming the board; waiting alerts of profiles that don't opt in are dropped.
        """
        now = self.monotonic()
        kept = []
        for waiting in self.queue:
            if now >= waiting.expires_at or (night and not waiting.night_mode):
                self.dropped += 1
            else:
                kept.append(waiting)
        self.queue = kept
        showing = self.showing
        if showing is not None and showing.age(now) >= total_seconds(showing.alert.seconds):
            showing = self.showing = None
        if showing is None and can_show and self.queue:
            alert = self.queue.pop(0)
            showing = self.showing = Showing(alert, now, CARD if not live_game else BAND)
            self._started.append(alert)
        return showing

    def pop_started(self) -> list[Alert]:
        """The alerts that began showing since the last call (the app starts their sounds)."""
        started, self._started = self._started, []
        return started
