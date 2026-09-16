from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.database import get_db
from app.models.db_models import TrademarkApplication
from app.models.schemas import TrademarkDetailResponse
from app.services.extraction_service import ExtractionService
from app.services.storage_service import validate_application_number_path

router = APIRouter(prefix="/trademark", tags=["Trademark Application Details API"])
extraction_service = ExtractionService()


@router.get("/record/{application_number}", response_model=TrademarkDetailResponse, summary="Get Stored Trademark Application Record")
def get_trademark_record(
    application_number: str,
    request: Request,
    force_refresh: bool = Query(False, description="Force re-scrape live from IP India portal"),
    db: Session = Depends(get_db)
):
    """
    Retrieves trademark details from the master database.
    If the application is not yet stored, it automatically scrapes it live from IP India and saves it.
    """
    clean_app_no = validate_application_number_path(application_number)
    app_record = db.scalar(
        select(TrademarkApplication).where(TrademarkApplication.application_number == clean_app_no)
    )
    base_url = str(request.base_url).rstrip("/")
    
    if not app_record or force_refresh:
        return extraction_service.extract_single_application(
            app_no=clean_app_no,
            db=db,
            download_documents=False,
            force_refresh=force_refresh,
            base_url=base_url
        )

    return extraction_service.format_trademark_response(app_record, base_url=base_url)
