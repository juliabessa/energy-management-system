import json
from decimal import Decimal

import pytest

from ems.api.sse import format_event, setpoint_events
from ems.domain.allocator import ConnectorRef
from ems.services import build_station
from ems.streaming import SetpointBroadcaster, SetpointEvent


@pytest.fixture
def station(station_config):
    return build_station(station_config)


@pytest.fixture
def broadcaster(station):
    return SetpointBroadcaster(station)


class TestBroadcaster:
    def test_snapshot_has_every_connector_and_the_latest_seq(self, broadcaster):
        snapshot, _ = broadcaster.subscribe()

        assert snapshot.snapshot is True
        assert snapshot.seq == 0
        assert snapshot.setpoints == {
            ("CP-1", 1): 0,
            ("CP-1", 2): 0,
            ("CP-2", 1): 0,
            ("CP-2", 2): 0,
        }

    def test_publishes_only_connectors_whose_setpoint_changed(self, station, broadcaster):
        _, sub = broadcaster.subscribe()

        station.connect(ConnectorRef("CP-1", 1), 300)
        broadcaster.publish(station)
        station.connect(ConnectorRef("CP-2", 1), 300)
        broadcaster.publish(station)

        first, second = sub.queue.get_nowait(), sub.queue.get_nowait()
        assert (first.seq, first.setpoints) == (1, {("CP-1", 1): 300})
        assert (second.seq, second.setpoints) == (2, {("CP-1", 1): 200, ("CP-2", 1): 200})

    def test_streamed_setpoints_are_rounded_down(self, station, broadcaster):
        _, sub = broadcaster.subscribe()

        for ref in (ConnectorRef("CP-1", 1), ConnectorRef("CP-1", 2), ConnectorRef("CP-2", 1)):
            station.connect(ref, 300)
        broadcaster.publish(station)

        # 400 / 3 = 133.333...: never rounded up to 133.34.
        assert set(sub.queue.get_nowait().setpoints.values()) == {Decimal("133.33")}

    def test_publishes_nothing_when_no_setpoint_changed(self, station, broadcaster):
        _, sub = broadcaster.subscribe()
        station.connect(ConnectorRef("CP-1", 1), 100)
        broadcaster.publish(station)

        # Raising the request on an unconstrained grid changes nothing that is published.
        station.request_power(ConnectorRef("CP-1", 1), 100)

        assert broadcaster.publish(station) is None
        assert sub.queue.qsize() == 1

    def test_late_subscriber_snapshot_reflects_current_state(self, station, broadcaster):
        station.connect(ConnectorRef("CP-1", 1), 300)
        broadcaster.publish(station)

        snapshot, _ = broadcaster.subscribe()

        assert snapshot.seq == 1
        assert snapshot.setpoints[("CP-1", 1)] == 300

    def test_subscriber_that_stops_reading_is_dropped(self, station):
        broadcaster = SetpointBroadcaster(station, max_backlog=2)
        _, sub = broadcaster.subscribe()

        station.connect(ConnectorRef("CP-1", 1), 300)
        broadcaster.publish(station)  # backlog 1
        for grid_kw in (50, 10):  # backlog 2, then full: dropped
            station.set_grid_capacity(grid_kw)
            broadcaster.publish(station)

        assert broadcaster.subscriber_count == 0
        assert sub.queue.get_nowait() is None

    def test_unsubscribe_stops_delivery(self, station, broadcaster):
        _, sub = broadcaster.subscribe()
        broadcaster.unsubscribe(sub)

        station.connect(ConnectorRef("CP-1", 1), 300)
        broadcaster.publish(station)

        assert sub.queue.empty()


class TestSseFormat:
    def test_snapshot_event(self):
        text = format_event(SetpointEvent(3, {ConnectorRef("CP-1", 1): 150.0}, snapshot=True))

        lines = text.split("\n")
        assert lines[:2] == ["id: 3", "event: snapshot"]
        assert json.loads(lines[2].removeprefix("data: ")) == {
            "seq": 3,
            "setpoints": [{"charger_id": "CP-1", "connector": 1, "setpoint_kw": 150.0}],
        }
        assert text.endswith("\n\n")

    def test_change_event(self):
        text = format_event(SetpointEvent(4, {ConnectorRef("CP-2", 2): 0.0}))

        lines = text.split("\n")
        assert lines[1] == "event: setpoints"
        assert json.loads(lines[2].removeprefix("data: "))["changes"] == [
            {"charger_id": "CP-2", "connector": 2, "setpoint_kw": 0.0}
        ]


@pytest.mark.anyio
class TestEventGenerator:
    async def test_sends_snapshot_then_changes_and_unsubscribes_on_close(
        self, station, broadcaster
    ):
        events = setpoint_events(broadcaster)

        assert "event: snapshot" in await anext(events)
        station.connect(ConnectorRef("CP-1", 1), 300)
        broadcaster.publish(station)
        assert '"seq": 1' in await anext(events)

        await events.aclose()
        assert broadcaster.subscriber_count == 0

    async def test_sends_keep_alive_when_idle(self, broadcaster):
        events = setpoint_events(broadcaster, keepalive_seconds=0.01)
        await anext(events)

        assert await anext(events) == ": keep-alive\n\n"
        await events.aclose()

    async def test_ends_when_subscriber_is_dropped(self, station):
        broadcaster = SetpointBroadcaster(station, max_backlog=0)
        events = setpoint_events(broadcaster)
        await anext(events)

        station.connect(ConnectorRef("CP-1", 1), 300)
        broadcaster.publish(station)

        with pytest.raises(StopAsyncIteration):
            await anext(events)
