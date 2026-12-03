import pytest
from fastapi.testclient import TestClient

from ems.config import ChargerConfig, StationConfig
from ems.main import create_app


@pytest.fixture
def client(station_config) -> TestClient:
    return TestClient(create_app(station_config))


def session_url(charger: str, connector: int) -> str:
    return f"/api/v1/chargers/{charger}/connectors/{connector}/session"


def connect(client, charger, connector, vehicle_max_kw):
    response = client.post(
        session_url(charger, connector), json={"vehicle_max_power_kw": vehicle_max_kw}
    )
    assert response.status_code == 201, response.text
    return response.json()


def setpoints(client) -> dict[tuple[str, int], float]:
    return {
        (setpoint["charger_id"], setpoint["connector"]): setpoint["setpoint_kw"]
        for setpoint in client.get("/api/v1/setpoints").json()
    }


class TestBriefScenario:
    """The brief: one vehicle takes all, a second shares, the first leaves."""

    def test_single_vehicle_takes_all_the_power_it_can(self, client):
        body = connect(client, "CP-1", 1, vehicle_max_kw=350)

        assert body["setpoint_kw"] == 300  # charger limit
        assert body["state"] == "charging"
        assert body["session"]["requested_power_kw"] == 350

    def test_second_vehicle_shares_and_first_vehicle_is_lowered(self, client):
        connect(client, "CP-1", 1, 300)

        body = connect(client, "CP-2", 1, 300)

        assert body["setpoint_kw"] == 200
        assert setpoints(client)[("CP-1", 1)] == 200

    def test_when_first_vehicle_leaves_second_takes_all_it_wants(self, client):
        connect(client, "CP-1", 1, 300)
        connect(client, "CP-2", 1, 300)

        response = client.delete(session_url("CP-1", 1))

        assert response.status_code == 200
        assert response.json()["state"] == "available"
        assert response.json()["setpoint_kw"] == 0
        assert setpoints(client)[("CP-2", 1)] == 300


class TestStationStatus:
    def test_empty_station(self, client):
        body = client.get("/api/v1/station").json()

        assert (body["grid_capacity_kw"], body["allocated_kw"], body["available_kw"]) == (
            400,
            0,
            400,
        )
        assert [charger["id"] for charger in body["chargers"]] == ["CP-1", "CP-2"]
        connector = body["chargers"][0]["connectors"][0]
        assert connector == {
            "charger_id": "CP-1",
            "connector": 1,
            "state": "available",
            "setpoint_kw": 0,
            "session": None,
        }

    def test_setpoints_are_floored_so_totals_never_exceed_the_grid(self, client):
        for charger, connector in [("CP-1", 1), ("CP-1", 2), ("CP-2", 1)]:
            connect(client, charger, connector, 300)

        body = client.get("/api/v1/station").json()

        # 400 / 3 = 133.333... -> 133.33 each, never rounded up to 133.34.
        assert set(setpoints(client).values()) == {133.33, 0}
        assert body["allocated_kw"] == 399.99
        assert body["available_kw"] == 0.01
        assert [charger["allocated_kw"] for charger in body["chargers"]] == [266.66, 133.33]

    def test_grid_capacity_update_recomputes_setpoints(self, client):
        connect(client, "CP-1", 1, 300)
        connect(client, "CP-2", 1, 300)

        response = client.patch("/api/v1/station", json={"grid_capacity_kw": 100})

        assert response.status_code == 200
        assert response.json()["allocated_kw"] == 100
        assert setpoints(client)[("CP-1", 1)] == 50


class TestPowerRequests:
    def test_vehicle_lowering_its_request_frees_power_for_others(self, client):
        connect(client, "CP-1", 1, 300)
        connect(client, "CP-2", 1, 300)

        body = client.patch(session_url("CP-1", 1), json={"requested_power_kw": 50}).json()

        assert body["setpoint_kw"] == 50
        assert setpoints(client)[("CP-2", 1)] == 300

    def test_request_above_vehicle_limit_is_capped(self, client):
        connect(client, "CP-1", 1, 100)

        body = client.patch(session_url("CP-1", 1), json={"requested_power_kw": 150}).json()

        assert body["session"]["requested_power_kw"] == 100
        assert body["setpoint_kw"] == 100

    def test_zero_request_means_connected_but_not_charging(self, client):
        connect(client, "CP-1", 1, 100)

        body = client.patch(session_url("CP-1", 1), json={"requested_power_kw": 0}).json()

        assert body["state"] == "occupied"
        assert body["setpoint_kw"] == 0


class TestChargerAvailability:
    def test_unavailable_charger_keeps_sessions_at_zero_and_frees_its_power(self, client):
        connect(client, "CP-1", 1, 300)
        connect(client, "CP-2", 1, 300)

        response = client.put("/api/v1/chargers/CP-1/status", json={"status": "unavailable"})

        assert response.status_code == 200
        connector = response.json()["connectors"][0]
        assert (connector["state"], connector["setpoint_kw"]) == ("unavailable", 0)
        assert connector["session"] is not None
        assert setpoints(client)[("CP-2", 1)] == 300

    def test_charger_coming_back_resumes_sharing(self, client):
        connect(client, "CP-1", 1, 300)
        connect(client, "CP-2", 1, 300)
        client.put("/api/v1/chargers/CP-1/status", json={"status": "unavailable"})

        client.put("/api/v1/chargers/CP-1/status", json={"status": "available"})

        assert setpoints(client)[("CP-1", 1)] == 200

    def test_cannot_connect_to_an_unavailable_charger(self, client):
        client.put("/api/v1/chargers/CP-1/status", json={"status": "unavailable"})

        response = client.post(session_url("CP-1", 1), json={"vehicle_max_power_kw": 100})

        assert response.status_code == 409
        assert response.json()["detail"] == "Charger CP-1 is unavailable"


