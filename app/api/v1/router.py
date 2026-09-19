from fastapi import APIRouter
from app.api.v1.endpoints.status import router as status_router
from app.api.v1.endpoints.trademark import router as trademark_router
from app.api.v1.endpoints.session import router as session_router

api_v1_router = APIRouter(prefix="/api/v1")

api_v1_router.include_router(status_router)
api_v1_router.include_router(trademark_router)
api_v1_router.include_router(session_router)

