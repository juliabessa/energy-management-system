"""Domain state -> response bodies. Setpoints and totals are floored (see ems.units)."""

from decimal import Decimal

from ems.api.schemas import ChargerStatus, ConnectorStatus, SessionStatus, Setpoint, StationStatus
from ems.domain.station import ConnectorState, Station
from ems.units import floor_kw, floored_setpoints


def present_connector(station: Station, charger_id: str, connector: int) -> ConnectorStatus:
    charger = station.chargers[charger_id]
    session = charger.connectors[connector]
    setpoint_kw = float(floor_kw(station.setpoint(charger_id, connector)))
    return ConnectorStatus(
        charger_id=charger_id,
        connector=connector,
        state=ConnectorState.of(charger, connector, setpoint_kw),
        setpoint_kw=setpoint_kw,
        session=None
        if session is None
        else SessionStatus(
            vehicle_max_power_kw=session.vehicle_max_power_kw,
            requested_power_kw=session.requested_power_kw,
            paused=station.is_paused(charger_id, connector),
            started_at=session.started_at,
        ),
    )


def present_charger(station: Station, charger_id: str) -> ChargerStatus:
    charger = station.chargers[charger_id]
    return ChargerStatus(
        id=charger.id,
        status="available" if charger.available else "unavailable",
        max_power_kw=charger.max_power_kw,
        min_power_kw=charger.min_power_kw,
        allocated_kw=float(sum(_floored_setpoints(station, charger_id), Decimal(0))),
        connectors=[present_connector(station, charger.id, n) for n in sorted(charger.connectors)],
    )


def present_station(station: Station) -> StationStatus:
    allocated = sum(_floored_setpoints(station), Decimal(0))
    return StationStatus(
        grid_capacity_kw=station.grid_capacity_kw,
        allocated_kw=float(allocated),
        available_kw=float(Decimal(repr(station.grid_capacity_kw)) - allocated),
        chargers=[present_charger(station, cid) for cid in station.chargers],
    )


def present_setpoints(station: Station) -> list[Setpoint]:
    return to_setpoint_list(floored_setpoints(station))


def to_setpoint_list(setpoints: dict[tuple[str, int], float]) -> list[Setpoint]:
    return [Setpoint(charger_id=c, connector=n, setpoint_kw=kw) for (c, n), kw in setpoints.items()]


def _floored_setpoints(station: Station, charger_id: str | None = None):
    for c in station.chargers.values():
        if charger_id is None or c.id == charger_id:
            for n in c.connectors:
                yield floor_kw(station.setpoint(c.id, n))
