"""Station view -> response bodies. A plain mapping: every published value,
rounding included, comes from ems.view."""

from collections.abc import Mapping
from decimal import Decimal

from ems.api.schemas import ChargerStatus, ConnectorStatus, SessionStatus, Setpoint, StationStatus
from ems.domain.allocator import ConnectorRef
from ems.view import ChargerView, ConnectorView, StationView


def present_station(view: StationView) -> StationStatus:
    return StationStatus(
        grid_capacity_kw=float(view.grid_capacity_kw),
        allocated_kw=float(view.allocated_kw),
        available_kw=float(view.available_kw),
        chargers=[present_charger(charger) for charger in view.chargers],
    )


def present_charger(charger: ChargerView) -> ChargerStatus:
    return ChargerStatus(
        id=charger.id,
        status=charger.availability,
        max_power_kw=float(charger.max_power_kw),
        min_power_kw=float(charger.min_power_kw),
        allocated_kw=float(charger.allocated_kw),
        connectors=[present_connector(connector) for connector in charger.connectors],
    )


def present_connector(connector: ConnectorView) -> ConnectorStatus:
    session = connector.session
    return ConnectorStatus(
        charger_id=connector.ref.charger_id,
        connector=connector.ref.connector,
        state=connector.state,
        setpoint_kw=float(connector.setpoint_kw),
        session=None
        if session is None
        else SessionStatus(
            vehicle_max_power_kw=float(session.vehicle_max_power_kw),
            requested_power_kw=float(session.requested_power_kw),
            paused=session.paused,
            started_at=session.started_at,
        ),
    )


def present_setpoints(setpoints: Mapping[ConnectorRef, Decimal]) -> list[Setpoint]:
    return [
        Setpoint(charger_id=ref.charger_id, connector=ref.connector, setpoint_kw=float(kw))
        for ref, kw in setpoints.items()
    ]
