import os
import time
import json
import threading
import requests
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
from typing import Dict, Any, Optional
from datetime import datetime, timezone
from pathlib import Path

from app.config import (
    BASE_URL,
    COOKIES_FILE,
    STANDBY_COOKIES_FILE,
    COOKIE_EXPIRE_SECONDS,
    STANDBY_PREWARM_THRESHOLD_SECONDS,
    PROACTIVE_RENEWAL_SECONDS,
    HEARTBEAT_INTERVAL_SECONDS,
    HTTP_CONNECT_TIMEOUT,
    HTTP_READ_TIMEOUT,
)
from app.logger import scraper_logger
from app.services.auth_service import (
    is_cookie_valid,
    is_standby_cookie_valid,
    invalidate_standby_cookies,
    load_or_refresh_cookies,
    authenticate_standby_account,
    promote_standby_to_active,
    get_active_session_info,
    get_standby_session_info,
    get_safe_tab_token,
    get_all_auth_accounts,
)
import app.services.scraper_engine as se
from app.services.session_tracker import (
    get_session_metrics,
    record_session_end,
    record_session_start,
    get_dynamic_prewarm_lead_time_seconds,
    get_dynamic_rotation_target_seconds,
)


class SessionDaemon:
    """
    Enterprise Hot-Standby Double-Buffering Session Daemon.
    Maintains a perpetually active primary session while proactively pre-warming
    an alternating secondary standby session at minute 18 for zero-downtime 0ms swapping at minute 22.
    """

    def __init__(self):
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._prewarm_lock = threading.Lock()
        self._is_prewarming = False

        self._last_active_heartbeat: Optional[datetime] = None
        self._last_standby_heartbeat: Optional[datetime] = None
        self._last_renew: Optional[datetime] = None
        self._last_swap: Optional[datetime] = None
        self._last_prewarm_attempt_time: float = 0.0

        self._active_heartbeat_status: str = "INITIALIZING"
        self._standby_status: str = "IDLE"  # IDLE, PREWARMING, READY, FAILED
        self._standby_heartbeat_status: str = "IDLE"

    def start_in_background(self):
        """Starts the background worker thread."""
        with self._lock:
            if self._running:
                return
            self._running = True
            self._thread = threading.Thread(target=self._worker_loop, daemon=True, name="SessionDaemon")
            self._thread.start()
            scraper_logger.info("[SessionDaemon] Hot-Standby Zero-Downtime Session Keeper started in background.")

    def stop(self):
        """Stops the background worker thread."""
        with self._lock:
            self._running = False
        scraper_logger.info("[SessionDaemon] Stopping Session Keeper worker...")

    def _get_cookie_age(self, filepath: Path) -> float:
        """Returns age of the specified session cookie file in seconds, or 999999 if missing."""
        if not os.path.exists(filepath):
            return 999999.0
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            saved_at = data.get("saved_at") or data.get("created_at") or 0
            return max(0.0, time.time() - saved_at)
        except Exception:
            return 999999.0

    def get_status(self) -> Dict[str, Any]:
        """Returns comprehensive diagnostic metadata for both Active and Standby slots."""
        active_valid = is_cookie_valid()
        active_age = self._get_cookie_age(COOKIES_FILE)
        active_info = get_active_session_info()
        active_email = active_info.get("email") or active_info.get("account_email") or ""
        active_time_until_expiry = max(0, int(COOKIE_EXPIRE_SECONDS - active_age)) if active_valid else 0

        standby_valid = is_standby_cookie_valid()
        standby_age = self._get_cookie_age(STANDBY_COOKIES_FILE)
        standby_info = get_standby_session_info()
        standby_email = standby_info.get("email") or standby_info.get("account_email") or ""
        standby_time_until_expiry = max(0, int(COOKIE_EXPIRE_SECONDS - standby_age)) if standby_valid else 0

        if standby_valid:
            standby_state_display = "READY"
        elif self._is_prewarming:
            standby_state_display = "PREWARMING"
        else:
            standby_state_display = self._standby_status

        return {
            "daemon_running": self._running,
            "rotation_mode": "HOT_STANDBY_DOUBLE_BUFFERING",
            "active_session": {
                "valid": active_valid,
                "email": active_email,
                "age_seconds": round(active_age, 1),
                "time_until_expiry_seconds": active_time_until_expiry,
                "heartbeat_status": self._active_heartbeat_status,
                "last_heartbeat_at": self._last_active_heartbeat.isoformat() if self._last_active_heartbeat else None,
            },
            "standby_session": {
                "status": standby_state_display,
                "valid": standby_valid,
                "email": standby_email,
                "age_seconds": round(standby_age, 1) if standby_valid else None,
                "time_until_expiry_seconds": standby_time_until_expiry if standby_valid else None,
                "heartbeat_status": self._standby_heartbeat_status,
                "last_heartbeat_at": self._last_standby_heartbeat.isoformat() if self._last_standby_heartbeat else None,
            },
            "last_renew_at": self._last_renew.isoformat() if self._last_renew else None,
            "last_swap_at": self._last_swap.isoformat() if self._last_swap else None,
            "cached_tokens_ready": bool(se._global_cached_token and se._global_cached_public_key),
            "account_pool": {
                "total_configured": len(get_all_auth_accounts()),
                "accounts": [
                    {
                        "id": a["id"],
                        "email": a["email"],
                        "cooldown_remaining_sec": a["cooldown_remaining_sec"],
                        "ready": a["cooldown_remaining_sec"] == 0
                    }
                    for a in get_all_auth_accounts()
                ]
            },
            "timing_thresholds": {
                "heartbeat_interval_sec": HEARTBEAT_INTERVAL_SECONDS,
                "standby_prewarm_threshold_sec": STANDBY_PREWARM_THRESHOLD_SECONDS,
                "proactive_renewal_sec": PROACTIVE_RENEWAL_SECONDS,
                "cookie_expire_sec": COOKIE_EXPIRE_SECONDS,
                "dynamic_rotation_target_sec": get_dynamic_rotation_target_seconds(),
                "dynamic_prewarm_lead_time_sec": get_dynamic_prewarm_lead_time_seconds(),
            },
            "lifespan_metrics": get_session_metrics(),
        }

    def _ping_session_file(self, filepath: Path) -> bool:
        """
        Sends an authenticated AJAX GetCaptcha check to genuinely verify
        whether the session is still active on the IP India portal server.
        """
        if not os.path.exists(filepath):
            return False
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            cookies = data.get("cookies", {})
            ua = data.get("user_agent", "Mozilla/5.0")
            tab_token = cookies.get("TabToken", "")

            sess = requests.Session()
            sess.verify = False
            sess.cookies.update(cookies)
            headers = {
                'User-Agent': ua,
                'Accept': 'application/json, text/plain, */*',
                'X-Requested-With': 'XMLHttpRequest',
                'Referer': f"{BASE_URL}/TradeMarkApplication/ViewRegistered",
                'Connection': 'keep-alive',
            }
            if tab_token:
                headers["Tab-Token"] = tab_token

            r = sess.get(
                f"{BASE_URL}/TradeMarkApplication/ViewRegistered",
                headers=headers,
                timeout=(HTTP_CONNECT_TIMEOUT, HTTP_READ_TIMEOUT),
                allow_redirects=False
            )
            # Portal redirects (301, 302) to login or returns 401/403 if session has expired on server
            if r.status_code in (301, 302, 401, 403):
                return False

            if r.status_code == 200:
                body_low = r.text.lower()
                return "antiforgerytoken" in body_low or "trademarkapplication" in body_low or "national" in body_low

            return False
        except Exception as e:
            scraper_logger.warning(f"[SessionDaemon] Heartbeat ping failed for {filepath.name}: {e}")
            return False

    def trigger_standby_prewarm(self, force: bool = False) -> bool:
        """
        Launches background pre-warming of the standby session using an alternating account.
        Throttles pre-warm attempts by 30s to avoid hammering accounts on active cooldown while
        ensuring fast retries before session expiration.
        """
        if not force and (time.time() - self._last_prewarm_attempt_time < 30):
            return False

        if self._is_prewarming and not force:
            return False

        with self._prewarm_lock:
            if not force and (time.time() - self._last_prewarm_attempt_time < 30):
                return False
            if self._is_prewarming and not force:
                return False
            self._is_prewarming = True
            self._last_prewarm_attempt_time = time.time()
            self._standby_status = "PREWARMING"

        def _prewarm_worker():
            try:
                active_info = get_active_session_info()
                active_email = active_info.get("email") or active_info.get("account_email") or ""
                scraper_logger.info(f"[SessionDaemon] Starting standby pre-warm (Excluding active email: '{active_email}')...")

                res = authenticate_standby_account(exclude_email=active_email)
                if res and is_standby_cookie_valid():
                    self._standby_status = "READY"
                    scraper_logger.info("[SessionDaemon] Standby session successfully pre-warmed & ready for instant 0ms hot-swap!")
                else:
                    self._standby_status = "FAILED"
                    scraper_logger.warning("[SessionDaemon] Standby pre-warm failed or no alternate ready account available.")
            except Exception as e:
                self._standby_status = "FAILED"
                scraper_logger.error(f"[SessionDaemon] Standby pre-warm error: {e}")
            finally:
                with self._prewarm_lock:
                    self._is_prewarming = False

        t = threading.Thread(target=_prewarm_worker, daemon=True, name="StandbyPrewarmWorker")
        t.start()
        return True

    def _prewarm_active_tokens_memory(self, session: requests.Session, headers: dict):
        """Preloads Active AntiforgeryToken & RSA key into RAM cache."""
        try:
            scraper = se.TrademarkScraper(session=session)
            scraper.headers.update(headers)
            scraper.get_antiforgery_token(force=False)
            scraper.get_public_key()
            scraper_logger.info("[SessionDaemon] Pre-warmed Active AntiforgeryToken & RSA PublicKey in memory.")
        except Exception as e:
            scraper_logger.warning(f"[SessionDaemon] Active token pre-warm notice: {e}")

    def _worker_loop(self):
        """Main hot-standby session management loop executed continuously."""
        # Initial boot wait of 2 seconds
        time.sleep(2)

        session = requests.Session()
        session.verify = False
        headers = {
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Connection': 'keep-alive',
        }

        # Step 1: Ensure active session on startup
        try:
            load_or_refresh_cookies(session, headers, force_refresh=False)
            if is_cookie_valid():
                self._prewarm_active_tokens_memory(session, headers)
                self._last_renew = datetime.now(timezone.utc)
                self._active_heartbeat_status = "HEALTHY"
        except Exception as e:
            scraper_logger.warning(f"[SessionDaemon] Initial active session startup notice: {e}")

        last_active_ping_time = time.time()
        last_standby_ping_time = time.time()

        while self._running:
            try:
                active_age = self._get_cookie_age(COOKIES_FILE)
                active_valid = is_cookie_valid()
                standby_valid = is_standby_cookie_valid()

                # Self-Adaptive Dynamic Thresholds
                dynamic_target = get_dynamic_rotation_target_seconds()
                dynamic_lead_time = get_dynamic_prewarm_lead_time_seconds()
                prewarm_trigger_age = max(30.0, dynamic_target - dynamic_lead_time)

                # -------------------------------------------------------------
                # CASE 1: DYNAMIC PROACTIVE SWAP / ROTATION (Age >= dynamic_target or Active Invalid)
                # -------------------------------------------------------------
                if active_age >= dynamic_target or not active_valid:
                    if standby_valid:
                        scraper_logger.info(
                            f"[SessionDaemon] Active session reached dynamic threshold ({active_age:.0f}s / {dynamic_target:.0f}s). "
                            f"Verifying and promoting Standby session..."
                        )
                        # Pre-swap health check: verify standby session genuinely responds on IP India
                        standby_alive = self._ping_session_file(STANDBY_COOKIES_FILE)
                        if standby_alive:
                            promoted = promote_standby_to_active()
                            if promoted:
                                self._last_swap = datetime.now(timezone.utc)
                                self._last_renew = datetime.now(timezone.utc)
                                self._active_heartbeat_status = "HEALTHY"
                                self._standby_status = "IDLE"
                                last_active_ping_time = time.time()
                                last_standby_ping_time = time.time()
                                scraper_logger.info("[SessionDaemon] 0ms Hot-Swap completed successfully!")
                                time.sleep(2)
                                continue
                            else:
                                scraper_logger.warning("[SessionDaemon] Standby promotion failed. Falling back to direct re-auth...")
                                load_or_refresh_cookies(session, headers, force_refresh=True)
                                self._prewarm_active_tokens_memory(session, headers)
                                self._last_renew = datetime.now(timezone.utc)
                                last_active_ping_time = time.time()
                                last_standby_ping_time = time.time()
                                continue
                        else:
                            scraper_logger.warning("[SessionDaemon] Standby session ping failed before promotion! Invalidating standby & renewing directly...")
                            invalidate_standby_cookies()
                            load_or_refresh_cookies(session, headers, force_refresh=True)
                            self._prewarm_active_tokens_memory(session, headers)
                            self._last_renew = datetime.now(timezone.utc)
                            last_active_ping_time = time.time()
                            last_standby_ping_time = time.time()
                            continue
                    else:
                        scraper_logger.info(f"[SessionDaemon] Renewing active session directly (Age: {active_age:.0f}s)...")
                        record_session_end(reason="PROACTIVE_DIRECT_RENEWAL")
                        load_or_refresh_cookies(session, headers, force_refresh=True)
                        self._prewarm_active_tokens_memory(session, headers)
                        self._last_renew = datetime.now(timezone.utc)
                        last_active_ping_time = time.time()
                        last_standby_ping_time = time.time()
                        continue

                # -------------------------------------------------------------
                # CASE 2: DYNAMIC JUST-IN-TIME STANDBY PRE-WARM
                # Pre-warms ONLY when active session enters lead-time window (~45-90s before rotation)!
                # Guarantees Standby session is 100% fresh with near-zero idle bench time.
                # -------------------------------------------------------------
                needs_prewarm = (not standby_valid and not self._is_prewarming) and (
                    (active_valid and active_age >= prewarm_trigger_age) or (not active_valid)
                )
                if needs_prewarm:
                    scraper_logger.info(
                        f"[SessionDaemon] Dynamic Just-In-Time pre-warm triggered: Active age ({active_age:.0f}s) >= threshold ({prewarm_trigger_age:.0f}s, target: {dynamic_target:.0f}s, lead: {dynamic_lead_time:.0f}s). "
                        f"Pre-warming fresh Standby session..."
                    )
                    self.trigger_standby_prewarm()

                # -------------------------------------------------------------
                # CASE 3: PERIODIC KEEP-ALIVE PING ON ACTIVE SESSION (Idle Prevention)
                # -------------------------------------------------------------
                if time.time() - last_active_ping_time >= HEARTBEAT_INTERVAL_SECONDS:
                    if active_valid:
                        scraper_logger.debug(f"[SessionDaemon] Sending keep-alive ping to active session (Age: {active_age:.0f}s)...")
                        ok = self._ping_session_file(COOKIES_FILE)
                        if ok:
                            self._last_active_heartbeat = datetime.now(timezone.utc)
                            self._active_heartbeat_status = "HEALTHY"
                        else:
                            # Government portal may be temporarily busy processing active user queries.
                            # NEVER destroy a healthy active session on a single ping timeout!
                            # Active queries auto-heal naturally; proactive rotation handles renewal at 16m.
                            scraper_logger.warning(f"[SessionDaemon] Keep-alive ping missed (Age: {active_age:.0f}s). Keeping active session intact.")
                            self._active_heartbeat_status = "BUSY"
                    last_active_ping_time = time.time()

                # -------------------------------------------------------------
                # CASE 4: PERIODIC HEARTBEAT ON STANDBY SESSION (Keep warm)
                # -------------------------------------------------------------
                if is_standby_cookie_valid() and (time.time() - last_standby_ping_time >= HEARTBEAT_INTERVAL_SECONDS):
                    scraper_logger.debug("[SessionDaemon] Sending keep-alive heartbeat ping to standby session...")
                    st_ok = self._ping_session_file(STANDBY_COOKIES_FILE)
                    if st_ok:
                        self._last_standby_heartbeat = datetime.now(timezone.utc)
                        self._standby_heartbeat_status = "HEALTHY"
                    else:
                        self._standby_heartbeat_status = "PORTAL_REJECTED"
                        scraper_logger.warning("[SessionDaemon] Standby heartbeat dropped. Invalidating standby & re-triggering pre-warm...")
                        invalidate_standby_cookies()
                        self.trigger_standby_prewarm(force=True)
                    last_standby_ping_time = time.time()

            except Exception as loop_err:
                scraper_logger.warning(f"[SessionDaemon] Error in worker loop: {loop_err}")

            # Sleep 10 seconds between loop checks for tighter Just-In-Time responsiveness
            for _ in range(10):
                if not self._running:
                    break
                time.sleep(1)


# Singleton Instance
session_daemon = SessionDaemon()

