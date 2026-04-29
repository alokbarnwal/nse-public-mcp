"""Pre-flight progress check for the partial Yahoo Finance backfill.

Reports, per timeframe (daily / 15min / 5min):

* how many stocks already have a "complete enough" history,
* how many have partial data (something, but below the completeness
  threshold), and
* how many have nothing at all.

For partial stocks, the latest stored candle date / time is shown so the
operator can see how recent the data is.

Usage::

    python -m scripts.check_yahoo_progress

This script is purely diagnostic — it never writes to the database.
"""

from __future__ import annotations

import datetime as _dt
import sys
from typing import Iterable

from db.connection import fetch_all, fetch_one


# Per-timeframe completeness thresholds (matches the task spec).
# A stock at >= threshold rows is considered "complete enough" so we can
# leave it untouched during the Angel backfill.  Lower row counts get
# topped up.  These numbers are conservative — they purposely under-count
# the theoretical max so legitimate data with a few gaps still qualifies.
THRESHOLDS = {
    "daily": 1100,   # ~5y trading days
    "15min": 4500,   # ~180+ trading days × 25 candles
    "5min":  7000,   # ~95+ trading days × 75 candles
}

TIMEFRAME_TABLE = {
    "daily": "candles_daily",
    "15min": "candles_15min",
    "5min":  "candles_5min",
}

TIMEFRAME_TIME_COLUMN = {
    "daily": "candle_date",
    "15min": "candle_time",
    "5min":  "candle_time",
}


def _all_active_symbols() -> list[str]:
    rows = fetch_all(
        "SELECT symbol FROM stock_universe WHERE is_active = TRUE ORDER BY symbol",
        dictionary=False,
    )
    return [r[0] for r in rows]


def _per_symbol_counts(timeframe: str) -> dict[str, tuple[int, str | None]]:
    """Returns ``{symbol: (row_count, latest_time_or_none)}`` for every
    symbol that has at least one row in the candle table for this
    timeframe.  Symbols with zero rows are absent from the dict."""
    table = TIMEFRAME_TABLE[timeframe]
    time_col = TIMEFRAME_TIME_COLUMN[timeframe]
    rows = fetch_all(
        f"""SELECT symbol, COUNT(*) AS n, MAX(`{time_col}`) AS latest
            FROM `{table}`
            GROUP BY symbol""",
        dictionary=True,
    )
    out: dict[str, tuple[int, str | None]] = {}
    for r in rows:
        latest = r["latest"]
        if isinstance(latest, _dt.datetime):
            latest_str: str | None = latest.isoformat(sep=" ")
        elif isinstance(latest, _dt.date):
            latest_str = latest.isoformat()
        else:
            latest_str = None
        out[r["symbol"]] = (int(r["n"]), latest_str)
    return out


def _categorise(timeframe: str, universe: Iterable[str]) -> dict:
    threshold = THRESHOLDS[timeframe]
    counts = _per_symbol_counts(timeframe)

    complete: list[str] = []
    partial: list[tuple[str, int, str | None]] = []
    empty: list[str] = []

    for sym in universe:
        if sym not in counts:
            empty.append(sym)
            continue
        n, latest = counts[sym]
        if n >= threshold:
            complete.append(sym)
        else:
            partial.append((sym, n, latest))

    return {
        "complete": complete,
        "partial": partial,
        "empty": empty,
    }


def _action_for(timeframe: str, summary: dict) -> str:
    parts = []
    if summary["empty"]:
        parts.append(f"backfill from scratch ({len(summary['empty'])})")
    if summary["partial"]:
        parts.append(f"top-up partials ({len(summary['partial'])})")
    if summary["complete"] and not parts:
        parts.append("nothing to do — all stocks complete")
    elif summary["complete"]:
        parts.append(f"skip {len(summary['complete'])} complete")
    return ", ".join(parts) or "no stocks in universe"


def _print_partial_samples(timeframe: str, partials: list[tuple[str, int, str | None]],
                           limit: int = 5) -> None:
    if not partials:
        return
    print(f"  {timeframe} sample partials (showing {min(limit, len(partials))} of "
          f"{len(partials)}):")
    for sym, n, latest in partials[:limit]:
        print(f"    {sym:<14}  rows={n:>5}  latest={latest}")


def main() -> int:
    universe = _all_active_symbols()
    if not universe:
        print("ERROR: stock_universe is empty — load it first with "
              "`python -m config.stocks --load-to-db`")
        return 1

    summaries = {tf: _categorise(tf, universe) for tf in THRESHOLDS}

    line = "=" * 60
    print(line)
    print("  Yahoo Backfill Progress Check")
    print(line)
    print(f"  Universe size: {len(universe)}")
    print()
    for tf in ("daily", "15min", "5min"):
        s = summaries[tf]
        print(f"  {tf:<6}  Complete: {len(s['complete']):>3}  |  "
              f"Partial: {len(s['partial']):>3}  |  Empty: {len(s['empty']):>3}  "
              f"(threshold={THRESHOLDS[tf]})")
    print(line)
    print("  Backfill plan (Angel will fill gaps):")
    for tf in ("daily", "15min", "5min"):
        print(f"    {tf:<6}: {_action_for(tf, summaries[tf])}")
    print(line)

    print()
    for tf in ("daily", "15min", "5min"):
        _print_partial_samples(tf, summaries[tf]["partial"])

    # Also print total candle counts as a sanity check.
    print()
    print("  Total rows in each candle table:")
    for tf in ("daily", "15min", "5min"):
        table = TIMEFRAME_TABLE[tf]
        row = fetch_one(f"SELECT COUNT(*) AS n FROM `{table}`")
        print(f"    {table:<16}  {int(row['n']):>10}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
