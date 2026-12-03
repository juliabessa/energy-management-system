"""Where the station's state is kept between events."""

from typing import Protocol

from ems.domain.station import Station


class StationRepository(Protocol):
    """Where the station's state lives. In memory for now; a database-backed
    implementation would also need locking once there is more than one worker."""

    def get(self) -> Station: ...

    def save(self, station: Station) -> None: ...


class InMemoryStationRepository:
    def __init__(self, station: Station):
        self._station = station

    def get(self) -> Station:
        return self._station

    def save(self, station: Station) -> None:
        self._station = station
