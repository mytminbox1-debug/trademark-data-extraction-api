from fastapi import APIRouter
from app.api.v1.endpoints.status import router as status_router
from app.api.v1.endpoints.trademark import router as trademark_router

api_v1_router = APIRouter(prefix="/api/v1")

# Only include the 2 active requested APIs
api_v1_router.include_router(status_router)
api_v1_router.include_router(trademark_router)
