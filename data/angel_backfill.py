"""One-time Angel One historical backfill driver.

Reads ``config.angel_tokens.ANGEL_TOKENS`` to know which Angel
``token`` corresponds to each of our 500 NSE symbols, then for each
``(symbol, timeframe)`` combination:

1. Looks up the latest candle already stored for that pair.
2. Decides the fetch window:

   * resume from ``MAX(time) + 1 day`` if recent enough,
   * otherwise fetch the full target window
     (5y daily / 2y 15min / 6mo 5min).

3. Splits the window into Angel-compatible chunks (max 60 days for
   intraday) and pulls them with a 0.5s polite delay.
4. Bulk-upserts the rows into ``candles_daily`` / ``candles_15min`` /
   ``candles_5min`` (existing unique keys absorb duplicates from the
   partial Yahoo data).
5. Writes a row to ``fetch_log`` summarising the run.

Failed stocks are recorded in ``logs/angel_failed_<timeframe>.txt`` so
the operator can re-run them later without retrying the universe.

Usage::

    python -m data.angel_backfill --timeframe daily
    python -m data.angel_backfill --timeframe 15min
    python -m data.angel_backfill --timeframe 5min
    python -m data.angel_backfill --all
"""

from __future__ import annotations

import argparse
import datetime as _dt
import logging
import sys
import time
from pathlib import Path

from tqdm import tqdm

from config.settings import BACKFILL_DAYS, IST, LOGS_DIR
from data.angel_fetcher import (
    ANGEL_CHUNK_DAYS,
    ANGEL_INTERVAL,
    build_date_chunks,
    connect_angel,
    fetch_chunk,
)
from data.updater import (
    TIMEFRAME_TABLE,
    TIMEFRAME_TIME_COLUMN,
    write_fetch_log,
)
from db.connection import bulk_upsert, fetch_one

logger = logging.getLogger(__name__)

VALID_TIMEFRAMES = ("daily", "15min", "5min")

# Politeness: proven stable in swingtrader.
API_DELAY = 0.5

# Retry knobs for transient API failures.
MAX_RETRIES = 3
RATE_LIMIT_BACKOFF = 5.0


def _load_token_map() -> dict[str, dict[str, str]]:
    """Imports the auto-generated ``config.angel_tokens.ANGEL_TOKENS``."""
    try:
        from config.angel_tokens import ANGEL_TOKENS  # type: ignore
    except ImportError as e:  # noqa: BLE001
        raise SystemExit(
            "config/angel_tokens.py not found.  Run `python -m "
            "scripts.fetch_angel_tokens` first."
        ) from e
    return ANGEL_TOKENS


def _active_universe() -> list[str]:
    from db.connection import fetch_all
    rows = fetch_all(
        "SELECT symbol FROM stock_universe WHERE is_active = TRUE ORDER BY symbol",
        dictionary=False,
    )
    return [r[0] for r in rows]


def _latest_stored(symbol: str, timeframe: str) -> _dt.datetime | None:
    """Returns the latest stored candle time for (symbol, timeframe), or None."""
    table = TIMEFRAME_TABLE[timeframe]
    time_col = TIMEFRAME_TIME_COLUMN[timeframe]
    row = fetch_one(
        f"SELECT MAX(`{time_col}`) AS latest FROM `{table}` WHERE symbol = %s",
        (symbol,),
    )
    if not row or not row.get("latest"):
        return None
    val = row["latest"]
    if isinstance(val, _dt.datetime):
        return val
    if isinstance(val, _dt.date):
        return _dt.datetime.combine(val, _dt.time(0, 0))
    return None


def _now_ist_naive() -> _dt.datetime:
    """Current IST time, naive (matches what we store in MySQL)."""
    return _dt.datetime.now(IST).replace(tzinfo=None)


