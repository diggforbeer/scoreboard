"""Favourite-mode flow: preview -> countdown -> live -> final (held) -> next preview.

The app takes an injectable wall clock and monotonic clock, so a whole game
day can be walked in a few lines without sleeping.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from scoreboard.app import (
    LEADERS_TTL_SECONDS,
    SCHEDULE_TTL_SECONDS,
    SEASON_SERIES_TTL_SECONDS,
    STANDINGS_TTL_SECONDS,
    STREAKER_WAIT_SECONDS,
    ScoreboardApp,
)
from scoreboard.config import RotationEntry, Settings
from scoreboard.display.matrix import Backend
from scoreboard.hockey.api import HockeyApiError
from scoreboard.hockey.models import (
    PLAYOFF_LINE_MIN_GAMES,
    ClubStats,
    Game,
    GoalEvent,
    MeetingResult,
    PlayerSeasonDetail,
    SeasonSeriesRecord,
    SeriesMeeting,
    Shootout,
    ShootoutAttempt,
    SkaterLine,
    StandingsRow,
    Star,
)
from scoreboard.scene import Scene
from teamcfg import apply_team_kwargs, set_favourite, set_follow
from test_app import FakeGraphics, FakeMatrix, FakeOptions

FAV = "NSH"
PUCK_DROP = datetime(2026, 9, 23, 0, 0, tzinfo=UTC)  # 7:00 PM Chicago on the 22nd
NEXT_DROP = datetime(2026, 9, 24, 23, 0, tzinfo=UTC)


def game(gid: int, away: str, home: str, start: datetime, state: str = "FUT", **extra) -> Game:
    raw = {
        "id": gid,
        "gameState": state,
        "startTimeUTC": start.isoformat().replace("+00:00", "Z"),
        "awayTeam": {"abbrev": away, "score": extra.get("away_score", 0)},
        "homeTeam": {"abbrev": home, "score": extra.get("home_score", 0)},
        "period": extra.get("period", 0),
        "periodDescriptor": {"number": extra.get("period", 1), "periodType": "REG"},
        "clock": {"timeRemaining": "12:34", "inIntermission": extra.get("intermission", False)},
    }
    return Game.from_api(raw)


def score(g: Game, *, home: int | None = None, away: int | None = None) -> Game:
    """Return g with an updated score -- Game.home/away are nested TeamSide."""
    changes = {}
    if home is not None:
        changes["home"] = dataclasses.replace(g.home, score=home)
    if away is not None:
        changes["away"] = dataclasses.replace(g.away, score=away)
    return dataclasses.replace(g, **changes)


def tick(app: ScoreboardApp, clock: Clock, **delta) -> None:
    """Advance time and poll, as the real loop would have every minute."""
    clock.advance(**delta)
    app.refresh()


class Clock:
    """Wall and monotonic time that advance together."""

    def __init__(self, start: datetime) -> None:
        self.now = start
        self.mono = 1000.0

    def advance(self, **kwargs) -> None:
        delta = timedelta(**kwargs)
        self.now += delta
        self.mono += delta.total_seconds()


class RecordingHorn:
    """Fake GoalHornPlayer: records what would have played, plays nothing."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.ding_calls = 0
        self.wah_calls = 0
        self.football_calls: list[str] = []
        self.football_college: list[bool] = []
        self.alert_calls: list[str] = []
        self.stops = 0

    def play_alert(self, sound: str) -> bool:
        self.alert_calls.append(sound)
        return True

    def stop(self) -> None:
        self.stops += 1

    def play_football(self, kind: str, college: bool = False) -> bool:
        self.football_calls.append(kind)
        self.football_college.append(college)
        return True

    def play(self) -> bool:
        self.calls.append("horn")
        return True

    def play_ding(self) -> bool:
        self.ding_calls += 1
        return True

    def play_wah_wah(self) -> bool:
        self.wah_calls += 1
        return True


class FlowClient:
    def __init__(self) -> None:
        self.today: list[Game] = []
        self.season: list[Game] = []
        self.schedule_calls = 0
        self.fail_schedule = False
        self.standings_rows: list[StandingsRow] = []
        self.standings_calls = 0
        self.fail_standings = False
        self.goal_events: dict[int, tuple[GoalEvent, ...]] = {}
        self.team_rosters: dict[str, dict[int, PlayerSeasonDetail]] = {}
        #: game id -> tally; a missing id answers None, like a malformed payload.
        self.series: dict[int, SeasonSeriesRecord | None] = {}
        self.season_series_calls: list[int] = []
        self.fail_season_series = False
        self.club = ClubStats(skaters=(), goalies=())
        self.club_stats_calls: list[str] = []
        self.fail_club_stats = False
        self.stars: dict[int, tuple[Star, ...]] = {}
        self.three_stars_calls: list[int] = []
        self.fail_three_stars = False
        self.shootouts: dict[int, Shootout | None] = {}
        self.shootout_calls: list[int] = []
        self.fail_shootout = False
        self.game_stats_by_game: dict[int, object] = {}
        self.game_stats_calls: list[int] = []
        self.shot_maps: dict[int, object] = {}
        self.shot_map_calls: list[int] = []

    def shot_map(self, game_id):
        self.shot_map_calls.append(game_id)
        return self.shot_maps.get(game_id)

    def game_stats(self, game_id):
        self.game_stats_calls.append(game_id)
        return self.game_stats_by_game.get(game_id)

    def club_stats(self, team, date="now"):
        self.club_stats_calls.append(team)
        if self.fail_club_stats:
            raise HockeyApiError("boom")
        return self.club

    def season_series(self, game_id):
        self.season_series_calls.append(game_id)
        if self.fail_season_series:
            raise HockeyApiError("boom")
        return self.series.get(game_id)

    def scores(self, date="now"):
        return list(self.today)

    def situation(self, game_id):
        return None

    def shootout(self, game_id):
        self.shootout_calls.append(game_id)
        if self.fail_shootout:
            raise HockeyApiError("boom")
        return self.shootouts.get(game_id)

    def goal_scoring(self, game_id):
        return self.goal_events.get(game_id, ())

    def team_roster(self, team):
        return self.team_rosters.get(team, {})

    def three_stars(self, game_id):
        self.three_stars_calls.append(game_id)
        if self.fail_three_stars:
            raise HockeyApiError("boom")
        return self.stars.get(game_id, ())

    def schedule(self, team):
        self.schedule_calls += 1
        if self.fail_schedule:
            raise HockeyApiError("boom")
        return sorted(self.season, key=lambda g: g.start_utc)

    def standings(self, date="now"):
        self.standings_calls += 1
        if self.fail_standings:
            raise HockeyApiError("boom")
        return list(self.standings_rows)

    def close(self):
        pass


@pytest.fixture
def fake_backend() -> Backend:
    return Backend("fake", FakeMatrix, FakeOptions, FakeGraphics)


class FakeFootballClient:
    """Stands in for the ESPN client: an empty slate, instantly, no network."""

    last_error = ""

    def scores(self, date=None):
        return []

    def close(self):
        pass


def make_app(fake_backend, clock: Clock, client: FlowClient, horn=None, **cfg) -> ScoreboardApp:
    settings = Settings()
    set_favourite(settings, FAV)
    cfg = apply_team_kwargs(settings, cfg)
    for k, v in cfg.items():
        setattr(settings.scoreboard, k, v)
    return ScoreboardApp(
        settings,
        client=client,
        backend=fake_backend,
        clock=lambda: clock.now,
        monotonic=lambda: clock.mono,
        horn=horn or RecordingHorn(),
        football_client_factory=FakeFootballClient,
    )


@pytest.fixture
def day(fake_backend):
    """A game day: the favourite hosts TBL tonight, plays CAR in two days."""
    client = FlowClient()
    tonight = game(1, "TBL", FAV, PUCK_DROP)
    client.today = [
        game(9, "SEA", "CGY", PUCK_DROP - timedelta(hours=1), "LIVE", period=2),
        tonight,
    ]
    client.season = [
        game(0, FAV, "DAL", PUCK_DROP - timedelta(days=3), "OFF"),
        tonight,
        game(2, FAV, "CAR", NEXT_DROP),
        game(3, "COL", FAV, NEXT_DROP + timedelta(days=2)),
    ]
    clock = Clock(PUCK_DROP - timedelta(hours=6))
    app = make_app(fake_backend, clock, client)
    app.refresh()
    return app, clock, client


def scene(app):
    s = app.select_scene()
    return s.kind, (s.game.id if s.game else None)


def test_morning_of_the_game_is_a_preview(day):
    app, _, _ = day
    assert scene(app) == ("preview", 1)


def test_inside_the_countdown_window(day):
    app, clock, _ = day
    tick(app, clock, hours=4, minutes=30)  # 90 minutes to puck drop
    assert scene(app) == ("countdown", 1)


def test_countdown_window_is_configurable(day):
    app, _, _ = day
    app.settings.scoreboard.countdown_hours = 8
    assert scene(app) == ("countdown", 1)


def test_live_game_takes_priority(day):
    app, clock, client = day
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=1)
    tick(app, clock, hours=6, minutes=5)
    assert scene(app) == ("game", 1)


def test_watched_final_holds_from_the_moment_it_ended(day):
    """Live -> final while running: the hold starts when we saw it end."""
    app, clock, client = day
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=2)
    tick(app, clock, hours=7)  # 1h into the game
    assert scene(app) == ("game", 1)

    client.today[1] = dataclasses.replace(client.today[1], state="FINAL", period=3)
    tick(app, clock, hours=1, minutes=40)  # we watch it finish
    assert scene(app) == ("game", 1)

    tick(app, clock, minutes=29)
    assert scene(app) == ("game", 1), "still inside final_hold_minutes"

    tick(app, clock, minutes=2)
    assert scene(app) == ("preview", 2), "hold expired: preview the next game"
    assert client.schedule_calls == 1


def test_startup_hours_after_the_game_does_not_hold_the_final(fake_backend):
    """The bug: booting at 11 PM after a 7 PM game showed FINAL for 30 minutes."""
    client = FlowClient()
    finished = game(1, "TBL", FAV, PUCK_DROP, "FINAL", period=3)
    client.today = [finished]
    client.season = [finished, game(2, FAV, "CAR", NEXT_DROP)]
    app = make_app(fake_backend, Clock(PUCK_DROP + timedelta(hours=4)), client)
    app.refresh()
    assert scene(app) == ("preview", 2)


def test_startup_shortly_after_the_game_still_holds_the_final(fake_backend):
    """Estimated end = start + 2h30; booting 10 minutes after that is inside the hold."""
    client = FlowClient()
    finished = game(1, "TBL", FAV, PUCK_DROP, "FINAL", period=3)
    client.today = [finished]
    client.season = [finished, game(2, FAV, "CAR", NEXT_DROP)]
    clock = Clock(PUCK_DROP + timedelta(hours=2, minutes=40))
    app = make_app(fake_backend, clock, client)
    app.refresh()
    assert scene(app) == ("game", 1)

    tick(app, clock, minutes=25)  # 35 minutes past the estimated end
    assert scene(app) == ("preview", 2)


def test_startup_during_a_game_that_ran_long_is_not_cut_short(fake_backend):
    """A game still final-less at start+2h30 is live; the estimate never applies."""
    client = FlowClient()
    client.today = [game(1, "TBL", FAV, PUCK_DROP, "LIVE", period=3)]
    clock = Clock(PUCK_DROP + timedelta(hours=2, minutes=50))
    app = make_app(fake_backend, clock, client)
    app.refresh()
    assert scene(app) == ("game", 1)

    client.today[0] = dataclasses.replace(client.today[0], state="FINAL")
    tick(app, clock, minutes=5)  # watched it end at start+2h55
    tick(app, clock, minutes=25)
    assert scene(app) == ("game", 1), "hold runs from the observed end, not the estimate"


def test_final_hold_is_configurable(day):
    app, clock, client = day
    app.settings.scoreboard.final_hold_minutes = 5
    client.today[1] = dataclasses.replace(client.today[1], state="FINAL")
    tick(app, clock, hours=9)
    tick(app, clock, minutes=6)
    assert scene(app) == ("preview", 2)


def test_next_preview_becomes_countdown_in_its_own_window(day):
    app, clock, client = day
    client.today[1] = dataclasses.replace(client.today[1], state="FINAL")
    tick(app, clock, hours=9)
    tick(app, clock, hours=1)  # hold expired
    clock.now = NEXT_DROP - timedelta(minutes=45)
    app.refresh()
    assert scene(app) == ("countdown", 2)


def test_no_game_today_previews_the_next_one(fake_backend):
    client = FlowClient()
    client.today = [game(9, "SEA", "CGY", PUCK_DROP, "LIVE")]  # someone else's game
    client.season = [game(2, FAV, "CAR", NEXT_DROP)]
    app = make_app(fake_backend, Clock(PUCK_DROP), client)
    app.refresh()
    assert scene(app) == ("preview", 2)


def test_schedule_is_cached_for_an_hour(day):
    app, clock, client = day
    client.today[1] = dataclasses.replace(client.today[1], state="FINAL")
    tick(app, clock, hours=9)
    tick(app, clock, hours=1)
    for _ in range(5):
        app.select_scene()
    assert client.schedule_calls == 1
    tick(app, clock, hours=1, seconds=1)
    app.select_scene()
    assert client.schedule_calls == 2


def test_schedule_failure_falls_back_to_rotation(day):
    app, clock, client = day
    client.today[1] = dataclasses.replace(client.today[1], state="FINAL")
    client.fail_schedule = True
    tick(app, clock, hours=9)
    tick(app, clock, hours=1)
    kind, gid = scene(app)
    assert kind == "game" and gid in {9, 1}, "no schedule: fall back to today's rotation"


def test_schedule_failure_backs_off_instead_of_polling_every_frame(day):
    """A schedule outage must not be re-hit on every select_scene() call (#60)."""
    app, clock, client = day
    client.today[1] = dataclasses.replace(client.today[1], state="FINAL")
    client.fail_schedule = True
    tick(app, clock, hours=9)
    tick(app, clock, hours=1)  # hold expired: first schedule attempt happens here
    scene(app)
    assert client.schedule_calls == 1

    for _ in range(20):  # simulate ~10s of FRAME_INTERVAL polling with no time passing
        app.select_scene()
    assert client.schedule_calls == 1, "retries should back off, not fire every frame"

    tick(app, clock, seconds=SCHEDULE_TTL_SECONDS + 1)  # keeps refresh() fresh, unlike advance()
    app.select_scene()
    assert client.schedule_calls == 2, "a retry is still expected once the backoff elapses"


