"""The station's live state. Every change recomputes the allocation before it
returns, so ``Station.allocation`` is always consistent with the state."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from ems.domain.allocator import (
    Allocation,
    ChargerLimits,
    ConnectorRef,
    SessionDemand,
    allocate,
)
from ems.domain.errors import (
    ChargerUnavailable,
    ConnectorOccupied,
    NoActiveSession,
    UnknownCharger,
    UnknownConnector,
)


class Availability(StrEnum):
    """A charger's operational status, as reported by the charger."""

    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"


class ConnectorState(StrEnum):
    AVAILABLE = "available"
    OCCUPIED = "occupied"
    """A vehicle is connected but gets 0 kW: it requests 0, or it is paused."""
    CHARGING = "charging"
    UNAVAILABLE = "unavailable"

    @classmethod
    def of(cls, charger_available: bool, has_session: bool, setpoint_kw: float) -> ConnectorState:
        """Pass the setpoint as published, so one that rounds down to 0 kW is
        reported as occupied, not charging."""
        if not charger_available:
            return cls.UNAVAILABLE
        if not has_session:
            return cls.AVAILABLE
        return cls.CHARGING if setpoint_kw > 0 else cls.OCCUPIED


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
    availability: Availability = Availability.AVAILABLE

    @property
    def available(self) -> bool:
        return self.availability is Availability.AVAILABLE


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

    def connect(self, ref: ConnectorRef, vehicle_max_power_kw: float) -> None:
        charger = self.charger(ref.charger_id)
        existing = self.session_at(ref)  # also checks that the connector exists
        if not charger.available:
            raise ChargerUnavailable(ref.charger_id)
        if existing is not None:
            raise ConnectorOccupied(ref)
        self._arrivals += 1
        charger.connectors[ref.connector] = Session(
            vehicle_max_power_kw=vehicle_max_power_kw,
            requested_power_kw=vehicle_max_power_kw,
            arrival=self._arrivals,
            started_at=datetime.now(UTC),
        )
        self._reallocate()

    def request_power(self, ref: ConnectorRef, requested_power_kw: float) -> None:
        """Requests above the vehicle's limit are capped to it; 0 means
        connected but not charging."""
        session = self._active_session(ref)
        session.requested_power_kw = min(requested_power_kw, session.vehicle_max_power_kw)
        self._reallocate()

    def disconnect(self, ref: ConnectorRef) -> None:
        self._active_session(ref)
        self.chargers[ref.charger_id].connectors[ref.connector] = None
        self._reallocate()

    def set_availability(self, charger_id: str, availability: Availability) -> None:
        """An unavailable charger keeps its sessions but gets 0 kW."""
        self.charger(charger_id).availability = availability
        self._reallocate()

    def set_grid_capacity(self, grid_capacity_kw: float) -> None:
        self.grid_capacity_kw = grid_capacity_kw
        self._reallocate()

    # ---- queries ----

    def charger(self, charger_id: str) -> Charger:
        try:
            return self.chargers[charger_id]
        except KeyError:
            raise UnknownCharger(charger_id) from None

    def connector_refs(self, charger_id: str | None = None) -> Iterator[ConnectorRef]:
        """Every connector (or every connector of one charger), in charger then
        connector order."""
        chargers = self.chargers.values() if charger_id is None else [self.charger(charger_id)]
        for c in chargers:
            for n in sorted(c.connectors):
                yield ConnectorRef(c.id, n)

    def session_at(self, ref: ConnectorRef) -> Session | None:
        charger = self.charger(ref.charger_id)
        if ref.connector not in charger.connectors:
            raise UnknownConnector(ref.charger_id, ref.connector)
        return charger.connectors[ref.connector]

    def setpoint(self, ref: ConnectorRef) -> float:
        return self.allocation.setpoints.get(ref, 0.0)

    def is_paused(self, ref: ConnectorRef) -> bool:
        return ref in self.allocation.paused

    # ---- internals ----

    def _active_session(self, ref: ConnectorRef) -> Session:
        session = self.session_at(ref)
        if session is None:
            raise NoActiveSession(ref)
        return session

    def _reallocate(self) -> None:
        limits = {
            c.id: ChargerLimits(c.max_power_kw, c.min_power_kw, c.available)
            for c in self.chargers.values()
        }
        demands = [
            SessionDemand(ConnectorRef(c.id, n), s.requested_power_kw, s.arrival)
            for c in self.chargers.values()
            for n, s in c.connectors.items()
            if s is not None
        ]
        self.allocation = allocate(self.grid_capacity_kw, limits, demands)
