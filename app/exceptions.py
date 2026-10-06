from typing import Optional, Dict, Any


class TrademarkApiException(Exception):
    """Base exception for all Trademark Data Extraction API errors."""
    status_code: int = 500
    error_code: str = "INTERNAL_SERVER_ERROR"
    message: str = "An unexpected internal error occurred."

    def __init__(
        self,
        message: Optional[str] = None,
        error_code: Optional[str] = None,
        status_code: Optional[int] = None,
        details: Optional[Dict[str, Any]] = None
    ):
        self.message = message or self.message
        self.error_code = error_code or self.error_code
        self.status_code = status_code or self.status_code
        self.details = details or {}
        super().__init__(self.message)


class RecordNotFoundException(TrademarkApiException):
    status_code = 404
    error_code = "RECORD_NOT_FOUND"
    message = "The requested trademark application record was not found."


class InvalidApplicationNumberException(TrademarkApiException):
    status_code = 400
    error_code = "INVALID_APPLICATION_NUMBER"
    message = "The provided application number is invalid or improperly formatted."


class ScraperPortalException(TrademarkApiException):
    status_code = 502
    error_code = "IP_INDIA_PORTAL_ERROR"
    message = "Failed to communicate with IP India portal or received an invalid response."


class PortalRateLimitException(TrademarkApiException):
    status_code = 429
    error_code = "PORTAL_RATE_LIMIT_EXCEEDED"
    message = "IP India portal rate limit or cooldown encountered. Please retry after a brief delay."


class AuthenticationFailedException(TrademarkApiException):
    status_code = 503
    error_code = "AUTHENTICATION_FAILED"
    message = "Failed to authenticate session with IP India portal via Gmail OTP."


class CaptchaSolveException(TrademarkApiException):
    status_code = 500
    error_code = "CAPTCHA_SOLVE_FAILED"
    message = "Failed to solve arithmetic CAPTCHA returned by the portal."


class DocumentDownloadException(TrademarkApiException):
    status_code = 500
    error_code = "DOCUMENT_DOWNLOAD_FAILED"
    message = "Failed to download or stream document from the portal."


class DocumentNotFoundException(TrademarkApiException):
    status_code = 404
    error_code = "DOCUMENT_NOT_FOUND"
    message = "The requested document file was not found on disk."


class DatabaseException(TrademarkApiException):
    status_code = 500
    error_code = "DATABASE_ERROR"
    message = "A database operation failed."


class BatchJobNotFoundException(TrademarkApiException):
    status_code = 404
    error_code = "BATCH_JOB_NOT_FOUND"
    message = "The requested bulk extraction job was not found."


class UnauthorizedException(TrademarkApiException):
    status_code = 401
    error_code = "UNAUTHORIZED"
    message = "Invalid or missing API Key. Please provide a valid 'X-API-Key' header or 'api_key' query parameter."
