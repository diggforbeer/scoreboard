"""GoalHornPlayer: lookup order, fallback, and that playback never raises.

A fake runner replaces subprocess.Popen so these never touch real audio
hardware or aplay, and run identically with or without ALSA installed.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scoreboard.audio import (
    DEFAULT_NAME,
    VOLUME_CONTROLS,
    GoalHornPlayer,
    default_directories,
)


class RecordingRunner:
    def __init__(self, raises: Exception | None = None) -> None:
        self.calls: list[list[str]] = []
        self.raises = raises

    def __call__(self, cmd: list[str]) -> None:
        self.calls.append(cmd)
        if self.raises:
            raise self.raises


class RecordingMixerRunner:
    """Fakes amixer: succeeds only for `succeeds_on` (or every call if None)."""

    def __init__(self, succeeds_on: str | None = None, raises: Exception | None = None) -> None:
        self.calls: list[list[str]] = []
        self.succeeds_on = succeeds_on
        self.raises = raises

    def __call__(self, cmd: list[str]) -> bool:
        self.calls.append(cmd)
        if self.raises:
            raise self.raises
        return self.succeeds_on is None or self.succeeds_on in cmd


def touch(path: Path) -> Path:
    path.write_bytes(b"RIFF....WAVEfmt ")
    return path


def test_the_default_horn_is_found(tmp_path):
    touch(tmp_path / DEFAULT_NAME)
    player = GoalHornPlayer([tmp_path])
    assert player.path_for() == tmp_path / DEFAULT_NAME


def test_no_file_and_no_default_is_none_not_an_error(tmp_path):
    player = GoalHornPlayer([tmp_path])
    assert player.path_for() is None
    assert player.play() is False


def test_play_launches_aplay_with_the_resolved_path(tmp_path):
    touch(tmp_path / DEFAULT_NAME)
    runner = RecordingRunner()
    player = GoalHornPlayer([tmp_path], runner=runner)
    assert player.play() is True
    assert runner.calls == [["aplay", "-q", str(tmp_path / DEFAULT_NAME)]]


def test_device_is_passed_through(tmp_path):
    touch(tmp_path / DEFAULT_NAME)
    runner = RecordingRunner()
    player = GoalHornPlayer([tmp_path], device="plughw:1,0", runner=runner)
    player.play()
    assert runner.calls == [["aplay", "-q", "-D", "plughw:1,0", str(tmp_path / DEFAULT_NAME)]]


def test_disabled_never_launches_anything(tmp_path):
    touch(tmp_path / DEFAULT_NAME)
    runner = RecordingRunner()
    player = GoalHornPlayer([tmp_path], enabled=False, runner=runner)
    assert player.play() is False
    assert runner.calls == []


def test_broken_runner_is_caught_not_raised(tmp_path):
    touch(tmp_path / DEFAULT_NAME)
    runner = RecordingRunner(raises=OSError("no such device"))
    player = GoalHornPlayer([tmp_path], runner=runner)
    assert player.play() is False  # logged, not raised


def test_uploaded_horns_beat_the_shipped_default(monkeypatch, tmp_path):
    upload, shipped = tmp_path / "up", tmp_path / "shipped"
    upload.mkdir()
    shipped.mkdir()
    monkeypatch.setenv("SCOREBOARD_UPLOAD_HORN_DIR", str(upload))
    monkeypatch.delenv("SCOREBOARD_HORN_DIR", raising=False)
    touch(upload / DEFAULT_NAME)
    touch(shipped / DEFAULT_NAME)
    player = GoalHornPlayer([default_directories()[0], shipped])
    assert player.path_for() == upload / DEFAULT_NAME


def test_default_directories_respects_override_and_env(monkeypatch, tmp_path):
    monkeypatch.delenv("SCOREBOARD_HORN_DIR", raising=False)
    dirs = default_directories()
    assert str(tmp_path) not in [str(d) for d in dirs]

    dirs = default_directories(str(tmp_path))
    assert dirs[0] == tmp_path

    monkeypatch.setenv("SCOREBOARD_HORN_DIR", str(tmp_path))
    dirs = default_directories()
    assert tmp_path in dirs


def test_default_horn_ships_and_is_a_valid_wav():
    """The synthesized siren is committed to the repo; sanity-check it."""
    import wave

    player = GoalHornPlayer.default()
    path = player.path_for()  # the shipped default
    assert path is not None
    assert path.name == DEFAULT_NAME
    with wave.open(str(path), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getnframes() > 0


@pytest.mark.parametrize("enabled", [True, False])
def test_default_constructor_wires_enabled_through(enabled):
    player = GoalHornPlayer.default(enabled=enabled)
    assert player.enabled is enabled


def test_apply_volume_uses_first_control_that_succeeds(tmp_path):
    runner = RecordingMixerRunner(succeeds_on="Speaker")
    player = GoalHornPlayer([tmp_path], volume=42, mixer_runner=runner)
    assert player.apply_volume() is True
    # PCM (tried first) fails, Speaker succeeds -- stops there, never tries
    # Master/Headphone.
    assert [cmd[3] for cmd in runner.calls] == ["PCM", "Speaker"]
    assert runner.calls[-1] == ["amixer", "-q", "sset", "Speaker", "42%"]


def test_apply_volume_tries_every_control_before_giving_up(tmp_path, caplog):
    runner = RecordingMixerRunner(succeeds_on="nonexistent-control")
    player = GoalHornPlayer([tmp_path], volume=50, mixer_runner=runner)
    assert player.apply_volume() is False
    assert [cmd[3] for cmd in runner.calls] == list(VOLUME_CONTROLS)
    assert "Could not set volume" in caplog.text


def test_apply_volume_passes_device_through(tmp_path):
    runner = RecordingMixerRunner(succeeds_on="PCM")
    player = GoalHornPlayer([tmp_path], device="plughw:1,0", volume=80, mixer_runner=runner)
    player.apply_volume()
    assert runner.calls[0] == ["amixer", "-q", "-D", "plughw:1,0", "sset", "PCM", "80%"]


def test_apply_volume_broken_runner_is_caught_not_raised(tmp_path):
    runner = RecordingMixerRunner(raises=OSError("no such device"))
    player = GoalHornPlayer([tmp_path], volume=50, mixer_runner=runner)
    assert player.apply_volume() is False  # logged, not raised
    assert len(runner.calls) == len(VOLUME_CONTROLS)  # every control attempted


def test_mp3_plays_through_mpg123(tmp_path):
    touch(tmp_path / "_default.mp3")
    runner = RecordingRunner()
    player = GoalHornPlayer([tmp_path], device="hw:1,0", runner=runner)
    assert player.play()
    assert runner.calls == [["mpg123", "-q", "-a", "hw:1,0", str(tmp_path / "_default.mp3")]]


def test_missing_player_is_explained_and_logged_once(tmp_path, caplog):
    """mpg123 only arrived with #208; a board flashed earlier lacks it and
    the updater can't install packages. Say which package, and don't repeat
    the warning on every goal."""
    touch(tmp_path / "_default.mp3")

    def missing(cmd):
        raise FileNotFoundError(2, "No such file or directory", cmd[0])

    player = GoalHornPlayer([tmp_path], runner=missing)
    with caplog.at_level("WARNING", logger="scoreboard.audio"):
        assert player.play() is False
        assert player.play() is False
    assert "apt-get install mpg123" in player.last_error
    assert len([r for r in caplog.records if r.levelname == "WARNING"]) == 1


def test_last_error_clears_after_a_successful_play(tmp_path):
    touch(tmp_path / DEFAULT_NAME)
    player = GoalHornPlayer([tmp_path], runner=RecordingRunner())
    player.last_error = "stale"
    assert player.play() is True
    assert player.last_error == ""


def test_ding_is_on_by_default_and_plays_its_own_file(tmp_path):
    touch(tmp_path / "_ding.wav")
    touch(tmp_path / "_default.wav")
    runner = RecordingRunner()
    player = GoalHornPlayer([tmp_path], device="plughw:1,0", runner=runner)
    assert player.play_ding() is True
    assert runner.calls == [["aplay", "-q", "-D", "plughw:1,0", str(tmp_path / "_ding.wav")]]


def test_ding_off_switch_and_force(tmp_path):
    touch(tmp_path / "_ding.wav")
    runner = RecordingRunner()
    player = GoalHornPlayer([tmp_path], ding=False, runner=runner)
    assert player.play_ding() is False
    assert runner.calls == []
    assert player.play_ding(force=True) is True


def test_ding_upload_directory_beats_the_shipped_file(tmp_path):
    uploads, shipped = tmp_path / "up", tmp_path / "ship"
    uploads.mkdir()
    shipped.mkdir()
    touch(uploads / "_ding.wav")
    touch(shipped / "_ding.wav")
    assert GoalHornPlayer([uploads, shipped]).ding_path() == uploads / "_ding.wav"


def test_ding_missing_file_or_disabled_audio_is_not_an_error(tmp_path):
    runner = RecordingRunner()
    assert GoalHornPlayer([tmp_path], runner=runner).play_ding() is False
    touch(tmp_path / "_ding.wav")
    assert GoalHornPlayer([tmp_path], enabled=False, runner=runner).play_ding() is False
    assert runner.calls == []


def test_shipped_ding_is_reproducible_and_matches_the_horn_format():
    import importlib.util
    import wave

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("make_ding", root / "scripts/make_ding.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    shipped = root / "assets" / "horns" / "_ding.wav"
    with (
        wave.open(str(shipped)) as ding,
        wave.open(str(root / "assets/horns/_default.wav")) as horn,
    ):
        assert ding.getparams()[:3] == horn.getparams()[:3]
        assert 0.5 <= ding.getnframes() / ding.getframerate() <= 1.0
        frames = ding.readframes(ding.getnframes())
    assert frames == module.generate()
    samples = [
        int.from_bytes(frames[i : i + 2], "little", signed=True) for i in range(0, len(frames), 2)
    ]
    assert max(abs(s) for s in samples) < 32767


# -- football touchdown and field-goal sounds (#517) --------------------------------------------


def test_nfl_has_one_primary_slot_per_kind_apart_from_the_hockey_horn(tmp_path):
    touch(tmp_path / "_football_td.wav")
    touch(tmp_path / "BUF.wav")  # an old per-team horn: never used
    touch(tmp_path / "football_BUF_td.wav")  # nor an old per-team football file
    player = GoalHornPlayer([tmp_path])
    assert player.football_path("td") == tmp_path / "_football_td.wav"
    assert player.football_path("fg") is None, "never the touchdown's or the horn's"
    assert player.path_for() is None


def test_college_has_one_primary_slot_per_kind_else_the_shipped_football_default(tmp_path):
    """#612: the college slot, else the shipped football default; per-team files never play."""
    touch(tmp_path / "_football_td.wav")
    touch(tmp_path / "football_BUF_td.wav")
    player = GoalHornPlayer([tmp_path])
    assert player.football_path("td", college=True) == tmp_path / "_football_td.wav"
    mine = touch(tmp_path / "_college_td.wav")
    assert player.football_path("td", college=True) == mine, "whoever the lead team is"
    assert player.football_path("td") == tmp_path / "_football_td.wav", "the NFL has its own"
    assert player.football_path("fg", college=True) is None
    assert player.football_path("safety", college=True) is None


