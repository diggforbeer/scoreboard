"""``[alerts]`` and ``[[alerts.profiles]]`` in the config file (#655)."""

from __future__ import annotations

from scoreboard.config import Settings

TOML = """
[alerts]
enabled = true

[[alerts.profiles]]
name = "print_done"
icon = "printer"
color = "#00ff88"
seconds = 6
sound = "alert_print_done"

[[alerts.profiles]]
name = "Not A Slug"
"""


def test_the_defaults_enable_alerts_with_no_extra_profiles():
    settings = Settings()
    assert settings.alerts.enabled is True
    assert settings.alerts.profiles == []


def test_profiles_load_from_toml_and_a_bad_row_is_dropped(tmp_path, caplog):
    path = tmp_path / "scoreboard.toml"
    path.write_text(TOML)
    settings = Settings.from_toml(path)
    assert [p.name for p in settings.alerts.profiles] == ["print_done"]
    profile = settings.alerts.profiles[0]
    assert (profile.icon, profile.color, profile.seconds) == ("printer", (0, 255, 136), 6)
    assert profile.sound == "alert_print_done"
    assert "Not A Slug" in caplog.text


def test_saving_the_switch_keeps_the_profile_rows(tmp_path):
    path = tmp_path / "scoreboard.toml"
    path.write_text(TOML)
    settings = Settings.from_toml(path)
    settings.save({"alerts": {"enabled": False}})
    assert settings.alerts.enabled is False
    assert [p.name for p in settings.alerts.profiles] == ["print_done"]
    assert "print_done" in path.read_text()
    assert [p.name for p in Settings.from_toml(path).alerts.profiles] == ["print_done"]


def test_an_unknown_alerts_key_warns_and_is_ignored(tmp_path, caplog):
    path = tmp_path / "scoreboard.toml"
    path.write_text("[alerts]\nenabled = true\nloudness = 11\n")
    assert Settings.from_toml(path).alerts.enabled is True
    assert "loudness" in caplog.text
