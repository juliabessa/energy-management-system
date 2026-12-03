"""Published power values: setpoints are rounded *down* to 0.01 kW so the
values clients see never add up to more than the grid or a charger can deliver."""

from decimal import ROUND_FLOOR, Decimal

from ems.domain.allocator import ConnectorRef
from ems.domain.station import Station

_CENT = Decimal("0.01")


def exact_kw(value: float) -> Decimal:
    """The decimal a float prints as: 0.29, not 0.28999999999999998."""
    return Decimal(repr(value))


def floor_kw(value: float) -> Decimal:
    """Round down to 0.01 kW."""
    return exact_kw(value).quantize(_CENT, rounding=ROUND_FLOOR)


def published_setpoint(station: Station, ref: ConnectorRef) -> Decimal:
    return floor_kw(station.setpoint(ref))


def published_setpoints(
    station: Station, charger_id: str | None = None
) -> dict[ConnectorRef, Decimal]:
    """The published setpoint of every connector (or of one charger's), in
    charger then connector order."""
    return {ref: published_setpoint(station, ref) for ref in station.connector_refs(charger_id)}
