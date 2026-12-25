"""Decide what the football panel shows *now*, play by play (#377).

Everything the screens need already exists as data: the play queue (#355), the event detector
(#356), the reversal detector (#357), jersey numbers (#354). This is the one place that wires
them to the panel. It draws nothing; it hands :class:`~.mode.FootballMode` a :class:`Stage` (what is
on screen, for how long, since when) and the renderer's registries draw it.

One play becomes a short run of stages::

    [coin toss]  play animation  [celebration  [extra point]  detail | alert]  play text

and then the board rests on whatever it showed before (``fb_scores``; the field arrives with
its own story). The rules, from ``football_screen.md``:

* **A reversal preempts** whatever is up, skips the detail screen, and is shown once.
* **A celebration preempts a play's own rest**: the animation plays first so the ball is seen
  arriving, then the celebration starts when it lands.
* **The extra point has no play of its own**: it is read off the touchdown's text. The feed may
  publish the touchdown first and rewrite it with the kick later; a play is only queued once, so
  every poll is checked, and a late kick is slotted in behind its touchdown.
* **Scope decides the size** (the detector already did): ``FULL`` is the favourite's whole
  celebration and detail, ``QUICK`` a followed team's short version, ``PLAIN`` a field goal by
  a team nobody follows: the play animation only, no celebration.
* **Catch-up is the queue's job** (it drops stoppages first and skips the oldest plays). The
  events of the plays it skipped still come out, so a touchdown among them still celebrates.
* **The animation clock starts when a stage is shown**, so ``broadcast_delay_seconds`` shifts
  everything together and a stage is a pure function of the seconds since it began.
* A game already in progress at startup plays nothing from before startup (the queue baselines
  it, and the detector is seeded from that baseline).
* An unknown play type, or an event nobody has drawn yet, never throws: the renderer falls back
  to a generic animation and a generic card.
"""

from __future__ import annotations

import dataclasses
import logging
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from .events import (
    CoinToss,
    Event,
    EventDetector,
    ExtraPoint,
    FieldGoal,
    GenericScore,
    Scope,
    Touchdown,
    Turnover,
)
from .models import FbGame, Play, PlayKind
from .pacing import animation_seconds
from .people import Person, RosterPlayer, resolve_people
from .queue import PlayWatcher, Shown
from .reversals import Reversal, ReversalDetector
from .textlayout import playtext_seconds

if TYPE_CHECKING:
    from ..config import FootballConfig
    from .worker import FeedSnapshot

log = logging.getLogger(__name__)

#: The plays that are a break in the game, when the team stats go up.
STATS_BREAKS = (PlayKind.OFFICIAL_TIMEOUT, PlayKind.TWO_MINUTE_WARNING, PlayKind.END_PERIOD)

#: The stages a scene can be in (``Scene.fb_stage``).
PLAY, PLAYTEXT, EVENT, DETAIL, REVERSAL = "play", "playtext", "event", "detail", "reversal"
#: The longest a held stage stays up when no play follows (a stalled feed): an official timeout
#: runs 2-3 minutes in real time.
HOLD_CAP_SECONDS = 240.0

#: The extra point's kick, for the favourite and for a followed team.
PAT_SECONDS, PAT_QUICK_SECONDS = 4.0, 3.0
#: A kick the feed adds to its touchdown later than this is old news.
PAT_WAIT_SECONDS = 180.0

#: The team stats shown over an official timeout or the two-minute warning.
STATS = "stats"


