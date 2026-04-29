"""Indicator computation runner.

CLI::

    python -m indicators.runner --timeframe daily --symbol RELIANCE
    python -m indicators.runner --timeframe daily            # every active stock
    python -m indicators.runner --all                        # every tf, every stock
    python -m indicators.runner --timeframe 15min --recent   # only stocks with new candles

For each (symbol, timeframe) the pipeline is:
    fetch last 400 candles → compute → keep last 200 → upsert → prune to newest 200.

A single ``fetch_log`` row is written per CLI invocation
(``job_type='indicators'``, ``timeframe=<the run's timeframe>`` or
``'all'``).
"""

from __future__ import annotations

import argparse
import datetime as _dt
import logging
import sys
import time
from typing import Iterable

from tqdm import tqdm

from config.settings import STOCK_LIMIT
from data.updater import active_symbols, write_fetch_log
from indicators.compute import compute_all_indicators
from indicators.persist import (
    fetch_candles,
    prune_old_indicators,
    recent_symbols,
    upsert_indicators,
)

logger = logging.getLogger(__name__)


_TIMEFRAMES = ("daily", "15min", "5min")
FETCH_WINDOW = 400
KEEP_WINDOW = 200


def _process_symbol(symbol: str, timeframe: str) -> int:
    """Run the pipeline for one (symbol, timeframe). Returns rows upserted.

    Raises any compute/DB exception to the caller for per-symbol failure
    accounting.
    """
    df = fetch_candles(symbol, timeframe, limit=FETCH_WINDOW)
    if df.empty:
        logger.debug("No candles for %s %s — skipping", symbol, timeframe)
        return 0

    enriched = compute_all_indicators(df, timeframe)
    keep = enriched.tail(KEEP_WINDOW)
    n = upsert_indicators(symbol, timeframe, keep)
    prune_old_indicators(symbol, timeframe, keep=KEEP_WINDOW)
    return n


def _run_one_timeframe(timeframe: str, symbols: list[str]) -> tuple[int, list[str]]:
    """Process every symbol for one timeframe. Returns (succeeded, failed_summaries)."""
    succeeded = 0
    failed: list[str] = []

    bar = tqdm(symbols, desc=f"indicators {timeframe}", unit="stock", file=sys.stderr)
    for symbol in bar:
        try:
            _process_symbol(symbol, timeframe)
            succeeded += 1
        except Exception as e:  # noqa: BLE001
            logger.exception("Indicator compute failed for %s %s", symbol, timeframe)
            failed.append(f"{symbol}: {e}")
        bar.set_postfix({"ok": succeeded, "fail": len(failed)})
    return succeeded, failed


def _resolve_symbols(timeframe: str, *, only_symbol: str | None,
                     recent: bool) -> list[str]:
    if only_symbol:
        return [only_symbol]
    if recent:
        return recent_symbols(timeframe)
    universe = [sym for sym, _yf in active_symbols()]
    if STOCK_LIMIT:
        universe = universe[:STOCK_LIMIT]
    return universe


def run(*, timeframe: str | None = None, symbol: str | None = None,
        all_tf: bool = False, recent: bool = False) -> int:
    """Programmatic entrypoint. Returns 0 on full success, 2 on any failure.

    Exactly one of ``timeframe`` (single tf) or ``all_tf`` (every tf) must be set.
    """
    if all_tf:
        timeframes: Iterable[str] = _TIMEFRAMES
        log_timeframe = "all"
    elif timeframe:
        if timeframe not in _TIMEFRAMES:
            raise ValueError(f"unknown timeframe: {timeframe!r}")
        timeframes = (timeframe,)
        log_timeframe = timeframe
    else:
        raise ValueError("must specify either timeframe or all_tf=True")

    started = _dt.datetime.now()
    t0 = time.time()
    total_attempted = 0
    total_succeeded = 0
    total_failed: list[str] = []

    for tf in timeframes:
        symbols = _resolve_symbols(tf, only_symbol=symbol, recent=recent)
        if not symbols:
            logger.info("Indicators %s: no symbols to process", tf)
            continue
        total_attempted += len(symbols)
        succeeded, failed = _run_one_timeframe(tf, symbols)
        total_succeeded += succeeded
        total_failed.extend(f"[{tf}] {f}" for f in failed)

    write_fetch_log(
        job_type="indicators",
        timeframe=log_timeframe,
        attempted=total_attempted,
        succeeded=total_succeeded,
        failed=len(total_failed),
        started_at=started,
        error_summary="; ".join(total_failed[:50]),
    )

    logger.info(
        "indicators %s done: %d ok, %d failed, %ds",
        log_timeframe, total_succeeded, len(total_failed), int(time.time() - t0),
    )
    return 0 if not total_failed else 2


def _build_argparser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="indicators.runner",
        description="Compute and persist technical indicators for NSE candles.",
    )
    p.add_argument("--timeframe", choices=_TIMEFRAMES,
                   help="Single timeframe to process.")
    p.add_argument("--symbol",
                   help="Process only this NSE symbol (e.g. RELIANCE). Implies a single timeframe.")
    p.add_argument("--all", dest="all_tf", action="store_true",
                   help="Process every timeframe and every active stock (~30–45 min on 500 stocks).")
    p.add_argument("--recent", action="store_true",
                   help="Only process stocks whose candles are newer than their indicators.")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_argparser().parse_args(argv)

    if not args.all_tf and not args.timeframe:
        print("error: specify --timeframe or --all", file=sys.stderr)
        return 64

    if args.symbol and args.all_tf:
        print("error: --symbol cannot be combined with --all", file=sys.stderr)
        return 64

    return run(
        timeframe=args.timeframe,
        symbol=args.symbol,
        all_tf=args.all_tf,
        recent=args.recent,
    )


if __name__ == "__main__":
    sys.exit(main())
