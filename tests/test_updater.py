"""Tests for the app self-update flow (#32): check, apply, rollback."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import tarfile
from pathlib import Path

import pytest

from scoreboard import updater
from scoreboard.config import Settings


@pytest.fixture
def env(tmp_path, monkeypatch):
    app = tmp_path / "opt" / "scoreboard"
    (app / "scoreboard").mkdir(parents=True)
    (app / "scoreboard" / "__init__.py").write_text("OLD")
    (app / "VERSION").write_text("v2026.09.01\n")
    monkeypatch.setattr(updater, "APP_DIR", app)
    monkeypatch.setattr(updater, "STATE_FILE", tmp_path / "state" / "update-state.json")
    monkeypatch.setattr(updater, "DRIVER_COMMIT_FILE", tmp_path / "driver-commit")
    monkeypatch.setattr(updater, "HEALTH_SECONDS", 0)
    return app


_REAL_FETCH_MANIFEST = updater._fetch_manifest


@pytest.fixture(autouse=True)
def _unsigned_fixtures(monkeypatch):
    """Most tests fake the release listing without signatures; signing has its own tests below."""
    monkeypatch.setattr(
        updater,
        "_fetch_manifest",
        lambda assets, tag: updater._fetch_json(assets[updater.MANIFEST_ASSET]),
    )


def _bundle(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _fake_release(monkeypatch, *, tag="v2026.09.29", driver="abc1234", assets=True):
    manifest = {"driver_commit": driver, "sha256": "x"}

    def fetch(url):
        if url.endswith("manifest.json"):
            return manifest
        return {
            "tag_name": tag,
            "assets": (
                [
                    {"name": updater.BUNDLE_ASSET, "browser_download_url": "http://b/bundle"},
                    {
                        "name": updater.MANIFEST_ASSET,
                        "browser_download_url": "http://b/manifest.json",
                    },
                ]
                if assets
                else []
            ),
        }

    monkeypatch.setattr(updater, "_fetch_json", fetch)


def test_is_newer_orders_calver_including_same_day_suffix():
    assert updater.is_newer("v2026.09.29", "v2026.09.28")
    assert updater.is_newer("v2026.09.29.1", "v2026.09.29")
    assert updater.is_newer("v2026.09.29.10", "v2026.09.29.2")
    assert not updater.is_newer("v2026.09.29", "v2026.09.29")
    assert not updater.is_newer("v2026.09.28", "v2026.09.29")
    assert updater.is_newer("v2026.09.29", "")


def test_check_records_available_update(env, monkeypatch):
    _fake_release(monkeypatch)
    state = updater.check()
    assert state["available"] and state["applicable"]
    assert state["latest"] == "v2026.09.29"
    assert updater.read_state()["bundle_url"] == "http://b/bundle"


def test_check_up_to_date(env, monkeypatch):
    _fake_release(monkeypatch, tag="v2026.09.01")
    state = updater.check()
    assert not state["available"]
    assert state["reason"] == "Up to date"


def test_check_refuses_when_driver_changed(env, monkeypatch, tmp_path):
    (tmp_path / "driver-commit").write_text("51d3231deadbeef\n")
    _fake_release(monkeypatch, driver="ffff000")
    state = updater.check()
    assert state["available"] and not state["applicable"]
    assert "reflash" in state["reason"]


def test_check_accepts_driver_prefix_match(env, monkeypatch, tmp_path):
    (tmp_path / "driver-commit").write_text("51d3231deadbeef\n")
    _fake_release(monkeypatch, driver="51d3231")
    assert updater.check()["applicable"]


def test_check_release_without_bundle_needs_reflash(env, monkeypatch):
    _fake_release(monkeypatch, assets=False)
    state = updater.check()
    assert not state["applicable"]
    assert "reflash" in state["reason"]


def test_check_network_failure_is_recorded_not_raised(env, monkeypatch):
    def boom(url):
        raise OSError("no route")

    monkeypatch.setattr(updater, "_fetch_json", boom)
    assert "no route" in updater.check()["error"]


def _prepared(env, monkeypatch, bundle: bytes, *, healthy: bool):
    updater._write_state(
        {
            "latest": "v2026.09.29",
            "available": True,
            "applicable": True,
            "bundle_url": "http://b/bundle",
            "sha256": hashlib.sha256(bundle).hexdigest(),
        }
    )
    monkeypatch.setattr(updater, "_download", lambda url, dest: dest.write_bytes(bundle))
    calls: list[tuple[str, ...]] = []
    # The service only "comes up" if the new tree is in place *and* healthy.
    monkeypatch.setattr(updater, "_systemctl", lambda *a: calls.append(a) or True)
    monkeypatch.setattr(
        updater,
        "_service_active",
        lambda: healthy or (env / "scoreboard" / "__init__.py").read_text() == "OLD",
    )
    return calls


GOOD = {"scoreboard/__init__.py": "NEW"}


def test_apply_swaps_in_new_tree_when_service_comes_up(env, monkeypatch):
    calls = _prepared(env, monkeypatch, _bundle(GOOD), healthy=True)
    assert updater.apply() is True
    assert (env / "scoreboard" / "__init__.py").read_text() == "NEW"
    assert updater.installed_version() == "v2026.09.29"
    assert not env.with_name("scoreboard.prev").exists()
    assert calls == [("restart", updater.SERVICE)]
    state = updater.read_state()
    assert state["last_apply"]["outcome"] == "success"
    assert not state["available"]


def test_apply_rolls_back_when_service_does_not_come_up(env, monkeypatch):
    calls = _prepared(env, monkeypatch, _bundle(GOOD), healthy=False)
    # New tree (contents "NEW") makes the service report inactive.
    monkeypatch.setattr(
        updater,
        "_service_active",
        lambda: (env / "scoreboard" / "__init__.py").read_text() == "OLD",
    )
    assert updater.apply() is False
    assert (env / "scoreboard" / "__init__.py").read_text() == "OLD"
    assert updater.installed_version() == "v2026.09.01"
    assert calls == [("restart", updater.SERVICE)] * 2  # once on new, once on restore
    assert updater.read_state()["last_apply"]["outcome"] == "rolled_back"
    assert not env.with_name("scoreboard.prev").exists()
    assert not env.with_name("scoreboard.failed").exists()


def test_apply_rolls_back_when_restart_command_fails(env, monkeypatch):
    _prepared(env, monkeypatch, _bundle(GOOD), healthy=True)
    monkeypatch.setattr(updater, "_systemctl", lambda *a: False)
    assert updater.apply() is False
    assert (env / "scoreboard" / "__init__.py").read_text() == "OLD"


def test_apply_rejects_checksum_mismatch_without_touching_live_tree(env, monkeypatch):
    calls = _prepared(env, monkeypatch, _bundle(GOOD), healthy=True)
    state = updater.read_state()
    state["sha256"] = "0" * 64
    updater._write_state(state)
    assert updater.apply() is False
    assert (env / "scoreboard" / "__init__.py").read_text() == "OLD"
    assert calls == []
    assert updater.read_state()["last_apply"]["outcome"] == "failed"


def test_apply_rejects_path_traversal(env, monkeypatch):
    calls = _prepared(env, monkeypatch, _bundle({"../evil": "x", **GOOD}), healthy=True)
    assert updater.apply() is False
    assert not (env.parent / "evil").exists()
    assert calls == []


def test_apply_rejects_bundle_without_package(env, monkeypatch):
    calls = _prepared(env, monkeypatch, _bundle({"README": "x"}), healthy=True)
    assert updater.apply() is False
    assert calls == []


def test_apply_without_recorded_update_fails(env):
    assert updater.apply() is False


def test_wait_until_healthy_fails_on_first_inactive_poll(monkeypatch):
    monkeypatch.setattr(updater, "_service_active", lambda: False)
    assert updater.wait_until_healthy(5, 0) is False


def test_cli_check_honours_disabled_setting(env, monkeypatch, tmp_path):
    cfg = tmp_path / "scoreboard.toml"
    cfg.write_text("[update]\nenabled = false\n")
    monkeypatch.setattr(updater, "check", lambda *a: pytest.fail("should not check"))
    assert updater.main(["check", "--config", str(cfg)]) == 0


def test_cli_check_force_ignores_disabled_setting(env, monkeypatch):
    called = []
    monkeypatch.setattr(updater, "check", lambda *a: called.append(1) or {})
    assert updater.main(["check", "--force"]) == 0
    assert called


def _due_state(**over):
    state = {"available": True, "applicable": True, "branch": "main", "latest": "v2026.12.15"}
    return {**state, **over}


def test_auto_apply_due_only_overnight_for_a_clean_stable_update():
    from datetime import datetime

    night, day = datetime(2026, 12, 15, 3, 10), datetime(2026, 12, 15, 19, 0)
    assert updater.auto_apply_due(_due_state(), night) is True
    assert updater.auto_apply_due(_due_state(), day) is False
    assert updater.auto_apply_due(_due_state(), datetime(2026, 12, 15, 6, 0)) is False


@pytest.mark.parametrize(
    "over",
    [
        {"branch": "football"},
        {"failed_tag": "v2026.12.15"},
        {"applicable": False},
        {"available": False},
        {"error": "Could not check for updates: x"},
    ],
)
def test_auto_apply_not_due_when(over):
    from datetime import datetime

    assert updater.auto_apply_due(_due_state(**over), datetime(2026, 12, 15, 3, 0)) is False


def test_a_failed_install_is_remembered_so_it_is_not_retried(env):
    state = {"latest": "v9"}
    updater._record(state, "rolled_back", "x")
    assert updater.read_state()["failed_tag"] == "v9"


def test_cli_hourly_check_starts_apply_only_when_auto_apply_is_on(env, monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(updater, "check", lambda *a: _due_state())
    monkeypatch.setattr(updater, "auto_apply_due", lambda s: True)
    monkeypatch.setattr(updater, "_systemctl", lambda *a: started.append(a) or True)
    cfg = tmp_path / "scoreboard.toml"
    cfg.write_text("[update]\nauto_apply = false\n")
    assert updater.main(["check", "--config", str(cfg)]) == 0
    assert started == []
    cfg.write_text("[update]\nauto_apply = true\n")
    updater.main(["check", "--config", str(cfg)])
    assert started == [("start", "--no-block", updater.APPLY_UNIT)]
    started.clear()
    updater.main(["check", "--force", "--config", str(cfg)])  # the admin button never installs
    assert started == []


def test_update_config_defaults_on():
    assert Settings().update.auto_apply is False
    assert Settings().update.enabled is True
    assert Settings.from_dict({"update": {"enabled": False}}).update.enabled is False


# -- bundle builder -----------------------------------------------------


def test_build_app_bundle_matches_what_the_updater_expects(tmp_path):
    path = Path(__file__).resolve().parent.parent / "scripts" / "build-app-bundle.py"
    spec = importlib.util.spec_from_file_location("build_app_bundle", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.build("v2026.09.29", tmp_path)

    manifest = json.loads((tmp_path / "manifest.json").read_text())
    bundle = tmp_path / updater.BUNDLE_ASSET
    assert manifest["sha256"] == hashlib.sha256(bundle.read_bytes()).hexdigest()
    assert manifest["driver_commit"]
    dest = tmp_path / "out"
    updater._extract(bundle, dest)
    assert (dest / "scoreboard" / "updater.py").is_file()
    assert not list(dest.rglob("__pycache__"))


def test_build_app_bundle_includes_admin_dist_when_built(tmp_path):
    path = Path(__file__).resolve().parent.parent / "scripts" / "build-app-bundle.py"
    spec = importlib.util.spec_from_file_location("build_app_bundle", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>")
    (dist / "assets" / "app.js").write_text("js")
    module.build("v2026.09.29", tmp_path / "out", admin_dist=dist)
    dest = tmp_path / "x"
    updater._extract(tmp_path / "out" / updater.BUNDLE_ASSET, dest)
    assert (dest / "admin" / "index.html").is_file()
    assert (dest / "admin" / "assets" / "app.js").is_file()


# -- admin frontend redeploy (#185) --------------------------------------


@pytest.fixture
def admin(tmp_path, monkeypatch):
    directory = tmp_path / "share" / "admin"
    directory.mkdir(parents=True)
    (directory / "index.html").write_text("OLD-UI")
    monkeypatch.setattr(updater, "ADMIN_DIR", directory)
    return directory


WITH_UI = {**GOOD, "admin/index.html": "NEW-UI"}


def test_apply_redeploys_admin_frontend(env, admin, monkeypatch):
    _prepared(env, monkeypatch, _bundle(WITH_UI), healthy=True)
    assert updater.apply() is True
    assert (admin / "index.html").read_text() == "NEW-UI"
    assert not (env / "admin").exists()
    assert not admin.with_name("admin.prev").exists()
    assert not admin.with_name("admin.new").exists()


def test_apply_rolls_back_admin_frontend_with_the_backend(env, admin, monkeypatch):
    _prepared(env, monkeypatch, _bundle(WITH_UI), healthy=False)
    monkeypatch.setattr(
        updater,
        "_service_active",
        lambda: (env / "scoreboard" / "__init__.py").read_text() == "OLD",
    )
    assert updater.apply() is False
    assert (admin / "index.html").read_text() == "OLD-UI"
    assert not admin.with_name("admin.prev").exists()


def test_apply_without_admin_in_bundle_leaves_frontend_alone(env, admin, monkeypatch):
    _prepared(env, monkeypatch, _bundle(GOOD), healthy=True)
    assert updater.apply() is True
    assert (admin / "index.html").read_text() == "OLD-UI"


# -- image-level manifest (#284) ------------------------------------------

BOARD_IMAGE = {
    "files": {"scripts/a": "1", "systemd/a.service": "2"},
    "packages": ["python3", "alsa-utils"],
}


@pytest.fixture
def board_image(tmp_path, monkeypatch):
    path = tmp_path / "image-manifest.json"
    monkeypatch.setattr(updater, "IMAGE_MANIFEST_FILE", path)
    return path


def test_image_changes_match(board_image):
    board_image.write_text(json.dumps(BOARD_IMAGE))
    assert updater.image_changes(BOARD_IMAGE) == {
        "status": "match",
        "files": [],
        "packages": [],
        "command": "",
    }


def test_image_changes_lists_changed_files_and_new_packages(board_image):
    board_image.write_text(json.dumps(BOARD_IMAGE))
    release = {
        "files": {"scripts/a": "changed", "systemd/a.service": "2", "systemd/b.timer": "3"},
        "packages": ["python3", "alsa-utils", "mpg123", "dnsmasq"],
    }
    assert updater.image_changes(release) == {
        "status": "differs",
        "files": ["scripts/a", "systemd/b.timer"],
        "packages": ["dnsmasq", "mpg123"],
        "command": "sudo apt-get install -y dnsmasq mpg123",
    }


def test_image_changes_ignores_removed_packages(board_image):
    board_image.write_text(json.dumps(BOARD_IMAGE))
    release = {**BOARD_IMAGE, "packages": ["python3"]}
    assert updater.image_changes(release)["status"] == "match"


@pytest.mark.parametrize("content", [None, "not json", "[]"])
def test_image_changes_without_a_board_record_is_unknown_not_match(board_image, content):
    if content is not None:
        board_image.write_text(content)
    assert updater.image_changes(BOARD_IMAGE)["status"] == "unknown"


def test_image_changes_none_for_a_release_without_a_fingerprint(board_image):
    assert updater.image_changes(None) is None


def test_check_records_image_changes_and_still_applies(env, board_image, monkeypatch):
    board_image.write_text(json.dumps(BOARD_IMAGE))
    _fake_release(monkeypatch)
    real = updater._fetch_json

    def fetch(url):
        data = real(url)
        if url.endswith("manifest.json"):
            data = {**data, "image": {**BOARD_IMAGE, "packages": ["python3", "mpg123"]}}
        return data

    monkeypatch.setattr(updater, "_fetch_json", fetch)
    state = updater.check()
    assert state["applicable"] is True
    assert state["image_changes"]["status"] == "differs"
    assert state["image_changes"]["command"] == "sudo apt-get install -y mpg123"


def _load_script(name):
    path = Path(__file__).resolve().parent.parent / "scripts" / name
    spec = importlib.util.spec_from_file_location(name.removesuffix(".py"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_repo(root, *, script="a", unit="u", packages=("python3",)):
    (root / "image/files/scripts").mkdir(parents=True, exist_ok=True)
    (root / "image/files/systemd").mkdir(parents=True, exist_ok=True)
    (root / "image/layer").mkdir(parents=True, exist_ok=True)
    (root / "image/files/scripts/tool").write_text(script)
    (root / "image/files/systemd/x.service").write_text(unit)
    listing = "".join(f"    - {p}  # why\n" for p in packages)
    (root / "image/layer/scoreboard.yaml").write_text(
        f"  packages:\n{listing}\n  customize-hooks:\n    - x\n"
    )


def test_image_manifest_detects_script_unit_and_package_changes(tmp_path):
    module = _load_script("image_manifest.py")
    _fake_repo(tmp_path / "one")
    _fake_repo(tmp_path / "two", script="b", unit="v", packages=("python3", "mpg123"))
    one = module.build(tmp_path / "one")
    two = module.build(tmp_path / "two")
    assert set(one["files"]) == {"scripts/tool", "systemd/x.service"}
    assert one["packages"] == ["python3"]
    assert one["files"]["scripts/tool"] != two["files"]["scripts/tool"]
    assert one["files"]["systemd/x.service"] != two["files"]["systemd/x.service"]
    assert two["packages"] == ["mpg123", "python3"]


def test_image_manifest_lists_the_real_layer_packages():
    module = _load_script("image_manifest.py")
    manifest = module.build()
    assert "mpg123" in manifest["packages"]
    assert "scripts/scoreboard-setup-ap" in manifest["files"]
    assert "systemd/scoreboard.service" in manifest["files"]


def test_build_app_bundle_manifest_carries_the_image_fingerprint(tmp_path):
    module = _load_script("build-app-bundle.py")
    module.build("v2026.09.29", tmp_path)
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert manifest["image"] == _load_script("image_manifest.py").build()


# -- branch channels (#341) ----------------------------------------------


def _release(tag, *, prerelease=False, draft=False):
    return {
        "tag_name": tag,
        "prerelease": prerelease,
        "draft": draft,
        "assets": [
            {"name": updater.BUNDLE_ASSET, "browser_download_url": f"http://b/{tag}/bundle"},
            {
                "name": updater.MANIFEST_ASSET,
                "browser_download_url": f"http://b/{tag}/manifest.json",
            },
        ],
    }


LISTING = [
    _release("v2026.11.13.2-football", prerelease=True),
    _release("v2026.11.13.1"),
    _release("v2026.11.12.1-football", prerelease=True),
    _release("v2026.11.12.4-draft-thing", draft=True),
    _release("v2026.11.12"),
]


def _fake_listing(monkeypatch, listing=LISTING, latest="v2026.11.13.1"):
    def fetch(url):
        if url.endswith("manifest.json"):
            return {"driver_commit": "abc1234", "sha256": "deadbeef"}
        if url == updater.RELEASES_URL:
            return listing
        return _release(latest)

    monkeypatch.setattr(updater, "_fetch_json", fetch)


def test_tag_branch_reads_the_suffix():
    assert updater.tag_branch("v2026.11.13.2-football") == "football"
    assert updater.tag_branch("v2026.11.13") == "main"
    assert updater.tag_branch("v2026.11.13.2-two-words") == "two-words"
    assert updater.tag_branch("nonsense") == "main"


def test_is_newer_orders_within_a_branch_and_switches_across_branches():
    assert updater.is_newer("v2026.11.13.2-football", "v2026.11.12.1-football")
    assert not updater.is_newer("v2026.11.12.1-football", "v2026.11.13.2-football")
    # Different channel: always offered, even when the date is older.
    assert updater.is_newer("v2026.11.12.1-football", "v2026.11.13.1")
    assert updater.is_newer("v2026.11.12", "v2026.11.13.2-football")


def test_channels_lists_main_first_and_skips_drafts():
    assert updater.channels(LISTING) == ["main", "football"]
    assert updater.channels({"not": "a list"}) == ["main"]


def test_check_on_a_branch_follows_its_newest_prerelease(env, monkeypatch):
    _fake_listing(monkeypatch)
    state = updater.check("football")
    assert state["branch"] == "football"
    assert state["latest"] == "v2026.11.13.2-football"
    assert state["available"] and state["applicable"]
    assert state["bundle_url"] == "http://b/v2026.11.13.2-football/bundle"
    assert state["channels"] == ["main", "football"]


def test_check_on_main_still_uses_latest_and_ignores_prereleases(env, monkeypatch):
    _fake_listing(monkeypatch)
    state = updater.check("main")
    assert state["latest"] == "v2026.11.13.1"
    assert state["channels"] == ["main", "football"]


def test_switching_back_to_main_from_a_branch_build_is_offered(env, monkeypatch):
    (updater.APP_DIR / "VERSION").write_text("v2026.11.13.2-football\n")
    _fake_listing(monkeypatch, latest="v2026.11.12")
    state = updater.check("main")
    assert state["available"]
    assert state["latest"] == "v2026.11.12"


def test_branch_with_no_releases_is_reported_not_raised(env, monkeypatch):
    _fake_listing(monkeypatch)
    state = updater.check("nothing-here")
    assert "nothing-here" in state["error"]
    assert not state.get("available")
    assert "nothing-here" in state["channels"]


def test_listing_failure_does_not_break_the_stable_check(env, monkeypatch):
    def fetch(url):
        if url == updater.RELEASES_URL:
            raise OSError("rate limited")
        return _release("v2026.11.13.1") if "latest" in url else {"sha256": "x"}

    monkeypatch.setattr(updater, "_fetch_json", fetch)
    state = updater.check("main")
    assert state["latest"] == "v2026.11.13.1"
    assert state["channels"] == ["main"]


def test_configured_branch_reads_the_update_section(tmp_path):
    cfg = tmp_path / "scoreboard.toml"
    cfg.write_text('[update]\nbranch = "football"\n')
    assert updater.configured_branch(str(cfg)) == "football"


def test_invalid_branch_name_falls_back_to_main(tmp_path):
    from scoreboard.config import Settings

    cfg = tmp_path / "scoreboard.toml"
    cfg.write_text('[update]\nbranch = "../etc"\n')
    assert Settings.load(str(cfg)).update.branch == "main"


def test_latest_for_branch_picks_the_highest_version_not_the_first_listed():
    # GitHub lists by tag name, so ".9" arrives before ".21" (seen on the real
    # listing). The newest by version must win whatever the order.
    listing = [
        _release("v2026.11.13"),
        _release("v2026.11.13.9-football", prerelease=True),
        _release("v2026.11.13.8-football", prerelease=True),
        _release("v2026.11.13.21-football", prerelease=True),
        _release("v2026.11.13.20-football", prerelease=True),
        _release("v2026.11.13.2-football", prerelease=True),
        _release("v2026.11.14-football", prerelease=True),
        _release("v2026.11.14.1-football", draft=True),
    ]
    assert updater.latest_for_branch(listing, "football")["tag_name"] == "v2026.11.14-football"
    without_next_day = [r for r in listing if not r["tag_name"].startswith("v2026.11.14")]
    assert (
        updater.latest_for_branch(without_next_day, "football")["tag_name"]
        == "v2026.11.13.21-football"
    )
    assert (
        updater.latest_for_branch(list(reversed(without_next_day)), "football")["tag_name"]
        == "v2026.11.13.21-football"
    )


def test_check_on_a_branch_offers_the_highest_version(env, monkeypatch):
    listing = [
        _release("v2026.11.13"),
        _release("v2026.11.13.9-football", prerelease=True),
        _release("v2026.11.13.21-football", prerelease=True),
    ]
    _fake_listing(monkeypatch, listing)
    state = updater.check("football")
    assert state["latest"] == "v2026.11.13.21-football"
    assert state["bundle_url"] == "http://b/v2026.11.13.21-football/bundle"


# -- signed manifests ------------------------------------------------------


def _signed_world(monkeypatch, tmp_path, *, tamper=False, version="v2026.12.20", sign=True):
    """A real manifest signed with a throwaway key; the board is told to trust that key."""
    import shutil
    import subprocess

    if not shutil.which("openssl"):
        pytest.skip("openssl not installed")
    key = tmp_path / "k.pem"
    subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(key)], check=True)
    pub = subprocess.run(
        ["openssl", "pkey", "-in", str(key), "-pubout", "-outform", "DER"],
        check=True,
        capture_output=True,
    ).stdout[-32:]
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"version": version, "sha256": "x"}))
    mod = _load_script("build-app-bundle.py")
    mod.sign(tmp_path, key.read_text())
    raw = manifest.read_bytes() + (b" " if tamper else b"")
    sig = (tmp_path / "manifest.json.sig").read_bytes()
    from scoreboard import update_key

    monkeypatch.setattr(update_key, "PUBLIC_KEY_HEX", pub.hex())
    monkeypatch.setattr(
        updater, "_fetch_bytes", lambda url: raw if url.endswith("manifest.json") else sig
    )
    assets = {updater.MANIFEST_ASSET: "http://b/manifest.json"}
    if sign:
        assets[updater.SIGNATURE_ASSET] = "http://b/manifest.json.sig"
    return assets


def test_signed_manifest_is_accepted(monkeypatch, tmp_path):
    assets = _signed_world(monkeypatch, tmp_path)
    assert _REAL_FETCH_MANIFEST(assets, "v2026.12.20")["sha256"] == "x"


def test_tampered_manifest_is_refused(monkeypatch, tmp_path):
    assets = _signed_world(monkeypatch, tmp_path, tamper=True)
    with pytest.raises(ValueError, match="signature"):
        _REAL_FETCH_MANIFEST(assets, "v2026.12.20")


def test_unsigned_release_is_refused(monkeypatch, tmp_path):
    assets = _signed_world(monkeypatch, tmp_path, sign=False)
    with pytest.raises(ValueError, match="not signed"):
        _REAL_FETCH_MANIFEST(assets, "v2026.12.20")


def test_a_signed_manifest_for_another_release_is_refused(monkeypatch, tmp_path):
    assets = _signed_world(monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="different release"):
        _REAL_FETCH_MANIFEST(assets, "v2026.12.21")


def test_ed25519_rfc8032_vector_and_rejections():
    from scoreboard import ed25519

    pub = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    sig = bytes.fromhex(
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
    )
    assert ed25519.verify(pub, b"", sig)
    assert not ed25519.verify(pub, b"x", sig)
    assert not ed25519.verify(pub, b"", sig[:-1] + bytes([sig[-1] ^ 1]))
    assert not ed25519.verify(pub[:-1], b"", sig)


def test_the_shipped_public_key_is_a_valid_point():
    from scoreboard import ed25519
    from scoreboard.update_key import PUBLIC_KEY_HEX

    assert len(bytes.fromhex(PUBLIC_KEY_HEX)) == 32
    assert ed25519._decode(bytes.fromhex(PUBLIC_KEY_HEX)) is not None
