import re
from datetime import datetime, timezone
from typing import Optional, Dict, Any
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.models.db_models import TrademarkApplication
from app.models.schemas import TrademarkDetailResponse
from app.database import (
    get_application_by_number,
    upsert_trademark_record,
)
from app.services.scraper_engine import TrademarkScraper
from app.services.storage_service import validate_application_number_path
from app.logger import app_logger


class ExtractionService:
    def __init__(self, scraper: Optional[TrademarkScraper] = None):
        self.scraper = scraper or TrademarkScraper()

    def format_trademark_response(
        self,
        app_record: TrademarkApplication,
        base_url: str = ""
    ) -> TrademarkDetailResponse:
        """Transforms DB TrademarkApplication record into clean response without duplicates or document blobs."""
        additional_details = {}
        raw_modal = app_record.modal_data or {}
        skip_keys = {
            "tm application no.", "application no", "application number", "tm application no",
            "class", "date of application", "filing date",
            "tm applied for", "trade mark", "trade mark type", "tm type",
            "filing mode", "user detail", "proprietor name", "applicant name",
            "status"
        }
        for k, v in raw_modal.items():
            clean_k = re.sub(r"^modal\s+", "", str(k).strip(), flags=re.IGNORECASE)
            normalized_key = clean_k.lower().rstrip(".:")
            if normalized_key not in skip_keys and v:
                additional_details[clean_k] = v

        return TrademarkDetailResponse(
            success=True,
            application_number=app_record.application_number,
            applicant_name=app_record.applicant_name,
            status=app_record.status,
            filing_date=app_record.filing_date,
            class_number=app_record.class_number,
            tm_applied_for=app_record.tm_applied_for,
            tm_type=app_record.tm_type,
            filing_mode=app_record.filing_mode,
            user_detail=app_record.user_detail,
            publication_details=app_record.publication_details,
            valid_upto=app_record.valid_upto,
            additional_details=additional_details if additional_details else None,
            last_synced_at=app_record.last_synced_at,
            created_at=app_record.created_at,
            updated_at=app_record.updated_at
        )

    def extract_single_application(
        self,
        app_no: str,
        db: Session,
        download_documents: bool = False,
        force_refresh: bool = False,
        base_url: str = ""
    ) -> TrademarkDetailResponse:
        """
        Extracts details for a single application number.
        If force_refresh is False and valid record exists in DB, returns cached record.
        """
        clean_app_no = validate_application_number_path(app_no)
        existing = get_application_by_number(db, clean_app_no)

        if not force_refresh and existing and existing.modal_data:
            return self.format_trademark_response(existing, base_url=base_url)

        # Scrape live from IP India
        app_logger.info(f"Extracting live trademark details for #{clean_app_no}...")
        scraped_data = self.scraper.scrape_trademark(clean_app_no, download_documents=False)
        app_record, _, _ = upsert_trademark_record(
            db=db,
            data=scraped_data,
            source="single_extract",
            notes="Single on-demand metadata extraction"
        )
        return self.format_trademark_response(app_record, base_url=base_url)
