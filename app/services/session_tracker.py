import os
import json
import time
import threading
from typing import Optional, Dict, Any, List
from datetime import datetime, timezone

from app.config import (
    COOKIES_FILE,
    SESSION_HISTORY_FILE,
)
from app.logger import scraper_logger

_tracker_lock = threading.Lock()

_current_session_info = {
    "email": None,
    "saved_at": None,
    "session_id": None
}

_recent_login_latencies: List[float] = [15.0]


def record_login_latency(duration_seconds: float):
    """
    Records the actual time taken to complete an OTP authentication attempt.
    Used to dynamically adjust pre-warming lead times.
    """
    with _tracker_lock:
        if duration_seconds > 0:
            _recent_login_latencies.append(round(duration_seconds, 2))
            if len(_recent_login_latencies) > 20:
                _recent_login_latencies.pop(0)


def get_dynamic_prewarm_lead_time_seconds() -> float:
    """
    Computes dynamic lead time for pre-warming based on observed login latency P90 * 2.0 safety factor.
    Guarantees standby is pre-warmed just-in-time (~45s to 90s) before active session rotation,
    so standby spends near-zero time sitting idle on the bench.
    """
    with _tracker_lock:
        if not _recent_login_latencies:
            return 50.0
        sorted_lats = sorted(_recent_login_latencies)
        p90_idx = int(len(sorted_lats) * 0.9)
        p90_lat = sorted_lats[min(p90_idx, len(sorted_lats) - 1)]
        dynamic_lead = max(45.0, min(90.0, p90_lat * 2.0))
        return round(dynamic_lead, 1)


def get_dynamic_rotation_target_seconds() -> float:
    """
    Dynamically computes target session lifetime based on rolling survival observations.
    Adapts downward if portal drops sessions early (e.g. during heavy load peak hours),
    or uses full baseline (22 minutes = 1320s) when healthy.
    """
    from app.config import PROACTIVE_RENEWAL_SECONDS
    history = _load_history_from_disk()
    if not history or len(history) < 3:
        return float(PROACTIVE_RENEWAL_SECONDS)

    recent_entries = history[-10:]
    premature_durations = [
        h["duration_seconds"] for h in recent_entries
        if h.get("duration_seconds") and "PROACTIVE" not in h.get("termination_reason", "")
    ]
    if premature_durations and min(premature_durations) < PROACTIVE_RENEWAL_SECONDS:
        safe_target = max(14 * 60.0, min(premature_durations) - 60.0)
        return round(safe_target, 1)

    return float(PROACTIVE_RENEWAL_SECONDS)


