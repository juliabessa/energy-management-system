"""Property tests: invariants that must hold for any station and any sessions."""

import random

from hypothesis import given
from hypothesis import strategies as st

from ems.domain.allocator import ChargerLimits, ConnectorRef, SessionDemand, allocate

EPS = 1e-6

kw = st.floats(min_value=0, max_value=1000, allow_nan=False, allow_infinity=False)


# Real charger types as (max kW, min kW). AC minimums are 6 A on one or three phases.
CHARGER_TYPES = [
    (7.4, 1.4),  # AC, single phase
    (11, 4.1),  # AC, three phase
    (22, 4.1),  # AC, three phase
    (50, 5),  # DC
    (150, 10),  # DC
    (350, 20),  # DC
]


def _draw_sessions(draw, connectors, requested_kw, min_plugged=0):
    plugged = draw(st.lists(st.sampled_from(connectors), min_size=min_plugged, unique=True))
    arrivals = draw(st.permutations(range(len(plugged))))
    return [
        SessionDemand(ConnectorRef(cp, number), requested_kw=draw(requested_kw), arrival=arrival)
        for (cp, number), arrival in zip(plugged, arrivals, strict=True)
    ]


@st.composite
def small_stations(draw):
    """1-4 chargers with arbitrary limits, 1-3 connectors each."""
    n_chargers = draw(st.integers(1, 4))
    chargers = {}
    connectors = []
    for index in range(n_chargers):
        max_kw = draw(st.floats(0, 400))
        min_kw = draw(st.floats(0, min(max_kw, 50)))
        chargers[f"CP-{index}"] = ChargerLimits(max_kw, min_kw, available=draw(st.booleans()))
        connectors += [(f"CP-{index}", number) for number in range(1, draw(st.integers(1, 3)) + 1)]

    return draw(kw), chargers, _draw_sessions(draw, connectors, kw)


