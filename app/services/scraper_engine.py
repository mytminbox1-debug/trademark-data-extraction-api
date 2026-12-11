import os
import re
import html
import time
import random
from typing import Optional, Dict, Any
from concurrent.futures import ThreadPoolExecutor
import requests
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from parsel import Selector

import json
import threading
from app.config import (
    BASE_URL,
    COOKIES_FILE,
    DELAY_BETWEEN_STEPS_MIN,
    DELAY_BETWEEN_STEPS_MAX,
    DELAY_REQUEST_JITTER_MIN,
    DELAY_REQUEST_JITTER_MAX,
    HTTP_MAX_RETRIES,
    HTTP_CONNECT_TIMEOUT,
    HTTP_READ_TIMEOUT,
    USER_AGENT_POOL,
)
from app.services.captcha_crypto import solve_math_captcha, rsa_encrypt
from app.services.auth_service import load_or_refresh_cookies
from app.logger import scraper_logger
from app.exceptions import (
    ScraperPortalException,
    RecordNotFoundException,
    CaptchaSolveException,
)

_global_cached_token: Optional[str] = None
_global_cached_public_key: Optional[str] = None
_global_search_mode_initialized: bool = False
_portal_search_lock = threading.Lock()


def reset_global_cache():
    """Resets in-memory cached tokens when session is renewed."""
    global _global_cached_token, _global_cached_public_key, _global_search_mode_initialized
    _global_cached_token = None
    _global_cached_public_key = None
    _global_search_mode_initialized = False


