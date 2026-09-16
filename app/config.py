import os
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Load .env file from project root
load_dotenv(dotenv_path=PROJECT_ROOT / ".env")

# Base URLs & Endpoints
BASE_URL = os.getenv("URL", "https://tmrsearch.ipindia.gov.in/estatus").rstrip("/")

# Database Configuration
_raw_db_url = os.getenv("DATABASE_URL", "").strip()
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
DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "20"))
DB_MAX_OVERFLOW = int(os.getenv("DB_MAX_OVERFLOW", "10"))
DB_POOL_RECYCLE = int(os.getenv("DB_POOL_RECYCLE", "1800"))  # 30 mins
DB_POOL_TIMEOUT = int(os.getenv("DB_POOL_TIMEOUT", "30"))

# Credentials & User Settings for IMAP OTP Login
EMAIL = os.getenv("EMAIL", "nirajchauhan5911@gmail.com")
APP_PASSWORD = os.getenv("APP_PASSWORD", "")
MOBILE = os.getenv("MOBILE", "")

COOKIES_FILE = PROJECT_ROOT / "cookies.json"

# Session & Cookie Expiry Settings (in seconds)
COOKIE_EXPIRE_SECONDS = 25 * 60  # 25 minutes
IMAP_TIMEOUT_SECONDS = int(os.getenv("IMAP_TIMEOUT_SECONDS", "45"))

# Anti-Bot Rate Limiting & Delays (Polite Scraper Settings)
DELAY_BETWEEN_APPS_MIN = float(os.getenv("DELAY_BETWEEN_APPS_MIN", "1.5"))
DELAY_BETWEEN_APPS_MAX = float(os.getenv("DELAY_BETWEEN_APPS_MAX", "3.0"))
DELAY_BETWEEN_STEPS_MIN = float(os.getenv("DELAY_BETWEEN_STEPS_MIN", "0.3"))
DELAY_BETWEEN_STEPS_MAX = float(os.getenv("DELAY_BETWEEN_STEPS_MAX", "0.7"))
DELAY_REQUEST_JITTER_MIN = float(os.getenv("DELAY_REQUEST_JITTER_MIN", "0.1"))
DELAY_REQUEST_JITTER_MAX = float(os.getenv("DELAY_REQUEST_JITTER_MAX", "0.2"))

# HTTP Client Timeouts & Retries
HTTP_MAX_RETRIES = int(os.getenv("HTTP_MAX_RETRIES", "3"))
HTTP_CONNECT_TIMEOUT = int(os.getenv("HTTP_CONNECT_TIMEOUT", "10"))
HTTP_READ_TIMEOUT = int(os.getenv("HTTP_READ_TIMEOUT", "25"))

# User-Agent Pool for Rotation
USER_AGENT_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:123.0) Gecko/20100101 Firefox/123.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Edge/122.0.0.0 Safari/537.36",
]