def _resolve_window(symbol: str, timeframe: str
                    ) -> tuple[_dt.datetime, _dt.datetime]:
    """Pick ``[from_dt, to_dt]`` for one (symbol, timeframe).

    If ``MAX(stored)`` is within the target retention window we resume
    from the day after; otherwise we re-fetch the entire target window
    (the upsert will not double-store anything we already have).
    """
    now = _now_ist_naive()
    target_days = BACKFILL_DAYS[timeframe]
    target_start = now - _dt.timedelta(days=target_days)
    if timeframe == "daily":
        target_start = target_start.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        target_start = target_start.replace(hour=9, minute=15, second=0, microsecond=0)

    latest = _latest_stored(symbol, timeframe)
    if latest is None or latest < target_start:
        return target_start, now

    if timeframe == "daily":
        from_dt = (latest + _dt.timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0)
    else:
        from_dt = latest + _dt.timedelta(minutes=1)
    return from_dt, now


def _fetch_with_retry(smart_holder: list, token: str, angel_interval: str,
                      from_dt: _dt.datetime, to_dt: _dt.datetime) -> list[tuple]:
    """Wraps ``fetch_chunk`` with rate-limit back-off and one re-auth retry.

    ``smart_holder`` is a single-element list so we can swap in a fresh
    session without losing the reference inside the caller.
    """
    last_err: Exception | None = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            return fetch_chunk(smart_holder[0], token, angel_interval, from_dt, to_dt)
        except Exception as e:  # noqa: BLE001
            last_err = e
            msg = str(e).lower()
            if "exceeding access rate" in msg or "rate" in msg:
                logger.warning("rate-limited, sleeping %.1fs", RATE_LIMIT_BACKOFF)
                time.sleep(RATE_LIMIT_BACKOFF)
                continue
            if "token" in msg or "session" in msg or "unauth" in msg:
                logger.warning("auth issue (%s) — re-authenticating once", e)
                smart_holder[0] = connect_angel()
                continue
            logger.warning("chunk failed on attempt %d: %s", attempt, e)
            time.sleep(1.0)
    raise RuntimeError(f"fetch_chunk failed after {MAX_RETRIES} attempts: {last_err}")


def _upsert_rows(symbol: str, timeframe: str, rows: list[tuple]) -> int:
    """Insert candles for one symbol×timeframe.  Returns rows-affected
    count from MySQL (which double-counts updates, but that's fine for
    our run summary).  ``rows`` is the ``(ts_str, o, h, l, c, v)``
    tuples coming back from Angel.
    """
    if not rows:
        return 0
    table = TIMEFRAME_TABLE[timeframe]
    time_col = TIMEFRAME_TIME_COLUMN[timeframe]

    db_rows: list[tuple] = []
    for ts_str, o, h, l, c, v in rows:
        if timeframe == "daily":
            ts_value: _dt.date | _dt.datetime = _dt.datetime.strptime(
                ts_str, "%Y-%m-%d %H:%M:%S").date()
        else:
            ts_value = _dt.datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
        db_rows.append((symbol, ts_value, o, h, l, c, v))

    return bulk_upsert(
        table=table,
        columns=("symbol", time_col, "open", "high", "low", "close", "volume"),
        rows=db_rows,
        update_columns=("open", "high", "low", "close", "volume"),
        batch_size=1000,
    )


def _failed_log_path(timeframe: str) -> Path:
    return LOGS_DIR / f"angel_failed_{timeframe}.txt"


def _write_failed(timeframe: str, failures: list[tuple[str, str]]) -> None:
    if not failures:
        return
    p = _failed_log_path(timeframe)
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{sym}\t{err}" for sym, err in failures]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info("Wrote %d failed symbols to %s", len(failures), p)


# ---------------------------------------------------------------------------
# per-stock × timeframe runner
# ---------------------------------------------------------------------------

