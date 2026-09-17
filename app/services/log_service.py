import re
import contextvars
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Optional, Dict, Any

from app.database import get_db_context
from app.models.db_models import ApiHitLog, ScraperAuditLog, SystemErrorLog
from app.logger import app_logger, scraper_logger

# Thread pool for asynchronous, non-blocking PostgreSQL log persistence
_log_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="DbLogWorker")

# Context variables for automatic distributed tracing across async tasks
_current_request_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("current_request_id", default=None)
_current_app_no: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("current_app_no", default=None)


def set_request_context(request_id: Optional[str] = None, application_number: Optional[str] = None):
    """Sets ambient request_id and application_number for the current async execution context."""
    if request_id:
        _current_request_id.set(request_id)
    if application_number:
        _current_app_no.set(application_number)


def get_current_request_id() -> Optional[str]:
    """Retrieves current request_id from execution context."""
    return _current_request_id.get()


def get_current_app_no() -> Optional[str]:
    """Retrieves current application_number from execution context."""
    return _current_app_no.get()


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
        req_id = request_id or get_current_request_id()
        app_no = application_number or extract_app_no_from_path(path) or get_current_app_no()

        with get_db_context() as db:
            log_entry = ApiHitLog(
                request_id=req_id[:64] if req_id else None,
                method=method[:16],
                path=path[:256],
                status_code=status_code,
                client_ip=client_ip[:64],
                latency_ms=int(round(latency_ms)),
                application_number=app_no,
                user_agent=user_agent[:512] if user_agent else None
            )
            db.add(log_entry)
            db.commit()
    except Exception as e:
        app_logger.warning(f"Error persisting ApiHitLog: {e}")


def _async_save_error(
    error_type: str,
    error_message: str,
    request_id: Optional[str] = None,
    status_code: Optional[int] = None,
    endpoint: Optional[str] = None,
    application_number: Optional[str] = None,
    stack_trace: Optional[str] = None,
    context_data: Optional[Dict[str, Any]] = None
):
    try:
        req_id = request_id or get_current_request_id()
        app_no = application_number or get_current_app_no()

        with get_db_context() as db:
            err_entry = SystemErrorLog(
                request_id=req_id[:64] if req_id else None,
                status_code=status_code or 500,
                error_type=error_type[:128],
                error_message=error_message,
                endpoint=endpoint[:256] if endpoint else None,
                application_number=app_no,
                stack_trace=stack_trace,
                context_data=context_data
            )
            db.add(err_entry)
            db.commit()
    except Exception as e:
        app_logger.warning(f"Error persisting SystemErrorLog: {e}")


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
        req_id = request_id or get_current_request_id()
        app_no = application_number or get_current_app_no()

        with get_db_context() as db:
            audit_entry = ScraperAuditLog(
                request_id=req_id[:64] if req_id else None,
                action=action[:128],
                status=status[:32],
                message=message,
                application_number=app_no,
                account_used=account_used[:128] if account_used else None,
                details=details,
                duration_ms=int(round(duration_ms)) if duration_ms is not None else None
            )
            db.add(audit_entry)
            db.commit()
    except Exception as e:
        app_logger.warning(f"Error persisting ScraperAuditLog: {e}")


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
    req_id = request_id or get_current_request_id()
    app_no = application_number or get_current_app_no()
    _log_executor.submit(
        _async_save_api_hit,
        method, path, status_code, client_ip, latency_ms, req_id, app_no, user_agent
    )


def log_system_error(
    error_type: str,
    error_message: str,
    request_id: Optional[str] = None,
    status_code: Optional[int] = None,
    endpoint: Optional[str] = None,
    application_number: Optional[str] = None,
    stack_trace: Optional[str] = None,
    context_data: Optional[Dict[str, Any]] = None
):
    """Logs errors to PostgreSQL system_error_logs table asynchronously."""
    req_id = request_id or get_current_request_id()
    app_no = application_number or get_current_app_no()
    _log_executor.submit(
        _async_save_error,
        error_type, error_message, req_id, status_code, endpoint, app_no, stack_trace, context_data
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
    req_id = request_id or get_current_request_id()
    app_no = application_number or get_current_app_no()
    _log_executor.submit(
        _async_save_scraper_event,
        action, status, message, req_id, app_no, account_used, details, duration_ms
    )
