"""Server-Sent Events framing for the setpoint stream."""

import asyncio
import json
from collections.abc import AsyncIterator

from ems.api.presenters import present_setpoints
from ems.streaming import SetpointBroadcaster, SetpointEvent

KEEPALIVE_SECONDS = 15.0


async def setpoint_events(
    broadcaster: SetpointBroadcaster, keepalive_seconds: float = KEEPALIVE_SECONDS
) -> AsyncIterator[str]:
    """A snapshot of every setpoint, then one event per change. A comment line
    is sent when idle so proxies don't close the connection."""
    snapshot, sub = broadcaster.subscribe()
    try:
        yield format_event(snapshot)
        while True:
            try:
                event = await asyncio.wait_for(sub.queue.get(), keepalive_seconds)
            except TimeoutError:
                yield ": keep-alive\n\n"
                continue
            if event is None:
                return
            yield format_event(event)
    finally:
        broadcaster.unsubscribe(sub)


def format_event(event: SetpointEvent) -> str:
    kind, key = ("snapshot", "setpoints") if event.snapshot else ("setpoints", "changes")
    data = {
        "seq": event.seq,
        key: [setpoint.model_dump() for setpoint in present_setpoints(event.setpoints)],
    }
    return f"id: {event.seq}\nevent: {kind}\ndata: {json.dumps(data)}\n\n"
