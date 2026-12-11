import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import BASE_URL, DOWNLOAD_DIR
from app.database import init_db
from app.api.v1.router import api_v1_router
from app.logger import app_logger
from app.services.session_daemon import session_daemon
from app.exceptions import TrademarkApiException
from fastapi.staticfiles import StaticFiles



@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup lifecycle
    app_logger.info("Initializing Trademark Data Extraction API service...")
    init_db()
    # Start Hot-Standby Warm Session Keeper Daemon
    session_daemon.start_in_background()
    yield
    # Shutdown lifecycle
    app_logger.info("Shutting down Trademark Data Extraction API service...")
    session_daemon.stop()


app = FastAPI(
    title="IP India Trademark Data Extraction & Daily Status API",
    description="""
## Enterprise Trademark Data Extraction & Daily Status Sync API

Production-ready REST API service for extracting official trademark application details, downloading documents, and syncing daily status changes with high resilience and error handling.
    """,
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan
)

# CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


import uuid
from app.services.log_service import (
    log_api_hit,
    log_system_error,
    extract_app_no_from_path,
    set_request_context,
)

# Request Timing & Diagnostic Middleware
@app.middleware("http")
async def add_process_time_header(request: Request, call_next):
    start_time = time.time()
    request_id = request.headers.get("X-Request-ID") or f"req_{str(uuid.uuid4())[:8]}"
    client_ip = request.client.host if request.client else "unknown"
    method = request.method
    path = request.url.path
    user_agent = request.headers.get("user-agent", "")
    request.state.request_id = request_id

    app_no = extract_app_no_from_path(path)
    set_request_context(request_id=request_id, application_number=app_no)

    try:
        response = await call_next(request)
        process_time = time.time() - start_time
        latency_ms = process_time * 1000.0
        response.headers["X-Process-Time"] = f"{process_time:.4f}s"
        response.headers["X-Request-ID"] = request_id
        
        if not path.startswith("/static") and not path.endswith((".png", ".ico", ".js", ".css")):
            app_logger.info(
                f"[{request_id}] API HIT: {method} {path} -> Status: {response.status_code} | Client: {client_ip} | Latency: {process_time:.4f}s"
            )
            # Save API Hit to PostgreSQL
            log_api_hit(
                method=method,
                path=path,
                status_code=response.status_code,
                client_ip=client_ip,
                latency_ms=latency_ms,
                request_id=request_id,
                application_number=app_no,
                user_agent=user_agent
            )
        return response
    except Exception as e:
        process_time = time.time() - start_time
        latency_ms = process_time * 1000.0
        app_logger.critical(
            f"[{request_id}] API HIT FAILED: {method} {path} | Client: {client_ip} | Latency: {process_time:.4f}s | Error: {e}",
            exc_info=True
        )
        # Save Error to PostgreSQL
        log_system_error(
            error_type=type(e).__name__,
            error_message=str(e),
            request_id=request_id,
            status_code=500,
            endpoint=f"{method} {path}",
            application_number=app_no,
            context_data={"client_ip": client_ip, "latency_ms": latency_ms}
        )
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error_code": "INTERNAL_SERVER_ERROR",
                "message": "An unexpected server error occurred.",
                "request_id": request_id,
                "details": str(e),
                "timestamp": datetime.now(timezone.utc).isoformat()
            },
            headers={"X-Process-Time": f"{process_time:.4f}s", "X-Request-ID": request_id}
        )


# Global Exception Handlers

@app.exception_handler(TrademarkApiException)
async def trademark_exception_handler(request: Request, exc: TrademarkApiException):
    """Handles domain-specific application exceptions."""
    req_id = getattr(request.state, "request_id", None)
    app_no = extract_app_no_from_path(request.url.path)
    app_logger.warning(f"Handled [{exc.error_code}] on {request.method} {request.url.path}: {exc.message}")
    log_system_error(
        error_type=exc.error_code,
        error_message=exc.message,
        request_id=req_id,
        status_code=exc.status_code,
        endpoint=f"{request.method} {request.url.path}",
        application_number=app_no,
        context_data={"details": exc.details}
    )
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "success": False,
            "error_code": exc.error_code,
            "message": exc.message,
            "request_id": req_id,
            "details": exc.details,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Handles Pydantic request validation errors."""
    req_id = getattr(request.state, "request_id", None)
    app_logger.warning(f"Validation error on {request.method} {request.url.path}: {exc.errors()}")
    log_system_error(
        error_type="VALIDATION_ERROR",
        error_message="Invalid request parameters or payload format.",
        request_id=req_id,
        status_code=422,
        endpoint=f"{request.method} {request.url.path}",
        application_number=extract_app_no_from_path(request.url.path),
        context_data={"validation_errors": exc.errors()}
    )
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "success": False,
            "error_code": "VALIDATION_ERROR",
            "message": "Invalid request parameters or payload format.",
            "request_id": req_id,
            "details": exc.errors(),
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Handles standard HTTP exceptions (404, 405, etc.)."""
    req_id = getattr(request.state, "request_id", None)
    if exc.status_code >= 400 and exc.status_code != 404:
        log_system_error(
            error_type=f"HTTP_{exc.status_code}",
            error_message=str(exc.detail),
            request_id=req_id,
            status_code=exc.status_code,
            endpoint=f"{request.method} {request.url.path}",
            application_number=extract_app_no_from_path(request.url.path)
        )
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "success": False,
            "error_code": f"HTTP_{exc.status_code}",
            "message": exc.detail,
            "request_id": req_id,
            "details": {},
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
    )


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    """Catches any unexpected unhandled exception."""
    req_id = getattr(request.state, "request_id", None)
    app_logger.critical(f"Unhandled Exception on {request.method} {request.url.path}: {exc}", exc_info=True)
    log_system_error(
        error_type=type(exc).__name__,
        error_message=str(exc),
        request_id=req_id,
        status_code=500,
        endpoint=f"{request.method} {request.url.path}",
        application_number=extract_app_no_from_path(request.url.path)
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "success": False,
            "error_code": "INTERNAL_SERVER_ERROR",
            "message": "An internal server error occurred. Our engineers have been notified.",
            "request_id": req_id,
            "details": {},
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
    )


# Mount static downloads directory for images and PDFs
app.mount("/downloads", StaticFiles(directory=str(DOWNLOAD_DIR)), name="downloads")

# Register API routers
app.include_router(api_v1_router)



@app.get("/", include_in_schema=False)
def root_redirect():
    """Redirects root URL to interactive Swagger API documentation."""
    return RedirectResponse(url="/docs")
