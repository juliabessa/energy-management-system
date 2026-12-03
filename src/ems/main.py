import sys

from fastapi import FastAPI

from ems.api.health import router as health_router
from ems.config import ConfigError, StationConfig, config_path_from_env, load_station_config


def create_app(config: StationConfig) -> FastAPI:
    app = FastAPI(title="Energy Management System", version="0.1.0")
    app.state.station_config = config
    app.include_router(health_router)
    return app


def app_from_env() -> FastAPI:
    """Factory for uvicorn (``--factory``): loads the station config named by
    EMS_CONFIG and refuses to start, with a readable message, if it's invalid."""
    try:
        config = load_station_config(config_path_from_env())
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        raise SystemExit(1) from None
    return create_app(config)
