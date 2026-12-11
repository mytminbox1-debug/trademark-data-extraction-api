import os
import re
import time
import json
import random
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
from typing import Optional, Tuple, List, Dict, Any
import requests
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
from imap_tools import MailBox, AND
from sqlalchemy import select

from app.config import (
    PROJECT_ROOT,
    BASE_URL,
    COOKIES_FILE,
    STANDBY_COOKIES_FILE,
    COOKIE_EXPIRE_SECONDS,
    IMAP_TIMEOUT_SECONDS,
    EMAIL,
    APP_PASSWORD,
    MOBILE,
)
from app.logger import scraper_logger
from app.exceptions import (
    TrademarkApiException,
    AuthenticationFailedException,
    PortalRateLimitException,
)
from app.services.captcha_crypto import solve_math_captcha
from app.services.session_tracker import record_session_start, record_session_end

_auth_lock = threading.RLock()
_save_lock = threading.RLock()
_account_cooldowns: Dict[str, datetime] = {}
_account_last_used: Dict[str, datetime] = {}
_last_active_email: Optional[str] = None


def get_safe_tab_token(session: requests.Session) -> str:
    """Safely extracts TabToken without throwing CookieConflictError."""
    try:
        token = next((c.value for c in session.cookies if c.name == "TabToken"), "")
        if token:
            return token
    except Exception:
        pass
    return ""


def logout_portal_session(cookie_dict: Optional[dict] = None, user_agent: Optional[str] = None):
    """No-op: IP India portal has no logout endpoint; hitting fake logout endpoints triggers anti-bot unclean logout lockouts."""
    pass


def _get_env_val_flexible(candidate_keys: List[str]) -> str:
    """Finds first non-empty environment variable matching any candidate key (case-insensitive)."""
    for k in candidate_keys:
        val = os.getenv(k)
        if val is not None and str(val).strip():
            return str(val).strip().strip("\"' \t\r\n")
        # Case-insensitive fallback
        for env_k, env_v in os.environ.items():
            if env_k.strip().upper() == k.strip().upper() and env_v is not None and str(env_v).strip():
                return str(env_v).strip().strip("\"' \t\r\n")
    return ""


def get_all_auth_accounts() -> List[Dict[str, Any]]:
    """
    Retrieves list of active Gmail auth configurations from .env and environment variables.
    Supports multi-account setup (EMAIL, EMAIL_1, EMAIL_2, ..., EMAIL_15).
    Accepts various passcode aliases: APP_PASSWORD, APP_PASSCODE, PASSCODE, PASSWORD.
    Sorted by Least-Recently-Used (LRU) and cooldown to guarantee fair rotation.
    Dynamically hot-reloads .env on every call so live updates apply instantly without server restart.
    """
    try:
        from dotenv import load_dotenv
        load_dotenv(dotenv_path=PROJECT_ROOT / ".env", override=True)
    except Exception:
        pass

    accounts = []
    seen_emails = set()
    now = datetime.now(timezone.utc)

    # Indices to check: 0 (primary EMAIL), then 1 through 15
    indices_to_check = [None] + list(range(1, 16))

    for idx in indices_to_check:
        if idx is None:
            email_keys = ["EMAIL", "GMAIL", "MAIL"]
            pw_keys = ["APP_PASSWORD", "APP_PASSCODE", "PASSCODE", "PASSWORD", "APP_PASS", "PASS"]
            mob_keys = ["MOBILE", "PHONE"]
            display_label = "Account 1 (Primary)"
        else:
            email_keys = [f"EMAIL_{idx}", f"EMAIL{idx}", f"GMAIL_{idx}", f"GMAIL{idx}", f"MAIL_{idx}"]
            pw_keys = [
                f"APP_PASSWORD_{idx}", f"APP_PASSWORD{idx}",
                f"APP_PASSCODE_{idx}", f"APP_PASSCODE{idx}",
                f"PASSCODE_{idx}", f"PASSCODE{idx}",
                f"PASSWORD_{idx}", f"PASSWORD{idx}",
                f"APP_PASS_{idx}", f"APP_PASS{idx}",
                f"PASS_{idx}", f"PASS{idx}"
            ]
            mob_keys = [f"MOBILE_{idx}", f"MOBILE{idx}", f"PHONE_{idx}"]
            display_label = f"Account {idx}"

        em = _get_env_val_flexible(email_keys)
        pw = _get_env_val_flexible(pw_keys)
        mob = _get_env_val_flexible(mob_keys)

        clean_e = em.strip().lower()
        if clean_e and clean_e not in seen_emails:
            if not pw:
                scraper_logger.warning(
                    f"[AuthPool] {display_label} has email '{em}' set in environment, but password/passcode is EMPTY or MISSING! "
                    f"Checked variables: {pw_keys}. Account skipped."
                )
                continue

            seen_emails.add(clean_e)
            cooldown_until = _account_cooldowns.get(clean_e)
            cooldown_sec = 0
            if cooldown_until:
                diff = (cooldown_until - now).total_seconds()
                if diff > 0:
                    cooldown_sec = int(diff)

            last_used_dt = _account_last_used.get(clean_e, datetime(2000, 1, 1, tzinfo=timezone.utc))

            accounts.append({
                "id": len(accounts) + 1,
                "email": em.strip(),
                "app_password": pw.strip(),
                "mobile": mob.strip(),
                "cooldown_remaining_sec": cooldown_sec,
                "last_used_at": last_used_dt
            })

    # Sort accounts by: 1) cooldown remaining (0 first), 2) oldest last_used_at first (LRU Rotation)
    accounts.sort(key=lambda a: (a["cooldown_remaining_sec"], a["last_used_at"]))
    return accounts


