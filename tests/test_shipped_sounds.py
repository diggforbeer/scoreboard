"""Every shipped sound must reach a board, by image and by in-app update (#318)."""

from __future__ import annotations

import importlib.util
import logging
import tarfile
from pathlib import Path

from scoreboard import audio

ROOT = Path(__file__).resolve().parent.parent
SHIPPED = sorted(p.name for p in (ROOT / "assets/horns").glob("_*.wav"))


def build_bundle(out: Path) -> Path:
    path = ROOT / "scripts" / "build-app-bundle.py"
    spec = importlib.util.spec_from_file_location("build_app_bundle", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.build("v2026.09.29", out, admin_dist=out / "no-admin")
    return out / "scoreboard-app.tar.gz"


def test_an_updated_board_finds_every_shipped_sound(tmp_path, monkeypatch):
    assert "_ding.wav" in SHIPPED and "_wah_wah.wav" in SHIPPED
    app = tmp_path / "opt" / "scoreboard"
    with tarfile.open(build_bundle(tmp_path / "dist")) as tar:
        tar.extractall(app, filter="data")
    monkeypatch.setattr(audio, "__file__", str(app / "scoreboard" / "audio.py"))
    found = [d for d in audio.default_directories() if d == app / "assets" / "horns"]
    assert found, "the bundle's sound directory is not searched"
    assert sorted(p.name for p in found[0].iterdir()) == SHIPPED


def test_the_image_installs_every_shipped_sound():
    layer = (ROOT / "image/layer/scoreboard.yaml").read_text()
    assert 'for wav in "$IGconf_sb_srcdir"/assets/horns/_*.wav; do' in layer
    assert 'install -m 0644 "$wav" "$1/usr/share/scoreboard/horns/"' in layer


def test_a_missing_sound_is_warned_about_once(tmp_path, caplog):
    player = audio.GoalHornPlayer([tmp_path], runner=lambda cmd: None)
    with caplog.at_level(logging.WARNING):
        assert not player.play_ding()
        assert not player.play_ding()
        assert not player.play_wah_wah()
    assert len(caplog.records) == 2
    assert player.last_error == "No wah-wah sound file was found"