def test_play_football_college_launches_the_slot(tmp_path):
    runner = RecordingRunner()
    mine = touch(tmp_path / "_college_fg.wav")
    assert GoalHornPlayer([tmp_path], runner=runner).play_football("fg", True) is True
    assert runner.calls == [["aplay", "-q", str(mine)]]


def test_football_kind_must_be_td_or_fg(tmp_path):
    touch(tmp_path / "_football_td.wav")
    assert GoalHornPlayer([tmp_path]).football_path("safety") is None


def test_play_football_launches_aplay_and_respects_the_audio_switch(tmp_path):
    path = touch(tmp_path / "_football_fg.wav")
    runner = RecordingRunner()
    assert GoalHornPlayer([tmp_path], runner=runner).play_football("fg") is True
    assert runner.calls == [["aplay", "-q", str(path)]]
    off = RecordingRunner()
    assert GoalHornPlayer([tmp_path], enabled=False, runner=off).play_football("fg") is False
    assert off.calls == []


def test_play_football_with_no_file_is_not_an_error(tmp_path):
    runner = RecordingRunner()
    assert GoalHornPlayer([tmp_path], runner=runner).play_football("td") is False
    assert runner.calls == []


def test_shipped_football_sounds_are_reproducible_and_match_the_horn_format():
    import importlib.util
    import wave

    root = Path(__file__).resolve().parents[1]
    path = root / "scripts/make_football_sounds.py"
    spec = importlib.util.spec_from_file_location("make_football_sounds", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with wave.open(str(root / "assets/horns/_default.wav")) as horn:
        horn_format = horn.getparams()[:3]
    for name, notes in module.SOUNDS.items():
        with wave.open(str(root / "assets" / "horns" / name)) as sound:
            assert sound.getparams()[:3] == horn_format
            frames = sound.readframes(sound.getnframes())
        assert frames == module.generate(notes)


def test_wah_wah_is_on_by_default_and_plays_its_own_file(tmp_path):
    touch(tmp_path / "_wah_wah.wav")
    touch(tmp_path / "_ding.wav")
    runner = RecordingRunner()
    player = GoalHornPlayer([tmp_path], device="plughw:1,0", runner=runner)
    assert player.play_wah_wah() is True
    assert runner.calls == [["aplay", "-q", "-D", "plughw:1,0", str(tmp_path / "_wah_wah.wav")]]


def test_wah_wah_off_switch_and_force(tmp_path):
    touch(tmp_path / "_wah_wah.wav")
    runner = RecordingRunner()
    player = GoalHornPlayer([tmp_path], wah_wah=False, runner=runner)
    assert player.play_wah_wah() is False
    assert runner.calls == []
    assert player.play_wah_wah(force=True) is True


def test_wah_wah_upload_beats_the_shipped_file_and_missing_is_not_an_error(tmp_path):
    uploads, shipped = tmp_path / "up", tmp_path / "ship"
    uploads.mkdir()
    shipped.mkdir()
    runner = RecordingRunner()
    assert GoalHornPlayer([uploads], runner=runner).play_wah_wah() is False
    touch(uploads / "_wah_wah.wav")
    touch(shipped / "_wah_wah.wav")
    assert GoalHornPlayer([uploads, shipped]).wah_wah_path() == uploads / "_wah_wah.wav"
    assert GoalHornPlayer([uploads], enabled=False, runner=runner).play_wah_wah() is False


def test_shipped_wah_wah_is_reproducible_and_matches_the_horn_format():
    import importlib.util
    import wave

    script = Path(__file__).resolve().parents[1] / "scripts" / "make_wah_wah.py"
    spec = importlib.util.spec_from_file_location("make_wah_wah", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    shipped = module.OUT
    with wave.open(str(shipped)) as wah, wave.open(str(shipped.with_name("_default.wav"))) as horn:
        assert wah.getparams()[:3] == horn.getparams()[:3]
        assert 1.0 <= wah.getnframes() / wah.getframerate() <= 6.0
        frames = wah.readframes(wah.getnframes())
    assert frames == module.generate()


def test_the_audio_section_reads_and_saves_wah_wah(tmp_path):
    from scoreboard.config import Settings

    path = tmp_path / "scoreboard.toml"
    path.write_text("[audio]\nenabled = true\nwah_wah = false\n")
    assert Settings.load(path).audio.wah_wah is False
    Settings.load(path).save({"audio": {"wah_wah": True}})
    assert Settings.load(path).audio.wah_wah is True
    assert Settings.from_dict({}).audio.wah_wah is True