def _backfill_symbol(smart_holder: list, symbol: str, token: str,
                     timeframe: str) -> tuple[int, int]:
    """Returns ``(chunks_fetched, rows_upserted)``."""
    angel_interval = ANGEL_INTERVAL[timeframe]
    chunk_days = ANGEL_CHUNK_DAYS[timeframe]

    from_dt, to_dt = _resolve_window(symbol, timeframe)
    chunks = build_date_chunks(from_dt, to_dt, chunk_days)
    if not chunks:
        return 0, 0

    all_rows: list[tuple] = []
    for chunk_start, chunk_end in chunks:
        time.sleep(API_DELAY)
        chunk_rows = _fetch_with_retry(smart_holder, token, angel_interval,
                                       chunk_start, chunk_end)
        all_rows.extend(chunk_rows)

    n = _upsert_rows(symbol, timeframe, all_rows)
    return len(chunks), n


# ---------------------------------------------------------------------------
# whole-universe runner
# ---------------------------------------------------------------------------

def backfill_timeframe(smart_holder: list, timeframe: str) -> tuple[int, int, int]:
    """Run one timeframe across the full universe.  Returns
    ``(attempted, succeeded, failed)``.
    """
    if timeframe not in VALID_TIMEFRAMES:
        raise ValueError(f"timeframe must be one of {VALID_TIMEFRAMES}")

    token_map = _load_token_map()
    universe = _active_universe()
    started = _dt.datetime.now()

    attempted = 0
    succeeded = 0
    failures: list[tuple[str, str]] = []

    bar = tqdm(universe, desc=f"angel {timeframe}", unit="stock", file=sys.stderr)
    for symbol in bar:
        if symbol not in token_map:
            # Not a hard failure — symbol just isn't on Angel; skip cleanly.
            bar.set_postfix({"ok": succeeded, "fail": len(failures), "skip-token": True})
            continue
        attempted += 1
        token = token_map[symbol]["token"]
        try:
            chunks, rows = _backfill_symbol(smart_holder, symbol, token, timeframe)
            logger.info("%s %-5s: chunks=%d rows=%d", symbol, timeframe, chunks, rows)
            succeeded += 1
        except Exception as e:  # noqa: BLE001
            logger.exception("%s %s failed", symbol, timeframe)
            failures.append((symbol, str(e)[:200]))
        bar.set_postfix({"ok": succeeded, "fail": len(failures)})

    _write_failed(timeframe, failures)

    error_summary = ""
    if failures:
        error_summary = "; ".join(f"{s}:{e}" for s, e in failures[:10])
        if len(failures) > 10:
            error_summary += f" ... +{len(failures) - 10} more"

    write_fetch_log(
        job_type="angel_backfill",
        timeframe=timeframe,
        attempted=attempted,
        succeeded=succeeded,
        failed=len(failures),
        started_at=started,
        error_summary=error_summary,
    )
    logger.info("Angel backfill %s done: attempted=%d ok=%d fail=%d",
                timeframe, attempted, succeeded, len(failures))
    return attempted, succeeded, len(failures)


def _main() -> int:
    p = argparse.ArgumentParser(description="One-time Angel One historical backfill")
    p.add_argument("--timeframe", choices=VALID_TIMEFRAMES,
                   help="Single timeframe to backfill")
    p.add_argument("--all", action="store_true",
                   help="Run all three timeframes sequentially")
    args = p.parse_args()

    if not (args.timeframe or args.all):
        p.print_help()
        return 1

    timeframes = VALID_TIMEFRAMES if args.all else (args.timeframe,)

    smart = connect_angel()
    smart_holder = [smart]    # mutable so we can re-auth in place

    grand_attempted = 0
    grand_ok = 0
    grand_fail = 0
    for tf in timeframes:
        a, ok, fail = backfill_timeframe(smart_holder, tf)
        grand_attempted += a
        grand_ok += ok
        grand_fail += fail

    print(f"\nAngel backfill summary: attempted={grand_attempted} "
          f"ok={grand_ok} fail={grand_fail} across {len(timeframes)} timeframe(s)")
    return 0 if grand_fail == 0 else 2


if __name__ == "__main__":
    sys.exit(_main())
