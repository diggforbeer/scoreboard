"""Runtime configuration.

The deployed image reads its settings from a TOML file on the FAT boot
partition (``/boot/firmware/scoreboard.toml``) so that it can be edited from
any machine after the card has been flashed -- no SSH, no keyboard.
"""

from __future__ import annotations

import logging
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from datetime import datetime, time
from pathlib import Path
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import tomlkit

from .alerts import AlertProfile, parse_profiles
from .display.holiday import DEFAULT_THEMES, HOLIDAY_NAMES
from .display.teams import TEAM_COLORS
from .events import EventSettings
from .football.teams import COLLEGE_SLOTS, NIGHT_SLOTS, is_slot_entry
from .football.teams import is_nfl_team as football_team_exists
from .important_dates import ImportantDate, parse_dates
from .stocks import (
    REFRESH_DEFAULT,
    REFRESH_MAX,
    REFRESH_MIN,
    SPEED_DEFAULT,
    SPEED_MAX,
    SPEED_MIN,
    clamp,
    parse_symbols,
)

log = logging.getLogger(__name__)

#: Nashville's zone, used whenever a configured timezone can't be resolved
#: and there is no previous value worth keeping instead (boot, --dump).
DEFAULT_TIMEZONE = "America/Chicago"


def resolve_timezone(name: str, fallback: ZoneInfo | None = None) -> ZoneInfo:
    """``ZoneInfo`` for ``name``, degrading instead of raising on a bad value.

    A typo in ``scoreboard.toml``'s ``timezone`` (e.g. "America/Chicagoo")
    must not crash the board -- see CLAUDE.md's config-conventions section
    and #80. On an unknown zone, this logs a warning and returns
    ``fallback`` if one was given (the currently running zone, so a bad
    live-reload keeps the board on whatever already worked) or else
    ``DEFAULT_TIMEZONE`` (boot and ``--dump`` have no previous value to
    keep).
    """
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        result = fallback if fallback is not None else ZoneInfo(DEFAULT_TIMEZONE)
        log.warning("Unknown timezone %r; using %s", name, result.key)
        return result


class ConfigWriteError(Exception):
    """Raised when Settings.save() cannot read or write the config file.

    Deliberately not swallowed: a save that silently didn't happen (boot
    partition full or read-only) needs to surface to whoever is editing the
    config, not vanish (#51).
    """


DEFAULT_CONFIG_PATHS = (
    Path("/boot/firmware/scoreboard.toml"),
    Path("/boot/scoreboard.toml"),
    Path("/etc/scoreboard/scoreboard.toml"),
)

#: Floor for any configurable polling/rotation interval. A `0` or negative
#: value (a typo in a hand-edited boot TOML) would make the matching
#: `now >= next_*` check in app.py's run loop non-advancing -- e.g. hitting
#: the scores endpoint every FRAME_INTERVAL (0.5s) instead of the intended
#: poll_seconds, defeating the whole point of a poll interval (#64).
MIN_INTERVAL_SECONDS = 1.0

#: Bounds for scoreboard.goal_flash_seconds (#338). Below 4s the favourite's
#: goal light is cut off before its team name lands (the build-up takes 3s,
#: display/goal_light.py's BUILD_SECONDS); above 15s it only repeats its pulse
#: while the live score and the scorer screen wait behind it.
GOAL_FLASH_MIN_SECONDS = 4.0
GOAL_FLASH_MAX_SECONDS = 15.0


def _clamp_interval(section: str, name: str, value: float) -> float:
    if value < MIN_INTERVAL_SECONDS:
        log.warning(
            "%s.%s (%s) is below the floor of %s seconds; using %s",
            section,
            name,
            value,
            MIN_INTERVAL_SECONDS,
            MIN_INTERVAL_SECONDS,
        )
        return MIN_INTERVAL_SECONDS
    return value


@dataclass(slots=True)
class PanelConfig:
    """Geometry and electrical settings for the HUB75 chain.

    Defaults describe two 64x32 panels daisy-chained into one 128x32
    display through a HUB75 adapter wired to the driver's "regular" pinout.
    Pixel pitch does not affect the driver; it is recorded so physical
    dimensions can be derived rather than remembered.
    """

    rows: int = 32
    cols: int = 64
    chain_length: int = 2
    parallel: int = 1
    pitch_mm: float = 2.5
    hardware_mapping: str = "regular"
    #: rpi-rgb-led-matrix's --led-rgb-sequence equivalent: the order the
    #: three colour wires are actually driven in. Verified live (2026-09-25)
    #: on the project's own reference panel (and the P2.5 panels this
    #: project is built for): with the library's "RGB", yellow rendered pink
    #: and blue rendered green -- both symptoms of a G/B swap -- and "RBG"
    #: fixed it, so "RBG" is the default. A panel wired the driver's way
    #: sets "RGB" in scoreboard.toml (or on the admin page's Panel card).
    rgb_sequence: str = "RBG"
    gpio_slowdown: int = 4
    pwm_bits: int = 11
    pwm_lsb_nanoseconds: int = 130
    #: Static brightness, and the fallback used whenever auto_brightness is
    #: off or the ambient sensor (#44) isn't answering.
    brightness: int = 60
    limit_refresh_rate_hz: int = 0
    disable_hardware_pulsing: bool = False
    #: rpi-rgb-led-matrix's --led-pixel-mapper equivalent, e.g. "U-mapper"
    #: to fold two panels chained end-to-end into a stacked 64x64 display,
    #: or "Rotate:180" / "Mirror:H" for a panel mounted flipped. Chain
    #: several with ";", e.g. "U-mapper;Rotate:90". Empty means none.
    pixel_mapper: str = ""

    #: Dim/brighten the panel from a BH1750 ambient light sensor on the I2C
    #: bus instead of a fixed `brightness`. Off by default: not every board
    #: has the sensor wired up, and `LightSensor` degrades to `brightness`
    #: on its own if this is on but nothing answers, so there's no harm in
    #: leaving it on for a board without the sensor -- it's just extra I2C
    #: probing for nothing.
    auto_brightness: bool = False
    min_brightness: int = 10
    max_brightness: int = 100
    #: How often the sensor is sampled and brightness re-applied. Smoothed
    #: on top of this (see ScoreboardApp.refresh_brightness) so this can be
    #: fairly frequent without the panel visibly flickering.
    brightness_poll_seconds: float = 5.0

    def __post_init__(self) -> None:
        self.brightness = max(1, min(100, self.brightness))
        self.min_brightness = max(1, min(100, self.min_brightness))
        self.max_brightness = max(1, min(100, self.max_brightness))
        if self.min_brightness > self.max_brightness:
            log.warning(
                "panel.min_brightness (%d) > max_brightness (%d); swapping",
                self.min_brightness,
                self.max_brightness,
            )
            self.min_brightness, self.max_brightness = self.max_brightness, self.min_brightness
        self.brightness_poll_seconds = _clamp_interval(
            "panel", "brightness_poll_seconds", self.brightness_poll_seconds
        )

    @property
    def width(self) -> int:
        return self.cols * self.chain_length

    @property
    def height(self) -> int:
        return self.rows * self.parallel

    @property
    def physical_mm(self) -> tuple[float, float]:
        """(width, height) of the assembled display in millimetres."""
        return (self.width * self.pitch_mm, self.height * self.pitch_mm)


