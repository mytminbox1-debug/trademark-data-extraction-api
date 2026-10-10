import sys
import logging

# Clean, professional console log format
LOG_FORMAT = "%(asctime)s | %(levelname)-7s | [%(name)s] %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def setup_logger(name: str = "API", level: int = logging.INFO) -> logging.Logger:
    """Configures a clean stream logger for terminal console (all persistent logs are saved in PostgreSQL)."""
    logger = logging.getLogger(name)
    logger.setLevel(level)
    logger.propagate = False

    if not logger.handlers:
        formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)

        # Console Stream Handler (UTF-8 safe)
        if hasattr(sys.stdout, "reconfigure"):
            try:
                sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(level)
        console_handler.setFormatter(formatter)
        logger.addHandler(console_handler)

    return logger


# Pre-configured loggers for API & Scraper layers (Stream to console only)
app_logger = setup_logger("API")
scraper_logger = setup_logger("SCRAPER")
