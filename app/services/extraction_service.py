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

    def _find_field_value(self, raw_modal: dict, candidate_keys: list) -> str:
        """Looks up a value from modal dictionary matching any candidate key."""
        if not raw_modal:
            return ""
        for cand in candidate_keys:
            cand_clean = cand.lower().replace(" ", "").replace("_", "").rstrip(".:")
            for k, v in raw_modal.items():
                k_clean = str(k).lower().replace("modal", "").replace(" ", "").replace("_", "").rstrip(".:")
                if k_clean == cand_clean and v:
                    return str(v).strip()
        return ""

    def _parse_proprietor_info(self, raw_prop: str) -> tuple[str, str]:
        if not raw_prop:
            return "", ""
        cleaned = re.sub(r"^\(\d+\)\s*", "", str(raw_prop)).strip()
        known_types = [
            "Single Firm", "Individual", "Body Incorporate", "Partnership",
            "Partnership Firm", "LLP", "Limited Liability Partnership",
            "Private Limited Company", "Public Limited Company", "Trust",
            "Society", "Joint Firm", "Hindu Undivided Family", "Government", "Other"
        ]
        prop_type = ""
        prop_name = cleaned
        for kt in known_types:
            if cleaned.lower().endswith(kt.lower()):
                prop_type = kt
                prop_name = cleaned[:-len(kt)].strip("() -:,")
                break
        if not prop_name:
            prop_name = cleaned
        return prop_name, (prop_type or "Single Firm")

    def format_trademark_response(
        self,
        app_record: TrademarkApplication,
        base_url: str = ""
    ) -> TrademarkDetailResponse:
        """Transforms DB TrademarkApplication record into the exact 26-column requested format."""
        raw_modal = app_record.modal_data or {}
        
        raw_prop = (
            self._find_field_value(raw_modal, ["Proprietor name", "Applicant name", "Proprietor"])
            or app_record.applicant_name
            or ""
        )
        prop_name, prop_type = self._parse_proprietor_info(raw_prop)
        applicant_name = app_record.applicant_name or prop_name

        app_no = str(app_record.application_number).strip()
        class_no = app_record.class_number or self._find_field_value(raw_modal, ["Class"])
        filing_date = app_record.filing_date or self._find_field_value(raw_modal, ["Date of Application", "Filing Date"])
        filing_mode = app_record.filing_mode or self._find_field_value(raw_modal, ["Filing Mode"]) or "e-Filing"
        tm_applied_for = app_record.tm_applied_for or self._find_field_value(raw_modal, ["TM Applied For", "Trade Mark"])
        tm_type = app_record.tm_type or self._find_field_value(raw_modal, ["Trade Mark Type", "TM Type"])
        tm_category = self._find_field_value(raw_modal, ["TM Category", "Category"]) or "TRADE MARK"
        user_detail = app_record.user_detail or self._find_field_value(raw_modal, ["User Detail"]) or "Proposed to be used"
        publication_details = app_record.publication_details or self._find_field_value(raw_modal, ["Publication Details"]) or "Journal No. : 0-0 Dated:"
        valid_upto = app_record.valid_upto or self._find_field_value(raw_modal, ["Valid Upto"])

        appropriate_office = self._find_field_value(raw_modal, ["Appropriate Office", "Office"])
        state = self._find_field_value(raw_modal, ["State"])
        country = self._find_field_value(raw_modal, ["Country"]) or "India"
        email_id = self._find_field_value(raw_modal, ["Email Id", "Email"])
        attorney_name = self._find_field_value(raw_modal, ["Attorney name", "Attorney Name", "Attorney"])
        attorney_address = self._find_field_value(raw_modal, ["Attorney Address"])
        proprietor_address = self._find_field_value(raw_modal, ["Proprietor Address", "Address"])
        goods_service_details = self._find_field_value(raw_modal, ["Goods & Service Details", "Goods and Service Details", "Goods Details"])
        document_info = raw_modal.get("documents") or []
        requested_by = raw_modal.get("requested_by")

        return TrademarkDetailResponse(
            Applicant_Name=applicant_name,
            Application_Number=app_no,
            Class=class_no,
            Document_Info=document_info,
            Filing_Date=filing_date,
            Filing_Mode=filing_mode,
            Appropriate_Office=appropriate_office or None,
            Attorney_Address=attorney_address or None,
            Attorney_Name=attorney_name or None,
            Country=country or None,
            Date_of_Application=filing_date,
            Email_Id=email_id or None,
            Goods_Service_Details=goods_service_details or None,
            Proprietor_Address=proprietor_address or None,
            Proprietor_Name=prop_name or applicant_name,
            Proprietor_Type=prop_type or "Single Firm",
            State=state or None,
            TM_Application_No=app_no,
            TM_Applied_For=tm_applied_for,
            TM_Category=tm_category,
            TM_Type=tm_type,
            User_Detail=user_detail,
            Publication_Details=publication_details,
            Requested_By=requested_by,
            Valid_Upto=valid_upto or None,
            Status=app_record.status
        )

    def extract_single_application(
        self,
        app_no: str,
        db: Optional[Session] = None,
        download_documents: bool = False,
        force_refresh: bool = False,
        base_url: str = ""
    ) -> TrademarkDetailResponse:
        """
        Extracts details for a single application number.
        If force_refresh is False and valid record exists in DB with modal data, returns cached record.
        Releases DB connections during live IP India portal scraping.
        """
        clean_app_no = validate_application_number_path(app_no)

        if not force_refresh:
            if db:
                existing = get_application_by_number(db, clean_app_no)
                if existing and existing.modal_data:
                    return self.format_trademark_response(existing, base_url=base_url)
            else:
                from app.database import get_db_context
                with get_db_context() as db_ctx:
                    existing = get_application_by_number(db_ctx, clean_app_no)
                    if existing and existing.modal_data:
                        return self.format_trademark_response(existing, base_url=base_url)

        # Scrape live from IP India with full modal popup data WITHOUT holding DB connection
        app_logger.info(f"Extracting live trademark details for #{clean_app_no}...")
        scraped_data = self.scraper.scrape_trademark(clean_app_no, download_documents=False, fetch_modal=True)

        if db:
            app_record, _, _ = upsert_trademark_record(
                db=db,
                data=scraped_data,
                source="single_extract",
                notes="Single on-demand metadata extraction"
            )
            return self.format_trademark_response(app_record, base_url=base_url)
        else:
            from app.database import get_db_context
            with get_db_context() as db_ctx:
                app_record, _, _ = upsert_trademark_record(
                    db=db_ctx,
                    data=scraped_data,
                    source="single_extract",
                    notes="Single on-demand metadata extraction"
                )
                return self.format_trademark_response(app_record, base_url=base_url)
