import io
import re
from typing import List, Dict, Any, Optional
import pandas as pd
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.models.db_models import TrademarkApplication
from app.services.extraction_service import ExtractionService
from app.services.storage_service import validate_application_number_path
from app.logger import app_logger
from app.exceptions import TrademarkApiException, RecordNotFoundException


class BulkExtractionService:
    def __init__(self, extraction_service: Optional[ExtractionService] = None):
        self.extraction_service = extraction_service or ExtractionService()

    def parse_application_numbers_from_file(self, filename: str, content: bytes) -> List[str]:
        """
        Extracts all valid trademark application numbers from Excel, CSV, or Text file.
        Searches column headers or scans all cells for 5-8 digit application numbers.
        Deduplicates while preserving original file order.
        """
        app_numbers = []
        lower_name = filename.lower()

        try:
            if lower_name.endswith((".xlsx", ".xls")):
                df = pd.read_excel(io.BytesIO(content), dtype=str)
                app_numbers = self._extract_from_dataframe(df)
            elif lower_name.endswith(".csv"):
                try:
                    df = pd.read_csv(io.BytesIO(content), dtype=str, encoding="utf-8")
                except UnicodeDecodeError:
                    df = pd.read_csv(io.BytesIO(content), dtype=str, encoding="latin-1")
                app_numbers = self._extract_from_dataframe(df)
            else:
                # Text file or other format: scan whole text with regex
                text = content.decode("utf-8", errors="ignore")
                matches = re.findall(r"\b\d{6,8}\b", text)
                app_numbers = [m.strip() for m in matches if m.strip()]

        except Exception as e:
            app_logger.error(f"Error parsing uploaded file '{filename}': {e}", exc_info=True)
            raise ValueError(f"Could not parse file '{filename}': {str(e)}")

        # Deduplicate while preserving order
        unique_numbers = []
        seen = set()
        for num in app_numbers:
            clean = str(num).strip()
            # Must be digits and typically 6 to 8 chars (e.g. 7044535)
            if clean.isdigit() and 5 <= len(clean) <= 8 and clean not in seen:
                seen.add(clean)
                unique_numbers.append(clean)

        return unique_numbers

    def _extract_from_dataframe(self, df: pd.DataFrame) -> List[str]:
        """Helper to extract numbers from a pandas DataFrame."""
        extracted = []

        # Step 1: Check if any column name specifically mentions trademark / application number
        target_col = None
        for col in df.columns:
            clean_col = str(col).lower().replace(" ", "").replace("_", "")
            if any(k in clean_col for k in ["trademark", "appnumber", "appno", "application", "tmno"]):
                target_col = col
                break

        if target_col is not None:
            for val in df[target_col].dropna():
                clean_val = str(val).split(".")[0].strip()  # handle float strings like 7044535.0
                if clean_val.isdigit():
                    extracted.append(clean_val)
                else:
                    m = re.search(r"\b\d{6,8}\b", clean_val)
                    if m:
                        extracted.append(m.group(0))
            return extracted

        # Step 2: Otherwise, check first column
        if not df.empty:
            first_col = df.columns[0]
            for val in df[first_col].dropna():
                clean_val = str(val).split(".")[0].strip()
                if clean_val.isdigit() and 5 <= len(clean_val) <= 8:
                    extracted.append(clean_val)

        # Step 3: If still empty, scan all cells in the entire dataframe
        if not extracted:
            for col in df.columns:
                for val in df[col].dropna():
                    matches = re.findall(r"\b\d{6,8}\b", str(val).split(".")[0].strip())
                    extracted.extend(matches)

        return extracted

    def process_bulk_applications(
        self,
        application_numbers: List[str],
        db: Session,
        force_refresh: bool = False,
        base_url: str = "",
        max_limit: int = 500
    ) -> Dict[str, Any]:
        """
        Processes a list of application numbers sequentially or in controlled batches.
        Uses database cache first when force_refresh=False to minimize server and portal load.
        """
        targets = application_numbers[:max_limit]
        results = []
        errors = []

        for idx, app_no in enumerate(targets, 1):
            try:
                clean_app_no = validate_application_number_path(app_no)
                
                # Check DB cache first if not forced
                source = "live_portal"
                if not force_refresh:
                    existing = db.scalar(
                        select(TrademarkApplication).where(TrademarkApplication.application_number == clean_app_no)
                    )
                    if existing and existing.modal_data:
                        source = "database_cache"
                        res_obj = self.extraction_service.format_trademark_response(existing, base_url=base_url)
                        res_dict = res_obj.model_dump() if hasattr(res_obj, "model_dump") else res_obj.dict()
                        res_dict["source"] = source
                        results.append(res_dict)
                        continue

                # Scrape live from IP India portal
                res_obj = self.extraction_service.extract_single_application(
                    app_no=clean_app_no,
                    db=db,
                    download_documents=False,
                    force_refresh=force_refresh,
                    base_url=base_url
                )
                res_dict = res_obj.model_dump() if hasattr(res_obj, "model_dump") else res_obj.dict()
                res_dict["source"] = source
                results.append(res_dict)

            except RecordNotFoundException:
                errors.append({
                    "application_number": app_no,
                    "error": f"Trademark application #{app_no} not found on official IP India portal."
                })
            except Exception as e:
                app_logger.warning(f"Error processing #{app_no} in bulk extraction: {e}")
                errors.append({
                    "application_number": app_no,
                    "error": str(e)
                })

        return {
            "total_requested": len(targets),
            "successful_count": len(results),
            "failed_count": len(errors),
            "data": results,
            "errors": errors
        }
