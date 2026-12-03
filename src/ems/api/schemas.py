"""HTTP request and response bodies. All power values are in kW; setpoints
and totals are rounded *down* to 0.01 kW so published values never add up to
more than the grid or a charger can deliver."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ems.domain.station import ConnectorState


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


# ---- requests ----


class _Request(BaseModel):
    # Python's JSON parser accepts Infinity and NaN; no power value can be either.
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class GridCapacityUpdate(_Request):
    grid_capacity_kw: float = Field(ge=0, description="0 models a grid outage")


class ChargerStatusUpdate(_Request):
    status: Literal["available", "unavailable"]


class SessionStart(_Request):
    vehicle_max_power_kw: float = Field(gt=0, description="The vehicle's power limit")


class PowerRequest(_Request):
    requested_power_kw: float = Field(
        ge=0,
        description="What the vehicle can take now (its charging curve). Capped at the "
        "vehicle's limit; 0 means connected but not charging.",
    )


# ---- responses ----


class SessionStatus(BaseModel):
    vehicle_max_power_kw: float
    requested_power_kw: float
    paused: bool = Field(
        description="Held at 0 kW because the charger's minimum power is above the "
        "request, or does not fit within the charger or the grid"
    )
    started_at: datetime


class ConnectorStatus(BaseModel):
    charger_id: str
    connector: int
    state: ConnectorState
    setpoint_kw: float = Field(description="Power the charger may deliver on this connector")
    session: SessionStatus | None


class ChargerStatus(BaseModel):
    id: str
    status: Literal["available", "unavailable"]
    max_power_kw: float
    min_power_kw: float
    allocated_kw: float
    connectors: list[ConnectorStatus]


class StationStatus(BaseModel):
    grid_capacity_kw: float
    allocated_kw: float
    available_kw: float = Field(description="Grid capacity not yet allocated")
    chargers: list[ChargerStatus]


class Setpoint(BaseModel):
    charger_id: str
    connector: int
    setpoint_kw: float