def test_draw_renders_every_scene_kind(day):
    """Each scene kind reaches the renderer without error."""
    app, clock, client = day
    app.draw()  # preview
    tick(app, clock, hours=5)
    app.draw()  # countdown
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE")
    app.refresh()
    app.draw()  # game
    assert app.matrix.swaps == 3


def test_fixture_file_still_parses_for_schedule_shape():
    """Season-schedule entries lack clock/period; from_api must cope."""
    raw = json.loads((Path(__file__).parent / "fixtures" / "score.json").read_text())["games"][0]
    for key in ("clock", "period", "periodDescriptor", "goals"):
        raw.pop(key, None)
    g = Game.from_api(raw)
    assert g.is_final and g.period == 0


# --------------------------------------------------------------------------
# goal detection and the goal scene
# --------------------------------------------------------------------------


def test_goal_fires_horn_and_scene_on_a_favourite_score_increase(day):
    app, clock, client = day
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=1)
    tick(app, clock, hours=6, minutes=5)
    assert scene(app) == ("game", 1)
    assert app.horn.calls == []

    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), home=1)
    tick(app, clock, minutes=1)
    assert app.horn.calls == ["horn"]
    assert scene(app) == ("goal", 1)


def test_first_sighting_of_a_game_never_fires_a_goal(fake_backend):
    """A game already 3-1 at startup must not celebrate on the first poll."""
    client = FlowClient()
    client.today = [game(1, "TBL", FAV, PUCK_DROP, "LIVE", period=2, home_score=3, away_score=1)]
    app = make_app(fake_backend, Clock(PUCK_DROP + timedelta(hours=1)), client)
    app.refresh()
    assert app.horn.calls == []
    assert scene(app) == ("game", 1)


def test_opponent_goal_does_not_fire(day):
    """The away team (TBL) scoring is not a home-team (NSH) celebration."""
    app, clock, client = day
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=1)
    tick(app, clock, hours=6, minutes=5)

    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), away=1)
    tick(app, clock, minutes=1)
    assert app.horn.calls == []
    assert scene(app)[0] == "game"


def test_opponent_goal_plays_the_wah_wah_but_not_the_horn_or_ding(day):
    app, clock, client = day
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=1)
    tick(app, clock, hours=6, minutes=5)
    assert app.horn.wah_calls == 0

    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), away=1)
    tick(app, clock, minutes=1)
    assert app.horn.wah_calls == 1
    assert app.horn.ding_calls == 0
    assert app.horn.calls == []
    tick(app, clock, minutes=1)
    assert app.horn.wah_calls == 1, "fires once per goal"


def test_favourite_goal_does_not_play_the_secondary_sound(day):
    app, clock, client = day
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=1)
    tick(app, clock, hours=6, minutes=5)
    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), home=1)
    tick(app, clock, minutes=1)
    assert app.horn.calls == ["horn"]
    assert app.horn.ding_calls == 0


def test_opponent_first_sighting_never_plays_the_secondary_sound(fake_backend):
    client = FlowClient()
    client.today = [game(1, "TBL", FAV, PUCK_DROP, "LIVE", period=2, home_score=0, away_score=2)]
    app = make_app(fake_backend, Clock(PUCK_DROP + timedelta(hours=1)), client)
    app.refresh()
    assert app.horn.ding_calls == 0


def test_opponent_goal_is_silent_in_an_unrelated_game_or_without_a_favourite(day):
    app, clock, client = day
    set_favourite(app.settings, "")
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=1)
    tick(app, clock, hours=6, minutes=5)
    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), away=1)
    tick(app, clock, minutes=1)
    assert app.horn.ding_calls == 0


def test_score_correction_downward_does_not_fire(day):
    app, clock, client = day
    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), home=2)
    tick(app, clock, hours=6, minutes=5)  # 0 -> 2 against the fixture's baseline: a real goal
    assert app.horn.calls == ["horn"]
    app.horn.calls.clear()

    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), home=1)
    tick(app, clock, minutes=1)  # a correction downward, not a goal
    assert app.horn.calls == []


def test_goal_scene_reverts_after_goal_flash_seconds(day):
    app, clock, client = day
    app.settings.scoreboard.goal_flash_seconds = 10
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=1)
    tick(app, clock, hours=6)
    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), home=1)
    tick(app, clock, seconds=1)
    assert scene(app) == ("goal", 1)

    clock.advance(seconds=9)
    assert scene(app) == ("goal", 1), "still inside the flash window"

    clock.advance(seconds=2)
    assert scene(app) == ("game", 1), "flash window elapsed: back to the normal scene"


def test_goal_override_does_not_leak_onto_a_different_game(day):
    """A goal in game 1 must not paint a goal screen over some other game."""
    app, clock, client = day
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=1)
    tick(app, clock, hours=6)
    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), home=1)
    tick(app, clock, seconds=1)
    assert app.last_goal is not None and app.last_goal[0] == 1

    from scoreboard.app import Scene

    unrelated = Scene("game", client.today[0])  # SEA @ CGY, unrelated game
    assert app._apply_goal_override(unrelated) is unrelated


def test_goal_does_not_override_countdown_or_preview(day):
    """A goal can only ever replace the exact 'game' scene it belongs to."""
    app, clock, client = day
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=1)
    tick(app, clock, hours=6)
    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), home=1)
    tick(app, clock, seconds=1)

    from scoreboard.app import Scene

    preview = Scene("preview", client.season[2])
    assert app._apply_goal_override(preview) is preview
    countdown = Scene("countdown", client.season[2])
    assert app._apply_goal_override(countdown) is countdown


def test_no_favourite_team_never_detects_goals(fake_backend):
    client = FlowClient()
    client.today = [game(1, "TBL", "NSH", PUCK_DROP, "LIVE")]
    settings_app = ScoreboardApp(
        Settings.from_dict({"scoreboard": {"favourite_team": ""}}),
        client=client,
        backend=fake_backend,
        clock=lambda: PUCK_DROP,
        monotonic=lambda: 1000.0,
        horn=RecordingHorn(),
    )
    settings_app.refresh()
    client.today[0] = score(client.today[0], home=1)
    settings_app.refresh()
    assert settings_app.horn.calls == []


def test_draw_dispatches_goal_scene(day):
    app, clock, client = day
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=1)
    tick(app, clock, hours=6)
    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), home=1)
    tick(app, clock, seconds=1)
    assert scene(app) == ("goal", 1)
    app.draw()  # must not raise; exercises Renderer.draw_goal via the real dispatch
    assert app.matrix.swaps >= 1


# --------------------------------------------------------------------------
# goal detail (#122 phase 2) -- fires later, decoupled from the goal scene
# --------------------------------------------------------------------------


def goal_event(
    team=FAV, scorer="F. FORSBERG", goals=1, strength="ev", player_id=8480000
) -> GoalEvent:
    return GoalEvent(
        team_abbrev=team,
        scorer_name=scorer,
        scorer_goals_to_date=goals,
        scorer_player_id=player_id,
        assists=(),
        strength=strength,
    )


def _score_the_favourite(client) -> None:
    """Live the tonight game and bump its score by one, as the earlier goal tests do."""
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=1)


def test_goal_detail_fires_after_the_goal_scene_once_landing_catches_up(day):
    """The score ticks up (score/now) before scoring (landing) has the entry -- #122's
    whole reason for two phases: goal detail must not wait on, or require, that."""
    app, clock, client = day
    app.settings.scoreboard.live_poll_seconds = 0
    _score_the_favourite(client)
    tick(app, clock, hours=6)
    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), home=1)
    tick(app, clock, seconds=1)
    assert scene(app) == ("goal", 1)

    app.refresh_goal_details()  # landing still hasn't caught up: baseline only
    assert scene(app) == ("goal", 1)

    event = goal_event()
    client.goal_events[1] = (event,)
    app.refresh_goal_details()
    assert scene(app) == ("goal", 1), "the favourite's goal light plays out first (#338)"

    clock.advance(seconds=app.settings.scoreboard.goal_flash_seconds)
    assert scene(app) == ("goal_detail", 1)
    assert app.select_scene().goal_event == event


def test_the_favourites_goal_light_plays_its_full_window_before_the_scorer(day):
    """#338: landing usually names the scorer within seconds of the goal, and the
    scorer screen used to replace the goal light the moment it did -- cutting
    the animation to about 2s. Now the light plays all of goal_flash_seconds,
    then the scorer screen gets all of goal_detail_seconds from the light's end."""
    app, clock, client = day
    app.settings.scoreboard.live_poll_seconds = 0
    app.settings.scoreboard.goal_flash_seconds = 6
    app.settings.scoreboard.goal_detail_seconds = 8
    _score_the_favourite(client)
    tick(app, clock, hours=6)
    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), home=1)
    tick(app, clock, seconds=1)
    app.refresh_goal_details()  # baseline
    clock.advance(seconds=2)
    client.goal_events[1] = (goal_event(),)
    app.refresh_goal_details()  # the scorer arrives 2s into the light

    assert scene(app) == ("goal", 1), "the scorer waits for the light"
    clock.advance(seconds=3.9)
    assert scene(app) == ("goal", 1), "still inside the light's 6s"
    clock.advance(seconds=0.2)
    assert scene(app) == ("goal_detail", 1), "the light is over: the scorer follows"
    clock.advance(seconds=7.7)
    assert scene(app) == ("goal_detail", 1), "8s of scorer, counted from the light's end"
    clock.advance(seconds=0.4)
    assert scene(app) == ("game", 1)


def test_a_scorer_that_arrives_after_the_light_shows_at_once(day):
    """The usual late case is unchanged: the scorer shows when it arrives."""
    app, clock, client = day
    app.settings.scoreboard.live_poll_seconds = 0
    _score_the_favourite(client)
    tick(app, clock, hours=6)
    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), home=1)
    tick(app, clock, seconds=1)
    app.refresh_goal_details()  # baseline
    clock.advance(seconds=app.settings.scoreboard.goal_flash_seconds + 3)
    assert scene(app) == ("game", 1), "the light is over and no scorer yet"
    client.goal_events[1] = (goal_event(),)
    app.refresh_goal_details()
    assert scene(app) == ("goal_detail", 1)


def test_goal_detail_reverts_to_the_game_scene_after_goal_detail_seconds(day):
    app, clock, client = day
    app.settings.scoreboard.live_poll_seconds = 0
    app.settings.scoreboard.goal_detail_seconds = 10
    _score_the_favourite(client)
    tick(app, clock, hours=6)
    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), home=1)
    tick(app, clock, seconds=1)
    app.refresh_goal_details()  # baseline
    client.goal_events[1] = (goal_event(),)
    app.refresh_goal_details()
    clock.advance(seconds=app.settings.scoreboard.goal_flash_seconds)  # past the goal light
    assert scene(app) == ("goal_detail", 1)

    clock.advance(seconds=9)
    assert scene(app) == ("goal_detail", 1), "still inside the detail window"

    clock.advance(seconds=2)
    assert scene(app) == ("game", 1), "detail window elapsed: back to the normal scene"


def test_goal_detail_override_does_not_leak_onto_a_different_game(day):
    app, clock, client = day
    app.settings.scoreboard.live_poll_seconds = 0
    _score_the_favourite(client)
    tick(app, clock, hours=6)
    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), home=1)
    tick(app, clock, seconds=1)
    app.refresh_goal_details()  # baseline
    client.goal_events[1] = (goal_event(),)
    app.refresh_goal_details()
    assert app._goal_detail is not None and app._goal_detail[0] == 1

    from scoreboard.app import Scene

    unrelated = Scene("game", client.today[0])  # SEA @ CGY, unrelated game
    assert app._apply_goal_override(unrelated) is unrelated


def test_goal_detail_does_not_override_countdown_or_preview(day):
    app, clock, client = day
    app.settings.scoreboard.live_poll_seconds = 0
    _score_the_favourite(client)
    tick(app, clock, hours=6)
    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), home=1)
    tick(app, clock, seconds=1)
    app.refresh_goal_details()  # baseline
    client.goal_events[1] = (goal_event(),)
    app.refresh_goal_details()

    from scoreboard.app import Scene

    preview = Scene("preview", client.season[2])
    assert app._apply_goal_override(preview) is preview
    countdown = Scene("countdown", client.season[2])
    assert app._apply_goal_override(countdown) is countdown


def test_draw_dispatches_goal_detail_scene(day):
    app, clock, client = day
    app.settings.scoreboard.live_poll_seconds = 0
    _score_the_favourite(client)
    tick(app, clock, hours=6)
    client.today[1] = score(dataclasses.replace(client.today[1], state="LIVE", period=1), home=1)
    tick(app, clock, seconds=1)
    app.refresh_goal_details()  # baseline
    client.goal_events[1] = (goal_event(),)
    app.refresh_goal_details()
    clock.advance(seconds=app.settings.scoreboard.goal_flash_seconds)  # past the goal light
    assert scene(app) == ("goal_detail", 1)
    app.draw()  # must not raise; exercises Renderer.draw_goal_detail via the real dispatch
    assert app.matrix.swaps >= 1


# --------------------------------------------------------------------------
# three stars of the game -- #156
# --------------------------------------------------------------------------


def star(rank: int, team: str = FAV, name: str = "F. Forsberg", goals=1, assists=0) -> Star:
    return Star(
        star=rank,
        player_id=8470000 + rank,
        team_abbrev=team,
        name=name,
        sweater_no=9,
        position="L",
        goals=goals,
        assists=assists,
        points=goals + assists,
    )


STARS = (star(1), star(2, "TBL", "N. Kucherov", 0, 2), star(3, name="J. Saros", goals=0))


def _watch_the_favourite_go_final(app, clock, client) -> None:
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=2)
    tick(app, clock, hours=7)
    client.today[1] = dataclasses.replace(client.today[1], state="FINAL", period=3)
    tick(app, clock, hours=1, minutes=40)


def test_three_stars_shows_once_landing_names_them(day):
    """FINAL can land in score/now before landing's threeStars -- poll until it's there."""
    app, clock, client = day
    app.settings.scoreboard.live_poll_seconds = 15
    _watch_the_favourite_go_final(app, clock, client)

    app.refresh_three_stars()  # landing hasn't named them yet
    assert client.three_stars_calls == [1]
    assert scene(app) == ("game", 1)

    client.stars[1] = STARS
    app.refresh_three_stars()  # inside live_poll_seconds: no refetch yet
    assert client.three_stars_calls == [1]

    clock.advance(seconds=15)
    app.refresh_three_stars()
    assert client.three_stars_calls == [1, 1]
    assert scene(app) == ("three_stars", 1)
    assert app.select_scene().stars == STARS


