"""Shared driver for the intraday cron jobs (cron_5min, cron_15min)."""

from __future__ import annotations

import datetime as _dt
import logging
import time

from config.holidays import is_market_open, is_trading_day
from config.settings import IST, STOCK_LIMIT
from data.fetcher import FetchError, fetch_intraday
from data.updater import active_symbols, upsert_candles, write_fetch_log

logger = logging.getLogger(__name__)


def run_intraday_update(*, timeframe: str, interval: str, recent_days: int = 2) -> int:
    """Fetch the most recent intraday candles for the universe and upsert.

    The ``recent_days`` window covers the current trading session; yfinance
    will return whatever bars closed by the time we call. Re-running within a
    cron tick is idempotent because of the unique index.
    """
    now_ist = _dt.datetime.now(tz=IST)
    if not is_trading_day(now_ist.date()):
        logger.info("Skipping %s update: %s is not a trading day",
                    timeframe, now_ist.date())
        return 0
    if not is_market_open(now_ist):
        logger.info("Skipping %s update: market closed at %s IST", timeframe, now_ist)
        return 0

    universe = active_symbols()
    if STOCK_LIMIT:
        universe = universe[:STOCK_LIMIT]

    started = _dt.datetime.now()
    succeeded = 0
    failed: list[str] = []
    t0 = time.time()

    end = now_ist.date()
    start = end - _dt.timedelta(days=recent_days)

    for symbol, yf_symbol in universe:
        try:
            df = fetch_intraday(yf_symbol, interval=interval, start=start, end=end)
            upsert_candles(symbol, timeframe, df)
            succeeded += 1
        except FetchError as e:
            failed.append(f"{symbol}: {e}")
        except Exception as e:  # noqa: BLE001
            logger.exception("Unexpected error for %s", symbol)
            failed.append(f"{symbol}: {e}")

    write_fetch_log(
        job_type=f"cron_{timeframe}",
        timeframe=timeframe,
        attempted=len(universe),
        succeeded=succeeded,
        failed=len(failed),
        started_at=started,
        error_summary="; ".join(failed[:50]),
    )

    logger.info("cron_%s done: %d ok, %d failed, %ds",
                timeframe, succeeded, len(failed), int(time.time() - t0))
    return 0 if not failed else 2
