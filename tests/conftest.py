from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
import requests

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def score_payload() -> dict:
    """A trimmed capture of a real api-web.nhle.com /score response."""
    return json.loads((FIXTURES / "score.json").read_text())


@pytest.fixture
def mock_pins():
    """gpiozero's own MockFactory as the pin factory, for button tests (#50).

    Every gpiozero device built while this is active claims a simulated pin
    instead of real GPIO; ``mock_pins.pin(n).drive_low()``/``drive_high()``
    press and release a button wired to pin ``n``.
    """
    from gpiozero import Device
    from gpiozero.pins.mock import MockFactory

    previous = Device.pin_factory
    Device.pin_factory = MockFactory()
    yield Device.pin_factory
    Device.pin_factory.reset()
    Device.pin_factory = previous


@pytest.fixture
def standings_payload() -> dict:
    """Synthetic but shape-accurate /standings response (#40).

    Unlike ``score.json`` this is not a trimmed real capture: a live call
    made while filing #40 only ever returned the just-finished season's
    final standings (the off-season quirk documented on ``HockeyClient.
    standings``), so there was no in-season response to trim from. The
    field names and nesting mirror what that call actually returned.
    """
    return json.loads((FIXTURES / "standings.json").read_text())


def pytest_addoption(parser):
    parser.addoption(
        "--update-snapshots",
        action="store_true",
        default=False,
        help="Rewrite tests/snapshots/*.txt from the current rendering",
    )


@pytest.fixture
def update_snapshots(request) -> bool:
    return request.config.getoption("--update-snapshots")


@pytest.fixture(autouse=True)
def _college_table_file(tmp_path, monkeypatch):
    """The feed keeps its FBS table on disk; a test must never touch the real /var/lib one."""
    monkeypatch.setenv("SCOREBOARD_COLLEGE_TABLE_FILE", str(tmp_path / "college-table.json"))


class _OfflineSession:
    """Stands in for the football client's ``requests`` session: every request fails at once."""

    def get(self, url, **kwargs):
        raise requests.ConnectionError("offline: the tests never reach the network")

    def close(self):
        pass


@pytest.fixture(autouse=True)
def _football_feed_is_offline(monkeypatch):
    """No test reaches ESPN (#639). Anything that builds a real football client (an Engine, a
    ScoreboardApp's ``run()``) started a feed thread that made real requests; a ``stop()`` landing
    mid-request left the thread alive for seconds (``STOP_JOIN_SECONDS``), and the next test that
    counts ``football-feed`` threads failed, but only when the timing was unlucky. A client that
    fails at once cannot be mid-request. Tests that exercise the client pass their own session or
    patch ``_build_session`` themselves, which wins over this."""
    from scoreboard.football import api

    monkeypatch.setattr(api, "_build_session", _OfflineSession)


@pytest.fixture(autouse=True)
def _restore_idle_screens():
    """A test may register stand-in idle screens (``test_football_idle_selection.register``); they
    must never outlive it, or a later test on the same worker draws a fake view (a bool) instead
    of the real screen. This keeps that true for every test file, not just the one that owns the
    helper."""
    from scoreboard.football.idle_screens import IDLE_SCREENS

    saved = dict(IDLE_SCREENS)
    yield
    IDLE_SCREENS.clear()
    IDLE_SCREENS.update(saved)


def _feed_threads() -> set[threading.Thread]:
    return {t for t in threading.enumerate() if t.name == "football-feed" and t.is_alive()}


@pytest.fixture(autouse=True)
def no_leaked_feed_threads():
    """A test that starts a football feed thread must stop it (#639).

    One left alive is counted by every later test that asserts how many ``football-feed`` threads
    exist (tests/test_football_worker.py), so the failure showed up as a cascade in tests that did
    nothing wrong, and only when the order or timing was unlucky. Failing the test that started it
    names the culprit at once and every time. A thread that is mid-stop gets a moment to finish.
    """
    before = _feed_threads()
    yield
    leaked = _feed_threads() - before
    deadline = time.monotonic() + 2.0
    while leaked and time.monotonic() < deadline:
        time.sleep(0.02)
        leaked = {t for t in leaked if t.is_alive()}
    assert not leaked, (
        f"{len(leaked)} football-feed thread(s) still running after this test: stop the worker, "
        "engine or app it started (FeedWorker.stop(), Engine.stop(), ScoreboardApp.shutdown())"
    )
