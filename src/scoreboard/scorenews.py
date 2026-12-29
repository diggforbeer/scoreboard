"""A quick heads-up when a team you follow scores in a sport that is not on screen.

Within a sport the board already says so (a followed team's goal screen and the secondary sound,
football's quick banner). This carries that across sports: one short card, like the red zone alert,
and the secondary sound. Never the horn or the goal light, and nothing for the opponent. Pure (no
drawing, no network, time injected), so the app decides only when a card may show.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

RGB = tuple[int, int, int]

#: Seconds a card stays up.
CARD_SECONDS = 6.0
#: A card still waiting after this long (a goal screen or a celebration was in the way) is dropped:
#: by then it is old news.
STALE_AFTER = 30.0


@dataclass(frozen=True, slots=True)
class ScoreNote:
    label: str  #: ``GOAL``, ``TOUCHDOWN``...
    team: str  #: the scoring team's name, as drawn
    line: str  #: the score, away first
    color: RGB


def football_label(points: int) -> str | None:
    """What a football score's jump means; ``None`` for a single point (the kick after a
    touchdown, which was already announced)."""
    if points >= 6:
        return "TOUCHDOWN"
    if points == 3:
        return "FIELD GOAL"
    return "SCORE" if points == 2 else None


class ScoreNews:
    def __init__(self, monotonic: Callable[[], float]) -> None:
        self._monotonic = monotonic
        #: (sport, game id, team) -> the highest score seen, so a feed that dips and recovers
        #: does not announce the same score twice.
        self._scores: dict[tuple[str, object, str], int] = {}
        self._queue: deque[tuple[float, ScoreNote]] = deque()
        self._showing: tuple[float, ScoreNote] | None = None

    def observe(self, sport: str, game_id: object, team: str, score: int) -> int:
        """Record a team's score and return the points added since last seen. 0 for a first
        sighting, so a restart mid-game stays quiet."""
        key = (sport, game_id, team)
        previous = self._scores.get(key)
        if previous is not None and score <= previous:
            return 0
        self._scores[key] = score
        return 0 if previous is None else score - previous

    def add(self, note: ScoreNote) -> None:
        self._queue.append((self._monotonic(), note))

    def current(self, *, blocked: bool) -> tuple[ScoreNote, bool] | None:
        """``(note, just_started)`` for the card to draw now, or ``None``. A card starts only
        while nothing more important is up (``blocked``), and a blocked one is not drawn."""
        now = self._monotonic()
        if self._showing is not None and now - self._showing[0] >= CARD_SECONDS:
            self._showing = None
        if blocked:
            return None
        if self._showing is not None:
            return self._showing[1], False
        while self._queue:
            queued_at, note = self._queue.popleft()
            if now - queued_at <= STALE_AFTER:
                self._showing = (now, note)
                return note, True
        return None
