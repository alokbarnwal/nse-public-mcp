"""Pure-pandas price-action compute.

Each ``compute_<feature>`` function returns ``list[dict]`` whose keys map
1:1 onto the matching DB columns (excluding ``symbol`` / ``timeframe`` /
``created_at`` / ``calculated_at`` — those are added at persist time).

No DB, no IO. Same conventions as ``indicators.compute``: lowercase OHLCV
columns, naive DATETIME index, ascending order.
"""

from __future__ import annotations

import datetime as _dt
import logging
from typing import Iterable

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Shared primitives
# --------------------------------------------------------------------------- #

def _swing_points(df: pd.DataFrame, *, left: int = 3,
                  right: int = 3) -> tuple[list, list]:
    """Strict-extremum swing detector.

    Returns ``(highs_idx, lows_idx)`` — two lists of index values where
    ``high[i]`` (resp. ``low[i]``) is the unique maximum (resp. minimum) of
    ``[i - left .. i + right]``. Endpoints are skipped because their windows
    are clipped.

    Strict means ties disqualify the candidate — flat patches produce no
    swings, which avoids spurious resistance/support clusters.
    """
    n = len(df)
    if n < left + right + 1:
        return [], []
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    idx = df.index
    highs: list = []
    lows: list = []
    for i in range(left, n - right):
        h_window = high[i - left:i + right + 1]
        if high[i] == h_window.max() and np.sum(h_window == high[i]) == 1:
            highs.append(idx[i])
        l_window = low[i - left:i + right + 1]
        if low[i] == l_window.min() and np.sum(l_window == low[i]) == 1:
            lows.append(idx[i])
    return highs, lows


def _volume_avg(volume: pd.Series, length: int = 20) -> pd.Series:
    """Rolling mean of volume — used for volume-confirmation thresholds."""
    return volume.astype(float).rolling(length, min_periods=1).mean()


def _classify_zone_location(zone_center: float, df: pd.DataFrame,
                            lookback: int = 100) -> str:
    """Bucket a zone's center into WHOLESALE / FAIR / RETAIL by which third
    of the trailing-``lookback`` ``[low.min, high.max]`` range it sits in.

    For both demand and supply zones the labelling is identical — the
    interpretation differs by zone_type but the location math doesn't.
    """
    window = df.tail(lookback)
    if window.empty:
        return "FAIR"
    lo = float(window["low"].min())
    hi = float(window["high"].max())
    rng = hi - lo
    if rng <= 0:
        return "FAIR"
    third = rng / 3.0
    if zone_center < lo + third:
        return "WHOLESALE"
    if zone_center < lo + 2 * third:
        return "FAIR"
    return "RETAIL"


def _to_naive_dt(ts) -> _dt.datetime | None:
    """Coerce a pandas Timestamp / datetime / date to a naive datetime."""
    if ts is None:
        return None
    if isinstance(ts, pd.Timestamp):
        return ts.to_pydatetime()
    if isinstance(ts, _dt.datetime):
        return ts
    if isinstance(ts, _dt.date):
        return _dt.datetime(ts.year, ts.month, ts.day)
    return None


# --------------------------------------------------------------------------- #
# Pivot points (Classic)
# --------------------------------------------------------------------------- #

def compute_pivot_points(prior_daily_row: pd.Series) -> list[dict]:
    """Classic floor-trader pivots from one daily candle's H/L/C.

    Returns 7 rows: PP, R1-R3, S1-S3. Caller decides what label timeframe to
    persist them under (the pivot math is invariant — daily H/L/C drive the
    levels regardless of which intraday timeframe consumes them).
    """
    h = float(prior_daily_row["high"])
    l = float(prior_daily_row["low"])
    c = float(prior_daily_row["close"])
    pp = (h + l + c) / 3.0
    r1 = 2 * pp - l
    s1 = 2 * pp - h
    r2 = pp + (h - l)
    s2 = pp - (h - l)
    r3 = h + 2 * (pp - l)
    s3 = l - 2 * (h - pp)
    return [
        {"level_type": "PIVOT_PP", "price": pp, "strength": 0,
         "last_tested": None, "status": None},
        {"level_type": "PIVOT_R1", "price": r1, "strength": 0,
         "last_tested": None, "status": None},
        {"level_type": "PIVOT_R2", "price": r2, "strength": 0,
         "last_tested": None, "status": None},
        {"level_type": "PIVOT_R3", "price": r3, "strength": 0,
         "last_tested": None, "status": None},
        {"level_type": "PIVOT_S1", "price": s1, "strength": 0,
         "last_tested": None, "status": None},
        {"level_type": "PIVOT_S2", "price": s2, "strength": 0,
         "last_tested": None, "status": None},
        {"level_type": "PIVOT_S3", "price": s3, "strength": 0,
         "last_tested": None, "status": None},
    ]


