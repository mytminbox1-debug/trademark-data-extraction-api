from typing import List, Optional
from fastapi import APIRouter, Depends, Query, Request, UploadFile, File, Body, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.database import get_db, get_db_context
from app.models.db_models import TrademarkApplication
from app.models.schemas import TrademarkDetailResponse, BulkExtractionResponse
from app.services.extraction_service import ExtractionService
from app.services.bulk_service import BulkExtractionService
from app.services.storage_service import validate_application_number_path

router = APIRouter(prefix="/trademark", tags=["Trademark Application Details API"])
extraction_service = ExtractionService()
bulk_service = BulkExtractionService(extraction_service)


class BulkListRequest(BaseModel):
    application_numbers: List[str] = Field(
        ...,
        description="List of 7-digit trademark application numbers",
        example=["7044535", "7044534", "7044530"]
    )
    force_refresh: bool = Field(False, description="Force live scraping from IP India even if cached")


@router.get("/record/{application_number}", response_model=TrademarkDetailResponse, summary="Get Stored Trademark Application Record")
def get_trademark_record(
    application_number: str,
    request: Request,
    force_refresh: bool = Query(False, description="Force re-scrape live from IP India portal")
):
    """
    Retrieves trademark details from the master database.
    If the application is not yet stored, it automatically scrapes it live from IP India and saves it.
    Releases database connections before initiating live scraping to prevent connection pool exhaustion.
    """
    clean_app_no = validate_application_number_path(application_number)
    base_url = str(request.base_url).rstrip("/")

    if not force_refresh:
        with get_db_context() as db:
            app_record = db.scalar(
                select(TrademarkApplication).where(TrademarkApplication.application_number == clean_app_no)
            )
            if app_record and app_record.modal_data:
                return extraction_service.format_trademark_response(app_record, base_url=base_url)

    # Scrape live from IP India without holding any database connection!
    return extraction_service.extract_single_application(
        app_no=clean_app_no,
        db=None,
        download_documents=False,
        force_refresh=force_refresh,
        base_url=base_url
    )


@router.post(
    "/bulk/upload",
    response_model=BulkExtractionResponse,
    summary="Bulk Scrape via File Upload (Excel, CSV, TXT) -> Combined JSON"
)
async def bulk_upload_file(
    request: Request,
    file: UploadFile = File(..., description="Upload Excel (.xlsx, .xls), CSV (.csv), or Text (.txt) file"),
    force_refresh: bool = Query(False, description="Force live scraping from IP India portal"),
    max_limit: int = Query(500, ge=1, le=1000, description="Max application numbers to process in one batch"),
    db: Session = Depends(get_db)
):
    """
    Upload an Excel (.xlsx/.xls), CSV (.csv), or Text (.txt) file containing multiple application numbers.
    Processes all applications in a controlled batch and returns a single combined JSON containing all trademark details.
    """
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    try:
        app_numbers = bulk_service.parse_application_numbers_from_file(file.filename, content)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"File parsing error: {str(e)}")

    if not app_numbers:
        raise HTTPException(status_code=400, detail="No valid trademark application numbers (5-8 digits) found in the uploaded file.")

    base_url = str(request.base_url).rstrip("/")
    result = bulk_service.process_bulk_applications(
        application_numbers=app_numbers,
        db=db,
        force_refresh=force_refresh,
        base_url=base_url,
        max_limit=max_limit
    )

    return BulkExtractionResponse(
        success=True,
        filename=file.filename,
        total_found=len(app_numbers),
        total_processed=result["total_requested"],
        successful_count=result["successful_count"],
        failed_count=result["failed_count"],
        data=result["data"],
        errors=result["errors"]
    )


@router.post(
    "/bulk/list",
    response_model=BulkExtractionResponse,
    summary="Bulk Scrape via JSON List -> Combined JSON"
)
def bulk_list_extract(
    request: Request,
    payload: BulkListRequest,
    max_limit: int = Query(500, ge=1, le=1000, description="Max application numbers to process in one batch"),
    db: Session = Depends(get_db)
):
    """
    Submit a JSON array of trademark application numbers.
    Processes all numbers and returns a single combined JSON containing all extracted trademark records.
    """
    if not payload.application_numbers:
        raise HTTPException(status_code=400, detail="application_numbers list cannot be empty.")

    base_url = str(request.base_url).rstrip("/")
    result = bulk_service.process_bulk_applications(
        application_numbers=payload.application_numbers,
        db=db,
        force_refresh=payload.force_refresh,
        base_url=base_url,
        max_limit=max_limit
    )

    return BulkExtractionResponse(
        success=True,
        filename=None,
        total_found=len(payload.application_numbers),
        total_processed=result["total_requested"],
        successful_count=result["successful_count"],
        failed_count=result["failed_count"],
        data=result["data"],
        errors=result["errors"]
    )