#: The hardware_mapping values this project actually documents in the boot
#: template/README -- not the full ~7-name set the underlying
#: rpi-rgb-led-matrix driver technically accepts, most of which target
#: hardware this project doesn't. Shared by admin_server.py's Panel picker
#: and setup_server.py's AP-setup display check (#172) so the two pages
#: can't drift out of sync with each other.
PANEL_HARDWARE_MAPPING_CHOICES = ("regular", "adafruit-hat", "adafruit-hat-pwm")

#: What each of those is in words a hobbyist recognises from the board in
#: their hand -- the driver's names mean nothing until you already know
#: them (#172). Matches the boot template's own hardware_mapping comment.
PANEL_HARDWARE_MAPPING_LABELS = {
    "regular": "Standard HUB75 adapter (Seengreat, XICOOLEE, WatangTech)",
    "adafruit-hat": "Adafruit RGB Matrix Bonnet or HAT",
    "adafruit-hat-pwm": "Adafruit Bonnet or HAT with the GPIO4-GPIO18 solder mod",
}


def next_hardware_mapping(current: str) -> str:
    """The next candidate after ``current`` in ``PANEL_HARDWARE_MAPPING_CHOICES``, cycling.

    Used by the AP-setup page's display check (#172) to try one candidate
    at a time on "no, try the next option". A ``current`` outside the 3
    documented choices (a hand-edited value from the fuller driver-supported
    set) starts back at the first candidate rather than raising -- same
    typo-tolerant, never-fatal convention as the rest of this module.
    """
    try:
        index = PANEL_HARDWARE_MAPPING_CHOICES.index(current)
    except ValueError:
        index = -1
    return PANEL_HARDWARE_MAPPING_CHOICES[(index + 1) % len(PANEL_HARDWARE_MAPPING_CHOICES)]


@dataclass(slots=True)
class ScoreboardConfig:
    """Behaviour of the scoreboard itself."""

    timezone: str = DEFAULT_TIMEZONE
    rotate_seconds: float = 8.0
    poll_seconds: float = 60.0
    live_poll_seconds: float = 15.0
    #: Poll cadence while a game is in a shootout (#259): shots land every
    #: 20-30 s, so a few seconds keeps the grid current.
    shootout_poll_seconds: float = 5.0
    show_clock_when_idle: bool = True
    prefer_favourite: bool = True
    show_logos: bool = True
    logo_variant: str = "dark"
    #: How long a goal celebration screen stays up before returning to the
    #: normal game scene. Clamped to GOAL_FLASH_MIN/MAX_SECONDS (#338).
    goal_flash_seconds: float = 6.0
    #: How long the scorer/assist detail screen (#122 phase 2) stays up once
    #: it fires. Longer than goal_flash_seconds by default: there is
    #: meaningfully more to read (name, season totals, assist(s)) than the
    #: "GOAL" + score flash.
    goal_detail_seconds: float = 8.0
    #: How long the three-stars screen (#156) stays up once the favourite's
    #: game is final and the hockey has named its stars, before the normal
    #: held-final scoreboard takes over for the rest of final_hold_minutes.
    three_stars_seconds: float = 8.0
    #: Seconds to hold the whole board behind the hockey API (#301). The API
    #: runs 30-60 s ahead of the TV broadcast; this lines the score, horn,
    #: goal screen and the rest up with it. 0 = no delay.
    broadcast_delay_seconds: float = 0.0
    #: Inside this many hours of puck drop the preview becomes a countdown.
    countdown_hours: float = 2.0
    #: How long a finished favourite game stays up before the next preview.
    final_hold_minutes: float = 30.0
    #: Show the favourite's conference playoff picture, interleaved with the
    #: preview/countdown screen, once their season has actually started.
    show_standings: bool = True
    #: Cycle the idle clock into the favourite rotation's countdown/preview
    #: (and standings, if shown) alternation whenever the favourite isn't
    #: live -- separate from show_clock_when_idle, which only covers "no
    #: games left to preview at all". Off by default: existing installs get
    #: the same rotation they always had unless they opt in.
    show_clock_between_games: bool = False
    #: With no favourite scene up, cycle today's games as pages of the
    #: several-at-once scores grid instead of one full game at a time
    #: (#269). Off by default: existing installs keep the one-game cycle.
    scores_grid: bool = False

    def __post_init__(self) -> None:
        self.logo_variant = self.logo_variant.strip().lower() or "dark"
        self.poll_seconds = _clamp_interval("scoreboard", "poll_seconds", self.poll_seconds)
        self.live_poll_seconds = _clamp_interval(
            "scoreboard", "live_poll_seconds", self.live_poll_seconds
        )
        self.shootout_poll_seconds = _clamp_interval(
            "scoreboard", "shootout_poll_seconds", self.shootout_poll_seconds
        )
        self.rotate_seconds = _clamp_interval("scoreboard", "rotate_seconds", self.rotate_seconds)
        flash = min(max(self.goal_flash_seconds, GOAL_FLASH_MIN_SECONDS), GOAL_FLASH_MAX_SECONDS)
        if flash != self.goal_flash_seconds:
            log.warning(
                "scoreboard.goal_flash_seconds (%s) is outside %s-%s seconds; using %s",
                self.goal_flash_seconds,
                GOAL_FLASH_MIN_SECONDS,
                GOAL_FLASH_MAX_SECONDS,
                flash,
            )
            self.goal_flash_seconds = flash


#: The only screens ``_rotate_idle_scenes`` (app.py) knows how to show.
#: "countdown_preview" auto-switches between countdown/preview based on
#: countdown_hours, same as always -- which one shows isn't a user choice,
#: so it isn't split into two separately configurable screens (#150).
#: "matchup" (#157), "top_west"/"top_east" (#200), "division" (#296), "wildcard" (#298),
#: "leaders" (#201) and "holiday" (#243, the active holiday's own screen) and "scores_grid" (#269,
#: today's games several to a frame) and "address" (#293, how to reach the admin
#: page) and "dates" (#524, the owner's birthdays and anniversaries) and "stocks" (the ticker
#: strip) and "tiles" (#661, readouts sent over MQTT) are opt-in only: never part of
#: the derived default list.
VALID_ROTATION_SCREENS = (
    "countdown_preview",
    "standings",
    "clock",
    "matchup",
    "top_west",
    "top_east",
    "division",
    "wildcard",
    "leaders",
    "holiday",
    "scores_grid",
    "address",
    "dates",
    "stocks",
    "tiles",
    "fb_preview",
    "fb_standings",
    "fb_week",
    "fb_schedule",
    "cfb_preview",
    "cfb_ap",
    "cfb_cfp",
    "cfb_conference",
    "cfb_week",
    "cfb_schedule",
    "cfb_scores",
    "cfb_bowls",
    "cfb_rivalries",
)

#: Rotation screen names a release renamed: still accepted in a saved config, mapped to the
#: current name at load (the admin page names the screen after what it shows, #269 follow-up).
ROTATION_SCREEN_ALIASES = {"scores": "scores_grid"}

