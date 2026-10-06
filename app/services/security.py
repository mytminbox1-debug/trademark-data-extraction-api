import os
import secrets
from typing import Optional, Set
from fastapi import Security, HTTPException, status
from fastapi.security import APIKeyHeader, APIKeyQuery
from app.config import PROJECT_ROOT, API_SECRET_KEY, API_KEYS_RAW
from app.exceptions import UnauthorizedException

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False, description="Primary API Key authentication header")
api_key_query = APIKeyQuery(name="api_key", auto_error=False, description="Query parameter API Key authentication fallback")


def get_allowed_api_keys() -> Set[str]:
    """
    Returns set of valid API keys configured in .env.
    Dynamically re-checks .env so key updates take effect live.
    """
    try:
        from dotenv import load_dotenv
        load_dotenv(dotenv_path=PROJECT_ROOT / ".env", override=True)
    except Exception:
        pass

    keys = set()
    primary = os.getenv("API_SECRET_KEY", os.getenv("API_KEY", API_SECRET_KEY)).strip("\"' \t\r\n")
    if primary:
        keys.add(primary)

    raw_multi = os.getenv("API_KEYS", API_KEYS_RAW).strip("\"' \t\r\n")
    if raw_multi:
        for k in raw_multi.split(","):
            clean_k = k.strip("\"' \t\r\n")
            if clean_k:
                keys.add(clean_k)

    return keys


def verify_api_key(
    header_key: Optional[str] = Security(api_key_header),
    query_key: Optional[str] = Security(api_key_query)
) -> str:
    """
    Validates API key from 'X-API-Key' header or '?api_key=' query parameter.
    Rejects unauthorized access with 401 Unauthorized status.
    """
    provided_key = (header_key or query_key or "").strip()
    if not provided_key:
        raise UnauthorizedException(
            message="Missing API Key. Please provide your key via 'X-API-Key' header or 'api_key' query parameter."
        )

    allowed_keys = get_allowed_api_keys()
    
    # Constant-time comparison to prevent timing attacks
    is_valid = any(secrets.compare_digest(provided_key, expected) for expected in allowed_keys)
    if not is_valid:
        raise UnauthorizedException(
            message="Invalid API Key. Access denied."
        )

    return provided_key
