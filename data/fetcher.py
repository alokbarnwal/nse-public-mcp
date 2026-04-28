"""yfinance wrapper with retry, jitter, UA rotation, and validation.

All public functions return a normalized DataFrame with columns:
    [open, high, low, close, volume]
Index is timezone-naive ``DatetimeIndex`` (IST localized then stripped).
"""

from __future__ import annotations

import datetime as _dt
import logging
import random
import time
from typing import Callable

import pandas as pd
import yfinance as yf

from config.settings import (
    FETCH_BACKOFF_SECONDS,
    FETCH_DELAY_RANGE,
    FETCH_RETRIES,
    IST,
    USER_AGENTS,
)

logger = logging.getLogger(__name__)


class FetchError(Exception):
    """Raised when yfinance returns no usable data after all retries."""


# ---------------------------------------------------------------------------
# internals
# ---------------------------------------------------------------------------

def _polite_sleep() -> None:
    time.sleep(random.uniform(*FETCH_DELAY_RANGE))


def _normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Lowercase columns, keep OHLCV only, drop NaN/zero-volume noise rows.

    Returns an empty DataFrame if input is empty / invalid.
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    # yfinance can return MultiIndex columns when multiple tickers; we only
    # ever pass one, so flatten defensively.
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    df = df.rename(columns=str.lower)
    keep = [c for c in ("open", "high", "low", "close", "volume") if c in df.columns]
    df = df[keep].copy()

    # Drop rows where any OHLC is NaN — yfinance occasionally returns
    # placeholder rows around session boundaries.
    df = df.dropna(subset=["open", "high", "low", "close"])

    # Filter implausible negative prices.
    df = df[(df["open"] > 0) & (df["close"] > 0)]

    if "volume" in df.columns:
        df["volume"] = df["volume"].fillna(0).astype("int64")

    # Strip timezone from index (we'll persist as DATETIME / DATE).
    if df.index.tz is not None:
        df.index = df.index.tz_convert(IST).tz_localize(None)

    return df


def _with_retry(label: str, fn: Callable[[], pd.DataFrame]) -> pd.DataFrame:
    last_err: Exception | None = None
    for attempt in range(1, FETCH_RETRIES + 1):
        try:
            df = fn()
            df = _normalize(df)
            if df.empty:
                raise FetchError(f"empty frame from {label}")
            return df
        except Exception as e:  # noqa: BLE001
            last_err = e
            if attempt < FETCH_RETRIES:
                backoff = FETCH_BACKOFF_SECONDS[attempt - 1]
                logger.warning("%s: attempt %d failed (%s); retrying in %ds",
                               label, attempt, e, backoff)
                time.sleep(backoff)
            else:
                logger.error("%s: all %d attempts failed", label, FETCH_RETRIES)
    raise FetchError(f"{label}: {last_err}") from last_err


def _ticker(yf_symbol: str) -> yf.Ticker:
    # Rotate UA per request — yfinance reads from requests session.
    session = None
    try:
        import requests
        session = requests.Session()
        session.headers["User-Agent"] = random.choice(USER_AGENTS)
        return yf.Ticker(yf_symbol, session=session)
    except Exception:
        # If session injection fails, fall back to default Ticker.
        return yf.Ticker(yf_symbol)


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------

def fetch_daily(yf_symbol: str, period: str = "5y") -> pd.DataFrame:
    """Daily OHLCV for the given period (yfinance ``period`` syntax)."""
    label = f"daily {yf_symbol} period={period}"

    def _go() -> pd.DataFrame:
        return _ticker(yf_symbol).history(period=period, interval="1d", auto_adjust=False)

    df = _with_retry(label, _go)
    _polite_sleep()
    return df


def fetch_intraday(yf_symbol: str, interval: str, start: _dt.date, end: _dt.date) -> pd.DataFrame:
    """Intraday OHLCV for ``[start, end]``. Caller MUST chunk into ≤60-day windows.

    ``interval`` must be one of yfinance's intraday strings: "1m", "5m", "15m", "30m", "60m".
    """
    label = f"intraday {yf_symbol} {interval} {start}..{end}"

    def _go() -> pd.DataFrame:
        return _ticker(yf_symbol).history(
            start=start.isoformat(),
            end=(end + _dt.timedelta(days=1)).isoformat(),
            interval=interval,
            auto_adjust=False,
            prepost=False,
        )

    df = _with_retry(label, _go)
    _polite_sleep()
    return df


def fetch_quote(yf_symbol: str) -> dict:
    """Latest LTP + day change. Returns ``{}`` on failure rather than raising."""
    try:
        info = _ticker(yf_symbol).fast_info
        ltp = float(info.get("last_price") or 0.0)
        prev = float(info.get("previous_close") or 0.0)
        return {
            "symbol": yf_symbol,
            "ltp": ltp,
            "prev_close": prev,
            "change": ltp - prev,
            "change_pct": ((ltp - prev) / prev * 100.0) if prev else 0.0,
            "day_volume": int(info.get("last_volume") or 0),
        }
    except Exception as e:  # noqa: BLE001
        logger.warning("fetch_quote(%s) failed: %s", yf_symbol, e)
        return {}
