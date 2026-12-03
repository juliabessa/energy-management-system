"""Application wiring: builds the station from its config and connects the
service, the setpoint stream and the HTTP routes."""

import sys

from fastapi import FastAPI

from ems.api.errors import register_error_handlers
from ems.api.health import router as health_router
from ems.api.routes import router as api_router
from ems.config import ConfigError, StationConfig, config_path_from_env, load_station_config
from ems.repository import InMemoryStationRepository
from ems.services import StationService, build_station
from ems.streaming import SetpointBroadcaster


def create_app(config: StationConfig) -> FastAPI:
    app = FastAPI(title="Energy Management System", version="0.1.0")
    station = build_station(config)
    broadcaster = SetpointBroadcaster(station)
    app.state.station_config = config
    app.state.broadcaster = broadcaster
    app.state.station_service = StationService(InMemoryStationRepository(station), broadcaster)
    register_error_handlers(app)
    app.include_router(health_router)
    app.include_router(api_router)
    return app


def app_from_env() -> FastAPI:
    """Factory for uvicorn (``--factory``): loads the station config named by
    EMS_CONFIG and refuses to start, with a readable message, if it's invalid."""
    try:
        config = load_station_config(config_path_from_env())
    except ConfigError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1) from None
    return create_app(config)
