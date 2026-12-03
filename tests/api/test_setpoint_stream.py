"""End to end over a real HTTP server: the stream must push changes well
within the brief's 1 s, including to connectors other than the one whose
event caused the change."""

import json
import socket
import threading
import time
from collections.abc import Iterator

import httpx
import pytest
import uvicorn

from ems.main import create_app


@pytest.fixture
def server(station_config):
    app = create_app(station_config)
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
