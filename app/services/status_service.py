from datetime import datetime, timezone
from typing import Optional, Tuple
from sqlalchemy.orm import Session

from app.models.db_models import TrademarkApplication
from app.models.schemas import ApplicationStatusResponse
from app.database import (
    get_application_by_number,
    upsert_trademark_record,
)
from app.services.scraper_engine import TrademarkScraper
from app.services.storage_service import validate_application_number_path
from app.logger import app_logger


class StatusService:
    def __init__(self, scraper: Optional[TrademarkScraper] = None):
        self.scraper = scraper or TrademarkScraper()

    def sync_single_status(
        self,
        app_no: str,
        db: Session,
        force_refresh: bool = False
    ) -> Tuple[TrademarkApplication, bool, Optional[str]]:
        """
        Scrapes the latest status for a single application number from IP India
        and updates the master database.
        """
        clean_app_no = validate_application_number_path(app_no)
        raw_data = self.scraper.scrape_trademark(clean_app_no, download_documents=False, fetch_modal=False)

        app_record, status_changed, previous_status = upsert_trademark_record(
            db=db,
            data=raw_data,
            source="daily_sync",
            notes="Automated daily status sync check"
        )
        return app_record, status_changed, previous_status

    def get_application_status(
        self,
        db: Session,
        app_no: str
    ) -> Optional[ApplicationStatusResponse]:
        """Fetches the latest status of an application from master DB."""
        clean_app_no = validate_application_number_path(app_no)
        app_record = get_application_by_number(db, clean_app_no)
        if not app_record:
            return None

        return ApplicationStatusResponse(
            success=True,
            application_number=app_record.application_number,
            applicant_name=app_record.applicant_name,
            tm_applied_for=app_record.tm_applied_for,
            class_number=app_record.class_number,
            current_status=app_record.status,
            last_synced_at=app_record.last_synced_at
        )
