"""REST endpoints. They are ``async def`` and never await while changing state,
so on a single worker each event is applied atomically."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, status
from fastapi.responses import StreamingResponse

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
from ems.api.sse import setpoint_events
from ems.domain.errors import UnknownConnector
from ems.services import StationService

router = APIRouter(prefix="/api/v1")

_ERRORS = {
    status.HTTP_404_NOT_FOUND: {"description": "Unknown charger or connector"},
    status.HTTP_409_CONFLICT: {"description": "Not allowed in the current state"},
}


def _service(request: Request) -> StationService:
    return request.app.state.station_service


Service = Annotated[StationService, Depends(_service)]


def _connector_number(
    charger_id: str, connector: Annotated[str, Path(description="Connector number, 1..n")]
) -> int:
    """A connector that isn't a number is just an unknown connector: 404, like
    connector 99, rather than a validation error."""
    if connector.isascii() and connector.isdigit():
        return int(connector)
    raise UnknownConnector(charger_id, connector)


ConnectorNumber = Annotated[int, Depends(_connector_number)]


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
    """Current setpoint of every connector. For changes as they happen, use
    ``/setpoints/stream``."""
    return present_setpoints(service.station())


@router.get(
    "/setpoints/stream",
    tags=["ops", "chargers"],
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {"text/event-stream": {}},
            "description": "Server-Sent Events. First a `snapshot` event with every "
            'setpoint: `{"seq": n, "setpoints": [...]}`. Then one `setpoints` event per '
            'recalculation, listing only the connectors that changed: `{"seq": n+1, '
            '"changes": [{"charger_id", "connector", "setpoint_kw"}]}`. `seq` increases '
            "by 1 per event: a gap means events were missed, so reconnect for a new "
            "snapshot. Idle streams get a `: keep-alive` comment every 15 s.",
        }
    },
)
async def stream_setpoints(request: Request) -> StreamingResponse:
    """Setpoint changes pushed as they happen (well under 1 s after the event)."""
    return StreamingResponse(
        setpoint_events(request.app.state.broadcaster),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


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
    charger_id: str, connector: ConnectorNumber, body: SessionStart, service: Service
) -> ConnectorStatus:
    """A vehicle connects. It starts by requesting its full power limit."""
    station = service.connect(charger_id, connector, body.vehicle_max_power_kw)
    return present_connector(station, charger_id, connector)


@router.patch(
    "/chargers/{charger_id}/connectors/{connector}/session", tags=["chargers"], responses=_ERRORS
)
async def request_power(
    charger_id: str, connector: ConnectorNumber, body: PowerRequest, service: Service
) -> ConnectorStatus:
    """The vehicle's power demand changed, e.g. along its charging curve."""
    station = service.request_power(charger_id, connector, body.requested_power_kw)
    return present_connector(station, charger_id, connector)


@router.delete(
    "/chargers/{charger_id}/connectors/{connector}/session", tags=["chargers"], responses=_ERRORS
)
async def disconnect(
    charger_id: str, connector: ConnectorNumber, service: Service
) -> ConnectorStatus:
    """The vehicle disconnects. Its power goes to the other sessions."""
    station = service.disconnect(charger_id, connector)
    return present_connector(station, charger_id, connector)
