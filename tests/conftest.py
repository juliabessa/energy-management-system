import pytest

from ems.config import ChargerConfig, StationConfig


@pytest.fixture
def station_config() -> StationConfig:
    """The brief's example station."""
    return StationConfig(
        grid_capacity_kw=400,
        chargers=[
            ChargerConfig(id="CP-1", max_power_kw=300, connectors=2),
            ChargerConfig(id="CP-2", max_power_kw=300, connectors=2),
        ],
    )


@pytest.fixture
def mixed_station_config() -> StationConfig:
    """20 chargers, 2 connectors each, on a 2000 kW grid: 10 AC at 22 kW,
    6 DC at 150 kW and 4 DC at 300 kW."""
    ac = [
        ChargerConfig(id=f"AC22-{number}", max_power_kw=22, min_power_kw=4.1, connectors=2)
        for number in range(1, 11)
    ]
    dc = [
        ChargerConfig(id=f"DC{max_kw}-{number}", max_power_kw=max_kw, min_power_kw=10, connectors=2)
        for max_kw, count in ((150, 6), (300, 4))
        for number in range(1, count + 1)
    ]
    return StationConfig(grid_capacity_kw=2000, chargers=ac + dc)