def test_three_stars_fetch_failure_is_retried(day):
    app, clock, client = day
    app.settings.scoreboard.live_poll_seconds = 0
    _watch_the_favourite_go_final(app, clock, client)
    client.stars[1] = STARS
    client.fail_three_stars = True
    app.refresh_three_stars()
    assert scene(app) == ("game", 1)

    client.fail_three_stars = False
    app.refresh_three_stars()
    assert scene(app) == ("three_stars", 1)


def test_three_stars_reverts_to_the_held_final_after_three_stars_seconds(day):
    app, clock, client = day
    app.settings.scoreboard.three_stars_seconds = 10
    _watch_the_favourite_go_final(app, clock, client)
    client.stars[1] = STARS
    app.refresh_three_stars()
    assert scene(app) == ("three_stars", 1)

    clock.advance(seconds=9)
    assert scene(app) == ("three_stars", 1), "still inside the three-stars window"

    clock.advance(seconds=2)
    assert scene(app) == ("game", 1), "window elapsed: the normal held final takes over"


def test_three_stars_never_fires_twice_for_the_same_game(day):
    app, clock, client = day
    app.settings.scoreboard.live_poll_seconds = 0
    _watch_the_favourite_go_final(app, clock, client)
    client.stars[1] = STARS
    app.refresh_three_stars()
    assert app._three_stars is not None

    app._three_stars = None  # as if the on-screen window already elapsed
    tick(app, clock, seconds=30)
    app.refresh_three_stars()

    assert app._three_stars is None
    assert client.three_stars_calls == [1], "fetched once, never re-armed"


def test_three_stars_not_shown_after_a_restart_mid_hold(fake_backend, day):
    """Found already final at startup is a first sighting, not a transition -- a
    restart after the screen already showed (or should have) must not show it again."""
    _, clock, client = day
    client.today[1] = dataclasses.replace(client.today[1], state="FINAL", period=3)
    client.stars[1] = STARS
    clock.now = PUCK_DROP + timedelta(hours=2, minutes=40)  # inside the estimated hold
    restarted = make_app(fake_backend, clock, client)
    restarted.refresh()
    restarted.refresh_three_stars()

    assert scene(restarted) == ("game", 1)
    assert client.three_stars_calls == []


def test_three_stars_ignores_a_non_favourite_game_going_final(day):
    app, clock, client = day
    app.settings.scoreboard.live_poll_seconds = 0
    client.stars[9] = STARS
    client.today[0] = dataclasses.replace(client.today[0], state="FINAL")  # SEA @ CGY, watched
    tick(app, clock, minutes=5)
    app.refresh_three_stars()

    assert client.three_stars_calls == []
    assert app._three_stars is None


def test_three_stars_keeps_an_all_opponent_selection(day):
    """Stars are whoever the hockey named -- nothing filters them to the favourite."""
    app, clock, client = day
    _watch_the_favourite_go_final(app, clock, client)
    opponents = tuple(star(i, "TBL", f"P. Opponent{i}") for i in (1, 2, 3))
    client.stars[1] = opponents
    app.refresh_three_stars()

    assert app.select_scene().stars == opponents


def test_three_stars_stops_polling_once_the_final_hold_is_over(day):
    app, clock, client = day
    app.settings.scoreboard.live_poll_seconds = 0
    _watch_the_favourite_go_final(app, clock, client)
    app.refresh_three_stars()  # never named
    assert app._three_stars_pending

    tick(app, clock, minutes=31)
    app.refresh_three_stars()
    assert app._three_stars_pending == {}
    assert client.three_stars_calls == [1]


def test_three_stars_state_pruned_once_the_game_leaves_the_slate(day):
    app, clock, client = day
    _watch_the_favourite_go_final(app, clock, client)
    client.stars[1] = STARS
    app.refresh_three_stars()
    assert app._three_stars_shown == {1}

    client.today = [g for g in client.today if g.id != 1]
    tick(app, clock, minutes=1)
    assert app._three_stars_shown == set()
    assert app._three_stars_pending == {}


def test_three_stars_pending_pruned_once_the_game_leaves_the_slate(day):
    app, clock, client = day
    _watch_the_favourite_go_final(app, clock, client)
    assert 1 in app._three_stars_pending

    client.today = [g for g in client.today if g.id != 1]
    tick(app, clock, minutes=1)
    app.refresh_three_stars()
    assert app._three_stars_pending == {}
    assert client.three_stars_calls == []


def test_three_stars_does_not_override_a_different_game(day):
    app, clock, client = day
    _watch_the_favourite_go_final(app, clock, client)
    client.stars[1] = STARS
    app.refresh_three_stars()

    from scoreboard.app import Scene

    unrelated = Scene("game", client.today[0])
    assert app._apply_goal_override(unrelated) is unrelated


def test_draw_dispatches_three_stars_scene(day):
    app, clock, client = day
    _watch_the_favourite_go_final(app, clock, client)
    client.stars[1] = STARS
    app.refresh_three_stars()
    assert scene(app) == ("three_stars", 1)
    app.draw()  # must not raise; exercises Renderer.draw_three_stars via the real dispatch
    assert app.matrix.swaps >= 1


# --------------------------------------------------------------------------
# standings (playoff picture) scene -- #40
# --------------------------------------------------------------------------


def standings_row(
    abbrev, seq, points=20, games_played=19, conference="W", streak_code="", streak_count=0
):
    return StandingsRow(
        abbrev=abbrev,
        conference=conference,
        division="C",
        division_sequence=1,
        wildcard_sequence=0,
        conference_sequence=seq,
        clinch_indicator="",
        points=points,
        games_played=games_played,
        wins=8,
        losses=8,
        ot_losses=3,
        streak_code=streak_code,
        streak_count=streak_count,
    )


def west_standings():
    """Ranked 4th-10th in a synthetic Western conference; NSH sits 6th."""
    return [
        standings_row("STL", 4, 45),
        standings_row("WPG", 5, 43),
        standings_row(FAV, 6, 42),
        standings_row("DAL", 7, 40),
        standings_row("COL", 8, 38),
        standings_row("CGY", 9, 36),
        standings_row("VGK", 10, 34),
    ]


def test_standings_suppressed_before_favourite_has_played(day):
    """games_played == 0 is the only signal the off-season final table isn't current (#40)."""
    app, clock, client = day
    client.standings_rows = [standings_row(FAV, 6, 42, games_played=0)]
    app.settings.scoreboard.rotate_seconds = 10
    tick(app, clock, seconds=10)  # lands in the "standings" half of the cadence
    assert scene(app)[0] == "preview"


def test_standings_suppressed_when_favourite_missing_from_standings(day):
    app, clock, client = day
    client.standings_rows = [standings_row("STL", 1, 45)]
    app.settings.scoreboard.rotate_seconds = 10
    tick(app, clock, seconds=10)
    assert scene(app)[0] == "preview"


def test_standings_suppressed_when_disabled(day):
    app, clock, client = day
    app.settings.scoreboard.show_standings = False
    app.settings.scoreboard.rotate_seconds = 10
    client.standings_rows = west_standings()
    tick(app, clock, seconds=10)
    assert scene(app)[0] == "preview"


def test_standings_alternates_with_preview_on_rotate_cadence(day):
    app, clock, client = day
    app.settings.scoreboard.rotate_seconds = 10
    client.standings_rows = west_standings()

    assert scene(app)[0] == "preview"

    tick(app, clock, seconds=10)
    s = app.select_scene()
    assert s.kind == "standings"
    assert [r.abbrev for r in s.standings] == ["STL", "WPG", FAV, "DAL", "COL"]

    tick(app, clock, seconds=10)
    assert scene(app)[0] == "preview"


def test_clock_stays_out_of_rotation_by_default(day):
    """show_clock_between_games is off by default -- existing installs see no change."""
    app, clock, _client = day
    for _ in range(6):
        assert scene(app)[0] != "clock"
        tick(app, clock, seconds=8)  # default rotate_seconds


def test_clock_joins_idle_rotation_when_enabled(day):
    app, clock, _client = day
    app.settings.scoreboard.show_clock_between_games = True
    app.settings.scoreboard.rotate_seconds = 10

    assert scene(app)[0] == "preview"

    tick(app, clock, seconds=10)
    assert scene(app)[0] == "clock"

    tick(app, clock, seconds=10)
    assert scene(app)[0] == "preview"


def test_clock_rotates_alongside_standings_and_preview(day):
    app, clock, client = day
    app.settings.scoreboard.show_clock_between_games = True
    app.settings.scoreboard.rotate_seconds = 10
    client.standings_rows = west_standings()

    kinds = []
    for _ in range(4):
        kinds.append(scene(app)[0])
        tick(app, clock, seconds=10)
    assert set(kinds) == {"preview", "standings", "clock"}, kinds
    # A full cycle is 3 slots wide; the 4th sample must repeat the 1st.
    assert kinds[3] == kinds[0]


def test_clock_between_games_never_interrupts_a_live_or_final_held_game(day):
    app, clock, client = day
    app.settings.scoreboard.show_clock_between_games = True
    app.settings.scoreboard.rotate_seconds = 10
    client.standings_rows = west_standings()
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=1)
    tick(app, clock, hours=6, minutes=5)
    assert scene(app) == ("game", 1)


def test_explicit_rotation_overrides_derived_default_with_per_entry_seconds(day):
    """An explicit [[rotation]] (#150) replaces the show_*/rotate_seconds-derived list entirely."""
    from scoreboard.config import RotationEntry

    app, clock, _client = day
    app.settings.rotation = [RotationEntry("clock", 3), RotationEntry("countdown_preview", 7)]

    assert scene(app)[0] == "clock"
    tick(app, clock, seconds=3)
    assert scene(app)[0] == "preview"
    tick(app, clock, seconds=7)
    assert scene(app)[0] == "clock"


def test_explicit_rotation_skips_unavailable_entries_and_falls_back(day):
    """An entry with nothing to show right now is skipped, not shown blank (#150 decision 2).

    Only "standings" is configured here -- not "countdown_preview" -- so even
    though there is an upcoming favourite game, it never appears; with
    standings itself ineligible (no rows), nothing in the rotation can be
    shown at all and the board falls back to cycling today's games by index.
    """
    from scoreboard.config import RotationEntry

    app, _clock, client = day
    client.standings_rows = []
    app.settings.rotation = [RotationEntry("standings", 5)]

    kind, gid = scene(app)
    assert kind == "game" and gid in {9, 1}


def test_standings_shown_when_no_more_games_are_scheduled(fake_backend):
    client = FlowClient()
    client.today = []
    client.season = []
    client.standings_rows = west_standings()
    app = make_app(fake_backend, Clock(PUCK_DROP), client)
    app.refresh()
    assert scene(app) == ("standings", None)


def test_standings_never_interrupts_a_live_or_final_held_game(day):
    app, clock, client = day
    client.standings_rows = west_standings()
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=1)
    tick(app, clock, hours=6, minutes=5)
    assert scene(app) == ("game", 1)


def test_standings_cached_for_an_hour(day):
    app, clock, client = day
    client.standings_rows = west_standings()
    for _ in range(5):
        app.select_scene()
    assert client.standings_calls == 1

    tick(app, clock, hours=1, seconds=1)
    app.select_scene()
    assert client.standings_calls == 2


def test_standings_fetch_failure_falls_back_to_preview(day):
    app, _clock, client = day
    client.fail_standings = True
    assert scene(app)[0] == "preview"


def test_standings_failure_backs_off_instead_of_polling_every_frame(day):
    """A standings outage must not be re-hit on every select_scene() call (#60)."""
    app, clock, client = day
    client.fail_standings = True
    app.settings.scoreboard.rotate_seconds = 10

    scene(app)  # first attempt
    assert client.standings_calls == 1

    for _ in range(20):  # simulate ~10s of FRAME_INTERVAL polling with no time passing
        app.select_scene()
    assert client.standings_calls == 1, "retries should back off, not fire every frame"

    tick(app, clock, seconds=STANDINGS_TTL_SECONDS + 1)  # keeps refresh() fresh, unlike advance()
    app.select_scene()
    assert client.standings_calls == 2, "a retry is still expected once the backoff elapses"


# -- matchup / season series (#157) -------------------------------------------


def test_matchup_never_in_the_implicit_default_rotation(day):
    """Opt-in only: a board with no [[rotation]] never shows it, or even fetches it."""
    app, clock, client = day
    app.settings.scoreboard.show_clock_between_games = True
    app.settings.scoreboard.rotate_seconds = 10
    client.standings_rows = west_standings()
    client.series[1] = SeasonSeriesRecord(2, 1)
    for _ in range(8):
        assert scene(app)[0] != "matchup"
        tick(app, clock, seconds=10)
    assert client.season_series_calls == []


def test_matchup_shown_when_listed_in_rotation(day):
    app, clock, client = day
    client.series[1] = SeasonSeriesRecord(away_wins=1, home_wins=2)
    app.settings.rotation = [RotationEntry("countdown_preview", 5), RotationEntry("matchup", 5)]

    assert scene(app) == ("preview", 1)
    tick(app, clock, seconds=5)
    s = app.select_scene()
    assert (s.kind, s.game.id) == ("matchup", 1)
    assert s.season_series == SeasonSeriesRecord(1, 2)
    assert client.season_series_calls == [1], "keyed on the upcoming game's own id"
    tick(app, clock, seconds=5)
    assert scene(app) == ("preview", 1)


def test_matchup_preseason_zero_zero_still_shows(day):
    """0-0 is a real answer (preseason, or no meeting finished yet), not "nothing to show"."""
    app, _clock, client = day
    client.series[1] = SeasonSeriesRecord(0, 0)
    app.settings.rotation = [RotationEntry("matchup", 5)]
    s = app.select_scene()
    assert s.kind == "matchup"
    assert s.season_series == SeasonSeriesRecord(0, 0)


def test_matchup_skipped_when_api_has_no_usable_tally(day):
    app, clock, client = day
    client.series = {}  # season_series() -> None, as for a missing/malformed payload
    app.settings.rotation = [RotationEntry("countdown_preview", 5), RotationEntry("matchup", 5)]
    for _ in range(4):
        assert scene(app) == ("preview", 1)
        tick(app, clock, seconds=5)


def test_matchup_skipped_with_no_upcoming_game(fake_backend):
    client = FlowClient()
    client.today = []
    client.season = []
    app = make_app(fake_backend, Clock(PUCK_DROP), client)
    app.settings.rotation = [RotationEntry("matchup", 5)]
    app.refresh()
    assert scene(app)[0] == "clock"  # show_clock_when_idle's fallback, not a blank matchup
    assert client.season_series_calls == []
    assert app._matchup_scene(None) is None


