"""The station's live state. Every change recomputes the allocation before it
returns, so ``Station.allocation`` is always consistent with the state."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from ems.domain.allocator import Allocation, ChargerLimits, SessionDemand, allocate
from ems.domain.errors import (
    ChargerUnavailable,
    ConnectorOccupied,
    NoActiveSession,
    UnknownCharger,
    UnknownConnector,
)


class ConnectorState(StrEnum):
    AVAILABLE = "available"
    OCCUPIED = "occupied"
    """A vehicle is connected but gets 0 kW: it requests 0, or it is paused."""
    CHARGING = "charging"
    UNAVAILABLE = "unavailable"


@dataclass
class Session:
    vehicle_max_power_kw: float
    requested_power_kw: float
    arrival: int
    started_at: datetime


@dataclass
class Charger:
    id: str
    max_power_kw: float
    min_power_kw: float
    connectors: dict[int, Session | None]
    """Connector number (1..n) -> its active session, if any."""
    available: bool = True


@dataclass
class Station:
    grid_capacity_kw: float
    chargers: dict[str, Charger]
    allocation: Allocation = field(init=False)
    _arrivals: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        self._reallocate()

    @classmethod
    def create(cls, grid_capacity_kw: float, chargers: Iterable[Charger]) -> Station:
        return cls(grid_capacity_kw, {c.id: c for c in chargers})

    # ---- events ----

    def connect(self, charger_id: str, connector: int, vehicle_max_power_kw: float) -> None:
        charger = self._charger(charger_id)
        self._check_connector(charger, connector)
        if not charger.available:
            raise ChargerUnavailable(charger_id)
        if charger.connectors[connector] is not None:
            raise ConnectorOccupied(charger_id, connector)
        self._arrivals += 1
        charger.connectors[connector] = Session(
            vehicle_max_power_kw=vehicle_max_power_kw,
            requested_power_kw=vehicle_max_power_kw,
            arrival=self._arrivals,
            started_at=datetime.now(UTC),
        )
        self._reallocate()

    def request_power(self, charger_id: str, connector: int, requested_power_kw: float) -> None:
        """Requests above the vehicle's limit are capped to it; 0 means
        connected but not charging."""
        session = self._session(charger_id, connector)
        session.requested_power_kw = min(requested_power_kw, session.vehicle_max_power_kw)
        self._reallocate()

    def disconnect(self, charger_id: str, connector: int) -> None:
        self._session(charger_id, connector)
        self.chargers[charger_id].connectors[connector] = None
        self._reallocate()

    def set_charger_available(self, charger_id: str, available: bool) -> None:
        """An unavailable charger keeps its sessions but gets 0 kW."""
        self._charger(charger_id).available = available
        self._reallocate()

    def set_grid_capacity(self, grid_capacity_kw: float) -> None:
        self.grid_capacity_kw = grid_capacity_kw
        self._reallocate()

    # ---- queries ----

    def setpoint(self, charger_id: str, connector: int) -> float:
        return self.allocation.setpoints.get((charger_id, connector), 0.0)

    def is_paused(self, charger_id: str, connector: int) -> bool:
        return (charger_id, connector) in self.allocation.paused

    def connector_state(self, charger_id: str, connector: int) -> ConnectorState:
        charger = self._charger(charger_id)
        self._check_connector(charger, connector)
        if not charger.available:
            return ConnectorState.UNAVAILABLE
        if charger.connectors[connector] is None:
            return ConnectorState.AVAILABLE
        if self.setpoint(charger_id, connector) > 0:
            return ConnectorState.CHARGING
        return ConnectorState.OCCUPIED

    # ---- internals ----

    def _charger(self, charger_id: str) -> Charger:
        try:
            return self.chargers[charger_id]
        except KeyError:
            raise UnknownCharger(charger_id) from None

    def _check_connector(self, charger: Charger, connector: int) -> None:
        if connector not in charger.connectors:
            raise UnknownConnector(charger.id, connector)

    def _session(self, charger_id: str, connector: int) -> Session:
        charger = self._charger(charger_id)
        self._check_connector(charger, connector)
        session = charger.connectors[connector]
        if session is None:
            raise NoActiveSession(charger_id, connector)
        return session

    def _reallocate(self) -> None:
        limits = {
            c.id: ChargerLimits(c.max_power_kw, c.min_power_kw, c.available)
            for c in self.chargers.values()
        }
        demands = [
            SessionDemand(c.id, n, s.requested_power_kw, s.arrival)
            for c in self.chargers.values()
            for n, s in c.connectors.items()
            if s is not None
        ]
        self.allocation = allocate(self.grid_capacity_kw, limits, demands)
