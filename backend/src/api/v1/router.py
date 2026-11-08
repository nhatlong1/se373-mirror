"""API v1 master router aggregating version 1 endpoints."""

from fastapi import APIRouter

from api.v1.endpoints.chat import router as chat_router
from api.v1.endpoints.staff_reviews import router as reviews_router
from api.v1.endpoints.staff_tickets import router as staff_router

api_v1_router = APIRouter()
api_v1_router.include_router(chat_router, tags=["Chat"])
api_v1_router.include_router(staff_router, tags=["Staff Inbox"])
api_v1_router.include_router(reviews_router, tags=["Staff Review"])
