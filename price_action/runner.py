"""Price-action computation runner.

CLI::

    python -m price_action.runner --timeframe daily --all-features
    python -m price_action.runner --timeframe daily --feature support_resistance --symbol RELIANCE
    python -m price_action.runner --timeframe 15min --features candle_patterns,breakouts,volume_profile --recent

For each (symbol, timeframe) the pipeline is:
    fetch candles → (optional prior daily) → compute features in compute_order
    → upsert → prune. Inflight results from order=1 features (zones, levels)
    are passed through to order=2 features.

A single ``fetch_log`` row is written per CLI invocation with
``job_type='price_action'`` and ``timeframe=<tf>``. A feature failure for
one symbol does NOT abort other features for that symbol or other symbols.
"""

from __future__ import annotations

import argparse
import dataclasses as _dc
import datetime as _dt
import logging
import sys
import time
from typing import Callable, Iterable

from tqdm import tqdm

from config.settings import STOCK_LIMIT
from data.updater import active_symbols, write_fetch_log
from indicators.persist import fetch_candles
from price_action import compute as _compute
from price_action import persist as _persist

logger = logging.getLogger(__name__)


_TIMEFRAMES = ("daily", "15min", "5min")


@_dc.dataclass(frozen=True)
class FeatureSpec:
    name: str
    valid_timeframes: tuple[str, ...]
    compute_order: int          # order=1 features run before order=2 (which may consume them)
    requires_prior_daily: bool
    window: int                 # how many candles the compute_fn needs
    compute_fn: Callable        # accepts (**kwargs); kwargs include df, tf, prior_daily, zones, levels
    upsert_fn: Callable         # signature: (symbol, tf, rows) → int
    prune_fn: Callable | None   # signature: (symbol, tf) → int, or None for latest-only tables


# Lambdas wrap compute / upsert so that test patches on _compute.* / _persist.*
# resolve at call time rather than registry-build time.
_FEATURE_REGISTRY: tuple[FeatureSpec, ...] = (
    FeatureSpec(
        name="support_resistance",
        valid_timeframes=_TIMEFRAMES,
        compute_order=1,
        requires_prior_daily=True,
        window=400,
        compute_fn=lambda df, prior_daily, **_:
            _compute.compute_support_resistance(df, prior_daily),
        upsert_fn=lambda symbol, tf, rows:
            _persist.upsert_support_resistance(symbol, tf, rows),
        prune_fn=None,
    ),
    FeatureSpec(
        name="demand_supply_zones",
        valid_timeframes=_TIMEFRAMES,
        compute_order=1,
        requires_prior_daily=False,
        window=400,
        compute_fn=lambda df, **_:
            _compute.compute_demand_supply_zones(df),
        upsert_fn=lambda symbol, tf, rows:
            _persist.upsert_demand_supply_zones(symbol, tf, rows),
        prune_fn=lambda symbol, tf:
            _persist.prune_demand_supply_zones(symbol, tf),
    ),
    FeatureSpec(
        name="fibonacci_levels",
        valid_timeframes=_TIMEFRAMES,
        compute_order=1,
        requires_prior_daily=False,
        window=200,
        compute_fn=lambda df, **_:
            _compute.compute_fibonacci_levels(df),
        upsert_fn=lambda symbol, tf, rows:
            _persist.upsert_fibonacci_levels(symbol, tf, rows),
        prune_fn=None,
    ),
    FeatureSpec(
        name="trend_structure",
        valid_timeframes=_TIMEFRAMES,
        compute_order=1,
        requires_prior_daily=False,
        window=200,
        compute_fn=lambda df, **_:
            _compute.compute_trend_structure(df),
        upsert_fn=lambda symbol, tf, rows:
            _persist.upsert_trend_structure(symbol, tf, rows),
        prune_fn=None,
    ),
    FeatureSpec(
        name="gaps",
        valid_timeframes=("daily",),
        compute_order=1,
        requires_prior_daily=False,
        window=100,
        compute_fn=lambda df, **_:
            _compute.compute_gaps(df),
        # gaps is tf-agnostic in the DB schema — drop the tf arg here.
        upsert_fn=lambda symbol, tf, rows:
            _persist.upsert_gaps(symbol, rows),
        prune_fn=lambda symbol, tf:
            _persist.prune_gaps(symbol),
    ),
    FeatureSpec(
        name="volume_profile",
        valid_timeframes=("15min", "5min"),
        compute_order=1,
        requires_prior_daily=False,
        window=4500,
        compute_fn=lambda df, tf, **_:
            _compute.compute_volume_profile(df, timeframe=tf),
        upsert_fn=lambda symbol, tf, rows:
            _persist.upsert_volume_profile(symbol, tf, rows),
        prune_fn=None,
    ),
    FeatureSpec(
        name="candle_patterns",
        valid_timeframes=_TIMEFRAMES,
        compute_order=2,
        requires_prior_daily=False,
        window=400,
        compute_fn=lambda df, zones, **_:
            _compute.compute_candle_patterns(df, zones=zones),
        upsert_fn=lambda symbol, tf, rows:
            _persist.upsert_candle_patterns(symbol, tf, rows),
        prune_fn=lambda symbol, tf:
            _persist.prune_candle_patterns(symbol, tf),
    ),
    FeatureSpec(
        name="breakouts",
        valid_timeframes=_TIMEFRAMES,
        compute_order=2,
        requires_prior_daily=False,
        window=100,
        compute_fn=lambda df, levels, **_:
            _compute.compute_breakouts(df, levels),
        upsert_fn=lambda symbol, tf, rows:
            _persist.upsert_breakouts(symbol, tf, rows),
        prune_fn=lambda symbol, tf:
            _persist.prune_breakouts(symbol, tf),
    ),
    FeatureSpec(
        name="chart_patterns",
        valid_timeframes=("daily", "15min"),
        compute_order=2,
        requires_prior_daily=False,
        window=200,
        compute_fn=lambda df, **_:
            _compute.compute_chart_patterns(df),
        upsert_fn=lambda symbol, tf, rows:
            _persist.upsert_chart_patterns(symbol, tf, rows),
        prune_fn=lambda symbol, tf:
            _persist.prune_chart_patterns(symbol, tf),
    ),
)

