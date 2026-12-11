"""
Export service for Trademark Journal records into Excel (.xlsx) and packaged ZIP archives (Excel + Photos).
"""
import io
import os
import re
import zipfile
import tempfile
from pathlib import Path
from datetime import datetime
from typing import Optional, List, Generator
from sqlalchemy.orm import Session
from sqlalchemy import or_
import pandas as pd
from PIL import Image, ImageDraw, ImageFont

from app.config import DOWNLOAD_DIR
from app.models.db_models import Journal, JournalTrademark
from app.logger import app_logger


def stream_file(file_obj, chunk_size: int = 65536) -> Generator[bytes, None, None]:
    """
    Safely stream file-like objects in 64KB binary chunks.
    Prevents high memory spikes when streaming large ZIP archives.
    """
    try:
        if hasattr(file_obj, 'seek'):
            file_obj.seek(0)
        while True:
            chunk = file_obj.read(chunk_size)
            if not chunk:
                break
            yield chunk
    finally:
        if hasattr(file_obj, 'close'):
            try:
                file_obj.close()
            except Exception:
                pass


def _create_fallback_wordmark(trademark_name: str) -> io.BytesIO:
    """Creates an in-memory wordmark specimen image when no embedded logo is on disk."""
    width, height = 600, 250
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([5, 5, width - 6, height - 6], outline=(220, 224, 230), width=2)

    font = None
    for fn in ["arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans.ttf"]:
        try:
            font = ImageFont.truetype(fn, 32)
            break
        except Exception:
            continue
    if not font:
        font = ImageFont.load_default()

    clean_text = (trademark_name or "WORD MARK").strip()
    words = clean_text.split()
    lines = []
    cur = []
    for w in words:
        cur.append(w)
        if len(" ".join(cur)) > 26:
            if len(cur) > 1:
                cur.pop()
                lines.append(" ".join(cur))
                cur = [w]
            else:
                lines.append(" ".join(cur))
                cur = []
    if cur:
        lines.append(" ".join(cur))
    lines = lines[:4] or ["WORD MARK"]

    total_h = len(lines) * 38
    y = max(20, (height - total_h) // 2)
    for line in lines:
        draw.text((30, y), line, fill=(30, 41, 59), font=font)
        y += 38

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    buf.seek(0)
    return buf


def export_journal_to_excel(
    db: Session,
    journal_number: Optional[str] = None,
    class_number: Optional[int] = None,
    search: Optional[str] = None,
    max_records: Optional[int] = None,
    base_url: str = ""
) -> io.BytesIO:
    """
    Exports trademark journal records to an in-memory Excel workbook (.xlsx).
    """
    query = db.query(JournalTrademark)

    if journal_number:
        journal = db.query(Journal).filter(Journal.journal_number == str(journal_number)).first()
        if journal:
            query = query.filter(JournalTrademark.journal_id == journal.id)

    if class_number:
        query = query.filter(JournalTrademark.class_number == class_number)

    if search:
        pattern = f"%{search}%"
        query = query.filter(
            or_(
                JournalTrademark.trademark_name.ilike(pattern),
                JournalTrademark.applicant_name.ilike(pattern),
                JournalTrademark.application_number.ilike(pattern),
                JournalTrademark.goods_services.ilike(pattern),
            )
        )

    query = query.order_by(JournalTrademark.id.asc())
    if max_records and max_records > 0:
        query = query.limit(max_records)

    records = query.all()

    data_rows = []
    clean_base = base_url.rstrip("/") if base_url else ""

    for r in records:
        clean_app_no = re.sub(r'[^\w\-]', '_', str(r.application_number or "").strip())
        photo_filename = f"{clean_app_no}.jpg"
        img_url = f"{clean_base}/downloads/{r.image_path}" if r.image_path else ""

        data_rows.append({
            "Application Number": r.application_number,
            "Trademark Name": r.trademark_name or "",
            "Class": r.class_number or "",
            "Filing Date": str(r.filing_date) if r.filing_date else "",
            "Applicant Name": r.applicant_name or "",
            "Applicant Type": r.applicant_type or "",
            "Applicant Address": r.applicant_address or "",
            "Attorney Name": r.attorney_name or "",
            "Attorney Address": r.attorney_address or "",
            "Used Since": r.used_since or "",
            "Office Location": r.office_location or "",
            "Goods & Services": r.goods_services or "",
            "Associated With": r.associated_with or "",
            "Page Number": r.page_number or "",
            "Photo Filename": photo_filename,
            "Photo Path In ZIP": f"photos/{photo_filename}",
            "Image URL": img_url,
        })

    df = pd.DataFrame(data_rows)
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Journal Trademarks")

    output.seek(0)
    return output


def export_journal_to_zip(
    db: Session,
    journal_id: Optional[int] = None,
    journal_number: Optional[str] = None,
    class_number: Optional[int] = None,
    search: Optional[str] = None,
    max_records: Optional[int] = None,
    base_url: str = ""
) -> tempfile.SpooledTemporaryFile:
    """
    Packages complete Trademark Journal records into a single downloadable ZIP archive:
    1. Trademark_Journal_{journal_number}_Data.xlsx (Complete scraped dataset)
    2. photos/ folder (Extracted trademark logo images & specimen plates named <Application_Number>.jpg)
    3. README.txt (Metadata & summary documentation)
    """
    # Resolve journal
    if not journal_number and journal_id:
        j = db.query(Journal).filter(Journal.id == journal_id).first()
        if j:
            journal_number = str(j.journal_number)

    j_no_str = str(journal_number or "archive")

    # 1. Generate in-memory Excel file
    excel_bytes = export_journal_to_excel(
        db=db,
        journal_number=journal_number,
        class_number=class_number,
        search=search,
        max_records=max_records,
        base_url=base_url
    )

    # 2. Query trademark records for images
    query = db.query(JournalTrademark)
    if journal_id:
        query = query.filter(JournalTrademark.journal_id == journal_id)
    elif journal_number:
        j = db.query(Journal).filter(Journal.journal_number == str(journal_number)).first()
        if j:
            query = query.filter(JournalTrademark.journal_id == j.id)

    if class_number:
        query = query.filter(JournalTrademark.class_number == class_number)

    if search:
        pattern = f"%{search}%"
        query = query.filter(
            or_(
                JournalTrademark.trademark_name.ilike(pattern),
                JournalTrademark.applicant_name.ilike(pattern),
                JournalTrademark.application_number.ilike(pattern),
                JournalTrademark.goods_services.ilike(pattern),
            )
        )

    query = query.order_by(JournalTrademark.id.asc())
    if max_records and max_records > 0:
        query = query.limit(max_records)

    records = query.all()

    # 3. Create SpooledTemporaryFile for the ZIP archive (stays in RAM up to 32MB, then disk)
    zip_buffer = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024)
    downloads_dir = Path(DOWNLOAD_DIR)

    with zipfile.ZipFile(zip_buffer, mode="w") as zf:
        # A. Write Excel file at root of ZIP
        excel_filename = f"Trademark_Journal_{j_no_str}_Data.xlsx"
        zf.writestr(excel_filename, excel_bytes.getvalue(), compress_type=zipfile.ZIP_DEFLATED)

        # B. Write all trademark logo photos into photos/ folder
        added_files = set()
        photos_added = 0

        for r in records:
            clean_app_no = re.sub(r'[^\w\-]', '_', str(r.application_number or f"record_{r.id}").strip())
            photo_arcname = f"photos/{clean_app_no}.jpg"

            if photo_arcname in added_files:
                continue

            img_file = None
            if r.image_path:
                cand = downloads_dir / r.image_path
                if cand.is_file() and cand.stat().st_size > 100:
                    img_file = cand

            if not img_file:
                # Search directly in downloads/images/{journal_number}/
                cand = downloads_dir / "images" / j_no_str / f"{clean_app_no}.jpg"
                if cand.is_file() and cand.stat().st_size > 100:
                    img_file = cand

            if img_file:
                # Use ZIP_STORED for JPEG images to avoid wasting CPU on already-compressed files
                zf.write(img_file, arcname=photo_arcname, compress_type=zipfile.ZIP_STORED)
                added_files.add(photo_arcname)
                photos_added += 1
            else:
                # Generate on the fly specimen plate so every record has a photo
                try:
                    fallback_buf = _create_fallback_wordmark(r.trademark_name or "WORD MARK")
                    zf.writestr(photo_arcname, fallback_buf.getvalue(), compress_type=zipfile.ZIP_STORED)
                    added_files.add(photo_arcname)
                    photos_added += 1
                except Exception as err:
                    app_logger.warning(f"Could not write photo for #{clean_app_no}: {err}")

        # C. Write README.txt documentation at root of ZIP
        readme_content = f"""================================================================================
IP INDIA TRADEMARK JOURNAL EXTRACTION ARCHIVE
================================================================================
Journal Number       : {j_no_str}
Extraction Timestamp : {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC')}
Total Trademarks     : {len(records)}
Total Photos in ZIP  : {photos_added}

PACKAGE CONTENTS:
1. {excel_filename}
   Complete structured dataset with columns:
   - Application Number
   - Trademark Name
   - Class
   - Filing Date
   - Applicant Name & Type
   - Applicant Address
   - Attorney Name & Address
   - Used Since
   - Appropriate Office Location
   - Goods & Services Specification
   - Photo Filename (<Application_Number>.jpg)
   - Photo Path In ZIP (photos/<Application_Number>.jpg)

2. photos/
   High-resolution extracted trademark logo images and specimen plates
   named directly by application number: photos/<Application_Number>.jpg

Automated IP India Trademark Data Extraction & Journal Processing Service.
================================================================================
"""
        zf.writestr("README.txt", readme_content, compress_type=zipfile.ZIP_DEFLATED)

    zip_buffer.seek(0)
    app_logger.info(
        f"Generated ZIP archive for Journal #{j_no_str}: {len(records)} records, {photos_added} photos."
    )
    return zip_buffer

