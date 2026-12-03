"""Power allocation: pure functions, no I/O, no framework imports.

Policy
------
1. Sessions on an unavailable charger, or requesting 0 kW, get 0 kW.
2. A charger cannot deliver less than its ``min_power_kw``, so a session
   either gets at least that or is paused (0 kW):
   - a session requesting less than the minimum is paused;
   - the others are admitted oldest first; one whose minimum no longer fits
     within its charger's ``max_power_kw`` or the grid capacity is paused.
   Older sessions therefore always win, and nobody is paused who could have
   fitted.
3. The rest is shared by max-min fair water-filling: all sessions rise
   together to a common level, each one stopping at its cap (its request, or
   the charger's max) and each charger stopping when its connectors together
   reach ``max_power_kw``. Freed power keeps flowing to the others.
"""

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import NamedTuple


class ConnectorRef(NamedTuple):
    """One connector of one charger: CP-1 connector 2 is ("CP-1", 2)."""

    charger_id: str
    connector: int


@dataclass(frozen=True, slots=True)
class ChargerLimits:
    max_power_kw: float
    min_power_kw: float = 0.0
    available: bool = True


@dataclass(frozen=True, slots=True)
class SessionDemand:
    ref: ConnectorRef
    requested_kw: float
    arrival: int
    """Monotonic arrival order; a higher value is a newer session."""

    @property
    def charger_id(self) -> str:
        return self.ref.charger_id


@dataclass(frozen=True, slots=True)
class Allocation:
    setpoints: dict[ConnectorRef, float]
    """kW per session; every session passed in has an entry."""
    paused: frozenset[ConnectorRef]
    """Sessions held at 0 kW because their charger's minimum power is above
    their request, or does not fit within the charger or the grid."""


def allocate(
    grid_capacity_kw: float,
    chargers: Mapping[str, ChargerLimits],
    sessions: Iterable[SessionDemand],
) -> Allocation:
    sessions = list(sessions)
    setpoints: dict[ConnectorRef, float] = {s.ref: 0.0 for s in sessions}

    active = [s for s in sessions if chargers[s.charger_id].available and s.requested_kw > 0]
    floor = {s.ref: chargers[s.charger_id].min_power_kw for s in active}
    cap = {s.ref: min(s.requested_kw, chargers[s.charger_id].max_power_kw) for s in active}

    below_minimum = {s.ref for s in active if cap[s.ref] < floor[s.ref]}
    candidates = [s for s in active if s.ref not in below_minimum]
    running, paused = _admit_oldest_first(grid_capacity_kw, chargers, candidates, floor)
    paused |= below_minimum

    # Per charger: the level at which its own max_power_kw binds. Lowering each
    # session's cap to that level turns the two-tier problem into one tier.
    by_charger: dict[str, list[SessionDemand]] = defaultdict(list)
    for s in running:
        by_charger[s.charger_id].append(s)
    for charger_id, group in by_charger.items():
        bounds = [(floor[s.ref], cap[s.ref]) for s in group]
        charger_level = _water_level(bounds, chargers[charger_id].max_power_kw)
        for s in group:
            cap[s.ref] = _fill(floor[s.ref], cap[s.ref], charger_level)

    bounds = [(floor[s.ref], cap[s.ref]) for s in running]
    grid_level = _water_level(bounds, grid_capacity_kw)
    for s in running:
        setpoints[s.ref] = _fill(floor[s.ref], cap[s.ref], grid_level)

    return Allocation(setpoints=setpoints, paused=frozenset(paused))


def _admit_oldest_first(
    grid_capacity_kw: float,
    chargers: Mapping[str, ChargerLimits],
    active: list[SessionDemand],
    floor: Mapping[ConnectorRef, float],
) -> tuple[list[SessionDemand], set[ConnectorRef]]:
    """Admit sessions oldest first while their floors still fit within their
    charger and the grid; pause the rest."""
    running: list[SessionDemand] = []
    paused: set[ConnectorRef] = set()
    charger_floor: dict[str, float] = defaultdict(float)
    grid_floor = 0.0

    for s in sorted(active, key=lambda s: s.arrival):
        need = floor[s.ref]
        fits_charger = charger_floor[s.charger_id] + need <= chargers[s.charger_id].max_power_kw
        fits_grid = grid_floor + need <= grid_capacity_kw
        if fits_charger and fits_grid:
            running.append(s)
            charger_floor[s.charger_id] += need
            grid_floor += need
        else:
            paused.add(s.ref)

    return running, paused


def _fill(floor: float, cap: float, level: float) -> float:
    return max(floor, min(level, cap))


def _water_level(bounds: list[tuple[float, float]], capacity: float) -> float:
    """The level L with sum(_fill(f, c, L)) == capacity, or +inf if every
    item can reach its cap. Requires sum of floors <= capacity."""
    if sum(c for _, c in bounds) <= capacity:
        return math.inf

    # Total as a function of L is piecewise linear with kinks at each floor
    # and cap: walk the kinks until the total crosses the capacity, then solve
    # the linear piece exactly.
    kinks = sorted({v for pair in bounds for v in pair})
    prev = kinks[0]
    if _total(bounds, prev) >= capacity:
        return prev
    for kink in kinks[1:]:
        if _total(bounds, kink) >= capacity:
            rising = sum(1 for f, c in bounds if f <= prev and c >= kink)
            return prev + (capacity - _total(bounds, prev)) / rising
        prev = kink
    raise AssertionError("unreachable: caps exceed capacity but no kink crosses it")


def _total(bounds: list[tuple[float, float]], level: float) -> float:
    return sum(_fill(f, c, level) for f, c in bounds)
