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
    CLEAR_DB_ON_DEPLOY,
)
from app.models.db_models import (
    Base,
    TrademarkApplication,
    ApiHitLog,
    ScraperAuditLog,
    SystemErrorLog,
    Journal,
    JournalPDFFile,
    JournalTrademark,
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
        
        # Reset/Clear all database data on deployment/startup if enabled
        if CLEAR_DB_ON_DEPLOY:
            clear_db_data()
    except Exception as e:
        app_logger.error(f"Critical error initializing database tables: {e}", exc_info=True)
        raise DatabaseException(f"Database initialization failed: {str(e)}")


def clear_db_data() -> None:
    """
    Clears all application records and logs from the database on deploy/startup.
    Supports both PostgreSQL (TRUNCATE CASCADE) and SQLite (DELETE).
    """
    global engine
    try:
        if not DATABASE_URL.startswith("sqlite"):
            with engine.connect() as conn:
                conn.execute(text('TRUNCATE TABLE "trademark_applications", "api_hit_logs", "scraper_audit_logs", "system_error_logs" RESTART IDENTITY CASCADE;'))
                conn.commit()
            app_logger.info("🧹 [DEPLOYMENT RESET] Successfully cleared all data from PostgreSQL tables (trademark_applications, logs).")
        else:
            with engine.connect() as conn:
                for tbl in ["trademark_applications", "api_hit_logs", "scraper_audit_logs", "system_error_logs"]:
                    try:
                        conn.execute(text(f'DELETE FROM "{tbl}";'))
                    except Exception:
                        pass
                conn.commit()
            app_logger.info("🧹 [DEPLOYMENT RESET] Successfully cleared all data from SQLite tables (trademark_applications, logs).")
    except Exception as e:
        app_logger.warning(f"Notice clearing database records on deployment reset: {e}")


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
    Inserts or updates trademark record cleanly with atomic concurrency handling.
    """
    app_no = str(data.get("Application Number", "")).strip()
    if not app_no:
        raise ValueError("Application Number cannot be empty.")

    now = datetime.now(timezone.utc)
    new_status = data.get("status") or data.get("Status") or "Under Examination"
    modal_data = {k: v for k, v in data.items() if k.startswith("Modal ")}

    record_values = {
        "applicant_name": data.get("Applicant Name") or data.get("Proprietor Name") or "",
        "status": new_status,
        "filing_date": data.get("Filing Date") or data.get("Date of Application") or "",
        "class_number": str(data.get("Class") or ""),
        "tm_applied_for": data.get("TM Applied For") or data.get("Trade Mark") or "",
        "tm_type": data.get("TM Type") or "",
        "filing_mode": data.get("Filing Mode") or "",
        "user_detail": data.get("User Detail") or "",
        "publication_details": data.get("Publication Details") or "",
        "valid_upto": data.get("Valid Upto") or "",
        "modal_data": modal_data if modal_data else None,
        "last_synced_at": now,
        "updated_at": now,
    }

    try:
        # Atomic dialect-specific UPSERT to completely eliminate UniqueViolation race conditions
        bind_dialect = db.bind.dialect.name if db.bind else "sqlite"

        if bind_dialect == "postgresql":
            from sqlalchemy.dialects.postgresql import insert as pg_insert
            stmt = pg_insert(TrademarkApplication).values(
                application_number=app_no,
                created_at=now,
                **record_values
            ).on_conflict_do_update(
                index_elements=["application_number"],
                set_=record_values
            )
            db.execute(stmt)
            db.commit()
            app = get_application_by_number(db, app_no)
            return app, True, None

        elif bind_dialect == "sqlite":
            from sqlalchemy.dialects.sqlite import insert as sqlite_insert
            stmt = sqlite_insert(TrademarkApplication).values(
                application_number=app_no,
                created_at=now,
                **record_values
            ).on_conflict_do_update(
                index_elements=["application_number"],
                set_=record_values
            )
            db.execute(stmt)
            db.commit()
            app = get_application_by_number(db, app_no)
            return app, True, None

        else:
            # Standard ORM fallback
            app = get_application_by_number(db, app_no)
            status_changed = False
            prev_status = None
            if app is None:
                app = TrademarkApplication(
                    application_number=app_no,
                    created_at=now,
                    **record_values
                )
                db.add(app)
                status_changed = True
            else:
                prev_status = app.status
                if prev_status and prev_status.strip().lower() != new_status.strip().lower():
                    status_changed = True
                for k, v in record_values.items():
                    setattr(app, k, v)
            db.commit()
            db.refresh(app)
            return app, status_changed, prev_status

    except SQLAlchemyError as e:
        db.rollback()
        app_logger.error(f"Database error during upsert for #{app_no}: {e}", exc_info=True)
        raise DatabaseException(f"Failed to save trademark record #{app_no}: {str(e)}")
