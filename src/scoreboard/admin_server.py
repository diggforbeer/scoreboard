"""Admin page server: static React build + WebSocket, one port (#178).

Named ``admin_server`` (not ``ws_server``, its name through story 9) since
story 10 made it serve the built frontend too, not just a WebSocket --
started by ``ScoreboardApp`` on the real device now, same as
``StatusServer`` (the page this replaces) was.

Scope, deliberately narrow -- built as vertical slices, not the finished
thing:

* Local-dev only *through story 9*. Not started by ``ScoreboardApp``, not
  wired into ``image/layer/scoreboard.yaml`` or any systemd unit -- run
  it by hand (``python -m scoreboard.admin_server``) alongside the
  React dev server. Story 10 changed this -- see below.
* Story 1: prove the pipeline. On connect, sends the installed version once
  (the same value the admin page's status grid already shows, via
  ``updater.installed_version()``).
* Story 2: the first real config section, Audio (``enabled``/``device``/
  ``horn_dir`` -- the smallest section, chosen to prove the read/edit/save
  round trip before a bigger one). Also sends the current ``[audio]``
  values on connect, and handles a ``save`` message the same way
  ``status_server.py``'s ``/save`` POST does: write into a throwaway
  ``Settings`` instance (never the live app's, which this process doesn't
  even have -- it always loads fresh from disk), never mutate anything in
  memory. Deliberately hardcoded per-section rather than generalised over
  every section the way ``status_server.py``'s ``_Field``/
  ``_coerce_section`` machinery is -- one or two sections isn't enough
  evidence yet for what the right shared shape is; that generalisation is
  a later story's job once more sections show the actual pattern.
* Story 3: the idle-rotation screen list (``[[rotation]]``, #150/#151).
  Unlike Audio (a fixed set of scalar fields), this is an ordered,
  variable-length list -- ``config.py``'s ``Settings.save()`` already
  special-cases ``"rotation"`` to replace the whole list rather than patch
  individual keys (see its own docstring), so this just validates the
  incoming list the same way ``config.py``'s own ``_parse_rotation`` does
  (unknown screen, non-positive seconds) and passes it straight through.
  Row order is now just the list's own order -- the numeric "order" field
  and the full-page-round-trip add/remove buttons in
  ``status_server.py``'s HTML version existed *specifically* to work
  around having no client-side JS (#151); now that there's a real one,
  neither is needed, and the frontend does real add/remove/reorder in
  local state before a single Save sends the whole list.
* Story 4: Reboot and Software update -- the first things that are
  actions on the real system, not config file edits, and the first
  place this server actually *pushes* something instead of only
  answering a request. ``updater.check()``/``apply()`` run out of
  process (the same ``systemctl start --no-block
  scoreboard-update-{now,apply}.service`` units
  ``status_server.py`` already triggers, not reimplemented here) and
  write their result to ``updater.STATE_FILE`` on their own schedule --
  this process has no way to know when that happens except by watching
  for it, which is exactly the "click Check, refresh manually to see if
  anything changed" gap the whole rebuild started from (see CLAUDE.md).
  ``_watch_update_state`` polls that file's mtime every
  ``UPDATE_POLL_SECONDS`` and broadcasts a fresh ``config``/``update``
  message to *every* connected client the moment it changes -- the
  first real use of a client set here, not just request/response on one
  connection. Reboot has no equivalent watch: the board going down *is*
  the confirmation, and there's nothing left running to report back.
* Story 5: Scoreboard -- 16 scalar fields (bool/str/float, one select),
  the biggest section yet. Every earlier docstring here said hardcoding
  each section was deliberate because one or two sections wasn't enough
  evidence for the right shared shape; Scoreboard is that third data
  point, and it's the same bool/str/float/select shape Audio already
  had, just five times the field count -- copy-pasting
  ``_coerce_audio`` into a 16-field version would be exactly the
  needless duplication that guidance was postponing, not avoiding.
  ``_coerce_scalar_fields`` + the ``_AUDIO_FIELDS``/
  ``_SCOREBOARD_FIELDS`` specs below replace ``_coerce_audio``, and are
  what a third scalar-field section reaches for too -- ``[[rotation]]``
  stays its own thing, since a variable-length list was never the same
  shape to begin with. Also exposes ``goal_detail_seconds`` and
  ``three_stars_seconds`` (#122, #156), which were never actually added
  to ``status_server.py``'s own HTML form -- a real, small gap in the
  page this is replacing, fixed in passing rather than carried forward.
* Story 6: Status page (``enabled``/``port``) -- the smallest section
  after Audio, and the first ``"int"`` field (``_FieldSpec`` gains that
  kind: ``port`` must be a whole number, not ``8080.5``; everything so
  far had been bool/str/float). Otherwise nothing new -- exactly the
  ``_coerce_scalar_fields`` pattern Scoreboard's story already proved
  out, applied to a two-field section this time.
* Story 7: Panel -- 17 fields (everything ``PanelConfig`` has except
  ``pitch_mm``, which ``status_server.py``'s own form has never exposed
  either: it's informational only, the driver never reads it). The
  biggest section yet, and the first real use of ``_FieldSpec.
  restart_required`` -- 12 of the 17 fields are baked into the
  constructed ``RGBMatrix`` and only take effect after
  ``scoreboard.service`` restarts (see CLAUDE.md's "wrong
  hardware_mapping is a silent failure" hardware note); only the five
  brightness-related fields hot-apply. The flag is informational for the
  frontend to badge, same as ``status_server.py``'s own per-field
  ``restart_required`` -- it doesn't change validation. Also the second
  real use of the ``"select"`` kind (``hardware_mapping``,
  ``rgb_sequence``), after ``logo_variant`` in Scoreboard.
* Story 8: Night mode (``[night_mode]``, #92) -- 6 fields, none
  ``restart_required`` (night mode is polled live, nothing here is baked
  into a constructed object the way Panel's fields are). The first
  section whose payload can't be a blind ``dataclasses.asdict()`` of the
  settings dataclass: ``NightModeConfig`` carries derived ``start``/
  ``end`` fields (``datetime.time``, ``field(init=False)``, parsed once
  from ``start_time``/``end_time`` in ``__post_init__`` so the app never
  re-parses the strings itself) that aren't JSON-serialisable and were
  never a value a person sets directly -- ``_night_mode_payload`` builds
  the dict by hand instead, naming only the 6 editable fields.
* Story 9: Wi-Fi (``[wifi]``) -- the smallest section yet, one field
  (``connect_timeout_seconds``). ``ssid``/``password``/``country`` live
  in the same TOML table but are deliberately not modelled by
  ``WifiConfig`` at all (``config.py``'s own ``_wifi_config`` filters
  them out before ``_build()`` sees them) -- actually joining a network
  is ``setup_server.py``'s job, the offline-first captive-portal page,
  out of scope for this whole rebuild (see the note right after story
  1). This section only tunes how long a join attempt waits before
  deciding it failed.
* Story 10: deploy to the real device, retire ``status_server.py``. Three
  things landed together, all driven by the same decision (the owner: "we
  can delete the old site, and make this the one that starts on boot"):

  1. **One port serves the built React page and the WebSocket.**
     ``websockets``' own ``process_request`` hook (confirmed present in the
     pinned ``websockets>=13``, tested directly against 17.1 before relying
     on it) intercepts every incoming request; a genuine WebSocket upgrade
     (``Upgrade: websocket`` header -- what a real browser's
     ``new WebSocket(...)`` always sends, checked directly rather than
     assumed) is let through to ``_handle`` as before, anything else is
     served as a static file out of ``ADMIN_DIR`` (``_static_response``),
     falling back to ``index.html`` for this single-page app's one route.
     No reverse proxy, no second port.
  2. **``AdminServer`` wraps ``run()`` on a background thread**, exposing
     the same ``start()``/``stop()``/``port`` shape ``StatusServer`` (the
     class this replaces) had, so ``app.py``'s integration is a small diff
     at the same three call sites ``StatusServer`` was built/started/
     stopped/rebuilt from, not a rewrite of ``ScoreboardApp`` itself.
     ``StatusServer`` ran a blocking ``http.server`` loop in a plain
     thread; this runs its own ``asyncio`` loop in the thread instead,
     since ``run()`` is a coroutine -- ``stop()`` signals it via
     ``asyncio.run_coroutine_threadsafe`` rather than an OS-level shutdown
     call, since there's no ``httpd.shutdown()`` equivalent for a bare
     ``serve()`` context manager.
  3. **The status snapshot moved over too**, not just the config editor:
     ``status_server.py`` served two genuinely different things --
     ``ScoreboardApp.status_snapshot()`` (scene, current game, last poll,
     last error -- read-only "headless debugging" state) alongside the
     HTML-forms editor. Only the editor had a home in the new page through
     story 9; dropping the snapshot too would have been a real regression
     for anyone debugging a board with no HDMI output, so it's ported
     here first. ``SNAPSHOT_PROVIDER`` is the same "handed to it as a
     callable" relationship ``StatusServer``'s own ``snapshot`` parameter
     had -- this module still has no model of what a scene or a game is,
     it just forwards whatever dict it's given. Broadcast on change
     (``_watch_snapshot``), same proven shape as ``_watch_update_state``.

  ``[status]``'s ``enabled``/``port`` fields are reused as-is for this
  server -- same TOML section, same meaning ("is the web admin page on,
  and where"), just a different implementation underneath; an existing
  board's boot-partition config needed no migration. Wi-Fi ``ssid``/
  ``password``/``country`` editing, which ``status_server.py``'s own Wi-Fi
  section had (raw TOML fields, unrelated to ``WifiConfig``, restarting
  ``scoreboard-provision.service`` on save) did **not** carry over --
  explicitly dropped, not an oversight: the AP/captive-portal flow (#131-
  #133) is now the one way to (re)join a network, covering the far more
  common "board has no network yet" case with a real retry/rollback state
  machine; changing an already-online board's Wi-Fi now means walking it
  through that flow (e.g. by disconnecting it) rather than editing a
  field here.
* Story 11: a "test horn" button on the Audio section, so the actual goal
  horn can be checked (right speaker, right volume, right file for the
  favourite) without waiting for a real goal. ``_test_horn`` builds its
  own ``GoalHornPlayer`` from a fresh disk read, the same way every other
  section here loads ``Settings`` fresh -- deliberately *not* routed
  through a live ``ScoreboardApp`` the way ``SNAPSHOT_PROVIDER`` is:
  playback is a fire-and-forget subprocess call with no rendering state
  to coordinate with, so there's nothing a live app connection would add,
  and it means the button also works with no live app attached (local
  dev), same as every config section already does. Plays whatever the
  current favourite's own horn resolves to (falling back to the shipped
  default), matching what a real goal would actually play. The
  ``"horn_tested"`` response's ``played`` bool distinguishes "actually
  launched" from "audio disabled" or "no file found (including the
  shipped default missing)" -- surfaced in the UI rather than always
  showing a bare "done".
* Follow-up: a volume field/slider on the Audio section (#187), applied to
  the ALSA mixer via ``GoalHornPlayer.apply_volume()``. Applied from here
  (``_apply_audio_volume``, ``_test_horn``) rather than from
  ``ScoreboardApp``'s own settings-reload path in ``app.py``, because
  ``apply_volume()`` blocks on a real ``amixer`` subprocess -- fine on this
  module's own background thread (same precedent as the blocking
  ``systemctl`` calls above), not fine on ``app.py``'s render-loop thread,
  where a slow/hung ``amixer`` would stutter the panel. Applied on both an
  Audio section save and a Test horn click, each gated on ``enabled`` the
  same way playback itself already is. Known gap: a volume set only by
  hand-editing the boot-partition TOML (never touched via this page) isn't
  applied until the admin page does one of those two things at least once
  -- there's no apply-on-boot path yet.

* Logs tab (#197): a live tail of ``scoreboard.service``'s own journal.
  Opt-in per connection (``logs_subscribe``/``logs_unsubscribe``, sent as the
  tab opens/closes) because log volume dwarfs every other message here.
  ONE shared ``journalctl -f`` follower serves all subscribers (started on
  the first, killed when the last leaves or disconnects). A subscriber gets
  a one-shot backlog (``LOG_BACKLOG_LINES``) then the live stream; the
  follower is started *before* the backlog is read so nothing is lost in
  between, at the cost of a possible duplicate, which the frontend drops by
  journal cursor. ``-o json`` so the page can colour by level; the level is
  read from the Python logging line itself when present, because systemd
  files everything a service writes to stderr at one journal priority.
  Scoped to this one unit -- never the whole system journal.

* Follow-up: a "Custom goal horns" list on the Audio section (#193/#208's
  own follow-up), so an upload isn't a one-way, invisible action -- the
  owner found this live ("I uploaded a custom goal horn... and I can
  really tell I uploaded it" -- i.e. couldn't). Lists every horn actually
  sitting in ``upload_directory()`` (``_list_uploaded_horns``; a team's
  own shipped/baked-in horn or the shipped default asset are never listed,
  since only an upload override is something a Delete button can
  meaningfully revert), with a Play and a Delete button per row.
  ``_horn_stem`` is now the one place "is this team key legal" is decided
  -- ``_save_horn``, ``_delete_horn`` and ``_play_named_horn`` all share
  it, rather than three copies of the same check. Play
  (``_play_named_horn``) is deliberately not ``_test_horn`` with an
  argument bolted on: it plays a *specific* named horn (any row in the
  list, including ones that aren't the current favourite), while
  ``_test_horn`` plays whatever the favourite's own horn currently
  resolves to -- different questions, so a confirmed working ``_test_horn``
  was left alone rather than generalised. Delete removes the override
  file(s) only; it can never fail to leave *something* playable, since
  ``path_for()`` falls through to the shipped default either way. Upload
  and Delete both broadcast a fresh list to every connected tab
  (``_broadcast(_horn_list_payload())``), same "every tab learns at once"
  reasoning as ``demo_mode`` above, since an upload/delete from one tab
  changes real on-disk state every other tab's view of "what horns exist"
  needs to reflect too.

* Holiday Cheer tab (#238): ``[holiday]``'s master switch, one checkbox per
  ``HOLIDAYS`` entry (sent as ``available`` alongside the config, so a new
  holiday needs no frontend change) and the fly-by gap. ``themes`` is a
  list, so ``_coerce_holiday`` checks it itself rather than through
  ``_coerce_scalar_fields``, and rejects unknown names and a min-over-max
  gap outright -- same "show the person their mistake" stance as
  ``_coerce_rotation``, where the TOML loader would silently repair them.
  Sent last on connect, after the snapshot.

* Live view (#268): a snapshot of the panel, re-taken whenever the scene
  changes. Snapshots, not a stream, by the owner's call: a page left open
  shouldn't have the Pi recording every frame, and every reason for the
  view (a panel dark when it shouldn't be, a layout, what a save did) needs
  a still picture, not animation. Opt-in per connection like the Logs tab
  (``frame_subscribe``/``frame_unsubscribe``): while anyone subscribes,
  ``Mirror.watching`` has the render thread snapshot each change of scene
  (``display/mirror.py``, ``ScoreboardApp._begin_frame``); ``frame_refresh``
  sets ``Mirror.requested`` for the next frame regardless (the clock's time,
  a fly-by). ``_watch_frames`` sends each new snapshot to every subscriber:
  ``{"type": "frame", width, height, brightness, captured_at, data}``,
  ``data`` being base64 RGB, row-major. Pixels are what was drawn (full
  brightness); ``brightness`` is the panel's setting, for the page to note.

No auth, same trust model ``status_server.py`` (the page this replaces)
had: a LAN-only admin tool, not something to port-forward.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import dataclasses
import json
import logging
import os
import re
import subprocess
import threading
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import Any

import websockets
from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.http11 import Request, Response

from . import alert_icon_store, college_picker, updater
from . import alerts as alerts_mod
from . import events as events_mod
from . import stocks as stocks_mod
from .audio import (
    ALERT_SOUND_RE,
    ALERT_STEM_PREFIX,
    DEFAULT_STEM,
    DING_STEM,
    HORN_EXTENSIONS,
    WAH_WAH_STEM,
    GoalHornPlayer,
    college_stem,
    football_default_stem,
    upload_directory,
)
from .audio_normalize import Normalized, normalize
from .config import (
    CFP_FIELD_MAX,
    CFP_FIELD_MIN,
    COLLEGE_POLL_CHOICES,
    COLLEGE_SCORES_CHOICES,
    FLYBY_FREQUENCIES,
    FOOTBALL_TIMING_RANGES,
    GOAL_FLASH_MAX_SECONDS,
    GOAL_FLASH_MIN_SECONDS,
    PANEL_HARDWARE_MAPPING_CHOICES,
    TEAM_SPORTS,
    TEAMS_MAX,
    UPSET_SECONDS_MAX,
    UPSET_SECONDS_MIN,
    VALID_ROTATION_SCREENS,
    ConfigWriteError,
    Settings,
    team_exists,
)
from .display.holiday import HOLIDAYS
from .display.mirror import Frame, Mirror
from .display.teams import TEAM_COLORS
from .football import teams as football_teams
from .football.college_teams import CollegeTable
from .hostname import (
    apply_hostname,
    current_hostname,
    normalise_hostname,
    valid_hostname_label,
)
from .important_dates import (
    DATE_ICONS,
    DATE_TEXT_MAX,
    DATES_MAX,
    DAYS_BEFORE_DEFAULT,
    DAYS_BEFORE_MAX,
    DAYS_BEFORE_MIN,
    clean_text,
    parse_day,
    text_problem,
)
from .updater import installed_version

log = logging.getLogger(__name__)

#: Overridable so a second instance (or a test) doesn't collide with one
#: already running locally -- same convention as StatusServer's port.
HOST = os.environ.get("SCOREBOARD_ADMIN_HOST", "localhost")
PORT = int(os.environ.get("SCOREBOARD_ADMIN_PORT", "8765"))
#: scoreboard.toml to read/write. Defaults to the same git-ignored dev
#: config every other local-dev command uses (`scoreboard -c
#: scoreboard.local.toml`); DEFAULT_CONFIG_PATHS (config.py) are real
#: device-only paths that don't exist on a dev machine. Rebound at runtime
#: by AdminServer.start() to the real board's resolved config path (#178
#: story 10) -- same "just assign the module global" convention the test
#: suite already uses (monkeypatch.setattr(admin_server, "CONFIG_PATH", ...)).
CONFIG_PATH = os.environ.get("SCOREBOARD_CONFIG", "scoreboard.local.toml")
#: The built frontend (`frontend/dist`, a CI build product -- see
#: build-image.yml) -- served for any plain HTTP GET, same directory
#: pattern as SCOREBOARD_FONT_DIR for fonts.py. Local dev doesn't use
#: this at all (frontend/README.md's `npm run dev` / Vite is the real dev
#: workflow); it matters for `npm run build` + a manual verification pass,
#: and for the real device.
ADMIN_DIR = Path(os.environ.get("SCOREBOARD_ADMIN_DIR", "/usr/share/scoreboard/admin"))
#: Same recommendation as status_server.py's rotation editor (#151) --
#: generous but finite, so an unbounded list doesn't need its own
#: pagination story. Enforced server-side here too, not just by the
#: frontend disabling its own "Add row" button at this count.
ROTATION_MAX_ROWS = 20
#: How often to check updater.STATE_FILE for a change while a check/apply
#: might be running. Overridable so tests don't wait a real second.
UPDATE_POLL_SECONDS = float(os.environ.get("SCOREBOARD_ADMIN_UPDATE_POLL", "1"))
#: How often to check the live snapshot for a change (#178 story 10) --
#: much chattier than UPDATE_POLL_SECONDS since scene/game state changes
#: far more often than an update check does, but still just a poll, not
#: pushed straight off the main loop -- this process has no other way to
#: know ScoreboardApp's state changed except asking again.
SNAPSHOT_POLL_SECONDS = float(os.environ.get("SCOREBOARD_ADMIN_SNAPSHOT_POLL", "2"))
#: How often to look for a new live-view snapshot (#268) while anyone watches.
FRAME_POLL_SECONDS = float(os.environ.get("SCOREBOARD_ADMIN_FRAME_POLL", "0.25"))

#: Every currently-open connection -- the update-state/snapshot watchers
#: broadcast to all of them, unlike everything else here, which only ever
#: replies to whoever sent the request.
_clients: set[ServerConnection] = set()

#: Where the college picker's team table comes from (#543): set by ``AdminServer`` on a real
#: device, ``None`` (nothing fetched, the page sees ``ready: false``) in tests and bare dev runs.
COLLEGE_SOURCE: Callable[[], CollegeTable | None] | None = None
_college_list = college_picker.CollegeTeamList()
_college_task: asyncio.Task[None] | None = None

#: Logs tab (#197). Overridable so tests can substitute a fake journalctl.
JOURNAL_COMMAND = ["journalctl"]
LOG_UNIT = "scoreboard.service"
LOG_BACKLOG_LINES = 200
#: Connections that opted in to the log stream, and the single shared
#: `journalctl -f` task feeding them.
_log_subscribers: set[ServerConnection] = set()
_log_task: asyncio.Task[None] | None = None

#: ScoreboardApp.status_snapshot, injected by AdminServer.start() (#178
#: story 10) -- None in every other context (local dev, tests, the plain
#: CLI entry point via main()), which have no live app to ask. Same
#: "handed to it as a callable" relationship status_server.py's own
#: snapshot parameter had -- this module still has no idea what a scene or
#: a game is.
SNAPSHOT_PROVIDER: Callable[[], dict[str, str]] | None = None
#: The running app's panel mirror (#268); None with no live app.
MIRROR: Mirror | None = None
#: Connections watching the live view, and the seq of the last snapshot
#: sent to them.
_frame_subscribers: set[ServerConnection] = set()
_last_frame_sent = 0
#: Turns the live demo (#204) on/off on the running ScoreboardApp; None with no live app.
DEMO_SETTER: Callable[[bool], None] | None = None
#: The Cache tab's two hooks (see ``cache_view``): what is cached, and clearing a scope of it.
CACHE_ITEMS: Callable[[], list[dict[str, Any]]] | None = None
CACHE_CLEARER: Callable[[str], bool] | None = None

#: Set by AdminServer.start() (#660): the board's live integration state (the MQTT line and the
#: recent events), and the way to hand it a test alert. ``None`` with no live board.
INTEGRATIONS_PROVIDER: Callable[[], dict[str, Any]] | None = None
ALERT_SUBMITTER: Callable[[dict[str, Any]], str | None] | None = None
#: A goal horn can run to 60 seconds (``audio_normalize.MAX_SECONDS``): 16 MB holds that even as a
#: stereo 44.1 kHz WAV (10.6 MB), and still protects the SD card from an accidental
#: multi-minute file (#193).
HORN_MAX_BYTES = 16 * 1024 * 1024
#: Uploads ride the WebSocket as base64 (~4/3 the raw size) plus a little
#: JSON framing, so the library's default 1 MiB frame cap has to be raised
#: to fit a HORN_MAX_BYTES file. Applies to every message on the socket;
#: nothing else sent here comes close.
WS_MAX_SIZE = HORN_MAX_BYTES * 4 // 3 + 4096


@dataclasses.dataclass(frozen=True)
class _FieldSpec:
    #: "bool" | "str" | "float" | "int" | "select"
    kind: str
    choices: tuple[str, ...] = ()
    #: Mirrors status_server.py's own per-field flag (#178 story 7) -- a
    #: value that only takes effect after scoreboard.service restarts,
    #: because it's baked into the constructed RGBMatrix (see CLAUDE.md's
    #: "wrong hardware_mapping is a silent failure" hardware note). Purely
    #: informational for the frontend to badge; doesn't change validation.
    restart_required: bool = False
    #: Inclusive bounds for a "float"/"int" field; a live save outside them is
    #: rejected (the boot TOML clamps instead, so a typo never stops a boot).
    minimum: float | None = None
    maximum: float | None = None


#: Mirrors AudioConfig's own fields (config.py) -- kept as an explicit spec
#: rather than introspected via dataclasses.fields() so a field's *type*
#: (bool vs. float, say) is checked, not just its name; a dataclass field
#: alone doesn't carry enough for that.
_AUDIO_FIELDS: dict[str, _FieldSpec] = {
    "enabled": _FieldSpec("bool"),
    "device": _FieldSpec("str"),
    "horn_dir": _FieldSpec("str"),
    "volume": _FieldSpec("int"),
    "ding": _FieldSpec("bool"),
    "wah_wah": _FieldSpec("bool"),
}

#: Mirrors ScoreboardConfig's own fields (config.py), same convention.
_SCOREBOARD_FIELDS: dict[str, _FieldSpec] = {
    "timezone": _FieldSpec("str"),
    "rotate_seconds": _FieldSpec("float"),
    "poll_seconds": _FieldSpec("float"),
    "live_poll_seconds": _FieldSpec("float"),
    "shootout_poll_seconds": _FieldSpec("float"),
    "show_clock_when_idle": _FieldSpec("bool"),
    "prefer_favourite": _FieldSpec("bool"),
    "show_logos": _FieldSpec("bool"),
    "logo_variant": _FieldSpec("select", choices=("dark", "light")),
    "goal_flash_seconds": _FieldSpec(
        "float", minimum=GOAL_FLASH_MIN_SECONDS, maximum=GOAL_FLASH_MAX_SECONDS
    ),
    "goal_detail_seconds": _FieldSpec("float"),
    "three_stars_seconds": _FieldSpec("float"),
    "broadcast_delay_seconds": _FieldSpec("float"),
    "countdown_hours": _FieldSpec("float"),
    "final_hold_minutes": _FieldSpec("float"),
    "show_clock_between_games": _FieldSpec("bool"),
    "scores_grid": _FieldSpec("bool"),
}

#: Mirrors StatusServerConfig's own fields (config.py), same convention.
#: The first "int" field here -- port must be a whole number, not
#: 8080.5 -- everything else so far has been bool/str/float.
_STATUS_FIELDS: dict[str, _FieldSpec] = {
    "enabled": _FieldSpec("bool"),
    "port": _FieldSpec("int"),
    "alias_port": _FieldSpec("int"),
    "hostname": _FieldSpec("str"),
    "local_alias": _FieldSpec("bool"),
}

#: Mirrors PanelConfig's own fields (config.py), same convention -- except
#: pitch_mm, which status_server.py's own form has never exposed either:
#: it's informational only, the driver never reads it (CLAUDE.md). The
#: five brightness-related fields hot-apply; every other field here is
#: restart_required, since it's baked into the constructed RGBMatrix.
_PANEL_FIELDS: dict[str, _FieldSpec] = {
    "brightness": _FieldSpec("int"),
    "auto_brightness": _FieldSpec("bool"),
    "min_brightness": _FieldSpec("int"),
    "max_brightness": _FieldSpec("int"),
    "brightness_poll_seconds": _FieldSpec("float"),
    "rows": _FieldSpec("int", restart_required=True),
    "cols": _FieldSpec("int", restart_required=True),
    "chain_length": _FieldSpec("int", restart_required=True),
    "parallel": _FieldSpec("int", restart_required=True),
    "hardware_mapping": _FieldSpec(
        "select", choices=PANEL_HARDWARE_MAPPING_CHOICES, restart_required=True
    ),
    "rgb_sequence": _FieldSpec(
        "select", choices=("RGB", "RBG", "GRB", "GBR", "BRG", "BGR"), restart_required=True
    ),
    "gpio_slowdown": _FieldSpec("int", restart_required=True),
    "pwm_bits": _FieldSpec("int", restart_required=True),
    "pwm_lsb_nanoseconds": _FieldSpec("int", restart_required=True),
    "disable_hardware_pulsing": _FieldSpec("bool", restart_required=True),
    "pixel_mapper": _FieldSpec("str", restart_required=True),
    "limit_refresh_rate_hz": _FieldSpec("int", restart_required=True),
}

#: Mirrors NightModeConfig's own *editable* fields (config.py) -- not all
#: of them: `start`/`end` are derived `datetime.time` objects
#: (`field(init=False)`), computed by `__post_init__` from `start_time`/
#: `end_time` purely so the app never re-parses the strings itself. They
#: aren't JSON-serialisable and aren't a config value a person sets
#: directly, so unlike every other section here, this one can't just
#: `dataclasses.asdict()` the whole dataclass for its payload (see
#: _night_mode_payload). None of these are restart_required -- night mode
#: is polled live, nothing here is baked into a constructed object the
#: way panel's fields are.
_NIGHT_MODE_FIELDS: dict[str, _FieldSpec] = {
    "enabled": _FieldSpec("bool"),
    "start_time": _FieldSpec("str"),
    "end_time": _FieldSpec("str"),
    "dim_brightness": _FieldSpec("int"),
    "suppress_scope": _FieldSpec("select", choices=("tracked", "all")),
    "cooldown_minutes": _FieldSpec("float"),
}

#: WifiConfig only models one field -- ssid/password/country live in the
#: same [wifi] TOML table but are read directly out of the raw dict by
#: scoreboard-provision (predates this dataclass, #133) and deliberately
#: NOT exposed here: actually setting up a network is setup_server.py's
#: job (the offline-first captive-portal page, #132), not this one. This
#: only tunes how long a join attempt (boot-time or live, #133) waits
#: before deciding it failed.
_WIFI_FIELDS: dict[str, _FieldSpec] = {
    "connect_timeout_seconds": _FieldSpec("float"),
}


def _audio_payload(settings: Settings) -> dict[str, object]:
    return {"type": "config", "section": "audio", "data": dataclasses.asdict(settings.audio)}


def _scoreboard_payload(settings: Settings) -> dict[str, object]:
    return {
        "type": "config",
        "section": "scoreboard",
        "data": dataclasses.asdict(settings.scoreboard),
    }


def _status_payload(settings: Settings) -> dict[str, object]:
    data = dataclasses.asdict(settings.status)
    # What the board is actually called right now (the saved name only takes
    # effect once applied), so the page can show the real address.
    data["board_name"] = current_hostname()
    return {"type": "config", "section": "status", "data": data}


def _panel_payload(settings: Settings) -> dict[str, object]:
    return {"type": "config", "section": "panel", "data": dataclasses.asdict(settings.panel)}


def _night_mode_payload(settings: Settings) -> dict[str, object]:
    nm = settings.night_mode
    return {
        "type": "config",
        "section": "night_mode",
        "data": {
            "enabled": nm.enabled,
            "start_time": nm.start_time,
            "end_time": nm.end_time,
            "dim_brightness": nm.dim_brightness,
            "suppress_scope": nm.suppress_scope,
            "cooldown_minutes": nm.cooldown_minutes,
        },
    }


def _holiday_payload(settings: Settings) -> dict[str, object]:
    """``[holiday]`` plus the registry it picks from (#238).

    ``available`` comes from ``HOLIDAYS`` itself, so a holiday added there
    gets its checkbox on this page with no frontend change.
    """
    cfg = settings.holiday
    return {
        "type": "config",
        "section": "holiday",
        "data": {
            "enabled": cfg.enabled,
            "themes": list(cfg.themes),
            "flyby_frequency": cfg.flyby_frequency,
        },
        "available": [
            {"name": h.name, "label": h.label, "window": h.window} for h in HOLIDAYS.values()
        ],
        "frequencies": [
            {"name": name, "label": f.label, "description": f.description}
            for name, f in FLYBY_FREQUENCIES.items()
        ],
    }


def _football_rotation_payload(settings: Settings) -> dict[str, object]:
    """Football's own settings: its two timers, the page length, the screen lengths and the
    toggles (#422, #443 to #445). Which screens football shows between games is the one mixed
    ``[[rotation]]`` list now (epic #470), saved through the ``rotation`` section."""
    cfg = settings.football
    return {
        "type": "config",
        "section": "football_rotation",
        "data": {
            "final_hold_minutes": cfg.final_hold_minutes,
            "countdown_minutes": cfg.countdown_minutes,
            "page_seconds": cfg.page_seconds,
            "timings": {n: getattr(cfg, f"{n}_seconds") for n in FOOTBALL_TIMING_RANGES},
            "show_countdown": cfg.show_countdown,
            "show_bye": cfg.show_bye,
            "show_final": cfg.show_final,
            "show_redzone": cfg.show_redzone,
            # The college settings (#565) ride in the same section: they are ``[football]`` too.
            "college_poll": cfg.college_poll,
            "college_scores": cfg.college_scores,
            "upset_alert": cfg.upset_alert,
            "upset_seconds": cfg.upset_seconds,
            "upset_min_gap": cfg.upset_min_gap,
            "cfp_field": cfg.cfp_field,
            "champion_screen": cfg.champion_screen,
        },
        "college": {
            "polls": list(COLLEGE_POLL_CHOICES),
            "scores": list(COLLEGE_SCORES_CHOICES),
            "upset_seconds": [UPSET_SECONDS_MIN, UPSET_SECONDS_MAX],
            "upset_min_gap": [1, 25],
            "cfp_field": [CFP_FIELD_MIN, CFP_FIELD_MAX],
        },
        "timing_ranges": {n: list(r) for n, r in FOOTBALL_TIMING_RANGES.items()},
    }


def _wifi_payload(settings: Settings) -> dict[str, object]:
    return {"type": "config", "section": "wifi", "data": dataclasses.asdict(settings.wifi)}


def _rotation_payload(settings: Settings) -> dict[str, object]:
    return {
        "type": "config",
        "section": "rotation",
        "data": [dataclasses.asdict(entry) for entry in settings.rotation],
    }


def _integrations_live() -> dict[str, Any]:
    """What only the running board knows: the MQTT line and the last events sent."""
    live = INTEGRATIONS_PROVIDER() if INTEGRATIONS_PROVIDER is not None else {}
    return {"mqtt_status": live.get("mqtt_status", ""), "recent": live.get("recent", [])}


def _integrations_payload(settings: Settings) -> dict[str, object]:
    """The Integrations tab (#660): broker, alert profiles and event switches in one message.

    The broker password is never sent, only whether one is set. ``profiles`` is the effective list
    (shipped rows with the owner's laid over them); ``custom`` marks a row the owner has written.
    """
    mqtt = settings.mqtt
    shipped = {p.name for p in alerts_mod.DEFAULT_PROFILES}
    own = {p.name: p for p in settings.alerts.profiles}
    effective = alerts_mod.profiles_by_name(settings.alerts.profiles)
    return {
        "type": "config",
        "section": "integrations",
        "data": {
            "mqtt": {
                "enabled": mqtt.enabled,
                "host": mqtt.host,
                "port": mqtt.port,
                "username": mqtt.username,
                "password_set": bool(mqtt.password),
                "tls": mqtt.tls,
                "discovery": mqtt.discovery,
                "discovery_prefix": mqtt.discovery_prefix,
                "base_topic": mqtt.base_topic,
            },
            "events": {
                "enabled": settings.integrations.enabled,
                "lead_only": settings.integrations.lead_only,
                "disabled": list(settings.integrations.disabled),
            },
            "alerts": {
                "enabled": settings.alerts.enabled,
                "profiles": [
                    {
                        "name": p.name,
                        "icon": p.icon,
                        "color": events_mod.color_hex(p.color),
                        "seconds": p.seconds,
                        "sound": p.sound,
                        "night_mode": p.night_mode,
                        "shipped": p.name in shipped,
                        "custom": p.name in own,
                    }
                    for p in effective.values()
                ],
            },
            "live": _integrations_live(),
        },
        "available": {
            "events": list(events_mod.EVENTS),
            "icons": list(alerts_mod.ICONS),
            "custom_icons": {n: list(rows) for n, rows in alert_icon_store.list_icons().items()},
            "seconds": [alerts_mod.SECONDS_MIN, alerts_mod.SECONDS_MAX],
            "profiles_max": alerts_mod.PROFILES_MAX,
            "text_max": alerts_mod.TEXT_MAX,
            "title_max": alerts_mod.TITLE_MAX,
        },
    }


def _stocks_payload(settings: Settings) -> dict[str, object]:
    """The stock ticker's settings (``stocks.py``) and the bounds the page enforces."""
    cfg = settings.stocks
    return {
        "type": "config",
        "section": "stocks",
        "data": {
            "symbols": list(cfg.symbols),
            "refresh_seconds": cfg.refresh_seconds,
            "speed": cfg.speed,
        },
        "available": {
            "max": stocks_mod.STOCKS_MAX,
            "symbol_max": stocks_mod.SYMBOL_MAX_LENGTH,
            "refresh": [stocks_mod.REFRESH_MIN, stocks_mod.REFRESH_MAX],
            "speed": [stocks_mod.SPEED_MIN, stocks_mod.SPEED_MAX],
        },
    }


def _dates_payload(settings: Settings) -> dict[str, object]:
    """The owner's important dates (#524), as the page edits them: ``date`` as ``YYYY-MM-DD`` (what
    its date picker holds). ``available`` is the bounds the page enforces as the owner types."""
    return {
        "type": "config",
        "section": "dates",
        "data": {
            "dates": [
                {
                    "date": entry.date.isoformat(),
                    "text": entry.text,
                    "icon": entry.icon,
                    "repeat": entry.repeat,
                    "show_years": entry.show_years,
                    "days_before": entry.days_before,
                }
                for entry in settings.dates
            ]
        },
        "available": {
            "icons": list(DATE_ICONS),
            "text_max": DATE_TEXT_MAX,
            "days_before": [DAYS_BEFORE_MIN, DAYS_BEFORE_MAX],
            "days_before_default": DAYS_BEFORE_DEFAULT,
        },
        "max": DATES_MAX,
    }


def _update_payload(settings: Settings | None = None) -> dict[str, object]:
    settings = settings or Settings.load(CONFIG_PATH)
    state = updater.read_state()
    return {
        "type": "config",
        "section": "update",
        "data": {
            "installed": state.get("installed") or "unknown (factory image)",
            "latest": state.get("latest") or "",
            "checked_at": state.get("checked_at") or "",
            "error": state.get("error") or "",
            "reason": state.get("reason") or "",
            "available": bool(state.get("available")),
            "applicable": bool(state.get("applicable")),
            "last_apply": (state.get("last_apply") or {}).get("detail") or "",
            "image_changes": state.get("image_changes"),
            # Which branch's releases this board follows, and the branches
            # the last check saw releases for (#341).
            "branch": settings.update.branch,
            "auto_apply": settings.update.auto_apply,
            "channels": state.get("channels") or [updater.STABLE_BRANCH],
        },
    }


def _horn_list_payload() -> dict[str, object]:
    return {"type": "horn_list", "horns": _list_uploaded_horns()}


def _cache_payload() -> dict[str, object]:
    """What the board has cached (``cache_view``), read-only, for the Cache tab."""
    try:
        items = CACHE_ITEMS() if CACHE_ITEMS is not None else []
    except RuntimeError:  # a dict changed size while it was copied: the next ask will do
        items = []
    return {"type": "cache", "items": items}


def _snapshot_payload() -> dict[str, object]:
    """ScoreboardApp.status_snapshot()'s dict, handed straight through --
    same "this module has no idea what a scene or a game is" relationship
    status_server.py's own snapshot parameter had. An empty dict (no
    provider configured -- local dev, tests, or the plain `main()` CLI
    entry point) is a valid, harmless payload; the frontend just shows
    nothing rather than "waiting..." forever.
    """
    return {
        "type": "snapshot",
        "data": SNAPSHOT_PROVIDER() if SNAPSHOT_PROVIDER is not None else {},
    }


async def _broadcast(payload: dict[str, object]) -> None:
    raw = json.dumps(payload)
    # A snapshot, not a live iteration over _clients -- a connection can
    # close (and remove itself, see _handle's finally) while this awaits,
    # which would otherwise be mutating the set mid-loop.
    for client in list(_clients):
        with contextlib.suppress(websockets.exceptions.ConnectionClosed):
            await client.send(raw)


# -- logs tab (#197) -----------------------------------------------------------

_LOG_LEVELS = {"DEBUG": 7, "INFO": 6, "WARNING": 4, "ERROR": 3, "CRITICAL": 2}
#: "<date> <time> LEVEL   name: message" -- __main__.py's logging.basicConfig format.
_LOG_LEVEL_RE = re.compile(r"^\S+ \S+ (DEBUG|INFO|WARNING|ERROR|CRITICAL)\b")


def _parse_journal_line(raw: bytes | str) -> dict[str, object] | None:
    """One `journalctl -o json` line -> {cursor, t (epoch ms), level (syslog
    priority, lower = worse), msg}, or None for anything unparseable."""
    try:
        fields = json.loads(raw)
        message = fields.get("MESSAGE", "")
        if isinstance(message, list):  # journald encodes non-UTF-8 bodies as byte arrays
            message = bytes(message).decode("utf-8", "replace")
        message = str(message)
        priority = int(fields.get("PRIORITY", 6))
        millis = int(fields["__REALTIME_TIMESTAMP"]) // 1000
    except (ValueError, TypeError, KeyError, AttributeError):
        return None
    match = _LOG_LEVEL_RE.match(message)
    return {
        "cursor": str(fields.get("__CURSOR", "")),
        "t": millis,
        "level": _LOG_LEVELS[match.group(1)] if match else priority,
        "msg": message,
    }


def _journal_argv(*extra: str) -> list[str]:
    return [*JOURNAL_COMMAND, "-u", LOG_UNIT, "-o", "json", "--no-pager", *extra]


async def _log_backlog() -> list[dict[str, object]]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *_journal_argv("-n", str(LOG_BACKLOG_LINES)),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
    except (OSError, TimeoutError) as exc:
        log.warning("Could not read the journal backlog: %s", exc)
        return []
    entries = (_parse_journal_line(line) for line in out.splitlines())
    return [entry for entry in entries if entry is not None]


async def _broadcast_to_log_subscribers(payload: dict[str, object]) -> None:
    raw = json.dumps(payload)
    for client in list(_log_subscribers):
        with contextlib.suppress(websockets.exceptions.ConnectionClosed):
            await client.send(raw)


async def _follow_logs() -> None:
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *_journal_argv("-n", "0", "-f"),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=1024 * 1024,
        )
        assert proc.stdout is not None
        while line := await proc.stdout.readline():
            entry = _parse_journal_line(line)
            if entry is not None:
                await _broadcast_to_log_subscribers({"type": "logs", "entries": [entry]})
        error = {"type": "error", "section": "logs", "message": "the log stream ended"}
        await _broadcast_to_log_subscribers(error)
    except OSError as exc:
        error = {"type": "error", "section": "logs", "message": f"cannot run journalctl: {exc}"}
        await _broadcast_to_log_subscribers(error)
    except ValueError as exc:  # a single line longer than the reader's limit
        log.warning("Log follower stopped: %s", exc)
    finally:
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()


async def _stop_log_follower() -> None:
    global _log_task
    task, _log_task = _log_task, None
    if task is not None and not task.done():
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def _subscribe_logs(connection: ServerConnection) -> None:
    global _log_task
    _log_subscribers.add(connection)
    if _log_task is None or _log_task.done():
        _log_task = asyncio.create_task(_follow_logs())
    backlog = await _log_backlog()
    await connection.send(json.dumps({"type": "logs", "backlog": True, "entries": backlog}))


async def _unsubscribe_logs(connection: ServerConnection) -> None:
    _log_subscribers.discard(connection)
    if not _log_subscribers:
        await _stop_log_follower()


# -- live view (#268) ----------------------------------------------------------


def _frame_payload(frame: Frame) -> dict[str, object]:
    return {
        "type": "frame",
        "width": frame.width,
        "height": frame.height,
        "brightness": frame.brightness,
        "captured_at": frame.captured_at.isoformat(),
        "data": base64.b64encode(frame.pixels).decode("ascii"),
    }


async def _subscribe_frames(connection: ServerConnection) -> None:
    global _last_frame_sent
    if MIRROR is None:
        error = {"type": "error", "section": "live_view", "message": "no live panel to mirror"}
        await connection.send(json.dumps(error))
        return
    frame = MIRROR.latest()
    if _frame_subscribers and frame is not None:
        # Someone's already watching, so the last snapshot is current.
        await connection.send(json.dumps(_frame_payload(frame)))
    else:
        # Nobody was: whatever snapshot is left over may be long stale.
        _last_frame_sent = frame.seq if frame is not None else 0
        MIRROR.requested = True
    _frame_subscribers.add(connection)
    MIRROR.watching = True


def _refresh_frame() -> None:
    if MIRROR is not None:
        MIRROR.requested = True


def _unsubscribe_frames(connection: ServerConnection) -> None:
    _frame_subscribers.discard(connection)
    if not _frame_subscribers and MIRROR is not None:
        MIRROR.watching = False


async def _watch_frames() -> None:
    global _last_frame_sent
    while True:
        frame = MIRROR.latest() if MIRROR is not None and _frame_subscribers else None
        if frame is not None and frame.seq > _last_frame_sent:
            _last_frame_sent = frame.seq
            raw = json.dumps(_frame_payload(frame))
            for client in list(_frame_subscribers):
                with contextlib.suppress(websockets.exceptions.ConnectionClosed):
                    await client.send(raw)
        await asyncio.sleep(FRAME_POLL_SECONDS)


async def _send_version(connection: ServerConnection) -> None:
    value = installed_version() or "unknown (factory image)"
    await connection.send(json.dumps({"type": "version", "value": value}))


async def _send_audio_config(
    connection: ServerConnection, settings: Settings | None = None
) -> None:
    settings = settings or Settings.load(CONFIG_PATH)
    await connection.send(json.dumps(_audio_payload(settings)))


async def _send_rotation_config(
    connection: ServerConnection, settings: Settings | None = None
) -> None:
    settings = settings or Settings.load(CONFIG_PATH)
    await connection.send(json.dumps(_rotation_payload(settings)))


async def _send_scoreboard_config(
    connection: ServerConnection, settings: Settings | None = None
) -> None:
    settings = settings or Settings.load(CONFIG_PATH)
    await connection.send(json.dumps(_scoreboard_payload(settings)))


async def _send_horn_list(connection: ServerConnection) -> None:
    await connection.send(json.dumps(_horn_list_payload()))


async def _send_status_config(
    connection: ServerConnection, settings: Settings | None = None
) -> None:
    settings = settings or Settings.load(CONFIG_PATH)
    await connection.send(json.dumps(_status_payload(settings)))


async def _send_panel_config(
    connection: ServerConnection, settings: Settings | None = None
) -> None:
    settings = settings or Settings.load(CONFIG_PATH)
    await connection.send(json.dumps(_panel_payload(settings)))


async def _send_night_mode_config(
    connection: ServerConnection, settings: Settings | None = None
) -> None:
    settings = settings or Settings.load(CONFIG_PATH)
    await connection.send(json.dumps(_night_mode_payload(settings)))


async def _send_holiday_config(
    connection: ServerConnection, settings: Settings | None = None
) -> None:
    settings = settings or Settings.load(CONFIG_PATH)
    await connection.send(json.dumps(_holiday_payload(settings)))


async def _send_wifi_config(connection: ServerConnection, settings: Settings | None = None) -> None:
    settings = settings or Settings.load(CONFIG_PATH)
    await connection.send(json.dumps(_wifi_payload(settings)))


async def _send_football_rotation_config(
    connection: ServerConnection, settings: Settings | None = None
) -> None:
    settings = settings or Settings.load(CONFIG_PATH)
    await connection.send(json.dumps(_football_rotation_payload(settings)))


def _teams_payload(settings: Settings) -> dict[str, object]:
    """The ranked list of teams, hockey and football mixed, rank 1 first (epic #470).

    ``available`` is what the page may offer, from each sport's own table so the page has no
    second list to drift: hockey as abbreviations (the page already knows their names), football
    with names. ``max`` is the cap the server enforces.
    """
    return {
        "type": "config",
        "section": "teams",
        "data": {"teams": [{"sport": e.sport, "team": e.team} for e in settings.teams]},
        "available": {
            "hockey": sorted(TEAM_COLORS),
            "football": [
                {"abbrev": a, "name": name} for a, name in football_teams.NIGHT_SLOTS.items()
            ]
            + [
                {"abbrev": t.abbrev, "name": f"{t.city} {t.nickname}"}
                for t in sorted(football_teams.TEAMS.values(), key=lambda t: (t.city, t.nickname))
            ],
            "college_slots": [
                {"abbrev": a, "name": name} for a, name in football_teams.COLLEGE_SLOTS.items()
            ],
        },
        "max": TEAMS_MAX,
    }


async def _send_teams_config(
    connection: ServerConnection, settings: Settings | None = None
) -> None:
    settings = settings or Settings.load(CONFIG_PATH)
    await connection.send(json.dumps(_teams_payload(settings)))


def _college_teams_payload() -> dict[str, object]:
    """The FBS table as conferences with their teams (#543), for the college picker."""
    return {"type": "config", "section": "college_teams", "data": _college_list.payload}


async def _send_college_teams(connection: ServerConnection) -> None:
    """Send the cached list (``ready: false`` until there is one) and, if it is due, start the
    fetch on a worker thread: a connect never waits on ESPN. The page gets the list by broadcast
    when it lands."""
    global _college_task
    await connection.send(json.dumps(_college_teams_payload()))
    if _college_list.due(COLLEGE_SOURCE) and (_college_task is None or _college_task.done()):
        _college_task = asyncio.create_task(_load_college_teams())


async def _load_college_teams() -> None:
    source = COLLEGE_SOURCE
    if source is None:
        return
    if await asyncio.to_thread(_college_list.refresh, source) and _clients:
        await _broadcast(_college_teams_payload())


async def _send_dates_config(
    connection: ServerConnection, settings: Settings | None = None
) -> None:
    settings = settings or Settings.load(CONFIG_PATH)
    await connection.send(json.dumps(_dates_payload(settings)))


async def _send_stocks_config(
    connection: ServerConnection, settings: Settings | None = None
) -> None:
    settings = settings or Settings.load(CONFIG_PATH)
    await connection.send(json.dumps(_stocks_payload(settings)))


async def _send_integrations_config(
    connection: ServerConnection, settings: Settings | None = None
) -> None:
    settings = settings or Settings.load(CONFIG_PATH)
    await connection.send(json.dumps(_integrations_payload(settings)))


async def _send_snapshot(connection: ServerConnection) -> None:
    await connection.send(json.dumps(_snapshot_payload()))


async def _send_update_config(
    connection: ServerConnection, settings: Settings | None = None
) -> None:
    await connection.send(json.dumps(_update_payload(settings)))


def _start_update_unit(action: str) -> None:
    """Same mechanism as status_server.py's own ``_start_update_unit`` --
    duplicated rather than imported, same "hardcoded per-thing, not shared
    yet" call as every other section here. Fire-and-forget: the actual
    check/apply happens in the unit's own process, on its own schedule;
    ``_watch_update_state`` is what notices and reports the result, not
    this call returning.
    """
    unit = {
        "check": "scoreboard-update-now.service",
        "apply": "scoreboard-update-apply.service",
    }[action]
    try:
        subprocess.run(
            ["systemctl", "start", "--no-block", unit], check=False, capture_output=True, timeout=30
        )
    except (subprocess.SubprocessError, OSError) as exc:
        log.warning("Could not start %s: %s", unit, exc)


def _reboot() -> None:
    """Same mechanism as status_server.py's own ``_reboot_board``."""
    try:
        subprocess.run(["systemctl", "reboot"], check=False, capture_output=True, timeout=120)
    except (subprocess.SubprocessError, OSError) as exc:
        log.warning("Could not reboot: %s", exc)


def _shutdown() -> None:
    """Power the board off (``systemctl poweroff``); it stays off until
    someone physically power-cycles it, unlike ``_reboot``."""
    try:
        subprocess.run(["systemctl", "poweroff"], check=False, capture_output=True, timeout=120)
    except (subprocess.SubprocessError, OSError) as exc:
        log.warning("Could not shut down: %s", exc)


def _current_horn(settings: Settings) -> GoalHornPlayer:
    return GoalHornPlayer.default(
        device=settings.audio.device,
        horn_dir=settings.audio.horn_dir,
        enabled=settings.audio.enabled,
        volume=settings.audio.volume,
        ding=settings.audio.ding,
        wah_wah=settings.audio.wah_wah,
    )


def _apply_audio_volume() -> None:
    """Push a freshly-saved [audio] volume to the ALSA mixer right away (#187),
    so the slider takes effect without an extra "Test horn" click. Same
    enabled-gating and background-thread reasoning as _test_horn() below;
    called from _handle_save right after an "audio" section save succeeds.
    """
    settings = Settings.load(CONFIG_PATH)
    horn = _current_horn(settings)
    if horn.enabled:
        horn.apply_volume()


def _test_horn() -> tuple[bool, str]:
    """Play the goal horn on demand, from the Audio section (#178).

    Builds its own GoalHornPlayer from a fresh disk read, same as every
    other section here loads Settings fresh -- deliberately not routed
    through a live ScoreboardApp (the way SNAPSHOT_PROVIDER is): playback
    is a fire-and-forget subprocess call (GoalHornPlayer.play() launches
    aplay via Popen, never waits on it), with no rendering state to
    coordinate with, so there's nothing a live app connection would add
    here -- and it means the test button also works with no live app
    attached (local dev), the same as every config section already does.
    Plays whatever's currently configured as the favourite's own horn
    (falling back to the shipped default), matching what a real goal
    would actually play; returns ``(played, reason)``: whether playback
    actually launched (False if audio is disabled or no horn file --
    including the shipped default -- could be found), and, when a missing
    or failing player is why, the words for it (else "").

    Also applies the configured volume first, when enabled (#187) -- this
    runs on AdminServer's own background thread, not ScoreboardApp's
    render-loop thread, so apply_volume()'s blocking `amixer` call is safe
    here the way it wouldn't be from app.py's own settings-reload path (see
    the comment there). Gated on enabled the same way play() itself already
    is, so a disabled board's Test horn still touches nothing (matching
    test_horn_test_reports_not_played_when_audio_disabled's own "needs no
    fake runner at all" invariant).
    """
    settings = Settings.load(CONFIG_PATH)
    horn = _current_horn(settings)
    if horn.enabled:
        horn.apply_volume()
    played = horn.play()
    return played, horn.last_error


def _looks_like_mp3(raw: bytes) -> bool:
    """Cheap MP3 sniff: an MPEG audio frame sync, after any ID3v2 tag.

    No MP3 decoder in the stdlib and none worth a runtime dependency just
    to validate an upload; mpg123 itself skips junk it can't decode at
    playback, so this only has to tell MP3 from not-MP3. Not verified
    against a real board (#4).
    """
    pos = 0
    if raw[:3] == b"ID3" and len(raw) >= 10:
        size = 0
        for b in raw[6:10]:  # ID3v2 size is a 4x7-bit syncsafe integer
            size = (size << 7) | (b & 0x7F)
        pos = 10 + size
    head = raw[pos : pos + 2]
    return len(head) == 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0 and (head[1] & 0x06) != 0


#: The sound slots the Audio tab offers (#612), by the key the page sends: the primary slot of
#: each sport (hockey's horn, the NFL's and college's touchdown and field goal), and the one
#: secondary sound. The file stem is fixed; no team name ever reaches a path.
HORN_SLOTS: dict[str, str] = {
    "default": DEFAULT_STEM,
    "fb_td": football_default_stem("td"),
    "fb_fg": football_default_stem("fg"),
    "cfb_td": college_stem("td"),
    "cfb_fg": college_stem("fg"),
    "ding": DING_STEM,
    "wah_wah": WAH_WAH_STEM,
}


def _horn_stem(team: object) -> str:
    """The on-disk stem for a sound slot key (``HORN_SLOTS``). Raises ValueError with a message
    fit to show; the one place "is this key legal" is decided, shared by upload/list/delete/
    play/download (#193, #208, #211)."""
    if isinstance(team, str) and team in HORN_SLOTS:
        return HORN_SLOTS[team]
    # An alert profile's sound (#657): ``alert_<slug>``, the slug being a profile-name slug.
    if (
        isinstance(team, str)
        and team.startswith(ALERT_STEM_PREFIX)
        and ALERT_SOUND_RE.match(team[len(ALERT_STEM_PREFIX) :])
    ):
        return team
    raise ValueError(f"unknown sound {team!r}")


def _save_alert_icon(profile: object, data_b64: object) -> tuple[str, ...]:
    """Turn an uploaded picture into the profile's 9x9 icon and store it. Raises ValueError with
    a message fit to show. The profile name is validated as a slug, so nothing client-supplied
    becomes part of a path."""
    if not alert_icon_store.valid_slug(profile):
        raise ValueError("profile name must be 1-20 lowercase letters, digits or underscores")
    if not isinstance(data_b64, str):
        raise ValueError("missing file data")
    try:
        raw = base64.b64decode(data_b64, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("file data is not valid base64") from None
    try:
        rows = alert_icon_store.rows_from_image(raw)
    except ValueError:
        raise
    except Exception:  # a decoder surprise must not kill the socket handler
        log.exception("alert icon conversion failed")
        raise ValueError("could not process the image") from None
    assert isinstance(profile, str)
    alert_icon_store.save(profile, rows)
    return rows


def _save_horn(team: object, data_b64: object) -> tuple[str, Normalized]:
    """Validate, loudness-normalise (#322) and store an uploaded horn, WAV or
    MP3 (#193, #208), always as a WAV; returns the file name and what was done.

    ``team`` is a slot key from ``HORN_SLOTS``, which keeps the file name off the wire --
    nothing client-supplied ever becomes part of a path. Written
    atomically into the persistent upload directory that
    ``audio.default_directories()`` already searches, so GoalHornPlayer
    needs no new mechanism. Raises ValueError with a message fit to show.
    """
    stem = _horn_stem(team)
    if not isinstance(data_b64, str):
        raise ValueError("missing file data")
    try:
        raw = base64.b64decode(data_b64, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("file data is not valid base64") from None
    if not raw:
        raise ValueError("file is empty")
    if len(raw) > HORN_MAX_BYTES:
        raise ValueError(f"file is too large (max {HORN_MAX_BYTES // (1024 * 1024)} MB)")
    try:
        result = normalize(raw, _looks_like_mp3(raw))
    except ValueError:
        raise
    except Exception:  # a decoder/maths surprise must not kill the socket handler
        log.exception("horn normalisation failed")
        raise ValueError("could not process the audio file") from None
    raw, ext = result.wav, ".wav"
    name = f"{stem}{ext}"
    directory = upload_directory()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        tmp = directory / f".{name}.tmp"
        tmp.write_bytes(raw)
        tmp.replace(directory / name)
        # path_for() prefers .wav within a directory, so a stale one of the
        # other format would shadow this upload.
        for other in HORN_EXTENSIONS:
            if other != ext:
                (directory / f"{stem}{other}").unlink(missing_ok=True)
    except OSError as exc:
        raise ValueError(f"could not store the file: {exc.strerror or exc}") from None
    return name, result


def _list_uploaded_horns() -> list[dict[str, str]]:
    """Every horn actually uploaded via the admin page, for the "Custom
    goal horns" list (#211's follow-up to #193/#208) -- a team's own
    shipped/baked-in horn (if any) and the shipped default asset are never
    listed here, only what's sitting in the writable upload_directory(),
    since those are the only ones a Delete button can meaningfully revert
    (deleting one just removes this override; path_for() then falls back
    to whatever's baked into the image, same as if it were never
    uploaded). "default" always sorts first, then teams in TEAM_COLORS'
    own order -- matches the upload dropdown's own stem precedence.
    """
    directory = upload_directory()
    if not directory.is_dir():
        return []
    horns: list[dict[str, str]] = []
    for team, stem in HORN_SLOTS.items():
        for ext in HORN_EXTENSIONS:
            path = directory / f"{stem}{ext}"
            if path.is_file():
                horns.append({"team": team, "filename": path.name})
                break
    for path in sorted(directory.glob(f"{ALERT_STEM_PREFIX}*")):  # alert profile sounds (#657)
        if path.suffix.lower() in HORN_EXTENSIONS and path.is_file():
            try:
                _horn_stem(path.stem)
            except ValueError:
                continue
            horns.append({"team": path.stem, "filename": path.name})
    return horns


def _delete_horn(team: object) -> bool:
    """Remove an uploaded horn (#211's follow-up), reverting to whatever
    path_for() finds next -- a team's own shipped horn if the image has
    one, otherwise the shipped default asset. Raises ValueError for an
    invalid team key, same as _save_horn. Returns whether a file actually
    existed to delete (expected to always be True in practice, since the
    admin page only ever offers Delete for a row _list_uploaded_horns()
    already found on disk).
    """
    stem = _horn_stem(team)
    directory = upload_directory()
    deleted = False
    for ext in HORN_EXTENSIONS:
        path = directory / f"{stem}{ext}"
        if path.is_file():
            path.unlink()
            deleted = True
    return deleted


_HORN_DOWNLOAD_NAMES = {
    "default": "hockey-horn",
    "fb_td": "football-touchdown",
    "fb_fg": "football-field-goal",
    "cfb_td": "college-touchdown",
    "cfb_fg": "college-field-goal",
    "ding": "secondary-sound",
    "wah_wah": "opponent-scores-sound",
}


def _read_horn(team: object) -> tuple[str, bytes]:
    """The uploaded horn for ``team`` as ``(download file name, bytes)`` --
    the reverse of _save_horn, behind the Download button. Only the upload
    directory is read (shipped files are out of scope), and the path comes
    from _horn_stem plus a fixed extension, never from the client. Raises
    ValueError with a message fit to show, for an unknown team or no
    uploaded file.
    """
    stem = _horn_stem(team)
    directory = upload_directory()
    for ext in HORN_EXTENSIONS:
        path = directory / f"{stem}{ext}"
        if path.is_file():
            try:
                raw = path.read_bytes()
            except OSError as exc:
                raise ValueError(f"could not read the file: {exc.strerror or exc}") from None
            return f"{_HORN_DOWNLOAD_NAMES.get(str(team), stem)}{ext}", raw
    raise ValueError(f"no uploaded horn for {team}")


def _play_named_horn(settings: Settings, team: object) -> tuple[bool, str]:
    """Play a specific horn by key (#211's follow-up), not just whichever
    one the favourite currently resolves to (_test_horn's own job) -- same
    enabled-gating/volume-apply/background-thread reasoning as _test_horn.
    Raises ValueError for an invalid team key, same as _save_horn/
    _delete_horn.

    GoalHornPlayer.play() takes a team abbreviation and, on no match,
    falls back to DEFAULT_STEM itself -- passing the literal string
    "default" through unchanged still plays the right file, because
    path_for()'s first lookup ("DEFAULT", upper-cased) never matches a
    real stored stem and its second lookup is DEFAULT_STEM itself.
    Verified by reading path_for()'s own two-tier loop, not assumed; a
    test locks this in rather than leaving it an accident of that
    fallback behaviour.

    Returns ``(played, reason)`` -- ``reason`` is only meaningful when
    ``played`` is False. GoalHornPlayer.play() itself only ever returns a
    bare bool (enabled/no-file/subprocess-launch-failure all collapse to
    the same False), which is exactly what #213's own follow-up flagged:
    the admin page showed one fixed "check Audio is enabled" message
    regardless of which of those three actually happened, so a report of
    "it's enabled and I still get that message" couldn't be told apart
    from a genuinely-disabled board, a missing upload, or (verified live
    in this project's own dev sandbox while building #213) aplay/mpg123
    not even being on PATH. The three checks here mirror play()'s own,
    in the same order, purely to label *which* one is why -- they don't
    change what actually gets played.
    """
    _horn_stem(team)  # validates: raises ValueError for the caller to catch
    horn = _current_horn(settings)
    if not horn.enabled:
        return False, "Audio is disabled in the Audio section."
    horn.apply_volume()
    if team == "ding":
        found, played = horn.ding_path(), horn.play_ding(force=True)
    elif team == "wah_wah":
        found, played = horn.wah_wah_path(), horn.play_wah_wah(force=True)
    elif isinstance(team, str) and team.startswith(ALERT_STEM_PREFIX):
        # An alert profile's sound, played the way the board plays it (``play_alert``: the
        # upload, else the ding), so the preview is what an alert will sound like.
        sound = team[len(ALERT_STEM_PREFIX) :]
        found, played = horn.alert_path(sound), horn.play_alert(sound)
    elif team == "default":
        found, played = horn.path_for(), horn.play()
    else:
        college = team.startswith("cfb_")
        kind = team.rsplit("_", 1)[1]
        found, played = horn.football_path(kind, college), horn.play_football(kind, college)
    if found is None:
        return False, "No sound file found for this slot, and no default is available."
    if played:
        return True, ""
    return (
        False,
        horn.last_error or "The player command failed to launch -- check the board's logs.",
    )


async def _watch_update_state() -> None:
    """Broadcast a fresh update config to every client whenever
    updater.STATE_FILE changes -- the actual point of story 4. check()/
    apply() run out of process and write that file on their own schedule;
    this is what turns "the file changed" into "the page updated itself",
    without the admin page (or a person) ever having to ask again.
    """
    last_mtime: float | None = None
    while True:
        try:
            mtime = updater.STATE_FILE.stat().st_mtime
        except OSError:
            mtime = None
        if mtime != last_mtime:
            last_mtime = mtime
            if _clients:
                await _broadcast(_update_payload())
        await asyncio.sleep(UPDATE_POLL_SECONDS)


async def _watch_snapshot() -> None:
    """Broadcast a fresh snapshot to every client whenever it changes (#178
    story 10) -- same shape as _watch_update_state, the proven pattern for
    "this process has no other way to know something changed except
    polling for it". A no-op loop (SNAPSHOT_PROVIDER stays None) in every
    context but a real device: local dev, tests, and the plain `main()`
    CLI entry point have no live ScoreboardApp to ask.
    """
    last: dict[str, str] | None = None
    while True:
        current = SNAPSHOT_PROVIDER() if SNAPSHOT_PROVIDER is not None else None
        if current != last:
            last = current
            if _clients and current is not None:
                await _broadcast(_snapshot_payload())
        await asyncio.sleep(SNAPSHOT_POLL_SECONDS)


def _coerce_scalar_fields(data: object, fields: dict[str, _FieldSpec]) -> dict[str, object]:
    """Validate an incoming save's ``data`` against a section's field specs.
    JSON already carries real types (unlike an HTML form's fields, which
    are always strings) -- there's no `bool("false") == True` trap to guard
    against here the way status_server.py's _coerce_section has to; this
    only ever checks the type (or, for "select", the choice) actually
    received is the right one.
    """
    if not isinstance(data, dict):
        raise ValueError(json.dumps({"data": "must be an object"}))
    errors: dict[str, str] = {}
    for key in data:
        if key not in fields:
            errors[key] = f"unknown field {key!r}"
    for key, spec in fields.items():
        if key not in data:
            continue
        value = data[key]
        if spec.kind == "bool" and not isinstance(value, bool):
            errors[key] = "must be a boolean"
        elif spec.kind == "str" and not isinstance(value, str):
            errors[key] = "must be a string"
        elif spec.kind == "float" and (
            not isinstance(value, (int, float)) or isinstance(value, bool)
        ):
            errors[key] = "must be a number"
        elif spec.kind == "int" and (not isinstance(value, int) or isinstance(value, bool)):
            errors[key] = "must be a whole number"
        elif spec.kind == "select" and value not in spec.choices:
            errors[key] = f"must be one of {', '.join(spec.choices)}"
        elif spec.kind in ("float", "int") and (
            (spec.minimum is not None and value < spec.minimum)
            or (spec.maximum is not None and value > spec.maximum)
        ):
            errors[key] = _range_message(spec)
    if errors:
        raise ValueError(json.dumps(errors))
    return data


def _range_message(spec: _FieldSpec) -> str:
    if spec.minimum is not None and spec.maximum is not None:
        return f"must be between {spec.minimum:g} and {spec.maximum:g}"
    if spec.minimum is not None:
        return f"must be at least {spec.minimum:g}"
    return f"must be at most {spec.maximum:g}"


def _coerce_rotation(data: object) -> list[dict[str, object]]:
    """Validate an incoming save's ``data`` the same way config.py's own
    ``_parse_rotation`` validates a freshly-loaded ``[[rotation]]`` table --
    unknown screen, non-numeric/non-positive seconds -- except a save
    rejects the *whole* list on the first bad row instead of silently
    dropping just that one. ``_parse_rotation`` is right to be forgiving
    about a hand-edited TOML file (a typo there must not stop the board
    booting), but a live edit from this page is different: the person
    editing it should see exactly what's wrong and fix it, not have a row
    silently vanish.
    """
    if not isinstance(data, list):
        raise ValueError(json.dumps({"rotation": "must be a list"}))
    if len(data) > ROTATION_MAX_ROWS:
        raise ValueError(json.dumps({"rotation": f"at most {ROTATION_MAX_ROWS} rows"}))
    entries: list[dict[str, object]] = []
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            raise ValueError(json.dumps({f"row {i + 1}": "must be an object"}))
        screen = item.get("screen")
        if screen not in VALID_ROTATION_SCREENS:
            choices = ", ".join(VALID_ROTATION_SCREENS)
            raise ValueError(json.dumps({f"row {i + 1}": f"screen must be one of {choices}"}))
        seconds = item.get("seconds")
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds <= 0:
            raise ValueError(json.dumps({f"row {i + 1}": "seconds must be a positive number"}))
        entries.append({"screen": screen, "seconds": float(seconds)})
    return entries


#: Bounds for football mode's two timers (minutes), so a typo cannot hold a final for a week.
_FOOTBALL_MINUTES = {"final_hold_minutes": (1.0, 720.0), "countdown_minutes": (1.0, 720.0)}


#: The screens football mode adds by itself, each switchable (#443).
_FOOTBALL_TOGGLES = ("show_countdown", "show_bye", "show_final", "show_redzone")


def _coerce_football_rotation(data: object) -> dict[str, object]:
    """Validate a ``football_rotation`` save: the two timers, the page length, the screen lengths
    and the toggles. A missing key is left alone."""
    if not isinstance(data, dict):
        raise ValueError(json.dumps({"football_rotation": "must be an object"}))
    values: dict[str, object] = {}
    for key, (low, high) in _FOOTBALL_MINUTES.items():
        if key not in data:
            continue
        minutes = data[key]
        if not isinstance(minutes, (int, float)) or isinstance(minutes, bool):
            raise ValueError(json.dumps({key: "must be a number of minutes"}))
        if not low <= minutes <= high:
            raise ValueError(json.dumps({key: f"must be between {low:g} and {high:g}"}))
        values[key] = float(minutes)
    if "page_seconds" in data:
        seconds = data["page_seconds"]
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool):
            raise ValueError(json.dumps({"page_seconds": "must be a number of seconds"}))
        if not 0 <= seconds <= 60:
            raise ValueError(json.dumps({"page_seconds": "must be between 0 and 60"}))
        values["page_seconds"] = float(seconds)
    if "timings" in data:
        timings = data["timings"]
        if not isinstance(timings, dict):
            raise ValueError(json.dumps({"timings": "must be an object"}))
        for name, seconds in timings.items():
            if name not in FOOTBALL_TIMING_RANGES:
                raise ValueError(json.dumps({"timings": f"unknown screen length {name!r}"}))
            _, low, high = FOOTBALL_TIMING_RANGES[name]
            if not isinstance(seconds, (int, float)) or isinstance(seconds, bool):
                raise ValueError(json.dumps({name: "must be a number of seconds"}))
            if not low <= seconds <= high:
                raise ValueError(json.dumps({name: f"must be between {low:g} and {high:g}"}))
            values[f"{name}_seconds"] = float(seconds)
    for key in _FOOTBALL_TOGGLES:
        if key not in data:
            continue
        if not isinstance(data[key], bool):
            raise ValueError(json.dumps({key: "must be true or false"}))
        values[key] = data[key]
    _coerce_college(data, values)
    return values


def _coerce_college(data: dict[str, object], values: dict[str, object]) -> None:
    """The college settings of a ``football_rotation`` save (#565): a poll and a grid filter from
    their choices, the upset alert's switch, length (4-15 s) and minimum gap (1-25 places).
    Rejected outside the range, like ``goal_flash_seconds``; the boot TOML clamps instead."""
    for key, choices in (
        ("college_poll", COLLEGE_POLL_CHOICES),
        ("college_scores", COLLEGE_SCORES_CHOICES),
    ):
        if key in data:
            if data[key] not in choices:
                raise ValueError(json.dumps({key: f"must be one of {', '.join(choices)}"}))
            values[key] = data[key]
    if "champion_screen" in data:
        if not isinstance(data["champion_screen"], bool):
            raise ValueError(json.dumps({"champion_screen": "must be true or false"}))
        values["champion_screen"] = data["champion_screen"]
    if "upset_alert" in data:
        if not isinstance(data["upset_alert"], bool):
            raise ValueError(json.dumps({"upset_alert": "must be true or false"}))
        values["upset_alert"] = data["upset_alert"]
    if "upset_seconds" in data:
        seconds = data["upset_seconds"]
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool):
            raise ValueError(json.dumps({"upset_seconds": "must be a number of seconds"}))
        if not UPSET_SECONDS_MIN <= seconds <= UPSET_SECONDS_MAX:
            msg = f"must be between {UPSET_SECONDS_MIN:g} and {UPSET_SECONDS_MAX:g}"
            raise ValueError(json.dumps({"upset_seconds": msg}))
        values["upset_seconds"] = float(seconds)
    if "upset_min_gap" in data:
        gap = data["upset_min_gap"]
        if not isinstance(gap, int) or isinstance(gap, bool):
            raise ValueError(json.dumps({"upset_min_gap": "must be a whole number"}))
        if not 1 <= gap <= 25:
            raise ValueError(json.dumps({"upset_min_gap": "must be between 1 and 25"}))
        values["upset_min_gap"] = gap
    if "cfp_field" in data:
        size = data["cfp_field"]
        if not isinstance(size, int) or isinstance(size, bool):
            raise ValueError(json.dumps({"cfp_field": "must be a whole number"}))
        if not CFP_FIELD_MIN <= size <= CFP_FIELD_MAX:
            msg = f"must be between {CFP_FIELD_MIN} and {CFP_FIELD_MAX}"
            raise ValueError(json.dumps({"cfp_field": msg}))
        values["cfp_field"] = size


#: The scalar half of ``[holiday]``; ``themes`` is a list, checked by
#: _coerce_holiday itself.
_HOLIDAY_FIELDS: dict[str, _FieldSpec] = {
    "enabled": _FieldSpec("bool"),
    "flyby_frequency": _FieldSpec("select", choices=tuple(FLYBY_FREQUENCIES)),
}


def _coerce_holiday(data: object) -> dict[str, object]:
    """Validate a ``[holiday]`` save (#238).

    Stricter than HolidayConfig's own load-time handling, for the same
    reason as _coerce_rotation: a hand-edited TOML typo must not stop the
    board booting, so the loader warns and repairs (drops unknown themes,
    falls back to the default frequency), but someone editing this page should see
    the mistake rather than have it quietly rewritten.
    """
    if not isinstance(data, dict):
        raise ValueError(json.dumps({"data": "must be an object"}))
    scalars = {k: v for k, v in data.items() if k != "themes"}
    values = dict(_coerce_scalar_fields(scalars, _HOLIDAY_FIELDS))
    if "themes" in data:
        themes = data["themes"]
        if not isinstance(themes, list) or not all(isinstance(t, str) for t in themes):
            raise ValueError(json.dumps({"themes": "must be a list of names"}))
        unknown = [t for t in themes if t not in HOLIDAYS]
        if unknown:
            choices = ", ".join(HOLIDAYS)
            raise ValueError(
                json.dumps({"themes": f"unknown {', '.join(unknown)} (must be from {choices})"})
            )
        values["themes"] = list(dict.fromkeys(themes))
    return values


#: Which _send_*_config to call after a save, keyed by section -- fresh
#: from disk each time, same discipline as status_server.py: never assume
#: the in-memory values just validated are exactly what landed.
_SEND_AFTER_SAVE = {
    "audio": _send_audio_config,
    "scoreboard": _send_scoreboard_config,
    "status": _send_status_config,
    "panel": _send_panel_config,
    "night_mode": _send_night_mode_config,
    "wifi": _send_wifi_config,
    "rotation": _send_rotation_config,
    "holiday": _send_holiday_config,
    "update": _send_update_config,
    "football_rotation": _send_football_rotation_config,
    "teams": _send_teams_config,
    "dates": _send_dates_config,
    "stocks": _send_stocks_config,
    "mqtt": _send_integrations_config,
    "integrations": _send_integrations_config,
    "alerts": _send_integrations_config,
}


def _coerce_teams(data: object) -> list[dict[str, str]]:
    """Validate a ``teams`` save: the whole new ranked list, rejected whole on the first bad row
    (like ``_coerce_rotation``). A team is a (sport, abbreviation) pair; the same pair twice, a team
    the sport does not have, or more than ``TEAMS_MAX`` rows is an error."""
    if not isinstance(data, dict) or not isinstance(data.get("teams"), list):
        raise ValueError(json.dumps({"teams": "must be an object with a list of teams"}))
    rows = data["teams"]
    if len(rows) > TEAMS_MAX:
        raise ValueError(json.dumps({"teams": f"at most {TEAMS_MAX} teams"}))
    entries: list[dict[str, str]] = []
    for i, row in enumerate(rows):
        label = f"row {i + 1}"
        if not isinstance(row, dict):
            raise ValueError(json.dumps({label: "must be an object"}))
        sport = str(row.get("sport", "")).strip().lower()
        team = str(row.get("team", "")).strip().upper()
        if sport not in TEAM_SPORTS:
            raise ValueError(json.dumps({label: f"sport must be one of {', '.join(TEAM_SPORTS)}"}))
        if not team_exists(sport, team):
            raise ValueError(json.dumps({label: f"{team or '(blank)'} is not a {sport} team"}))
        entry = {"sport": sport, "team": team}
        if entry in entries:
            raise ValueError(json.dumps({label: f"{sport} {team} is already in the list"}))
        entries.append(entry)
    return entries


def _coerce_mqtt(data: object) -> dict[str, object]:
    """Validate an ``mqtt`` save (#660). ``password`` is only written when sent non-empty (the
    page never has the old one); ``clear_password`` removes it."""
    if not isinstance(data, dict):
        raise ValueError(json.dumps({"mqtt": "must be an object"}))
    out: dict[str, object] = {}
    for key in ("enabled", "tls", "discovery"):
        if key in data:
            if not isinstance(data[key], bool):
                raise ValueError(json.dumps({key: "must be true or false"}))
            out[key] = data[key]
    for key, limit in (
        ("host", 253),
        ("username", 128),
        ("discovery_prefix", 64),
        ("base_topic", 128),
    ):
        if key in data:
            value = data[key]
            if not isinstance(value, str) or len(value.strip()) > limit:
                raise ValueError(json.dumps({key: f"text up to {limit} characters"}))
            value = value.strip()
            if key == "host" and re.search(r"[\s/]", value):
                raise ValueError(json.dumps({key: "a host name or address, no spaces or slashes"}))
            if key in ("discovery_prefix", "base_topic") and re.search(r"[#+\s]", value):
                raise ValueError(json.dumps({key: "no spaces, # or +"}))
            out[key] = value
    if "port" in data:
        port = data["port"]
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError(json.dumps({"port": "a whole number from 1 to 65535"}))
        out["port"] = port
    password = data.get("password")
    if isinstance(password, str) and password:
        if len(password) > 256:
            raise ValueError(json.dumps({"password": "up to 256 characters"}))
        out["password"] = password
    elif data.get("clear_password") is True:
        out["password"] = ""
    return out


def _coerce_integrations(data: object) -> dict[str, object]:
    """Validate an ``integrations`` save (#660): the events switch, lead-only, and the off list."""
    if not isinstance(data, dict):
        raise ValueError(json.dumps({"integrations": "must be an object"}))
    out: dict[str, object] = {}
    for key in ("enabled", "lead_only"):
        if key in data:
            if not isinstance(data[key], bool):
                raise ValueError(json.dumps({key: "must be true or false"}))
            out[key] = data[key]
    if "disabled" in data:
        names = data["disabled"]
        if not isinstance(names, list) or any(n not in events_mod.EVENTS for n in names):
            raise ValueError(json.dumps({"disabled": "a list of known event names"}))
        out["disabled"] = [n for n in events_mod.EVENTS if n in names]
    return out


def _coerce_alerts(data: object) -> dict[str, object]:
    """Validate an ``alerts`` save (#660): the switch and the profile list. A row identical to a
    shipped profile is not written (so the shipped one stays the shipped one); the whole list is
    rejected on the first bad row, like ``_coerce_teams``."""
    if not isinstance(data, dict):
        raise ValueError(json.dumps({"alerts": "must be an object"}))
    out: dict[str, object] = {}
    if "enabled" in data:
        if not isinstance(data["enabled"], bool):
            raise ValueError(json.dumps({"enabled": "must be true or false"}))
        out["enabled"] = data["enabled"]
    if "profiles" in data:
        rows = data["profiles"]
        if not isinstance(rows, list) or len(rows) > alerts_mod.PROFILES_MAX:
            raise ValueError(
                json.dumps({"profiles": f"a list of at most {alerts_mod.PROFILES_MAX} profiles"})
            )
        shipped = {p.name: p for p in alerts_mod.DEFAULT_PROFILES}
        seen: set[str] = set()
        kept: list[dict[str, object]] = []
        for i, row in enumerate(rows):
            label = f"profile {i + 1}"
            if not isinstance(row, dict):
                raise ValueError(json.dumps({label: "must be an object"}))
            try:
                profile = alerts_mod.profile_from_mapping(row)
            except alerts_mod.AlertError as exc:
                raise ValueError(json.dumps({label: str(exc)})) from exc
            if profile.name in seen:
                raise ValueError(json.dumps({label: f"{profile.name} is already in the list"}))
            seen.add(profile.name)
            if shipped.get(profile.name) == profile:
                continue
            kept.append(
                {
                    "name": profile.name,
                    "icon": profile.icon,
                    "color": events_mod.color_hex(profile.color),
                    "seconds": profile.seconds,
                    "sound": profile.sound,
                    "night_mode": profile.night_mode,
                }
            )
        out["profiles"] = kept
    return out


def _coerce_stocks(data: object) -> dict[str, object]:
    """Validate a ``stocks`` save: the symbol list (rejected whole on the first bad symbol, like
    ``_coerce_teams``) and the two pacing numbers."""
    if not isinstance(data, dict) or not isinstance(data.get("symbols"), list):
        raise ValueError(json.dumps({"symbols": "must be an object with a list of symbols"}))
    rows = data["symbols"]
    if len(rows) > stocks_mod.STOCKS_MAX:
        raise ValueError(json.dumps({"symbols": f"at most {stocks_mod.STOCKS_MAX} stocks"}))
    symbols: list[str] = []
    for i, row in enumerate(rows):
        label = f"stock {i + 1}"
        symbol = stocks_mod.clean_symbol(row)
        problem = stocks_mod.symbol_problem(symbol)
        if problem:
            raise ValueError(json.dumps({label: problem}))
        if symbol in symbols:
            raise ValueError(json.dumps({label: f"{symbol} is already in the list"}))
        symbols.append(symbol)
    out: dict[str, object] = {"symbols": symbols}
    for key, low, high in (
        ("refresh_seconds", stocks_mod.REFRESH_MIN, stocks_mod.REFRESH_MAX),
        ("speed", stocks_mod.SPEED_MIN, stocks_mod.SPEED_MAX),
    ):
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(json.dumps({key: "must be a number"}))
        if not low <= value <= high:
            raise ValueError(json.dumps({key: f"must be from {low:g} to {high:g}"}))
        out[key] = value
    return out


def _coerce_dates(data: object) -> list[dict[str, object]]:
    """Validate a ``dates`` save (#524): the whole new list, rejected whole on the first bad row
    (like ``_coerce_teams``). The text is turned into capitals, then must be drawable; the window
    must be a whole number of days in range."""
    if not isinstance(data, dict) or not isinstance(data.get("dates"), list):
        raise ValueError(json.dumps({"dates": "must be an object with a list of dates"}))
    rows = data["dates"]
    if len(rows) > DATES_MAX:
        raise ValueError(json.dumps({"dates": f"at most {DATES_MAX} dates"}))
    entries: list[dict[str, object]] = []
    for i, row in enumerate(rows):
        label = f"row {i + 1}"
        if not isinstance(row, dict):
            raise ValueError(json.dumps({label: "must be an object"}))
        day = parse_day(row.get("date"))
        if day is None or not isinstance(row.get("date"), str):
            raise ValueError(json.dumps({label: "pick a date"}))
        text = clean_text(row.get("text", ""))
        problem = text_problem(text)
        if problem:
            raise ValueError(json.dumps({label: problem}))
        icon = row.get("icon")
        if icon not in DATE_ICONS:
            raise ValueError(json.dumps({label: f"icon must be one of {', '.join(DATE_ICONS)}"}))
        for key in ("repeat", "show_years"):
            if not isinstance(row.get(key), bool):
                raise ValueError(json.dumps({label: f"{key} must be true or false"}))
        days = row.get("days_before")
        if (
            not isinstance(days, int)
            or isinstance(days, bool)
            or not DAYS_BEFORE_MIN <= days <= DAYS_BEFORE_MAX
        ):
            msg = f"days before must be a whole number from {DAYS_BEFORE_MIN} to {DAYS_BEFORE_MAX}"
            raise ValueError(json.dumps({label: msg}))
        entries.append(
            {
                "date": day,
                "text": text,
                "icon": icon,
                "repeat": row["repeat"],
                "show_years": row["show_years"],
                "days_before": days,
            }
        )
    return entries


def _coerce_update(data: object) -> dict[str, object]:
    values = _coerce_scalar_fields(
        data, {"branch": _FieldSpec("str"), "auto_apply": _FieldSpec("bool")}
    )
    branch = str(values.get("branch", "")).strip().lower()
    if "branch" in values and not re.fullmatch(r"[a-z0-9][a-z0-9-]*", branch):
        msg = "lower-case letters, digits and hyphens only"
        raise ValueError(json.dumps({"branch": msg}))
    out: dict[str, object] = {"branch": branch} if branch else {}
    if "auto_apply" in values:
        out["auto_apply"] = values["auto_apply"]
    return out


def _coerce_status(data: object) -> dict[str, object]:
    if isinstance(data, dict):
        # Sent by the server for display, echoed back by the page's whole-object save.
        data = {k: v for k, v in data.items() if k != "board_name"}
    values = _coerce_scalar_fields(data, _STATUS_FIELDS)
    if "hostname" in values:
        name = normalise_hostname(str(values["hostname"]))
        # Rejected rather than repaired, like the other live editors: the
        # person typing should see what is wrong (a space, an underscore).
        if name and not valid_hostname_label(name):
            msg = (
                "letters, digits and hyphens only (no spaces), not starting or "
                "ending with a hyphen, up to 63 characters"
            )
            raise ValueError(json.dumps({"hostname": msg}))
        values["hostname"] = name
    return values


def _apply_hostname_change(values: object) -> None:
    """Rename the board now if the saved name differs from the live one (#292)."""
    name = values.get("hostname") if isinstance(values, dict) else None
    if isinstance(name, str) and name and name != current_hostname():
        apply_hostname(name)


def _submit_test_alert(message: dict[str, Any]) -> str | None:
    """Queue a test alert on the live board (#660); the reason it could not be, or ``None``."""
    if ALERT_SUBMITTER is None:
        return "no live scoreboard"
    fields = {k: message.get(k) for k in ("profile", "title", "text") if message.get(k)}
    fields.setdefault("text", "TEST ALERT")
    fields["source"] = "admin page"
    return ALERT_SUBMITTER(fields)


async def _handle_save(connection: ServerConnection, message: dict[str, object]) -> None:
    section = message.get("section")
    try:
        if section == "audio":
            values: object = _coerce_scalar_fields(message.get("data"), _AUDIO_FIELDS)
        elif section == "scoreboard":
            values = _coerce_scalar_fields(message.get("data"), _SCOREBOARD_FIELDS)
        elif section == "status":
            values = _coerce_status(message.get("data"))
        elif section == "panel":
            values = _coerce_scalar_fields(message.get("data"), _PANEL_FIELDS)
        elif section == "night_mode":
            values = _coerce_scalar_fields(message.get("data"), _NIGHT_MODE_FIELDS)
        elif section == "wifi":
            values = _coerce_scalar_fields(message.get("data"), _WIFI_FIELDS)
        elif section == "rotation":
            values = _coerce_rotation(message.get("data"))
        elif section == "holiday":
            values = _coerce_holiday(message.get("data"))
        elif section == "update":
            values = _coerce_update(message.get("data"))
        elif section == "football_rotation":
            values = _coerce_football_rotation(message.get("data"))
        elif section == "teams":
            values = _coerce_teams(message.get("data"))
        elif section == "dates":
            values = _coerce_dates(message.get("data"))
        elif section == "stocks":
            values = _coerce_stocks(message.get("data"))
        elif section == "mqtt":
            values = _coerce_mqtt(message.get("data"))
        elif section == "integrations":
            values = _coerce_integrations(message.get("data"))
        elif section == "alerts":
            values = _coerce_alerts(message.get("data"))
        else:
            error = {"type": "error", "message": f"unknown section {section!r}"}
            await connection.send(json.dumps(error))
            return
        # football_rotation is football's own settings: it is written to ``[football]``.
        Settings.load(CONFIG_PATH).save(
            {"football" if section == "football_rotation" else section: values}
        )
    except (ValueError, ConfigWriteError) as exc:
        error = {"type": "error", "section": section, "message": str(exc)}
        await connection.send(json.dumps(error))
        return
    if section == "audio":
        _apply_audio_volume()
    elif section == "status":
        _apply_hostname_change(values)
    await connection.send(json.dumps({"type": "saved", "section": section}))
    await _SEND_AFTER_SAVE[section](connection)


async def _handle(connection: ServerConnection) -> None:
    _clients.add(connection)
    try:
        # One read for every section, not one each: seven identical
        # "Loaded configuration" lines per page visit, otherwise.
        settings = Settings.load(CONFIG_PATH)
        await _send_version(connection)
        await _send_audio_config(connection, settings)
        await _send_scoreboard_config(connection, settings)
        await _send_status_config(connection, settings)
        await _send_panel_config(connection, settings)
        await _send_night_mode_config(connection, settings)
        await _send_wifi_config(connection, settings)
        await _send_rotation_config(connection, settings)
        await _send_update_config(connection, settings)
        await _send_horn_list(connection)
        await _send_snapshot(connection)
        # Last, not grouped with the other sections: everything (tests
        # included) that counts the initial messages up to the snapshot
        # keeps working unchanged.
        await _send_holiday_config(connection, settings)
        # After holiday for the same reason: nothing that counts the earlier messages moves.
        await _send_football_rotation_config(connection, settings)
        # And the ranked team list (epic #470) after that.
        await _send_teams_config(connection, settings)
        # And the important dates (#524), last again for the same reason.
        await _send_dates_config(connection, settings)
        # And the college picker's team list (#543), last once more.
        await _send_college_teams(connection)
        # And the stock ticker's settings, last of all.
        await _send_stocks_config(connection, settings)
        # And the Integrations tab (#660), the last of all.
        await _send_integrations_config(connection, settings)
        log.info("Sent initial state to %s", connection.remote_address)
        async for raw in connection:
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                await connection.send(json.dumps({"type": "error", "message": "invalid JSON"}))
                continue
            msg_type = message.get("type")
            if msg_type == "save":
                await _handle_save(connection, message)
            elif msg_type == "update_check":
                await connection.send(json.dumps({"type": "checking"}))
                _start_update_unit("check")
            elif msg_type == "update_apply":
                await connection.send(json.dumps({"type": "applying"}))
                _start_update_unit("apply")
            elif msg_type == "reboot":
                await connection.send(json.dumps({"type": "rebooting"}))
                _reboot()
            elif msg_type == "shutdown":
                await connection.send(json.dumps({"type": "shutting_down"}))
                _shutdown()
            elif msg_type == "upload_horn":
                try:
                    # Off the event loop: decoding an MP3 can take seconds.
                    name, result = await asyncio.to_thread(
                        _save_horn, message.get("team"), message.get("data")
                    )
                except ValueError as exc:
                    error = {"type": "error", "section": "horn_upload", "message": str(exc)}
                    await connection.send(json.dumps(error))
                else:
                    reply = {
                        "type": "horn_uploaded",
                        "name": name,
                        "note": result.note,
                        "gain_db": result.gain_db,
                    }
                    await connection.send(json.dumps(reply))
                    # Every tab's horn list picks up the new row, not just
                    # the one that uploaded it -- same "every tab learns at
                    # once" reasoning as demo_mode below.
                    await _broadcast(_horn_list_payload())
            elif msg_type == "play_horn":
                team = message.get("team")
                try:
                    settings = Settings.load(CONFIG_PATH)
                    played, reason = _play_named_horn(settings, team)
                except ValueError as exc:
                    error = {"type": "error", "section": "horn_action", "message": str(exc)}
                    await connection.send(json.dumps(error))
                else:
                    await connection.send(
                        json.dumps(
                            {
                                "type": "horn_played",
                                "team": team,
                                "played": played,
                                "reason": reason,
                            }
                        )
                    )
            elif msg_type == "delete_horn":
                team = message.get("team")
                try:
                    _delete_horn(team)
                except ValueError as exc:
                    error = {"type": "error", "section": "horn_action", "message": str(exc)}
                    await connection.send(json.dumps(error))
                else:
                    await connection.send(json.dumps({"type": "horn_deleted", "team": team}))
                    await _broadcast(_horn_list_payload())
            elif msg_type == "download_horn":
                team = message.get("team")
                try:
                    filename, raw = _read_horn(team)
                except ValueError as exc:
                    error = {"type": "error", "section": "horn_action", "message": str(exc)}
                    await connection.send(json.dumps(error))
                else:
                    reply = {
                        "type": "horn_download",
                        "team": team,
                        "filename": filename,
                        "data": base64.b64encode(raw).decode("ascii"),
                    }
                    await connection.send(json.dumps(reply))
            elif msg_type in ("upload_alert_icon", "delete_alert_icon"):
                profile = message.get("profile")
                try:
                    if msg_type == "upload_alert_icon":
                        await asyncio.to_thread(_save_alert_icon, profile, message.get("data"))
                    elif not alert_icon_store.valid_slug(profile):
                        raise ValueError("unknown profile")
                    else:
                        alert_icon_store.delete(str(profile))
                except ValueError as exc:
                    error = {"type": "error", "section": "alert_icon", "message": str(exc)}
                    await connection.send(json.dumps(error))
                else:
                    reply = {"type": "alert_icon_saved", "profile": profile}
                    await connection.send(json.dumps(reply))
                    await _send_integrations_config(connection)
            elif msg_type == "integrations_status":
                await connection.send(
                    json.dumps({"type": "integrations_status", "data": _integrations_live()})
                )
            elif msg_type == "alert_test":
                reason = _submit_test_alert(message)
                if reason is None:
                    await connection.send(json.dumps({"type": "alert_test_sent"}))
                else:
                    error = {"type": "error", "section": "alert_test", "message": reason}
                    await connection.send(json.dumps(error))
            elif msg_type == "logs_subscribe":
                await _subscribe_logs(connection)
            elif msg_type == "logs_unsubscribe":
                await _unsubscribe_logs(connection)
            elif msg_type == "frame_subscribe":
                await _subscribe_frames(connection)
            elif msg_type == "frame_unsubscribe":
                _unsubscribe_frames(connection)
            elif msg_type == "frame_refresh":
                _refresh_frame()
            elif msg_type == "cache_get":
                await connection.send(json.dumps(_cache_payload()))
            elif msg_type == "cache_clear":
                scope = message.get("scope")
                if CACHE_CLEARER is None:
                    error = {"type": "error", "section": "cache", "message": "no live scoreboard"}
                    await connection.send(json.dumps(error))
                elif not CACHE_CLEARER(scope if isinstance(scope, str) else ""):
                    error = {"type": "error", "section": "cache", "message": "unknown cache scope"}
                    await connection.send(json.dumps(error))
                else:
                    await connection.send(json.dumps({"type": "cache_cleared", "scope": scope}))
            elif msg_type == "demo_mode":
                enabled = message.get("enabled")
                if not isinstance(enabled, bool):
                    error = {"type": "error", "message": "demo_mode needs a boolean 'enabled'"}
                    await connection.send(json.dumps(error))
                elif DEMO_SETTER is None:
                    error = {"type": "error", "message": "no live scoreboard to run demo mode on"}
                    await connection.send(json.dumps(error))
                else:
                    DEMO_SETTER(enabled)
                    # Every tab learns at once, not just the one that clicked.
                    await _broadcast(_snapshot_payload())
            elif msg_type == "test_horn":
                played, reason = _test_horn()
                await connection.send(
                    json.dumps({"type": "horn_tested", "played": played, "reason": reason})
                )
            else:
                error = {"type": "error", "message": "unknown message type"}
                await connection.send(json.dumps(error))
    except websockets.exceptions.ConnectionClosed:
        # A phone locking or a tab closing drops the socket without a close
        # frame. Normal, and not worth the ERROR + traceback websockets
        # would log for a handler that raised.
        log.info("Admin page %s disconnected", connection.remote_address)
    finally:
        _clients.discard(connection)
        _unsubscribe_frames(connection)
        await _unsubscribe_logs(connection)


# -- static file serving (#178 story 10) -------------------------------------
#
# One port serves both the page and the WebSocket -- websockets' own
# process_request hook (confirmed present in the pinned websockets>=13,
# tested against 17.1) fires for every incoming request, upgrade or not.
# The frontend connects its WebSocket at the same path ("/") the page is
# served from, so requests are told apart by the Upgrade header, not the
# path -- a real browser's `new WebSocket(...)` always sends a genuine
# `Upgrade: websocket` header; a plain page-load GET never does. Verified
# directly against a running server before relying on it, not assumed from
# the library's docs alone.

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json",
    ".ico": "image/x-icon",
    ".png": "image/png",
    ".woff2": "font/woff2",
}


def _static_response(request_path: str) -> Response:
    """Serve a file out of ADMIN_DIR, falling back to index.html.

    This is a single-page app with exactly one client-side route ("/"),
    so any path that isn't a real file under ADMIN_DIR -- including "/"
    itself -- gets index.html, same as any other SPA's server-side
    fallback. ``.resolve()`` + a containment check guards against a
    path-traversal request (``/../../etc/passwd``) escaping ADMIN_DIR.
    """
    admin_dir = ADMIN_DIR.resolve()
    rel = request_path.split("?", 1)[0].lstrip("/") or "index.html"
    candidate = (admin_dir / rel).resolve()
    outside_admin_dir = candidate != admin_dir and admin_dir not in candidate.parents
    if outside_admin_dir or not candidate.is_file():
        candidate = admin_dir / "index.html"
    try:
        body = candidate.read_bytes()
    except OSError:
        return Response(HTTPStatus.NOT_FOUND, "Not Found", Headers(), b"")
    content_type = _CONTENT_TYPES.get(candidate.suffix, "application/octet-stream")
    headers = Headers([("Content-Type", content_type), ("Content-Length", str(len(body)))])
    return Response(HTTPStatus.OK, "OK", headers, body)


async def _process_request(connection: ServerConnection, request: Request) -> Response | None:
    if request.headers.get("Upgrade", "").lower() == "websocket":
        return None  # let the WebSocket handshake proceed as normal
    return _static_response(request.path)


#: websockets' own per-connection logger, quietened: at INFO it logs every
#: static page served as "connection rejected (200 OK)" and every socket as
#: "connection open" -- noise in the admin page's own Logs tab. Warnings
#: and errors still come through; "Sent initial state" and "disconnected"
#: above already say who connected.
_WS_LOG = logging.getLogger(f"{__name__}.websockets")
_WS_LOG.setLevel(logging.WARNING)


async def run(host: str = HOST, port: int = PORT) -> None:
    watcher = asyncio.create_task(_watch_update_state())
    snapshot_watcher = asyncio.create_task(_watch_snapshot())
    frame_watcher = asyncio.create_task(_watch_frames())
    try:
        async with serve(
            _handle,
            host,
            port,
            process_request=_process_request,
            max_size=WS_MAX_SIZE,
            logger=_WS_LOG,
        ) as server:
            log.info("Admin server listening on http://%s:%d/ (page + WebSocket)", host, port)
            await server.serve_forever()
    finally:
        for task in (watcher, snapshot_watcher, frame_watcher):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await _stop_log_follower()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    log.info("websockets %s", websockets.__version__)
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run())