#: The football screens the one idle rotation (``[[rotation]]``) can list (#422, epic #470).
#: ``fb_bye``, ``fb_countdown`` and ``fb_final`` are not here on purpose: the board adds them itself
#: when they apply (a bye week, the kickoff window, the hold after a game).
FOOTBALL_SCREENS = ("fb_preview", "fb_standings", "fb_week", "fb_schedule")
#: The college football screens the same list can hold (#579): their own names, because the NFL's
#: ``fb_*`` rows belong to the NFL (``screen_sport``) and the idle alternation gives college a
#: segment of its own. Which of them are drawn is up to ``football/idle_screens.py``: a name with
#: nothing registered (the screens arrive with #551-#556) is skipped, never shown blank.
COLLEGE_SCREENS = (
    "cfb_preview",
    "cfb_ap",
    "cfb_cfp",
    "cfb_conference",
    "cfb_week",
    "cfb_schedule",
    "cfb_scores",
    "cfb_bowls",
    "cfb_rivalries",
)
#: Football's screens plus the clock, which both sports draw: what football's default rotation is
#: made of.
FOOTBALL_ROTATION_SCREENS = (*FOOTBALL_SCREENS, "clock")


#: Screens that belong to no sport (see ``screen_sport``).
SHARED_SCREENS = ("clock", "dates", "stocks", "tiles")


def screen_sport(screen: str) -> str:
    """Which sport shows a rotation screen: ``football``, ``college``, ``hockey``, or ``shared``
    (the clock and the owner's important dates, which any sport draws and which take the sport of
    the rows around them)."""
    if screen in FOOTBALL_SCREENS:
        return "football"
    if screen in COLLEGE_SCREENS:
        return "college"
    return "shared" if screen in SHARED_SCREENS else "hockey"


#: The in-game screen lengths (#445): name -> (default, lowest, highest) seconds. The defaults are
#: the proposed values in ``football_screen.md`` and the ranges are ``football.director.Timings``'s
#: own; a test keeps the two in step. Each is the ``[football]`` key ``<name>_seconds``.
FOOTBALL_TIMING_RANGES: dict[str, tuple[float, float, float]] = {
    "play": (3.0, 1.0, 8.0),
    "playtext": (5.0, 2.0, 30.0),
    "score": (6.0, 4.0, 15.0),
    "score_detail": (8.0, 3.0, 20.0),
    "quick": (4.0, 2.0, 10.0),
    "fg_miss": (3.0, 2.0, 10.0),
    "turnover": (4.0, 2.0, 10.0),
    "reversal": (5.0, 3.0, 15.0),
    "cointoss": (6.0, 4.0, 12.0),
    "stats": (12.0, 3.0, 40.0),
    "redzone": (6.0, 3.0, 15.0),
}
#: What football's part of the idle rotation is when ``[[rotation]]`` is absent or empty (decided).
DEFAULT_FOOTBALL_ROTATION: tuple[tuple[str, float], ...] = (
    ("fb_preview", 8.0),
    ("fb_standings", 8.0),
    ("fb_week", 10.0),
    ("fb_schedule", 8.0),
    ("clock", 6.0),
)
#: What college's part of the idle rotation is when ``[[rotation]]`` is absent or empty (#579): the
#: next game, the AP Top 25, the conference table, the week's games, the schedule, the bowl
#: schedule (skipped outside bowl season), the rivalry games (rivalry week and Army-Navy's weekend
#: only), the clock. The CFP rankings and the scores grid are opt-in, like the other grids. A name
#: whose screen is not built yet is skipped, so each screen joins the default by arriving.
DEFAULT_COLLEGE_ROTATION: tuple[tuple[str, float], ...] = (
    ("cfb_preview", 8.0),
    ("cfb_ap", 8.0),
    ("cfb_conference", 8.0),
    ("cfb_week", 10.0),
    ("cfb_schedule", 8.0),
    ("cfb_bowls", 8.0),
    ("cfb_rivalries", 8.0),
    ("clock", 6.0),
)


@dataclass(slots=True)
class RotationEntry:
    """One slot in the configurable idle rotation (#150), parsed from a ``[[rotation]]`` table.

    Only ever constructed by ``_parse_rotation`` with an already-validated
    ``screen``/``seconds`` pair -- invalid entries (unknown screen,
    non-positive seconds) are dropped there and never reach this type.
    """

    screen: str
    seconds: float


def _parse_rotation(
    raw: list[Any],
    valid: tuple[str, ...] | None = None,
    label: str = "[[rotation]]",
) -> list[RotationEntry]:
    """Parse ``[[rotation]]`` (an array of tables), dropping invalid entries.

    ``valid`` and ``label`` let a caller use the same rules with its own screen names.

    Per #150's decision 3, an invalid entry is never displayed on the panel
    but is not fatal either -- logged as a warning and skipped, same
    typo-tolerant convention as every other config value in this module.
    """
    valid = VALID_ROTATION_SCREENS if valid is None else valid
    entries: list[RotationEntry] = []
    for item in raw:
        if isinstance(item, RotationEntry):
            entries.append(item)
            continue
        if not isinstance(item, dict):
            log.warning("Ignoring %s entry that isn't a table: %r", label, item)
            continue
        screen = str(item.get("screen", "")).strip().lower()
        screen = ROTATION_SCREEN_ALIASES.get(screen, screen)
        if screen not in valid:
            log.warning(
                "Ignoring %s entry with unknown screen %r (must be one of %s)",
                label,
                item.get("screen"),
                ", ".join(valid),
            )
            continue
        seconds = item.get("seconds")
        try:
            seconds_value = float(seconds)
        except (TypeError, ValueError):
            log.warning("Ignoring %s entry %r with non-numeric seconds %r", label, screen, seconds)
            continue
        if seconds_value <= 0:
            log.warning(
                "Ignoring %s entry %r with non-positive seconds %r", label, screen, seconds_value
            )
            continue
        entries.append(RotationEntry(screen=screen, seconds=seconds_value))
    return entries


@dataclass(slots=True)
class StocksConfig:
    """The stock ticker idle screen (``stocks.py``): up to five symbols, Yahoo's spelling."""

    symbols: list[str] = field(default_factory=list)
    #: Seconds between quote refreshes.
    refresh_seconds: float = REFRESH_DEFAULT
    #: How fast the strip scrolls, in pixels per second.
    speed: float = SPEED_DEFAULT

    def __post_init__(self) -> None:
        self.symbols = parse_symbols(self.symbols)
        self.refresh_seconds = clamp(
            self.refresh_seconds, REFRESH_MIN, REFRESH_MAX, REFRESH_DEFAULT
        )
        self.speed = clamp(self.speed, SPEED_MIN, SPEED_MAX, SPEED_DEFAULT)


@dataclass(slots=True)
class AlertsConfig:
    """Alert pop-ins (``alerts.py``, epic #654): the switch and the owner's own profiles.

    ``profiles`` are the ``[[alerts.profiles]]`` rows, laid over the shipped ones by name
    (``alerts.profiles_by_name``); a bad row is dropped with a warning, never fatal.
    """

    enabled: bool = True
    profiles: list[AlertProfile] = field(default_factory=list)


