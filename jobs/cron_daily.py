"""Daily EOD updater + retention cleanup. Runs once at 18:00 IST on trading days.

cron entry::
    0 18 * * 1-5 cd /home/ubuntu/nse-public-mcp && \\
        /home/ubuntu/nse-public-mcp/.venv/bin/python -m jobs.cron_daily
"""

from __future__ import annotations

import datetime as _dt
import logging
import sys
import time

from config.holidays import is_trading_day
from config.settings import IST, RETENTION_DAYS, STOCK_LIMIT
from data.fetcher import FetchError, fetch_daily
from data.updater import (
    active_symbols,
    purge_older_than,
    upsert_candles,
    write_fetch_log,
)

logger = logging.getLogger(__name__)


def _purge_retention() -> None:
    today = _dt.date.today()
    purge_older_than(
        "candles_5min", "candle_time",
        today - _dt.timedelta(days=RETENTION_DAYS["5min"]),
    )
    purge_older_than(
        "candles_15min", "candle_time",
        today - _dt.timedelta(days=RETENTION_DAYS["15min"]),
    )
    purge_older_than(
        "candles_daily", "candle_date",
        today - _dt.timedelta(days=RETENTION_DAYS["daily"]),
    )


def main() -> int:
    now_ist = _dt.datetime.now(tz=IST)
    if not is_trading_day(now_ist.date()):
        logger.info("Skipping cron_daily: %s is not a trading day", now_ist.date())
        return 0

    universe = active_symbols()
    if STOCK_LIMIT:
        universe = universe[:STOCK_LIMIT]

    started = _dt.datetime.now()
    succeeded = 0
    failed: list[str] = []
    t0 = time.time()

    for symbol, yf_symbol in universe:
        try:
            df = fetch_daily(yf_symbol, period="5d")
            df = df.tail(1)  # only today's candle
            upsert_candles(symbol, "daily", df)
            succeeded += 1
        except FetchError as e:
            failed.append(f"{symbol}: {e}")
        except Exception as e:  # noqa: BLE001
            logger.exception("Unexpected error for %s", symbol)
            failed.append(f"{symbol}: {e}")

    write_fetch_log(
        job_type="cron_daily",
        timeframe="daily",
        attempted=len(universe),
        succeeded=succeeded,
        failed=len(failed),
        started_at=started,
        error_summary="; ".join(failed[:50]),
    )

    try:
        _purge_retention()
    except Exception:  # noqa: BLE001
        logger.exception("Retention cleanup failed")

    logger.info("cron_daily done: %d ok, %d failed, %ds",
                succeeded, len(failed), int(time.time() - t0))
    return 0 if not failed else 2


if __name__ == "__main__":
    sys.exit(main())
