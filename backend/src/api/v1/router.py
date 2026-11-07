"""API v1 master router aggregating version 1 endpoints."""

from fastapi import APIRouter

from api.v1.endpoints.chat import router as chat_router
from api.v1.endpoints.profile import router as profile_router

api_v1_router = APIRouter()
api_v1_router.include_router(chat_router, tags=["Chat"])
api_v1_router.include_router(profile_router, tags=["Customer Profile"])