@dataclass(slots=True)
class MqttConfig:
    """The broker link (``mqtt_bridge.py``, #656). No ``host`` means the feature is off."""

    enabled: bool = True
    host: str = ""
    port: int = 1883
    username: str = ""
    password: str = ""
    tls: bool = False
    #: Home Assistant's discovery prefix (#659).
    discovery_prefix: str = "homeassistant"
    #: Publish the discovery config (the board appears as a device in Home Assistant).
    discovery: bool = True
    #: Overrides ``scoreboard/<hostname>`` as the base of every topic.
    base_topic: str = ""

    def __post_init__(self) -> None:
        self.host = str(self.host).strip()
        try:
            port = int(self.port)
        except (TypeError, ValueError):
            port = 0
        if not 1 <= port <= 65535:
            log.warning("[mqtt] port %r is not 1-65535; using 1883", self.port)
            port = 1883
        self.port = port


@dataclass(slots=True)
class IntegrationsConfig(EventSettings):
    """``[integrations]`` (#658): which outbound events the board sends over MQTT."""


@dataclass(slots=True)
class AudioConfig:
    """Goal horn playback. See ``audio.GoalHornPlayer``."""

    enabled: bool = True
    #: ALSA device name, e.g. "plughw:1,0". Empty uses aplay's default.
    device: str = ""
    #: Override the search directory for horn WAVs. Empty uses the built-in
    #: search path (SCOREBOARD_HORN_DIR env var, then the shipped assets).
    horn_dir: str = ""
    #: 0-100, applied via the ALSA mixer (GoalHornPlayer.apply_volume) --
    #: not a per-play gain on the WAV itself. 100 leaves the mixer at
    #: whatever it already was rather than assuming a "correct" starting
    #: level, matching every other 0-100 field in this project
    #: (PanelConfig.max_brightness, NightModeConfig.dim_brightness's own
    #: upper end).
    volume: int = 100
    #: The secondary sound (#311, #612): played when a followed (lower-ranked) team scores in a
    #: live game. On by default: it does nothing without a second ranked team.
    ding: bool = True
    #: The "wah wah" (#307): played when the lead team's opponent scores in a live game, in any
    #: sport. Its own sound, apart from the ding, so a goal against you sounds different.
    wah_wah: bool = True

    def __post_init__(self) -> None:
        self.volume = max(0, min(100, self.volume))


@dataclass(slots=True)
class StatusServerConfig:
    """Read-only web status page for headless debugging (#48).

    On by default: the board is headless by design, so this is the main way
    to check on it without SSH-ing in, and it's the only way at all until a
    phone has a captive-portal setup flow to reach it (#116). No auth: it
    binds the local network only, for a device already trusted there -- do
    not port-forward it to the internet.
    """

    enabled: bool = True
    #: 80, so ``http://<name>.local`` is the whole address (#292). The WiFi
    #: setup page needs 80 too while the AP is up; the admin page steps back
    #: to ``alias_port`` for that time (ScoreboardApp._sync_setup_server).
    port: int = 80
    #: Second listener so existing ``:8080`` bookmarks keep working; 0 = off,
    #: and ignored when it equals ``port``.
    alias_port: int = 8080
    #: Owner-chosen mDNS name (``kitchen-scoreboard`` -> kitchen-scoreboard.local).
    #: Empty keeps the name scoreboard-provision derived from the MAC. An
    #: invalid label is ignored, never fatal.
    hostname: str = ""
    #: Also answer to plain ``scoreboard.local`` when no other board has it.
    local_alias: bool = True


@dataclass(slots=True)
class WifiSetupConfig:
    """The WiFi setup page served while the board's own first-boot AP is up (#132).

    On by default: while ``scoreboard-setup-ap`` (#131) has the AP up,
    this is the only way for a phone connected to it to actually choose a
    network -- reachability alone (#141's QR code) doesn't collect
    credentials. Port 80, not ``status.port``'s 8080: captive-portal probes
    (Apple/Android/Windows) hit the well-known plain-HTTP port, and
    dnsmasq's wildcard DNS only gets them as far as this board's IP -- the
    port still has to be the one they actually ask for. scoreboard.service
    already runs as root, so binding it needs no extra capability.
    """

    enabled: bool = True
    port: int = 80


def _non_negative(value: Any, name: str) -> float:
    """A number of seconds that may be 0 (off); anything else is 0 with a warning."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        log.warning("Ignoring non-numeric %s %r", name, value)
        return 0.0
    if number < 0:
        log.warning("Ignoring negative %s %r", name, value)
        return 0.0
    return number


def _positive_minutes(value: Any, default: float, name: str) -> float:
    """A positive number of minutes, else ``default`` with a warning (a typo never stops a boot)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        log.warning("Ignoring non-numeric %s %r", name, value)
        return default
    if number <= 0:
        log.warning("Ignoring non-positive %s %r", name, value)
        return default
    return number


#: How long the upset alert stays up: long enough to read, short enough not to hide a live game.
UPSET_SECONDS_MIN = 4.0
#: The playoff cut on the college CFP rankings screen (#585): teams in the field, so the line sits
#: after this rank. 12 is the 12-team playoff; the bounds leave room for a change of format.
CFP_FIELD_DEFAULT = 12
CFP_FIELD_MIN = 4
CFP_FIELD_MAX = 16
UPSET_SECONDS_MAX = 15.0
#: The polls ``football.college_poll`` can name: the AP, the AFCA Coaches Poll, the committee.
COLLEGE_POLL_CHOICES = ("ap", "usa", "cfp")
#: The default is the committee's, which is the AP's until the committee publishes (about week 10):
#: ``Polls.chosen`` falls back to the AP, so early in the season this *is* the AP, and from the
#: committee's first release the rank numbers follow the poll that decides the playoff (owner's
#: call, 2026-11-22, after the AP left South Carolina unranked in a game ESPN called #21).
COLLEGE_POLL_DEFAULT = "cfp"
#: Which games the opt-in college scores grid (``cfb_scores``, #556) lists: every game on the
#: slate, or only those with a team in the chosen poll. Either way ranked games come first.
COLLEGE_SCORES_CHOICES = ("all", "ranked")