def test_matchup_not_shown_before_fetch_has_completed(day):
    """The status page (allow_fetch=False) with nothing cached: skipped, and no fetch."""
    app, _clock, client = day
    client.series[1] = SeasonSeriesRecord(2, 1)
    app.settings.rotation = [RotationEntry("countdown_preview", 5), RotationEntry("matchup", 5)]
    for _ in range(3):
        assert app.select_scene(allow_fetch=False).kind == "preview"
    assert client.season_series_calls == []


def test_matchup_cached_for_its_ttl(day):
    app, clock, client = day
    client.series[1] = SeasonSeriesRecord(2, 1)
    app.settings.rotation = [RotationEntry("matchup", 5)]
    for _ in range(20):
        app.select_scene()
    assert client.season_series_calls == [1]

    client.series[1] = SeasonSeriesRecord(3, 1)
    tick(app, clock, seconds=SEASON_SERIES_TTL_SECONDS + 1)
    assert app.select_scene().season_series == SeasonSeriesRecord(3, 1)
    assert client.season_series_calls == [1, 1]


def _series_with_meetings() -> SeasonSeriesRecord:
    """TBL @ NSH tonight; NSH won one at home, lost one in OT away (#168)."""
    return SeasonSeriesRecord(
        away_wins=1,
        home_wins=1,
        meetings=(
            SeriesMeeting(11, date(2025, 10, 14), "TBL", "NSH", 1, 4, "REG"),
            SeriesMeeting(12, date(2025, 12, 2), "NSH", "TBL", 2, 3, "OT"),
        ),
    )


def test_matchup_slot_gives_its_second_half_to_the_meetings(day):
    app, clock, client = day
    client.series[1] = _series_with_meetings()
    app.settings.rotation = [RotationEntry("countdown_preview", 10), RotationEntry("matchup", 10)]

    assert scene(app) == ("preview", 1)
    tick(app, clock, seconds=10)
    assert scene(app) == ("matchup", 1)
    tick(app, clock, seconds=4)
    assert scene(app) == ("matchup", 1)
    tick(app, clock, seconds=1)
    s = app.select_scene()
    assert (s.kind, s.game.id) == ("matchup_meetings", 1)
    assert s.season_series == _series_with_meetings(), "still the same fetch, just re-labelled"
    tick(app, clock, seconds=5)
    assert scene(app) == ("preview", 1)
    assert client.season_series_calls == [1]


def test_meetings_are_from_the_favourites_side_oldest_first(day):
    app, clock, client = day
    client.series[1] = _series_with_meetings()
    app.settings.rotation = [RotationEntry("matchup", 10)]
    tick(app, clock, seconds=5)
    s = app.select_scene()
    assert s.kind == "matchup_meetings"
    assert s.meetings == (
        MeetingResult(date(2025, 10, 14), True, 4, 1, ""),
        MeetingResult(date(2025, 12, 2), False, 2, 3, "OT"),
    )


def test_matchup_alone_in_the_rotation_still_alternates(day):
    app, clock, client = day
    client.series[1] = _series_with_meetings()
    app.settings.rotation = [RotationEntry("matchup", 10)]
    kinds = []
    for _ in range(4):
        kinds.append(scene(app)[0])
        tick(app, clock, seconds=5)
    assert kinds == ["matchup", "matchup_meetings"] * 2


def test_no_finished_meeting_keeps_the_tally_for_the_whole_slot(day):
    """0-0 with nothing played yet: there's no second frame to show."""
    app, clock, client = day
    client.series[1] = SeasonSeriesRecord(0, 0)
    app.settings.rotation = [RotationEntry("matchup", 10)]
    for _ in range(4):
        assert scene(app)[0] == "matchup"
        tick(app, clock, seconds=5)


def test_matchup_failure_backs_off_instead_of_polling_every_frame(day):
    app, clock, client = day
    client.fail_season_series = True
    app.settings.rotation = [RotationEntry("countdown_preview", 5), RotationEntry("matchup", 5)]

    for _ in range(20):
        assert scene(app)[0] == "preview"
    assert client.season_series_calls == [1]

    client.fail_season_series = False
    client.series[1] = SeasonSeriesRecord(2, 1)
    tick(app, clock, seconds=SEASON_SERIES_TTL_SECONDS + 5)  # past backoff, on the matchup slot
    assert scene(app) == ("matchup", 1)
    assert client.season_series_calls == [1, 1]


def test_matchup_failed_refresh_keeps_serving_the_cached_tally(day):
    app, clock, client = day
    client.series[1] = SeasonSeriesRecord(2, 1)
    app.settings.rotation = [RotationEntry("matchup", 5)]
    assert app.select_scene().season_series == SeasonSeriesRecord(2, 1)

    client.fail_season_series = True
    tick(app, clock, seconds=SEASON_SERIES_TTL_SECONDS + 1)
    assert app.select_scene().season_series == SeasonSeriesRecord(2, 1)
    assert len(client.season_series_calls) == 2


def test_matchup_cache_follows_the_upcoming_game(day):
    """A new upcoming matchup fetches its own tally; the old one isn't kept around."""
    app, _clock, client = day
    client.series = {1: SeasonSeriesRecord(2, 1), 2: SeasonSeriesRecord(0, 1)}
    tonight, next_game = client.season[1], client.season[2]
    assert app._matchup_scene(tonight).season_series == SeasonSeriesRecord(2, 1)
    assert app._matchup_scene(next_game).season_series == SeasonSeriesRecord(0, 1)
    assert client.season_series_calls == [1, 2]
    assert set(app._season_series) == {2}


def test_matchup_never_interrupts_a_live_game(day):
    app, clock, client = day
    client.series[1] = SeasonSeriesRecord(2, 1)
    app.settings.rotation = [RotationEntry("matchup", 5)]
    client.today[1] = dataclasses.replace(client.today[1], state="LIVE", period=1)
    tick(app, clock, hours=6, minutes=5)
    assert scene(app) == ("game", 1)


def test_draw_dispatches_matchup_scene(day):
    app, _clock, client = day
    client.series[1] = SeasonSeriesRecord(2, 1)
    app.settings.rotation = [RotationEntry("matchup", 5)]
    assert scene(app)[0] == "matchup"
    app.draw()  # must not raise; exercises Renderer.draw_matchup via the real dispatch
    assert app.matrix.swaps == 1


def test_draw_dispatches_standings_scene(fake_backend):
    client = FlowClient()
    client.today = []
    client.season = []
    client.standings_rows = west_standings()
    app = make_app(fake_backend, Clock(PUCK_DROP), client)
    app.refresh()
    assert scene(app)[0] == "standings"
    app.draw()  # must not raise; exercises Renderer.draw_standings via the real dispatch
    assert app.matrix.swaps == 1


# -- leaders / favourite's top players (#201) ---------------------------------


def _club() -> ClubStats:
    return ClubStats(
        skaters=(SkaterLine(1, "A. One", 0, 0, 0), SkaterLine(2, "B. Two", 0, 0, 0)),
        goalies=(),
    )


def test_leaders_never_in_the_implicit_default_rotation(day):
    app, clock, client = day
    client.club = _club()
    for _ in range(6):
        tick(app, clock, seconds=7)
        assert scene(app)[0] != "leaders"
    assert client.club_stats_calls == []


def test_leaders_shown_when_listed_even_with_everyone_at_zero(day):
    app, _, client = day
    client.club = _club()
    app.settings.rotation = [RotationEntry("leaders", 5)]
    s = app.select_scene()
    assert s.kind == "leaders"
    assert s.leaders.goals.name in {"A. One", "B. Two"}
    assert client.club_stats_calls == [FAV]


def test_leaders_pick_is_stable_between_frames(day):
    app, _, client = day
    client.club = ClubStats(tuple(SkaterLine(i, f"P. {i}", 0, 0, 0) for i in range(30)), ())
    app.settings.rotation = [RotationEntry("leaders", 5)]
    first = app.select_scene().leaders
    assert all(app.select_scene().leaders == first for _ in range(5))
    assert len(client.club_stats_calls) == 1


def test_leaders_skipped_before_the_season_has_any_players(day):
    app, _, _client = day
    app.settings.rotation = [RotationEntry("countdown_preview", 5), RotationEntry("leaders", 5)]
    assert scene(app)[0] == "preview"  # empty arrays: skipped, not drawn blank
    assert app._leaders_scene() is None


def test_leaders_cached_then_refetched_after_ttl(day):
    app, clock, client = day
    client.club = _club()
    app.settings.rotation = [RotationEntry("leaders", 5)]
    app.select_scene()
    app.select_scene()
    assert len(client.club_stats_calls) == 1
    tick(app, clock, seconds=LEADERS_TTL_SECONDS + 1)
    app.select_scene()
    assert len(client.club_stats_calls) == 2


def test_leaders_failure_backs_off_and_keeps_cached(day):
    app, clock, client = day
    client.club = _club()
    app.settings.rotation = [RotationEntry("leaders", 5)]
    first = app.select_scene().leaders
    client.fail_club_stats = True
    tick(app, clock, seconds=LEADERS_TTL_SECONDS + 1)
    assert app.select_scene().leaders == first
    app.select_scene()
    assert len(client.club_stats_calls) == 2, "failure must not retry every frame"


def test_leaders_skipped_with_no_favourite(day):
    app, _, client = day
    client.club = _club()
    set_favourite(app.settings, "")
    app.settings.rotation = [RotationEntry("leaders", 5)]
    assert app._leaders_scene() is None
    assert client.club_stats_calls == []


# --------------------------------------------------------------------------
# following more teams: live-game turns and the red zone (#260)
# --------------------------------------------------------------------------


def _live(g: Game, **scores) -> Game:
    return score(dataclasses.replace(g, state="LIVE", period=1), **scores)


@pytest.fixture
def followed(day):
    """The day above, also following SEA (live at SEA @ CGY all along)."""
    app, clock, client = day
    set_follow(app.settings, ["SEA"])
    app.refresh()
    return app, clock, client


def test_a_followed_teams_live_game_shares_the_screen_with_the_favourites_preview(followed):
    """#331: SEA live must not hide tonight's NSH game for the whole pregame."""
    app, clock, _client = followed
    app.settings.scoreboard.rotate_seconds = 10
    assert _seconds_on_screen(app, clock, 15) == {("game", 9): 10, ("preview", 1): 5}


def test_unfollowed_live_games_never_displace_the_favourites_idle_rotation(day):
    app, _clock, _client = day
    assert scene(app) == ("preview", 1), "SEA @ CGY is live but nobody follows it"


def _seconds_on_screen(app, clock, seconds: int) -> dict:
    """Sample the scene once a second for ``seconds``: game id -> seconds shown."""
    shown: dict = {}
    for _ in range(seconds):
        kind, gid = scene(app)
        shown[(kind, gid)] = shown.get((kind, gid), 0) + 1
        clock.advance(seconds=1)
    return shown


def test_the_favourite_in_play_holds_the_screen_while_others_are_live(followed):
    app, clock, client = followed
    app.settings.scoreboard.rotate_seconds = 10
    client.today[1] = _live(client.today[1])
    tick(app, clock, hours=6)
    assert _seconds_on_screen(app, clock, 60) == {("game", 1): 60}


def test_the_favourites_intermission_gives_others_turns_and_itself_a_quick_one(followed):
    app, clock, client = followed
    app.settings.scoreboard.rotate_seconds = 10
    client.today[1] = dataclasses.replace(_live(client.today[1]), in_intermission=True)
    tick(app, clock, hours=6)
    assert _seconds_on_screen(app, clock, 60) == {("game", 1): 20, ("game", 9): 40}


def test_the_favourites_intermission_stays_up_with_nothing_else_live(day):
    app, clock, client = day
    set_follow(app.settings, ["SEA"])
    client.today[0] = dataclasses.replace(client.today[0], state="OFF")
    client.today[1] = dataclasses.replace(_live(client.today[1]), in_intermission=True)
    tick(app, clock, hours=6)
    assert _seconds_on_screen(app, clock, 30) == {("game", 1): 30}


def test_followed_games_take_equal_turns_while_the_favourite_is_not_playing(followed):
    app, clock, client = followed
    app.settings.scoreboard.rotate_seconds = 10
    set_follow(app.settings, ["SEA", "DAL"])
    client.today.append(game(7, "DAL", "COL", PUCK_DROP - timedelta(hours=1), "LIVE", period=1))
    tick(app, clock, seconds=1)
    # Two 25s cycles: each live game gets a full turn, the pregame favourite half of one.
    assert _seconds_on_screen(app, clock, 50) == {
        ("game", 9): 20,
        ("game", 7): 20,
        ("preview", 1): 10,
    }


def test_once_the_followed_game_ends_the_favourite_rotation_returns(followed):
    app, clock, client = followed
    client.today[0] = dataclasses.replace(client.today[0], state="OFF")
    tick(app, clock, minutes=1)
    assert scene(app) == ("preview", 1), "only the favourite's final is held"


def test_the_favourites_held_final_gets_a_quick_turn_beside_a_live_followed_game(followed):
    app, clock, client = followed
    app.settings.scoreboard.rotate_seconds = 10
    client.today[1] = _live(client.today[1])
    tick(app, clock, hours=6)
    client.today[1] = dataclasses.replace(client.today[1], state="OFF")
    tick(app, clock, hours=3)
    assert _seconds_on_screen(app, clock, 60) == {("game", 1): 20, ("game", 9): 40}


def test_a_followed_teams_goal_interrupts_whichever_game_is_up_without_the_horn(followed):
    app, clock, client = followed
    app.settings.scoreboard.rotate_seconds = 1000
    client.today[1] = _live(client.today[1])
    tick(app, clock, hours=6)
    if scene(app) != ("game", 1):
        tick(app, clock, seconds=1000)
    assert scene(app) == ("game", 1), "NSH's turn on screen"

    client.today[0] = _live(client.today[0], away=1)  # SEA scores at CGY
    tick(app, clock, seconds=1)
    assert scene(app) == ("goal", 9)
    assert app.select_scene().goal_team == "SEA", "the screen says who scored (#265)"
    assert app.horn.calls == [], "the horn is the favourite's alone"