_FEATURE_BY_NAME = {f.name: f for f in _FEATURE_REGISTRY}


def _resolve_features(timeframe: str, *, features: list[str] | None,
                      all_features: bool) -> list[FeatureSpec]:
    if all_features:
        candidates: Iterable[FeatureSpec] = _FEATURE_REGISTRY
    else:
        if not features:
            raise ValueError("must specify either features or all_features=True")
        unknown = [f for f in features if f not in _FEATURE_BY_NAME]
        if unknown:
            raise ValueError(f"unknown features: {unknown}")
        candidates = [_FEATURE_BY_NAME[name] for name in features]
    selected = [f for f in candidates if timeframe in f.valid_timeframes]
    selected.sort(key=lambda f: f.compute_order)
    return selected


def _resolve_symbols(timeframe: str, *, only_symbol: str | None,
                     recent: bool) -> list[str]:
    if only_symbol:
        return [only_symbol]
    if recent:
        # Watermark is the last price-action run, not the indicator rows.
        # See price_action.persist.due_symbols for why.
        return _persist.due_symbols(timeframe)
    universe = [sym for sym, _yf in active_symbols()]
    if STOCK_LIMIT:
        universe = universe[:STOCK_LIMIT]
    return universe


def _process_symbol(symbol: str, timeframe: str,
                    features: list[FeatureSpec]) -> list[tuple[str, str]]:
    """Run every selected feature for one (symbol, timeframe).

    Returns a list of ``(feature_name, error_message)`` for failures. Per-feature
    try/except so one bad feature doesn't block the others on the same symbol.
    """
    failures: list[tuple[str, str]] = []
    if not features:
        return failures

    max_window = max(f.window for f in features)
    needs_prior_daily = any(f.requires_prior_daily for f in features)

    try:
        df = fetch_candles(symbol, timeframe, limit=max_window)
    except Exception as e:  # noqa: BLE001
        return [(f.name, f"fetch_candles: {e}") for f in features]

    if df.empty:
        logger.debug("No %s candles for %s — skipping", timeframe, symbol)
        return failures

    prior_daily_row = None
    if needs_prior_daily:
        try:
            pd_df = fetch_candles(symbol, "daily", limit=3)
            if not pd_df.empty:
                prior_daily_row = pd_df.iloc[-1]
        except Exception as e:  # noqa: BLE001
            logger.warning("prior daily fetch failed for %s: %s", symbol, e)

    cache: dict[str, list] = {"zones": [], "levels": []}

    for feat in features:
        try:
            kwargs = {
                "df": df,
                "tf": timeframe,
                "prior_daily": prior_daily_row,
                "zones": cache["zones"],
                "levels": cache["levels"],
            }
            rows = feat.compute_fn(**kwargs)
            feat.upsert_fn(symbol, timeframe, rows)
            if feat.prune_fn is not None:
                feat.prune_fn(symbol, timeframe)
            if feat.name == "demand_supply_zones":
                cache["zones"] = rows or []
            elif feat.name == "support_resistance":
                cache["levels"] = rows or []
        except Exception as e:  # noqa: BLE001
            logger.exception("Feature %s failed for %s %s",
                             feat.name, symbol, timeframe)
            failures.append((feat.name, str(e)))

    return failures


