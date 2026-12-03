"""Use cases: load the station, apply one event, save it, publish the new setpoints.

Every method is synchronous and completes without yielding, so when called
from an ``async def`` endpoint on a single worker, each event is atomic.
"""

from collections.abc import Callable
from typing import Protocol

from ems.config import StationConfig
from ems.domain.allocator import ConnectorRef
from ems.domain.station import Availability, Charger, Station
from ems.repository import StationRepository


class SetpointPublisher(Protocol):
    def publish(self, station: Station) -> object:
        """Push the station's new setpoints to subscribers. The return value is ignored."""
        ...


def build_station(config: StationConfig) -> Station:
    return Station.create(
        config.grid_capacity_kw,
        (
            Charger(
                id=charger.id,
                max_power_kw=charger.max_power_kw,
                min_power_kw=charger.min_power_kw,
                connectors=dict.fromkeys(range(1, charger.connectors + 1)),
            )
            for charger in config.chargers
        ),
    )


class StationService:
    def __init__(self, repository: StationRepository, publisher: SetpointPublisher):
        self._repository = repository
        self._publisher = publisher

    def station(self) -> Station:
        return self._repository.get()

    def connect(self, ref: ConnectorRef, vehicle_max_power_kw: float) -> Station:
        return self._apply(lambda station: station.connect(ref, vehicle_max_power_kw))

    def request_power(self, ref: ConnectorRef, requested_power_kw: float) -> Station:
        return self._apply(lambda station: station.request_power(ref, requested_power_kw))

    def disconnect(self, ref: ConnectorRef) -> Station:
        return self._apply(lambda station: station.disconnect(ref))

    def set_availability(self, charger_id: str, availability: Availability) -> Station:
        return self._apply(lambda station: station.set_availability(charger_id, availability))

    def set_grid_capacity(self, grid_capacity_kw: float) -> Station:
        return self._apply(lambda station: station.set_grid_capacity(grid_capacity_kw))

    def _apply(self, change: Callable[[Station], None]) -> Station:
        """Apply one event; if it raises, nothing is saved or published."""
        station = self._repository.get()
        change(station)
        self._repository.save(station)
        self._publisher.publish(station)
        return station