def _load_history_from_disk() -> List[Dict[str, Any]]:
    """Loads session history list from JSON file."""
    if not os.path.exists(SESSION_HISTORY_FILE):
        return []
    try:
        with open(SESSION_HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return data
    except Exception as e:
        scraper_logger.warning(f"[SessionTracker] Failed to read session history: {e}")
    return []


def _save_history_to_disk(history: List[Dict[str, Any]]):
    """Saves session history list atomically to disk (keeps last 50)."""
    try:
        # Keep only latest 50 entries
        trimmed = history[-50:]
        temp_file = SESSION_HISTORY_FILE.with_suffix(".tmp")
        with open(temp_file, "w", encoding="utf-8") as f:
            json.dump(trimmed, f, ensure_ascii=False, indent=2)
        os.replace(temp_file, SESSION_HISTORY_FILE)
    except Exception as e:
        scraper_logger.warning(f"[SessionTracker] Failed to write session history: {e}")


def record_session_start(email: str, saved_at: Optional[float] = None, session_id: Optional[str] = None):
    """
    Records the start time of an authenticated active session.
    """
    with _tracker_lock:
        start_ts = saved_at if saved_at else time.time()
        _current_session_info["email"] = email
        _current_session_info["saved_at"] = start_ts
        _current_session_info["session_id"] = session_id or f"sess_{int(start_ts)}"
        scraper_logger.info(
            f"⏱️ [SESSION TRACKER] Started tracking session for '{email}' at {datetime.fromtimestamp(start_ts, timezone.utc).strftime('%H:%M:%S UTC')}."
        )


def record_session_end(email: Optional[str] = None, reason: str = "EXPIRED"):
    """
    Calculates the exact lifespan of the ending session, logs it, saves to history file and database.
    """
    with _tracker_lock:
        now = time.time()
        active_email = email or _current_session_info.get("email")
        saved_at = _current_session_info.get("saved_at")

        # Fallback: Check cookies.json if not in memory
        if not saved_at and os.path.exists(COOKIES_FILE):
            try:
                with open(COOKIES_FILE, "r", encoding="utf-8") as f:
                    cdata = json.load(f)
                    saved_at = cdata.get("saved_at") or cdata.get("created_at")
                    if not active_email:
                        active_email = cdata.get("email") or cdata.get("account_email")
            except Exception:
                pass

        if not saved_at:
            # If no record of start time, we cannot calculate exact duration
            scraper_logger.info(f"⏱️ [SESSION LIFESPAN] Session ended (Reason: {reason}) for '{active_email or 'unknown'}'. Start time was not recorded.")
            return

        lifespan_sec = max(0.0, now - saved_at)
        lifespan_min = round(lifespan_sec / 60.0, 2)
        account = active_email or "unknown"

        # Log formatted lifespan message
        scraper_logger.info(
            f"📊 [SESSION LIFESPAN] Account '{account}' session remained VALID for {lifespan_min} minutes "
            f"({lifespan_sec:.0f}s). End Reason: {reason}"
        )

        entry = {
            "account": account,
            "started_at": datetime.fromtimestamp(saved_at, timezone.utc).isoformat(),
            "ended_at": datetime.now(timezone.utc).isoformat(),
            "duration_minutes": lifespan_min,
            "duration_seconds": round(lifespan_sec, 1),
            "termination_reason": reason
        }

        # Persist to JSON file
        history = _load_history_from_disk()
        history.append(entry)
        _save_history_to_disk(history)

        # Reset in-memory active tracker
        _current_session_info["saved_at"] = None
        _current_session_info["email"] = None

        # Asynchronously log to Postgres scraper_audit_logs table
        try:
            from app.services.log_service import log_scraper_event
            log_scraper_event(
                action="SESSION_LIFESPAN_RECORDED",
                status="COMPLETED" if "SWAP" in reason else "EXPIRED",
                message=f"Session for '{account}' was valid for {lifespan_min}m ({lifespan_sec:.0f}s). Reason: {reason}",
                account_used=account,
                duration_ms=lifespan_sec * 1000.0,
                details=entry
            )
        except Exception:
            pass


def get_session_metrics() -> Dict[str, Any]:
    """
    Computes diagnostic metrics from all historically recorded sessions.
    """
    history = _load_history_from_disk()
    now = time.time()

    # Current active session lifespan right now
    current_lifespan_min = None
    current_lifespan_sec = None
    saved_at = _current_session_info.get("saved_at")

    if not saved_at and os.path.exists(COOKIES_FILE):
        try:
            with open(COOKIES_FILE, "r", encoding="utf-8") as f:
                cdata = json.load(f)
                saved_at = cdata.get("saved_at") or cdata.get("created_at")
        except Exception:
            pass

    if saved_at:
        sec = max(0.0, now - saved_at)
        current_lifespan_sec = round(sec, 1)
        current_lifespan_min = round(sec / 60.0, 2)

    if not history:
        return {
            "current_active_session_running_minutes": current_lifespan_min,
            "current_active_session_running_seconds": current_lifespan_sec,
            "total_tracked_sessions": 0,
            "average_valid_minutes": None,
            "min_valid_minutes": None,
            "max_valid_minutes": None,
            "recent_sessions_history": []
        }

    durations = [h["duration_minutes"] for h in history if "duration_minutes" in h]
    avg_min = round(sum(durations) / len(durations), 2) if durations else None
    min_min = min(durations) if durations else None
    max_min = max(durations) if durations else None

    return {
        "current_active_session_running_minutes": current_lifespan_min,
        "current_active_session_running_seconds": current_lifespan_sec,
        "total_tracked_sessions": len(history),
        "average_valid_minutes": avg_min,
        "min_valid_minutes": min_min,
        "max_valid_minutes": max_min,
        "recent_sessions_history": list(reversed(history[-15:]))  # Latest 15 sessions first
    }
