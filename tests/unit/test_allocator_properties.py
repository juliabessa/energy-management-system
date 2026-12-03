"""Property tests: invariants that must hold for any station and any sessions."""

import random

from hypothesis import given
from hypothesis import strategies as st

from ems.domain.allocator import ChargerLimits, ConnectorRef, SessionDemand, allocate

EPS = 1e-6

kw = st.floats(min_value=0, max_value=1000, allow_nan=False, allow_infinity=False)


@st.composite
def scenarios(draw):
    n_chargers = draw(st.integers(1, 4))
    chargers = {}
    connectors = []
    for i in range(n_chargers):
        max_kw = draw(st.floats(0, 400))
        min_kw = draw(st.floats(0, min(max_kw, 50)))
        chargers[f"CP-{i}"] = ChargerLimits(max_kw, min_kw, available=draw(st.booleans()))
        connectors += [(f"CP-{i}", n) for n in range(1, draw(st.integers(1, 3)) + 1)]

    plugged = draw(st.lists(st.sampled_from(connectors), unique=True))
    arrivals = draw(st.permutations(range(len(plugged))))
    sessions = [
        SessionDemand(ConnectorRef(cp, n), requested_kw=draw(kw), arrival=a)
        for (cp, n), a in zip(plugged, arrivals, strict=True)
    ]
    return draw(kw), chargers, sessions


def _limits(chargers, sessions):
    floor = {s.ref: chargers[s.charger_id].min_power_kw for s in sessions}
    cap = {s.ref: min(s.requested_kw, chargers[s.charger_id].max_power_kw) for s in sessions}
    return floor, cap


@given(scenarios())
def test_never_exceeds_grid_charger_or_request(scenario):
    grid, chargers, sessions = scenario

    result = allocate(grid, chargers, sessions).setpoints

    assert sum(result.values()) <= grid + EPS
    for cp, limits in chargers.items():
        assert sum(v for (c, _), v in result.items() if c == cp) <= limits.max_power_kw + EPS
    for s in sessions:
        assert 0 <= result[s.ref] <= s.requested_kw + EPS


@given(scenarios())
def test_a_session_is_either_off_or_at_least_at_its_chargers_minimum(scenario):
    grid, chargers, sessions = scenario
    floor, _ = _limits(chargers, sessions)

    result = allocate(grid, chargers, sessions).setpoints

    for s in sessions:
        assert result[s.ref] == 0 or result[s.ref] >= floor[s.ref] - EPS


@given(scenarios())
def test_a_request_below_the_chargers_minimum_is_paused(scenario):
    grid, chargers, sessions = scenario

    result = allocate(grid, chargers, sessions)

    for s in sessions:
        limits = chargers[s.charger_id]
        if limits.available and 0 < s.requested_kw < limits.min_power_kw:
            assert s.ref in result.paused


@given(scenarios())
def test_unavailable_chargers_and_paused_sessions_get_nothing(scenario):
    grid, chargers, sessions = scenario

    result = allocate(grid, chargers, sessions)

    for s in sessions:
        if not chargers[s.charger_id].available or s.ref in result.paused:
            assert result.setpoints[s.ref] == 0


@given(scenarios())
def test_a_paused_session_could_not_have_fitted(scenario):
    """A paused session either requests less than its charger's minimum, or
    un-pausing it would break its charger's or the grid's minimum-power budget,
    so nobody is paused needlessly."""
    grid, chargers, sessions = scenario
    floor, cap = _limits(chargers, sessions)

    result = allocate(grid, chargers, sessions)

    running = [
        s
        for s in sessions
        if chargers[s.charger_id].available and s.requested_kw > 0 and s.ref not in result.paused
    ]
    grid_floor = sum(floor[s.ref] for s in running)
    for s in sessions:
        if s.ref not in result.paused or cap[s.ref] < floor[s.ref]:
            continue
        charger_floor = sum(floor[r.ref] for r in running if r.charger_id == s.charger_id)
        fits_charger = charger_floor + floor[s.ref] <= chargers[s.charger_id].max_power_kw
        fits_grid = grid_floor + floor[s.ref] <= grid
        assert not (fits_charger and fits_grid)


@given(scenarios())
def test_no_power_is_left_idle_while_a_running_session_wants_more(scenario):
    grid, chargers, sessions = scenario
    _, cap = _limits(chargers, sessions)

    result = allocate(grid, chargers, sessions)
    sp = result.setpoints

    grid_spare = grid - sum(sp.values()) > EPS
    for s in sessions:
        running = chargers[s.charger_id].available and s.requested_kw > 0
        if not running or s.ref in result.paused:
            continue
        charger_used = sum(v for (c, _), v in sp.items() if c == s.charger_id)
        charger_spare = chargers[s.charger_id].max_power_kw - charger_used > EPS
        wants_more = cap[s.ref] - sp[s.ref] > EPS
        assert not (wants_more and grid_spare and charger_spare)


@given(scenarios())
def test_unconstrained_sessions_get_equal_shares(scenario):
    """Sessions held back only by the grid (not by their cap, their charger's
    limit or their floor) are all at the same level."""
    grid, chargers, sessions = scenario
    floor, cap = _limits(chargers, sessions)

    result = allocate(grid, chargers, sessions)
    sp = result.setpoints

    levels = []
    for s in sessions:
        if sp[s.ref] == 0:
            continue
        charger_used = sum(v for (c, _), v in sp.items() if c == s.charger_id)
        charger_full = chargers[s.charger_id].max_power_kw - charger_used <= EPS
        at_cap = cap[s.ref] - sp[s.ref] <= EPS
        at_floor = sp[s.ref] - floor[s.ref] <= EPS
        if not (charger_full or at_cap or at_floor):
            levels.append(sp[s.ref])

    assert max(levels, default=0) - min(levels, default=0) <= EPS


@given(scenarios(), st.randoms())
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
