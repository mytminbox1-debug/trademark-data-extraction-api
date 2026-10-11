from fastapi import APIRouter
from app.services.session_daemon import session_daemon
from app.services.session_tracker import get_session_metrics
from app.services.auth_service import (
    invalidate_cookies,
    invalidate_standby_cookies,
    promote_standby_to_active,
    is_standby_cookie_valid,
)

router = APIRouter(prefix="/session", tags=["Session & Daemon Management API"])


@router.get("/status", summary="Get Hot-Standby Session Health & Status")
def get_session_status():
    """
    Returns current health status, cookie age, active & standby telemetry,
    and diagnostic information of the background Session Daemon.
    """
    return session_daemon.get_status()


@router.get("/history", summary="Get Session Lifespan History & Durations")
def get_session_history():
    """
    Returns historical tracking data showing how many minutes each past session remained valid,
    average session lifespan, and termination reasons.
    """
    return get_session_metrics()


@router.post("/refresh", summary="Force Background Session Renewal")
def force_session_refresh():
    """
    Manually invalidates active and standby cookies and triggers the background daemon to re-authenticate.
    """
    invalidate_cookies()
    invalidate_standby_cookies()
    return {"success": True, "message": "Session cookies invalidated. Background daemon will auto-renew immediately."}


@router.post("/prewarm", summary="Trigger Standby Session Pre-warming")
def trigger_standby_prewarm():
    """
    Manually triggers background pre-warming of a standby session using an alternating account.
    """
    triggered = session_daemon.trigger_standby_prewarm(force=True)
    return {
        "success": triggered,
        "message": "Standby pre-warming initiated in background." if triggered else "Standby pre-warming already in progress."
    }


@router.post("/swap", summary="Force Immediate Hot-Swap to Standby Session")
def force_session_swap():
    """
    Manually performs an instant 0ms swap from Standby to Active if a valid standby session is ready.
    """
    if not is_standby_cookie_valid():
        return {"success": False, "message": "No valid standby session ready to swap. Try triggering pre-warming first."}

    promoted = promote_standby_to_active()
    return {
        "success": promoted,
        "message": "Successfully promoted standby session to active (0ms swap)." if promoted else "Failed to promote standby session."
    }


@router.post("/clear-db", summary="Clear Master DB Records & Logs")
def clear_database_records():
    """
    Manually clears all master trademark records and audit logs from the database on demand.
    """
    from app.database import clear_db_data
    clear_db_data()
    return {"success": True, "message": "All database application records and logs cleared successfully."}