def mark_account_cooldown(email: str, cooldown_seconds: int = 90):
    """Sets an in-memory cooldown on a Gmail account."""
    clean_e = email.strip().lower()
    _account_cooldowns[clean_e] = datetime.now(timezone.utc) + timedelta(seconds=cooldown_seconds)
    scraper_logger.info(f"Marked account '{email}' on cooldown for {cooldown_seconds}s.")


def mark_account_used(email: str):
    """Updates last_used timestamp for an account."""
    clean_e = email.strip().lower()
    _account_last_used[clean_e] = datetime.now(timezone.utc)


def test_gmail_imap_connection(email: str, app_password: str) -> Tuple[bool, str]:
    """Tests Gmail IMAP login credentials and returns status & message."""
    clean_email = str(email).strip()
    clean_pass = str(app_password).replace(" ", "").strip()
    if not clean_email or "@" not in clean_email:
        return False, "Invalid Gmail address format."
    if not clean_pass:
        return False, "Gmail App Password cannot be empty."

    try:
        with MailBox("imap.gmail.com").login(clean_email, clean_pass, "INBOX") as mailbox:
            count = mailbox.folder.status("INBOX").get("MESSAGES", 0)
            return True, f"Connection verified. Found {count} messages in INBOX for {clean_email}."
    except Exception as e:
        return False, f"IMAP connection failed: {str(e)}"


def get_otp_from_gmail(
    email: str,
    app_password: str,
    timeout: int = IMAP_TIMEOUT_SECONDS,
    min_time: float = None,
    stop_event: Optional[threading.Event] = None
) -> str:
    """
    Fetches fresh OTP from Gmail inbox via IMAP protocol for the given credentials.
    Supports early cancellation via stop_event if another parallel account won the race.
    """
    if min_time is None:
        min_time = time.time()

    clean_email = str(email).strip()
    clean_pass = str(app_password).replace(" ", "").strip()

    if not clean_email or not clean_pass:
        scraper_logger.warning("No Gmail credentials provided for OTP extraction.")
        return ""

    start_time = time.time()
    scraper_logger.info(f"Auto-fetching fresh OTP from Gmail inbox ({clean_email})...")

    while time.time() - start_time < timeout:
        if stop_event and stop_event.is_set():
            scraper_logger.debug(f"Cancelling OTP wait for ({clean_email}) as another account completed first.")
            return ""

        elapsed = int(time.time() - start_time)
        try:
            with MailBox("imap.gmail.com").login(clean_email, clean_pass, "INBOX") as mailbox:
                # Fetch latest 10 messages to avoid IMAP search filter misses
                messages = list(mailbox.fetch(reverse=True, limit=10))

                for msg in messages:
                    if msg.date:
                        try:
                            # Strictly ignore messages that arrived before OTP request was sent
                            if msg.date.timestamp() < (min_time - 2):
                                continue
                        except Exception:
                            pass

                    body = msg.text or msg.html or ""
                    full_text = f"{msg.subject} {body}"
                    # Priority 1: 6-digit OTP near keyword 'otp' or 'code'
                    m_kw = re.search(r"(?:otp|code|verification|password|one\s*time)\D{0,20}(\b\d{6}\b)", full_text, re.IGNORECASE)
                    if m_kw:
                        otp_code = m_kw.group(1)
                    else:
                        # Priority 2: Standalone 6-digit number
                        m_num = re.search(r"\b\d{6}\b", full_text)
                        otp_code = m_num.group() if m_num else None

                    if otp_code:
                        scraper_logger.info(f"Fresh OTP Auto-Fetched from Gmail ({clean_email}): {otp_code}")
                        return otp_code
        except Exception as e:
            err_str = str(e)
            scraper_logger.warning(f"Gmail IMAP probe error ({clean_email}): {err_str}")
            if "AUTHENTICATIONFAILED" in err_str or "Invalid credentials" in err_str:
                scraper_logger.error(
                    f"[AuthPool] Invalid Gmail credentials for '{clean_email}'! "
                    f"Putting on 1-hour cooldown and failing fast."
                )
                mark_account_cooldown(clean_email, 3600)
                return ""

        time.sleep(1.5)

    return ""


