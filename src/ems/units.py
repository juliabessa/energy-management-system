"""Published power values: setpoints are rounded *down* to 0.01 kW so the
values clients see never add up to more than the grid or a charger can deliver."""

from decimal import ROUND_FLOOR, Decimal

from ems.domain.allocator import SessionKey
from ems.domain.station import Station

_CENT = Decimal("0.01")


def floor_kw(value: float) -> Decimal:
    """Round down to 0.01 kW. Goes through repr() so a float that prints as
    0.29 floors to 0.29, not 0.28."""
    return Decimal(repr(value)).quantize(_CENT, rounding=ROUND_FLOOR)


def floored_setpoints(station: Station) -> dict[SessionKey, float]:
    """The published setpoint of every connector, in charger then connector order."""
    return {
        (c.id, n): float(floor_kw(station.setpoint(c.id, n)))
        for c in station.chargers.values()
        for n in sorted(c.connectors)
    }
