"""Domain errors. The API maps NotFoundError to 404 and ConflictError to 409."""


class DomainError(Exception):
    pass


class NotFoundError(DomainError):
    pass


class ConflictError(DomainError):
    pass


class UnknownCharger(NotFoundError):
    def __init__(self, charger_id: str):
        super().__init__(f"Unknown charger: {charger_id}")


class UnknownConnector(NotFoundError):
    def __init__(self, charger_id: str, connector: int | str):
        super().__init__(f"Charger {charger_id} has no connector {connector}")


class ConnectorOccupied(ConflictError):
    def __init__(self, charger_id: str, connector: int):
        super().__init__(f"Connector {connector} of charger {charger_id} already has a session")


class ChargerUnavailable(ConflictError):
    def __init__(self, charger_id: str):
        super().__init__(f"Charger {charger_id} is unavailable")


class NoActiveSession(ConflictError):
    def __init__(self, charger_id: str, connector: int):
        super().__init__(f"Connector {connector} of charger {charger_id} has no active session")
