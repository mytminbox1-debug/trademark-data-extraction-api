from fastapi import APIRouter, Depends
from app.api.v1.endpoints.status import router as status_router
from app.api.v1.endpoints.trademark import router as trademark_router
from app.api.v1.endpoints.session import router as session_router
from app.api.v1.endpoints.journal import router as journal_router
from app.services.security import verify_api_key

api_v1_router = APIRouter(prefix="/api/v1", dependencies=[Depends(verify_api_key)])

api_v1_router.include_router(status_router)
api_v1_router.include_router(trademark_router)
api_v1_router.include_router(session_router)
api_v1_router.include_router(journal_router)


