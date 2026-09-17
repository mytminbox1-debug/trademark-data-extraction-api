from datetime import datetime, timezone
from typing import Optional
from sqlalchemy import (
    DateTime,
    Integer,
    String,
    Text,
    JSON,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ===========================================================================
# 1. MASTER TRADEMARK APPLICATIONS TABLE
# ===========================================================================

class TrademarkApplication(Base):
    """Master table storing all extracted trademark application records and status."""
    __tablename__ = "trademark_applications"

    application_number: Mapped[str] = mapped_column(String(64), primary_key=True, index=True)
    applicant_name: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(128), default="Under Examination", index=True)
    filing_date: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    class_number: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    tm_applied_for: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    tm_type: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    filing_mode: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    user_detail: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    publication_details: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    valid_upto: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    
    modal_data: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    last_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


# ===========================================================================
# 2. SEPARATE LOG TABLES (CONNECTED VIA application_number & request_id)
# ===========================================================================

class ApiHitLog(Base):
    """Table 1: Stores every API hit, latency, status code, and client info."""
    __tablename__ = "api_hit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)  # Correlation ID linking all 3 logs
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    method: Mapped[str] = mapped_column(String(16))
    path: Mapped[str] = mapped_column(String(256), index=True)
    status_code: Mapped[int] = mapped_column(Integer, index=True)
    client_ip: Mapped[str] = mapped_column(String(64))
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    application_number: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)


class ScraperAuditLog(Base):
    """Table 2: Stores scraper events, Gmail OTP racing winner, and portal sessions."""
    __tablename__ = "scraper_audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)  # Correlation ID
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    application_number: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(128), index=True)  # "GMAIL_OTP_RACING", "SCRAPE_STATUS", etc.
    account_used: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), index=True)  # SUCCESS, FAILED, WARNING
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class SystemErrorLog(Base):
    """Table 3: Stores all errors, crashes, and stack traces."""
    __tablename__ = "system_error_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)  # Correlation ID linking with api_hit_logs
    status_code: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=500, index=True)  # HTTP Status Code
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    error_type: Mapped[str] = mapped_column(String(128), index=True)
    error_message: Mapped[str] = mapped_column(Text)
    endpoint: Mapped[Optional[str]] = mapped_column(String(256), nullable=True, index=True)
    application_number: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    stack_trace: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    context_data: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
