"""End to end over a real HTTP server: the stream must push changes well
within the brief's 1 s, including to connectors other than the one whose
event caused the change."""

import json
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from ems.config import StationConfig
from ems.main import create_app


@contextmanager
def serve(config: StationConfig) -> Iterator[tuple[str, FastAPI]]:
    """Run the app on a real uvicorn server on a free port."""
    app = create_app(config)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=1))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not server.started:
        assert time.monotonic() < deadline, "server did not start"
        time.sleep(0.01)

    yield f"http://127.0.0.1:{port}", app

    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture
def server(station_config):
    with serve(station_config) as running:
        yield running


@pytest.fixture
def mixed_server(mixed_station_config):
    with serve(mixed_station_config) as running:
        yield running


def next_event(lines: Iterator[str]) -> tuple[str, dict]:
    """Read one SSE event, skipping keep-alive comments."""
    fields: dict[str, str] = {}
    for line in lines:
        if line == "":
            if fields:
                return fields["event"], json.loads(fields["data"])
            continue
        if line.startswith(":"):
            continue
        name, _, value = line.partition(": ")
        fields[name] = value
    raise AssertionError("stream ended")


def changes(data: dict) -> dict[tuple[str, int], float]:
    return {
        (change["charger_id"], change["connector"]): change["setpoint_kw"]
        for change in data["changes"]
    }


def kw_by_charger_type(setpoints: dict[tuple[str, int], float]) -> dict[str, set[float]]:
    """{"AC22": {11.0}, ...}: every distinct setpoint per charger type."""
    by_type: dict[str, set[float]] = {}
    for (charger_id, _), kw in setpoints.items():
        by_type.setdefault(charger_id.split("-")[0], set()).add(kw)
    return by_type


def test_stream_pushes_every_affected_setpoint_within_one_second(server):
    base_url, app = server
    session = "/api/v1/chargers/{}/connectors/{}/session"

    with (
        httpx.Client(base_url=base_url, timeout=5) as http,
        http.stream("GET", "/api/v1/setpoints/stream") as stream,
    ):
        assert stream.status_code == 200
        assert stream.headers["content-type"].startswith("text/event-stream")
        lines = stream.iter_lines()

        kind, data = next_event(lines)
        assert (kind, data["seq"], len(data["setpoints"])) == ("snapshot", 0, 4)

        start = time.monotonic()
        http.post(session.format("CP-1", 1), json={"vehicle_max_power_kw": 300})
        kind, data = next_event(lines)
        assert time.monotonic() - start < 1
        assert (kind, data["seq"], changes(data)) == ("setpoints", 1, {("CP-1", 1): 300})

        # The second car arrives: CP-1/1, which sent no event, is lowered too.
        start = time.monotonic()
        http.post(session.format("CP-2", 1), json={"vehicle_max_power_kw": 300})
        _, data = next_event(lines)
        assert time.monotonic() - start < 1
        assert (data["seq"], changes(data)) == (2, {("CP-1", 1): 200, ("CP-2", 1): 200})

        http.delete(session.format("CP-1", 1))
        _, data = next_event(lines)
        assert (data["seq"], changes(data)) == (3, {("CP-1", 1): 0, ("CP-2", 1): 300})

    # Closing the stream unsubscribes on the server.
    deadline = time.monotonic() + 2
    while app.state.broadcaster.subscriber_count:
        assert time.monotonic() < deadline, "subscription not cleaned up"
        time.sleep(0.01)


def test_twenty_charger_station_streams_every_change_within_one_second(mixed_server):
    """Fill all 40 connectors of a mixed AC/DC station one by one, then cut the
    grid: every event must reach the stream within 1 s, and the setpoints the
    stream adds up to must match what REST reports."""
    base_url, _ = mixed_server
    session = "/api/v1/chargers/{}/connectors/{}/session"

    with (
        httpx.Client(base_url=base_url, timeout=5) as http,
        http.stream("GET", "/api/v1/setpoints/stream") as stream,
    ):
        lines = stream.iter_lines()
        _, data = next_event(lines)
        streamed = {
            (setpoint["charger_id"], setpoint["connector"]): setpoint["setpoint_kw"]
            for setpoint in data["setpoints"]
        }
        assert len(streamed) == 40

        slowest = 0.0
        for charger_id, connector in list(streamed):
            vehicle_kw = 11 if charger_id.startswith("AC") else 350
            start = time.monotonic()
            response = http.post(
                session.format(charger_id, connector), json={"vehicle_max_power_kw": vehicle_kw}
            )
            _, data = next_event(lines)
            slowest = max(slowest, time.monotonic() - start)
            assert response.status_code == 201
            assert (charger_id, connector) in changes(data)
            streamed |= changes(data)

        # The same values as the allocator's unit test for this station.
        assert kw_by_charger_type(streamed) == {"AC22": {11}, "DC150": {75}, "DC300": {110}}

        # Cutting the grid changes every one of the 40 setpoints in one event.
        start = time.monotonic()
        http.patch("/api/v1/station", json={"grid_capacity_kw": 300})
        _, data = next_event(lines)
        slowest = max(slowest, time.monotonic() - start)
        assert len(changes(data)) == 40
        streamed |= changes(data)
        assert kw_by_charger_type(streamed) == {"AC22": {5}, "DC150": {10}, "DC300": {10}}

        rest = {
            (setpoint["charger_id"], setpoint["connector"]): setpoint["setpoint_kw"]
            for setpoint in http.get("/api/v1/setpoints").json()
        }
        assert streamed == rest
        assert slowest < 1
