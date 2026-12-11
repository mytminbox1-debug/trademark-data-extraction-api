from datetime import datetime, timezone, date
from typing import Optional, List
from sqlalchemy import (
    DateTime,
    Integer,
    BigInteger,
    String,
    Text,
    Date,
    JSON,
    ForeignKey,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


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


# ===========================================================================
# 3. TRADEMARK JOURNAL TABLES (DATA + LOGO IMAGES)
# ===========================================================================

class Journal(Base):
    """Stores journal numbers, publication dates, and processing status."""
    __tablename__ = "journals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    journal_number: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    publication_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True, index=True)
    availability_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    scrape_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    pdf_count: Mapped[int] = mapped_column(Integer, default=0)
    total_trademarks: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", index=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    # Relationships
    pdf_files: Mapped[List["JournalPDFFile"]] = relationship("JournalPDFFile", back_populates="journal", cascade="all, delete-orphan")
    trademarks: Mapped[List["JournalTrademark"]] = relationship("JournalTrademark", back_populates="journal", cascade="all, delete-orphan")


class JournalPDFFile(Base):
    """Stores metadata of downloaded PDF parts for each journal."""
    __tablename__ = "journal_pdf_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    journal_id: Mapped[int] = mapped_column(Integer, ForeignKey("journals.id", ondelete="CASCADE"), index=True)
    file_name: Mapped[str] = mapped_column(String(255))
    file_path: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    class_range: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    file_size_bytes: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    download_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    download_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    extraction_status: Mapped[str] = mapped_column(String(32), default="PENDING", index=True)
    extraction_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    records_extracted: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    journal: Mapped["Journal"] = relationship("Journal", back_populates="pdf_files")
    trademarks: Mapped[List["JournalTrademark"]] = relationship("JournalTrademark", back_populates="pdf_file", cascade="all, delete-orphan")


class JournalTrademark(Base):
    """Stores extracted trademark records from journals with logo image references."""
    __tablename__ = "journal_trademarks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    journal_id: Mapped[int] = mapped_column(Integer, ForeignKey("journals.id", ondelete="CASCADE"), index=True)
    pdf_file_id: Mapped[int] = mapped_column(Integer, ForeignKey("journal_pdf_files.id", ondelete="CASCADE"), index=True)
    application_number: Mapped[str] = mapped_column(String(64), index=True)
    filing_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True, index=True)
    trademark_name: Mapped[Optional[str]] = mapped_column(String(512), nullable=True, index=True)
    applicant_name: Mapped[Optional[str]] = mapped_column(String(512), nullable=True, index=True)
    applicant_address: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    applicant_type: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    class_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    goods_services: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    attorney_name: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    attorney_address: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    used_since: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    associated_with: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    office_location: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    page_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    image_path: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)  # e.g., 'images/2150/1234567.jpg'
    raw_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    journal: Mapped["Journal"] = relationship("Journal", back_populates="trademarks")
    pdf_file: Mapped["JournalPDFFile"] = relationship("JournalPDFFile", back_populates="trademarks")

