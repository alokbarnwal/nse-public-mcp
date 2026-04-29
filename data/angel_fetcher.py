"""Angel One historical-candle fetcher (temporary backfill module).

This module is a self-contained copy of the candle-fetching logic used in
``/home/ubuntu/swingtrader/`` (see ``infra/broker.py::connect_real`` and
``jobs/fetch.py``).  It is **only** used for the one-time Angel-driven
backfill and is removed by ``scripts/cleanup_angel.py`` afterwards — the
project's ongoing data pipeline remains yfinance-only.

Credentials live in ``/home/ubuntu/swingtrader/.env`` on the production
server and are loaded directly from that path; this module purposely
does **not** require the credentials to be copied or duplicated into
this project's ``.env``.

Public API:

* ``connect_angel()``                      — login (real session).
* ``build_date_chunks(...)``               — split [from, to] into <=N-day chunks.
* ``fetch_chunk(smart, token, ...)``       — single ``getCandleData`` call.
* ``parse_timestamp(ts_str)``              — Angel ISO ts -> "YYYY-MM-DD HH:MM:SS".

Intervals understood by the Angel API:

==========  ==================
nse-public  Angel constant
==========  ==================
daily       ONE_DAY
15min       FIFTEEN_MINUTE
5min        FIVE_MINUTE
==========  ==================
"""

from __future__ import annotations

import datetime as _dt
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# Path to the swingtrader .env on the production server.  We deliberately
# read from the existing file rather than duplicating the secrets into
# this project — the path is only valid on the Oracle box.
SWINGTRADER_ENV_PATH = Path("/home/ubuntu/swingtrader/.env")

ANGEL_DATE_FMT = "%Y-%m-%d %H:%M"

ANGEL_INTERVAL = {
    "daily": "ONE_DAY",
    "15min": "FIFTEEN_MINUTE",
    "5min":  "FIVE_MINUTE",
}

# Per-interval max chunk size enforced by the Angel API.  Daily is
# unlimited but we cap it anyway so a single bad response never blows up
# the run.
ANGEL_CHUNK_DAYS = {
    "daily": 365,
    "15min": 60,
    "5min":  60,
}


# ---------------------------------------------------------------------------
# credential loading
# ---------------------------------------------------------------------------

def _load_credentials() -> dict[str, str]:
    """Loads ANGEL_* env vars from the swingtrader .env on the server.

    Errors loudly with a clear message when the file is missing — this
    module is server-side only.
    """
    if not SWINGTRADER_ENV_PATH.exists():
        raise FileNotFoundError(
            "Angel credentials not found.  This script runs on the server only.\n"
            f"Expected env file at: {SWINGTRADER_ENV_PATH}"
        )
    load_dotenv(SWINGTRADER_ENV_PATH, override=False)

    creds = {
        "api_key":     os.environ.get("ANGEL_API_KEY", ""),
        "client_code": os.environ.get("ANGEL_CLIENT_CODE", ""),
        "password":    os.environ.get("ANGEL_MPIN") or os.environ.get("ANGEL_PASSWORD", ""),
        "totp_secret": os.environ.get("ANGEL_TOTP_SECRET", ""),
    }
    missing = [k for k, v in creds.items() if not v]
    if missing:
        raise RuntimeError(
            f"Angel credentials incomplete — missing: {missing}.  "
            f"Check {SWINGTRADER_ENV_PATH}"
        )
    return creds


# ---------------------------------------------------------------------------
# session
# ---------------------------------------------------------------------------

def connect_angel():
    """Create a real ``SmartConnect`` session.  Raises on failure.

    Always real; ``ANGEL_MOCK_MODE`` is irrelevant for the backfill
    pipeline because mocked candle data would be useless.
    """
    import pyotp                              # local import: optional dep
    from SmartApi import SmartConnect         # local import: optional dep

    creds = _load_credentials()
    totp = pyotp.TOTP(creds["totp_secret"]).now()
    smart = SmartConnect(api_key=creds["api_key"])
    data = smart.generateSession(creds["client_code"], creds["password"], totp)

    if not data.get("status"):
        raise RuntimeError(f"Angel One generateSession failed: {data}")

    logger.info("Angel One session created (client=%s)", creds["client_code"])
    return smart


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def parse_timestamp(ts_str: str) -> str:
    """Angel returns ISO-8601 with a ``+05:30`` offset; we strip the
    offset (already IST) and turn it into a plain ``"YYYY-MM-DD HH:MM:SS"``
    string suitable for direct insertion into a MySQL ``DATETIME``.
    """
    return ts_str[:19].replace("T", " ")


def build_date_chunks(from_dt: _dt.datetime, to_dt: _dt.datetime,
                      chunk_days: int) -> list[tuple[_dt.datetime, _dt.datetime]]:
    """Split ``[from_dt, to_dt]`` into consecutive ``chunk_days``-wide
    chunks.  No overlap, no gap.  Empty range returns ``[]``.
    """
    if from_dt >= to_dt:
        return []
    chunks: list[tuple[_dt.datetime, _dt.datetime]] = []
    cur = from_dt
    while cur < to_dt:
        end = min(cur + _dt.timedelta(days=chunk_days), to_dt)
        chunks.append((cur, end))
        cur = end + _dt.timedelta(minutes=1)
    return chunks


def fetch_chunk(smart, token: str, interval: str,
                from_dt: _dt.datetime, to_dt: _dt.datetime) -> list[tuple]:
    """One ``getCandleData`` call.  Returns a list of tuples
    ``(candle_time_str, open, high, low, close, volume)``.

    ``interval`` is the Angel constant (``ONE_DAY`` / ``FIFTEEN_MINUTE``
    / ``FIVE_MINUTE``).  Raises ``RuntimeError`` if the API rejects the
    request — caller is expected to retry/back-off as needed.
    """
    params = {
        "exchange":    "NSE",
        "symboltoken": token,
        "interval":    interval,
        "fromdate":    from_dt.strftime(ANGEL_DATE_FMT),
        "todate":      to_dt.strftime(ANGEL_DATE_FMT),
    }
    resp = smart.getCandleData(params)
    if not resp or not resp.get("status"):
        raise RuntimeError(f"getCandleData failed: {resp}")

    out: list[tuple] = []
    for candle in resp.get("data") or []:
        ts_str, o, h, l, c, v = candle
        out.append((
            parse_timestamp(ts_str),
            round(float(o), 2),
            round(float(h), 2),
            round(float(l), 2),
            round(float(c), 2),
            int(v),
        ))
    return out
