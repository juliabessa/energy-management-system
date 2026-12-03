import pytest

from ems.domain.allocator import ChargerLimits, ConnectorRef, SessionDemand, allocate

# The brief's example station: 400 kW grid, 2 x 300 kW chargers, 2 connectors each.
GRID = 400.0
STATION = {
    "CP-1": ChargerLimits(max_power_kw=300),
    "CP-2": ChargerLimits(max_power_kw=300),
}


def session(charger: str, connector: int, requested: float, arrival: int) -> SessionDemand:
    return SessionDemand(ConnectorRef(charger, connector), requested_kw=requested, arrival=arrival)


def setpoints(grid, chargers, *sessions):
    return allocate(grid, chargers, sessions).setpoints


class TestBriefScenarios:
    def test_single_vehicle_takes_all_it_can(self):
        # Charger max (300) is lower than the grid (400), so the charger caps it.
        result = setpoints(GRID, STATION, session("CP-1", 1, 350, arrival=1))

        assert result == {("CP-1", 1): 300}

    def test_second_vehicle_shares_the_grid(self):
        result = setpoints(
            GRID,
            STATION,
            session("CP-1", 1, 300, arrival=1),
            session("CP-2", 1, 300, arrival=2),
        )

        assert result == {("CP-1", 1): 200, ("CP-2", 1): 200}

    def test_after_first_vehicle_leaves_second_takes_all_it_wants(self):
        result = setpoints(GRID, STATION, session("CP-2", 1, 300, arrival=2))

        assert result == {("CP-2", 1): 300}


class TestSharing:
    def test_connectors_on_one_charger_share_its_power(self):
        result = setpoints(
            GRID,
            STATION,
            session("CP-1", 1, 300, arrival=1),
            session("CP-1", 2, 300, arrival=2),
        )

        assert result == {("CP-1", 1): 150, ("CP-1", 2): 150}

    def test_power_a_vehicle_does_not_want_goes_to_the_others(self):
        result = setpoints(
            GRID,
            STATION,
            session("CP-1", 1, 50, arrival=1),
            session("CP-2", 1, 400, arrival=2),
        )

        assert result == {("CP-1", 1): 50, ("CP-2", 1): 300}

    def test_three_sessions_share_the_grid_equally(self):
        result = setpoints(
            GRID,
            STATION,
            session("CP-1", 1, 300, arrival=1),
            session("CP-1", 2, 300, arrival=2),
            session("CP-2", 1, 300, arrival=3),
        )

        assert result == pytest.approx(
            {("CP-1", 1): 400 / 3, ("CP-1", 2): 400 / 3, ("CP-2", 1): 400 / 3}
        )

    def test_charger_limit_frees_grid_power_for_other_chargers(self):
        # Grid level would be 166.7 each, but CP-1 (100 kW) caps its pair at 50 each.
        chargers = {"CP-1": ChargerLimits(max_power_kw=100), "CP-2": ChargerLimits(300)}

        result = setpoints(
            GRID,
            chargers,
            session("CP-1", 1, 300, arrival=1),
            session("CP-1", 2, 300, arrival=2),
            session("CP-2", 1, 300, arrival=3),
        )

        assert result == {("CP-1", 1): 50, ("CP-1", 2): 50, ("CP-2", 1): 300}

    def test_full_station_splits_evenly(self):
        connectors = [("CP-1", 1), ("CP-1", 2), ("CP-2", 1), ("CP-2", 2)]
        sessions = [
            session(cp, number, 300, arrival=index) for index, (cp, number) in enumerate(connectors)
        ]

        result = setpoints(GRID, STATION, *sessions)

        assert set(result.values()) == {100}


class TestInactiveSessions:
    def test_unavailable_charger_gets_nothing_and_others_get_its_share(self):
        chargers = {**STATION, "CP-1": ChargerLimits(300, available=False)}

        result = setpoints(
            GRID,
            chargers,
            session("CP-1", 1, 300, arrival=1),
            session("CP-2", 1, 300, arrival=2),
        )

        assert result == {("CP-1", 1): 0, ("CP-2", 1): 300}

    def test_zero_request_gets_zero(self):
        result = setpoints(GRID, STATION, session("CP-1", 1, 0, arrival=1))

        assert result == {("CP-1", 1): 0}

    def test_zero_grid_capacity_gives_zero(self):
        result = setpoints(0, STATION, session("CP-1", 1, 300, arrival=1))

        assert result == {("CP-1", 1): 0}

    def test_no_sessions(self):
        assert allocate(GRID, STATION, []).setpoints == {}


