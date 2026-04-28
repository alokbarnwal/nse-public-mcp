"""Backfill historical candles for all active stocks.

Examples::

    python -m data.backfill --timeframe daily
    python -m data.backfill --timeframe 15min
    python -m data.backfill --timeframe 5min
    python -m data.backfill --all
    python -m data.backfill --timeframe 15min --resume
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import logging
import sys
import time
from pathlib import Path

from tqdm import tqdm

from config.settings import (
    BACKFILL_DAYS,
    ROOT,
    STOCK_LIMIT,
    YF_INTRADAY_WINDOW_DAYS,
)
from data.fetcher import FetchError, fetch_daily, fetch_intraday
from data.updater import (
    TIMEFRAME_TABLE,
    TIMEFRAME_TIME_COLUMN,
    active_symbols,
    upsert_candles,
)
from db.connection import fetch_one

logger = logging.getLogger(__name__)

VALID_TIMEFRAMES = ("daily", "15min", "5min")
YF_INTERVAL = {"15min": "15m", "5min": "5m"}


def _failures_path(timeframe: str) -> Path:
    return ROOT / f"backfill_failures_{timeframe}.json"


def _save_failures(timeframe: str, failures: dict[str, str]) -> None:
    _failures_path(timeframe).write_text(
        json.dumps(failures, indent=2, sort_keys=True), encoding="utf-8"
    )


def _load_failures(timeframe: str) -> dict[str, str]:
    p = _failures_path(timeframe)
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def _already_has_data(symbol: str, timeframe: str, threshold: int = 100) -> bool:
    """True if the symbol already has at least ``threshold`` rows for this timeframe.
    Used by --resume to skip stocks that previously completed."""
    table = TIMEFRAME_TABLE[timeframe]
    row = fetch_one(
        f"SELECT COUNT(*) AS n FROM `{table}` WHERE symbol = %s",
        (symbol,),
    )
    return bool(row) and row["n"] >= threshold


# ---------------------------------------------------------------------------
# per-symbol backfill
# ---------------------------------------------------------------------------

def _backfill_daily(symbol: str, yf_symbol: str) -> int:
    df = fetch_daily(yf_symbol, period="5y")
    return upsert_candles(symbol, "daily", df)


def _backfill_intraday(symbol: str, yf_symbol: str, timeframe: str) -> int:
    """Tile 60-day windows backward from today until BACKFILL_DAYS[tf] covered."""
    interval = YF_INTERVAL[timeframe]
    total_days = BACKFILL_DAYS[timeframe]
    today = _dt.date.today()
    end = today
    earliest = today - _dt.timedelta(days=total_days)

    inserted = 0
    while end > earliest:
        start = max(earliest, end - _dt.timedelta(days=YF_INTRADAY_WINDOW_DAYS))
        try:
            df = fetch_intraday(yf_symbol, interval=interval, start=start, end=end)
            inserted += upsert_candles(symbol, timeframe, df)
        except FetchError as e:
            # Continue to older windows even if one chunk fails — yfinance
            # sometimes drops the earliest tail of intraday data.
            logger.warning("%s %s window %s..%s failed: %s",
                           symbol, timeframe, start, end, e)
        end = start
    return inserted


# ---------------------------------------------------------------------------
# whole-universe driver
# ---------------------------------------------------------------------------

def backfill_timeframe(timeframe: str, resume: bool = False) -> tuple[int, int]:
    """Run a backfill for the given timeframe across the active universe.

    Returns ``(succeeded, failed)``.
    """
    if timeframe not in VALID_TIMEFRAMES:
        raise ValueError(f"timeframe must be one of {VALID_TIMEFRAMES}")

    universe = active_symbols()
    if STOCK_LIMIT:
        universe = universe[:STOCK_LIMIT]
    logger.info("Starting backfill: %s, %d stocks (resume=%s)",
                timeframe, len(universe), resume)

    failures: dict[str, str] = {}
    succeeded = 0
    skipped = 0

    bar = tqdm(universe, desc=f"backfill {timeframe}", unit="stock", file=sys.stderr)
    started = time.time()

    for symbol, yf_symbol in bar:
        if resume and _already_has_data(symbol, timeframe):
            skipped += 1
            bar.set_postfix({"ok": succeeded, "skip": skipped, "fail": len(failures)})
            continue
        try:
            if timeframe == "daily":
                _backfill_daily(symbol, yf_symbol)
            else:
                _backfill_intraday(symbol, yf_symbol, timeframe)
            succeeded += 1
        except Exception as e:  # noqa: BLE001
            failures[symbol] = str(e)
            logger.exception("Backfill failed for %s", symbol)
        bar.set_postfix({"ok": succeeded, "skip": skipped, "fail": len(failures)})

    duration = int(time.time() - started)
    if failures:
        _save_failures(timeframe, failures)

    logger.info("Backfill %s done: %d ok, %d skipped, %d failed, %ds",
                timeframe, succeeded, skipped, len(failures), duration)
    return succeeded, len(failures)


def _main() -> int:
    p = argparse.ArgumentParser(description="Backfill historical candles")
    p.add_argument("--timeframe", choices=VALID_TIMEFRAMES,
                   help="Single timeframe to backfill")
    p.add_argument("--all", action="store_true",
                   help="Run all three timeframes sequentially")
    p.add_argument("--resume", action="store_true",
                   help="Skip stocks that already have data for this timeframe")
    args = p.parse_args()

    if not (args.timeframe or args.all):
        p.print_help()
        return 1

    timeframes = VALID_TIMEFRAMES if args.all else (args.timeframe,)
    grand_ok = 0
    grand_fail = 0
    for tf in timeframes:
        ok, fail = backfill_timeframe(tf, resume=args.resume)
        grand_ok += ok
        grand_fail += fail

    print(f"\nBackfill summary: {grand_ok} ok, {grand_fail} failed across "
          f"{len(timeframes)} timeframe(s)")
    return 0 if grand_fail == 0 else 2


if __name__ == "__main__":
    sys.exit(_main())