# --------------------------------------------------------------------------- #
# Historical support / resistance
# --------------------------------------------------------------------------- #

def _cluster_swings(swings: list[tuple], level_type: str, *,
                    min_touches: int, tolerance_pct: float,
                    last_close: float, is_resistance: bool) -> list[dict]:
    """Greedy-cluster swing points by relative price proximity.

    Each cluster with ``len >= min_touches`` becomes a level row.
    ``status='BROKEN'`` if ``last_close`` has crossed the cluster average on
    the wrong side (close above resistance / below support).
    """
    if not swings:
        return []
    swings_sorted = sorted(swings, key=lambda x: x[1])
    clusters: list[list[tuple]] = []
    current = [swings_sorted[0]]
    for ts, price in swings_sorted[1:]:
        anchor = current[-1][1]
        if anchor > 0 and abs(price - anchor) / anchor <= tolerance_pct:
            current.append((ts, price))
        else:
            clusters.append(current)
            current = [(ts, price)]
    clusters.append(current)

    rows: list[dict] = []
    for cluster in clusters:
        if len(cluster) < min_touches:
            continue
        avg_price = sum(p for _, p in cluster) / len(cluster)
        last_tested = max(t for t, _ in cluster)
        if is_resistance:
            status = "BROKEN" if last_close > avg_price else "ACTIVE"
        else:
            status = "BROKEN" if last_close < avg_price else "ACTIVE"
        rows.append({
            "level_type": level_type,
            "price": float(avg_price),
            "strength": len(cluster),
            "last_tested": _to_naive_dt(last_tested),
            "status": status,
        })
    return rows


def compute_historical_sr(df: pd.DataFrame, *, left: int = 3, right: int = 3,
                          min_touches: int = 2, tolerance_pct: float = 0.01
                          ) -> list[dict]:
    """Cluster prior swing highs/lows into HISTORICAL_R / HISTORICAL_S levels.

    ``tolerance_pct=0.01`` means swings within 1% of each other merge.
    A level is emitted only if at least ``min_touches`` swings cluster.
    """
    if df.empty or len(df) < left + right + 1:
        return []
    highs_idx, lows_idx = _swing_points(df, left=left, right=right)
    last_close = float(df["close"].iloc[-1])
    rows: list[dict] = []

    high_swings = [(i, float(df.loc[i, "high"])) for i in highs_idx]
    rows.extend(_cluster_swings(
        high_swings, "HISTORICAL_R",
        min_touches=min_touches, tolerance_pct=tolerance_pct,
        last_close=last_close, is_resistance=True,
    ))

    low_swings = [(i, float(df.loc[i, "low"])) for i in lows_idx]
    rows.extend(_cluster_swings(
        low_swings, "HISTORICAL_S",
        min_touches=min_touches, tolerance_pct=tolerance_pct,
        last_close=last_close, is_resistance=False,
    ))
    return rows


# --------------------------------------------------------------------------- #
# Fibonacci retracement
# --------------------------------------------------------------------------- #

_FIB_RATIOS = (0.236, 0.382, 0.500, 0.618, 0.786)


def compute_fibonacci_levels(df: pd.DataFrame, *,
                             lookback: int = 100) -> list[dict]:
    """Retracement levels off the swing high/low within the last ``lookback`` bars.

    Direction is UP when the swing low precedes the swing high (rally —
    levels are pullback supports off the high), DOWN otherwise.
    """
    if df.empty:
        return []
    window = df.tail(lookback)
    if window.empty:
        return []
    high_idx = window["high"].idxmax()
    low_idx = window["low"].idxmin()
    swing_high = float(window.loc[high_idx, "high"])
    swing_low = float(window.loc[low_idx, "low"])
    if swing_high <= swing_low:
        return []
    direction = "UP" if low_idx < high_idx else "DOWN"
    rng = swing_high - swing_low
    if direction == "UP":
        levels = {x: swing_high - x * rng for x in _FIB_RATIOS}
    else:
        levels = {x: swing_low + x * rng for x in _FIB_RATIOS}
    return [{
        "direction": direction,
        "swing_high": swing_high,
        "swing_low": swing_low,
        "swing_high_time": _to_naive_dt(high_idx),
        "swing_low_time": _to_naive_dt(low_idx),
        "level_236": levels[0.236],
        "level_382": levels[0.382],
        "level_500": levels[0.500],
        "level_618": levels[0.618],
        "level_786": levels[0.786],
    }]