def test_request_below_charger_minimum_is_paused():
    config = StationConfig(
        grid_capacity_kw=400,
        chargers=[ChargerConfig(id="A", max_power_kw=300, min_power_kw=50, connectors=1)],
    )
    client = TestClient(create_app(config))
    connect(client, "A", 1, 300)

    body = client.patch(session_url("A", 1), json={"requested_power_kw": 5}).json()

    assert (body["state"], body["setpoint_kw"], body["session"]["paused"]) == ("occupied", 0, True)


def test_rest_and_stream_publish_the_same_setpoints(client):
    for charger, connector in [("CP-1", 1), ("CP-1", 2), ("CP-2", 1)]:
        connect(client, charger, connector, 300)

    snapshot, _ = client.app.state.broadcaster.subscribe()
    streamed = {ref: float(kw) for ref, kw in snapshot.setpoints.items()}

    assert streamed == setpoints(client)
    assert streamed[("CP-1", 1)] == 133.33


def test_paused_session_is_reported_as_occupied_and_paused():
    config = StationConfig(
        grid_capacity_kw=100,
        chargers=[
            ChargerConfig(id="A", max_power_kw=100, min_power_kw=60, connectors=1),
            ChargerConfig(id="B", max_power_kw=100, min_power_kw=60, connectors=1),
        ],
    )
    client = TestClient(create_app(config))
    connect(client, "A", 1, 100)

    body = connect(client, "B", 1, 100)

    assert body["state"] == "occupied"
    assert body["session"]["paused"] is True
    assert setpoints(client)[("A", 1)] == 100


class TestErrors:
    @pytest.mark.parametrize(
        ("method", "url", "detail"),
        [
            ("post", session_url("CP-9", 1), "Unknown charger: CP-9"),
            ("post", session_url("CP-1", 3), "Charger CP-1 has no connector 3"),
            ("patch", session_url("CP-1", 0), "Charger CP-1 has no connector 0"),
            ("post", session_url("CP-1", "abc"), "Charger CP-1 has no connector abc"),
            ("delete", session_url("CP-1", "1.5"), "Charger CP-1 has no connector 1.5"),
            ("delete", session_url("CP-9", 1), "Unknown charger: CP-9"),
            ("put", "/api/v1/chargers/CP-9/status", "Unknown charger: CP-9"),
        ],
    )
    def test_unknown_charger_or_connector_is_404(self, client, method, url, detail):
        bodies = {
            "post": {"vehicle_max_power_kw": 100},
            "patch": {"requested_power_kw": 100},
            "put": {"status": "available"},
        }
        kwargs = {"json": bodies[method]} if method in bodies else {}

        response = client.request(method, url, **kwargs)

        assert response.status_code == 404
        assert response.json()["detail"] == detail

    def test_connecting_to_an_occupied_connector_is_409(self, client):
        connect(client, "CP-1", 1, 100)

        response = client.post(session_url("CP-1", 1), json={"vehicle_max_power_kw": 100})

        assert response.status_code == 409

    @pytest.mark.parametrize("method", ["patch", "delete"])
    def test_changing_a_session_that_does_not_exist_is_409(self, client, method):
        kwargs = {"json": {"requested_power_kw": 10}} if method == "patch" else {}

        response = client.request(method, session_url("CP-1", 1), **kwargs)

        assert response.status_code == 409
        assert "has no active session" in response.json()["detail"]

    @pytest.mark.parametrize(
        ("method", "url", "body"),
        [
            ("post", session_url("CP-1", 1), {"vehicle_max_power_kw": 0}),
            ("post", session_url("CP-1", 1), {"vehicle_max_power_kw": 100, "extra": 1}),
            ("post", session_url("CP-1", 1), {}),
            ("patch", "/api/v1/station", {"grid_capacity_kw": -1}),
            ("put", "/api/v1/chargers/CP-1/status", {"status": "broken"}),
        ],
    )
    def test_invalid_bodies_are_422(self, client, method, url, body):
        assert client.request(method, url, json=body).status_code == 422

    @pytest.mark.parametrize(
        ("method", "url", "raw_body"),
        [
            ("patch", "/api/v1/station", '{"grid_capacity_kw": Infinity}'),
            ("post", session_url("CP-1", 1), '{"vehicle_max_power_kw": Infinity}'),
            ("post", session_url("CP-1", 1), '{"vehicle_max_power_kw": NaN}'),
            ("patch", session_url("CP-2", 1), '{"requested_power_kw": Infinity}'),
        ],
    )
    def test_infinity_and_nan_are_422(self, client, method, url, raw_body):
        # Not valid JSON, but Python's parser accepts them, so the API must reject them.
        connect(client, "CP-2", 1, 100)  # a session to PATCH, so that case isn't a 409

        response = client.request(
            method, url, content=raw_body, headers={"Content-Type": "application/json"}
        )

        assert response.status_code == 422
        assert response.json()["detail"][0]["msg"] == "Input should be a finite number"
