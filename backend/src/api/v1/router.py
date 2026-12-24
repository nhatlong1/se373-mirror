"""API v1 master router aggregating version 1 endpoints."""

from fastapi import APIRouter

from api.v1.endpoints.auth import router as auth_router
from api.v1.endpoints.auth import workspaces_router
from api.v1.endpoints.chat import router as chat_router
from api.v1.endpoints.kb import router as kb_router
from api.v1.endpoints.notifications import router as notifications_router
from api.v1.endpoints.portal import router as portal_router
from api.v1.endpoints.profile import router as profile_router
from api.v1.endpoints.staff_conversations import router as staff_conversations_router
from api.v1.endpoints.staff_reviews import router as reviews_router
from api.v1.endpoints.staff_tickets import router as staff_router
from api.v1.endpoints.webhook import router as webhook_router

api_v1_router = APIRouter()
api_v1_router.include_router(auth_router, prefix="/auth", tags=["Authentication"])
api_v1_router.include_router(workspaces_router, prefix="/workspaces", tags=["Workspaces"])
api_v1_router.include_router(chat_router, tags=["Chat"])
api_v1_router.include_router(kb_router, prefix="/kb", tags=["Knowledge Base"])
api_v1_router.include_router(portal_router, prefix="/portal", tags=["Portal: cấu hình & kết nối"])
api_v1_router.include_router(notifications_router, tags=["Chat"])
api_v1_router.include_router(profile_router, tags=["Customer Profile"])
api_v1_router.include_router(staff_router, tags=["Staff Inbox"])
api_v1_router.include_router(staff_conversations_router, tags=["Staff Inbox"])
api_v1_router.include_router(reviews_router, tags=["Staff Review"])
api_v1_router.include_router(webhook_router, tags=["Webhooks"])