def test_a_followed_teams_scorer_still_replaces_its_quick_goal_flash_at_once(followed):
    """#338 holds only the favourite's goal light: a followed team's goal is a
    quick update, so its scorer screen still replaces the plain flash as soon
    as landing names the scorer."""
    app, clock, client = followed
    app.settings.scoreboard.live_poll_seconds = 0
    client.today[1] = _live(client.today[1])
    tick(app, clock, hours=6)
    app.refresh_goal_details()  # baseline both live followed games

    client.today[0] = _live(client.today[0], away=1)  # SEA scores at CGY
    tick(app, clock, seconds=1)
    assert scene(app) == ("goal", 9)
    client.goal_events[9] = (goal_event(team="SEA", scorer="J. EBERLE"),)
    app.refresh_goal_details()
    assert scene(app) == ("goal_detail", 9), "inside the flash window, no waiting"


def test_the_favourites_goal_still_sounds_the_horn_while_following_others(followed):
    app, clock, client = followed
    client.today[1] = _live(client.today[1])
    tick(app, clock, hours=6)
    client.today[1] = _live(client.today[1], home=1)
    tick(app, clock, seconds=1)
    assert scene(app) == ("goal", 1)
    assert app.select_scene().goal_team == FAV
    assert app.horn.calls == ["horn"]


def test_a_followed_teams_opponent_scoring_does_not_interrupt(followed):
    app, clock, client = followed
    client.today[0] = _live(client.today[0], home=1)  # CGY, not SEA
    tick(app, clock, seconds=1)
    assert scene(app) == ("game", 9)
    assert app.last_goal is None


def test_a_followed_team_scoring_on_the_favourite_is_not_celebrated(day):
    app, clock, client = day
    set_follow(app.settings, ["TBL"])
    client.today[1] = _live(client.today[1])
    tick(app, clock, hours=6)

    client.today[1] = _live(client.today[1], away=1)  # TBL scores on NSH
    tick(app, clock, seconds=1)
    assert scene(app) == ("game", 1)
    assert app.last_goal is None

    client.today[1] = _live(client.today[1], away=1, home=1)  # NSH
    tick(app, clock, seconds=1)
    assert scene(app) == ("goal", 1)
    assert app.horn.calls == ["horn"]


def test_two_followed_teams_meeting_each_fire_their_own_goals(day):
    """Neither is the favourite, so both sides' goals interrupt."""
    app, clock, client = day
    set_follow(app.settings, ["SEA", "CGY"])
    tick(app, clock, seconds=1)

    client.today[0] = _live(client.today[0], away=1)  # SEA
    tick(app, clock, seconds=1)
    assert scene(app) == ("goal", 9)
    app.last_goal = None

    client.today[0] = _live(client.today[0], away=1, home=1)  # CGY
    tick(app, clock, seconds=1)
    assert scene(app) == ("goal", 9)
    assert app.horn.calls == []


def test_no_scorer_screen_for_a_followed_teams_goal_on_the_favourite(day):
    app, clock, client = day
    set_follow(app.settings, ["TBL"])
    app.settings.scoreboard.live_poll_seconds = 0
    client.today[1] = _live(client.today[1])
    tick(app, clock, hours=6)
    app.refresh_goal_details()  # baseline

    client.goal_events[1] = (goal_event(team="TBL", scorer="N. KUCHEROV"),)
    app.refresh_goal_details()
    assert app._goal_detail is None


def test_goals_already_on_the_board_when_a_team_is_followed_do_not_fire(day):
    app, clock, client = day
    client.today[0] = _live(client.today[0], away=3)
    tick(app, clock, seconds=1)
    set_follow(app.settings, ["SEA"])
    tick(app, clock, seconds=1)
    assert app.last_goal is None


def test_followed_teams_live_games_cycle_with_no_favourite_set(followed):
    app, _clock, _client = followed
    set_favourite(app.settings, "")
    set_follow(app.settings, ["SEA"])
    assert scene(app) == ("game", 9)


def test_a_followed_teams_goal_detail_interrupts_the_other_game(followed):
    app, clock, client = followed
    app.settings.scoreboard.live_poll_seconds = 0
    app.settings.scoreboard.goal_flash_seconds = 0
    client.today[1] = _live(client.today[1])
    tick(app, clock, hours=6)
    app.refresh_goal_details()  # baseline both live followed games

    client.goal_events[9] = (goal_event(team="SEA", scorer="J. EBERLE"), goal_event(team="CGY"))
    app.refresh_goal_details()
    assert app._goal_detail is not None and app._goal_detail[0] == 9
    assert app._goal_detail[2].team_abbrev == "SEA", "only the followed team's goal"

    from scoreboard.app import Scene

    assert app._apply_goal_override(Scene("game", client.today[1])).kind == "goal_detail"


def test_changing_who_is_followed_rebaselines_goal_detail(followed):
    app, _clock, _client = followed
    app.settings.scoreboard.live_poll_seconds = 0
    app.refresh_goal_details()
    assert app._shown_goal_events == {9: 0}

    new = Settings.from_dict({"scoreboard": {"favourite_team": FAV, "also_follow": ["CGY"]}})
    app._apply_reloaded_settings(new)
    assert app._shown_goal_events == {}
    assert app._goal_events == {}


def test_situation_is_fetched_for_every_live_followed_game(followed):
    app, clock, client = followed
    client.today[1] = _live(client.today[1])
    tick(app, clock, hours=6)
    assert {g.id for g in app.situation_targets()} == {1, 9}


def test_three_stars_interrupt_a_live_followed_games_turn(followed):
    app, clock, client = followed
    app.settings.scoreboard.rotate_seconds = 1000
    app.settings.scoreboard.live_poll_seconds = 0
    _watch_the_favourite_go_final(app, clock, client)
    if scene(app) != ("game", 9):
        tick(app, clock, seconds=1000)
    assert scene(app) == ("game", 9), "SEA's turn on screen"

    client.stars[1] = STARS
    app.refresh_three_stars()
    assert scene(app) == ("three_stars", 1)


def test_a_followed_teams_shootout_win_is_not_a_red_zone_goal(followed):
    """The headline score only moves when a shootout is decided (#259)."""
    app, clock, client = followed
    client.today[1] = _live(client.today[1])
    tick(app, clock, hours=6)
    client.today[0] = dataclasses.replace(_live(client.today[0]), period_type="SO")
    tick(app, clock, seconds=1)
    client.today[0] = dataclasses.replace(_live(client.today[0], away=1), period_type="SO")
    tick(app, clock, seconds=1)
    assert app.last_goal is not None, "still detected"
    assert scene(app) == ("game", 1), "but no GOAL screen over the favourite's game"


def test_a_followed_teams_shootout_is_fetched(followed):
    app, clock, client = followed
    client.today[0] = dataclasses.replace(_live(client.today[0]), period_type="SO")
    tick(app, clock, seconds=1)
    assert [g.id for g in app.shootout_targets()] == [9]


# -- scores grid (#269) ----------------------------------------------------


def league_night(fake_backend, *, games: int = 6, **cfg):
    """A busy night the favourite isn't playing: ``games`` other games, none NSH."""
    client = FlowClient()
    teams = ["SEA", "CGY", "TOR", "MTL", "EDM", "VAN", "BOS", "NYR", "DAL", "COL"]
    client.today = [
        game(100 + i, teams[2 * i % 10], teams[(2 * i + 1) % 10], PUCK_DROP, "LIVE", period=2)
        for i in range(games)
    ]
    client.season = [game(2, FAV, "CAR", NEXT_DROP)]
    clock = Clock(PUCK_DROP + timedelta(minutes=30))
    app = make_app(fake_backend, clock, client, **cfg)
    app.refresh()
    return app, clock, client


def grid_ids(app) -> list[int]:
    s = app.select_scene()
    assert s.kind == "scores", s.kind
    return [g.id for g in s.games]


def test_scores_screen_is_not_in_the_default_rotation(fake_backend):
    app, clock, _client = league_night(fake_backend)
    for _ in range(6):
        assert app.select_scene().kind != "scores"
        tick(app, clock, seconds=8)


def test_scores_screen_pages_across_its_dwell(fake_backend):
    """One rotation slot shares its seconds between grid pages, four games per page at 128px."""
    app, clock, _client = league_night(fake_backend)
    app.settings.rotation = [RotationEntry("scores_grid", 8)]
    clock.mono = 8000.0  # slot boundary
    app.refresh()

    assert grid_ids(app) == [100, 101, 102, 103]
    tick(app, clock, seconds=4)
    assert grid_ids(app) == [104, 105]
    tick(app, clock, seconds=4)
    assert grid_ids(app) == [100, 101, 102, 103]


def test_scores_screen_skipped_with_no_games_today(fake_backend):
    app, _clock, client = league_night(fake_backend)
    client.today = []
    app.refresh()
    app.settings.rotation = [RotationEntry("scores_grid", 8), RotationEntry("clock", 8)]
    for offset in range(0, 16, 2):
        assert app._rotate_idle_scenes(None, None).kind == "clock", offset


def test_scores_grid_fallback_is_off_by_default(fake_backend):
    app, _clock, _client = league_night(fake_backend, favourite_team="")
    assert app.select_scene().kind == "game"


def test_scores_grid_fallback_pages_through_todays_games(fake_backend):
    app, _clock, _client = league_night(fake_backend, favourite_team="", scores_grid=True)
    assert grid_ids(app) == [100, 101, 102, 103]
    app.advance()
    assert grid_ids(app) == [104, 105]
    app.advance()
    assert grid_ids(app) == [100, 101, 102, 103]


def test_scores_grid_fallback_keeps_the_full_scene_for_a_single_game(fake_backend):
    app, _clock, _client = league_night(fake_backend, games=1, favourite_team="", scores_grid=True)
    assert scene(app) == ("game", 100)


def test_scores_grid_fallback_never_widens_situation_polling(fake_backend):
    """The grid draws no PP indicator, so no on-screen game is polled for one."""
    app, _clock, _client = league_night(fake_backend, favourite_team="", scores_grid=True)
    assert app.situation_targets() == []
    assert app.shootout_targets() == []


def test_draw_dispatches_scores_scene(fake_backend):
    app, _clock, _client = league_night(fake_backend, favourite_team="", scores_grid=True)
    app.draw()
    assert app.matrix.swaps == 1
    assert app.status_snapshot()["current game"].startswith("SEA @ CGY, ")


def test_scores_grid_fallback_keeps_followed_teams_polling(fake_backend):
    """The grid drops only the index-based "on-screen" game; followed teams keep theirs (#260)."""
    app, _clock, _client = league_night(fake_backend, favourite_team="", scores_grid=True)
    set_follow(app.settings, ["TOR"])
    assert [g.id for g in app.situation_targets()] == [101]


def test_a_live_followed_game_takes_the_screen_over_the_grid(fake_backend):
    """Which games preempt is #260's call; the grid only covers what's left (#269)."""
    app, _clock, _client = league_night(fake_backend, scores_grid=True)
    set_follow(app.settings, ["TOR"])
    assert scene(app) == ("game", 101)


def test_division_screen_shows_only_the_favourites_division(day):
    from scoreboard.config import RotationEntry

    app, _clock, client = day
    app.settings.rotation = [RotationEntry("division", 8)]
    rows = [
        dataclasses.replace(r, division="C", division_sequence=i)
        for i, r in enumerate(west_standings(), 1)
    ]
    rows.append(dataclasses.replace(standings_row("VAN", 1), division="P", division_sequence=1))
    client.standings_rows = rows
    app.refresh()
    app.monotonic = lambda: 0.0
    shown = app.select_scene()
    assert shown.kind == "division"
    assert [r.abbrev for r in shown.standings] == [r.abbrev for r in rows[:-1]]


def test_division_screen_waits_until_the_favourite_has_played(day):
    from scoreboard.config import RotationEntry

    app, _clock, client = day
    app.settings.rotation = [RotationEntry("division", 8)]
    client.standings_rows = [
        dataclasses.replace(r, division="C", games_played=0) for r in west_standings()
    ]
    app.refresh()
    assert app.select_scene().kind != "division"


def wildcard_rows():
    """Three Central leaders, then a wild-card race of three: VGK and DAL in, COL out."""
    leaders = [
        dataclasses.replace(standings_row(a, i, 60 - i), division_sequence=i)
        for i, a in enumerate(["WPG", "STL", "MIN"], 1)
    ]
    race = [
        dataclasses.replace(
            standings_row(a, i + 3, 50 - i), division_sequence=4, wildcard_sequence=i
        )
        for i, a in enumerate(["VGK", FAV, "COL"], 1)
    ]
    return leaders + race


def late_season(rows, games=PLAYOFF_LINE_MIN_GAMES):
    return [dataclasses.replace(r, games_played=games) for r in rows]


@pytest.mark.parametrize("screen", ["standings", "top_west", "division", "wildcard"])
def test_playoff_line_waits_until_enough_games_are_played(day, screen):
    """Too early in the season the order is noise, so no screen draws a line (#298)."""
    from scoreboard.config import RotationEntry

    app, _clock, client = day
    app.settings.rotation = [RotationEntry(screen, 8)]
    rows = [dataclasses.replace(r, division="C") for r in wildcard_rows()]
    for games, expect_line in ((PLAYOFF_LINE_MIN_GAMES - 1, False), (PLAYOFF_LINE_MIN_GAMES, True)):
        client.standings_rows = late_season(rows, games)
        app._standings = None  # skip the hourly cache so the new table is read
        app.refresh()
        app.monotonic = lambda: 0.0
        shown = app.select_scene()
        assert shown.standings, screen
        assert (shown.playoff_cut is not None) is expect_line, (screen, games)


def test_wildcard_screen_lists_the_race_with_the_line_after_second(day):
    from scoreboard.config import RotationEntry

    app, _clock, client = day
    app.settings.rotation = [RotationEntry("wildcard", 8)]
    client.standings_rows = late_season(wildcard_rows())
    app.refresh()
    app.monotonic = lambda: 0.0
    shown = app.select_scene()
    assert shown.kind == "wildcard"
    assert [r.abbrev for r in shown.standings] == ["VGK", FAV, "COL"]
    assert shown.playoff_cut == 2


def test_wildcard_screen_waits_until_the_favourite_has_played(day):
    from scoreboard.config import RotationEntry

    app, _clock, client = day
    app.settings.rotation = [RotationEntry("wildcard", 8)]
    client.standings_rows = [dataclasses.replace(r, games_played=0) for r in wildcard_rows()]
    app.refresh()
    assert app.select_scene().kind != "wildcard"


