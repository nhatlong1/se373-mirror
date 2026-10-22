"""API v1 master router aggregating version 1 endpoints."""

from fastapi import APIRouter

from api.v1.endpoints import health

api_v1_router = APIRouter()

# Mount health probe on v1
api_v1_router.include_router(health.router)
