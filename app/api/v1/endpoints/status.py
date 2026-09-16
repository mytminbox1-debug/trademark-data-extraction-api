from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.schemas import ApplicationStatusResponse
from app.services.status_service import StatusService
from app.exceptions import RecordNotFoundException

router = APIRouter(prefix="/status", tags=["Daily Application Status API"])
status_service = StatusService()


@router.post("/{application_number}/sync", response_model=ApplicationStatusResponse, summary="Fetch Live Status & Sync to DB")
def sync_single_application(
    application_number: str,
    force_refresh: bool = Query(False, description="Force re-authentication session"),
    db: Session = Depends(get_db)
):
    """
    Queries IP India portal live for a single application number, updates the master database,
    and returns the latest status.
    """
    status_service.sync_single_status(
        app_no=application_number,
        db=db,
        force_refresh=force_refresh
    )
    status_data = status_service.get_application_status(db=db, app_no=application_number)
    if not status_data:
        raise RecordNotFoundException(f"Application '{application_number}' could not be synced.")
    return status_data
