"""Daily indicator updater. Runs at 18:30 IST on trading days, after the
``cron_daily`` candle fetch at 18:00.

cron entry::
    30 18 * * 1-5 cd /home/ubuntu/nse-public-mcp && \\
        /home/ubuntu/nse-public-mcp/.venv/bin/python -m jobs.cron_indicators_daily
"""

from __future__ import annotations

import datetime as _dt
import logging
import sys

from config.holidays import is_trading_day
from config.settings import IST
from indicators.runner import run

logger = logging.getLogger(__name__)


def main() -> int:
    now_ist = _dt.datetime.now(tz=IST)
    if not is_trading_day(now_ist.date()):
        logger.info("Skipping indicators_daily: %s is not a trading day", now_ist.date())
        return 0
    return run(timeframe="daily", recent=True)


if __name__ == "__main__":
    sys.exit(main())
