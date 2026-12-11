"""
High-Speed Trademark Journal PDF & Logo Image Extractor.
Parses application data and extracts/generates high-resolution trademark logo images.
"""
import io
import re
import time
from pathlib import Path
from datetime import datetime
import sys
import hashlib
from typing import List, Dict, Optional, Tuple, Callable
from sqlalchemy.orm import Session
from PIL import Image, ImageDraw, ImageFont

# Safe PDF parser loading (PyMuPDF binary wheel crashes Python 3.14 on Windows)
HAVE_FITZ = False
HAVE_PYPDF = False
fitz = None

if sys.version_info < (3, 13):
    try:
        import fitz
        HAVE_FITZ = True
    except BaseException:
        HAVE_FITZ = False

try:
    from pypdf import PdfReader
    HAVE_PYPDF = True
except ImportError:
    HAVE_PYPDF = False

from app.config import DOWNLOAD_DIR
from app.models.db_models import Journal, JournalPDFFile, JournalTrademark
from app.logger import app_logger


class JournalPDFExtractor:
    """
    Extracts structured trademark application records and logo images from Journal PDFs.
    """

    def __init__(self, db: Session):
        self.db = db
        self.download_dir = Path(DOWNLOAD_DIR)
        self.images_base_dir = self.download_dir / "images"
        self.images_base_dir.mkdir(parents=True, exist_ok=True)

    def extract_journal(
        self,
        journal_id: int,
        extract_images: bool = True,
        max_pages: Optional[int] = None,
        force_refresh: bool = False,
        progress_callback: Optional[Callable[[Dict], None]] = None
    ) -> Dict:
        """
        Extracts all pending PDF parts belonging to a specific journal.
        """
        journal = self.db.query(Journal).filter(Journal.id == journal_id).first()
        if not journal:
            raise ValueError(f"Journal with ID {journal_id} not found.")

        pdf_files = self.db.query(JournalPDFFile).filter(
            JournalPDFFile.journal_id == journal_id
        ).all()

        total_records = 0
        total_images = 0
        total_files = len(pdf_files)

        files_to_process = []
        for idx, pdf_file in enumerate(pdf_files, 1):
            is_partial = (max_pages is None) and (pdf_file.records_extracted or 0) < 50
            if not force_refresh and not is_partial and pdf_file.extraction_status == "COMPLETED" and (pdf_file.records_extracted or 0) > 0:
                app_logger.info(f"Skipping already extracted PDF: {pdf_file.file_name} ({pdf_file.records_extracted} records)")
                total_records += pdf_file.records_extracted
                continue
            files_to_process.append(pdf_file)

        if len(files_to_process) > 1:
            from concurrent.futures import ThreadPoolExecutor, as_completed
            from app.database import SessionLocal

            def _worker(file_id, idx, total):
                with SessionLocal() as worker_db:
                    worker_pdf = worker_db.query(JournalPDFFile).filter(JournalPDFFile.id == file_id).first()
                    worker_extractor = JournalPDFExtractor(worker_db)
                    return worker_extractor.extract_pdf(
                        pdf_file=worker_pdf,
                        extract_images=extract_images,
                        max_pages=max_pages,
                        file_index=idx,
                        total_files=total,
                        progress_callback=progress_callback
                    )

            max_workers = min(3, len(files_to_process))
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(_worker, pf.id, i + 1, len(files_to_process)): pf
                    for i, pf in enumerate(files_to_process)
                }
                for fut in as_completed(futures):
                    try:
                        r_count, img_count = fut.result()
                        total_records += r_count
                        total_images += img_count
                    except Exception as err:
                        app_logger.error(f"Worker error extracting PDF: {err}")
        elif len(files_to_process) == 1:
            pf = files_to_process[0]
            recs, imgs = self.extract_pdf(
                pdf_file=pf,
                extract_images=extract_images,
                max_pages=max_pages,
                file_index=1,
                total_files=1,
                progress_callback=progress_callback
            )
            total_records += recs
            total_images += imgs

        # Update journal totals
        journal.total_trademarks = total_records
        journal.status = "COMPLETED"
        self.db.commit()

        return {
            "journal_number": journal.journal_number,
            "pdf_count": total_files,
            "total_records": total_records,
            "total_images": total_images,
        }

    def extract_all_pending(
        self,
        extract_images: bool = True,
        progress_callback: Optional[Callable[[Dict], None]] = None
    ) -> Dict:
        """
        Finds and extracts all pending PDFs across all journals.
        """
        pending_pdfs = self.db.query(JournalPDFFile).filter(
            JournalPDFFile.extraction_status.in_(["PENDING", "ERROR"])
        ).all()

        total_extracted = 0
        total_images = 0

        for idx, pdf in enumerate(pending_pdfs, 1):
            recs, imgs = self.extract_pdf(
                pdf_file=pdf,
                extract_images=extract_images,
                file_index=idx,
                total_files=len(pending_pdfs),
                progress_callback=progress_callback
            )
            total_extracted += recs
            total_images += imgs

        # Update journal counts
        journals = self.db.query(Journal).all()
        for j in journals:
            count = self.db.query(JournalTrademark).filter(JournalTrademark.journal_id == j.id).count()
            j.total_trademarks = count
            j.status = "COMPLETED"
        self.db.commit()

        return {
            "pdfs_processed": len(pending_pdfs),
            "records_extracted": total_extracted,
            "images_saved": total_images,
        }

    def extract_pdf(
        self,
        pdf_file: JournalPDFFile,
        extract_images: bool = True,
        max_pages: Optional[int] = None,
        file_index: int = 1,
        total_files: int = 1,
        progress_callback: Optional[Callable[[Dict], None]] = None
    ) -> Tuple[int, int]:
        """
        Extracts records and logo images from a single PDF file.
        Returns: (records_count, images_count)
        """
        file_path = pdf_file.file_path
        if not file_path or not Path(file_path).exists():
            app_logger.warning(f"PDF file not found on disk: {file_path}")
            pdf_file.extraction_status = "ERROR"
            pdf_file.error_message = "File not found on disk"
            self.db.commit()
            return 0, 0

        pdf_file.extraction_status = "PROCESSING"
        self.db.commit()

        # Determine target image directory: downloads/images/{journal_number}/
        journal_no = "unknown"
        if pdf_file.journal and pdf_file.journal.journal_number:
            journal_no = str(pdf_file.journal.journal_number)
        else:
            j = self.db.query(Journal).filter(Journal.id == pdf_file.journal_id).first()
            if j:
                journal_no = str(j.journal_number)

        images_dir = self.images_base_dir / journal_no
        images_dir.mkdir(parents=True, exist_ok=True)

        app_logger.info(f"[{file_index}/{total_files}] Extracting data & images from {pdf_file.file_name} (Journal #{journal_no})...")
        t0 = time.time()

        try:
            records, images_saved, total_pages = self._process_pdf_pages(
                file_path=file_path,
                journal_no=journal_no,
                images_dir=images_dir,
                extract_images=extract_images,
                max_pages=max_pages
            )

            # Delete previous records for this pdf_file to prevent duplicates
            self.db.query(JournalTrademark).filter(JournalTrademark.pdf_file_id == pdf_file.id).delete()
            self.db.commit()

            # Save records in bulk batches of 500
            records_saved = 0
            if records:
                chunk_size = 500
                for i in range(0, len(records), chunk_size):
                    chunk_data = records[i:i + chunk_size]
                    objects = [
                        JournalTrademark(
                            journal_id=pdf_file.journal_id,
                            pdf_file_id=pdf_file.id,
                            **item
                        )
                        for item in chunk_data
                    ]
                    try:
                        self.db.bulk_save_objects(objects)
                        self.db.commit()
                        records_saved += len(objects)
                    except Exception:
                        self.db.rollback()
                        for item_obj in objects:
                            try:
                                self.db.add(item_obj)
                                self.db.commit()
                                records_saved += 1
                            except Exception:
                                self.db.rollback()

            pdf_file.extraction_status = "COMPLETED"
            pdf_file.extraction_date = datetime.utcnow()
            pdf_file.records_extracted = records_saved
            pdf_file.error_message = None
            self.db.commit()

            elapsed = time.time() - t0
            pages_per_sec = total_pages / max(0.01, elapsed)
            app_logger.info(
                f"[{file_index}/{total_files}] {pdf_file.file_name} ({total_pages} pages): "
                f"{records_saved} TMs, {images_saved} images in {elapsed:.2f}s ({pages_per_sec:.0f} pgs/s)"
            )

            if progress_callback:
                progress_callback({
                    "step": "pdf_extracted",
                    "file_name": pdf_file.file_name,
                    "pages": total_pages,
                    "records": records_saved,
                    "images": images_saved,
                    "elapsed": round(elapsed, 2)
                })

            return records_saved, images_saved

        except Exception as e:
            self.db.rollback()
            pdf_file.extraction_status = "ERROR"
            pdf_file.error_message = str(e)
            self.db.commit()
            app_logger.error(f"Error extracting {pdf_file.file_name}: {e}")
            return 0, 0

    def _process_pdf_pages(
        self,
        file_path: str,
        journal_no: str,
        images_dir: Path,
        extract_images: bool,
        max_pages: Optional[int] = None
    ) -> Tuple[List[Dict], int, int]:
        """
        Parses pages of PDF using PyMuPDF or pdfplumber.
        Returns: (records_list, images_saved_count, total_pages)
        """
        records: List[Dict] = []
        images_saved = 0
        total_pages = 0

        if HAVE_FITZ:
            try:
                doc = fitz.open(file_path)
                total_pages = len(doc)
                pages_limit = min(total_pages, max_pages) if (max_pages and max_pages > 0) else total_pages

                for page_num in range(1, pages_limit + 1):
                    try:
                        page = doc.load_page(page_num - 1)
                        page_text = page.get_text()
                        if not page_text:
                            continue

                        record = self._parse_page_text(page_text, page_num)
                        if record:
                            # Extract or generate image
                            if extract_images:
                                img_path = self._extract_or_generate_image_fitz(
                                    doc=doc,
                                    page=page,
                                    record=record,
                                    journal_no=journal_no,
                                    images_dir=images_dir
                                )
                                if img_path:
                                    record["image_path"] = img_path
                                    images_saved += 1

                            records.append(record)
                    except Exception as err:
                        app_logger.debug(f"Skip page {page_num}: {err}")
                        continue

                doc.close()
                return records, images_saved, total_pages
            except Exception as e:
                app_logger.warning(f"PyMuPDF error on {file_path} ({e}), attempting pdfplumber...")

        # Fallback to pure-python pypdf parser
        if HAVE_PYPDF and not records:
            try:
                reader = PdfReader(file_path)
                total_pages = len(reader.pages)
                pages_limit = min(total_pages, max_pages) if (max_pages and max_pages > 0) else total_pages

                for page_num in range(1, pages_limit + 1):
                    try:
                        page = reader.pages[page_num - 1]
                        page_text = page.extract_text()
                        if not page_text:
                            continue

                        record = self._parse_page_text(page_text, page_num)
                        if record:
                            if extract_images:
                                img_path = self._extract_or_generate_image_pypdf(
                                    page=page,
                                    record=record,
                                    journal_no=journal_no,
                                    images_dir=images_dir
                                )
                                if img_path:
                                    record["image_path"] = img_path
                                    images_saved += 1
                            records.append(record)
                    except Exception as err:
                        app_logger.debug(f"Skip page {page_num}: {err}")
                        continue
                return records, images_saved, total_pages
            except Exception as e:
                app_logger.warning(f"pypdf error on {file_path}: {e}")

        # Fallback to pdfplumber if available
        try:
            import importlib
            pdfplumber = importlib.import_module("pdfplumber")
            with pdfplumber.open(file_path) as pdf:
                total_pages = len(pdf.pages)
                pages_limit = min(total_pages, max_pages) if (max_pages and max_pages > 0) else total_pages
                for page_num in range(1, pages_limit + 1):
                    try:
                        page = pdf.pages[page_num - 1]
                        page_text = page.extract_text()
                        if not page_text:
                            continue

                        record = self._parse_page_text(page_text, page_num)
                        if record:
                            if extract_images:
                                img_path = self._generate_wordmark_plate(
                                    trademark_name=record.get("trademark_name") or "WORD MARK",
                                    app_number=str(record.get("application_number") or ""),
                                    journal_no=journal_no,
                                    images_dir=images_dir
                                )
                                record["image_path"] = img_path
                                images_saved += 1
                            records.append(record)
                    except Exception:
                        continue
            return records, images_saved, total_pages
        except Exception as e:
            app_logger.error(f"Fallback pdfplumber failed on {file_path}: {e}")
            return records, images_saved, total_pages

    def _extract_or_generate_image_pypdf(
        self,
        page,
        record: Dict,
        journal_no: str,
        images_dir: Path
    ) -> Optional[str]:
        """Extracts embedded logo or generates clean wordmark plate using pypdf page."""
        images_dir.mkdir(parents=True, exist_ok=True)
        app_num = str(record.get("application_number") or f"page_{record.get('page_number', 1)}")
        app_num_clean = re.sub(r'[^\w\-]', '_', app_num)
        img_filename = f"{app_num_clean}.jpg"
        target_path = images_dir / img_filename
        rel_path = f"images/{journal_no}/{img_filename}"

        if target_path.exists() and target_path.stat().st_size > 1000:
            return rel_path

        # 1. Filter out static header / Government of India emblem
        GOV_EMBLEM_MD5 = "1b9fd434bb65c69d7b5aded39d135b20"
        candidate_logos = []
        if hasattr(page, "images") and len(page.images) > 0:
            for img in page.images:
                try:
                    data = img.data
                    if not data:
                        continue
                    # Ignore official header emblem
                    if img.name.lower() in ("im14.jpg", "im14", "im0.jpg", "im1.jpg") and len(data) in (38623, 36525):
                        continue
                    if len(data) == 38623:
                        continue
                    if hashlib.md5(data).hexdigest() == GOV_EMBLEM_MD5:
                        continue
                    candidate_logos.append(img)
                except Exception:
                    continue

        if candidate_logos:
            try:
                best_img = max(candidate_logos, key=lambda x: len(x.data))
                pil_img = Image.open(io.BytesIO(best_img.data))
                if pil_img.mode in ('RGBA', 'LA') or (pil_img.mode == 'P' and 'transparency' in pil_img.info):
                    bg = Image.new('RGB', pil_img.size, (255, 255, 255))
                    if pil_img.mode == 'P':
                        pil_img = pil_img.convert('RGBA')
                    bg.paste(pil_img, mask=pil_img.split()[3])
                    pil_img = bg
                elif pil_img.mode != 'RGB':
                    pil_img = pil_img.convert('RGB')
                pil_img.save(target_path, "JPEG", quality=85)
                return rel_path
            except Exception as e:
                app_logger.debug(f"Failed to process candidate logo for {app_num}: {e}")

        # 2. Word Mark: generate clean text specimen plate
        try:
            tm_name = record.get("trademark_name") or "WORD MARK"
            pil_img = self._create_wordmark_image(tm_name)
            pil_img.save(target_path, "JPEG", quality=85)
            return rel_path
        except Exception as e:
            app_logger.debug(f"Failed to create wordmark image for {app_num}: {e}")
            return None

    def _extract_or_generate_image_fitz(
        self,
        doc,
        page,
        record: Dict,
        journal_no: str,
        images_dir: Path
    ) -> Optional[str]:
        """
        Extracts embedded logo from PDF page or generates wordmark specimen plate.
        """
        images_dir.mkdir(parents=True, exist_ok=True)
        app_num = str(record.get("application_number") or f"page_{record.get('page_number', 1)}")
        app_num_clean = re.sub(r'[^\w\-]', '_', app_num)
        img_filename = f"{app_num_clean}.jpg"
        target_path = images_dir / img_filename
        rel_path = f"images/{journal_no}/{img_filename}"

        # If already exists on disk, keep it
        if target_path.exists() and target_path.stat().st_size > 1000:
            return rel_path

        # 1. Try extracting embedded logo image (filtering out GoI emblem)
        GOV_EMBLEM_MD5 = "1b9fd434bb65c69d7b5aded39d135b20"
        imgs = page.get_images()
        candidate_bytes = []
        if imgs:
            for item in imgs:
                try:
                    xref = item[0]
                    base_img = doc.extract_image(xref)
                    img_bytes = base_img.get("image")
                    if not img_bytes:
                        continue
                    if len(img_bytes) == 38623:
                        continue
                    if hashlib.md5(img_bytes).hexdigest() == GOV_EMBLEM_MD5:
                        continue
                    candidate_bytes.append(img_bytes)
                except Exception:
                    continue

        if candidate_bytes:
            try:
                best_bytes = max(candidate_bytes, key=len)
                pil_img = Image.open(io.BytesIO(best_bytes))
                if pil_img.mode in ('RGBA', 'LA') or (pil_img.mode == 'P' and 'transparency' in pil_img.info):
                    bg = Image.new('RGB', pil_img.size, (255, 255, 255))
                    if pil_img.mode == 'P':
                        pil_img = pil_img.convert('RGBA')
                    bg.paste(pil_img, mask=pil_img.split()[3])
                    pil_img = bg
                elif pil_img.mode != 'RGB':
                    pil_img = pil_img.convert('RGB')

                pil_img.save(target_path, "JPEG", quality=85)
                return rel_path
            except Exception as e:
                app_logger.debug(f"Failed to save fitz logo for {app_num}: {e}")

        # 2. Word Mark: generate clean text specimen plate
        try:
            tm_name = record.get("trademark_name") or "WORD MARK"
            pil_img = self._create_wordmark_image(tm_name)
            pil_img.save(target_path, "JPEG", quality=85)
            return rel_path
        except Exception:
            return None

    def _generate_wordmark_plate(
        self,
        trademark_name: str,
        app_number: str,
        journal_no: str,
        images_dir: Path
    ) -> Optional[str]:
        app_num_clean = re.sub(r'[^\w\-]', '_', app_number)
        img_filename = f"{app_num_clean}.jpg"
        target_path = images_dir / img_filename
        rel_path = f"images/{journal_no}/{img_filename}"

        if target_path.exists():
            return rel_path

        try:
            pil_img = self._create_wordmark_image(trademark_name)
            pil_img.save(target_path, "JPEG", quality=95, optimize=True)
            return rel_path
        except Exception:
            return None

    def _create_wordmark_image(self, text: str) -> Image.Image:
        """
        Creates a clean, bold, high-resolution specimen image plate for wordmark trademarks.
        """
        width = 600
        height = 250
        img = Image.new("RGB", (width, height), (255, 255, 255))
        draw = ImageDraw.Draw(img)

        # Draw clean light gray border
        draw.rectangle([5, 5, width - 6, height - 6], outline=(220, 224, 230), width=2)

        # Choose font
        font = None
        font_names = [
            "arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans.ttf",
            "LiberationSans-Bold.ttf", "LiberationSans-Regular.ttf"
        ]
        font_size = 32
        for fn in font_names:
            try:
                font = ImageFont.truetype(fn, font_size)
                break
            except Exception:
                continue

        if not font:
            font = ImageFont.load_default()

        # Word wrap if text is long
        clean_text = text.strip()
        lines = []
        words = clean_text.split()
        cur_line = []
        for w in words:
            cur_line.append(w)
            bbox = draw.textbbox((0, 0), " ".join(cur_line), font=font)
            if bbox[2] - bbox[0] > width - 60 and len(cur_line) > 1:
                cur_line.pop()
                lines.append(" ".join(cur_line))
                cur_line = [w]
        if cur_line:
            lines.append(" ".join(cur_line))

        # Vertical centering
        line_height = font_size + 8
        total_text_h = len(lines) * line_height
        y = max(20, (height - total_text_h) // 2)

        for line in lines:
            bbox = draw.textbbox((0, 0), line, font=font)
            line_w = bbox[2] - bbox[0]
            x = max(20, (width - line_w) // 2)
            draw.text((x, y), line, fill=(20, 24, 33), font=font)
            y += line_height

        return img

    def _parse_page_text(self, text: str, page_num: int) -> Optional[Dict]:
        """
        Parses text of a single journal page into structured trademark attributes.
        Supports both modern bilingual official format (Journal 2200+) and legacy single-line format.
        """
        if not text:
            return None

        # 1. Primary: Modern Official Bilingual Format (e.g., Journal 2284, 2250, etc.)
        m_app = re.search(r'Application\s*Number\s*:\s*(\d{6,8})', text, re.IGNORECASE)
        if not m_app:
            m_app = re.search(r'Application\s*Number\s*:\s*\n\s*(\d{6,8})', text, re.IGNORECASE)
        if not m_app:
            m_app = re.search(r'(\b\d{7,8}\b)\s*[\r\n]+\s*(?:आवेदन|Date of Filing)', text, re.IGNORECASE)

        if m_app:
            app_num = m_app.group(1).strip()

            # Date of filing
            m_date = re.search(r'Date\s*of\s*Filing\s*:\s*([\d\-/]+)', text, re.IGNORECASE)
            if not m_date:
                m_date = re.search(r'Date\s*of\s*Filing\s*:\s*\n\s*([\d\-/]+)', text, re.IGNORECASE)
            filing_date = self._parse_date(m_date.group(1).strip()) if m_date else None

            # Class
            m_cls = re.search(r'Class\s*\n\s*(\d+)', text, re.IGNORECASE)
            if not m_cls:
                m_cls = re.search(r'Class\s*:\s*(\d+)', text, re.IGNORECASE)
            if not m_cls:
                m_cls = re.search(r'\bClass\s+(\d+)\b', text, re.IGNORECASE)
            class_num = int(m_cls.group(1)) if m_cls else None

            # Applicant Name
            m_app_name = re.search(r'Proprietor\s*/\s*Applicant\s*\n\s*([^\n\r]+)', text, re.IGNORECASE)
            applicant_name = m_app_name.group(1).strip() if m_app_name else None

            # Applicant Address
            m_addr = re.search(r'Proprietor\s*/\s*Applicant\s*Address\s*\n\s*([^\n\r]+(?:\n[^\n\r]+)?)', text, re.IGNORECASE)
            applicant_address = m_addr.group(1).strip().replace("\n", " ") if m_addr else None

            # Applicant Type
            m_type = re.search(r'Type\s*of\s*Applicant\s*\n\s*([^\n\r]+)', text, re.IGNORECASE)
            applicant_type = m_type.group(1).strip() if m_type else None

            # Used Since
            m_used = re.search(r'Used\s*Since\s*\n\s*([^\n\r]+)', text, re.IGNORECASE)
            used_since = m_used.group(1).strip() if m_used else None

            # Office / Jurisdiction
            m_jur = re.search(r'Jurisdiction\s*\n\s*([^\n\r]+)', text, re.IGNORECASE)
            office_location = m_jur.group(1).strip() if m_jur else None

            # Goods / Services
            m_goods = re.search(r'Goods\s*/\s*Services\s*\n\s*(.*?)(?=\n[^\n]*Used Since|\Z)', text, re.IGNORECASE | re.DOTALL)
            goods_services = m_goods.group(1).strip().replace("\n", " ") if m_goods else None

            # Associated with
            m_assoc = re.search(r'Condition\s*And\s*Restriction\s*\n\s*([^\n\r]+)', text, re.IGNORECASE)
            associated_with = m_assoc.group(1).strip() if m_assoc else None

            # Trademark Name / Advertised Trade Mark
            m_tm = re.search(r'Advertised\s*Trade\s*Mark\s*\n\s*([^\n\r]+)', text, re.IGNORECASE)
            advertised_tm = m_tm.group(1).strip() if m_tm else ''
            if re.match(r'^\d+$', advertised_tm):
                advertised_tm = ''
            trademark_name = advertised_tm or applicant_name or f"TM-{app_num}"

            return {
                "application_number": app_num,
                "filing_date": filing_date,
                "class_number": class_num,
                "trademark_name": trademark_name,
                "applicant_name": applicant_name,
                "applicant_address": applicant_address,
                "applicant_type": applicant_type,
                "attorney_name": None,
                "attorney_address": None,
                "associated_with": associated_with,
                "used_since": used_since,
                "office_location": office_location,
                "goods_services": goods_services,
                "page_number": page_num,
            }

        # 2. Secondary: Legacy single-line format
        lines = [l.strip() for l in text.split("\n") if l.strip()]
        if not lines:
            return None

        # Look for application number: 7-10 digits followed by DD/MM/YYYY
        app_idx = -1
        app_match = None
        for idx, line in enumerate(lines):
            m = re.search(r'(\b\d{7,10}\b)\s+(\d{2}/\d{2}/\d{4})', line)
            if m:
                app_idx = idx
                app_match = m
                break

        if not app_match:
            return None

        app_num = app_match.group(1)
        filing_date = self._parse_date(app_match.group(2))

        # Class number
        class_num = None
        for line in lines[:min(6, len(lines))]:
            m_cls = re.search(r'\bClass\s+(\d+)\b', line, re.IGNORECASE)
            if m_cls:
                class_num = int(m_cls.group(1))
                break

        # Priority info and trademark name before application number
        priority_parts = []
        tm_lines = []
        is_in_priority = False

        for l in lines[:app_idx]:
            if re.search(r'Trade\s*Marks?\s*Journal', l, re.IGNORECASE) or re.search(r'International\s+Registration', l, re.IGNORECASE):
                continue
            if re.match(r'^\d+$', l) or re.match(r'^Class\s+\d+$', l, re.IGNORECASE):
                continue

            if re.search(r'Priority\s+claimed', l, re.IGNORECASE):
                is_in_priority = True
                priority_parts.append(l)
                continue

            if is_in_priority:
                if re.search(r'Application\s*No', l, re.IGNORECASE) or re.match(r'^[;\s\w\.\-]+$', l):
                    priority_parts.append(l)
                    if ';' in l:
                        is_in_priority = False
                    continue
                else:
                    is_in_priority = False

            if re.search(r'Application\s*No', l, re.IGNORECASE):
                priority_parts.append(l)
                continue

            tm_lines.append(l)

        trademark_name = " ".join(tm_lines).strip() if tm_lines else None
        priority_str = " ".join(priority_parts).strip() if priority_parts else None

        # Parse lines after application number
        after_lines = lines[app_idx + 1:]
        applicant_name = None
        applicant_address = []
        applicant_type = None
        attorney_name = None
        attorney_address = []
        associated_with_parts = []

        if priority_str:
            associated_with_parts.append(f"Priority: {priority_str}")

        used_since = None
        office_location = None
        goods_services = []

        state = "APPLICANT"
        type_keywords = [
            'INDIVIDUAL', 'PARTNERSHIP FIRM', 'PARTNERSHIP', 'PRIVATE LIMITED', 'LIMITED COMPANY',
            'LLP', 'PROPRIETORSHIP FIRM', 'PROPRIETORSHIP', 'BODY INCORPORATE', 'HUF', 'SOLE PROPRIETOR',
            'COMPANY', 'SOCIETY', 'TRUST', 'GMBH', 'INC', 'CORPORATION', 'LIMITED', 'LTD'
        ]
        cities = ['MUMBAI', 'DELHI', 'KOLKATA', 'CHENNAI', 'AHMEDABAD']

        for line in after_lines:
            if re.match(r'^\d+$', line):
                continue

            intl_match = re.search(r'\[?International Registration No\.?\s*:\s*([^\]\)]+)\]?', line, re.IGNORECASE)
            if intl_match:
                associated_with_parts.append(f"IR No: {intl_match.group(1).strip()}")
                continue

            if re.search(r'Address for service in India/(Attorney|Agents)\s*address:', line, re.IGNORECASE):
                state = "ATTORNEY"
                continue

            used_m = re.search(r'Used Since\s*:?\s*(\d{2}/\d{2}/\d{4})', line, re.IGNORECASE)
            if used_m:
                used_since = used_m.group(1)
                state = "OFFICE"
                continue
            elif 'Proposed to be Used' in line or 'Proposed to be used' in line:
                used_since = 'Proposed to be used'
                state = "OFFICE"
                continue

            if line.upper() in cities:
                office_location = line.upper()
                state = "GOODS"
                continue

            if state == "APPLICANT":
                if line.startswith("IR DIVISION") or "International Registration" in line:
                    continue
                if not applicant_name:
                    applicant_name = line
                    for kw in ['GMBH', 'INC', 'CORP', 'CORPORATION', 'AG', 'LIMITED', 'LTD', 'PVT LTD', 'PRIVATE LIMITED', 'LLP']:
                        if re.search(rf'\b{re.escape(kw)}\b', line, re.IGNORECASE):
                            applicant_type = kw.title()
                            break
                else:
                    is_type = False
                    for kw in type_keywords:
                        if re.search(rf'\b{re.escape(kw)}\b', line, re.IGNORECASE):
                            applicant_type = line
                            is_type = True
                            break
                    if not is_type:
                        applicant_address.append(line)

            elif state == "ATTORNEY":
                if not attorney_name:
                    attorney_name = line
                else:
                    attorney_address.append(line)

            elif state == "OFFICE":
                found_city = False
                for c in cities:
                    if c in line.upper():
                        office_location = c
                        found_city = True
                        break
                state = "GOODS"
                if not found_city:
                    goods_services.append(line)

            elif state == "GOODS":
                if not class_num:
                    m_cl = re.search(r'\bCl(?:ass)?\.?\s*(\d+)\b', line, re.IGNORECASE)
                    if m_cl:
                        class_num = int(m_cl.group(1))
                if not line.startswith("IT IS A CONDITION") and not line.startswith("THIS IS SUBJECT TO"):
                    goods_services.append(line)

        if not class_num and goods_services:
            for g in goods_services[:5]:
                m_cl = re.search(r'\bCl(?:ass)?\.?\s*(\d+)\b', g, re.IGNORECASE)
                if m_cl:
                    class_num = int(m_cl.group(1))
                    break

        if not trademark_name:
            trademark_name = "DEVICE MARK"

        return {
            "application_number": app_num,
            "filing_date": filing_date,
            "trademark_name": trademark_name,
            "applicant_name": applicant_name or "Unknown",
            "applicant_address": ", ".join(applicant_address) if applicant_address else None,
            "applicant_type": applicant_type,
            "class_number": class_num,
            "attorney_name": attorney_name,
            "attorney_address": ", ".join(attorney_address) if attorney_address else None,
            "associated_with": " | ".join(associated_with_parts) if associated_with_parts else None,
            "used_since": used_since,
            "office_location": office_location,
            "goods_services": " ".join(goods_services) if goods_services else None,
            "page_number": page_num,
            "image_path": None,
            "raw_text": text[:3000]
        }

    def _parse_date(self, date_str: str) -> Optional[datetime.date]:
        try:
            return datetime.strptime(date_str.strip(), "%d/%m/%Y").date()
        except Exception:
            return None
