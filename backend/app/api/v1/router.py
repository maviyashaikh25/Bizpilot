from fastapi import APIRouter

from app.api.v1 import audit, auth, bookings, businesses, chat, knowledge, services

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(auth.router)
api_v1_router.include_router(businesses.router)
api_v1_router.include_router(services.router)
api_v1_router.include_router(bookings.router)
api_v1_router.include_router(audit.router)
api_v1_router.include_router(knowledge.router)
api_v1_router.include_router(chat.router)
