"""5-min price-action updater. Runs ~2 min after each ``cron_indicators_5min``.
Computes only the intraday-relevant features.

cron entries::
    9-54/15 9-15 * * 1-5 cd /home/ubuntu/nse-public-mcp && \\
        /usr/bin/python3 -m jobs.cron_price_action_5min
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
        logger.info("Skipping price_action_5min: %s is not a trading day",
                    now_ist.date())
        return 0
    return run(
        timeframe="5min",
        features=["candle_patterns", "breakouts", "volume_profile"],
        recent=True,
    )


if __name__ == "__main__":
    sys.exit(main())