class TrademarkScraper:
    """
    Production-grade scraper engine for IP India Trademark portal.
    Features automated session auth, math CAPTCHA solving, RSA encryption,
    modal popup field extraction, and auto-healing sessions.
    """

    def __init__(self, session: Optional[requests.Session] = None):
        self.session = session or requests.Session()
        self.session.verify = False

        # Resilient HTTP connection pool with automatic retries on connection reset / 502 / 503 / 504
        retry_strategy = Retry(
            total=HTTP_MAX_RETRIES,
            backoff_factor=0.5,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["HEAD", "GET", "POST", "OPTIONS"]
        )
        adapter = HTTPAdapter(
            pool_connections=25,
            pool_maxsize=25,
            max_retries=retry_strategy
        )
        self.session.mount('https://', adapter)
        self.session.mount('http://', adapter)

        self._search_mode_initialized = False
        self.headers = {
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.9',
            'Connection': 'keep-alive',
            'User-Agent': random.choice(USER_AGENT_POOL),
        }

    def _human_delay(self):
        """Random jitter before each request to mimic natural human browsing."""
        delay = random.uniform(DELAY_REQUEST_JITTER_MIN, DELAY_REQUEST_JITTER_MAX)
        time.sleep(delay)

    def _step_delay(self):
        """Lightweight delay between operational steps."""
        delay = random.uniform(DELAY_BETWEEN_STEPS_MIN, DELAY_BETWEEN_STEPS_MAX)
        time.sleep(delay)

    def _ensure_session(self, force_refresh: bool = False):
        load_or_refresh_cookies(self.session, self.headers, force_refresh=force_refresh)

    def select_search_mode(self, force: bool = False) -> bool:
        """Sets National mode on the e-Register portal."""
        global _global_search_mode_initialized
        if (_global_search_mode_initialized or self._search_mode_initialized) and not force:
            return True
        for attempt in range(1, 4):
            try:
                self._ensure_session(force_refresh=False)
                self._human_delay()
                res_ereg = self.session.get(
                    f"{BASE_URL}/TradeMarkApplication/eregister",
                    headers=self.headers,
                    timeout=(HTTP_CONNECT_TIMEOUT, HTTP_READ_TIMEOUT)
                )
                token_match = re.search(r'name="AntiforgeryToken".*?value="(.*?)"', res_ereg.text)
                if token_match:
                    token = token_match.group(1)
                    headers_form = self.headers.copy()
                    headers_form["Content-Type"] = "application/x-www-form-urlencoded"
                    self._step_delay()
                    self.session.post(
                        f"{BASE_URL}/TradeMarkApplication/ViewRegisterForm",
                        headers=headers_form,
                        data={'Location': 'National', 'AntiforgeryToken': token},
                        timeout=(HTTP_CONNECT_TIMEOUT, HTTP_READ_TIMEOUT)
                    )
                    self._search_mode_initialized = True
                    _global_search_mode_initialized = True
                    return True
            except Exception as e:
                scraper_logger.warning(f"Error initializing National search mode (attempt {attempt}/3): {e}")
                time.sleep(0.5 * attempt)
        return False

    def get_antiforgery_token(self, force: bool = False) -> str:
        """Fetches active AntiforgeryToken from ViewRegistered page with global session caching."""
        global _global_cached_token, _global_search_mode_initialized
        if not force and _global_cached_token:
            return _global_cached_token

        if not force and os.path.exists(COOKIES_FILE):
            try:
                with open(COOKIES_FILE, "r", encoding="utf-8") as f:
                    cdata = json.load(f)
                    tok = cdata.get("antiforgery_token") or cdata.get("cookies", {}).get("AntiforgeryToken")
                    if tok:
                        _global_cached_token = tok
                        _global_search_mode_initialized = True
                        return tok
            except Exception:
                pass

        self.select_search_mode(force=force)
        self._human_delay()
        try:
            res = self.session.get(
                f"{BASE_URL}/TradeMarkApplication/ViewRegistered",
                headers=self.headers,
                timeout=(HTTP_CONNECT_TIMEOUT, HTTP_READ_TIMEOUT)
            )
            token_match = re.search(r'name="AntiforgeryToken".*?value="(.*?)"', res.text)
            if token_match:
                token = token_match.group(1)
                _global_cached_token = token
                _global_search_mode_initialized = True
                return token
        except Exception as e:
            scraper_logger.warning(f"Error fetching AntiforgeryToken from ViewRegistered: {e}")

        if not force:
            return self.get_antiforgery_token(force=True)

        raise ScraperPortalException("Failed to obtain AntiforgeryToken from IP India portal.")

    def solve_captcha(self) -> str:
        """Fetches and solves math/word-based CAPTCHA with auto-retry and dead-session detection."""
        self._ensure_session()
        for attempt in range(1, 5):
            try:
                self._human_delay()
                headers_captcha = self.headers.copy()
                headers_captcha['Accept'] = 'application/json, text/plain, */*'
                headers_captcha['X-Requested-With'] = 'XMLHttpRequest'
                headers_captcha['Referer'] = f"{BASE_URL}/TradeMarkApplication/ViewRegistered"

                res = self.session.get(
                    f"{BASE_URL}/TradeMarkApplication/GetCaptcha",
                    headers=headers_captcha,
                    timeout=(HTTP_CONNECT_TIMEOUT, HTTP_READ_TIMEOUT),
                    allow_redirects=False
                )

                # Check if portal session expired and redirected or returned HTML login page
                is_dead_session = (
                    res.status_code in (301, 302, 401, 403)
                    or (res.status_code == 200 and not res.text.strip().startswith("{"))
                )

                if is_dead_session:
                    scraper_logger.warning(f"GetCaptcha received redirect/HTML (attempt {attempt}/4). Attempting search mode re-synchronization...")
                    reinit_ok = self.select_search_mode(force=True)
                    if reinit_ok:
                        scraper_logger.info("[Scraper] Successfully re-synchronized National search mode on session.")
                        continue

                    scraper_logger.warning("Active session expired on IP India portal (Search mode re-init failed).")
                    from app.services.auth_service import invalidate_cookies, promote_standby_to_active, is_standby_cookie_valid
                    if is_standby_cookie_valid():
                        scraper_logger.info("[Scraper] Hot-swapping to ready Standby session immediately (0ms)...")
                        promote_standby_to_active()
                        self._ensure_session(force_refresh=False)
                        self.select_search_mode(force=True)
                    else:
                        if attempt >= 2:
                            invalidate_cookies(reason="CAPTCHA_HTML_LOGIN_REDIRECT")
                            self._ensure_session(force_refresh=True)
                        else:
                            self._ensure_session(force_refresh=False)
                        self.select_search_mode(force=True)
                    continue

                if res.status_code == 200:
                    question = res.json().get("question", "")
                    if question:
                        solved = solve_math_captcha(question)
                        return solved
            except Exception as ex:
                scraper_logger.warning(f"CAPTCHA attempt {attempt}/4 failed: {ex}")
                time.sleep(0.5)

        raise CaptchaSolveException("Failed to solve CAPTCHA after 4 attempts.")

    def get_public_key(self) -> str:
        global _global_cached_public_key
        if _global_cached_public_key and not _global_cached_public_key.startswith("<") and "html" not in _global_cached_public_key.lower():
            return _global_cached_public_key
        if os.path.exists(COOKIES_FILE):
            try:
                with open(COOKIES_FILE, "r", encoding="utf-8") as f:
                    cdata = json.load(f)
                    pk = cdata.get("public_key")
                    if pk and not pk.startswith("<") and "html" not in pk.lower():
                        _global_cached_public_key = pk
                        return pk
            except Exception:
                pass
        self._ensure_session()
        self._human_delay()
        try:
            res = self.session.get(
                f"{BASE_URL}/Crypto/GetPublicKey",
                headers=self.headers,
                timeout=(HTTP_CONNECT_TIMEOUT, HTTP_READ_TIMEOUT)
            )
            key = res.text.strip()
            if key and not key.startswith("<") and "html" not in key.lower():
                _global_cached_public_key = key
                return key
            # HTML returned -> session was dropped by portal
            _global_cached_public_key = None
            raise ScraperPortalException("Portal session dropped (Received HTML redirect instead of RSA PublicKey).")
        except ScraperPortalException:
            raise
        except Exception as e:
            _global_cached_public_key = None
            raise ScraperPortalException(f"Failed to fetch RSA PublicKey: {str(e)}")

    def validate_captcha(self, captcha_answer: str, public_key: str) -> bool:
        self._ensure_session()
        encrypted_captcha = rsa_encrypt(captcha_answer, public_key)
        payload = {"encryptedData": encrypted_captcha}
        self._human_delay()
        try:
            res = self.session.post(
                f"{BASE_URL}/TradeMarkApplication/ValidateCaptchaAjax",
                headers=self.headers,
                json=payload,
                timeout=(HTTP_CONNECT_TIMEOUT, HTTP_READ_TIMEOUT)
            )
            data = res.json()
            return data.get("success", True)
        except Exception as e:
            scraper_logger.warning(f"CAPTCHA validation network error (non-fatal): {e}")
            return True

    def store_application(self, app_no: str, public_key: str):
        self._ensure_session()
        encrypted_app_no = rsa_encrypt(str(app_no), public_key)
        payload = {"encryptedData": encrypted_app_no}
        self._human_delay()
        try:
            self.session.post(
                f"{BASE_URL}/TradeMarkApplication/StoreSessionDataEncrypted",
                headers=self.headers,
                json=payload,
                timeout=(HTTP_CONNECT_TIMEOUT, HTTP_READ_TIMEOUT)
            )
        except Exception as e:
            scraper_logger.warning(f"StoreSessionDataEncrypted network error: {e}")

    def track_click(self):
        pass

    def submit_form(self, token: str, captcha_answer: str, app_no: str) -> str:
        self._ensure_session()
        form_data = {
            "ApplicationNumber": str(app_no),
            "CaptchModel.CaptchaAnswer": captcha_answer,
            "__Invariant": "CaptchModel.CaptchaAnswer",
            "AntiforgeryToken": token
        }
        headers_form = self.headers.copy()
        headers_form["Content-Type"] = "application/x-www-form-urlencoded"
        self._human_delay()
        try:
            res = self.session.post(
                f"{BASE_URL}/TradeMarkApplication/ViewRegistration",
                headers=headers_form,
                data=form_data,
                timeout=(HTTP_CONNECT_TIMEOUT, HTTP_READ_TIMEOUT)
            )
            return res.text
        except Exception as e:
            raise ScraperPortalException(f"Search form submission failed for application #{app_no}: {str(e)}")

    def _get_safe_tab_token(self) -> str:
        token = next((c.value for c in self.session.cookies if c.name == "TabToken"), "")
        if not token:
            token = self.headers.get("Tab-Token", "")
        return token

    def extract_modal_details(self, res_html: str, antiforgery_token: str = "") -> dict:
        """Extracts modal popup fields (goods & services, correspondence, attorney, etc.)."""
        try:
            doc_token_match = re.search(r"onclick=\"ViewAppDetails\('([^']+)'\)\"", res_html)
            if not doc_token_match:
                doc_token_match = re.search(r'onclick="ViewAppDetails\(\'([^\']+)\'\)"', res_html)
            if not doc_token_match:
                return {}

            det_token = html.unescape(doc_token_match.group(1))
            tab_token_val = self._get_safe_tab_token()

            req_verif_token = antiforgery_token
            m_rvt = re.search(r'name=["\'](?:__RequestVerificationToken|AntiforgeryToken)["\'][^>]*value=["\']([^"\']+)["\']', res_html)
            if not m_rvt:
                m_rvt = re.search(r'value=["\']([^"\']+)["\'][^>]*name=["\'](?:__RequestVerificationToken|AntiforgeryToken)["\']', res_html)
            if m_rvt:
                req_verif_token = m_rvt.group(1)

            headers_form = {
                'Accept': '*/*',
                'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
                'Origin': 'https://tmrsearch.ipindia.gov.in',
                'Tab-Token': tab_token_val,
                'RequestVerificationToken': req_verif_token,
                'User-Agent': self.headers['User-Agent'],
                'X-Requested-With': 'XMLHttpRequest',
            }

            self._human_delay()
            res = self.session.post(
                f"{BASE_URL}/RegisteredTM/Details",
                headers=headers_form,
                data={'token': det_token},
                timeout=(HTTP_CONNECT_TIMEOUT, 15)
            )
            if res.status_code != 200 or not res.text.strip():
                res = self.session.post(
                    f"{BASE_URL}/RegisteredTM/ViewAppDetails",
                    headers=headers_form,
                    data={'token': det_token},
                    timeout=(HTTP_CONNECT_TIMEOUT, 15)
                )
            if res.status_code != 200:
                return {}

            sel = Selector(res.text)
            modal_data = {}

            # Parse label-value table cells
            label_xpath = '//table[contains(@class,"table")]//td[contains(@class,"label")]|//table[contains(@class,"table")]//td[contains(@style,"font-weight:bold")]|//table//td[contains(@style,"font-weight:bold")]|//table//td[contains(@style,"font-weight: bold")]'
            for td in sel.xpath(label_xpath):
                label_raw = td.xpath('string(.)').get("").strip()
                label_clean = re.sub(r'[\r\n\t:]+', ' ', label_raw).strip()
                if not label_clean:
                    continue
                val_td = td.xpath('following-sibling::td[1]')
                if val_td:
                    val_raw = val_td.xpath('string(.)').get("").strip()
                    val_clean = re.sub(r'[\r\n\t]+', ' ', val_raw).strip()
                    if label_clean and val_clean:
                        modal_data[f"Modal {label_clean}"] = val_clean

            if not modal_data:
                for tr in sel.xpath('//table//tr'):
                    tds = tr.xpath('.//td')
                    if len(tds) >= 2:
                        label_raw = tds[0].xpath('string(.)').get("").strip()
                        label_clean = re.sub(r'[\r\n\t:]+', ' ', label_raw).strip()
                        val_raw = tds[1].xpath('string(.)').get("").strip()
                        val_clean = re.sub(r'[\r\n\t]+', ' ', val_raw).strip()
                        if label_clean and val_clean and len(label_clean) < 60:
                            modal_data[f"Modal {label_clean}"] = val_clean

            return modal_data
        except Exception as e:
            scraper_logger.warning(f"Modal extraction failed: {e}")
            return {}

    def _scrape_pipeline(
        self,
        clean_app_no: str,
        download_documents: bool = False,
        fetch_modal: bool = True
    ) -> Dict[str, Any]:
        """Core execution pipeline for a single trademark extraction attempt."""
        # Synchronize active session cookies and search mode before worker threads
        self._ensure_session(force_refresh=False)
        self.select_search_mode(force=False)
        token = self.get_antiforgery_token()
        public_key = self.get_public_key()

        # Thread synchronization: Prevent concurrent workers from stomping on IP India's single CAPTCHA state
        with _portal_search_lock:
            # 1. Fetch & solve math captcha cleanly without race conditions
            captcha = self.solve_captcha()

            # 2. Store session data encrypted
            self.store_application(clean_app_no, public_key)

            # 3. Validate captcha
            self.validate_captcha(captcha, public_key)

            # 4. Submit search form
            res_html = self.submit_form(token, captcha, clean_app_no)

        # Handle portal JSON response (e.g. captcha error or search validation failure)
        res_trimmed = res_html.strip()
        if res_trimmed.startswith("{") and res_trimmed.endswith("}"):
            try:
                import json as _json
                j_resp = _json.loads(res_trimmed)
                j_msg = j_resp.get("message", "") or str(j_resp)
                if not j_resp.get("success", False):
                    if "unauthorized" in j_msg.lower() or "login" in j_msg.lower() or "expired" in j_msg.lower():
                        raise ScraperPortalException(f"Portal session unauthorized/dropped ({j_msg}). Auto-swapping session...")
                    raise CaptchaSolveException(f"Portal rejected search submission: {j_msg}")
            except _json.JSONDecodeError:
                pass

        sel = Selector(text=res_html, type='html')

        res_html_lower = res_html.lower()

        # Check for "Record Not Found"
        if "no record found" in res_html_lower or "record not found" in res_html_lower:
            raise RecordNotFoundException(f"Trademark application #{clean_app_no} not found on IP India portal.")

        # Check for CAPTCHA rejection in HTML
        if "captcha" in res_html_lower and ("invalid" in res_html_lower or "incorrect" in res_html_lower or "wrong" in res_html_lower):
            raise CaptchaSolveException("Portal indicated invalid CAPTCHA answer. Auto-retrying with fresh CAPTCHA...")

        # Parse main results table with multi-layer XPath fallback
        main_row = sel.xpath('//div[@class="table-responsive"]//table[contains(@class,"nav-justified")]//tr[2]')
        if not main_row:
            main_row = sel.xpath('//table[contains(@class,"nav-justified") and contains(@class,"table-bordered")]//tr[2]')
        if not main_row:
            main_row = sel.xpath('//table//tr[.//a[contains(@onclick, "ViewAppDetails") or contains(@onclick, "ViewRegistration") or contains(@href, "ViewAppDetails")]]')
        if not main_row:
            main_row = sel.xpath('//table[contains(@class,"table")]//tr[position()>1 and .//a]')

        if not main_row:
            # Check if genuinely redirected to login/home
            if "login" in res_html_lower or "/home/index" in res_html_lower or "session expired" in res_html_lower:
                raise ScraperPortalException("Portal session dropped (Received login redirect).")
            # Otherwise it's a captcha glitch or temporary blank page - retry with fresh captcha without killing session
            raise CaptchaSolveException("Main results table row missing in portal response. Retrying with fresh CAPTCHA...")

        def _td_text(n):
            texts = main_row.xpath(f'.//td[{n}]//text()').getall() if main_row else []
            return ' '.join(t.strip() for t in texts if t.strip())

        app_no_extracted = main_row.xpath('.//td[1]//a/text()').get('').strip() if main_row else ''
        if not app_no_extracted:
            app_no_extracted = clean_app_no

        filing_date      = _td_text(2)
        class_no         = _td_text(3)
        filing_mode      = _td_text(4)
        tm_applied_for   = _td_text(5)
        tm_type          = _td_text(6)
        user_detail      = _td_text(7)
        publication      = _td_text(8)
        valid_upto       = _td_text(9)
        proprietor_name  = _td_text(10)

        # Status extraction with fallback chain
        status_text = sel.xpath('//table[@class="nav-justified"]//tr[contains(., "Status:")]//span[contains(@style, "color:red")]/text()').get("").strip()
        if not status_text:
            status_text = sel.xpath('//table[@class="nav-justified"]//tr[contains(., "Status")]//span[contains(@style, "color:red")]/text()').get("").strip()
        if not status_text:
            status_text = sel.xpath('//span[contains(text(),"Status")]/following-sibling::span/text()').get("").strip()
        if not status_text:
            status_text = "Under Examination"

        data = {
            "Application Number": app_no_extracted,
            "Applicant Name": proprietor_name,
            "status": status_text,
            "Filing Date": filing_date,
            "Class": class_no,
            "TM Applied For": tm_applied_for,
            "TM Type": tm_type,
            "Filing Mode": filing_mode,
            "User Detail": user_detail,
            "Publication Details": publication,
            "Valid Upto": valid_upto,
        }

        # Extract Modal details
        if fetch_modal:
            self._step_delay()
            modal_details = self.extract_modal_details(res_html, token)
            data.update(modal_details)

        try:
            from app.services.log_service import log_scraper_event
            log_scraper_event(
                action="SCRAPE_STATUS",
                status="SUCCESS",
                message=f"Extracted details for application #{clean_app_no} (Status: {status_text})",
                application_number=clean_app_no,
                details={"status": status_text, "applicant": proprietor_name}
            )
        except Exception:
            pass

        return data

    def scrape_trademark(
        self,
        app_no: str,
        download_documents: bool = False,
        fetch_modal: bool = True,
        max_retries: int = 2
    ) -> Dict[str, Any]:
        """
        Executes trademark scraping pipeline with automated self-healing retry loop.
        Catches transient portal drops or captcha hiccups and retries without premature session invalidation.
        """
        clean_app_no = str(app_no).strip()
        last_exception = None

        for attempt in range(1, max_retries + 1):
            try:
                return self._scrape_pipeline(clean_app_no, download_documents=download_documents, fetch_modal=fetch_modal)
            except RecordNotFoundException:
                # Legitimate 404 - no need to retry
                raise
            except Exception as ex:
                last_exception = ex
                scraper_logger.warning(
                    f"[Scraper Retry] Application #{clean_app_no} attempt {attempt}/{max_retries} failed "
                    f"({type(ex).__name__}: {ex}). Retrying..."
                )
                if attempt < max_retries:
                    from app.services.auth_service import is_cookie_valid, invalidate_cookies, is_standby_cookie_valid, promote_standby_to_active
                    
                    is_session_expired = (
                        not is_cookie_valid()
                        or "session dropped" in str(ex).lower()
                        or "unauthorized" in str(ex).lower()
                        or "session unauthorized" in str(ex).lower()
                        or (attempt >= 2 and "expired session" in str(ex).lower())
                    )

                    if is_session_expired:
                        if is_standby_cookie_valid():
                            scraper_logger.info(f"[Scraper Retry] Session dropped. Hot-swapping to ready Standby session immediately (0ms)...")
                            promote_standby_to_active()
                            self._ensure_session(force_refresh=False)
                        else:
                            try:
                                invalidate_cookies(reason=f"RETRY_ERROR_{type(ex).__name__}")
                                self._ensure_session(force_refresh=True)
                            except Exception as auth_err:
                                scraper_logger.warning(f"Re-auth attempt notice: {auth_err}")
                    else:
                        # Existing session is intact (e.g. math CAPTCHA glitch or transient network error)
                        # Do NOT destroy cookies.json! Simply retry with the existing active session.
                        self._ensure_session(force_refresh=False)
                    time.sleep(0.5 * attempt)

        if isinstance(last_exception, (ScraperPortalException, CaptchaSolveException)):
            raise last_exception
        raise ScraperPortalException(f"Scraping failed for #{clean_app_no} after {max_retries} attempts: {str(last_exception)}")