# -- thread lifecycle (#178 story 10) -----------------------------------------


class AdminServer:
    """Runs `run()` on a background thread with its own asyncio loop, until
    `stop()` -- the same start/stop/port shape `StatusServer` (the page
    this replaces) had, so `app.py`'s integration is a small diff, not a
    rewrite. `StatusServer` ran a blocking `http.server` loop in a plain
    `threading.Thread`; this does the asyncio equivalent, since `run()`
    itself is a coroutine.
    """

    def __init__(
        self,
        config_path: str,
        port: int,
        snapshot: Callable[[], dict[str, str]] | None = None,
        demo_setter: Callable[[bool], None] | None = None,
        mirror: Mirror | None = None,
        host: str = "0.0.0.0",  # intentional: a LAN admin page, see module docstring
        alias_port: int = 0,
        cache_items: Callable[[], list[dict[str, Any]]] | None = None,
        cache_clearer: Callable[[str], bool] | None = None,
        college_source: Callable[[], CollegeTable | None] | None = None,
        college_cache: Path | None = None,
        integrations: Callable[[], dict[str, Any]] | None = None,
        alert_submitter: Callable[[dict[str, Any]], str | None] | None = None,
    ) -> None:
        self._integrations = integrations
        self._alert_submitter = alert_submitter
        self._college_source = college_source
        self._college_cache = college_cache
        self._config_path = config_path
        self._port = port
        #: A second listener for the same page (#292): port 80 is the address,
        #: 8080 keeps old bookmarks working. 0, or equal to ``port``, is off.
        self._alias_port = alias_port if alias_port != port else 0
        self._snapshot = snapshot
        self._demo_setter = demo_setter
        self._mirror = mirror
        self._cache_items = cache_items
        self._cache_clearer = cache_clearer
        self._host = host
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop_event: asyncio.Event | None = None
        self._bound_port: int | None = None

    @property
    def port(self) -> int:
        """The bound port -- resolves a requested port of 0 to the one actually picked."""
        return self._bound_port if self._bound_port is not None else self._port

    def start(self) -> None:
        global CONFIG_PATH, SNAPSHOT_PROVIDER, DEMO_SETTER, MIRROR, CACHE_ITEMS, CACHE_CLEARER
        global COLLEGE_SOURCE, INTEGRATIONS_PROVIDER, ALERT_SUBMITTER
        INTEGRATIONS_PROVIDER = self._integrations
        ALERT_SUBMITTER = self._alert_submitter
        COLLEGE_SOURCE = self._college_source
        _college_list.use_file(self._college_cache)
        CACHE_ITEMS = self._cache_items
        CACHE_CLEARER = self._cache_clearer
        CONFIG_PATH = self._config_path
        SNAPSHOT_PROVIDER = self._snapshot
        DEMO_SETTER = self._demo_setter
        MIRROR = self._mirror
        ready = threading.Event()
        self._thread = threading.Thread(
            target=lambda: asyncio.run(self._serve(ready)), name="admin-server", daemon=True
        )
        self._thread.start()
        if not ready.wait(timeout=5):
            log.warning("Admin server did not confirm startup within 5s")

    def _listen(self, port: int):
        return serve(
            _handle,
            self._host,
            port,
            process_request=_process_request,
            max_size=WS_MAX_SIZE,
            logger=_WS_LOG,
        )

    async def _serve(self, ready: threading.Event) -> None:
        self._loop = asyncio.get_running_loop()
        self._stop_event = asyncio.Event()
        watcher = asyncio.create_task(_watch_update_state())
        snapshot_watcher = asyncio.create_task(_watch_snapshot())
        frame_watcher = asyncio.create_task(_watch_frames())
        try:
            async with contextlib.AsyncExitStack() as stack:
                try:
                    server = await stack.enter_async_context(self._listen(self._port))
                except OSError as exc:
                    # Port 80 needs root (and the setup page can hold it): say
                    # so, rather than die with a traceback on this thread.
                    log.error("Admin server could not listen on port %d: %s", self._port, exc)
                    ready.set()
                    return
                if self._alias_port:
                    try:
                        await stack.enter_async_context(self._listen(self._alias_port))
                    except OSError as exc:
                        # The alias is a convenience; never take the page down.
                        log.warning("Admin alias port %d unavailable: %s", self._alias_port, exc)
                self._bound_port = server.sockets[0].getsockname()[1]
                log.info(
                    "Admin server listening on http://%s:%d/ (page + WebSocket)",
                    self._host,
                    self.port,
                )
                ready.set()
                await self._stop_event.wait()
        finally:
            for task in (watcher, snapshot_watcher, frame_watcher):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            await _stop_log_follower()

    def stop(self) -> None:
        # A failed listen (port 80 without root) ends the thread and its loop
        # on its own; asking a dead loop to stop would only wait out the timeout.
        serving = self._thread is not None and self._thread.is_alive()
        if serving and self._loop is not None and self._stop_event is not None:
            stop_event = self._stop_event
            with contextlib.suppress(RuntimeError, TimeoutError):
                asyncio.run_coroutine_threadsafe(
                    self._set_stop_event(stop_event), self._loop
                ).result(timeout=5)
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._loop = None
        self._thread = None
        self._stop_event = None
        self._bound_port = None

    @staticmethod
    async def _set_stop_event(stop_event: asyncio.Event) -> None:
        stop_event.set()


if __name__ == "__main__":
    main()
