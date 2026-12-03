"""Domain state -> response bodies. This is where setpoints are floored."""

from decimal import ROUND_FLOOR, Decimal

from ems.api.schemas import ChargerStatus, ConnectorStatus, SessionStatus, Setpoint, StationStatus
from ems.domain.station import Station

_CENT = Decimal("0.01")


def floor_kw(value: float) -> Decimal:
    """Round down to 0.01 kW. Goes through repr() so a float that prints as
    0.29 floors to 0.29, not 0.28."""
    return Decimal(repr(value)).quantize(_CENT, rounding=ROUND_FLOOR)


def present_connector(station: Station, charger_id: str, connector: int) -> ConnectorStatus:
    session = station.chargers[charger_id].connectors[connector]
    return ConnectorStatus(
        charger_id=charger_id,
        connector=connector,
        state=station.connector_state(charger_id, connector),
        setpoint_kw=float(floor_kw(station.setpoint(charger_id, connector))),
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
    return [
        Setpoint(
            charger_id=c.id,
            connector=n,
            setpoint_kw=float(floor_kw(station.setpoint(c.id, n))),
        )
        for c in station.chargers.values()
        for n in sorted(c.connectors)
    ]


def _floored_setpoints(station: Station, charger_id: str | None = None):
    for c in station.chargers.values():
        if charger_id is None or c.id == charger_id:
            for n in c.connectors:
                yield floor_kw(station.setpoint(c.id, n))