@dataclass(frozen=True, slots=True)
class Timings:
    """Seconds each stage lasts at normal speed: the proposed values in ``football_screen.md``
    ("Timing"). Held to the ranges below by :meth:`clamped`; the owner's own come from
    ``[football]`` (``timings_from``)."""

    play: float = 3.0
    playtext: float = 5.0
    score: float = 6.0  #: ``fb_score_seconds``, held to 4-15
    score_detail: float = 8.0  #: ``fb_score_detail_seconds``
    quick: float = 4.0  #: a followed team's score
    fg_miss: float = 3.0
    turnover: float = 4.0  #: ``fb_turnover_seconds``
    reversal: float = 5.0  #: ``fb_reversal_seconds``
    cointoss: float = 6.0  #: ``fb_cointoss_seconds``
    stats: float = 12.0  #: ``fb_stats_seconds``: one page of the team stats over a TV timeout
    redzone: float = 6.0  #: the red zone alert over the idle screens (``football.redzone``)

    def clamped(self) -> Timings:
        def hold(value: float, low: float, high: float) -> float:
            return max(low, min(high, value))

        return Timings(
            play=hold(self.play, 1.0, 8.0),
            playtext=hold(self.playtext, 2.0, 30.0),
            score=hold(self.score, 4.0, 15.0),
            score_detail=hold(self.score_detail, 3.0, 20.0),
            quick=hold(self.quick, 2.0, 10.0),
            fg_miss=hold(self.fg_miss, 2.0, 10.0),
            turnover=hold(self.turnover, 2.0, 10.0),
            reversal=hold(self.reversal, 3.0, 15.0),
            cointoss=hold(self.cointoss, 4.0, 12.0),
            stats=hold(self.stats, 3.0, 40.0),
            redzone=hold(self.redzone, 3.0, 15.0),
        )


def timings_from(cfg: FootballConfig) -> Timings:
    """The stage lengths the owner set in ``[football]`` (``<name>_seconds``), held to range."""
    from ..config import FOOTBALL_TIMING_RANGES

    return Timings(**{n: getattr(cfg, f"{n}_seconds") for n in FOOTBALL_TIMING_RANGES}).clamped()


@dataclass(frozen=True, slots=True)
class Stage:
    """One thing on the panel for ``seconds`` (at ``speed`` 1.0; faster while catching up)."""

    stage: str
    seconds: float
    game: FbGame
    play: Play
    people: tuple[Person, ...] = ()
    event: Event | None = None
    speed: float = 1.0
    #: Stays up until the next play is waiting (``seconds`` is then one page's length), or
    #: ``HOLD_CAP_SECONDS`` if the feed never delivers one.
    hold: bool = False

    @property
    def duration(self) -> float:
        """Real seconds on screen."""
        return HOLD_CAP_SECONDS if self.hold else self.seconds / self.speed


@dataclass(frozen=True, slots=True)
class Current:
    """The stage on screen and how far into it the board is."""

    stage: Stage
    #: Animation seconds into the stage (already scaled by its speed).
    elapsed: float


def _is_score_stage(stage: Stage) -> bool:
    """A stage a scores-only director keeps: a touchdown, field goal or other score's
    celebration or detail, a reversal, or the team stats over a timeout (the only break it
    shows). Not a play's animation or its words, a turnover, a coin toss or a missed kick."""
    if stage.stage in (REVERSAL, STATS):
        return True
    return stage.stage in (EVENT, DETAIL) and isinstance(
        stage.event, Touchdown | ExtraPoint | FieldGoal | GenericScore
    )


def _with_kick(touchdown: Touchdown, play: Play) -> Touchdown:
    """``touchdown`` as the rewritten ``play`` has it: the kick's result and the new total."""
    return dataclasses.replace(
        touchdown,
        extra_point=play.info.extra_point,
        away_score=play.away_score,
        home_score=play.home_score,
    )


def _extra_point(touchdown: Touchdown, stage) -> list[Stage]:
    """The kick's stage, if this touchdown is celebrated and its kick is known."""
    if not touchdown.extra_point or touchdown.scope not in (Scope.FULL, Scope.QUICK):
        return []
    good = touchdown.extra_point == "good"
    event = ExtraPoint(
        play=touchdown.play,
        game_id=touchdown.game_id,
        team=touchdown.team,
        scope=touchdown.scope,
        away_score=touchdown.away_score,
        home_score=touchdown.home_score,
        points=int(good),
        good=good,
    )
    seconds = PAT_SECONDS if touchdown.scope == Scope.FULL else PAT_QUICK_SECONDS
    return [stage(EVENT, seconds, event)]