@st.composite
def mixed_twenty_charger_stations(draw):
    """20 chargers of real AC and DC types, 1-4 connectors each: up to 80 sessions."""
    chargers = {}
    connectors = []
    for index in range(20):
        max_kw, min_kw = draw(st.sampled_from(CHARGER_TYPES))
        available = draw(st.integers(1, 10)) > 1  # about 1 charger in 10 out of service
        chargers[f"CP-{index}"] = ChargerLimits(max_kw, min_kw, available)
        connectors += [(f"CP-{index}", number) for number in range(1, draw(st.integers(1, 4)) + 1)]

    grid = draw(st.floats(0, 5000))
    vehicle_kw = st.floats(0, 400)  # from small AC cars to the fastest DC ones
    # A busy station: at least half the connectors have a car plugged in.
    sessions = _draw_sessions(draw, connectors, vehicle_kw, min_plugged=len(connectors) // 2)
    return grid, chargers, sessions


stations = st.one_of(small_stations(), mixed_twenty_charger_stations())


def _limits(chargers, sessions):
    floor = {session.ref: chargers[session.charger_id].min_power_kw for session in sessions}
    cap = {
        session.ref: min(session.requested_kw, chargers[session.charger_id].max_power_kw)
        for session in sessions
    }
    return floor, cap


@given(stations)
def test_never_exceeds_grid_charger_or_request(scenario):
    grid, chargers, sessions = scenario

    result = allocate(grid, chargers, sessions).setpoints

    assert sum(result.values()) <= grid + EPS
    for cp, limits in chargers.items():
        assert (
            sum(power for (charger_id, _), power in result.items() if charger_id == cp)
            <= limits.max_power_kw + EPS
        )
    for session in sessions:
        assert 0 <= result[session.ref] <= session.requested_kw + EPS


@given(stations)
def test_a_session_is_either_off_or_at_least_at_its_chargers_minimum(scenario):
    grid, chargers, sessions = scenario
    floor, _ = _limits(chargers, sessions)

    result = allocate(grid, chargers, sessions).setpoints

    for session in sessions:
        assert result[session.ref] == 0 or result[session.ref] >= floor[session.ref] - EPS


@given(stations)
def test_a_request_below_the_chargers_minimum_is_paused(scenario):
    grid, chargers, sessions = scenario

    result = allocate(grid, chargers, sessions)

    for session in sessions:
        limits = chargers[session.charger_id]
        if limits.available and 0 < session.requested_kw < limits.min_power_kw:
            assert session.ref in result.paused


@given(stations)
def test_unavailable_chargers_and_paused_sessions_get_nothing(scenario):
    grid, chargers, sessions = scenario

    result = allocate(grid, chargers, sessions)

    for session in sessions:
        if not chargers[session.charger_id].available or session.ref in result.paused:
            assert result.setpoints[session.ref] == 0


@given(stations)
def test_a_paused_session_could_not_have_fitted(scenario):
    """A paused session either requests less than its charger's minimum, or
    un-pausing it would break its charger's or the grid's minimum-power budget,
    so nobody is paused needlessly."""
    grid, chargers, sessions = scenario
    floor, cap = _limits(chargers, sessions)

    result = allocate(grid, chargers, sessions)

    running = [
        session
        for session in sessions
        if chargers[session.charger_id].available
        and session.requested_kw > 0
        and session.ref not in result.paused
    ]
    grid_floor = sum(floor[session.ref] for session in running)
    for session in sessions:
        if session.ref not in result.paused or cap[session.ref] < floor[session.ref]:
            continue
        charger_floor = sum(
            floor[other.ref] for other in running if other.charger_id == session.charger_id
        )
        fits_charger = (
            charger_floor + floor[session.ref] <= chargers[session.charger_id].max_power_kw
        )
        fits_grid = grid_floor + floor[session.ref] <= grid
        assert not (fits_charger and fits_grid)


@given(stations)
def test_no_power_is_left_idle_while_a_running_session_wants_more(scenario):
    grid, chargers, sessions = scenario
    _, cap = _limits(chargers, sessions)

    result = allocate(grid, chargers, sessions)
    sp = result.setpoints

    grid_spare = grid - sum(sp.values()) > EPS
    for session in sessions:
        running = chargers[session.charger_id].available and session.requested_kw > 0
        if not running or session.ref in result.paused:
            continue
        charger_used = sum(
            kw for (charger_id, _), kw in sp.items() if charger_id == session.charger_id
        )
        charger_spare = chargers[session.charger_id].max_power_kw - charger_used > EPS
        wants_more = cap[session.ref] - sp[session.ref] > EPS
        assert not (wants_more and grid_spare and charger_spare)


@given(stations)
def test_unconstrained_sessions_get_equal_shares(scenario):
    """Sessions held back only by the grid (not by their cap, their charger's
    limit or their floor) are all at the same level."""
    grid, chargers, sessions = scenario
    floor, cap = _limits(chargers, sessions)

    result = allocate(grid, chargers, sessions)
    sp = result.setpoints

    levels = []
    for session in sessions:
        if sp[session.ref] == 0:
            continue
        charger_used = sum(
            kw for (charger_id, _), kw in sp.items() if charger_id == session.charger_id
        )
        charger_full = chargers[session.charger_id].max_power_kw - charger_used <= EPS
        at_cap = cap[session.ref] - sp[session.ref] <= EPS
        at_floor = sp[session.ref] - floor[session.ref] <= EPS
        if not (charger_full or at_cap or at_floor):
            levels.append(sp[session.ref])

    assert max(levels, default=0) - min(levels, default=0) <= EPS


@given(stations, st.randoms())
def test_input_order_does_not_matter(scenario, rnd: random.Random):
    grid, chargers, sessions = scenario
    shuffled = sessions[:]
    rnd.shuffle(shuffled)

    original = allocate(grid, chargers, sessions)
    reordered = allocate(grid, chargers, shuffled)

    # Summation order can differ, so compare setpoints with a tolerance.
    assert reordered.paused == original.paused
    for key, value in original.setpoints.items():
        assert abs(reordered.setpoints[key] - value) <= EPS