def test_standings_screens_carry_the_real_playoff_cut(day):
    from scoreboard.config import RotationEntry

    app, _clock, client = day
    app.settings.rotation = [RotationEntry("top_west", 8)]
    client.standings_rows = late_season(wildcard_rows())
    app.refresh()
    app.monotonic = lambda: 0.0
    shown = app.select_scene()
    assert shown.kind == "conference_leaders"
    # WPG, STL, MIN by division, then the two wild cards: 5 in, COL first out.
    assert shown.playoff_cut == 5


def test_top_west_scrolls_the_whole_conference_over_its_dwell(day):
    """top_west/top_east (#200) list every team and scroll them down the slot."""
    from scoreboard.config import RotationEntry

    app, _clock, client = day
    app.settings.rotation = [RotationEntry("top_west", 20)]
    client.standings_rows = west_standings()
    app.refresh()
    seconds = 20

    def at(offset):
        app.monotonic = lambda: float(offset)
        return app.select_scene()

    first = at(0)
    assert first.kind == "conference_leaders"
    assert len(first.standings) == 7, "every team, not just the top five"
    assert (first.scroll_px, first.scrolling) == (0, False)
    middle = at(seconds / 2)
    assert 0 < middle.scroll_px < app.renderer.standings_scroll_range(7)
    assert middle.scrolling
    last = at(seconds - 1)
    assert last.scroll_px == app.renderer.standings_scroll_range(7)
    assert not last.scrolling


# --------------------------------------------------------------------------
# Admin page address (#293)
# --------------------------------------------------------------------------


def test_address_shows_for_a_minute_once_online(day):
    app, clock, _ = day
    app._ip_lookup = lambda: "192.168.1.42"
    app._track_address()
    s = app.select_scene()
    assert (s.kind, s.address_ip, s.address_port) == ("address", "192.168.1.42", 80)
    assert s.address_qr
    clock.mono += 61
    app._track_address()
    assert app.select_scene().kind != "address"


def test_address_shown_when_the_route_appears_later(day):
    app, clock, _ = day
    ips = ["10.0.0.7"]
    app._ip_lookup = lambda: ips[0] if ips else None
    ips.clear()
    app._track_address()
    assert app.select_scene().kind != "address"
    clock.mono += 30
    ips.append("10.0.0.7")
    app._track_address()
    assert app.select_scene().kind == "address"


def test_address_rotation_screen_is_opt_in_and_skipped_offline(day):
    app, clock, _ = day
    ips = ["10.0.0.7"]
    app._ip_lookup = lambda: ips[0] if ips else None
    assert app.select_scene().kind != "address"  # not listed, no boot minute yet
    assert app._rotation_screen_scene("address", None, None).kind == "address"
    ips.clear()
    clock.mono += 10
    assert app._rotation_screen_scene("address", None, None) is None


def test_address_skipped_when_admin_page_is_off(day):
    app, _, _ = day
    app._ip_lookup = lambda: "10.0.0.7"
    app.settings.status.enabled = False
    assert app._rotation_screen_scene("address", None, None) is None


def test_address_scene_carries_the_board_name(day):
    app, _, _ = day
    app._ip_lookup = lambda: "10.0.0.7"
    app._hostname_lookup = lambda: "Kitchen-Scoreboard"
    assert app._rotation_screen_scene("address", None, None).address_name == (
        "kitchen-scoreboard.local"
    )
    app._hostname_lookup = lambda: "not a valid name"
    assert app._rotation_screen_scene("address", None, None).address_name is None


def test_status_snapshot_names_the_address(day):
    app, _, _ = day
    app._hostname_lookup = lambda: "scoreboard-a1b2"
    assert app.status_snapshot()["address"] == "scoreboard-a1b2.local"


class FakePublisher:
    def __init__(self):
        self.calls = []

    def sync(self, wanted, ip):
        self.calls.append((wanted, ip))

    def stop(self):
        pass


def test_local_alias_is_wanted_unless_this_board_already_is_scoreboard(day):
    app, _, _ = day
    app.alias_publisher = FakePublisher()
    app._ip_lookup = lambda: "10.0.0.7"
    app._hostname_lookup = lambda: "scoreboard-a1b2"
    app._sync_alias()
    app._hostname_lookup = lambda: "scoreboard"
    app._sync_alias()
    app.settings.status.local_alias = False
    app._hostname_lookup = lambda: "scoreboard-a1b2"
    app._sync_alias()
    assert app.alias_publisher.calls == [
        (True, "10.0.0.7"),
        (False, "10.0.0.7"),
        (False, "10.0.0.7"),
    ]


# --------------------------------------------------------------------------
# the followed-team ding (#311)
# --------------------------------------------------------------------------


def test_a_followed_teams_goal_dings_while_the_favourite_is_live(followed):
    app, clock, client = followed
    client.today[1] = _live(client.today[1])
    tick(app, clock, hours=6)
    assert app.horn.ding_calls == 0

    client.today[0] = _live(client.today[0], away=1)  # SEA scores at CGY
    tick(app, clock, seconds=1)
    assert app.horn.ding_calls == 1
    assert app.horn.calls == []
    tick(app, clock, seconds=1)
    assert app.horn.ding_calls == 1, "fires once per goal"


def test_a_followed_teams_goal_dings_while_the_favourite_is_not_playing(followed):
    app, clock, client = followed
    client.today[0] = _live(client.today[0])
    tick(app, clock, seconds=1)
    client.today[0] = _live(client.today[0], away=1)
    tick(app, clock, seconds=1)
    assert scene(app) == ("goal", 9)
    assert app.horn.ding_calls == 1


def test_the_ding_is_silenced_by_the_button_mute(followed):
    app, clock, client = followed
    app._horn_muted_until = app.monotonic() + 3600
    client.today[0] = _live(client.today[0], away=1)
    tick(app, clock, seconds=1)
    assert app.horn.ding_calls == 0


def test_a_followed_opponent_plays_the_wah_wah_once(day):
    app, clock, client = day
    set_follow(app.settings, ["TBL"])
    client.today[1] = _live(client.today[1])
    tick(app, clock, hours=6)
    client.today[1] = _live(client.today[1], away=1)  # TBL scores on NSH
    tick(app, clock, seconds=1)
    assert (app.horn.wah_calls, app.horn.ding_calls) == (1, 0)


def test_the_favourites_goal_plays_the_horn_not_the_ding(followed):
    app, clock, client = followed
    client.today[1] = _live(client.today[1])
    tick(app, clock, hours=6)
    client.today[1] = _live(client.today[1], home=1)
    tick(app, clock, seconds=1)
    assert app.horn.calls == ["horn"]
    assert app.horn.ding_calls == 0


def test_a_followed_game_first_seen_mid_score_stays_quiet(fake_backend):
    client = FlowClient()
    client.today = [game(9, "SEA", "CGY", PUCK_DROP, "LIVE", period=2, home_score=0, away_score=2)]
    app = make_app(fake_backend, Clock(PUCK_DROP + timedelta(hours=1)), client)
    set_follow(app.settings, ["SEA"])
    app.refresh()
    assert app.horn.ding_calls == 0


def test_startup_horn_carries_the_ding_setting(fake_backend):
    """The horn built at startup, not just after a config reload, honours it (#311).

    Every other test injects a RecordingHorn, which hid that ScoreboardApp built its
    own GoalHornPlayer without the flag: a board stayed silent until someone saved the
    Audio settings.
    """
    on = Settings.from_dict({"audio": {"ding": True}})
    app = ScoreboardApp(on, client=FlowClient(), backend=fake_backend)
    assert app.horn.ding is True
    off = Settings.from_dict({"audio": {"ding": False}})
    app = ScoreboardApp(off, client=FlowClient(), backend=fake_backend)
    assert app.horn.ding is False
    app = ScoreboardApp(
        Settings.from_dict({"audio": {"wah_wah": False}}), client=FlowClient(), backend=fake_backend
    )
    assert app.horn.wah_wah is False


# --------------------------------------------------------------------------
# the blowout Easter egg -- #326, see blowout.py (kept out of the guide on purpose)
# --------------------------------------------------------------------------


def _watch_the_favourite_lose(app, clock, client, *, home: int, away: int) -> None:
    live = dataclasses.replace(client.today[1], state="LIVE", period=2)
    client.today[1] = score(live, home=home, away=away)  # the goals went in earlier
    tick(app, clock, hours=7)
    client.today[1] = dataclasses.replace(client.today[1], state="FINAL", period=3)
    tick(app, clock, hours=1, minutes=40)


def test_a_watched_blowout_loss_flashes_then_reverts_to_the_held_final(day):
    app, clock, client = day
    _watch_the_favourite_lose(app, clock, client, home=1, away=6)
    assert scene(app) == ("blowout", 1)
    app.draw()  # the real dispatch must draw it without raising
    clock.advance(seconds=5)
    assert scene(app) == ("blowout", 1)
    clock.advance(seconds=2)
    assert scene(app) == ("game", 1)


def test_the_three_stars_wait_out_the_flash_instead_of_losing_their_window(day):
    app, clock, client = day
    app.settings.scoreboard.three_stars_seconds = 8
    client.stars[1] = STARS
    _watch_the_favourite_lose(app, clock, client, home=1, away=6)
    app.refresh_three_stars()
    assert scene(app) == ("blowout", 1)
    clock.advance(seconds=7)
    assert scene(app) == ("three_stars", 1)
    clock.advance(seconds=5)  # 12s in: past 8s from the first fetch, inside 8s from the flash's end
    assert scene(app) == ("three_stars", 1), "their full window starts after the flash"
    clock.advance(seconds=3)
    assert scene(app) == ("game", 1)


@pytest.mark.parametrize(("home", "away"), [(2, 6), (6, 1), (3, 2)])
def test_a_smaller_loss_or_a_win_gets_no_flash(day, home, away):
    app, clock, client = day
    _watch_the_favourite_lose(app, clock, client, home=home, away=away)
    assert scene(app) == ("game", 1)


def test_a_blowout_already_final_at_startup_is_not_replayed(day):
    app, clock, client = day
    final = dataclasses.replace(client.today[1], state="FINAL", period=3)
    client.today[1] = score(final, home=0, away=7)
    tick(app, clock, hours=9)
    assert app._blowout is None and not app._blowout_shown
    assert scene(app)[0] != "blowout"


def test_a_blowout_flashes_once_per_game(day):
    app, clock, client = day
    _watch_the_favourite_lose(app, clock, client, home=1, away=6)
    clock.advance(seconds=10)
    app.refresh()
    assert scene(app) == ("game", 1)


# -- live sport switch (#346) -------------------------------------------------


def switch_sport(app: ScoreboardApp, sport: str) -> None:
    """What an admin edit of the ranked list does: a football team on top, or the hockey one."""
    from scoreboard.config import TeamEntry

    team = {"football": "NYG", "hockey": FAV}[sport]
    app._apply_reloaded_settings(dataclasses.replace(app.settings, teams=[TeamEntry(sport, team)]))


def test_sport_defaults_to_hockey_mode(day):
    app, _, _ = day
    assert app.current_mode() == "hockey"
    assert not scene(app)[0].startswith("fb_")


def test_switching_to_football_shows_connecting_then_no_games_and_back(day):
    app, clock, _ = day
    switch_sport(app, "football")
    assert app.current_mode() == "football"
    assert app.select_scene().kind == "fb_connecting"
    # The feed lands on the worker's own thread in real life; here one fetch is run by hand.
    app._football.worker.poll_once()
    # the fake feed answers with an empty slate: the default idle rotation's clock (#422)
    assert app.select_scene().kind == "clock"
    app.draw()  # draws through the real renderer without error

    switch_sport(app, "hockey")
    assert app.current_mode() == "hockey"
    assert app.select_scene().kind == "connecting"
    tick(app, clock, minutes=1)
    assert app.select_scene().kind not in ("connecting", "fb_no_games")


def test_switching_sport_re_baselines_goals_and_stays_silent(day):
    app, clock, client = day
    clock.advance(hours=6)
    tonight = client.today[1]
    client.today[1] = score(dataclasses.replace(tonight, state="LIVE"), home=2)
    app.refresh()
    assert app.horn.calls == ["horn"]  # 0-0 -> 2-0 is a real goal
    app.horn.calls.clear()

    switch_sport(app, "football")
    assert app._known_scores == {} and app.games == []
    switch_sport(app, "hockey")
    assert app._known_scores == {}

    # The favourite is already up 2-0: the first sight after a switch is a
    # baseline, not a goal.
    app.refresh()
    assert app.horn.calls == []
    assert app.last_goal is None
    # A real increase afterwards still fires.
    client.today[1] = score(client.today[1], home=3)
    app.refresh()
    assert app.horn.calls == ["horn"]


def test_rapid_sport_switching_leaks_nothing(day):
    import threading

    app, clock, _ = day
    threads = threading.active_count()
    for i in range(200):
        switch_sport(app, "football" if i % 2 == 0 else "hockey")
        clock.advance(seconds=1)
        app.refresh()
    assert threading.active_count() == threads
    assert app.current_mode() == "hockey"
    assert app._football is None
    assert len(app._known_scores) <= 2


# -- the intermission stats screen ----------------------------------------------------------------


def _int_stats():
    from scoreboard.hockey.models import game_stats_from_right_rail

    return game_stats_from_right_rail(
        {
            "teamGameStats": [
                {"category": "sog", "awayValue": 14, "homeValue": 19},
                {"category": "hits", "awayValue": 17, "homeValue": 12},
            ],
            "shotsByPeriod": [{"periodDescriptor": {"number": 1}, "away": 8, "home": 9}],
        }
    )


def _in_intermission(client, **fields):
    client.today[0] = dataclasses.replace(client.today[0], state="OFF")
    client.today[1] = dataclasses.replace(_live(client.today[1]), in_intermission=True, **fields)
    client.game_stats_by_game[client.today[1].id] = _int_stats()


def test_the_favourites_intermission_shows_its_stats_once_they_arrive(day):
    app, clock, client = day
    set_follow(app.settings, ["SEA"])
    _in_intermission(client)
    tick(app, clock, hours=6)
    app.refresh_intermission_stats()
    scene = app.select_scene()
    assert scene.kind == "intermission" and scene.game.id == 1 and scene.stats == _int_stats()
    assert client.game_stats_calls == [1]


def test_until_the_stats_arrive_the_game_scene_stays_up(day):
    app, clock, client = day
    set_follow(app.settings, ["SEA"])
    _in_intermission(client)
    client.game_stats_by_game.clear()  # the feed has none yet
    tick(app, clock, hours=6)
    app.refresh_intermission_stats()
    assert app.select_scene().kind == "game"


