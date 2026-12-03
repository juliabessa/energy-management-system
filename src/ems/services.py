"""Use cases: load the station, apply one event, save it, publish the new setpoints.

Every method is synchronous and completes without yielding, so when called
from an ``async def`` endpoint on a single worker, each event is atomic.
"""

from typing import Protocol

from ems.config import StationConfig
from ems.domain.station import Charger, Station
from ems.repository import StationRepository


class SetpointPublisher(Protocol):
    def publish(self, station: Station) -> object: ...


def build_station(config: StationConfig) -> Station:
    return Station.create(
        config.grid_capacity_kw,
        (
            Charger(
                id=c.id,
                max_power_kw=c.max_power_kw,
                min_power_kw=c.min_power_kw,
                connectors=dict.fromkeys(range(1, c.connectors + 1)),
            )
            for c in config.chargers
        ),
    )


class StationService:
    def __init__(self, repository: StationRepository, publisher: SetpointPublisher):
        self._repository = repository
        self._publisher = publisher

    def station(self) -> Station:
        return self._repository.get()

    def connect(self, charger_id: str, connector: int, vehicle_max_power_kw: float) -> Station:
        station = self._repository.get()
        station.connect(charger_id, connector, vehicle_max_power_kw)
        return self._commit(station)

    def request_power(self, charger_id: str, connector: int, requested_power_kw: float) -> Station:
        station = self._repository.get()
        station.request_power(charger_id, connector, requested_power_kw)
        return self._commit(station)

    def disconnect(self, charger_id: str, connector: int) -> Station:
        station = self._repository.get()
        station.disconnect(charger_id, connector)
        return self._commit(station)

    def set_charger_available(self, charger_id: str, available: bool) -> Station:
        station = self._repository.get()
        station.set_charger_available(charger_id, available)
        return self._commit(station)

    def set_grid_capacity(self, grid_capacity_kw: float) -> Station:
        station = self._repository.get()
        station.set_grid_capacity(grid_capacity_kw)
        return self._commit(station)

    def _commit(self, station: Station) -> Station:
        self._repository.save(station)
        self._publisher.publish(station)
        return station
