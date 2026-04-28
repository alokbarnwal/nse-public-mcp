"""Project-wide settings loaded from .env.

Importing this module also configures rotating-file logging into ``logs/``.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
from pathlib import Path

import pytz
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
LOGS_DIR = ROOT / "logs"
LOGS_DIR.mkdir(exist_ok=True)

load_dotenv(ROOT / ".env")

DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_NAME = os.getenv("DB_NAME", "nse_public")
DB_USER = os.getenv("DB_USER", "nse_writer")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
STOCK_LIMIT = int(os.getenv("STOCK_LIMIT", "0")) or None  # None = no limit

IST = pytz.timezone("Asia/Kolkata")

# Market hours (IST). Continuous trading session.
MARKET_OPEN_HOUR = 9
MARKET_OPEN_MINUTE = 15
MARKET_CLOSE_HOUR = 15
MARKET_CLOSE_MINUTE = 30

# Retention windows (days) — enforced by jobs/cron_daily.py
RETENTION_DAYS = {
    "daily": 5 * 365 + 2,    # 5 years
    "15min": 2 * 365 + 1,    # 2 years
    "5min":  6 * 30 + 5,     # 6 months (~185 days)
}

# Backfill targets
BACKFILL_DAYS = {
    "daily": 5 * 365,
    "15min": 2 * 365,
    "5min":  6 * 30,
}

# yfinance limits — max history per single intraday request
YF_INTRADAY_WINDOW_DAYS = 60

# Fetcher politeness
FETCH_RETRIES = 3
FETCH_BACKOFF_SECONDS = (2, 4, 8)
FETCH_DELAY_RANGE = (1.0, 3.0)  # uniform seconds between requests

USER_AGENTS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0",
)


def _configure_root_logger() -> None:
    root = logging.getLogger()
    if getattr(root, "_nse_configured", False):
        return
    root.setLevel(LOG_LEVEL)

    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    stream = logging.StreamHandler()
    stream.setFormatter(fmt)
    root.addHandler(stream)

    file_handler = logging.handlers.RotatingFileHandler(
        LOGS_DIR / "nse_public.log",
        maxBytes=10 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)

    root._nse_configured = True  # type: ignore[attr-defined]


_configure_root_logger()
