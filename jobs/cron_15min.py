"""15-minute candle updater. Run via cron every 15 min during market hours.

cron entry::
    */15 9-15 * * 1-5 cd /home/ubuntu/nse-public-mcp && \\
        /home/ubuntu/nse-public-mcp/.venv/bin/python -m jobs.cron_15min
"""

from __future__ import annotations

import sys

from jobs._common import run_intraday_update


def main() -> int:
    return run_intraday_update(timeframe="15min", interval="15m", recent_days=2)


if __name__ == "__main__":
    sys.exit(main())