def invalidate_cookies(reason: str = "EXPIRED", force: bool = False):
    """Removes cached cookies.json to force fresh authentication and records session lifespan."""
    try:
        # Anti-storm guard: If session was created less than 45 seconds ago, do not destroy it unless force=True
        if not force and os.path.exists(COOKIES_FILE):
            try:
                with open(COOKIES_FILE, "r", encoding="utf-8") as f:
                    cdata = json.load(f)
                saved_at = cdata.get("saved_at") or cdata.get("created_at") or 0
                age = time.time() - saved_at
                if age < 45.0:
                    scraper_logger.warning(
                        f"[AuthService] Ignored premature invalidate_cookies ({reason}): "
                        f"Session created only {age:.1f}s ago. Preventing invalidation cascade storm."
                    )
                    return
            except Exception:
                pass

        record_session_end(reason=reason)
        if os.path.exists(COOKIES_FILE):
            os.remove(COOKIES_FILE)
            scraper_logger.info(f"Invalidated cached active session cookies (Reason: {reason}).")
        try:
            import app.services.scraper_engine as se
            se.reset_global_cache()
        except Exception:
            pass
    except Exception as e:
        scraper_logger.warning(f"Error removing cookies file: {e}")


def invalidate_standby_cookies():
    """Removes cached standby_cookies.json."""
    try:
        if os.path.exists(STANDBY_COOKIES_FILE):
            os.remove(STANDBY_COOKIES_FILE)
            scraper_logger.info("Invalidated standby session cookies.")
    except Exception as e:
        scraper_logger.warning(f"Error removing standby cookies file: {e}")


