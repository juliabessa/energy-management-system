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
