"""REST endpoints. They are ``async def`` and never await while changing state,
so on a single worker each event is applied atomically."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, status

from ems.api.presenters import (
    present_charger,
    present_connector,
    present_setpoints,
    present_station,
)
from ems.api.schemas import (
    ChargerStatus,
    ChargerStatusUpdate,
    ConnectorStatus,
    GridCapacityUpdate,
    PowerRequest,
    SessionStart,
    Setpoint,
    StationStatus,
)
from ems.services import StationService

router = APIRouter(prefix="/api/v1")

_ERRORS = {
    status.HTTP_404_NOT_FOUND: {"description": "Unknown charger or connector"},
    status.HTTP_409_CONFLICT: {"description": "Not allowed in the current state"},
}


def _service(request: Request) -> StationService:
    return request.app.state.station_service


Service = Annotated[StationService, Depends(_service)]


# ---- ops ----


@router.get("/station", tags=["ops"])
async def get_station(service: Service) -> StationStatus:
    """Full station status: power budget, chargers, connectors and sessions."""
    return present_station(service.station())


@router.patch("/station", tags=["ops"])
async def update_grid_capacity(body: GridCapacityUpdate, service: Service) -> StationStatus:
    """Change the grid capacity (e.g. a grid operator signal). Setpoints are recomputed."""
    return present_station(service.set_grid_capacity(body.grid_capacity_kw))


@router.get("/setpoints", tags=["ops", "chargers"])
async def get_setpoints(service: Service) -> list[Setpoint]:
    """Current setpoint of every connector."""
    return present_setpoints(service.station())


# ---- charger events ----


@router.put("/chargers/{charger_id}/status", tags=["chargers"], responses=_ERRORS)
async def set_charger_status(
    charger_id: str, body: ChargerStatusUpdate, service: Service
) -> ChargerStatus:
    """Report a charger as available or unavailable (fault). An unavailable charger
    keeps its sessions but gets 0 kW, and its power goes to the other chargers."""
    station = service.set_charger_available(charger_id, body.status == "available")
    return present_charger(station, charger_id)


@router.post(
    "/chargers/{charger_id}/connectors/{connector}/session",
    tags=["chargers"],
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
async def connect(
    charger_id: str, connector: int, body: SessionStart, service: Service
) -> ConnectorStatus:
    """A vehicle connects. It starts by requesting its full power limit."""
    station = service.connect(charger_id, connector, body.vehicle_max_power_kw)
    return present_connector(station, charger_id, connector)


@router.patch(
    "/chargers/{charger_id}/connectors/{connector}/session", tags=["chargers"], responses=_ERRORS
)
async def request_power(
    charger_id: str, connector: int, body: PowerRequest, service: Service
) -> ConnectorStatus:
    """The vehicle's power demand changed, e.g. along its charging curve."""
    station = service.request_power(charger_id, connector, body.requested_power_kw)
    return present_connector(station, charger_id, connector)


@router.delete(
    "/chargers/{charger_id}/connectors/{connector}/session", tags=["chargers"], responses=_ERRORS
)
async def disconnect(charger_id: str, connector: int, service: Service) -> ConnectorStatus:
    """The vehicle disconnects. Its power goes to the other sessions."""
    station = service.disconnect(charger_id, connector)
    return present_connector(station, charger_id, connector)