@dataclass(slots=True)
class FootballConfig:
    """Football mode's settings: the idle rotation, the screen lengths and the screen toggles.

    Which teams the board follows is not here: the ranked ``[[teams]]`` list holds both sports'
    teams (epic #470) and the priority layer decides the favourite, the followed teams and the
    horn team, which the football code reads through ``priority.TeamView``.
    """

    #: How long the favourite's final stays up before the idle rotation resumes (decided: 60).
    final_hold_minutes: float = 60.0
    #: The kickoff window: how long before kickoff the favourite's game shows its countdown.
    countdown_minutes: float = 60.0
    #: The screens the board adds by itself (#443): each can be turned off.
    #: Seconds each page of a paged screen (the standings, the week grid) shows (#444). 0 keeps the
    #: old behaviour: the pages split the rotation row's seconds between them.
    page_seconds: float = 0.0
    #: How long each in-game stage stays up (#445); out-of-range values are held to the range.
    play_seconds: float = 3.0
    playtext_seconds: float = 5.0
    score_seconds: float = 6.0
    score_detail_seconds: float = 8.0
    quick_seconds: float = 4.0
    fg_miss_seconds: float = 3.0
    turnover_seconds: float = 4.0
    reversal_seconds: float = 5.0
    cointoss_seconds: float = 6.0
    stats_seconds: float = 12.0
    redzone_seconds: float = 6.0
    show_countdown: bool = True
    show_bye: bool = True
    show_final: bool = True
    #: The red zone alert over the idle screens (see ``football/redzone.py``).
    show_redzone: bool = True
    #: Which college poll means "ranked": ``ap`` (default), ``usa`` (Coaches) or ``cfp`` (the
    #: committee's, which falls back to the AP until it publishes). The rank badges and the upset
    #: alert read this one setting (#546).
    college_poll: str = COLLEGE_POLL_DEFAULT
    #: The college scores grid's filter (``all`` games or the ``ranked`` ones, #556).
    college_scores: str = "all"
    #: The upset alert (#557): a ranked college team losing to a lower-ranked or unranked one, from
    #: halftime on, and an upset final. Only when a team in the ranked list is one of the two (the
    #: one being upset or the one pulling the upset, #588, #599). Silent.
    #: ``upset_min_gap`` is how many places lower the leader must be ranked (1: any lower-ranked
    #: team and every unranked one).
    upset_alert: bool = True
    upset_seconds: float = 8.0
    upset_min_gap: int = 1
    #: The line on the CFP rankings screen after this many teams (#585).
    cfp_field: int = CFP_FIELD_DEFAULT
    #: The national champion screen after the title game and the trophy on its preview (#641). The
    #: lead team's sound plays only when it wins; anyone else's title is silent.
    champion_screen: bool = True

    def __post_init__(self) -> None:
        self.upset_alert = bool(self.upset_alert)
        self.champion_screen = bool(self.champion_screen)
        try:
            seconds = float(self.upset_seconds)
        except (TypeError, ValueError):
            log.warning("Ignoring non-numeric football.upset_seconds %r", self.upset_seconds)
            seconds = 8.0
        self.upset_seconds = max(UPSET_SECONDS_MIN, min(UPSET_SECONDS_MAX, seconds))
        try:
            gap = int(self.upset_min_gap)
        except (TypeError, ValueError):
            log.warning("Ignoring non-integer football.upset_min_gap %r", self.upset_min_gap)
            gap = 1
        self.upset_min_gap = max(1, min(25, gap))
        try:
            field_size = int(self.cfp_field)
        except (TypeError, ValueError):
            log.warning("Ignoring non-integer football.cfp_field %r", self.cfp_field)
            field_size = CFP_FIELD_DEFAULT
        self.cfp_field = max(CFP_FIELD_MIN, min(CFP_FIELD_MAX, field_size))
        poll = str(self.college_poll).strip().lower()
        if poll not in COLLEGE_POLL_CHOICES:
            log.warning("Ignoring unknown football.college_poll %r", self.college_poll)
            poll = COLLEGE_POLL_DEFAULT
        self.college_poll = poll
        scores = str(self.college_scores).strip().lower()
        if scores not in COLLEGE_SCORES_CHOICES:
            log.warning("Ignoring unknown football.college_scores %r", self.college_scores)
            scores = "all"
        self.college_scores = scores
        self.page_seconds = _non_negative(self.page_seconds, "football.page_seconds")
        for name, (default, low, high) in FOOTBALL_TIMING_RANGES.items():
            key = f"{name}_seconds"
            try:
                value = float(getattr(self, key))
            except (TypeError, ValueError):
                log.warning("Ignoring non-numeric football.%s %r", key, getattr(self, key))
                value = default
            setattr(self, key, max(low, min(high, value)))
        self.show_countdown = bool(self.show_countdown)
        self.show_bye = bool(self.show_bye)
        self.show_final = bool(self.show_final)
        self.show_redzone = bool(self.show_redzone)
        self.final_hold_minutes = _positive_minutes(
            self.final_hold_minutes, 60.0, "football.final_hold_minutes"
        )
        self.countdown_minutes = _positive_minutes(
            self.countdown_minutes, 60.0, "football.countdown_minutes"
        )


@dataclass(slots=True)
class UpdateConfig:
    """Hourly check for a newer release (#32).

    On by default, but it only *checks* unless ``auto_apply`` is turned on;
    otherwise applying is the admin page's button. This is the one thing that
    has the board contact anything besides the hockey API on its own (GitHub
    Releases), hence the switch.
    """

    enabled: bool = True
    #: Install a newer stable release by itself, overnight (the restart blanks
    #: the panel for about 20 s). Off by default; only the ``main`` channel is
    #: ever installed automatically, never a branch's test builds.
    auto_apply: bool = False
    #: Which branch's releases this board follows (#341). ``main`` is the
    #: stable channel (GitHub's "latest release"); any other name follows
    #: that branch's own pre-releases, e.g. ``football``. Lower-case letters,
    #: digits and hyphens, as CI turns the branch name into a tag suffix.
    branch: str = "main"

    def __post_init__(self) -> None:
        name = str(self.branch).strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
            log.warning("update.branch %r is not a valid branch name; using main", self.branch)
            name = "main"
        self.branch = name


@dataclass(slots=True)
class WifiConfig:
    """How long a WiFi join attempt waits before deciding it failed (#133).

    Shared by boot-time provisioning (scoreboard-provision) and the AP setup
    page's live join flow -- scoreboard.wifi's own module-level default
    (WIFI_CONNECT_TIMEOUT, 90s) is the fallback when this isn't set. 90s is
    the number that default already used; exposed here as a real setting
    rather than left as the env var (SCOREBOARD_WIFI_TIMEOUT) that
    default is overridden by today, which is meant for tests/low-level
    overrides, not something a real user would find.

    ``ssid``/``password``/``country`` are deliberately NOT modelled here --
    scoreboard-provision reads those directly out of the raw TOML dict
    itself (predates this Settings dataclass) and nothing else needs typed
    access to them.
    """

    connect_timeout_seconds: float = 90.0

    def __post_init__(self) -> None:
        self.connect_timeout_seconds = _clamp_interval(
            "wifi", "connect_timeout_seconds", self.connect_timeout_seconds
        )


@dataclass(slots=True)
class NightModeConfig:
    """Scheduled dimming that stays out of the way of a live game (#92).

    Off by default: a board nobody asked to dim shouldn't go dark at
    22:30 on its own.
    """

    enabled: bool = False
    #: 24-hour "HH:MM", local to ``scoreboard.timezone``. The window may
    #: wrap midnight (the usual case: 22:30 -> 07:00).
    start_time: str = "22:30"
    end_time: str = "07:00"
    #: 0-100. Unlike panel.brightness this may be 0, which blanks the
    #: canvas outright rather than drawing scenes nobody can see.
    dim_brightness: int = 0
    #: "tracked": only the favourite's game holds off dimming. "all": any
    #: live game today does. Same favourite-vs-all scoping as the power-play
    #: indicator and goal detection.
    suppress_scope: str = "tracked"
    #: How long after the relevant game goes final the board stays at
    #: normal brightness, so the final score is still readable. 0 is valid:
    #: dim the moment it ends.
    cooldown_minutes: float = 15.0
    #: Parsed start_time/end_time, so the app never re-parses the strings.
    start: time = field(init=False, repr=False)
    end: time = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.start_time, self.start = _parse_hhmm("start_time", self.start_time, "22:30")
        self.end_time, self.end = _parse_hhmm("end_time", self.end_time, "07:00")
        self.dim_brightness = max(0, min(100, self.dim_brightness))
        self.suppress_scope = str(self.suppress_scope).strip().lower()
        if self.suppress_scope not in ("tracked", "all"):
            log.warning(
                "Unknown night_mode.suppress_scope %r; using 'tracked'", self.suppress_scope
            )
            self.suppress_scope = "tracked"
        self.cooldown_minutes = max(0.0, float(self.cooldown_minutes))


