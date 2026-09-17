import os
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Generator, List, Optional, Dict, Any
from sqlalchemy import create_engine, select, update, func, and_, event, text
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.exc import SQLAlchemyError

from app.config import (
    DATABASE_URL,
    PROJECT_ROOT,
    DB_POOL_SIZE,
    DB_MAX_OVERFLOW,
    DB_POOL_RECYCLE,
    DB_POOL_TIMEOUT,
)
from app.models.db_models import (
    Base,
    TrademarkApplication,
    ApiHitLog,
    ScraperAuditLog,
    SystemErrorLog,
)
from app.logger import app_logger
from app.exceptions import DatabaseException


def _configure_sqlite_pragmas(dbapi_con, con_record):
    """Configures high-concurrency PRAGMAs for SQLite fallback."""
    cursor = dbapi_con.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA busy_timeout=30000;")
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.close()


# Engine Creation with Resilient Pool Settings
if DATABASE_URL.startswith("sqlite"):
    engine = create_engine(
        DATABASE_URL,
        connect_args={"check_same_thread": False, "timeout": 30},
        pool_pre_ping=True
    )
    event.listen(engine, "connect", _configure_sqlite_pragmas)
else:
    engine = create_engine(
        DATABASE_URL,
        pool_size=DB_POOL_SIZE,
        max_overflow=DB_MAX_OVERFLOW,
        pool_recycle=DB_POOL_RECYCLE,
        pool_timeout=DB_POOL_TIMEOUT,
        pool_pre_ping=True
    )

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, expire_on_commit=False)


def init_db() -> None:
    """Initialize only the 2 essential database tables."""
    global engine, SessionLocal
    if not DATABASE_URL.startswith("sqlite"):
        try:
            with engine.connect() as conn:
                pass
            app_logger.info("Successfully connected to primary PostgreSQL database.")
        except Exception as e:
            app_logger.warning(f"PostgreSQL connection failed ({e}). Falling back to local SQLite database.")
            sqlite_url = f"sqlite:///{PROJECT_ROOT / 'trademark_master.db'}"
            engine = create_engine(
                sqlite_url,
                connect_args={"check_same_thread": False, "timeout": 30},
                pool_pre_ping=True
            )
            event.listen(engine, "connect", _configure_sqlite_pragmas)
            SessionLocal.configure(bind=engine)

    try:
        Base.metadata.create_all(bind=engine)
        
        # Automatic non-breaking column migration for log tables
        if not DATABASE_URL.startswith("sqlite"):
            with engine.connect() as conn:
                for tbl in ["api_hit_logs", "scraper_audit_logs", "system_error_logs"]:
                    try:
                        conn.execute(text(f'ALTER TABLE "{tbl}" ADD COLUMN IF NOT EXISTS request_id VARCHAR(64);'))
                        conn.commit()
                    except Exception:
                        pass
                try:
                    conn.execute(text('ALTER TABLE "system_error_logs" ADD COLUMN IF NOT EXISTS status_code INTEGER DEFAULT 500;'))
                    conn.commit()
                except Exception:
                    pass

        app_logger.info("Database schema initialized successfully (trademark_applications, api_hit_logs, scraper_audit_logs, system_error_logs).")
    except Exception as e:
        app_logger.error(f"Critical error initializing database tables: {e}", exc_info=True)
        raise DatabaseException(f"Database initialization failed: {str(e)}")


def get_db() -> Generator[Session, None, None]:
    """FastAPI Dependency for database sessions with automatic rollback on unhandled errors."""
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@contextmanager
def get_db_context() -> Generator[Session, None, None]:
    """Context manager for standalone/background tasks with automatic rollback and close."""
    db = SessionLocal()
    try:
        yield db
    except Exception as e:
        db.rollback()
        app_logger.error(f"DB Transaction rolled back due to error: {e}")
        raise
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Database Helper Utilities
# ---------------------------------------------------------------------------

def get_application_by_number(db: Session, application_number: str) -> Optional[TrademarkApplication]:
    try:
        return db.scalar(
            select(TrademarkApplication).where(TrademarkApplication.application_number == str(application_number).strip())
        )
    except SQLAlchemyError as e:
        app_logger.error(f"DB error querying application #{application_number}: {e}")
        raise DatabaseException(f"Failed to query trademark application: {str(e)}")


def upsert_trademark_record(
    db: Session,
    data: Dict[str, Any],
    source: str = "manual_scrape",
    notes: Optional[str] = None
) -> tuple[TrademarkApplication, bool, Optional[str]]:
    """
    Inserts or updates trademark record cleanly in trademark_applications.
    """
    app_no = str(data.get("Application Number", "")).strip()
    if not app_no:
        raise ValueError("Application Number cannot be empty.")

    now = datetime.now(timezone.utc)
    new_status = data.get("status") or data.get("Status") or "Under Examination"

    modal_data = {k: v for k, v in data.items() if k.startswith("Modal ")}

    try:
        app = get_application_by_number(db, app_no)
        status_changed = False
        previous_status = None

        if app is None:
            # Create new record
            status_changed = True
            app = TrademarkApplication(
                application_number=app_no,
                applicant_name=data.get("Applicant Name") or data.get("Proprietor Name") or "",
                status=new_status,
                filing_date=data.get("Filing Date") or data.get("Date of Application") or "",
                class_number=str(data.get("Class") or ""),
                tm_applied_for=data.get("TM Applied For") or data.get("Trade Mark") or "",
                tm_type=data.get("TM Type") or "",
                filing_mode=data.get("Filing Mode") or "",
                user_detail=data.get("User Detail") or "",
                publication_details=data.get("Publication Details") or "",
                valid_upto=data.get("Valid Upto") or "",
                modal_data=modal_data if modal_data else None,
                last_synced_at=now,
                created_at=now,
                updated_at=now,
            )
            db.add(app)
        else:
            # Check if status transitioned
            previous_status = app.status
            if previous_status and previous_status.strip().lower() != new_status.strip().lower():
                status_changed = True
                app.status = new_status

            # Update mutable fields
            if data.get("Applicant Name"):
                app.applicant_name = data.get("Applicant Name")
            if data.get("Filing Date"):
                app.filing_date = data.get("Filing Date")
            if data.get("Class"):
                app.class_number = str(data.get("Class"))
            if data.get("TM Applied For"):
                app.tm_applied_for = data.get("TM Applied For")
            if data.get("TM Type"):
                app.tm_type = data.get("TM Type")
            if data.get("Filing Mode"):
                app.filing_mode = data.get("Filing Mode")
            if data.get("User Detail"):
                app.user_detail = data.get("User Detail")
            if data.get("Publication Details"):
                app.publication_details = data.get("Publication Details")
            if data.get("Valid Upto"):
                app.valid_upto = data.get("Valid Upto")

            if modal_data:
                app.modal_data = modal_data

            app.last_synced_at = now
            app.updated_at = now

        db.commit()
        db.refresh(app)
        return app, status_changed, previous_status

    except SQLAlchemyError as e:
        db.rollback()
        app_logger.error(f"Database error during upsert for #{app_no}: {e}", exc_info=True)
        raise DatabaseException(f"Failed to save trademark record #{app_no}: {str(e)}")