def run(*, timeframe: str, features: list[str] | None = None,
        all_features: bool = False, symbol: str | None = None,
        recent: bool = False) -> int:
    """Programmatic entrypoint.

    Returns 0 on full success (every (symbol, feature) succeeded), 2 if
    any failed.
    """
    if timeframe not in _TIMEFRAMES:
        raise ValueError(f"unknown timeframe: {timeframe!r}")

    selected = _resolve_features(timeframe,
                                 features=features, all_features=all_features)
    started = _dt.datetime.now()

    if not selected:
        logger.info("price_action %s: no features valid for this timeframe",
                    timeframe)
        write_fetch_log(
            job_type="price_action", timeframe=timeframe,
            attempted=0, succeeded=0, failed=0,
            started_at=started,
            error_summary="",
        )
        return 0

    symbols = _resolve_symbols(timeframe, only_symbol=symbol, recent=recent)
    if not symbols:
        logger.info("price_action %s: no symbols to process", timeframe)
        write_fetch_log(
            job_type="price_action", timeframe=timeframe,
            attempted=0, succeeded=0, failed=0,
            started_at=started,
            error_summary="",
        )
        return 0

    t0 = time.time()
    succeeded = 0
    all_failures: list[str] = []

    bar = tqdm(symbols, desc=f"price_action {timeframe}",
               unit="stock", file=sys.stderr)
    for sym in bar:
        try:
            failures = _process_symbol(sym, timeframe, selected)
        except Exception as e:  # noqa: BLE001
            logger.exception("Top-level error processing %s %s", sym, timeframe)
            all_failures.append(f"{sym}:_top:{e}")
            bar.set_postfix({"ok": succeeded, "fail": len(all_failures)})
            continue
        if not failures:
            succeeded += 1
        for feat_name, err in failures:
            all_failures.append(f"{sym}:{feat_name}:{err}")
        bar.set_postfix({"ok": succeeded, "fail": len(all_failures)})

    write_fetch_log(
        job_type="price_action",
        timeframe=timeframe,
        attempted=len(symbols),
        succeeded=succeeded,
        failed=len(all_failures),
        started_at=started,
        error_summary="; ".join(all_failures[:50]),
    )
    logger.info(
        "price_action %s done: %d ok, %d failures, %ds",
        timeframe, succeeded, len(all_failures), int(time.time() - t0),
    )
    return 0 if not all_failures else 2


def _build_argparser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="price_action.runner",
        description="Compute and persist price-action features for NSE candles.",
    )
    p.add_argument("--timeframe", required=True, choices=_TIMEFRAMES,
                   help="Timeframe to process.")
    p.add_argument("--symbol",
                   help="Process only this NSE symbol (e.g. RELIANCE).")
    p.add_argument("--recent", action="store_true",
                   help="Only process stocks whose candles are newer than their last price-action run.")
    grp = p.add_mutually_exclusive_group(required=True)
    grp.add_argument("--all-features", dest="all_features", action="store_true",
                     help="Run every feature valid for this timeframe.")
    grp.add_argument("--features",
                     help="Comma-separated feature names.")
    grp.add_argument("--feature",
                     help="Single feature name.")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_argparser().parse_args(argv)

    features: list[str] | None = None
    if args.features:
        features = [f.strip() for f in args.features.split(",") if f.strip()]
    elif args.feature:
        features = [args.feature]

    return run(
        timeframe=args.timeframe,
        features=features,
        all_features=args.all_features,
        symbol=args.symbol,
        recent=args.recent,
    )


if __name__ == "__main__":
    sys.exit(main())
