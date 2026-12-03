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
    # Example used in the comments below: a 500 kW grid; CP-1 (300 kW max) with
    # sessions A and B, and CP-2 (300 kW max) with session C, all requesting 300 kW.

    # Step 1: every session starts at 0 kW. Only the ones that end up running
    # get more, so the result always has an entry for every session.
    sessions = list(sessions)
    setpoints: dict[ConnectorRef, float] = {session.ref: 0.0 for session in sessions}

    # Step 2: drop sessions that can't take any power: their charger is
    # unavailable, or they are requesting 0 kW. They stay at 0 kW.
    active = [
        session
        for session in sessions
        if chargers[session.charger_id].available and session.requested_kw > 0
    ]

    # Step 3: the range each session may be given.
    #   floor: the charger's minimum power; below that it can't deliver at all.
    #   cap:   the session's request, but never more than its charger's max.
    # In the example: floor 0 and cap 300 for A, B and C.
    floor = {session.ref: chargers[session.charger_id].min_power_kw for session in active}
    cap = {
        session.ref: min(session.requested_kw, chargers[session.charger_id].max_power_kw)
        for session in active
    }

    # Step 4: decide who runs and who is paused.
    #   - A session requesting less than its charger's minimum (cap < floor)
    #     can't be served at all, so it is paused.
    #   - The others are admitted oldest first, as long as their minimum still
    #     fits within their charger and the grid. A newer session that doesn't
    #     fit is paused, so an older one is never cut off by a newcomer.
    below_minimum = {session.ref for session in active if cap[session.ref] < floor[session.ref]}
    candidates = [session for session in active if session.ref not in below_minimum]
    running, paused = _admit_oldest_first(grid_capacity_kw, chargers, candidates, floor)
    paused |= below_minimum

    # From here on there are two limits to respect at once:
    #   - each charger: its sessions together can't exceed its max_power_kw;
    #   - the grid: all sessions together can't exceed grid_capacity_kw.
    # Both are solved by "water-filling": raise one shared level, and every
    # session gets that level, clamped between its floor and its cap. Steps 5
    # and 6 do it once per charger and then once for the grid.

    # Step 5: each charger on its own, as if the grid were unlimited.
    # Find the level at which the charger is full, and lower each of its
    # sessions' caps to that level. No power is lost by doing this: the grid
    # can only push levels further down, never up. And from now on the caps
    # alone guarantee that no charger goes over its max, so only the grid limit
    # is left to handle.
    # In the example: CP-1 is full when A and B get 150 each, so their caps
    # become 150. CP-2 has only C, so C's cap stays at 300.
    by_charger: dict[str, list[SessionDemand]] = defaultdict(list)
    for session in running:
        by_charger[session.charger_id].append(session)
    for charger_id, group in by_charger.items():
        bounds = [(floor[session.ref], cap[session.ref]) for session in group]
        charger_level = _water_level(bounds, chargers[charger_id].max_power_kw)
        for session in group:
            cap[session.ref] = _fill(floor[session.ref], cap[session.ref], charger_level)

    # Step 6: one water-filling across all running sessions against the grid.
    # Sessions whose (lowered) cap is below the grid level stop at their cap;
    # the power they leave goes to the others, raising the level for them.
    # In the example: an even split would be 500 / 3 = 166.67, but A and B stop
    # at their cap of 150, so C gets the remaining 200. With a 400 kW grid
    # instead, the level would be 400 / 3 = 133.33, below every cap, so all
    # three would get 133.33.
    bounds = [(floor[session.ref], cap[session.ref]) for session in running]
    grid_level = _water_level(bounds, grid_capacity_kw)
    for session in running:
        setpoints[session.ref] = _fill(floor[session.ref], cap[session.ref], grid_level)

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

    for session in sorted(active, key=lambda demand: demand.arrival):
        need = floor[session.ref]
        charger_max = chargers[session.charger_id].max_power_kw
        fits_charger = charger_floor[session.charger_id] + need <= charger_max
        fits_grid = grid_floor + need <= grid_capacity_kw
        if fits_charger and fits_grid:
            running.append(session)
            charger_floor[session.charger_id] += need
            grid_floor += need
        else:
            paused.add(session.ref)

    return running, paused


def _fill(floor: float, cap: float, level: float) -> float:
    return max(floor, min(level, cap))


def _water_level(bounds: list[tuple[float, float]], capacity: float) -> float:
    """The level with sum(_fill(floor, cap, level)) == capacity, or +inf if every
    item can reach its cap. Requires sum of floors <= capacity."""
    if sum(cap for _, cap in bounds) <= capacity:
        return math.inf

    # Total as a function of L is piecewise linear with kinks at each floor
    # and cap: walk the kinks until the total crosses the capacity, then solve
    # the linear piece exactly.
    kinks = sorted({value for pair in bounds for value in pair})
    prev = kinks[0]
    if _total(bounds, prev) >= capacity:
        return prev
    for kink in kinks[1:]:
        if _total(bounds, kink) >= capacity:
            rising = sum(1 for floor, cap in bounds if floor <= prev and cap >= kink)
            return prev + (capacity - _total(bounds, prev)) / rising
        prev = kink
    raise AssertionError("unreachable: caps exceed capacity but no kink crosses it")


def _total(bounds: list[tuple[float, float]], level: float) -> float:
    return sum(_fill(floor, cap, level) for floor, cap in bounds)
