"""Liveness endpoint for the Docker healthcheck and load balancers."""

from fastapi import APIRouter

from ems.api.schemas import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> HealthResponse:
    """Liveness probe used by the Docker healthcheck."""
    return HealthResponse()
