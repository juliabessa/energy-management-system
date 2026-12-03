from fastapi.testclient import TestClient

from ems.main import create_app


def test_health_returns_ok(station_config):
    client = TestClient(create_app(station_config))

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