#: Floor for button.hold_seconds. An ordinary tap on a momentary switch
#: lasts roughly 100-300ms; a hold threshold inside that range would turn
#: plain taps into holds and erase the short/long distinction entirely.
MIN_HOLD_SECONDS = 0.5


@dataclass(slots=True)
class ButtonConfig:
    """Physical push-button on a spare GPIO pin (#50). See ``button.Button``.

    Off by default: not every board has one wired up, and there's no point
    claiming a GPIO pin nobody pressed anything into.
    """

    enabled: bool = False
    #: BCM numbering. 26 (or 16) are free at this project's parallel=1
    #: panel config -- see CLAUDE.md's Hardware facts pin table.
    pin: int = 26
    #: How long a short press silences the goal horn. 0 is valid: a press
    #: then mutes for no time at all.
    mute_minutes: float = 60.0
    #: Held at least this long, a press forces the next rotation instead.
    hold_seconds: float = 1.0

    def __post_init__(self) -> None:
        self.mute_minutes = max(0.0, float(self.mute_minutes))
        if self.hold_seconds < MIN_HOLD_SECONDS:
            log.warning(
                "button.hold_seconds (%s) is below the floor of %s seconds; using %s",
                self.hold_seconds,
                MIN_HOLD_SECONDS,
                MIN_HOLD_SECONDS,
            )
            self.hold_seconds = MIN_HOLD_SECONDS


class FlybyFrequency(NamedTuple):
    label: str
    #: Shown under the choice on the admin page, so "Rare" isn't a guess.
    description: str
    #: Each gap is drawn uniformly from this range: half to one-and-a-half
    #: times the average, so passes never fall on a regular beat.
    gap_minutes: tuple[float, float]


#: ``[holiday] flyby_frequency`` choices, rarest first. The default
#: (occasional) is rarer than the old 5-20 minute gap on purpose -- a fly-by
#: is an Easter egg, not the main event; frequent is roughly that old gap.
FLYBY_FREQUENCIES: dict[str, FlybyFrequency] = {
    "rare": FlybyFrequency("Rare", "about once an hour", (30.0, 90.0)),
    "occasional": FlybyFrequency("Occasional", "about every 20 minutes", (10.0, 30.0)),
    "frequent": FlybyFrequency("Frequent", "about every 10 minutes", (5.0, 15.0)),
}


@dataclass(slots=True)
class HolidayConfig:
    """Seasonal decorations over the normal scenes (#236, #237).

    Off by default. ``themes`` is the per-holiday checkbox list: each one
    only shows inside its own date window (``display/holiday.py``), so
    enabling all of them is the normal setting, not a calendar to manage.
    """

    enabled: bool = False
    #: Every holiday but the ones marked default_on=False (Canadian
    #: Thanksgiving), so a US board doesn't sprout October turkeys unasked.
    themes: list[str] = field(default_factory=lambda: list(DEFAULT_THEMES))
    #: How often a fly-by (the Halloween ghost, Santa...) crosses the board
    #: (and the turkey's run on the Thanksgiving screen is paced by the same
    #: gaps): a key of FLYBY_FREQUENCIES. Presets rather than raw minutes: it's a
    #: "did you see that?" moment, so how it feels matters, not exact gaps.
    flyby_frequency: str = "occasional"

    def __post_init__(self) -> None:
        if isinstance(self.themes, str):
            self.themes = [self.themes]
        themes: list[str] = []
        for raw in self.themes:
            name = str(raw).strip().lower()
            if name not in HOLIDAY_NAMES:
                log.warning(
                    "Ignoring unknown holiday theme %r (must be one of %s)",
                    raw,
                    ", ".join(HOLIDAY_NAMES),
                )
            elif name not in themes:
                themes.append(name)
        self.themes = themes
        frequency = str(self.flyby_frequency).strip().lower()
        if frequency not in FLYBY_FREQUENCIES:
            log.warning(
                "Ignoring unknown holiday.flyby_frequency %r (must be one of %s)",
                self.flyby_frequency,
                ", ".join(FLYBY_FREQUENCIES),
            )
            frequency = "occasional"
        self.flyby_frequency = frequency

    @property
    def flyby_gap_minutes(self) -> tuple[float, float]:
        """The (shortest, longest) random gap between fly-bys, in minutes."""
        return FLYBY_FREQUENCIES[self.flyby_frequency].gap_minutes


def _parse_hhmm(name: str, value: str, default: str) -> tuple[str, time]:
    """Parse a 24-hour "HH:MM", warning and falling back to ``default`` if it isn't one."""
    try:
        return value, datetime.strptime(str(value), "%H:%M").time()
    except ValueError:
        log.warning("night_mode.%s %r is not 24-hour HH:MM; using %s", name, value, default)
        return default, datetime.strptime(default, "%H:%M").time()


#: The sports a ranked team can belong to (epic #470). The abbreviations overlap (``BUF``,
#: ``DAL``...), so a team is always a (sport, abbreviation) pair. ``college`` is FBS football: it
#: is a sport of its own here and not a league of ``football``, because the NFL and FBS share
#: abbreviations (``CIN``, ``HOU``, ``MIA``) *and* ESPN ids (Auburn and the Bills are both 2).
TEAM_SPORTS = ("hockey", "football", "college")
#: The sports the app can run: the ones with an engine behind them. The app never switches to a
#: sport that is not in this tuple.
RUNNING_SPORTS = ("hockey", "football", "college")
#: The sports a ``FootballMode`` runs: the NFL's and the FBS's, each with its own feed and teams.
FOOTBALL_SPORTS = ("football", "college")
#: What an FBS abbreviation looks like (ESPN's: ``UGA``, ``UTSA``, ``M-OH``, ``TA&M``). The table is
#: fetched, so a board that boots offline cannot check a name against it; this only rejects what
#: could not be one.
COLLEGE_ABBREV = re.compile(r"[A-Z0-9&-]{2,6}")
#: How many teams the ranked list holds.
TEAMS_MAX = 12


@dataclass(frozen=True, slots=True)
class TeamEntry:
    """One row of the ranked ``[[teams]]`` list: a team of one sport. Rank is its position."""

    sport: str
    team: str


def team_exists(sport: str, team: str) -> bool:
    """Whether ``team`` is one of ``sport``'s teams (the abbreviations overlap between sports).

    For ``college`` this is the shape of an FBS abbreviation only: the table is fetched, not
    bundled, so it cannot be checked offline (``COLLEGE_ABBREV``)."""
    if sport == "hockey":
        return team in TEAM_COLORS
    if sport == "college":
        return team in COLLEGE_SLOTS or (
            bool(COLLEGE_ABBREV.fullmatch(team)) and team not in NIGHT_SLOTS
        )
    return (
        football_team_exists(team) or team in NIGHT_SLOTS
    )  # TNF / SNF / MNF follow a night's games