def is_cookie_valid() -> bool:
    """Checks if cookies.json exists and is within the expiration window."""
    if not os.path.exists(COOKIES_FILE):
        return False
    try:
        with open(COOKIES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        saved_at = data.get("saved_at") or data.get("created_at") or 0
        return (time.time() - saved_at) < COOKIE_EXPIRE_SECONDS
    except Exception:
        return False


def is_standby_cookie_valid() -> bool:
    """Checks if standby_cookies.json exists and is fresh."""
    if not os.path.exists(STANDBY_COOKIES_FILE):
        return False
    try:
        with open(STANDBY_COOKIES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        saved_at = data.get("saved_at") or data.get("created_at") or 0
        return (time.time() - saved_at) < COOKIE_EXPIRE_SECONDS
    except Exception:
        return False


def get_active_session_info() -> Dict[str, Any]:
    """Retrieves metadata from active cookies.json."""
    if not os.path.exists(COOKIES_FILE):
        return {}
    try:
        with open(COOKIES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def get_standby_session_info() -> Dict[str, Any]:
    """Retrieves metadata from standby_cookies.json."""
    if not os.path.exists(STANDBY_COOKIES_FILE):
        return {}
    try:
        with open(STANDBY_COOKIES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def get_next_rotating_account(exclude_email: Optional[str] = None) -> Optional[dict]:
    """
    Selects the next rotating account from the pool for standby pre-warming.
    1. Strictly excludes the currently active / last logged-in email.
    2. Rotates evenly across all configured accounts by prioritizing the least-recently-used (LRU) tier.
    3. Randomly picks an account from the least-recently-used pool so that selection is randomized
       while preventing any single account from being repeatedly targeted.
    """
    accounts = get_all_auth_accounts()
    if not accounts:
        return None

    # Determine exclude email: explicit parameter, active cookies file, or in-memory tracker
    active_info = get_active_session_info()
    active_email_from_file = active_info.get("email") or active_info.get("account_email") or ""
    clean_exclude = (exclude_email or active_email_from_file or _last_active_email or "").strip().lower()

    # Step 1: Filter candidate accounts that are NOT the last/active email and have 0 cooldown
    ready_candidates = [
        a for a in accounts
        if a["email"].lower() != clean_exclude and a["cooldown_remaining_sec"] == 0
    ]

    if ready_candidates:
        # Sort by oldest last_used_at first (LRU)
        ready_candidates.sort(key=lambda a: a["last_used_at"])

        # Group the least-recently-used tier (accounts within 10 minutes of the oldest usage)
        min_used_dt = ready_candidates[0]["last_used_at"]
        tier_pool = [
            a for a in ready_candidates
            if (a["last_used_at"] - min_used_dt).total_seconds() <= 600
        ]

        # Randomly choose an account from this tier pool so it distributes evenly across all accounts
        chosen = random.choice(tier_pool if tier_pool else ready_candidates)
        scraper_logger.info(
            f"[AuthRotation] Selected account '{chosen['email']}' randomly from {len(tier_pool)} least-recently-used candidate(s) "
            f"(Excluded active email: '{clean_exclude}')."
        )
        return chosen

    # Step 2: Fallback if all alternate accounts have minor cooldown (<= 60s)
    minor_cooldown_candidates = [
        a for a in accounts
        if a["email"].lower() != clean_exclude and a["cooldown_remaining_sec"] <= 60
    ]
    if minor_cooldown_candidates:
        minor_cooldown_candidates.sort(key=lambda a: (a["cooldown_remaining_sec"], a["last_used_at"]))
        chosen = random.choice(minor_cooldown_candidates[:max(1, len(minor_cooldown_candidates) // 2 + 1)])
        scraper_logger.info(
            f"[AuthRotation] Fallback: Selected account '{chosen['email']}' with minor cooldown ({chosen['cooldown_remaining_sec']}s) "
            f"(Excluded active email: '{clean_exclude}')."
        )
        return chosen

    scraper_logger.warning(f"[AuthRotation] No eligible alternating account available (Excluded: '{clean_exclude}').")
    return None


def _authenticate_single_account_worker(
    account: dict,
    stop_event: threading.Event,
    req_timeout: tuple = (10, 35),
    target_file: Optional[Any] = None,
    is_standby: bool = False
) -> Optional[dict]:
    """
    Worker function executed in parallel for candidate accounts in the racing pair or for standby.
    Returns session cookie dictionary if this account verifies OTP first.
    """
    if target_file is None:
        target_file = COOKIES_FILE

    curr_email = account["email"]
    curr_pass = account["app_password"]
    curr_mobile = account.get("mobile", "")

    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    }
    candidate_session = requests.Session()
    candidate_session.verify = False

    try:
        if stop_event.is_set():
            return None

        role_tag = "[Standby Prewarm]" if is_standby else "[Dual-Race Candidate]"
        scraper_logger.info(f"{role_tag} Starting authentication for: {curr_email}...")
        candidate_session.get(BASE_URL, headers=headers, timeout=req_timeout)

        if stop_event.is_set():
            return None

        # Step 1: Solve CAPTCHA with resilient retry loop
        captcha_ans = None
        for cap_attempt in range(1, 4):
            if stop_event.is_set():
                return None
            try:
                headers_cap = headers.copy()
                headers_cap['Accept'] = 'application/json, text/plain, */*'
                headers_cap['X-Requested-With'] = 'XMLHttpRequest'
                headers_cap['Referer'] = f"{BASE_URL}/"

                r_cap = candidate_session.get(f"{BASE_URL}/Otp/GetCaptcha", headers=headers_cap, timeout=req_timeout)
                if r_cap.status_code == 200:
                    try:
                        captcha_data = r_cap.json()
                        captcha_q = captcha_data.get("question", "").strip()
                        if captcha_q:
                            captcha_ans = solve_math_captcha(captcha_q)
                            if captcha_ans is not None:
                                break
                        else:
                            scraper_logger.warning(f"[Auth] Empty CAPTCHA question for '{curr_email}' (attempt {cap_attempt}/3). Body: {r_cap.text[:100]}")
                    except Exception as json_err:
                        scraper_logger.warning(f"[Auth] Non-JSON CAPTCHA response for '{curr_email}' (attempt {cap_attempt}/3): {json_err} - Body: {r_cap.text[:100]}")
                else:
                    scraper_logger.warning(f"[Auth] GetCaptcha returned HTTP {r_cap.status_code} for '{curr_email}' (attempt {cap_attempt}/3)")
            except Exception as e_cap:
                scraper_logger.warning(f"[Auth] Captcha fetch attempt {cap_attempt}/3 exception for '{curr_email}': {e_cap}")
            time.sleep(1.0 * cap_attempt)

        if captcha_ans is None:
            scraper_logger.warning(f"Failed to obtain valid CAPTCHA question from portal for '{curr_email}' after 3 attempts.")
            return None

        has_mobile = bool(curr_mobile and len(curr_mobile) == 10)
        has_email = bool(curr_email and "@" in curr_email)
        identifier_email = curr_email if has_email else None
        identifier_mobile = curr_mobile if (has_mobile and not has_email) else None

        if stop_event.is_set():
            return None

        # Step 2: Trigger OTP
        send_otp_time = time.time()
        payload_send = {
            "Email": identifier_email or "",
            "Mobile": identifier_mobile or "",
            "CaptchaAnswer": int(captcha_ans)
        }

        headers_ajax = {
            'User-Agent': headers['User-Agent'],
            'Content-Type': 'application/json; charset=UTF-8',
            'Accept': 'application/json, text/plain, */*',
            'Origin': 'https://tmrsearch.ipindia.gov.in',
            'Referer': f"{BASE_URL}/",
            'X-Requested-With': 'XMLHttpRequest',
        }

        send_timed_out = False
        res_send = {}
        try:
            r_send = candidate_session.post(
                f"{BASE_URL}/Otp/SendOtp",
                json=payload_send,
                headers=headers_ajax,
                timeout=req_timeout,
                allow_redirects=False
            )
            if r_send.status_code == 200:
                res_send = r_send.json()
            elif r_send.status_code == 302:
                scraper_logger.warning(f"Send OTP redirected (302) for '{curr_email}'. Server rejected request structure.")
            else:
                scraper_logger.warning(f"Send OTP returned HTTP {r_send.status_code} for '{curr_email}': {r_send.text[:150]}")
        except requests.exceptions.Timeout:
            send_timed_out = True
        except Exception as ex_send:
            scraper_logger.warning(f"Error during Send OTP for '{curr_email}': {ex_send}")

        if not send_timed_out and not res_send.get("success"):
            err_msg = res_send.get("message", "")
            scraper_logger.warning(f"Send OTP rejected for '{curr_email}': {err_msg}")
            sleep_sec = 45
            if "daily login limit" in err_msg.lower() or "exhausted" in err_msg.lower():
                sleep_sec = 43200  # 12 hours cooldown for exhausted daily limit
                scraper_logger.warning(f"Account '{curr_email}' has exhausted its daily IP India login limit. Cooldown set for 12 hours.")
            else:
                m = re.search(r"(\d+)\s*sec", err_msg, re.IGNORECASE)
                if m:
                    sleep_sec = int(m.group(1)) + 3
                elif "already logged in" in err_msg.lower() or "previous logout" in err_msg.lower():
                    sleep_sec = 92
            mark_account_cooldown(curr_email, sleep_sec)
            return None

        if stop_event.is_set():
            return None

        # Step 3: Fetch OTP from Gmail IMAP
        otp = get_otp_from_gmail(
            email=curr_email,
            app_password=curr_pass,
            timeout=IMAP_TIMEOUT_SECONDS,
            min_time=send_otp_time,
            stop_event=stop_event
        )

        if not otp or stop_event.is_set():
            if not stop_event.is_set():
                mark_account_cooldown(curr_email, 60)
            return None

        # Step 4: Verify OTP
        payload_verify = {
            "Email": identifier_email or "",
            "Mobile": identifier_mobile or "",
            "OtpCode": str(otp).strip()
        }

        verified = False
        tab_token = ""

        try:
            r_verify = candidate_session.post(
                f"{BASE_URL}/Otp/VerifyOtp",
                json=payload_verify,
                headers=headers_ajax,
                timeout=req_timeout,
                allow_redirects=False
            )
            if r_verify.status_code == 200:
                res_verify = r_verify.json()
                if res_verify.get("success"):
                    verified = True
                    tab_token = res_verify.get("tabToken", "")
                else:
                    scraper_logger.warning(f"OTP verification failed for '{curr_email}': {res_verify.get('message')}")
                    mark_account_cooldown(curr_email, 45)
                    return None
            else:
                scraper_logger.warning(f"Verify OTP returned HTTP {r_verify.status_code} for '{curr_email}'")
                mark_account_cooldown(curr_email, 45)
                return None
        except requests.exceptions.Timeout:
            try:
                r_probe = candidate_session.get(f"{BASE_URL}/TradeMarkApplication/ViewRegistered", headers=headers, timeout=(10, 20))
                if r_probe.status_code == 200 and ("AntiforgeryToken" in r_probe.text or "TradeMarkApplication" in r_probe.url):
                    verified = True
                    tab_token = get_safe_tab_token(candidate_session)
                else:
                    mark_account_cooldown(curr_email, 60)
                    return None
            except Exception:
                mark_account_cooldown(curr_email, 60)
                return None

        if verified:
            with _save_lock:
                if stop_event.is_set():
                    return None
                stop_event.set()
                scraper_logger.info(f"{'[Standby Ready]' if is_standby else '[Winner]'} Account '{curr_email}' authenticated successfully!")
                mark_account_used(curr_email)
                try:
                    from app.services.log_service import log_scraper_event
                    log_scraper_event(
                        action="STANDBY_SESSION_PREWARM" if is_standby else "GMAIL_OTP_RACE_WINNER",
                        status="SUCCESS",
                        message=f"Account '{curr_email}' authenticated {'standby' if is_standby else 'active'} session.",
                        account_used=curr_email
                    )
                except Exception:
                    pass

                antiforgery_token = ""
                public_key = ""
                try:
                    r_ereg = candidate_session.get(f"{BASE_URL}/TradeMarkApplication/eregister", headers=headers, timeout=req_timeout)
                    token_m = re.search(r'name="AntiforgeryToken".*?value="(.*?)"', r_ereg.text)
                    if token_m:
                        init_token = token_m.group(1)
                        h_form = headers.copy()
                        h_form["Content-Type"] = "application/x-www-form-urlencoded"
                        candidate_session.post(
                            f"{BASE_URL}/TradeMarkApplication/ViewRegisterForm",
                            headers=h_form,
                            data={'Location': 'National', 'AntiforgeryToken': init_token},
                            timeout=req_timeout
                        )
                    r_view = candidate_session.get(f"{BASE_URL}/TradeMarkApplication/ViewRegistered", headers=headers, timeout=req_timeout)
                    token_match = re.search(r'name="AntiforgeryToken".*?value="(.*?)"', r_view.text)
                    if token_match:
                        antiforgery_token = token_match.group(1)
                    r_pk = candidate_session.get(f"{BASE_URL}/Crypto/GetPublicKey", headers=headers, timeout=req_timeout)
                    if r_pk.status_code == 200 and r_pk.text.strip():
                        cand_pk = r_pk.text.strip()
                        if not cand_pk.startswith("<") and "html" not in cand_pk.lower():
                            public_key = cand_pk
                except Exception as e:
                    scraper_logger.warning(f"Error pre-warming tokens in auth worker: {e}")

                cookies_dict = candidate_session.cookies.get_dict()
                if tab_token:
                    cookies_dict["TabToken"] = tab_token
                elif not cookies_dict.get("TabToken"):
                    safe_tt = get_safe_tab_token(candidate_session)
                    if safe_tt:
                        cookies_dict["TabToken"] = safe_tt

                cookies_data = {
                    "cookies": cookies_dict,
                    "user_agent": headers.get('User-Agent', ''),
                    "saved_at": time.time(),
                    "created_at": time.time(),
                    "email": curr_email,
                    "account_email": curr_email,
                    "antiforgery_token": antiforgery_token,
                    "public_key": public_key
                }

                temp_file = target_file.with_suffix(".tmp")
                with open(temp_file, "w", encoding="utf-8") as fp:
                    json.dump(cookies_data, fp, ensure_ascii=False, indent=4)
                os.replace(temp_file, target_file)

                # Record dynamic login latency metric for adaptive pre-warming
                try:
                    from app.services.session_tracker import record_login_latency
                    record_login_latency(time.time() - send_otp_time)
                except Exception:
                    pass

                # Record account usage timestamp and active email
                mark_account_used(curr_email)
                global _last_active_email
                _last_active_email = curr_email.strip().lower()

                # Only update global RAM caches immediately if saving active session
                if not is_standby:
                    try:
                        record_session_start(curr_email, saved_at=cookies_data["saved_at"])
                        import app.services.scraper_engine as se
                        if antiforgery_token:
                            se._global_cached_token = antiforgery_token
                            se._global_search_mode_initialized = True
                        if public_key:
                            se._global_cached_public_key = public_key
                    except Exception:
                        pass
                    scraper_logger.info("Shared active session cookies saved & broadcast to all waiting users!")
                else:
                    scraper_logger.info(f"Hot-Standby session for '{curr_email}' pre-warmed and ready in {target_file.name}!")

                return cookies_dict

    except Exception as ex:
        scraper_logger.warning(f"Candidate worker error for {curr_email}: {ex}")
        if "captcha" not in str(ex).lower():
            mark_account_cooldown(curr_email, 30)

    return None


def authenticate_standby_account(exclude_email: Optional[str] = None) -> Optional[dict]:
    """
    Pre-warms an alternating standby session in the background and saves to standby_cookies.json.
    """
    target_account = get_next_rotating_account(exclude_email=exclude_email)
    if not target_account:
        scraper_logger.warning("[Standby] No candidate account available for standby authentication.")
        return None

    stop_event = threading.Event()
    scraper_logger.info(f"[Standby] Pre-warming standby session using account '{target_account['email']}' (Excluding: '{exclude_email}')...")
    res = _authenticate_single_account_worker(
        account=target_account,
        stop_event=stop_event,
        target_file=STANDBY_COOKIES_FILE,
        is_standby=True
    )
    return res


def promote_standby_to_active() -> bool:
    """
    Promotes standby_cookies.json to cookies.json with zero downtime (0ms instant swap).
    Instantly hot-reloads memory caches for AntiforgeryToken and Public Key.
    """
    with _auth_lock:
        if not os.path.exists(STANDBY_COOKIES_FILE):
            scraper_logger.warning("Cannot promote standby: standby_cookies.json not found.")
            return False

        try:
            with open(STANDBY_COOKIES_FILE, "r", encoding="utf-8") as f:
                standby_data = json.load(f)

            saved_at = standby_data.get("saved_at") or 0
            if (time.time() - saved_at) > COOKIE_EXPIRE_SECONDS:
                scraper_logger.warning("Cannot promote standby: standby_cookies.json has expired.")
                invalidate_standby_cookies()
                return False

            email_promoted = standby_data.get("email") or standby_data.get("account_email") or "unknown"

            # Record end of previous active session before swapping
            record_session_end(reason="PROACTIVE_HOT_SWAP")

            # Atomic swap to active cookies
            temp_file = COOKIES_FILE.with_suffix(".tmp")
            with open(temp_file, "w", encoding="utf-8") as fp:
                json.dump(standby_data, fp, ensure_ascii=False, indent=4)
            os.replace(temp_file, COOKIES_FILE)

            # Record account usage timestamp and active email
            mark_account_used(email_promoted)
            global _last_active_email
            _last_active_email = email_promoted.strip().lower()

            # Record start of the newly promoted active session
            record_session_start(email_promoted, saved_at=saved_at)

            # Remove standby file as it has now become active
            invalidate_standby_cookies()

            # Hot-reload in-memory caches on the newly promoted session (0ms instant transition)
            try:
                import app.services.scraper_engine as se
                se.reset_global_cache()

                aft = standby_data.get("antiforgery_token")
                pk = standby_data.get("public_key")
                if aft:
                    se._global_cached_token = aft
                    se._global_search_mode_initialized = True
                if pk:
                    se._global_cached_public_key = pk
            except Exception as e:
                scraper_logger.warning(f"Notice re-initializing token cache on promoted standby: {e}")

            scraper_logger.info(f"⚡ [HOT-SWAP] Successfully promoted Standby Session ('{email_promoted}') to ACTIVE with 0ms downtime!")
            try:
                from app.services.log_service import log_scraper_event
                log_scraper_event(
                    action="SESSION_HOT_SWAP_PROMOTION",
                    status="SUCCESS",
                    message=f"Promoted standby session for '{email_promoted}' to active (0ms downtime).",
                    account_used=email_promoted
                )
            except Exception:
                pass
            return True
        except Exception as e:
            scraper_logger.error(f"Failed to promote standby to active: {e}")
            return False


def login(session: requests.Session, retry_count: int = 0, max_retries: int = 5) -> dict:
    """
    Dual-Racing Multi-Account Login Engine (Fastest OTP Wins).
    Races top 2 ready accounts in parallel while keeping any additional accounts in reserve.
    The first account that verifies OTP immediately writes cookies and broadcasts to all users.
    """
    try:
        accounts = get_all_auth_accounts()
        if not accounts:
            raise AuthenticationFailedException("No active Gmail OTP accounts configured in database or .env!")

        ready_accounts = [a for a in accounts if a["cooldown_remaining_sec"] == 0]

        if not ready_accounts:
            min_wait = min(a["cooldown_remaining_sec"] for a in accounts)
            min_wait = max(min_wait, 3)
            # Fail fast if cooldown wait is excessively long to prevent hanging live API requests
            if min_wait > 25 or retry_count >= max_retries:
                raise PortalRateLimitException(f"All {len(accounts)} Gmail accounts in pool are in IP India cooldown ({min_wait}s remaining).")

            scraper_logger.info(f"All accounts in cooldown. Waiting {min_wait + 2}s for cooldown to expire...")
            time.sleep(min_wait + 2)
            return login(session, retry_count=retry_count + 1, max_retries=max_retries)

        # Single account fallback (Only race if at least 3 ready accounts exist, keeping reserve accounts unburned)
        if len(ready_accounts) <= 2:
            stop_evt = threading.Event()
            res = _authenticate_single_account_worker(ready_accounts[0], stop_evt)
            if res:
                return res
            if retry_count < max_retries:
                time.sleep(2)
                return login(session, retry_count=retry_count + 1, max_retries=max_retries)
            raise AuthenticationFailedException("Candidate account failed to authenticate.")

        # Dual-Race Pair (Rotate candidate accounts on each retry attempt so we don't hammer the same 2 accounts)
        shift = (retry_count * 2) % len(ready_accounts)
        rotated_pool = ready_accounts[shift:] + ready_accounts[:shift]
        racing_accounts = rotated_pool[:2]
        scraper_logger.info(f"Launching Dual-Racing Auth with {len(racing_accounts)} Gmail account(s) ({', '.join(a['email'] for a in racing_accounts)})...")

        stop_event = threading.Event()
        winner_cookies = None

        executor = ThreadPoolExecutor(max_workers=len(racing_accounts), thread_name_prefix="DualRace")
        try:
            def _staggered_worker(account_item, delay_sec):
                if delay_sec > 0:
                    time.sleep(delay_sec)
                return _authenticate_single_account_worker(account_item, stop_event)

            futures = {
                executor.submit(_staggered_worker, acc, i * 1.5): acc["email"]
                for i, acc in enumerate(racing_accounts)
            }

            for future in as_completed(futures):
                try:
                    result = future.result()
                    if result and not winner_cookies:
                        winner_cookies = result
                        stop_event.set()
                        break
                except Exception as e:
                    scraper_logger.warning(f"Racing worker exception: {e}")
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

        if winner_cookies:
            return winner_cookies

        if retry_count < max_retries:
            scraper_logger.info(f"Dual-race pair failed. Retrying pool (Attempt {retry_count + 1}/{max_retries})...")
            time.sleep(3)
            return login(session, retry_count=retry_count + 1, max_retries=max_retries)

    except TrademarkApiException:
        raise
    except Exception as e:
        scraper_logger.error(f"Login exception: {e}", exc_info=True)
        raise AuthenticationFailedException(f"Session authentication failed: {str(e)}")

    raise AuthenticationFailedException("All Gmail OTP accounts in racing pool failed to establish a session.")


def load_or_refresh_cookies(
    session: requests.Session,
    headers: dict,
    force_refresh: bool = False
) -> requests.Session:
    """
    Loads cookies from cookies.json if valid; otherwise performs automatic dual-racing OTP login.
    Thread-safe with double-check locking.
    """
    with _auth_lock:
        # Double-check lock: Even if force_refresh is True, if another thread literally JUST refreshed
        # the session (within last 25 seconds) and cookies are valid, reuse it to avoid duplicate race storms!
        if os.path.exists(COOKIES_FILE):
            try:
                with open(COOKIES_FILE, "r", encoding="utf-8") as f:
                    cdata = json.load(f)
                saved_at = cdata.get("saved_at") or cdata.get("created_at") or 0
                cookie_age = time.time() - saved_at

                if is_cookie_valid() and (not force_refresh or cookie_age < 25.0):
                    cookie_map = cdata.get("cookies", {})
                    session.cookies.clear()
                    session.cookies.update(cookie_map)
                    ua = cdata.get("user_agent")
                    if ua:
                        headers["User-Agent"] = ua
                    tab_token = cookie_map.get("TabToken", "") or get_safe_tab_token(session)
                    if tab_token:
                        headers["Tab-Token"] = tab_token
                    elif "Tab-Token" in headers:
                        del headers["Tab-Token"]

                    try:
                        import app.services.scraper_engine as se
                        aft = cdata.get("antiforgery_token")
                        pk = cdata.get("public_key")
                        if aft:
                            se._global_cached_token = aft
                            se._global_search_mode_initialized = True
                        if pk:
                            se._global_cached_public_key = pk
                    except Exception:
                        pass

                    return session
            except Exception as e:
                scraper_logger.warning(f"Failed to load cached cookies: {e}")

        # Perform dual-racing authentication
        cookies = login(session)
        if cookies:
            session.cookies.clear()
            session.cookies.update(cookies)
            try:
                if os.path.exists(COOKIES_FILE):
                    with open(COOKIES_FILE, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    ua = data.get("user_agent")
                    if ua:
                        headers["User-Agent"] = ua
            except Exception:
                pass
            tab_token = cookies.get("TabToken", "") or get_safe_tab_token(session)
            if tab_token:
                headers["Tab-Token"] = tab_token
            elif "Tab-Token" in headers:
                del headers["Tab-Token"]

        return session