def test_the_stats_are_fetched_at_the_start_then_once_a_minute_and_a_failure_is_retried(day):
    app, clock, client = day
    set_follow(app.settings, ["SEA"])
    _in_intermission(client)
    tick(app, clock, hours=6)
    app.refresh_intermission_stats()
    app.refresh_intermission_stats()
    assert client.game_stats_calls == [1], "once, however often the loop asks"
    clock.advance(seconds=59)
    app.refresh_intermission_stats()
    assert client.game_stats_calls == [1]
    clock.advance(seconds=2)
    app.refresh_intermission_stats()
    assert client.game_stats_calls == [1, 1], "and again after a minute"

    client.game_stats_by_game.clear()
    clock.advance(seconds=61)
    app.refresh_intermission_stats()  # empty answer: kept, retried soon
    assert len(client.game_stats_calls) == 3
    clock.advance(seconds=10)
    app.refresh_intermission_stats()
    assert len(client.game_stats_calls) == 3, "not before the retry delay"
    clock.advance(seconds=6)
    app.refresh_intermission_stats()
    assert len(client.game_stats_calls) == 4


def test_nothing_is_fetched_outside_the_favourites_intermission(day):
    app, clock, client = day
    set_follow(app.settings, ["SEA"])
    client.today[1] = _live(client.today[1])  # in play, not in an intermission
    tick(app, clock, hours=6)
    app.refresh_intermission_stats()
    assert client.game_stats_calls == []
    # another team's intermission is not the favourite's
    client.today[0] = dataclasses.replace(_live(client.today[0]), in_intermission=True)
    app.refresh_intermission_stats()
    assert client.game_stats_calls == []


def test_the_stats_screen_ends_with_the_intermission_and_the_cache_is_dropped(day):
    app, clock, client = day
    set_follow(app.settings, ["SEA"])
    _in_intermission(client)
    tick(app, clock, hours=6)
    app.refresh_intermission_stats()
    assert app.select_scene().kind == "intermission"
    client.today[1] = dataclasses.replace(client.today[1], in_intermission=False)
    tick(app, clock, seconds=20)
    app.refresh_intermission_stats()
    assert app.select_scene().kind == "game" and app._int_stats == {}


def test_the_stats_page_follows_the_clock(day):
    from scoreboard.app import INTERMISSION_PAGE_SECONDS

    app, clock, client = day
    set_follow(app.settings, ["SEA"])
    _in_intermission(client)
    client.shot_maps[1] = _shots()  # a second page, or there is nothing to turn
    tick(app, clock, hours=6)
    app.refresh_intermission_stats()
    first = app.select_scene()
    clock.advance(seconds=INTERMISSION_PAGE_SECONDS)
    second = app.select_scene()
    assert second.stats_page == first.stats_page + 1, "one page per page-length, the same clock"
    assert first != second, "so the live view takes a new snapshot"


def _intermission_with_a_followed_game_live(followed, rotate=10):
    """The favourite (game 1) in an intermission, stats in; SEA (game 9) live and followed."""
    app, clock, client = followed
    app.settings.scoreboard.rotate_seconds = rotate
    client.today[1] = dataclasses.replace(_live(client.today[1]), in_intermission=True)
    client.game_stats_by_game[1] = _int_stats()
    client.shot_maps[1] = _shots()  # the second page: the stats alone fit on one
    tick(app, clock, hours=6)
    app.refresh_intermission_stats()
    return app, clock, client


def _runs(app, clock, seconds):
    """Sample once a second: [(game id, kind, first page index, seconds)] for each unbroken run."""
    runs: list[list] = []
    for _ in range(seconds):
        s = app.select_scene()
        key = (s.game.id, s.kind)
        if runs and runs[-1][0] == key:
            runs[-1][2] += 1
        else:
            runs.append([key, s.stats_page, 1])
        clock.advance(seconds=1)
    return runs


def _page_count(app, scene):
    return app.renderer.intermission_page_count(scene.game, scene.stats, scene.shots)


def test_the_intermission_turn_lasts_every_page_and_starts_on_the_first(followed):
    """Another followed game shares the screen with the favourite's intermission. The favourite's
    turn used to be half a rotation, with the page taken from the global clock, so the pages
    appeared cut off, in any order. Now its turn is every page long and starts on page one."""
    from scoreboard.app import INTERMISSION_PAGE_SECONDS

    page_len = int(INTERMISSION_PAGE_SECONDS)
    app, clock, _client = _intermission_with_a_followed_game_live(followed)
    scene_now = app.select_scene()
    pages = _page_count(app, scene_now)
    assert pages >= 1
    runs = _runs(app, clock, int(3 * (pages * page_len + 10)))
    own = [r for r in runs if r[0] == (1, "intermission")]
    other = [r for r in runs if r[0] == (9, "game")]
    assert len(own) >= 2 and len(other) >= 2, "both take turns, repeatedly"
    for _, first_page, length in own[1:-1] or own[1:]:
        assert length == pages * page_len, "the whole intermission, page after page"
        assert first_page % pages == 0 or pages == 1, "and it always opens on the first page"
    for _, _, length in other[1:-1] or other[1:]:
        assert length == 10, "the other game keeps its usual turn"


def test_the_intermission_pages_follow_in_order_within_its_turn(followed):
    from scoreboard.app import INTERMISSION_PAGE_SECONDS

    page_len = int(INTERMISSION_PAGE_SECONDS)
    app, clock, _client = _intermission_with_a_followed_game_live(followed)
    first = app.select_scene()
    pages = _page_count(app, first)
    # Walk to the start of the favourite's next turn, then read its pages second by second.
    for _ in range(400):
        s = app.select_scene()
        if s.kind == "intermission" and app._intermission_turn_start == app.monotonic():
            break
        clock.advance(seconds=1)
    seen = []
    for _ in range(pages * page_len):
        s = app.select_scene()
        assert s.kind == "intermission"
        seen.append(s.stats_page % pages)
        clock.advance(seconds=1)
    assert [seen[i * page_len] for i in range(pages)] == list(range(pages))


def test_a_shootout_never_gets_the_stats_screen(day):
    app, clock, client = day
    set_follow(app.settings, ["SEA"])
    _in_intermission(client, period_type="SO")
    tick(app, clock, hours=6)
    app.refresh_intermission_stats()
    assert client.game_stats_calls == [] and app.select_scene().kind != "intermission"


def test_a_football_touchdown_and_field_goal_play_their_own_sounds_unless_muted(day):
    """#517: the director's sound hook reaches the horn player, through the button mute."""
    from scoreboard.football.events import FieldGoal, Scope, Touchdown
    from test_football_events import make_play

    app, _clock, _client = day
    play = make_play(2, "rush_td_pat", score=(0, 7), off="NYG")
    common = {"play": play, "game_id": 1, "team": "NYG", "scope": Scope.FULL, "sound": True}
    app._on_football_sound(Touchdown(**common))
    app._on_football_sound(FieldGoal(**common, made=True))
    assert app.horn.football_calls == ["td", "fg"]
    app._horn_muted_until = app.monotonic() + 3600
    app._on_football_sound(Touchdown(**common))
    assert len(app.horn.football_calls) == 2


def test_only_the_college_mode_asks_for_the_college_slot(day):
    """#612: both football modes share the horn hook; the college one says so."""
    from scoreboard.football.events import Scope, Touchdown
    from test_football_events import make_play

    app, _clock, _client = day
    play = make_play(2, "rush_td_pat", score=(0, 7), off="NYG")
    event = Touchdown(play=play, game_id=1, team="NYG", scope=Scope.FULL, sound=True)
    app._new_football("football")._on_sound(event)
    app._new_football("college")._on_sound(event)
    assert app.horn.football_college == [False, True]


def _shots():
    from scoreboard.hockey.models import ShotMap, ShotPoint

    return ShotMap((ShotPoint("home", 75, 3, True), ShotPoint("away", -66, -8)))


def test_the_shot_map_is_fetched_with_the_stats_and_rides_in_the_same_scene(day):
    app, clock, client = day
    set_follow(app.settings, ["SEA"])
    _in_intermission(client)
    client.shot_maps[1] = _shots()
    tick(app, clock, hours=6)
    app.refresh_intermission_stats()
    scene = app.select_scene()
    assert scene.kind == "intermission" and scene.shots == _shots() and scene.stats == _int_stats()
    assert client.shot_map_calls == [1] and client.game_stats_calls == [1]


def test_the_shot_map_alone_is_enough_for_the_screen_and_a_missing_one_is_not_needed(day):
    app, clock, client = day
    set_follow(app.settings, ["SEA"])
    _in_intermission(client)
    client.game_stats_by_game.clear()
    client.shot_maps[1] = _shots()
    tick(app, clock, hours=6)
    app.refresh_intermission_stats()
    scene = app.select_scene()
    assert scene.kind == "intermission" and scene.stats is None and scene.shots == _shots()

    client.shot_maps.clear()
    client.game_stats_by_game[1] = _int_stats()
    clock.advance(seconds=61)
    app.refresh_intermission_stats()
    assert app.select_scene().stats == _int_stats(), "the stats arrive and the screen carries on"


def test_the_shot_map_has_its_own_minute_and_retry_clock(day):
    app, clock, client = day
    set_follow(app.settings, ["SEA"])
    _in_intermission(client)
    tick(app, clock, hours=6)  # no shot map from the feed yet
    app.refresh_intermission_stats()
    assert client.shot_map_calls == [1]
    clock.advance(seconds=10)
    app.refresh_intermission_stats()
    assert client.shot_map_calls == [1], "not before the retry delay"
    clock.advance(seconds=6)
    client.shot_maps[1] = _shots()
    app.refresh_intermission_stats()
    assert client.shot_map_calls == [1, 1] and app._int_shots[1][1] == _shots()
    clock.advance(seconds=30)
    app.refresh_intermission_stats()
    assert client.shot_map_calls == [1, 1], "held for a minute once it has arrived"
    assert client.game_stats_calls == [1, 1] or client.game_stats_calls == [1], (
        "stats keep their own clock"
    )


def test_the_shot_map_is_forgotten_when_the_intermission_ends(day):
    app, clock, client = day
    set_follow(app.settings, ["SEA"])
    _in_intermission(client)
    client.shot_maps[1] = _shots()
    tick(app, clock, hours=6)
    app.refresh_intermission_stats()
    assert app._int_shots
    client.today[1] = dataclasses.replace(client.today[1], in_intermission=False)
    tick(app, clock, seconds=20)
    app.refresh_intermission_stats()
    assert app._int_shots == {} and app._int_shots_tried == {}
    assert app.select_scene().kind == "game"


# --------------------------------------------------------------------------
# Important dates (#524)
# --------------------------------------------------------------------------


def _in_days(app, n: int, text: str, **kwargs):
    """A one-off date ``n`` days from the board's today, so the test never depends on the date."""
    from scoreboard.important_dates import ImportantDate

    today = app.clock().astimezone(app.tz).date()
    return ImportantDate(today + timedelta(days=n), text, repeat=False, **kwargs)


def test_the_dates_screen_is_skipped_with_no_dates_or_none_near(day):
    app, _, _ = day
    assert app._rotation_screen_scene("dates", None, None) is None
    app.settings.dates = [_in_days(app, 40, "FAR", days_before=30)]
    assert app._rotation_screen_scene("dates", None, None) is None


def test_the_dates_screen_carries_the_dates_inside_their_window_nearest_first(day):
    app, _, _ = day
    app.settings.dates = [
        _in_days(app, 9, "LATER", icon="gift"),
        _in_days(app, 40, "FAR"),
        _in_days(app, 2, "SOON", icon="cake", days_before=5),
    ]
    scene = app._rotation_screen_scene("dates", None, None)
    assert scene.kind == "dates"
    assert [(v.text, v.icon, v.days) for v in scene.date_views] == [
        ("SOON", "cake", 2),
        ("LATER", "gift", 9),
    ]


def test_the_dates_slot_shares_its_seconds_between_dates(day):
    app, _, _ = day
    app.settings.dates = [_in_days(app, 1, "ONE"), _in_days(app, 3, "THREE")]
    scene = app._rotation_screen_scene("dates", None, None)
    assert [v.text for v in app._split_slot(scene, 0.0, 10.0).date_views] == ["ONE"]
    assert [v.text for v in app._split_slot(scene, 4.9, 10.0).date_views] == ["ONE"]
    assert [v.text for v in app._split_slot(scene, 5.0, 10.0).date_views] == ["THREE"]


def test_a_dates_row_in_the_idle_rotation_shows_the_screen_and_skips_it_when_nothing_is_near(day):
    app, _, _ = day
    app.settings.rotation = [RotationEntry("dates", 10.0)]
    assert app._rotate_idle_scenes(None, None) is None  # nothing entered: skipped, never blank
    app.settings.dates = [_in_days(app, 4, "TRIP", icon="star")]
    shown = app._rotate_idle_scenes(None, None)
    assert shown.kind == "dates" and [v.text for v in shown.date_views] == ["TRIP"]


def test_the_dates_screen_draws_through_the_renderer_for_a_date_and_for_the_day(day):
    app, _, _ = day
    drawn = []
    app.renderer.draw_date = lambda canvas, view, now: drawn.append((view.text, view.days))
    for days in (6, 0):
        app.settings.dates = [_in_days(app, days, "MOM")]
        app.draw_scene(app._rotation_screen_scene("dates", None, None))
    assert drawn == [("MOM", 6), ("MOM", 0)]


def test_the_dates_scene_is_stable_so_the_live_view_does_not_resnapshot_it(day):
    """The scene key is its data, not the clock: the day-of sparkle moves every half second, and
    a scene that changed with it would snapshot every frame."""
    app, clock, _ = day
    app.settings.dates = [_in_days(app, 0, "MOM")]
    first = app._rotation_screen_scene("dates", None, None)
    clock.advance(seconds=1)
    assert app._rotation_screen_scene("dates", None, None) == first


# --------------------------------------------------------------------------
# The stock ticker
# --------------------------------------------------------------------------


class _Quotes:
    def __init__(self, **prices):
        self.prices = prices

    def quote(self, symbol):
        from scoreboard.stocks import Quote

        price = self.prices.get(symbol)
        return None if price is None else Quote(symbol, price, price * 0.01, 1.0)


def _quotes_arrive(app, **prices):
    app._stocks_feed.poll_once(_Quotes(**prices), list(app.settings.stocks.symbols))


