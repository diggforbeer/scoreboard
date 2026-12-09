"""Outbound events (#658, design section 8): what the board tells Home Assistant.

Pure: the catalogue, the per-event switches, and the JSON payload. The app calls ``EventBus.emit``
from where the horn fires (so an event inherits the broadcast delay and the baseline-without-firing
rule of the thing it announces), and the bus hands the finished message to a ``publish`` callable
(the MQTT bridge's, ``event/<name>``, QoS 1, never retained: an event is a moment, not a state).
Nothing here touches the network, app state or a thread.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

log = logging.getLogger(__name__)

#: Bump when a field is renamed or removed (adding one is not a break).
PAYLOAD_VERSION = 1

#: The catalogue, in the order the admin page lists it.
EVENTS: tuple[str, ...] = (
    "goal",
    "opponent_goal",
    "touchdown",
    "field_goal",
    "penalty",
    "game_start",
    "intermission",
    "final",
    "streak",
    "champion",
    "alert_shown",
    "alert_dismissed",
)

#: Events that are about a game and a team (the rest have no ``lead`` to filter on).
TEAM_EVENTS = frozenset(
    {
        "goal",
        "opponent_goal",
        "touchdown",
        "field_goal",
        "penalty",
        "game_start",
        "intermission",
        "final",
        "streak",
        "champion",
    }
)


@dataclass(slots=True)
class EventSettings:
    """``[integrations]``: the master switch, the lead-only filter and the events turned off."""

    enabled: bool = True
    #: Only send a team event when it is the lead team's (default off: HA filters on ``lead``).
    lead_only: bool = False
    #: Event names switched off one by one.
    disabled: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        names = [str(n).strip().lower() for n in (self.disabled or [])]
        unknown = [n for n in names if n not in EVENTS]
        if unknown:
            log.warning("[integrations] disabled lists unknown events %s; ignored", unknown)
        self.disabled = [n for n in EVENTS if n in names]

    def allows(self, name: str, lead: bool | None) -> bool:
        """Whether ``name`` goes out. ``lead`` is ``None`` for an event with no team."""
        if not self.enabled or name not in EVENTS or name in self.disabled:
            return False
        return not (self.lead_only and name in TEAM_EVENTS and lead is not True)


def build_payload(
    name: str,
    event_id: str,
    now: datetime,
    fields: Mapping[str, Any],
) -> dict[str, Any]:
    """The JSON object for one event: the fixed header, then whatever ``fields`` carries.

    ``None`` values are dropped so a field either means something or is absent. No secret, MAC or
    network detail ever goes in (the callers pass game facts only).
    """
    payload: dict[str, Any] = {
        "v": PAYLOAD_VERSION,
        "event": name,
        # Home Assistant's MQTT event entity reads this key and keeps every other key as an
        # attribute, so the discovery config needs no template (a fixed one dropped them all).
        "event_type": name,
        "id": event_id,
        "ts": now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    payload.update({k: v for k, v in fields.items() if v is not None})
    return payload


def color_hex(rgb: Iterable[int]) -> str:
    r, g, b = (max(0, min(255, int(c))) for c in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


class EventBus:
    """Filters, numbers and serialises events, then publishes them. Render thread only."""

    def __init__(
        self,
        publish: Callable[[str, str], bool],
        settings: Callable[[], EventSettings],
        now: Callable[[], datetime],
        device_id: Callable[[], str],
    ) -> None:
        self._publish = publish
        self._settings = settings
        self._now = now
        self._device_id = device_id
        self._counter = 0
        #: The last few events sent, newest first, for the admin page's log (#660).
        self.recent: list[dict[str, Any]] = []

    RECENT_KEPT = 20

    def emit(self, name: str, lead: bool | None = None, **fields: Any) -> bool:
        """Send ``name`` if it is allowed and a broker is up; True when it was published."""
        if not self._settings().allows(name, lead):
            return False
        self._counter += 1
        now = self._now()
        event_id = f"{self._device_id()}-{int(now.timestamp())}-{self._counter}"
        if lead is not None:
            fields["lead"] = lead
        payload = build_payload(name, event_id, now, fields)
        sent = self._publish(f"event/{name}", json.dumps(payload, separators=(",", ":")))
        self.recent.insert(0, {**payload, "sent": sent})
        del self.recent[self.RECENT_KEPT :]
        return sent
