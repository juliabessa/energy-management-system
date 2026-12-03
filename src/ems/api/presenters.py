"""Domain state -> response bodies. Setpoints and totals are floored (see ems.units)."""

from collections.abc import Mapping
from decimal import Decimal

from ems.api.schemas import ChargerStatus, ConnectorStatus, SessionStatus, Setpoint, StationStatus
from ems.domain.allocator import ConnectorRef
from ems.domain.station import ConnectorState, Station
from ems.units import exact_kw, published_setpoint, published_setpoints


def present_connector(station: Station, ref: ConnectorRef) -> ConnectorStatus:
    session = station.session_at(ref)
    setpoint_kw = float(published_setpoint(station, ref))
    return ConnectorStatus(
        charger_id=ref.charger_id,
        connector=ref.connector,
        state=ConnectorState.of(
            station.charger(ref.charger_id).available, session is not None, setpoint_kw
        ),
        setpoint_kw=setpoint_kw,
        session=None
        if session is None
        else SessionStatus(
            vehicle_max_power_kw=session.vehicle_max_power_kw,
            requested_power_kw=session.requested_power_kw,
            paused=station.is_paused(ref),
            started_at=session.started_at,
        ),
    )


def present_charger(station: Station, charger_id: str) -> ChargerStatus:
    charger = station.charger(charger_id)
    setpoints = published_setpoints(station, charger_id)
    return ChargerStatus(
        id=charger.id,
        status=charger.availability,
        max_power_kw=charger.max_power_kw,
        min_power_kw=charger.min_power_kw,
        allocated_kw=float(sum(setpoints.values(), Decimal(0))),
        connectors=[present_connector(station, ref) for ref in setpoints],
    )


def present_station(station: Station) -> StationStatus:
    allocated = sum(published_setpoints(station).values(), Decimal(0))
    return StationStatus(
        grid_capacity_kw=station.grid_capacity_kw,
        allocated_kw=float(allocated),
        available_kw=float(exact_kw(station.grid_capacity_kw) - allocated),
        chargers=[present_charger(station, charger_id) for charger_id in station.chargers],
    )


def present_setpoints(station: Station) -> list[Setpoint]:
    return to_setpoint_list(published_setpoints(station))


def to_setpoint_list(setpoints: Mapping[ConnectorRef, Decimal]) -> list[Setpoint]:
    return [
        Setpoint(charger_id=ref.charger_id, connector=ref.connector, setpoint_kw=float(kw))
        for ref, kw in setpoints.items()
    ]