def _parse_teams(raw: Any) -> list[TeamEntry]:
    """The ranked list from ``[[teams]]``: validated per sport, in file order (rank 1 first).

    A bad entry (not a table, an unknown sport, a team the sport does not have) is dropped with a
    warning rather than refusing to start; a repeat of a (sport, team) keeps its first, highest,
    place; anything past ``TEAMS_MAX`` is dropped.
    """
    if raw in (None, []):
        return []
    if not isinstance(raw, list):
        log.warning("teams must be a list of [[teams]] tables, got %r; ignoring it", raw)
        return []
    teams: list[TeamEntry] = []
    for index, row in enumerate(raw, start=1):
        if not isinstance(row, dict):
            log.warning("Ignoring teams entry %d: not a table", index)
            continue
        sport = str(row.get("sport", "")).strip().lower()
        team = str(row.get("team", "")).strip().upper()
        if sport not in TEAM_SPORTS:
            log.warning(
                "Ignoring teams entry %d: sport %r is not one of %s", index, sport, TEAM_SPORTS
            )
            continue
        if not team_exists(sport, team):
            log.warning("Ignoring teams entry %d: %r is not a %s team", index, team, sport)
            continue
        entry = TeamEntry(sport, team)
        if entry in teams:
            log.warning(
                "Ignoring teams entry %d: %s %s is already ranked higher", index, sport, team
            )
            continue
        if len(teams) >= TEAMS_MAX:
            log.warning(
                "Ignoring teams entry %d: only the first %d teams are kept", index, TEAMS_MAX
            )
            continue
        teams.append(entry)
    return teams


