import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Optional, Dict, Any

from app.database import get_db_context
from app.models.db_models import ApiHitLog, ScraperAuditLog, SystemErrorLog
from app.logger import app_logger, scraper_logger

# Thread pool for asynchronous, non-blocking PostgreSQL log persistence
_log_executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="DbLogWorker")


def extract_app_no_from_path(path: str) -> Optional[str]:
    """Helper to extract application numbers from URLs."""
    match = re.search(r"/(?:record|status|sync|extract|documents)/([0-9]{4,10})", path, flags=re.IGNORECASE)
    if match:
        return match.group(1)
    return None


def _async_save_api_hit(
    method: str,
    path: str,
    status_code: int,
    client_ip: str,
    latency_ms: float,
    request_id: Optional[str] = None,
    application_number: Optional[str] = None,
    user_agent: Optional[str] = None
):
    try:
        if not application_number:
            application_number = extract_app_no_from_path(path)

        with get_db_context() as db:
            log_entry = ApiHitLog(
                request_id=request_id[:64] if request_id else None,
                method=method[:16],
                path=path[:256],
                status_code=status_code,
                client_ip=client_ip[:64],
                latency_ms=int(round(latency_ms)),
                application_number=application_number,
                user_agent=user_agent[:512] if user_agent else None
            )
            db.add(log_entry)
            db.commit()
    except Exception:
        pass


def _async_save_error(
    error_type: str,
    error_message: str,
    request_id: Optional[str] = None,
    endpoint: Optional[str] = None,
    application_number: Optional[str] = None,
    stack_trace: Optional[str] = None,
    context_data: Optional[Dict[str, Any]] = None
):
    try:
        with get_db_context() as db:
            err_entry = SystemErrorLog(
                request_id=request_id[:64] if request_id else None,
                error_type=error_type[:128],
                error_message=error_message,
                endpoint=endpoint[:256] if endpoint else None,
                application_number=application_number,
                stack_trace=stack_trace,
                context_data=context_data
            )
            db.add(err_entry)
            db.commit()
    except Exception:
        pass


def _async_save_scraper_event(
    action: str,
    status: str,
    message: str,
    request_id: Optional[str] = None,
    application_number: Optional[str] = None,
    account_used: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
    duration_ms: Optional[float] = None
):
    try:
        with get_db_context() as db:
            audit_entry = ScraperAuditLog(
                request_id=request_id[:64] if request_id else None,
                action=action[:128],
                status=status[:32],
                message=message,
                application_number=application_number,
                account_used=account_used[:128] if account_used else None,
                details=details,
                duration_ms=int(round(duration_ms)) if duration_ms is not None else None
            )
            db.add(audit_entry)
            db.commit()
    except Exception:
        pass


# Public non-blocking Logging Interface

def log_api_hit(
    method: str,
    path: str,
    status_code: int,
    client_ip: str,
    latency_ms: float,
    request_id: Optional[str] = None,
    application_number: Optional[str] = None,
    user_agent: Optional[str] = None
):
    """Logs API request to PostgreSQL api_hit_logs table asynchronously."""
    _log_executor.submit(
        _async_save_api_hit,
        method, path, status_code, client_ip, latency_ms, request_id, application_number, user_agent
    )


def log_system_error(
    error_type: str,
    error_message: str,
    request_id: Optional[str] = None,
    endpoint: Optional[str] = None,
    application_number: Optional[str] = None,
    stack_trace: Optional[str] = None,
    context_data: Optional[Dict[str, Any]] = None
):
    """Logs errors to PostgreSQL system_error_logs table asynchronously."""
    _log_executor.submit(
        _async_save_error,
        error_type, error_message, request_id, endpoint, application_number, stack_trace, context_data
    )


def log_scraper_event(
    action: str,
    status: str,
    message: str,
    request_id: Optional[str] = None,
    application_number: Optional[str] = None,
    account_used: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
    duration_ms: Optional[float] = None
):
    """Logs scraper actions to PostgreSQL scraper_audit_logs table asynchronously."""
    _log_executor.submit(
        _async_save_scraper_event,
        action, status, message, request_id, application_number, account_used, details, duration_ms
    )
