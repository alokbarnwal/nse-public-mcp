"""15-min indicator updater. Runs 5 min after each ``cron_15min`` candle fetch.

cron entries::
    20,35,50 9-15 * * 1-5 cd /home/ubuntu/nse-public-mcp && \\
        /home/ubuntu/nse-public-mcp/.venv/bin/python -m jobs.cron_indicators_15min
    5 16 * * 1-5          cd /home/ubuntu/nse-public-mcp && \\
        /home/ubuntu/nse-public-mcp/.venv/bin/python -m jobs.cron_indicators_15min

(The 16:05 entry covers the final 15:45 candle, fetched ~16:00.) Guards on
``is_trading_day``; ``--recent`` makes the run a no-op when nothing changed.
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
        logger.info("Skipping indicators_15min: %s is not a trading day", now_ist.date())
        return 0
    return run(timeframe="15min", recent=True)


if __name__ == "__main__":
    sys.exit(main())