@dataclass(slots=True)
class Settings:
    panel: PanelConfig = field(default_factory=PanelConfig)
    scoreboard: ScoreboardConfig = field(default_factory=ScoreboardConfig)
    football: FootballConfig = field(default_factory=FootballConfig)
    #: The ranked list of teams, hockey and football mixed, rank 1 first (epic #470). Empty when
    #: absent from the file. It is the only place teams are set (the old per-sport favourite
    #: settings are retired).
    teams: list[TeamEntry] = field(default_factory=list)
    #: The idle rotation (#150), explicit ``[[rotation]]`` entries in file
    #: order. Empty when absent from the file -- app.py derives the old
    #: implicit default list (countdown/preview, standings, clock) from
    #: ScoreboardConfig's own rotate_seconds/show_standings/
    #: show_clock_between_games in that case, so an upgraded board changes
    #: nothing until the owner opts in.
    rotation: list[RotationEntry] = field(default_factory=list)
    #: The owner's important dates (#524), up to ``DATES_MAX``, in file order. Shown by the opt-in
    #: ``dates`` rotation screen.
    dates: list[ImportantDate] = field(default_factory=list)
    #: The stock ticker's symbols and pacing (``[stocks]``).
    stocks: StocksConfig = field(default_factory=StocksConfig)
    alerts: AlertsConfig = field(default_factory=AlertsConfig)
    #: The MQTT broker link (``[mqtt]``).
    mqtt: MqttConfig = field(default_factory=MqttConfig)
    #: Which outbound events go to MQTT (``[integrations]``).
    integrations: IntegrationsConfig = field(default_factory=IntegrationsConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    status: StatusServerConfig = field(default_factory=StatusServerConfig)
    wifi_setup: WifiSetupConfig = field(default_factory=WifiSetupConfig)
    wifi: WifiConfig = field(default_factory=WifiConfig)
    night_mode: NightModeConfig = field(default_factory=NightModeConfig)
    update: UpdateConfig = field(default_factory=UpdateConfig)
    button: ButtonConfig = field(default_factory=ButtonConfig)
    holiday: HolidayConfig = field(default_factory=HolidayConfig)
    source_path: Path | None = None

    @classmethod
    def load(cls, path: str | os.PathLike[str] | None = None) -> Settings:
        """Load settings from ``path``, the first default location, or defaults."""
        candidates = [Path(path)] if path else list(DEFAULT_CONFIG_PATHS)
        for candidate in candidates:
            if candidate.is_file():
                return cls.from_toml(candidate)
        log.info("No config file found in %s; using built-in defaults", candidates)
        return cls()

    @classmethod
    def from_toml(cls, path: Path) -> Settings:
        with path.open("rb") as fh:
            raw = tomllib.load(fh)
        settings = cls.from_dict(raw)
        settings.source_path = path
        # DEBUG: every admin-page save and page visit reads the file several times, and the app's
        # own "Reloaded configuration" line (INFO) already records a real change.
        log.debug("Loaded configuration from %s", path)
        return settings

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Settings:
        return cls(
            panel=_build(PanelConfig, raw.get("panel", {})),
            scoreboard=_build(ScoreboardConfig, raw.get("scoreboard", {}), "scoreboard"),
            football=_build(FootballConfig, raw.get("football", {}), "football"),
            teams=_parse_teams(raw.get("teams", [])),
            rotation=_parse_rotation(raw.get("rotation", [])),
            dates=parse_dates(raw.get("dates", [])),
            stocks=_build(StocksConfig, raw.get("stocks", {}), "stocks"),
            alerts=_alerts_config(raw.get("alerts", {})),
            mqtt=_build(MqttConfig, raw.get("mqtt", {}), "mqtt"),
            integrations=_build(IntegrationsConfig, raw.get("integrations", {}), "integrations"),
            audio=_build(AudioConfig, raw.get("audio", {}), "audio"),
            status=_build(StatusServerConfig, raw.get("status", {})),
            wifi_setup=_build(WifiSetupConfig, raw.get("wifi_setup", {})),
            wifi=_wifi_config(raw.get("wifi", {})),
            night_mode=_build(NightModeConfig, raw.get("night_mode", {})),
            update=_build(UpdateConfig, raw.get("update", {})),
            button=_build(ButtonConfig, raw.get("button", {})),
            holiday=_build(HolidayConfig, raw.get("holiday", {}), "holiday"),
        )

    def teams_for(self, sport: str) -> list[str]:
        """The ranked teams of one sport, best first."""
        return [
            e.team for e in self.teams if e.sport == sport and not is_slot_entry(e.sport, e.team)
        ]

    def rank_of(self, sport: str, team: str) -> int | None:
        """A team's rank in the whole list (1 is the top), or ``None`` if it is not ranked."""
        for rank, entry in enumerate(self.teams, start=1):
            if entry.sport == sport and entry.team == team:
                return rank
        return None

    def save(self, updates: Mapping[str, Any]) -> None:
        """Write ``updates`` into the source file, in place, keeping everything else.

        ``updates`` is normally ``{section: {key: value}}``, e.g.
        ``{"scoreboard": {"rotate_seconds": 10}, "panel": {"brightness": 80}}``
        -- only those keys are touched, parsed and re-emitted with
        ``tomlkit`` rather than ``tomllib`` + a plain writer, so every
        comment in the heavily-annotated boot-partition template survives
        untouched (#51).

        The one exception is the ``"rotation"`` key (#150): ``[[rotation]]``
        is an array of tables, not a flat section of scalars, so its value
        is the *whole new list* of ``{"screen": ..., "seconds": ...}``
        dicts to write, not a ``{key: value}`` patch -- there is no
        per-field update for an ordered, variable-length list, only
        "replace it". Built with ``tomlkit.aot()`` rather than assigning a
        plain list, which would round-trip as an inline array rather than
        a sequence of ``[[rotation]]`` tables.

        Updates this object's in-memory settings from the same file afterwards,
        via the normal load path, so the caller sees the merged result without
        a separate reload.
        """
        if self.source_path is None:
            raise ConfigWriteError("no source file loaded; nothing to save to")
        try:
            doc = tomlkit.parse(self.source_path.read_text())
        except OSError as exc:
            raise ConfigWriteError(f"could not read {self.source_path}: {exc}") from exc

        for section, values in updates.items():
            if section == "teams":
                # ``[[teams]]`` is the whole new ranked list, replaced like ``[[rotation]]``; an
                # empty list removes the key so no empty array is left behind.
                if not values:
                    if "teams" in doc:
                        del doc["teams"]
                    continue
                aot = tomlkit.aot()
                for entry in values:
                    row = tomlkit.table()
                    row["sport"] = entry["sport"]
                    row["team"] = entry["team"]
                    aot.append(row)
                doc["teams"] = aot
                continue
            if section == "dates":
                # ``[[dates]]`` is the whole new list, replaced like ``[[teams]]``; an empty list
                # removes the key. ``date`` is written as a TOML date, so a hand edit reads well.
                if not values:
                    if "dates" in doc:
                        del doc["dates"]
                    continue
                aot = tomlkit.aot()
                for entry in values:
                    row = tomlkit.table()
                    row["date"] = entry["date"]
                    row["text"] = entry["text"]
                    row["icon"] = entry["icon"]
                    row["repeat"] = entry["repeat"]
                    row["show_years"] = entry["show_years"]
                    row["days_before"] = entry["days_before"]
                    aot.append(row)
                doc["dates"] = aot
                continue
            if section == "rotation":
                aot = tomlkit.aot()
                for entry in values:
                    table = tomlkit.table()
                    table["screen"] = entry["screen"]
                    table["seconds"] = entry["seconds"]
                    aot.append(table)
                doc["rotation"] = aot
                continue
            table = doc.get(section)
            if table is None:
                table = tomlkit.table()
                doc[section] = table
            values = dict(values)
            if section == "alerts" and "profiles" in values:
                # ``[[alerts.profiles]]`` is the whole new list of the owner's own rows, replaced
                # like ``[[rotation]]``; an empty list removes the key.
                rows = values.pop("profiles")
                if "profiles" in table:
                    del table["profiles"]
                if rows:
                    aot = tomlkit.aot()
                    for entry in rows:
                        row = tomlkit.table()
                        row["name"] = entry["name"]
                        row["icon"] = entry["icon"]
                        row["color"] = entry["color"]
                        row["seconds"] = entry["seconds"]
                        row["sound"] = entry["sound"]
                        row["night_mode"] = entry["night_mode"]
                        aot.append(row)
                    table["profiles"] = aot
            for key, value in values.items():
                table[key] = value
            for key in RETIRED_KEYS.get(section, {}):
                if key in table:
                    del table[key]

        tmp_path = self.source_path.with_name(self.source_path.name + ".tmp")
        try:
            tmp_path.write_text(tomlkit.dumps(doc))
            tmp_path.replace(self.source_path)
        except OSError as exc:
            raise ConfigWriteError(f"could not write {self.source_path}: {exc}") from exc

        reloaded = Settings.from_toml(self.source_path)
        self.panel = reloaded.panel
        self.scoreboard = reloaded.scoreboard
        self.football = reloaded.football
        self.teams = reloaded.teams
        self.rotation = reloaded.rotation
        self.dates = reloaded.dates
        self.stocks = reloaded.stocks
        self.alerts = reloaded.alerts
        self.mqtt = reloaded.mqtt
        self.integrations = reloaded.integrations
        self.audio = reloaded.audio
        self.status = reloaded.status
        self.wifi_setup = reloaded.wifi_setup
        self.wifi = reloaded.wifi
        self.night_mode = reloaded.night_mode
        self.update = reloaded.update
        self.button = reloaded.button
        self.holiday = reloaded.holiday


#: Settings a release has retired, by TOML section, with what replaced them
#: (#277). Unlike a typo they're expected on an upgraded board, so they're
#: logged once per process instead of warned about on every read, and
#: ``Settings.save`` drops them the next time their section is saved.
RETIRED_KEYS: dict[str, dict[str, str]] = {
    "scoreboard": {
        "sport": "replaced by the ranked [[teams]] list (the sport follows your top team)",
        "favourite_team": "replaced by the ranked [[teams]] list (add your team on the admin page)",
        "also_follow": "replaced by the ranked [[teams]] list (add your teams on the admin page)",
    },
    "football": {
        "top25_turns": "removed (#587): only teams in the ranked list take the board",
        "top25_seconds": "removed (#587): only teams in the ranked list take the board",
        "rotation": "merged into the one [[rotation]] list, which now takes football screens too",
        "favourite_team": "replaced by the ranked [[teams]] list (add your team on the admin page)",
        "also_follow": "replaced by the ranked [[teams]] list (add your teams on the admin page)",
    },
    "holiday": {
        "flyby_min_minutes": "replaced by flyby_frequency",
        "flyby_max_minutes": "replaced by flyby_frequency",
    },
}

#: (section, key) pairs already logged by _build this process.
_retired_logged: set[tuple[str, str]] = set()


def _build(cls: type, raw: dict[str, Any], section: str = "") -> Any:
    """Construct a dataclass from ``raw``, ignoring unknown keys.

    Unknown keys are warned about rather than fatal: a user hand-editing the
    file on the boot partition should never end up with a board that refuses
    to start because of one typo. Retired keys (``RETIRED_KEYS``) are
    ignored too, but logged only once.
    """
    # init=False fields are derived (e.g. NightModeConfig.start), not settable.
    known = {f.name for f in fields(cls) if f.init}
    retired = RETIRED_KEYS.get(section, {})
    kwargs = {}
    for key, value in raw.items():
        if key in known:
            kwargs[key] = value
        elif key in retired:
            if (section, key) not in _retired_logged:
                _retired_logged.add((section, key))
                # The team settings are the ones an owner will miss, so those say so loudly.
                loud = "[[teams]]" in retired[key] or "[[rotation]]" in retired[key]
                level = log.warning if loud else log.info
                level(
                    "Ignoring retired config key %r in [%s] (%s); safe to delete, "
                    "and removed the next time [%s] is saved",
                    key,
                    section,
                    retired[key],
                    section,
                )
        else:
            log.warning("Ignoring unknown config key %r in [%s]", key, cls.__name__)
    return cls(**kwargs)


def _alerts_config(raw: dict[str, Any]) -> AlertsConfig:
    """``[alerts]``: the scalars through ``_build``, the profile rows through ``parse_profiles``."""
    rest = {k: v for k, v in raw.items() if k != "profiles"}
    config = _build(AlertsConfig, rest, "alerts")
    config.profiles = parse_profiles(raw.get("profiles", []))
    return config


def _wifi_config(raw: dict[str, Any]) -> WifiConfig:
    """WifiConfig only models ``connect_timeout_seconds``.

    ``ssid``/``password``/``country`` live in the same ``[wifi]`` TOML
    section but are read directly out of the raw dict by
    scoreboard-provision (predates this dataclass), not through here.
    Filtered before ``_build()`` sees them so those three don't trip its
    "unknown key" warning on every single load.
    """
    filtered = {k: v for k, v in raw.items() if k == "connect_timeout_seconds"}
    return _build(WifiConfig, filtered)