class TestMinimumPower:
    def test_newest_session_is_paused_when_grid_cannot_cover_all_minimums(self):
        chargers = {cp: ChargerLimits(300, min_power_kw=40) for cp in ("A", "B", "C")}

        result = allocate(
            100,
            chargers,
            [session("A", 1, 300, 1), session("B", 1, 300, 2), session("C", 1, 300, 3)],
        )

        assert result.setpoints == {("A", 1): 50, ("B", 1): 50, ("C", 1): 0}
        assert result.paused == {("C", 1)}

    def test_newest_session_is_paused_when_charger_cannot_cover_its_minimums(self):
        chargers = {"CP-1": ChargerLimits(max_power_kw=50, min_power_kw=30)}

        result = allocate(GRID, chargers, [session("CP-1", 1, 300, 1), session("CP-1", 2, 300, 2)])

        assert result.setpoints == {("CP-1", 1): 50, ("CP-1", 2): 0}
        assert result.paused == {("CP-1", 2)}

    def test_floor_lifts_a_session_above_the_fair_level(self):
        # Fair level would be 30 each, but B's charger cannot go below 40.
        chargers = {"A": ChargerLimits(300), "B": ChargerLimits(300, min_power_kw=40)}

        result = setpoints(60, chargers, session("A", 1, 300, 1), session("B", 1, 300, 2))

        assert result == {("A", 1): 20, ("B", 1): 40}

    def test_session_without_a_minimum_is_never_paused(self):
        # Regression: pausing C (floor 0) frees nothing, so it must keep running.
        chargers = {
            "A": ChargerLimits(300, min_power_kw=60),
            "B": ChargerLimits(300, min_power_kw=60),
            "C": ChargerLimits(300),
        }

        result = allocate(
            100,
            chargers,
            [session("A", 1, 300, 1), session("B", 1, 300, 2), session("C", 1, 300, 3)],
        )

        assert result.setpoints == {("A", 1): 60, ("B", 1): 0, ("C", 1): 40}
        assert result.paused == {("B", 1)}

    def test_only_the_session_that_cannot_fit_is_paused(self):
        # Regression: after B (80 kW minimum) is paused, C (30 kW) fits again.
        chargers = {
            "A": ChargerLimits(300, min_power_kw=30),
            "B": ChargerLimits(300, min_power_kw=80),
            "C": ChargerLimits(300, min_power_kw=30),
        }

        result = allocate(
            100,
            chargers,
            [session("A", 1, 300, 1), session("B", 1, 300, 2), session("C", 1, 300, 3)],
        )

        assert result.setpoints == {("A", 1): 50, ("B", 1): 0, ("C", 1): 50}
        assert result.paused == {("B", 1)}

    def test_request_below_charger_minimum_is_paused(self):
        chargers = {"A": ChargerLimits(300, min_power_kw=40), "B": ChargerLimits(300)}

        result = allocate(100, chargers, [session("A", 1, 10, 1), session("B", 1, 300, 2)])

        assert result.setpoints == {("A", 1): 0, ("B", 1): 100}
        assert result.paused == {("A", 1)}

    def test_request_at_charger_minimum_is_served(self):
        chargers = {"A": ChargerLimits(300, min_power_kw=40)}

        result = allocate(GRID, chargers, [session("A", 1, 40, 1)])

        assert result.setpoints == {("A", 1): 40}
        assert result.paused == frozenset()

    def test_session_is_paused_when_grid_drops_below_charger_minimum(self):
        chargers = {"A": ChargerLimits(300, min_power_kw=40)}

        result = allocate(30, chargers, [session("A", 1, 300, 1)])

        assert result.setpoints == {("A", 1): 0}
        assert result.paused == {("A", 1)}