class Director:
    def __init__(
        self,
        football: Callable[[], FootballConfig],
        monotonic: Callable[[], float] = time.monotonic,
        delay_seconds: Callable[[], float] = lambda: 0.0,
        utc_now: Callable[[], datetime] = lambda: datetime.now(UTC),
        timings: Callable[[], Timings] | None = None,
        stats: Callable[[int], object | None] = lambda _game_id: None,
        on_sound: Callable[[Event], None] | None = None,
        scores_only: bool = False,
        stats_at_timeouts: bool = False,
    ) -> None:
        #: College football shows scores and major events, not every play (the owner's call, as
        #: hockey does): only a score's celebration and detail, and a reversal of one, are staged.
        #: The plays are still read, to know the score changed and who scored.
        self._scores_only = scores_only
        #: College (owner's call, 2026-11-22): the feed does not mark official timeouts, every
        #: stoppage is "Timeout <team>", so every timeout is a break that gets the team stats.
        #: Both leagues also get the end of the 1st and 3rd quarters (#549): a break of several
        #: minutes (the end of the 2nd is the halftime card's, the end of the 4th is the game's).
        self._breaks = (*STATS_BREAKS, PlayKind.TIMEOUT) if stats_at_timeouts else STATS_BREAKS
        #: Called with each celebration that carries a sound (``Event.sound``: the lead team's
        #: touchdown or made field goal, #517) the moment it is detected, whatever is on screen.
        self._on_sound = on_sound
        #: ``stats(game_id)`` is the game's team stats, or None (none yet, or a panel too narrow).
        self._stats = stats
        self._last_break: dict[int, tuple] = {}
        self._monotonic = monotonic
        self._timings = timings or Timings
        self.detector = EventDetector(football)
        self.reversals = ReversalDetector(self.detector)
        self.watcher = PlayWatcher(monotonic, delay_seconds, utc_now, on_applied=self._applied)
        self._games: dict[int, FbGame] = {}
        self._players: Mapping[int, Mapping[int, RosterPlayer]] = {}
        self._offered: dict[int, object] = {}
        self._reversed: deque[Reversal] = deque()
        #: By ``(game id, play id)``: the latest touchdown text that names its extra point, and
        #: the celebrated touchdowns still waiting for theirs (with when the wait began).
        self._kicked: dict[tuple[int, str], Play] = {}
        self._awaiting: dict[tuple[int, str], tuple[Touchdown, float]] = {}
        self._stages: deque[Stage] = deque()
        self._active: Stage | None = None
        self._since = 0.0
        #: Set by every ``current`` call: the game on screen, and whether it holds the screen
        #: (the favourite's: see ``current``). Read by ``_build`` and ``_play_waiting``.
        self._preferred: int | None = None
        self._hold = False

    # -- input -----------------------------------------------------------------

    def ingest(self, snap: FeedSnapshot) -> None:
        """Take the feed worker's latest snapshot: new games, rosters, and each game's plays.

        Cheap to call every frame: a game's plays are only handed to the queue when the worker
        published a new list for it.
        """
        if snap.games is None:
            return
        self._games = {g.id: g for g in snap.games}
        self._players = snap.players
        for game_id, plays in snap.plays.items():
            if self._offered.get(game_id) is not plays:
                self._offered[game_id] = plays
                self.watcher.on_fetch(game_id, plays)
        slate = set(self._games)
        self._offered = {g: p for g, p in self._offered.items() if g in slate}
        self._kicked = {k: p for k, p in self._kicked.items() if k[0] in slate}
        self._awaiting = {k: w for k, w in self._awaiting.items() if k[0] in slate}
        for forget in (self.watcher, self.detector, self.reversals):
            forget.forget(lambda game_id: game_id in slate)

    def _applied(self, game_id: int | str, plays: Sequence[Play]) -> None:
        """A poll's plays got past the broadcast delay: seed the detector, look for reversals."""
        if not isinstance(game_id, int):
            return
        if not self.detector.seeded(game_id):
            self.detector.seed(game_id, self.watcher.queue(game_id).baseline)
        self._reversed.extend(self.reversals.on_poll(game_id, plays))
        for play in plays:
            if play.info.extra_point:
                key = (game_id, play.id)
                self._kicked[key] = play
                if key in self._awaiting:
                    self._late_kick(key, play)

    def _late_kick(self, key: tuple[int, str], play: Play) -> None:
        """The feed has added the kick to a touchdown already staged: show it next, and put it
        on that touchdown's detail screen."""
        touchdown, since = self._awaiting.pop(key)
        game = self._games.get(key[0])
        if game is None or self._monotonic() - since > PAT_WAIT_SECONDS:
            return
        touchdown = _with_kick(touchdown, play)

        def mine(s: Stage, kind: str) -> bool:
            return (
                s.stage == kind
                and s.game.id == game.id
                and isinstance(s.event, Touchdown)
                and s.event.play.id == play.id
            )

        def stage(kind: str, seconds: float, event: Event) -> Stage:
            return Stage(kind, seconds, game, play, self._people(game, play), event)

        if self._active is not None and mine(self._active, DETAIL):
            self._active = dataclasses.replace(self._active, event=touchdown)
        stages = [
            dataclasses.replace(s, event=touchdown) if mine(s, DETAIL) else s for s in self._stages
        ]
        # Before its detail screen; else after its celebration; else as soon as possible.
        at = next((i for i, s in enumerate(stages) if mine(s, DETAIL)), None)
        if at is None:
            at = next((i + 1 for i, s in enumerate(stages) if mine(s, EVENT)), 0)
        stages[at:at] = _extra_point(touchdown, stage)
        self._stages = deque(stages)

    # -- what is on screen -----------------------------------------------------------

    def current(self, preferred: int | None = None, hold: bool = False) -> Current | None:
        """The stage to draw now, advancing to the next when one ends; ``None`` when at rest.

        ``preferred`` is the game on screen: its plays go first, then any other watched game's.

        ``hold`` says that game is the favourite's and outranks everything else (it is live, or
        its countdown or final is up). Then:

        * another game's plays are not animated; only its celebrations, turnover alerts and
          reversals come through (a followed team's touchdown is never lost, but the favourite's
          field is not taken over play by play);
        * the favourite's waiting play goes ahead of another game's stages, which are kept and
          shown after it; and
        * a held stage (the team stats) gives way only to the favourite's own next play.
        """
        now = self._monotonic()
        self._preferred, self._hold = preferred, hold
        self.watcher.tick()
        if self._reversed:
            self._start_reversal(self._reversed.popleft(), now)
        if self._active is not None and (
            now - self._since >= self._active.duration
            or (self._active.hold and self._play_waiting())
        ):
            self._active = None
        if hold and preferred is not None:
            self._favourite_first(preferred)
        if self._active is None:
            self._start_next(preferred, now)
        if self._active is None:
            return None
        return Current(self._active, (now - self._since) * self._active.speed)

    def _play_waiting(self) -> bool:
        """A play has come in behind the one on screen, so a held stage gives way to it. While
        the favourite holds the screen only its own plays count: another game's would be mostly
        dropped, and must not cut the favourite's held stage short."""
        if self._hold and self._preferred in self._games:
            return self.watcher.queue(self._preferred).depth > 0
        return any(self.watcher.queue(g).depth > 0 for g in self._games)

    def _favourite_first(self, preferred: int) -> None:
        """The favourite's play is waiting while another game's stages are up or queued: show the
        favourite's first and keep the others for after it (a followed team's touchdown is late,
        not lost). A reversal is never cut off."""
        pending = ([self._active] if self._active is not None else []) + list(self._stages)
        if not pending or pending[0].game.id == preferred or pending[0].stage == REVERSAL:
            return
        game = self._games.get(preferred)
        if game is None or self.watcher.queue(preferred).depth == 0:
            return
        shown = self.watcher.next(preferred)
        if shown is None:
            return
        self._active = None
        self._stages = deque(self._build(game, shown))
        self._stages.extend(pending)

    @property
    def busy(self) -> bool:
        return self._active is not None or bool(self._stages)

    def _start_next(self, preferred: int | None, now: float) -> None:
        while self._active is None:
            if self._stages:
                self._active, self._since = self._stages.popleft(), now
                return
            if not self._load_play(preferred):
                return

    def _load_play(self, preferred: int | None) -> bool:
        """Take the next waiting play, from the game on screen first. False if none waits."""
        order = [g for g in self._games if g != preferred]
        if preferred in self._games:
            order.insert(0, preferred)
        for game_id in order:
            if self.watcher.queue(game_id).depth == 0:
                continue
            shown = self.watcher.next(game_id)
            if shown is not None:
                self._stages.extend(self._build(self._games[game_id], shown))
                return True
        return False

    def _start_reversal(self, reversal: Reversal, now: float) -> None:
        game = self._games.get(reversal.game_id)
        if game is None:
            return
        timings = self._timings().clamped()
        stage = Stage(REVERSAL, timings.reversal, game, reversal.play, event=reversal)
        # What the reversal undoes is its own game's: only that game's queued stages go. Another
        # game's celebrations, queued behind them, are still owed to the board.
        kept = [s for s in self._stages if s.game.id != reversal.game_id]
        active = self._active
        mine = active is None or active.game.id == reversal.game_id
        # It preempts what is on screen, as ever, unless that is another game's and the reversal
        # is not the favourite's: then it waits its turn instead of cutting a celebration off.
        favourite_first = self._hold and reversal.game_id == self._preferred
        if mine or favourite_first:
            displaced = [] if mine else [active]
            self._stages = deque([*displaced, *kept])
            self._active, self._since = stage, now
        else:
            self._stages = deque([*kept, stage])  # after what is already queued: one chain
        log.info("[%s] reversal shown: %s (%s)", game.id, reversal.title, reversal.rule)

    # -- one play into stages ---------------------------------------------------------

    def _build(self, game: FbGame, shown: Shown) -> list[Stage]:
        """The stages for a play; while the favourite holds the screen, another game's play is
        reduced to what is news (its celebrations, turnover alerts and reversals)."""
        stages = self._build_all(game, shown)
        if self._scores_only:
            stages = [s for s in stages if _is_score_stage(s)]
        if self._hold and game.id != self._preferred:
            stages = [
                s
                for s in stages
                if s.stage in (EVENT, REVERSAL) and not isinstance(s.event, CoinToss)
            ]
        return stages

    def _is_break(self, play: Play) -> bool:
        """A stoppage that gets the team stats. A quarter end only counts after the 1st and 3rd:
        the half has its own card and nothing follows the 4th."""
        if play.kind not in self._breaks:
            return False
        return play.kind is not PlayKind.END_PERIOD or play.period in (1, 3)

    def stats_page_seconds(self) -> float:
        """One page of the team stats, as the owner set it (the halftime cycle uses it too)."""
        return self._timings().clamped().stats

    def _build_all(self, game: FbGame, shown: Shown) -> list[Stage]:
        timings = self._timings().clamped()
        play = shown.play
        is_break = self._is_break(play)
        if is_break:
            # The feed often lists the same stoppage twice (same clock): show it once.
            key = (play.kind, play.period, play.clock)
            if self._last_break.get(game.id) == key:
                return []
            self._last_break[game.id] = key
        events = self.detector.on_shown(game, shown)
        if self._on_sound is not None:
            for event in events:
                if event.sound or event.cue:
                    self._on_sound(event)
        already = self.reversals.remember_all(events)
        undone = {r.original.play.id for r in already}
        people = self._people(game, play)

        def stage(kind: str, seconds: float, event: Event | None = None) -> Stage:
            subject = event.play if event is not None else play
            return Stage(
                kind,
                seconds,
                game,
                subject,
                people if subject is play else self._people(game, subject),
                event,
                shown.speed,
            )

        out: list[Stage] = []
        earlier = [e for e in events if e.play.id != play.id]
        own = [e for e in events if e.play.id == play.id]
        earlier = [self._kick_of(game.id, e) for e in earlier]
        for event in earlier:
            out.extend(self._event_stages(event, stage, timings, undone))
        for event in own:
            if isinstance(event, CoinToss):
                out.append(stage(EVENT, timings.cointoss, event))
        # A made field goal's kick animation knows how it was scored (its scope), so the plain
        # kick of a team nobody follows can be dimmer than the favourite's (#392).
        kick = next((e for e in own if isinstance(e, FieldGoal) and e.scope != Scope.SILENT), None)
        seconds = timings.fg_miss if kick is not None and not kick.made else None
        out.append(stage(PLAY, seconds or animation_seconds(play, timings.play), kick))
        for event in own:
            if not isinstance(event, CoinToss):
                if event.play.id not in undone:
                    event = self._kick_of(game.id, event)
                out.extend(self._event_stages(event, stage, timings, undone))
        for reversal in already:
            out.append(stage(REVERSAL, timings.reversal, reversal))
        if is_break and self._stats(game.id) is not None:
            # A TV timeout: the split team stats take the screen instead of the sentence, which
            # only repeats the card just shown ("Official Timeout at 11:12.").
            out.append(dataclasses.replace(stage(STATS, timings.stats), speed=1.0, hold=True))
            return out
        # Long sentences scroll, so they stay up longer than the 5s minimum (#379).
        out.append(stage(PLAYTEXT, playtext_seconds(play.text, timings.playtext)))
        return out

    def _kick_of(self, game_id: int, event: Event) -> Event:
        """A celebrated touchdown with its extra point, if the feed has it by now; else note
        that it is owed one."""
        if not isinstance(event, Touchdown) or event.scope not in (Scope.FULL, Scope.QUICK):
            return event
        if event.extra_point or event.two_point:
            return event
        key = (game_id, event.play.id)
        if key in self._kicked:
            return _with_kick(event, self._kicked[key])
        self._awaiting[key] = (event, self._monotonic())
        return event

    @staticmethod
    def _event_stages(event: Event, stage, timings: Timings, undone: set[str]) -> list[Stage]:
        """The celebration (and detail) an event gets, by its scope."""
        if event.play.id in undone or isinstance(event, CoinToss):
            return []
        if isinstance(event, FieldGoal) and not event.made:
            # A miss is shown for either team in a followed game (decided), at every scope, as
            # its own play stage (``fb_fg_miss``, 3s): the kick, the miss and its words in one
            # screen, so there is no separate card after it (#393).
            return []
        if isinstance(event, GenericScore):
            # A score nothing else names has one plain screen and no detail (#395).
            if event.scope == Scope.FULL:
                return [stage(EVENT, timings.score, event)]
            return [stage(EVENT, timings.quick, event)] if event.scope == Scope.QUICK else []
        if isinstance(event, Touchdown | FieldGoal):
            kick = _extra_point(event, stage) if isinstance(event, Touchdown) else []
            if event.scope == Scope.FULL:
                return [
                    stage(EVENT, timings.score, event),
                    *kick,
                    stage(DETAIL, timings.score_detail, event),
                ]
            if event.scope == Scope.QUICK:
                return [stage(EVENT, timings.quick, event), *kick]
            return []  # PLAIN: the play's own animation is all it gets
        if isinstance(event, Turnover):
            return [stage(EVENT, timings.turnover, event)]
        return []

    def _people(self, game: FbGame, play: Play) -> tuple[Person, ...]:
        players = self._players.get(game.id)
        return resolve_people(play, players) if players else resolve_people(play, {})
