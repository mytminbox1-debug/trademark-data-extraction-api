"""
Trademark Journal API Endpoints:
Scrape latest journals, extract data and logo images, stream as a ZIP archive,
and automatically wipe all temporary PDFs, images, and ZIP files from disk immediately.
"""
import os
import time
import shutil
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Depends, Query, Request, HTTPException, BackgroundTasks
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.database import get_db, get_db_context
from app.config import DOWNLOAD_DIR
from app.models.db_models import Journal, JournalPDFFile, JournalTrademark
from app.services.journal_scraper import TrademarkJournalScraper
from app.services.journal_pdf_service import JournalPDFExtractor
from app.services.journal_export_service import (
    export_journal_to_zip,
    stream_file,
)
from app.logger import app_logger

router = APIRouter(prefix="/journal", tags=["Trademark Journal & Logo Extraction API"])


def _cleanup_journal_data(journal_id: Optional[int], journal_number: str):
    """
    Cleans up all temporary PDF files, extracted images, and database rows
    so that zero data or files remain stored on disk.
    """
    j_str = str(journal_number)
    downloads_path = Path(DOWNLOAD_DIR)
    
    # 1. Clean downloaded journal PDFs and extracted images from disk
    for sub in ["journals", "images"]:
        target_dir = downloads_path / sub / j_str
        if target_dir.exists():
            try:
                shutil.rmtree(target_dir, ignore_errors=True)
            except Exception as e:
                app_logger.warning(f"Failed to remove {target_dir}: {e}")

    # 2. Remove any stray zip files from project directory
    for z in Path(".").glob("*.zip"):
        try:
            z.unlink()
        except Exception:
            pass

    # 3. Clean database journal records to prevent database bloat
    if journal_id:
        try:
            with get_db_context() as db:
                db.query(JournalTrademark).filter(JournalTrademark.journal_id == journal_id).delete(synchronize_session=False)
                db.query(JournalPDFFile).filter(JournalPDFFile.journal_id == journal_id).delete(synchronize_session=False)
                db.query(Journal).filter(Journal.id == journal_id).delete(synchronize_session=False)
                db.commit()
                app_logger.info(f"Temporary database records cleared for Journal #{j_str}")
        except Exception as e:
            app_logger.warning(f"Error clearing temporary journal DB records: {e}")


@router.get(
    "/download-zip",
    summary="Scrape Journal from IP India & Download All Data + Photos as ZIP",
    response_description="Direct downloadable ZIP archive containing Excel dataset and all extracted logo photos"
)
@router.post(
    "/download-zip",
    summary="Scrape Journal from IP India & Download All Data + Photos as ZIP",
    response_description="Direct downloadable ZIP archive containing Excel dataset and all extracted logo photos"
)
def scrape_and_download_journal_zip(
    request: Request,
    background_tasks: BackgroundTasks,
    journal_number: str = Query("latest", description="Journal number (e.g., '2150' or 'latest' for newest journal)"),
    max_parts: Optional[int] = Query(None, description="Max PDF parts to process (e.g. 1 for Part-1 only, None for all parts)"),
    max_pages: Optional[int] = Query(None, description="Max pages per PDF part to process (e.g. 50 for testing, None for all pages)"),
    class_number: Optional[int] = Query(None, ge=1, le=45, description="Filter exported Excel by trademark class (1-45)"),
    force_refresh: bool = Query(True, description="Always fresh scrape from IP India"),
    db: Session = Depends(get_db)
):
    """
    Hit this endpoint to automatically:
    1. Query official IP India portal and download the specified or latest Journal PDF(s).
    2. Scrape all trademark records (application number, class, applicant, goods & services, filing date, etc.).
    3. Extract all trademark logo photos (.jpg) or generate specimen plates into a `photos/` folder.
    4. Package the complete Excel sheet (`.xlsx`) and `photos/` folder into an in-memory `.zip` file.
    5. Stream the ZIP file directly for immediate download.
    6. Automatically wipe all temporary PDFs, images, and files from disk immediately so nothing is retained.
    """
    t0 = time.time()
    scraper = TrademarkJournalScraper(db)

    # 1. Scrape journal and download PDFs from IP India
    try:
        journal = scraper.scrape_single_journal(
            journal_number=journal_number,
            download_pdfs=True,
            max_parts=max_parts,
            force_refresh=force_refresh
        )
    except Exception as e:
        app_logger.error(f"Failed to scrape journal '{journal_number}': {e}")
        raise HTTPException(status_code=502, detail=f"Failed to fetch journal '{journal_number}' from IP India: {str(e)}")

    if not journal:
        raise HTTPException(status_code=404, detail=f"Journal '{journal_number}' could not be found.")

    actual_journal_no = str(journal.journal_number)
    journal_id = journal.id

    # 2. Extract trademark records & logo images from PDFs
    try:
        extractor = JournalPDFExtractor(db)
        stats = extractor.extract_journal(
            journal_id=journal_id,
            extract_images=True,
            max_pages=max_pages,
            force_refresh=force_refresh
        )
    except Exception as e:
        # Cleanup on failure
        _cleanup_journal_data(journal_id, actual_journal_no)
        app_logger.error(f"Error extracting data from Journal #{actual_journal_no}: {e}")
        raise HTTPException(status_code=500, detail=f"Error extracting PDF data: {str(e)}")

    # 3. Build packaged ZIP (Excel + Photos) in-memory
    base_url = str(request.base_url).rstrip("/")
    try:
        zip_buffer = export_journal_to_zip(
            db=db,
            journal_id=journal_id,
            journal_number=actual_journal_no,
            class_number=class_number,
            base_url=base_url
        )
    except Exception as e:
        # Cleanup on failure
        _cleanup_journal_data(journal_id, actual_journal_no)
        app_logger.error(f"Error packaging ZIP for Journal #{actual_journal_no}: {e}")
        raise HTTPException(status_code=500, detail=f"Error packaging ZIP archive: {str(e)}")

    elapsed = round(time.time() - t0, 2)
    filename = f"Trademark_Journal_{actual_journal_no}.zip"
    app_logger.info(f"Delivering ZIP archive for Journal #{actual_journal_no} ({elapsed}s)")

    # 4. Immediate disk cleanup: All files are in zip_buffer, remove disk files immediately
    downloads_path = Path(DOWNLOAD_DIR)
    for sub in ["journals", "images"]:
        target_dir = downloads_path / sub / actual_journal_no
        if target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)

    # 5. Background cleanup task after stream finishes: clean DB records and any remaining artifacts
    background_tasks.add_task(_cleanup_journal_data, journal_id, actual_journal_no)

    return StreamingResponse(
        stream_file(zip_buffer),
        media_type="application/zip",
        background=background_tasks,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Journal-Number": actual_journal_no,
            "X-Records-Extracted": str(stats.get("total_records", 0)),
            "X-Images-Extracted": str(stats.get("total_images", 0)),
            "X-Processing-Time-Seconds": str(elapsed)
        }
    )
