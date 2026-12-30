"""Goal horn playback.

Sounds are role slots, not per-team files (#612): a primary slot per sport (hockey's horn, the
NFL's and college's touchdown and field goal), which belong to whoever the lead team is, a
secondary sound (the ding) for a followed team's score, and the "wah wah" for the lead team's
opponent scoring. An ordered list of directories, an
upload before the shipped default, absence is never an error. Playback is fire-and-forget via
aplay so it never blocks the render loop (aplay for WAV, mpg123 for MP3); a missing file or
broken audio device is logged and otherwise ignored -- sound is a nice-to-have, not load-bearing.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_STEM = "_default"
DEFAULT_NAME = f"{DEFAULT_STEM}.wav"

#: The secondary sound (#311, #612): played when a followed team scores, in any sport. An upload
#: or drop-in of this name overrides the shipped one.
DING_STEM = "_ding"

#: The "wah wah" sting (#307) for the lead team's opponent scoring, in any sport. One shared file;
#: an upload or drop-in of this name overrides the shipped one.
WAH_WAH_STEM = "_wah_wah"
#: An alert profile's own sound (#657): ``alert_<profile sound>``. The value is a slug (the same
#: rule as a profile name), which is what keeps nothing path-like out of a file name.
ALERT_STEM_PREFIX = "alert_"
ALERT_SOUND_RE = re.compile(r"^[a-z][a-z0-9_]{0,19}$")

#: Football's touchdown and field-goal sounds (#517): the NFL's primary slot, one per kind,
#: ``_football_td`` / ``_football_fg``.
FOOTBALL_KINDS: tuple[str, ...] = ("td", "fg")


def football_default_stem(kind: str) -> str:
    return f"_football_{kind}"


def college_stem(kind: str) -> str:
    """College football's primary slot (#612): one upload per kind for whoever the lead college
    team is, not one per school (130+ of them, and the abbreviations overlap with the NFL's)."""
    return f"_college_{kind}"


#: Horn file extensions, in lookup order within one directory. WAV plays
#: through aplay, MP3 through mpg123 (#208) -- aplay can't decode MP3.
HORN_EXTENSIONS: tuple[str, ...] = (".wav", ".mp3")

#: ALSA mixer control names to try, in order, when applying `volume` --
#: which one a given card actually exposes isn't standardised (the kernel's
#: usb-audio driver names it "PCM" or "Speaker" depending on the device;
#: "Master"/"Headphone" cover onboard/HDMI-style cards). The first one that
#: `amixer sset` accepts wins; this has not been verified against real USB
#: audio hardware (see CLAUDE.md's other not-yet-verified hardware notes) --
#: flagged, not proven.
VOLUME_CONTROLS: tuple[str, ...] = ("PCM", "Speaker", "Master", "Headphone")

#: apt package that provides each player command. A board flashed before
#: mpg123 joined the image (#208) has aplay but not mpg123, and the in-app
#: updater can't install packages, so a missing player needs saying plainly.
PLAYER_PACKAGES: dict[str, str] = {"aplay": "alsa-utils", "mpg123": "mpg123"}


def upload_directory() -> Path:
    """Where the admin page's horn uploads live (#193).

    Persistent and writable, unlike the image-baked /usr/share directory,
    which a reflash would wipe (same class of bug #185 fixed for the admin
    frontend). Checked before that directory, so an upload overrides the
    shipped horn.
    """
    return Path(os.environ.get("SCOREBOARD_UPLOAD_HORN_DIR", "/var/lib/scoreboard/horns"))


def default_directories(override: str = "") -> list[Path]:
    """Where to look for horn files, most specific first."""
    dirs: list[Path] = []
    if override:
        dirs.append(Path(override))
    env = os.environ.get("SCOREBOARD_HORN_DIR")
    if env:
        dirs.append(Path(env))
    dirs.append(upload_directory())
    here = Path(__file__).resolve()
    # The in-app update bundle's copies (#318), unpacked beside the package in
    # /opt/scoreboard: ahead of the image's, which only a reflash replaces.
    dirs.append(here.parents[1] / "assets" / "horns")
    dirs.append(Path("/usr/share/scoreboard/horns"))
    dirs.append(here.parents[2] / "assets" / "horns")  # a repo checkout
    return dirs


class GoalHornPlayer:
    def __init__(
        self,
        directories: Sequence[Path],
        device: str = "",
        enabled: bool = True,
        volume: int = 100,
        ding: bool = True,
        wah_wah: bool = True,
        runner: Callable[[list[str]], Any] | None = None,
        mixer_runner: Callable[[list[str]], bool] | None = None,
    ) -> None:
        self.directories = [Path(d) for d in directories]
        self.device = device
        self.enabled = enabled
        self.volume = volume
        self.ding = ding
        self.wah_wah = wah_wah
        self._run = runner or self._popen
        self._run_mixer = mixer_runner or self._amixer
        #: Why the last play() returned False, in words fit for the admin
        #: page; "" after a success or when the cause was just "disabled".
        self.last_error = ""
        self._warned_players: set[str] = set()
        self._warned_missing: set[str] = set()
        #: The alert sound still playing, if any (#657): the one process ``stop()`` can end.
        self._alert_proc: Any = None

    @classmethod
    def default(
        cls,
        device: str = "",
        horn_dir: str = "",
        enabled: bool = True,
        volume: int = 100,
        ding: bool = True,
        wah_wah: bool = True,
    ) -> GoalHornPlayer:
        return cls(
            default_directories(horn_dir),
            device=device,
            enabled=enabled,
            volume=volume,
            ding=ding,
            wah_wah=wah_wah,
        )

    def path_for(self) -> Path | None:
        """The hockey primary horn: an upload before the shipped default."""
        return self._find(DEFAULT_STEM)

    def wah_wah_path(self) -> Path | None:
        """The opponent-score sting: uploads and drop-ins first, then the shipped file."""
        return self._find(WAH_WAH_STEM)

    def ding_path(self) -> Path | None:
        """The secondary sound: uploads and drop-ins first, then the shipped file."""
        return self._find(DING_STEM)

    def football_path(self, kind: str, college: bool = False) -> Path | None:
        """The primary touchdown / field-goal sound of the NFL, or of college football (its own
        slot, else the shipped football default)."""
        if kind not in FOOTBALL_KINDS:
            return None
        if college:
            return self._find(college_stem(kind), football_default_stem(kind))
        return self._find(football_default_stem(kind))

    def _find(self, *stems: str) -> Path | None:
        for stem in stems:
            for directory in self.directories:
                for ext in HORN_EXTENSIONS:
                    candidate = directory / f"{stem}{ext}"
                    if candidate.is_file():
                        return candidate
        return None

    def _missing(self, what: str) -> bool:
        """An enabled sound has no file: warn once per sound, so it reaches the admin log."""
        self.last_error = f"No {what} sound file was found"
        if what not in self._warned_missing:
            self._warned_missing.add(what)
            log.warning("No %s sound file in %s", what, ", ".join(map(str, self.directories)))
        return False

    def play(self) -> bool:
        """Launch the hockey primary horn. Never raises."""
        self.last_error = ""
        if not self.enabled:
            return False
        path = self.path_for()
        if path is None:
            return self._missing("goal horn")
        return self._launch(path)

    def play_football(self, kind: str, college: bool = False) -> bool:
        """Launch the touchdown (``td``) or field-goal (``fg``) primary sound. Never raises."""
        self.last_error = ""
        if not self.enabled:
            return False
        path = self.football_path(kind, college)
        if path is None:
            return self._missing(f"football {kind}")
        return self._launch(path)

    def play_ding(self, force: bool = False) -> bool:
        """Launch the secondary sound. Off unless ``ding`` is on (``force`` skips
        that, for the admin page's Play button); never raises."""
        self.last_error = ""
        if not (self.enabled and (self.ding or force)):
            return False
        path = self.ding_path()
        if path is None:
            return self._missing("ding")
        return self._launch(path)

    def play_wah_wah(self, force: bool = False) -> bool:
        """Launch the opponent-score sting. Off unless ``wah_wah`` is on (``force`` skips
        that, for the admin page's Play button); never raises."""
        self.last_error = ""
        if not (self.enabled and (self.wah_wah or force)):
            return False
        path = self.wah_wah_path()
        if path is None:
            return self._missing("wah-wah")
        return self._launch(path)

    def alert_path(self, sound: str) -> Path | None:
        """The file for a profile's sound: ``alert_<sound>`` if one was uploaded, else the ding."""
        if not ALERT_SOUND_RE.match(sound):
            return None
        return self._find(f"{ALERT_STEM_PREFIX}{sound}", DING_STEM)

    def play_alert(self, sound: str) -> bool:
        """Start a profile's sound (``AlertProfile.sound``): ``none`` is silence, ``ding`` the
        shipped secondary, anything else the ``alert_<sound>`` upload (else the ding). Not tied to
        the ``[audio] ding`` switch, which is about other people's scores. Never raises."""
        self.last_error = ""
        if not self.enabled or sound == "none":
            return False
        path = self._find(DING_STEM) if sound == "ding" else self.alert_path(sound)
        if path is None:
            return self._missing(f"alert {sound!r}")
        self.stop()
        return self._launch(path, track=True)

    def stop(self) -> None:
        """End the alert sound if it is still playing (a dismissed alert). Never raises."""
        proc, self._alert_proc = self._alert_proc, None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
        except (OSError, AttributeError) as exc:
            log.debug("Could not stop the alert sound: %s", exc)

    def _launch(self, path: Path, track: bool = False) -> bool:
        if path.suffix.lower() == ".mp3":
            cmd = ["mpg123", "-q"]
            if self.device:
                cmd += ["-a", self.device]
        else:
            cmd = ["aplay", "-q"]
            if self.device:
                cmd += ["-D", self.device]
        cmd.append(str(path))
        try:
            proc = self._run(cmd)
            if track:
                self._alert_proc = proc
        except FileNotFoundError as exc:
            player = cmd[0]
            package = PLAYER_PACKAGES.get(player, player)
            self.last_error = (
                f"{player} isn't installed on this board, so {path.name} can't play. "
                f"Install it with 'sudo apt-get install {package}', or use a WAV horn."
            )
            # Once per player: this fires on every goal, and the cause won't change.
            if player not in self._warned_players:
                self._warned_players.add(player)
                log.warning("Could not play %s: %s", path, self.last_error)
            else:
                log.debug("Could not play %s: %s", path, exc)
            return False
        except (OSError, subprocess.SubprocessError) as exc:
            self.last_error = f"The player command ({cmd[0]}) failed to launch: {exc}"
            log.warning("Could not play %s: %s", path, exc)
            return False
        log.debug("Playing %s", path)
        return True

    def apply_volume(self) -> bool:
        """Set the ALSA mixer to `self.volume`, trying VOLUME_CONTROLS in turn.

        Unlike play(), this blocks (a bounded `amixer` call, not `aplay`
        playing a multi-second file) and is meant to be called explicitly
        at the points GoalHornPlayer itself is (re)built from settings --
        startup and a live [audio] reload/test -- not from inside play(),
        which must stay non-blocking for the render loop. Returns whether
        any control accepted it; never raises, same "sound is a nice-to-
        have" doctrine as play().
        """
        base = ["amixer", "-q"]
        if self.device:
            base += ["-D", self.device]
        for control in VOLUME_CONTROLS:
            cmd = [*base, "sset", control, f"{self.volume}%"]
            try:
                if self._run_mixer(cmd):
                    log.debug("Set volume to %d%% via %s", self.volume, control)
                    return True
            except (OSError, subprocess.SubprocessError) as exc:
                log.debug("Could not set volume via %s: %s", control, exc)
        log.warning("Could not set volume via any of %s (device=%r)", VOLUME_CONTROLS, self.device)
        return False

    @staticmethod
    def _popen(cmd: list[str]) -> Any:
        # Fire-and-forget: the render loop must not block on playback, and
        # we have no use for the exit status once it's launched. The handle comes back only so an
        # alert's sound can be ended early (``stop``).
        return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    @staticmethod
    def _amixer(cmd: list[str]) -> bool:
        result = subprocess.run(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2
        )
        return result.returncode == 0
