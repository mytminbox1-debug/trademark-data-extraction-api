import os
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Load .env file from project root
load_dotenv(dotenv_path=PROJECT_ROOT / ".env")

# Base URLs & Endpoints
BASE_URL = os.getenv("URL", "https://tmrsearch.ipindia.gov.in/estatus").strip("\"' \t\r\n").rstrip("/")

# Database Configuration
_raw_db_url = os.getenv("DATABASE_URL", "").strip("\"' \t\r\n")
if _raw_db_url:
    if _raw_db_url.startswith("postgres://"):
        _raw_db_url = _raw_db_url.replace("postgres://", "postgresql+psycopg://", 1)
    elif _raw_db_url.startswith("postgresql://") and not _raw_db_url.startswith("postgresql+"):
        _raw_db_url = _raw_db_url.replace("postgresql://", "postgresql+psycopg://", 1)

if not _raw_db_url:
    DATABASE_URL = f"sqlite:///{PROJECT_ROOT / 'trademark_master.db'}"
else:
    DATABASE_URL = _raw_db_url

# Database Pool Settings
DB_POOL_SIZE = int(str(os.getenv("DB_POOL_SIZE", "30")).strip("\"' \t\r\n"))
DB_MAX_OVERFLOW = int(str(os.getenv("DB_MAX_OVERFLOW", "20")).strip("\"' \t\r\n"))
DB_POOL_RECYCLE = int(str(os.getenv("DB_POOL_RECYCLE", "1800")).strip("\"' \t\r\n"))  # 30 mins
DB_POOL_TIMEOUT = int(str(os.getenv("DB_POOL_TIMEOUT", "15")).strip("\"' \t\r\n"))
CLEAR_DB_ON_DEPLOY = os.getenv("CLEAR_DB_ON_DEPLOY", "true").strip().lower() in ("true", "1", "yes")

# Credentials & User Settings for IMAP OTP Login
EMAIL = os.getenv("EMAIL", "nirajchauhan5911@gmail.com").strip("\"' \t\r\n")
APP_PASSWORD = os.getenv("APP_PASSWORD", "").strip("\"' \t\r\n")
MOBILE = os.getenv("MOBILE", "").strip("\"' \t\r\n")

COOKIES_FILE = PROJECT_ROOT / "cookies.json"
STANDBY_COOKIES_FILE = PROJECT_ROOT / "standby_cookies.json"
SESSION_HISTORY_FILE = PROJECT_ROOT / "session_history.json"

# API Security Keys (X-API-Key Header or api_key query param)
API_SECRET_KEY = os.getenv("API_SECRET_KEY", os.getenv("API_KEY", "tm_live_secret_key")).strip("\"' \t\r\n")
API_KEYS_RAW = os.getenv("API_KEYS", "").strip("\"' \t\r\n")

# Session & Cookie Expiry Settings (in seconds)
COOKIE_EXPIRE_SECONDS = 25 * 60  # 25 minutes (proven in 6c000ce)
STANDBY_PREWARM_THRESHOLD_SECONDS = int(os.getenv("STANDBY_PREWARM_THRESHOLD_SECONDS", str(18 * 60)))  # 18 minutes
PROACTIVE_RENEWAL_SECONDS = int(os.getenv("PROACTIVE_RENEWAL_SECONDS", str(22 * 60)))  # 22 minutes (stable 22-minute lifespan)
HEARTBEAT_INTERVAL_SECONDS = int(os.getenv("HEARTBEAT_INTERVAL_SECONDS", "60"))  # 60s keep-alive
IMAP_TIMEOUT_SECONDS = int(os.getenv("IMAP_TIMEOUT_SECONDS", "45"))

# Anti-Bot Rate Limiting & Delays (Ultra-Fast Zero-Overhead Mode)
DELAY_BETWEEN_APPS_MIN = float(os.getenv("DELAY_BETWEEN_APPS_MIN", "0.0"))
DELAY_BETWEEN_APPS_MAX = float(os.getenv("DELAY_BETWEEN_APPS_MAX", "0.02"))
DELAY_BETWEEN_STEPS_MIN = float(os.getenv("DELAY_BETWEEN_STEPS_MIN", "0.0"))
DELAY_BETWEEN_STEPS_MAX = float(os.getenv("DELAY_BETWEEN_STEPS_MAX", "0.01"))
DELAY_REQUEST_JITTER_MIN = float(os.getenv("DELAY_REQUEST_JITTER_MIN", "0.0"))
DELAY_REQUEST_JITTER_MAX = float(os.getenv("DELAY_REQUEST_JITTER_MAX", "0.01"))

# HTTP Client Timeouts & Retries (Optimized for fast failover and lock release)
HTTP_MAX_RETRIES = int(os.getenv("HTTP_MAX_RETRIES", "1"))
HTTP_CONNECT_TIMEOUT = int(os.getenv("HTTP_CONNECT_TIMEOUT", "8"))
HTTP_READ_TIMEOUT = int(os.getenv("HTTP_READ_TIMEOUT", "18"))

# User-Agent Pool for Rotation
USER_AGENT_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:123.0) Gecko/20100101 Firefox/123.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Edge/122.0.0.0 Safari/537.36",
]

# Trademark Journal Settings
DOWNLOAD_DIR = Path(os.getenv("DOWNLOAD_DIR", str(PROJECT_ROOT / "downloads")))
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
(DOWNLOAD_DIR / "journals").mkdir(parents=True, exist_ok=True)
(DOWNLOAD_DIR / "images").mkdir(parents=True, exist_ok=True)

JOURNAL_BASE_URL = os.getenv("JOURNAL_BASE_URL", "https://search.ipindia.gov.in/IPOJournal/Journal/Trademark").strip("\"' \t\r\n")
JOURNAL_DOWNLOAD_URL = os.getenv("JOURNAL_DOWNLOAD_URL", "https://search.ipindia.gov.in/IPOJournal/Journal/ViewJournal").strip("\"' \t\r\n")
JOURNAL_DOWNLOAD_TIMEOUT = int(os.getenv("JOURNAL_DOWNLOAD_TIMEOUT", "180"))
MAX_JOURNALS_TO_SCRAPE = int(os.getenv("MAX_JOURNALS_TO_SCRAPE", "1"))

