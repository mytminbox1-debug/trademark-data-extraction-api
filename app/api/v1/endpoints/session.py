from fastapi import APIRouter
from app.services.session_daemon import session_daemon
from app.services.auth_service import invalidate_cookies

router = APIRouter(prefix="/session", tags=["Session & Daemon Management API"])


@router.get("/status", summary="Get Hot-Standby Session Health & Status")
def get_session_status():
    """
    Returns current health status, cookie age, keep-alive heartbeat status,
    and diagnostic information of the background Session Daemon.
    """
    return session_daemon.get_status()


@router.post("/refresh", summary="Force Background Session Renewal")
def force_session_refresh():
    """
    Manually invalidates active cookies and triggers the background daemon to re-authenticate.
    """
    invalidate_cookies()
    return {"success": True, "message": "Session invalidated. Background daemon will auto-renew immediately."}
