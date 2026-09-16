import re
from app.exceptions import InvalidApplicationNumberException


def validate_application_number_path(application_number: str) -> str:
    """Sanitizes application number and blocks malformed input / injection attempts."""
    clean = str(application_number).strip()
    if not clean or not re.match(r"^[A-Za-z0-9_\-]+$", clean):
        raise InvalidApplicationNumberException(f"Invalid application number format: '{application_number}'")
    return clean
