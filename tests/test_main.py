"""Tests for the ``scoreboard`` command line entry point.

``--dump`` is exercised end to end through ``main()`` with the hockey client
stubbed out; nothing here touches the network or a matrix backend.
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from scoreboard import __main__ as cli
from scoreboard.config import Settings
from scoreboard.hockey.api import HockeyApiError
from scoreboard.hockey.models import Game


@pytest.fixture
def games() -> list[Game]:
    payload = json.loads((Path(__file__).parent / "fixtures" / "score.json").read_text())
    # Pregame labels use "%-I", which Windows' strftime rejects; the dump
    # format is the same for every state, so finals and live games suffice.
    return [g for g in map(Game.from_api, payload["games"]) if not g.is_pregame]


def stub_client(monkeypatch, games=None, error=None):
    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

        def scores(self, date="now"):
            if error is not None:
                raise error
            return games

    monkeypatch.setattr(cli, "HockeyClient", FakeClient)


def dump_args(tmp_path, *extra: str) -> list[str]:
    # An explicit, absent config keeps the run off any real /boot or /etc file.
    return ["--dump", "-c", str(tmp_path / "absent.toml"), *extra]


def test_dump_prints_one_right_aligned_line_per_game(monkeypatch, tmp_path, capsys, games):
    stub_client(monkeypatch, games)

    assert cli.main(dump_args(tmp_path)) == 0

    assert capsys.readouterr().out.splitlines() == [
        "NYI  1 @ NJD  2  FINAL",
        "SJS  2 @ ANA  6  FINAL",
        "NSH  1 @ TBL  2  FINAL",
        "WSH  2 @ BOS  3  FINAL/SO",
        "CAR  3 @ FLA  5  INT2",
        "UTA  1 @ COL  1  INT2",
        "SEA  2 @ CGY  1  1ST 05:05",
    ]


def test_dump_with_no_games_says_so(monkeypatch, tmp_path, capsys):
    stub_client(monkeypatch, [])

    assert cli.main(dump_args(tmp_path)) == 0

    assert capsys.readouterr().out == "No games today.\n"


def test_dump_api_failure_exits_1_with_a_message_not_a_traceback(monkeypatch, tmp_path, capsys):
    stub_client(monkeypatch, error=HockeyApiError("boom"))

    assert cli.main(dump_args(tmp_path)) == 1

    captured = capsys.readouterr()
    assert "error: boom" in captured.err
    assert "Traceback" not in captured.err
    assert captured.out == ""


def test_dump_never_imports_a_matrix_backend(monkeypatch, tmp_path, games):
    # --dump must work on a machine with no matrix backend installed, so the
    # backend loader is imported only after the dump branch has returned.
    # Another test may already have imported these; clear them for this call
    # (monkeypatch restores the originals afterwards).
    watched = (
        "scoreboard.app",
        "scoreboard.display.matrix",
        "rgbmatrix",
        "RGBMatrixEmulator",
    )
    for name in watched:
        monkeypatch.delitem(sys.modules, name, raising=False)
    stub_client(monkeypatch, games)

    assert cli.main(dump_args(tmp_path)) == 0

    assert [name for name in watched if name in sys.modules] == []


def test_dump_survives_a_bad_timezone(monkeypatch, tmp_path, capsys, caplog, games):
    path = tmp_path / "scoreboard.toml"
    path.write_text('[scoreboard]\ntimezone = "America/Chicagoo"\n')
    stub_client(monkeypatch, games[:1])

    assert cli.main(["--dump", "-c", str(path)]) == 0

    assert capsys.readouterr().out == "NYI  1 @ NJD  2  FINAL\n"
    assert "America/Chicagoo" in caplog.text


def test_junk_log_level_falls_back_instead_of_crashing(monkeypatch, tmp_path, capsys, games):
    stub_client(monkeypatch, games[:1])

    assert cli.main(dump_args(tmp_path, "--log-level", "BOGUS")) == 0

    assert capsys.readouterr().out == "NYI  1 @ NJD  2  FINAL\n"


def test_config_path_reaches_settings_load(monkeypatch, tmp_path):
    seen = []

    def fake_load(path=None):
        seen.append(path)
        return Settings()

    monkeypatch.setattr(cli.Settings, "load", staticmethod(fake_load))
    stub_client(monkeypatch, [])

    cli.main(["--dump", "--config", str(tmp_path / "mine.toml")])

    assert seen == [str(tmp_path / "mine.toml")]


@pytest.mark.parametrize("backend", ["rgbmatrix", "RGBMatrixEmulator"])
def test_backend_accepts_the_two_known_backends(backend):
    assert cli.build_parser().parse_args(["--backend", backend]).backend == backend


def test_backend_rejects_anything_else(capsys):
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["--backend", "hub75"])

    assert "hub75" in capsys.readouterr().err


def test_demo_goes_through_the_matrix_backend_path_and_runs_the_demo_loop(monkeypatch, tmp_path):
    # The opposite of --dump: --demo needs a real matrix, so it must take the
    # same lazy app/backend import and construction as a normal run, then
    # call run_demo() instead of run(). Stand-in modules sit where the lazy
    # imports look, so reaching them proves the import happened; the loops
    # themselves are covered in test_app.py.
    calls = []

    class FakeApp:
        def __init__(self, settings, backend=None):
            calls.append(("init", backend))

        def install_signal_handlers(self):
            calls.append("signals")

        def run_demo(self):
            calls.append("run_demo")

        def run(self):
            calls.append("run")

    fake_app = types.ModuleType("scoreboard.app")
    fake_app.ScoreboardApp = FakeApp
    fake_matrix = types.ModuleType("scoreboard.display.matrix")
    fake_matrix.load_backend = lambda name=None: f"backend:{name}"
    monkeypatch.setitem(sys.modules, "scoreboard.app", fake_app)
    monkeypatch.setitem(sys.modules, "scoreboard.display.matrix", fake_matrix)

    argv = ["--demo", "--backend", "RGBMatrixEmulator", "-c", str(tmp_path / "absent.toml")]
    assert cli.main(argv) == 0

    assert calls == [("init", "backend:RGBMatrixEmulator"), "signals", "run_demo"]


def test_a_real_run_fetches_on_a_worker_thread_but_the_demo_does_not(monkeypatch, tmp_path):
    # #267: only the real entry point installs the threaded fetcher; the demo
    # fetches nothing, and every test keeps the synchronous default.
    from scoreboard.fetcher import ThreadedFetcher

    made = []

    class FakeApp:
        def __init__(self, settings, backend=None, **kwargs):
            made.append(kwargs)

        def make_mqtt_bridge(self):
            return None

        def install_signal_handlers(self):
            pass

        def run_demo(self):
            pass

        def run(self):
            pass

    fake_app = types.ModuleType("scoreboard.app")
    fake_app.ScoreboardApp = FakeApp
    fake_matrix = types.ModuleType("scoreboard.display.matrix")
    fake_matrix.load_backend = lambda name=None: f"backend:{name}"
    monkeypatch.setitem(sys.modules, "scoreboard.app", fake_app)
    monkeypatch.setitem(sys.modules, "scoreboard.display.matrix", fake_matrix)

    config = ["-c", str(tmp_path / "absent.toml")]
    assert cli.main(config) == 0
    assert cli.main(["--demo", *config]) == 0

    real, demo = made
    assert isinstance(real["fetcher"], ThreadedFetcher)
    assert "fetcher" not in demo
