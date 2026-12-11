from datetime import datetime
from typing import Any, Dict, Optional
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# 1. Daily Live Status Response Schema
# ---------------------------------------------------------------------------

class ApplicationStatusResponse(BaseModel):
    success: bool = True
    application_number: str
    applicant_name: Optional[str] = None
    tm_applied_for: Optional[str] = None
    class_number: Optional[str] = None
    current_status: str
    last_synced_at: Optional[datetime] = None


# ---------------------------------------------------------------------------
# 2. Complete Trademark Details Response Schema
# ---------------------------------------------------------------------------

class TrademarkDetailResponse(BaseModel):
    Applicant_Name: Optional[str] = None
    Application_Number: str
    Class: Optional[str] = None
    Document_Info: Optional[Any] = None
    Filing_Date: Optional[str] = None
    Filing_Mode: Optional[str] = None
    Appropriate_Office: Optional[str] = None
    Attorney_Address: Optional[str] = None
    Attorney_Name: Optional[str] = None
    Country: Optional[str] = None
    Date_of_Application: Optional[str] = None
    Email_Id: Optional[str] = None
    Goods_Service_Details: Optional[str] = None
    Proprietor_Address: Optional[str] = None
    Proprietor_Name: Optional[str] = None
    Proprietor_Type: Optional[str] = None
    State: Optional[str] = None
    TM_Application_No: Optional[str] = None
    TM_Applied_For: Optional[str] = None
    TM_Category: Optional[str] = None
    TM_Type: Optional[str] = None
    User_Detail: Optional[str] = None
    Publication_Details: Optional[str] = None
    Requested_By: Optional[str] = None
    Valid_Upto: Optional[str] = None
    Status: str


# ---------------------------------------------------------------------------
# 3. Bulk Extraction Response Schema
# ---------------------------------------------------------------------------

class BulkExtractionResponse(BaseModel):
    success: bool = True
    filename: Optional[str] = None
    total_found: int
    total_processed: int
    successful_count: int
    failed_count: int
    data: list[Any]
    errors: list[Dict[str, Any]] = []


# ---------------------------------------------------------------------------
# 4. Trademark Journal Request & Response Schemas
# ---------------------------------------------------------------------------

class JournalScrapeRequest(BaseModel):
    max_journals: int = Field(default=1, ge=1, le=10, description="Number of recent journals to scrape")
    download_pdfs: bool = Field(default=True, description="Download journal PDF files")
    extract_data: bool = Field(default=True, description="Extract trademark records from PDFs")
    extract_images: bool = Field(default=True, description="Extract and save logo images")
    run_in_background: bool = Field(default=False, description="Run scraping in background")


class JournalScrapeResponse(BaseModel):
    success: bool = True
    message: str
    journals_found: int
    pdfs_downloaded: int
    records_extracted: int
    images_saved: int
    elapsed_seconds: Optional[float] = None
    journals: list[str] = []


class JournalPDFItem(BaseModel):
    id: int
    file_name: str
    class_range: Optional[str] = None
    file_size_bytes: Optional[int] = None
    file_size_mb: Optional[float] = None
    extraction_status: str
    records_extracted: int
    download_url: Optional[str] = None


class JournalResponse(BaseModel):
    id: int
    journal_number: str
    publication_date: Optional[str] = None
    availability_date: Optional[str] = None
    scrape_date: Optional[datetime] = None
    pdf_count: int
    total_trademarks: int
    status: str
    error_message: Optional[str] = None
    pdf_files: Optional[list[JournalPDFItem]] = None


class JournalTrademarkResponse(BaseModel):
    id: int
    journal_number: Optional[str] = None
    application_number: str
    filing_date: Optional[str] = None
    trademark_name: Optional[str] = None
    applicant_name: Optional[str] = None
    applicant_address: Optional[str] = None
    applicant_type: Optional[str] = None
    class_number: Optional[int] = None
    goods_services: Optional[str] = None
    attorney_name: Optional[str] = None
    attorney_address: Optional[str] = None
    used_since: Optional[str] = None
    associated_with: Optional[str] = None
    office_location: Optional[str] = None
    page_number: Optional[int] = None
    image_path: Optional[str] = None
    image_url: Optional[str] = None


class JournalTrademarkListResponse(BaseModel):
    total: int
    page: int
    limit: int
    pages: int
    trademarks: list[JournalTrademarkResponse]


