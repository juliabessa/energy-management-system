"""The Station view: what chargers and operators see. Tested through its
interface only: build a Station, take its view, read the fields."""

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ems.config import ChargerConfig, StationConfig
from ems.domain.allocator import ConnectorRef
from ems.domain.errors import UnknownCharger, UnknownConnector
from ems.domain.station import Availability
from ems.services import build_station
from ems.view import ConnectorState, StationView

CP1_1, CP1_2, CP2_1, CP2_2 = (
    ConnectorRef("CP-1", 1),
    ConnectorRef("CP-1", 2),
    ConnectorRef("CP-2", 1),
    ConnectorRef("CP-2", 2),
)


def station_with(grid_kw: float = 400, min_power_kw: float = 0):
    config = StationConfig(
        grid_capacity_kw=grid_kw,
        chargers=[
            ChargerConfig(id="CP-1", max_power_kw=300, min_power_kw=min_power_kw, connectors=2),
            ChargerConfig(id="CP-2", max_power_kw=300, min_power_kw=min_power_kw, connectors=2),
        ],
    )
    return build_station(config)


class TestRounding:
    def test_setpoints_and_totals_are_rounded_down(self):
        station = station_with()
        for ref in (CP1_1, CP1_2, CP2_1):
            station.connect(ref, 300)

        view = StationView.of(station)

        # 400 / 3 = 133.333...: never rounded up to 133.34.
        assert view.connector(CP1_1).setpoint_kw == Decimal("133.33")
        assert [charger.allocated_kw for charger in view.chargers] == [
            Decimal("266.66"),
            Decimal("133.33"),
        ]
        assert (view.allocated_kw, view.available_kw) == (Decimal("399.99"), Decimal("0.01"))

    @pytest.mark.parametrize(
        ("requested_kw", "published"),
        [
            (0.29, "0.29"),  # 0.29 * 100 == 28.999999999999996 in float
            (199.999999, "199.99"),
            (50.0, "50.00"),
        ],
    )
    def test_a_single_setpoint_is_rounded_down_to_hundredths(self, requested_kw, published):
        station = station_with()
        station.connect(CP1_1, requested_kw)

        assert StationView.of(station).connector(CP1_1).setpoint_kw == Decimal(published)

    @given(
        grid_kw=st.floats(min_value=0.001, max_value=1000, allow_nan=False),
        requests=st.lists(st.floats(min_value=0.001, max_value=500), min_size=1, max_size=4),
    )
    def test_totals_never_exceed_the_grid_or_a_charger(self, grid_kw, requests):
        station = station_with(grid_kw)
        for ref, kw in zip((CP1_1, CP1_2, CP2_1, CP2_2), requests, strict=False):
            station.connect(ref, kw)

        view = StationView.of(station)

        assert view.allocated_kw <= view.grid_capacity_kw
        assert view.available_kw >= 0
        for charger in view.chargers:
            assert charger.allocated_kw <= charger.max_power_kw
            assert charger.allocated_kw == sum(
                connector.setpoint_kw for connector in charger.connectors
            )


class TestConnectorState:
    def test_available_charging_and_occupied(self):
        station = station_with()
        station.connect(CP1_1, 100)
        station.connect(CP1_2, 100)
        station.request_power(CP1_2, 0)

        view = StationView.of(station)

        assert view.connector(CP1_1).state is ConnectorState.CHARGING
        assert view.connector(CP1_2).state is ConnectorState.OCCUPIED
        assert view.connector(CP2_1).state is ConnectorState.AVAILABLE

    def test_setpoint_that_rounds_down_to_zero_is_occupied_not_charging(self):
        station = station_with()
        station.connect(CP1_1, 300)
        station.set_grid_capacity(0.004)

        connector = StationView.of(station).connector(CP1_1)

        assert (connector.state, connector.setpoint_kw) == (ConnectorState.OCCUPIED, 0)

    def test_paused_session_is_occupied_and_marked_paused(self):
        station = station_with(grid_kw=100, min_power_kw=60)
        station.connect(CP1_1, 100)
        station.connect(CP2_1, 100)

        connector = StationView.of(station).connector(CP2_1)

        assert connector.state is ConnectorState.OCCUPIED
        assert connector.session is not None and connector.session.paused

    def test_unavailable_charger_keeps_its_session_visible(self):
        station = station_with()
        station.connect(CP1_1, 100)
        station.set_availability("CP-1", Availability.UNAVAILABLE)

        view = StationView.of(station)

        assert view.charger("CP-1").availability is Availability.UNAVAILABLE
        assert view.connector(CP1_1).state is ConnectorState.UNAVAILABLE
        assert view.connector(CP1_1).session is not None


class TestLookups:
    def test_setpoints_cover_every_connector_in_order(self):
        station = station_with()
        station.connect(CP2_1, 120)

        assert StationView.of(station).setpoints() == {
            CP1_1: 0,
            CP1_2: 0,
            CP2_1: Decimal("120.00"),
            CP2_2: 0,
        }
        assert list(StationView.of(station).setpoints()) == [CP1_1, CP1_2, CP2_1, CP2_2]

    def test_session_details_are_published_unrounded(self):
        station = station_with()
        station.connect(CP1_1, 150.5)
        station.request_power(CP1_1, 42.123)

        session = StationView.of(station).connector(CP1_1).session

        assert session is not None
        assert (session.vehicle_max_power_kw, session.requested_power_kw) == (
            Decimal("150.5"),
            Decimal("42.123"),
        )

    def test_unknown_charger_or_connector(self):
        view = StationView.of(station_with())

        with pytest.raises(UnknownCharger):
            view.charger("CP-9")
        with pytest.raises(UnknownConnector):
            view.connector(ConnectorRef("CP-1", 3))
