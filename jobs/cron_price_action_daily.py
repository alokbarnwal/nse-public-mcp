"""Daily price-action updater. Runs 5 min after ``cron_indicators_daily``
so the latest indicator state is in the DB when PA features query candles.

cron entry::
    35 18 * * 1-5 cd /home/ubuntu/nse-public-mcp && \\
        /usr/bin/python3 -m jobs.cron_price_action_daily
"""

from __future__ import annotations

import datetime as _dt
import logging
import sys

from config.holidays import is_trading_day
from config.settings import IST
from price_action.runner import run

logger = logging.getLogger(__name__)


def main() -> int:
    now_ist = _dt.datetime.now(tz=IST)
    if not is_trading_day(now_ist.date()):
        logger.info("Skipping price_action_daily: %s is not a trading day",
                    now_ist.date())
        return 0
    return run(timeframe="daily", all_features=True, recent=True)


if __name__ == "__main__":
    sys.exit(main())
