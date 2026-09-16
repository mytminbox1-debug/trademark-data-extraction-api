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
    success: bool = True
    application_number: str
    applicant_name: Optional[str] = None
    status: str
    filing_date: Optional[str] = None
    class_number: Optional[str] = None
    tm_applied_for: Optional[str] = None
    tm_type: Optional[str] = None
    filing_mode: Optional[str] = None
    user_detail: Optional[str] = None
    publication_details: Optional[str] = None
    valid_upto: Optional[str] = None
    additional_details: Optional[Dict[str, Any]] = None
    last_synced_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
