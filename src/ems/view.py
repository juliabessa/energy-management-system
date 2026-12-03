"""Station view: the Station as chargers and operators see it.

Every Setpoint is rounded *down* to 0.01 kW, so published values never add up
to more than the grid or a charger can deliver; each Connector's state is
judged from that rounded value; and the totals are sums of the rounded values.
REST responses and the setpoint stream both read from here, so they always
agree. Values are Decimal so totals are exact; convert to float only for JSON.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_FLOOR, Decimal
from enum import StrEnum

from ems.domain.allocator import Allocation, ConnectorRef
from ems.domain.errors import UnknownCharger, UnknownConnector
from ems.domain.station import Availability, Charger, Station

_CENT = Decimal("0.01")


class ConnectorState(StrEnum):
    AVAILABLE = "available"
    OCCUPIED = "occupied"
    """A vehicle is connected but its published Setpoint is 0: it requests 0 kW, or
    it is paused."""
    CHARGING = "charging"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class SessionView:
    vehicle_max_power_kw: Decimal
    requested_power_kw: Decimal
    paused: bool
    started_at: datetime


@dataclass(frozen=True, slots=True)
class ConnectorView:
    ref: ConnectorRef
    state: ConnectorState
    setpoint_kw: Decimal
    session: SessionView | None


@dataclass(frozen=True, slots=True)
class ChargerView:
    id: str
    availability: Availability
    max_power_kw: Decimal
    min_power_kw: Decimal
    allocated_kw: Decimal
    connectors: tuple[ConnectorView, ...]
    """In connector order."""


@dataclass(frozen=True, slots=True)
class StationView:
    grid_capacity_kw: Decimal
    allocated_kw: Decimal
    available_kw: Decimal
    """Grid capacity not yet allocated."""
    chargers: tuple[ChargerView, ...]
    """In configuration order."""

    @classmethod
    def of(cls, station: Station) -> StationView:
        chargers = tuple(
            _charger_view(charger, station.allocation) for charger in station.chargers.values()
        )
        grid = _exact(station.grid_capacity_kw)
        allocated = sum((charger.allocated_kw for charger in chargers), Decimal(0))
        return cls(grid, allocated, grid - allocated, chargers)

    def charger(self, charger_id: str) -> ChargerView:
        for charger in self.chargers:
            if charger.id == charger_id:
                return charger
        raise UnknownCharger(charger_id)

    def connector(self, ref: ConnectorRef) -> ConnectorView:
        for connector in self.charger(ref.charger_id).connectors:
            if connector.ref == ref:
                return connector
        raise UnknownConnector(ref.charger_id, ref.connector)

    def setpoints(self) -> dict[ConnectorRef, Decimal]:
        """Every Connector's Setpoint, in charger then connector order."""
        return {
            connector.ref: connector.setpoint_kw
            for charger in self.chargers
            for connector in charger.connectors
        }


def _charger_view(charger: Charger, allocation: Allocation) -> ChargerView:
    connectors = tuple(
        _connector_view(charger, number, allocation) for number in sorted(charger.connectors)
    )
    return ChargerView(
        id=charger.id,
        availability=charger.availability,
        max_power_kw=_exact(charger.max_power_kw),
        min_power_kw=_exact(charger.min_power_kw),
        allocated_kw=sum((connector.setpoint_kw for connector in connectors), Decimal(0)),
        connectors=connectors,
    )


def _connector_view(charger: Charger, connector: int, allocation: Allocation) -> ConnectorView:
    ref = ConnectorRef(charger.id, connector)
    session = charger.connectors[connector]
    setpoint = _floor(allocation.setpoints.get(ref, 0.0))

    if not charger.available:
        state = ConnectorState.UNAVAILABLE
    elif session is None:
        state = ConnectorState.AVAILABLE
    elif setpoint > 0:
        state = ConnectorState.CHARGING
    else:
        state = ConnectorState.OCCUPIED

    return ConnectorView(
        ref=ref,
        state=state,
        setpoint_kw=setpoint,
        session=None
        if session is None
        else SessionView(
            vehicle_max_power_kw=_exact(session.vehicle_max_power_kw),
            requested_power_kw=_exact(session.requested_power_kw),
            paused=ref in allocation.paused,
            started_at=session.started_at,
        ),
    )


def _exact(kw: float) -> Decimal:
    """The decimal a float prints as: 0.29, not 0.28999999999999998."""
    return Decimal(repr(kw))


def _floor(kw: float) -> Decimal:
    return _exact(kw).quantize(_CENT, rounding=ROUND_FLOOR)
