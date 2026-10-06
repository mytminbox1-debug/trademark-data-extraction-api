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