# --------------------------------------------------------------------------- #
# Trend structure (HH/HL/LH/LL)
# --------------------------------------------------------------------------- #

def compute_trend_structure(df: pd.DataFrame) -> list[dict]:
    """Classify trend from the last two swing highs and last two swing lows.

    UPTREND when both are ascending (HH + HL), DOWNTREND when both descending
    (LH + LL), SIDEWAYS otherwise. Always emits a single row so callers get
    a deterministic latest-state snapshot.
    """
    if df.empty:
        return []
    highs_idx, lows_idx = _swing_points(df)
    sideways_row = {
        "structure": "SIDEWAYS",
        "last_swing_type": None,
        "last_swing_price": None,
        "last_swing_time": None,
    }
    if len(highs_idx) < 2 or len(lows_idx) < 2:
        return [sideways_row]

    h1_t, h2_t = highs_idx[-2], highs_idx[-1]
    l1_t, l2_t = lows_idx[-2], lows_idx[-1]
    h1 = float(df.loc[h1_t, "high"])
    h2 = float(df.loc[h2_t, "high"])
    l1 = float(df.loc[l1_t, "low"])
    l2 = float(df.loc[l2_t, "low"])

    if h2 > h1 and l2 > l1:
        structure = "UPTREND"
    elif h2 < h1 and l2 < l1:
        structure = "DOWNTREND"
    else:
        structure = "SIDEWAYS"

    if h2_t > l2_t:
        last_swing_time = h2_t
        last_swing_price = h2
        last_swing_type = "HH" if h2 > h1 else "LH"
    else:
        last_swing_time = l2_t
        last_swing_price = l2
        last_swing_type = "HL" if l2 > l1 else "LL"

    return [{
        "structure": structure,
        "last_swing_type": last_swing_type,
        "last_swing_price": float(last_swing_price),
        "last_swing_time": _to_naive_dt(last_swing_time),
    }]


# --------------------------------------------------------------------------- #
# Gaps (daily)
# --------------------------------------------------------------------------- #

def compute_gaps(df_daily: pd.DataFrame, *,
                 min_gap_pct: float = 0.5) -> list[dict]:
    """Detect daily gap-up / gap-down candles relative to prior close.

    Status flips OPEN→FILLED if any later day's low touches ``gap_high`` (for
    GAP_UP) or any later day's high touches ``gap_low`` (for GAP_DOWN).
    """
    if df_daily.empty or len(df_daily) < 2:
        return []
    rows: list[dict] = []
    closes = df_daily["close"].astype(float).to_numpy()
    opens = df_daily["open"].astype(float).to_numpy()
    highs = df_daily["high"].astype(float).to_numpy()
    lows = df_daily["low"].astype(float).to_numpy()
    n = len(df_daily)
    for i in range(1, n):
        prior_close = closes[i - 1]
        opn = opens[i]
        if prior_close <= 0:
            continue
        gap_pct = (opn - prior_close) / prior_close * 100.0
        if gap_pct >= min_gap_pct:
            gap_type = "GAP_UP"
            gap_low = prior_close
            gap_high = opn
        elif gap_pct <= -min_gap_pct:
            gap_type = "GAP_DOWN"
            gap_low = opn
            gap_high = prior_close
        else:
            continue
        status = "OPEN"
        for j in range(i + 1, n):
            if gap_type == "GAP_UP":
                if lows[j] <= gap_high:
                    status = "FILLED"
                    break
            else:
                if highs[j] >= gap_low:
                    status = "FILLED"
                    break
        ts = df_daily.index[i]
        gap_date = ts.date() if hasattr(ts, "date") else ts
        rows.append({
            "gap_date": gap_date,
            "gap_type": gap_type,
            "gap_low": float(gap_low),
            "gap_high": float(gap_high),
            "prev_close": float(prior_close),
            "status": status,
        })
    return rows
