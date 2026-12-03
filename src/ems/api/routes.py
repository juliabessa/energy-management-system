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
from ems.domain.allocator import ConnectorRef
from ems.domain.errors import UnknownConnector
from ems.services import StationService
from ems.view import StationView

router = APIRouter(prefix="/api/v1")

_ERRORS = {
    status.HTTP_404_NOT_FOUND: {"description": "Unknown charger or connector"},
    status.HTTP_409_CONFLICT: {"description": "Not allowed in the current state"},
}


def _service(request: Request) -> StationService:
    return request.app.state.station_service


Service = Annotated[StationService, Depends(_service)]


def _connector_ref(
    charger_id: str, connector: Annotated[str, Path(description="Connector number, 1..n")]
) -> ConnectorRef:
    """A connector that isn't a number is just an unknown connector: 404, like
    connector 99, rather than a validation error."""
    if connector.isascii() and connector.isdigit():
        return ConnectorRef(charger_id, int(connector))
    raise UnknownConnector(charger_id, connector)


Connector = Annotated[ConnectorRef, Depends(_connector_ref)]


# ---- ops ----


@router.get("/station", tags=["ops"])
async def get_station(service: Service) -> StationStatus:
    """Full station status: power budget, chargers, connectors and sessions."""
    return present_station(StationView.of(service.station()))


@router.patch("/station", tags=["ops"])
async def update_grid_capacity(body: GridCapacityUpdate, service: Service) -> StationStatus:
    """Change the grid capacity (e.g. a grid operator signal). Setpoints are recomputed."""
    return present_station(StationView.of(service.set_grid_capacity(body.grid_capacity_kw)))


@router.get("/setpoints", tags=["ops", "chargers"])
async def get_setpoints(service: Service) -> list[Setpoint]:
    """Current setpoint of every connector. For changes as they happen, use
    ``/setpoints/stream``."""
    return present_setpoints(StationView.of(service.station()).setpoints())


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
    station = service.set_availability(charger_id, body.status)
    return present_charger(StationView.of(station).charger(charger_id))


@router.post(
    "/chargers/{charger_id}/connectors/{connector}/session",
    tags=["chargers"],
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
async def connect(ref: Connector, body: SessionStart, service: Service) -> ConnectorStatus:
    """A vehicle connects. It starts by requesting its full power limit."""
    station = service.connect(ref, body.vehicle_max_power_kw)
    return present_connector(StationView.of(station).connector(ref))


@router.patch(
    "/chargers/{charger_id}/connectors/{connector}/session", tags=["chargers"], responses=_ERRORS
)
async def request_power(ref: Connector, body: PowerRequest, service: Service) -> ConnectorStatus:
    """The vehicle's power demand changed, e.g. along its charging curve."""
    station = service.request_power(ref, body.requested_power_kw)
    return present_connector(StationView.of(station).connector(ref))


@router.delete(
    "/chargers/{charger_id}/connectors/{connector}/session", tags=["chargers"], responses=_ERRORS
)
async def disconnect(ref: Connector, service: Service) -> ConnectorStatus:
    """The vehicle disconnects. Its power goes to the other sessions."""
    return present_connector(StationView.of(service.disconnect(ref)).connector(ref))
