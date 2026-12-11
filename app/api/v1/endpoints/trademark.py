from typing import List
from fastapi import APIRouter, Depends, Query, Request, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.schemas import BulkExtractionResponse
from app.services.extraction_service import ExtractionService
from app.services.bulk_service import BulkExtractionService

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