def test_the_stocks_screen_is_skipped_until_there_are_symbols_and_quotes(day):
    app, _, _ = day
    assert app._rotation_screen_scene("stocks", None, None) is None  # nothing configured
    app.settings.stocks.symbols = ["AAPL"]
    assert app._rotation_screen_scene("stocks", None, None) is None  # no quotes yet
    _quotes_arrive(app, AAPL=354.07)
    scene = app._rotation_screen_scene("stocks", None, None)
    assert scene.kind == "stocks"
    assert [(v.symbol, v.price, v.change, v.up) for v in scene.stock_views] == [
        ("AAPL", "354.07", "+1.00%", True)
    ]


def test_a_symbol_the_feed_does_not_know_shows_no_data_in_its_place(day):
    app, _, _ = day
    app.settings.stocks.symbols = ["AAPL", "NOPE"]
    _quotes_arrive(app, AAPL=10.0)
    scene = app._rotation_screen_scene("stocks", None, None)
    assert [(v.symbol, v.price) for v in scene.stock_views] == [
        ("AAPL", "10.00"),
        ("NOPE", "NO DATA"),
    ]


def test_the_stocks_slot_starts_painted_rests_then_scrolls_left_without_stopping(day):
    from scoreboard.stocks import HOLD_SECONDS, strip_width

    app, _, _ = day
    app.settings.stocks.symbols = ["AAPL", "TSLA", "MSFT", "GOOG", "AMZN"]
    app.settings.stocks.speed = 20.0
    _quotes_arrive(app, AAPL=354.07, TSLA=384.68, MSFT=412.5, GOOG=171.2, AMZN=188.9)
    scene = app._rotation_screen_scene("stocks", None, None)
    assert app._slot_seconds(scene, 30.0) == 30.0  # it loops for as long as the row says
    loop = strip_width(scene.stock_views)

    def at(offset):
        return app._split_slot(scene, offset, 30.0)

    assert at(0.0).scroll_px == 0 and not at(0.0).scrolling  # painted in full, resting
    assert at(HOLD_SECONDS + 1).scroll_px == 20 and at(HOLD_SECONDS + 1).scrolling
    last = at(29.9)
    assert last.scrolling and 0 <= last.scroll_px < loop  # still moving at the very end


def test_a_stocks_row_in_the_idle_rotation_shows_the_ticker(day):
    app, _, _ = day
    app.settings.rotation = [RotationEntry("stocks", 10.0)]
    assert app._rotate_idle_scenes(None, None) is None
    app.settings.stocks.symbols = ["AAPL"]
    _quotes_arrive(app, AAPL=354.07)
    shown = app._rotate_idle_scenes(None, None)
    assert shown.kind == "stocks" and shown.scroll_px == 0  # one stock fits: painted, not moving


def test_the_stocks_screen_draws_through_the_renderer(day):
    app, _, _ = day
    app.settings.stocks.symbols = ["AAPL"]
    _quotes_arrive(app, AAPL=354.07)
    drawn = []
    app.renderer.draw_stocks = lambda canvas, views, px: drawn.append((views[0].symbol, px))
    scene = dataclasses.replace(app._rotation_screen_scene("stocks", None, None), scroll_px=40)
    app.draw_scene(scene)
    assert drawn == [("AAPL", 40)]


# --------------------------------------------------------------------------
# the favourite's streak on its countdown/preview (#333)
# --------------------------------------------------------------------------


def streak_scene(app):
    """The favourite's screen, once the standings fetch has had a chance to land.

    The standings screen is left out of the rotation, so what's asked about is the preview.
    """
    app.settings.scoreboard.show_standings = False
    app.select_scene()  # the first look starts the fetch
    app.refresh()
    return app.select_scene()


def test_preview_carries_the_favourites_streak(day):
    app, _, client = day
    client.standings_rows = [standings_row(FAV, 6, streak_code="W", streak_count=4)]
    s = streak_scene(app)
    assert s.kind == "preview"
    assert s.streak is not None and s.streak.label == "W4"


def test_countdown_carries_a_losing_streak(day):
    app, clock, client = day
    client.standings_rows = [standings_row(FAV, 6, streak_code="L", streak_count=3)]
    tick(app, clock, hours=4, minutes=30)
    s = streak_scene(app)
    assert s.kind == "countdown"
    assert s.streak.label == "L3"


@pytest.mark.parametrize(("code", "count"), [("W", 2), ("OT", 4), ("", 0)])
def test_no_streak_tag_below_the_threshold_or_for_an_ot_run(day, code, count):
    app, _, client = day
    client.standings_rows = [standings_row(FAV, 6, streak_code=code, streak_count=count)]
    assert streak_scene(app).streak is None


def test_no_streak_tag_without_standings(day):
    """A failed or empty standings fetch leaves the screen as it always was."""
    app, _, client = day
    client.fail_standings = True
    assert streak_scene(app).streak is None
    assert streak_scene(app).kind == "preview"


def test_streak_is_the_favourites_alone(day):
    """A followed team's streak, or the opponent's, never appears on the favourite's screen."""
    app, _, client = day
    client.standings_rows = [
        standings_row(FAV, 6),
        standings_row("TBL", 4, streak_code="W", streak_count=7),
    ]
    assert streak_scene(app).streak is None


def test_streak_is_not_added_to_a_followed_teams_own_turn(day):
    app, _, client = day
    client.standings_rows = [standings_row("SEA", 3, streak_code="W", streak_count=6)]
    other = game(11, "SEA", "CGY", PUCK_DROP)
    app.client.standings_rows = client.standings_rows
    app.select_scene()
    app.refresh()
    assert app._turn_scene(other).streak is None


def test_streak_screen_draws(day):
    app, _, client = day
    client.standings_rows = [standings_row(FAV, 6, streak_code="W", streak_count=5)]
    streak_scene(app)
    app.draw()  # the real dispatch, through Renderer._rule_with_streak
    assert app.matrix.swaps >= 1


# --------------------------------------------------------------------------
# the streaker's victory lap (#333)
# --------------------------------------------------------------------------


def _streaker_day(day, code, count, *, game_type=2):
    """The favourite's game tonight, standings loaded with its streak going in."""
    app, clock, client = day
    client.standings_rows = [standings_row(FAV, 6, streak_code=code, streak_count=count)]
    if game_type != 2:
        client.today[1] = dataclasses.replace(client.today[1], game_type=game_type)
        app.refresh()
    app.refresh_streak_baseline()
    return app, clock, client


def _finish(app, clock, client, *, favourite, opponent, period=3, period_type="REG", watched=True):
    """Play the favourite's game to a final: it hosts TBL, so home is the favourite."""
    game_ = client.today[1]
    if watched:
        client.today[1] = dataclasses.replace(game_, state="LIVE", period=2)
        tick(app, clock, hours=7)
    client.today[1] = dataclasses.replace(
        score(client.today[1], home=favourite, away=opponent),
        state="FINAL",
        period=period,
        period_type=period_type,
    )
    tick(app, clock, hours=1, minutes=40)


@pytest.mark.parametrize(
    ("code", "count", "home", "away", "period", "period_type", "kind"),
    [
        ("W", 4, 4, 2, 3, "REG", "happy"),  # the fifth win in a row
        ("W", 9, 4, 2, 3, "REG", "happy"),
        ("W", 4, 3, 2, 5, "SO", "happy"),  # a shootout win is a win
        ("W", 3, 4, 2, 3, "REG", None),  # only the fourth
        ("L", 2, 1, 3, 3, "REG", "mopey"),  # the third regulation loss in a row
        ("L", 5, 1, 3, 3, "REG", "mopey"),
        ("L", 1, 1, 3, 3, "REG", None),  # only the second
        ("L", 4, 2, 3, 4, "OT", None),  # an overtime loss ends a loss streak
        ("W", 6, 2, 3, 4, "OT", None),  # ...and a winning one earns no sad lap
        ("W", 6, 1, 3, 3, "REG", None),  # a loss ends a winning streak
        ("L", 4, 4, 2, 3, "REG", None),  # a win ends a losing one
    ],
)
def test_the_result_decides_whether_a_streaker_is_due(
    day, code, count, home, away, period, period_type, kind
):
    app, clock, client = _streaker_day(day, code, count)
    _finish(
        app, clock, client, favourite=home, opponent=away, period=period, period_type=period_type
    )
    assert (app._streaker_due[0] if app._streaker_due else None) == kind


def test_no_streaker_without_the_standings(day):
    """No baseline (the fetch failed) means no guess, not a lap."""
    app, clock, client = day
    client.fail_standings = True
    app.refresh_streak_baseline()
    _finish(app, clock, client, favourite=4, opponent=2)
    assert app._streaker_due is None


def test_no_streaker_for_a_game_found_already_final(day):
    """A restart after the final is a first sighting: baselined, never celebrated."""
    app, clock, client = _streaker_day(day, "W", 4)
    _finish(app, clock, client, favourite=4, opponent=2, watched=False)
    assert app._streaker_due is None


@pytest.mark.parametrize("game_type", [1, 3])
def test_no_streaker_outside_the_regular_season(day, game_type):
    """The table's streak is the regular season's: a preseason or playoff game doesn't extend it."""
    app, clock, client = _streaker_day(day, "W", 4, game_type=game_type)
    assert app._streak_baseline == {}
    _finish(app, clock, client, favourite=4, opponent=2)
    assert app._streaker_due is None


def test_no_streaker_for_another_teams_game(day):
    app, clock, client = _streaker_day(day, "W", 4)
    other = client.today[0]  # SEA at CGY, live
    client.today[0] = dataclasses.replace(
        score(other, home=1, away=4), state="FINAL", period=3, period_type="REG"
    )
    tick(app, clock, minutes=1)
    assert app._streaker_due is None


def test_baseline_waits_for_a_standings_table_younger_than_the_ttl(day):
    """A cache from before the previous game says nothing about this one's streak going in."""
    app, clock, client = day
    client.standings_rows = [standings_row(FAV, 6, streak_code="W", streak_count=4)]
    app.refresh_streak_baseline()
    assert app._streak_baseline == {1: ("W", 4)}
    app._streak_baseline.clear()
    client.fail_standings = True  # the refetch fails, leaving the aged cache
    clock.advance(seconds=STANDINGS_TTL_SECONDS + 1)
    app.refresh_streak_baseline()
    assert app._streak_baseline == {}


def test_the_lap_waits_for_a_screen_it_may_run_over(day):
    app, clock, client = _streaker_day(day, "W", 4)
    _finish(app, clock, client, favourite=4, opponent=2)
    game_ = client.today[1]

    # The goal light, the scorer and the three stars each hold the screen first.
    for kind in ("goal", "goal_detail", "penalty", "three_stars"):
        assert not app._streaker_frame(Scene(kind, game_), FAV)
        assert app._streaker_run is None and app._streaker_due is not None

    app.draw_scene(Scene("game", game_))
    assert app._streaker_run is not None and app._streaker_run[0] == "happy"
    assert app._streaker_due is None
    assert app._streaker_animating, "the loop speeds up while he runs"
    assert app.frame_interval() < 0.1


def test_he_runs_a_whole_lap_then_stops(day):
    app, clock, client = _streaker_day(day, "L", 2)
    _finish(app, clock, client, favourite=1, opponent=3)
    game_ = client.today[1]
    app.draw_scene(Scene("game", game_))
    assert app._streaker_run[0] == "mopey"
    clock.advance(seconds=5)
    app.draw_scene(Scene("game", game_))
    assert app._streaker_animating
    clock.advance(seconds=20)
    app.draw_scene(Scene("game", game_))
    assert app._streaker_run is None and not app._streaker_animating


def test_a_lap_in_progress_is_not_drawn_over_a_goal(day):
    app, clock, client = _streaker_day(day, "W", 4)
    _finish(app, clock, client, favourite=4, opponent=2)
    game_ = client.today[1]
    app.draw_scene(Scene("game", game_))
    started = app._streaker_run
    clock.advance(seconds=1)
    app.draw_scene(Scene("goal", game_, goal_team=FAV))
    assert app._streaker_run == started, "still crossing underneath, just not drawn"


def test_a_lap_that_never_finds_a_screen_gives_up(day):
    """It is for right after the win, not for whenever the board next shows a game."""
    app, clock, client = _streaker_day(day, "W", 4)
    _finish(app, clock, client, favourite=4, opponent=2)
    assert app._streaker_due is not None
    clock.advance(seconds=STREAKER_WAIT_SECONDS + 1)
    app.draw_scene(Scene("game", client.today[1]))
    assert app._streaker_run is None and app._streaker_due is None


def test_the_streaker_really_draws(day):
    """Through the real dispatch, jersey in the favourite's colour on the panel."""
    app, clock, client = _streaker_day(day, "W", 4)
    _finish(app, clock, client, favourite=4, opponent=2)
    app.draw_scene(Scene("game", client.today[1]))
    clock.advance(seconds=1.5)
    app.draw_scene(Scene("game", client.today[1]))
    assert app.matrix.swaps >= 2


def test_football_cues_pick_the_ding_or_the_wah_wah_unless_muted(day):
    """#612: a followed team's score is the ding, the opponent's the wah wah, both muted."""
    from scoreboard.football.events import Scope, Touchdown
    from test_football_events import make_play

    app, _clock, _client = day
    play = make_play(2, "rush_td_pat", score=(0, 7), off="NYG")
    common = {"play": play, "game_id": 1, "team": "NYG", "scope": Scope.QUICK}
    app._on_football_sound(Touchdown(**common, cue="ding"), True)
    app._on_football_sound(Touchdown(**common, cue="opponent"), True)
    assert (app.horn.ding_calls, app.horn.wah_calls, app.horn.football_calls) == (1, 1, [])
    app._horn_muted_until = app.monotonic() + 3600
    app._on_football_sound(Touchdown(**common, cue="ding"), True)
    app._on_football_sound(Touchdown(**common, cue="opponent"), True)
    assert (app.horn.ding_calls, app.horn.wah_calls) == (1, 1)


def test_each_change_to_a_shootout_is_logged_once(fake_backend, caplog):
    app = make_app(fake_backend, Clock(PUCK_DROP), FlowClient())
    miss = ShootoutAttempt(1, "NSH", False, shooter="Forsberg", player_id=8, result="save")
    goal = ShootoutAttempt(2, "NSH", True, shooter="Forsberg", player_id=8, result="goal")
    with caplog.at_level(logging.INFO, logger="scoreboard.app"):
        for shootout in (Shootout((miss,)), Shootout((miss,)), Shootout((miss, goal), 1, 0)):
            app._on_shootout(9, 0.0, False, shootout, None)
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Shootout 9")]
    assert lines == [
        "Shootout 9: liveScore 0-0: 1 NSH Forsberg (8) save",
        "Shootout 9: liveScore 1-0: 1 NSH Forsberg (8) save | 2 NSH Forsberg (8) goal",
    ]
