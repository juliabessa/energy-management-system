"""Pushes setpoint changes to subscribers (the SSE stream) as soon as they happen.

Runs entirely on the event loop with no awaits: ``publish`` and ``subscribe``
are atomic, so a new subscriber's snapshot and the events after it never
overlap or leave a gap.
"""

import asyncio
from dataclasses import dataclass, field
from decimal import Decimal

from ems.domain.allocator import ConnectorRef
from ems.domain.station import Station
from ems.view import StationView


@dataclass(frozen=True, slots=True)
class SetpointEvent:
    seq: int
    """Increases by 1 per change event; a snapshot carries the latest seq."""
    setpoints: dict[ConnectorRef, Decimal]
    """Snapshot: every connector. Change event: only connectors whose setpoint changed."""
    snapshot: bool = False


@dataclass(eq=False)
class Subscription:
    queue: asyncio.Queue[SetpointEvent | None] = field(default_factory=asyncio.Queue)
    """``None`` means the stream is closed: the subscriber fell too far behind."""


class SetpointBroadcaster:
    def __init__(self, station: Station, max_backlog: int = 100):
        self._published = StationView.of(station).setpoints()
        self._seq = 0
        self._max_backlog = max_backlog
        self._subscriptions: set[Subscription] = set()

    @property
    def subscriber_count(self) -> int:
        return len(self._subscriptions)

    def subscribe(self) -> tuple[SetpointEvent, Subscription]:
        sub = Subscription()
        self._subscriptions.add(sub)
        return SetpointEvent(self._seq, dict(self._published), snapshot=True), sub

    def unsubscribe(self, sub: Subscription) -> None:
        self._subscriptions.discard(sub)

    def publish(self, station: Station) -> SetpointEvent | None:
        """Send the connectors whose Setpoint in the Station view changed.
        Returns the event, or None if nothing changed."""
        current = StationView.of(station).setpoints()
        changes = {
            ref: setpoint
            for ref, setpoint in current.items()
            if self._published.get(ref) != setpoint
        }
        self._published = current
        if not changes:
            return None

        self._seq += 1
        event = SetpointEvent(self._seq, changes)
        for sub in list(self._subscriptions):
            if sub.queue.qsize() >= self._max_backlog:
                self._drop(sub)
            else:
                sub.queue.put_nowait(event)
        return event

    def _drop(self, sub: Subscription) -> None:
        """A subscriber that stopped reading: end its stream rather than buffer
        forever. It reconnects and gets a fresh snapshot."""
        self._subscriptions.discard(sub)
        while not sub.queue.empty():
            sub.queue.get_nowait()
        sub.queue.put_nowait(None)
