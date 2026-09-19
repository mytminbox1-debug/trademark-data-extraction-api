import os
import time
import json
import threading
import requests
from typing import Dict, Any, Optional
from datetime import datetime, timezone

from app.config import (
    BASE_URL,
    COOKIES_FILE,
    COOKIE_EXPIRE_SECONDS,
    HTTP_CONNECT_TIMEOUT,
    HTTP_READ_TIMEOUT,
)
from app.logger import scraper_logger
from app.services.auth_service import is_cookie_valid, load_or_refresh_cookies
import app.services.scraper_engine as se

# Keep-alive ping interval in seconds (every 5 minutes)
HEARTBEAT_INTERVAL_SECONDS = 5 * 60
# Proactive renewal threshold (renew if cookie is older than 22 minutes)
PROACTIVE_RENEWAL_SECONDS = 22 * 60


class SessionDaemon:
    """
    Background Hot-Standby Session Worker.
    Maintains a perpetually active, authenticated IP India portal session.
    Features:
      1. Periodic keep-alive heartbeat pings to reset ASP.NET idle timeouts.
      2. Proactive renewal before the 25-minute cookie window expires.
      3. In-memory pre-warming of Antiforgery Tokens and RSA Public Keys.
    """

    def __init__(self):
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._last_heartbeat: Optional[datetime] = None
        self._last_renew: Optional[datetime] = None
        self._heartbeat_status: str = "INITIALIZING"

    def start_in_background(self):
        """Starts the background worker thread."""
        with self._lock:
            if self._running:
                return
            self._running = True
            self._thread = threading.Thread(target=self._worker_loop, daemon=True, name="SessionDaemon")
            self._thread.start()
            scraper_logger.info("[SessionDaemon] Hot-Standby Session Keeper started in background.")

    def stop(self):
        """Stops the background worker thread."""
        with self._lock:
            self._running = False
        scraper_logger.info("[SessionDaemon] Stopping Session Keeper worker...")

    def _get_cookie_age_seconds(self) -> float:
        """Returns age of cookies.json in seconds, or 999999 if missing."""
        if not os.path.exists(COOKIES_FILE):
            return 999999.0
        try:
            with open(COOKIES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            saved_at = data.get("saved_at") or data.get("created_at") or 0
            return max(0.0, time.time() - saved_at)
        except Exception:
            return 999999.0

    def get_status(self) -> Dict[str, Any]:
        """Returns current health status and diagnostic metadata for the warm session."""
        valid = is_cookie_valid()
        age = self._get_cookie_age_seconds()
        email_used = ""
        if os.path.exists(COOKIES_FILE):
            try:
                with open(COOKIES_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                email_used = data.get("email") or data.get("account_email") or ""
            except Exception:
                pass

        time_until_expiry = max(0, int(COOKIE_EXPIRE_SECONDS - age)) if valid else 0

        return {
            "daemon_running": self._running,
            "session_valid": valid,
            "session_age_seconds": round(age, 1),
            "time_until_expiry_seconds": time_until_expiry,
            "active_email": email_used,
            "heartbeat_status": self._heartbeat_status,
            "last_heartbeat_at": self._last_heartbeat.isoformat() if self._last_heartbeat else None,
            "last_renew_at": self._last_renew.isoformat() if self._last_renew else None,
            "cached_tokens_ready": bool(se._global_cached_token and se._global_cached_public_key)
        }

    def _ping_heartbeat(self, session: requests.Session, headers: dict) -> bool:
        """Sends a lightweight GET to keep ASP.NET session cookie active on portal."""
        try:
            r = session.get(
                f"{BASE_URL}/TradeMarkApplication/ViewRegistered",
                headers=headers,
                timeout=(HTTP_CONNECT_TIMEOUT, HTTP_READ_TIMEOUT)
            )
            if r.status_code == 200 and ("AntiforgeryToken" in r.text or "TradeMarkApplication" in r.text):
                self._last_heartbeat = datetime.now(timezone.utc)
                self._heartbeat_status = "HEALTHY"
                return True
            else:
                self._heartbeat_status = "PORTAL_REJECTED"
                return False
        except Exception as e:
            scraper_logger.warning(f"[SessionDaemon] Heartbeat ping failed: {e}")
            self._heartbeat_status = f"ERROR: {str(e)[:40]}"
            return False

    def _prewarm_tokens(self, session: requests.Session, headers: dict):
        """Initializes National search mode and preloads AntiforgeryToken & RSA key into RAM."""
        try:
            scraper = se.TrademarkScraper(session=session)
            scraper.headers.update(headers)
            scraper.get_antiforgery_token(force=False)
            scraper.get_public_key()
            scraper_logger.info("[SessionDaemon] Pre-warmed AntiforgeryToken & RSA PublicKey in memory.")
        except Exception as e:
            scraper_logger.warning(f"[SessionDaemon] Token pre-warm notice: {e}")

    def _worker_loop(self):
        """Main background loop executed continuously."""
        # Initial wait of 2 seconds after server boots
        time.sleep(2)

        session = requests.Session()
        headers = {
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Connection': 'keep-alive',
        }

        # Check / create initial session on startup
        try:
            load_or_refresh_cookies(session, headers, force_refresh=False)
            if is_cookie_valid():
                self._prewarm_tokens(session, headers)
                self._last_renew = datetime.now(timezone.utc)
        except Exception as e:
            scraper_logger.warning(f"[SessionDaemon] Initial warm-up notice: {e}")

        last_ping_time = time.time()

        while self._running:
            try:
                cookie_age = self._get_cookie_age_seconds()

                # Condition 1: Proactive Renewal (Session is > 22 mins old or invalid)
                if cookie_age >= PROACTIVE_RENEWAL_SECONDS or not is_cookie_valid():
                    scraper_logger.info(f"[SessionDaemon] Proactively renewing session (Age: {cookie_age:.0f}s)...")
                    load_or_refresh_cookies(session, headers, force_refresh=True)
                    self._prewarm_tokens(session, headers)
                    self._last_renew = datetime.now(timezone.utc)
                    last_ping_time = time.time()

                # Condition 2: Keep-Alive Heartbeat (Every 5 minutes)
                elif time.time() - last_ping_time >= HEARTBEAT_INTERVAL_SECONDS:
                    scraper_logger.info(f"[SessionDaemon] Sending keep-alive heartbeat ping (Age: {cookie_age:.0f}s)...")
                    ok = self._ping_heartbeat(session, headers)
                    if not ok:
                        scraper_logger.warning("[SessionDaemon] Heartbeat indicated session drop. Re-authenticating...")
                        load_or_refresh_cookies(session, headers, force_refresh=True)
                        self._prewarm_tokens(session, headers)
                        self._last_renew = datetime.now(timezone.utc)
                    last_ping_time = time.time()

            except Exception as loop_err:
                scraper_logger.warning(f"[SessionDaemon] Error in worker loop: {loop_err}")

            # Sleep 30 seconds between loop checks
            for _ in range(30):
                if not self._running:
                    break
                time.sleep(1)


# Singleton Instance
session_daemon = SessionDaemon()
