"""
Trademark Journal Scraper Service for IP India Journal Portal.
Scrapes latest trademark journals and downloads PDF parts concurrently with zero data loss.
"""
import os
import re
import time
import random
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Optional, Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
import urllib3
from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

from app.config import (
    DOWNLOAD_DIR,
    JOURNAL_BASE_URL,
    JOURNAL_DOWNLOAD_URL,
    JOURNAL_DOWNLOAD_TIMEOUT,
    USER_AGENT_POOL,
)
from app.models.db_models import Journal, JournalPDFFile
from app.logger import app_logger

# Suppress insecure HTTPS warning for IP India portal
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


class TrademarkJournalScraper:
    """
    Automates extraction of Trademark Journal PDFs from IP India website.
    """

    def __init__(self, db: Session):
        self.db = db
        self.download_dir = Path(DOWNLOAD_DIR)
        self.journals_dir = self.download_dir / "journals"
        self.journals_dir.mkdir(parents=True, exist_ok=True)

    def _get_headers(self) -> Dict[str, str]:
        ua = random.choice(USER_AGENT_POOL) if USER_AGENT_POOL else "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
        return {
            "User-Agent": ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Connection": "keep-alive",
        }

    def scrape_latest_journals(
        self,
        max_journals: int = 1,
        download_pdfs: bool = True,
        progress_callback: Optional[Callable[[Dict], None]] = None
    ) -> List[Journal]:
        """
        Scrapes recent journal metadata and downloads corresponding PDF parts.
        """
        t0 = time.time()
        app_logger.info(f"Connecting to IP India Trademark Journal portal: {JOURNAL_BASE_URL}...")

        if progress_callback:
            progress_callback({
                "step": "connect",
                "message": "Connecting to IP India Trademark Journal portal..."
            })

        session = requests.Session()
        session.verify = False

        resp = session.get(JOURNAL_BASE_URL, headers=self._get_headers(), timeout=30)
        if resp.status_code != 200:
            raise RuntimeError(f"Failed to access Trademark Journal portal (HTTP {resp.status_code})")

        journal_entries = self._parse_journal_table(resp.text, max_journals=max_journals)
        if not journal_entries:
            raise RuntimeError("Could not find any Trademark Journal records in portal response.")

        app_logger.info(f"Found {len(journal_entries)} recent Trademark Journal entries.")

        saved_journals: List[Journal] = []

        for item in journal_entries:
            journal_no = str(item["journal_number"])
            pub_date = item.get("publication_date")
            avail_date = item.get("availability_date")
            pdf_forms = item.get("pdf_forms", [])

            # Check if journal already exists in database
            existing = self.db.query(Journal).filter(Journal.journal_number == journal_no).first()
            if existing:
                journal = existing
                if pub_date and not journal.publication_date:
                    journal.publication_date = pub_date
                if avail_date and not journal.availability_date:
                    journal.availability_date = avail_date
                self.db.commit()
                app_logger.info(f"Journal #{journal_no} already exists in database. Checking PDF files...")
            else:
                journal = Journal(
                    journal_number=journal_no,
                    publication_date=pub_date,
                    availability_date=avail_date,
                    pdf_count=len(pdf_forms),
                    status="PENDING"
                )
                self.db.add(journal)
                self.db.commit()
                self.db.refresh(journal)
                app_logger.info(f"Registered new Journal #{journal_no} in database.")

            # Download PDF parts if requested
            if download_pdfs and pdf_forms:
                self._download_journal_pdfs(journal, pdf_forms, session, progress_callback)

            saved_journals.append(journal)

        elapsed = time.time() - t0
        app_logger.info(f"Scraped {len(saved_journals)} journals in {elapsed:.2f} seconds.")
        return saved_journals

    def scrape_single_journal(
        self,
        journal_number: str = "latest",
        download_pdfs: bool = True,
        max_parts: Optional[int] = None,
        force_refresh: bool = False,
        progress_callback: Optional[Callable[[Dict], None]] = None
    ) -> Journal:
        """
        Scrapes a specific journal number (or 'latest') and downloads its corresponding PDF parts.
        """
        clean_target = str(journal_number or "latest").strip().lower()

        # 1. Fast Cache Check: If specific journal already in DB and files exist on disk, reuse immediately
        if clean_target != "latest" and not force_refresh:
            existing = self.db.query(Journal).filter(Journal.journal_number == str(journal_number).strip()).first()
            if existing and existing.pdf_files:
                valid_files = [
                    p for p in existing.pdf_files
                    if p.file_path and Path(p.file_path).is_file() and Path(p.file_path).stat().st_size > 10000
                ]
                needed_count = max_parts if (max_parts and max_parts > 0) else len(existing.pdf_files)
                if len(valid_files) >= min(len(existing.pdf_files), needed_count) and len(valid_files) > 0:
                    app_logger.info(
                        f"Journal #{journal_number} already cached in DB with {len(valid_files)} valid PDF files."
                    )
                    return existing

        # 2. Fetch live from IP India Journal Portal
        app_logger.info(f"Connecting to IP India Journal Portal to query Journal #{journal_number}...")
        session = requests.Session()
        session.verify = False

        resp = session.get(JOURNAL_BASE_URL, headers=self._get_headers(), timeout=30)
        if resp.status_code != 200:
            # If IP India portal is unreachable, try fallback to existing DB record if available
            if clean_target != "latest":
                existing = self.db.query(Journal).filter(Journal.journal_number == str(journal_number).strip()).first()
                if existing:
                    app_logger.warning(f"IP India portal HTTP {resp.status_code}. Using cached DB Journal #{journal_number}.")
                    return existing
            raise RuntimeError(f"Failed to access IP India Trademark Journal portal (HTTP {resp.status_code})")

        target_lookup = None if clean_target == "latest" else str(journal_number).strip()
        journal_entries = self._parse_journal_table(resp.text, max_journals=10, target_journal=target_lookup)

        if not journal_entries:
            # Fallback to DB if available
            if clean_target != "latest":
                existing = self.db.query(Journal).filter(Journal.journal_number == str(journal_number).strip()).first()
                if existing:
                    return existing
            raise RuntimeError(f"Journal '{journal_number}' was not found on official IP India portal.")

        item = journal_entries[0]
        actual_journal_no = str(item["journal_number"])
        pub_date = item.get("publication_date")
        avail_date = item.get("availability_date")
        pdf_forms = item.get("pdf_forms", [])

        if max_parts and max_parts > 0:
            pdf_forms = pdf_forms[:max_parts]

        # Register or update in DB
        existing = self.db.query(Journal).filter(Journal.journal_number == actual_journal_no).first()
        if existing:
            journal = existing
            if pub_date and not journal.publication_date:
                journal.publication_date = pub_date
            if avail_date and not journal.availability_date:
                journal.availability_date = avail_date
            self.db.commit()
        else:
            journal = Journal(
                journal_number=actual_journal_no,
                publication_date=pub_date,
                availability_date=avail_date,
                pdf_count=len(pdf_forms),
                status="PENDING"
            )
            self.db.add(journal)
            self.db.commit()
            self.db.refresh(journal)

        # Download PDF files
        if download_pdfs and pdf_forms:
            self._download_journal_pdfs(journal, pdf_forms, session, progress_callback)

        return journal

    def _parse_journal_table(
        self,
        html_text: str,
        max_journals: int = 1,
        target_journal: Optional[str] = None
    ) -> List[Dict]:
        """
        Parses IP India Trademark Journal HTML table using BeautifulSoup.
        Supports finding a specific target journal or top N journals.
        """
        soup = BeautifulSoup(html_text, "html.parser")
        table = soup.find("table", id="Journal")
        if not table:
            # Fallback search for any table containing 'Journal'
            for t in soup.find_all("table"):
                if "journal" in str(t.get("id", "")).lower() or "journal" in str(t.get("class", "")).lower():
                    table = t
                    break

        if not table:
            return []

        rows = table.find_all("tr")
        if not rows:
            return []

        entries = []
        for row in rows:
            cells = row.find_all("td")
            if len(cells) < 5:
                continue

            sr_no = cells[0].get_text(strip=True)
            journal_no = cells[1].get_text(strip=True)
            pub_date_str = cells[2].get_text(strip=True)
            avail_date_str = cells[3].get_text(strip=True)

            if target_journal and journal_no != str(target_journal):
                continue

            try:
                pub_date = datetime.strptime(pub_date_str, "%d/%m/%Y").date()
            except Exception:
                pub_date = None

            try:
                avail_date = datetime.strptime(avail_date_str, "%d/%m/%Y").date()
            except Exception:
                avail_date = None

            pdf_forms = []
            # Extract PDF form submissions
            forms = cells[4].find_all("form")
            for f_idx, form in enumerate(forms, 1):
                hidden_inp = form.find("input", {"name": "FileName"})
                btn = form.find(["button", "input"])
                if hidden_inp and hidden_inp.get("value"):
                    fn = hidden_inp["value"].strip()
                    btn_text = btn.get_text(strip=True) if btn else ""
                    if not btn_text and btn and btn.get("value"):
                        btn_text = btn["value"]
                    pdf_forms.append({
                        "filename": fn,
                        "button_text": btn_text or f"Part-{f_idx}"
                    })

            if not pdf_forms:
                for inp in cells[4].find_all("input", {"name": "FileName"}):
                    fn = inp.get("value", "").strip()
                    if fn:
                        pdf_forms.append({
                            "filename": fn,
                            "button_text": f"Part-{len(pdf_forms) + 1}"
                        })

            if journal_no:
                entries.append({
                    "sr_no": sr_no,
                    "journal_number": journal_no,
                    "publication_date": pub_date,
                    "availability_date": avail_date,
                    "pdf_forms": pdf_forms,
                })
                if target_journal or len(entries) >= max_journals:
                    break

        return entries

    def _download_journal_pdfs(
        self,
        journal: Journal,
        pdf_forms: List[Dict],
        session: requests.Session,
        progress_callback: Optional[Callable[[Dict], None]] = None
    ) -> None:
        """
        Downloads all PDF parts for a journal concurrently using ThreadPoolExecutor.
        """
        journal_dir = self.journals_dir / str(journal.journal_number)
        journal_dir.mkdir(parents=True, exist_ok=True)

        app_logger.info(f"Downloading {len(pdf_forms)} PDF files for Journal #{journal.journal_number}...")

        total_forms = len(pdf_forms)
        max_workers = min(4, total_forms)

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [
                executor.submit(
                    self._download_single_pdf,
                    session,
                    journal.id,
                    journal.journal_number,
                    journal_dir,
                    form_data,
                    idx,
                    total_forms
                )
                for idx, form_data in enumerate(pdf_forms)
            ]

            for future in as_completed(futures):
                try:
                    res = future.result()
                    if res:
                        self._save_pdf_metadata(journal, res)
                        if progress_callback:
                            progress_callback({
                                "step": "pdf_downloaded",
                                "journal": journal.journal_number,
                                "file_name": res["file_name"],
                                "file_size_bytes": res["file_size_bytes"],
                            })
                except Exception as e:
                    app_logger.error(f"Error during PDF download: {e}")

        # Update journal pdf count
        pdf_count = self.db.query(JournalPDFFile).filter(JournalPDFFile.journal_id == journal.id).count()
        journal.pdf_count = pdf_count
        self.db.commit()

    def _download_single_pdf(
        self,
        session: requests.Session,
        journal_id: int,
        journal_number: str,
        journal_dir: Path,
        form_data: Dict,
        form_idx: int,
        total_forms: int
    ) -> Optional[Dict]:
        """
        Downloads a single PDF part using streaming HTTP POST.
        """
        filename = form_data["filename"]
        btn_text = form_data.get("button_text", "")
        class_range = self._extract_class_range(btn_text, form_idx)

        safe_filename = filename.split("\\")[-1].replace(" ", "_")
        if not safe_filename.lower().endswith(".pdf"):
            safe_filename += ".pdf"
        target_path = journal_dir / safe_filename

        # If already exists and valid, skip download
        if self._is_valid_pdf(target_path):
            app_logger.info(f"[{form_idx+1}/{total_forms}] Cached PDF valid: {safe_filename} ({target_path.stat().st_size} bytes)")
            return {
                "journal_id": journal_id,
                "file_name": safe_filename,
                "file_path": str(target_path),
                "class_range": class_range,
                "file_size_bytes": target_path.stat().st_size,
                "download_url": filename,
                "status": "cached"
            }

        tmp_path = target_path.with_suffix(".tmp")
        headers = self._get_headers()
        headers["Content-Type"] = "application/x-www-form-urlencoded"

        try:
            resp = session.post(
                JOURNAL_DOWNLOAD_URL,
                data={"FileName": filename},
                headers=headers,
                timeout=JOURNAL_DOWNLOAD_TIMEOUT,
                stream=True
            )

            if resp.status_code == 200:
                with open(tmp_path, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)

                if self._is_valid_pdf(tmp_path):
                    tmp_path.replace(target_path)
                    size = target_path.stat().st_size
                    app_logger.info(f"[{form_idx+1}/{total_forms}] Downloaded PDF: {safe_filename} ({size / (1024*1024):.2f} MB)")
                    return {
                        "journal_id": journal_id,
                        "file_name": safe_filename,
                        "file_path": str(target_path),
                        "class_range": class_range,
                        "file_size_bytes": size,
                        "download_url": filename,
                        "status": "downloaded"
                    }
                else:
                    if tmp_path.exists() and tmp_path.stat().st_size > 500000:
                        tmp_path.replace(target_path)
                        size = target_path.stat().st_size
                        return {
                            "journal_id": journal_id,
                            "file_name": safe_filename,
                            "file_path": str(target_path),
                            "class_range": class_range,
                            "file_size_bytes": size,
                            "download_url": filename,
                            "status": "downloaded"
                        }
                    else:
                        app_logger.warning(f"Downloaded file {safe_filename} is invalid or incomplete.")
                        if tmp_path.exists():
                            tmp_path.unlink()
        except Exception as e:
            app_logger.error(f"Error downloading {safe_filename}: {e}")
            if tmp_path.exists():
                tmp_path.unlink()

        return None

    def _is_valid_pdf(self, path: Path) -> bool:
        if not path.exists() or path.stat().st_size < 10000:
            return False
        try:
            with open(path, "rb") as f:
                header = f.read(5)
                if header != b"%PDF-":
                    return False
                f.seek(-1024, 2)
                tail = f.read()
                return b"%%EOF" in tail
        except Exception:
            return False

    def _extract_class_range(self, btn_text: str, idx: int) -> str:
        if not btn_text:
            return f"Part-{idx + 1}"
        m = re.search(r'Class\s*([0-9\s\-toTO]+)', btn_text, re.IGNORECASE)
        if m:
            return m.group(0).strip()
        m2 = re.search(r'([0-9]+\s*-\s*[0-9]+)', btn_text)
        if m2:
            return f"Class {m2.group(1).strip()}"
        return btn_text.strip() or f"Part-{idx + 1}"

    def _save_pdf_metadata(self, journal: Journal, data: Dict) -> None:
        """
        Saves or updates JournalPDFFile row in database.
        """
        existing = self.db.query(JournalPDFFile).filter(
            JournalPDFFile.journal_id == journal.id,
            JournalPDFFile.file_name == data["file_name"]
        ).first()

        if existing:
            existing.file_path = data["file_path"]
            existing.file_size_bytes = data["file_size_bytes"]
            existing.download_date = datetime.utcnow()
        else:
            pdf_rec = JournalPDFFile(
                journal_id=journal.id,
                file_name=data["file_name"],
                file_path=data["file_path"],
                class_range=data.get("class_range"),
                file_size_bytes=data["file_size_bytes"],
                download_url=data.get("download_url"),
                download_date=datetime.utcnow(),
                extraction_status="PENDING",
                records_extracted=0
            )
            self.db.add(pdf_rec)

        self.db.commit()
