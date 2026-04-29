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


def compute_support_resistance(df: pd.DataFrame,
                               prior_daily_row: pd.Series | None = None
                               ) -> list[dict]:
    """Combined feature for ``support_resistance``: 7 pivot rows (if a prior
    daily candle is provided) plus any historical R/S clusters detected in
    ``df``. The runner persists them to one table under one ``timeframe``
    label so callers can query a unified list per (symbol, timeframe).
    """
    rows: list[dict] = []
    if prior_daily_row is not None:
        rows.extend(compute_pivot_points(prior_daily_row))
    rows.extend(compute_historical_sr(df))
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

def _classify_candles(df: pd.DataFrame) -> list[str]:
    """Per-row label: 'LEG_UP' / 'LEG_DOWN' / 'BASE' / 'NEUTRAL'.

    LEG_UP/DOWN  → directional candle (body / range >= 0.6).
    BASE         → indecisive candle (body / range <= 0.5).
    NEUTRAL      → in-between (the gap between 0.5 and 0.6 keeps the two
                   classes well separated and avoids edge-case zone formation).
    """
    labels: list[str] = []
    opens = df["open"].astype(float).to_numpy()
    highs = df["high"].astype(float).to_numpy()
    lows = df["low"].astype(float).to_numpy()
    closes = df["close"].astype(float).to_numpy()
    for i in range(len(df)):
        rng = highs[i] - lows[i]
        if rng <= 0:
            labels.append("NEUTRAL")
            continue
        body_ratio = abs(closes[i] - opens[i]) / rng
        if body_ratio >= 0.6:
            labels.append("LEG_UP" if closes[i] > opens[i] else "LEG_DOWN")
        elif body_ratio <= 0.5:
            labels.append("BASE")
        else:
            labels.append("NEUTRAL")
    return labels


# --------------------------------------------------------------------------- #
# Demand / supply zones
# --------------------------------------------------------------------------- #

_ZONE_PATTERNS = {
    ("LEG_DOWN", "LEG_UP"):   ("DBR", "DEMAND"),
    ("LEG_UP",   "LEG_UP"):   ("RBR", "DEMAND"),
    ("LEG_UP",   "LEG_DOWN"): ("RBD", "SUPPLY"),
    ("LEG_DOWN", "LEG_DOWN"): ("DBD", "SUPPLY"),
}


def compute_demand_supply_zones(df: pd.DataFrame, *,
                                lookback: int = 200) -> list[dict]:
    """Detect leg-in / 1–6 base / leg-out triples.

    Boundaries come from the base window's low/high. Strength counts how many
    of the next 60 bars touched the zone without a *close* through the wrong
    boundary; status flips to BROKEN on that close. Location buckets the zone
    centre into thirds of the trailing-100-bar range.
    """
    if df.empty or len(df) < 3:
        return []
    window = df.tail(lookback).reset_index(drop=False)
    time_col = window.columns[0]
    labels = _classify_candles(window)
    n = len(window)
    rows: list[dict] = []

    i = 0
    while i < n - 2:
        if labels[i] not in ("LEG_UP", "LEG_DOWN"):
            i += 1
            continue
        leg_in = labels[i]
        base_start = i + 1
        base_end = base_start
        while (base_end < n
               and (base_end - base_start) < 6
               and labels[base_end] == "BASE"):
            base_end += 1
        if base_end == base_start or base_end >= n:
            i += 1
            continue
        if labels[base_end] not in ("LEG_UP", "LEG_DOWN"):
            i += 1
            continue
        leg_out = labels[base_end]
        key = (leg_in, leg_out)
        if key not in _ZONE_PATTERNS:
            i += 1
            continue
        pattern, zone_type = _ZONE_PATTERNS[key]

        base_window = window.iloc[base_start:base_end]
        price_low = float(base_window["low"].min())
        price_high = float(base_window["high"].max())

        # Re-test / break scan over next 60 bars.
        post = window.iloc[base_end + 1:base_end + 61]
        broken = False
        strength = 0
        last_tested_ts = None
        for _, jrow in post.iterrows():
            jc = float(jrow["close"])
            jl = float(jrow["low"])
            jh = float(jrow["high"])
            jt = jrow[time_col]
            if zone_type == "DEMAND":
                if jc < price_low:
                    broken = True
                    last_tested_ts = jt
                    break
                if jl <= price_high and jh >= price_low:
                    strength += 1
                    last_tested_ts = jt
            else:  # SUPPLY
                if jc > price_high:
                    broken = True
                    last_tested_ts = jt
                    break
                if jh >= price_low and jl <= price_high:
                    strength += 1
                    last_tested_ts = jt

        status = "BROKEN" if broken else "ACTIVE"
        is_fresh = (strength == 0 and not broken)
        zone_center = (price_low + price_high) / 2.0
        location = _classify_zone_location(zone_center, df, lookback=100)

        rows.append({
            "zone_type": zone_type,
            "pattern": pattern,
            "price_low": price_low,
            "price_high": price_high,
            "strength": strength,
            "location": location,
            "is_fresh": is_fresh,
            "created_at": _to_naive_dt(window.iloc[base_end][time_col]),
            "last_tested": _to_naive_dt(last_tested_ts) if last_tested_ts is not None else None,
            "status": status,
        })

        i = base_end + 1

    return rows


# --------------------------------------------------------------------------- #
# Candlestick patterns
# --------------------------------------------------------------------------- #

def _detect_patterns_at(i: int, opens, highs, lows, closes
                        ) -> Iterable[tuple[str, str, int]]:
    """Yield ``(pattern_name, direction, strength)`` for patterns ending at i.

    Hand-rolled detectors so we don't take a TA-Lib (C lib) dependency.
    Single-candle patterns key off body/range ratios; multi-candle patterns
    require body/wick comparisons against prior bars.
    """
    o, h, l, c = opens[i], highs[i], lows[i], closes[i]
    rng = h - l
    if rng <= 0:
        return
    body = abs(c - o)
    upper_wick = h - max(o, c)
    lower_wick = min(o, c) - l
    bull = c > o
    bear = c < o
    body_ratio = body / rng

    # Single-candle.
    if body_ratio < 0.1:
        yield ("DOJI", "NEUTRAL", 50)
    if body_ratio >= 0.95:
        yield ("MARUBOZU", "BULLISH" if bull else "BEARISH", 80)
    if body_ratio < 0.3 and upper_wick > body and lower_wick > body and body > 0:
        yield ("SPINNING_TOP", "NEUTRAL", 40)

    # Hammer / hanging-man — long lower wick + small upper wick.
    if body > 0 and lower_wick >= 2 * body and upper_wick <= body:
        if i >= 5:
            prior_avg = (closes[i - 5] + closes[i - 4] + closes[i - 3]
                         + closes[i - 2] + closes[i - 1]) / 5.0
            if c < prior_avg:
                yield ("HAMMER", "BULLISH", 70)
            else:
                yield ("HANGING_MAN", "BEARISH", 60)
        else:
            yield ("HAMMER", "BULLISH", 60)

    # Inverted hammer / shooting star — long upper wick + small lower wick.
    if body > 0 and upper_wick >= 2 * body and lower_wick <= body:
        if i >= 5:
            prior_avg = (closes[i - 5] + closes[i - 4] + closes[i - 3]
                         + closes[i - 2] + closes[i - 1]) / 5.0
            if c < prior_avg:
                yield ("INVERTED_HAMMER", "BULLISH", 60)
            else:
                yield ("SHOOTING_STAR", "BEARISH", 70)
        else:
            yield ("INVERTED_HAMMER", "BULLISH", 60)

    # Two-candle.
    if i >= 1:
        po, pc = opens[i - 1], closes[i - 1]
        ph, pl = highs[i - 1], lows[i - 1]
        p_bull = pc > po
        p_bear = pc < po
        p_body = abs(pc - po)

        if bull and p_bear and c >= po and o <= pc:
            yield ("ENGULFING_BULL", "BULLISH", 75)
        if bear and p_bull and c <= po and o >= pc:
            yield ("ENGULFING_BEAR", "BEARISH", 75)

        if (bull and p_bear
                and max(o, c) <= max(po, pc)
                and min(o, c) >= min(po, pc)
                and body < p_body):
            yield ("HARAMI_BULL", "BULLISH", 60)
        if (bear and p_bull
                and max(o, c) <= max(po, pc)
                and min(o, c) >= min(po, pc)
                and body < p_body):
            yield ("HARAMI_BEAR", "BEARISH", 60)

        if bull and p_bear:
            prev_mid = (po + pc) / 2.0
            if o < pl and prev_mid < c < po:
                yield ("PIERCING", "BULLISH", 65)
        if bear and p_bull:
            prev_mid = (po + pc) / 2.0
            if o > ph and po < c < prev_mid:
                yield ("DARK_CLOUD", "BEARISH", 65)

        if h > 0 and abs(h - ph) / h < 0.001 and bear:
            yield ("TWEEZER_TOP", "BEARISH", 55)
        if l > 0 and abs(l - pl) / l < 0.001 and bull:
            yield ("TWEEZER_BOTTOM", "BULLISH", 55)

    # Three-candle.
    if i >= 2:
        o2, c2 = opens[i - 2], closes[i - 2]
        o1, c1 = opens[i - 1], closes[i - 1]
        h1, l1 = highs[i - 1], lows[i - 1]
        p2_bear = c2 < o2
        p2_bull = c2 > o2
        p1_body = abs(c1 - o1)
        p1_rng = h1 - l1
        p1_small = (p1_rng > 0) and (p1_body / p1_rng < 0.3)

        if p2_bear and p1_small and bull:
            prev2_mid = (o2 + c2) / 2.0
            if c > prev2_mid and max(o1, c1) < c2:
                yield ("MORNING_STAR", "BULLISH", 80)
        if p2_bull and p1_small and bear:
            prev2_mid = (o2 + c2) / 2.0
            if c < prev2_mid and min(o1, c1) > c2:
                yield ("EVENING_STAR", "BEARISH", 80)

        if (c2 > o2 and c1 > o1 and bull
                and c1 > c2 and c > c1):
            yield ("THREE_WHITE_SOLDIERS", "BULLISH", 85)
        if (c2 < o2 and c1 < o1 and bear
                and c1 < c2 and c < c1):
            yield ("THREE_BLACK_CROWS", "BEARISH", 85)


def compute_candle_patterns(df: pd.DataFrame, *,
                            zones: list[dict] | None = None) -> list[dict]:
    """Run pattern detectors over every candle.

    ``at_zone`` is True if the candle's body overlaps any ``status='ACTIVE'``
    zone in ``zones``. ``volume_backed`` is True if volume > 1.5× the 20-bar
    rolling-average volume at that bar.
    """
    if df.empty:
        return []
    n = len(df)
    opens = df["open"].astype(float).to_numpy()
    highs = df["high"].astype(float).to_numpy()
    lows = df["low"].astype(float).to_numpy()
    closes = df["close"].astype(float).to_numpy()
    volumes = df["volume"].astype(float).to_numpy()
    vol_avg = _volume_avg(df["volume"], length=20).to_numpy()

    active_zones = [z for z in (zones or [])
                    if z.get("status", "ACTIVE") == "ACTIVE"]

    rows: list[dict] = []
    for i in range(n):
        for pattern_name, direction, strength in _detect_patterns_at(
                i, opens, highs, lows, closes):
            o = opens[i]
            c = closes[i]
            body_lo, body_hi = (o, c) if o <= c else (c, o)
            at_zone = any(
                not (body_hi < z["price_low"] or body_lo > z["price_high"])
                for z in active_zones
            )
            volume_backed = (vol_avg[i] > 0
                             and volumes[i] > 1.5 * vol_avg[i])
            rows.append({
                "candle_time": _to_naive_dt(df.index[i]),
                "pattern_name": pattern_name,
                "direction": direction,
                "strength": int(strength),
                "at_zone": bool(at_zone),
                "volume_backed": bool(volume_backed),
            })
    return rows


# --------------------------------------------------------------------------- #
# Chart patterns
# --------------------------------------------------------------------------- #

def compute_chart_patterns(df: pd.DataFrame) -> list[dict]:
    """Geometric patterns derived from swing points.

    Patterns: DOUBLE_TOP, DOUBLE_BOTTOM, HEAD_SHOULDERS, INV_HEAD_SHOULDERS.
    Triangle detection is intentionally omitted for now — clean linear-fit
    geometry on swing points needs more bars than the typical PA window.

    Confidence drops with peak / shoulder asymmetry. Returns up to 20 most
    recent rows so the upsert / prune flow doesn't have to ingest hundreds.
    """
    if df.empty or len(df) < 20:
        return []
    highs_idx, lows_idx = _swing_points(df)
    rows: list[dict] = []

    for swings, kind, level_kind in (
        (highs_idx, "DOUBLE_TOP", "high"),
        (lows_idx, "DOUBLE_BOTTOM", "low"),
    ):
        if len(swings) < 2:
            continue
        for k in range(len(swings) - 1):
            t1, t2 = swings[k], swings[k + 1]
            p1 = float(df.loc[t1, level_kind])
            p2 = float(df.loc[t2, level_kind])
            if max(p1, p2) <= 0:
                continue
            diff = abs(p1 - p2) / max(p1, p2)
            if diff > 0.01:
                continue
            between = df.loc[t1:t2]
            if kind == "DOUBLE_TOP":
                trough = float(between["low"].min())
                peak = (p1 + p2) / 2.0
                if peak <= trough:
                    continue
                target = trough - (peak - trough)
                direction = "BEARISH"
            else:
                peak = float(between["high"].max())
                trough_p = (p1 + p2) / 2.0
                if peak <= trough_p:
                    continue
                target = peak + (peak - trough_p)
                direction = "BULLISH"
            confidence = int(max(0.0, 100.0 - diff * 5000.0))
            rows.append({
                "pattern_name": kind,
                "direction": direction,
                "start_time": _to_naive_dt(t1),
                "end_time": _to_naive_dt(t2),
                "target": float(target),
                "status": "PENDING",
                "confidence": confidence,
            })

    if len(highs_idx) >= 3:
        for k in range(len(highs_idx) - 2):
            t_l, t_h, t_r = highs_idx[k], highs_idx[k + 1], highs_idx[k + 2]
            p_l = float(df.loc[t_l, "high"])
            p_h = float(df.loc[t_h, "high"])
            p_r = float(df.loc[t_r, "high"])
            if p_h <= p_l or p_h <= p_r:
                continue
            shoulder_diff = abs(p_l - p_r) / max(p_l, p_r, 1e-9)
            if shoulder_diff > 0.05:
                continue
            left_neck = float(df.loc[t_l:t_h]["low"].min())
            right_neck = float(df.loc[t_h:t_r]["low"].min())
            neckline = (left_neck + right_neck) / 2.0
            target = neckline - (p_h - neckline)
            confidence = int(max(0.0, 100.0 - shoulder_diff * 1000.0))
            rows.append({
                "pattern_name": "HEAD_SHOULDERS",
                "direction": "BEARISH",
                "start_time": _to_naive_dt(t_l),
                "end_time": _to_naive_dt(t_r),
                "target": float(target),
                "status": "PENDING",
                "confidence": confidence,
            })

    if len(lows_idx) >= 3:
        for k in range(len(lows_idx) - 2):
            t_l, t_h, t_r = lows_idx[k], lows_idx[k + 1], lows_idx[k + 2]
            p_l = float(df.loc[t_l, "low"])
            p_h = float(df.loc[t_h, "low"])
            p_r = float(df.loc[t_r, "low"])
            if p_h >= p_l or p_h >= p_r:
                continue
            shoulder_diff = abs(p_l - p_r) / max(p_l, p_r, 1e-9)
            if shoulder_diff > 0.05:
                continue
            left_neck = float(df.loc[t_l:t_h]["high"].max())
            right_neck = float(df.loc[t_h:t_r]["high"].max())
            neckline = (left_neck + right_neck) / 2.0
            target = neckline + (neckline - p_h)
            confidence = int(max(0.0, 100.0 - shoulder_diff * 1000.0))
            rows.append({
                "pattern_name": "INV_HEAD_SHOULDERS",
                "direction": "BULLISH",
                "start_time": _to_naive_dt(t_l),
                "end_time": _to_naive_dt(t_r),
                "target": float(target),
                "status": "PENDING",
                "confidence": confidence,
            })

    rows.sort(key=lambda r: r["end_time"] or _dt.datetime.min, reverse=True)
    return rows[:20]


# --------------------------------------------------------------------------- #
# Breakouts
# --------------------------------------------------------------------------- #

_RESISTANCE_TYPES = ("PIVOT_PP", "PIVOT_R1", "PIVOT_R2", "PIVOT_R3",
                     "HISTORICAL_R")
_SUPPORT_TYPES = ("PIVOT_S1", "PIVOT_S2", "PIVOT_S3", "HISTORICAL_S")


def compute_breakouts(df: pd.DataFrame, levels: list[dict],
                      *, vol_mult: float = 1.5,
                      lookback: int = 20) -> list[dict]:
    """For each level, scan the last ``lookback`` bars for a volume-confirmed
    *close* through it.

    A breakout requires both a sign-flipped close (prev close on the wrong
    side, current on the right side) and ``volume_ratio >= vol_mult``.
    Status tracking after detection: FAILED if a later close re-crosses
    back; RETESTED if a later wick touches the level without a re-cross.
    """
    if df.empty or not levels or len(df) < 2:
        return []
    n = len(df)
    closes = df["close"].astype(float).to_numpy()
    highs = df["high"].astype(float).to_numpy()
    lows = df["low"].astype(float).to_numpy()
    volumes = df["volume"].astype(float).to_numpy()
    vol_avg = _volume_avg(df["volume"], length=20).to_numpy()

    rows: list[dict] = []
    start = max(1, n - lookback)
    for level in levels:
        level_type = level.get("level_type", "")
        try:
            level_price = float(level.get("price", 0))
        except (TypeError, ValueError):
            continue
        if level_price <= 0:
            continue
        is_resistance = level_type in _RESISTANCE_TYPES
        is_support = level_type in _SUPPORT_TYPES
        if not (is_resistance or is_support):
            continue

        for i in range(start, n):
            prev_close = closes[i - 1]
            cur_close = closes[i]
            if is_resistance:
                if not (prev_close <= level_price < cur_close):
                    continue
                breakout_type = "RESISTANCE_BREAK"
            else:
                if not (prev_close >= level_price > cur_close):
                    continue
                breakout_type = "SUPPORT_BREAK"

            if vol_avg[i] <= 0:
                continue
            ratio = volumes[i] / vol_avg[i]
            if ratio < vol_mult:
                continue

            status = "ACTIVE"
            for j in range(i + 1, n):
                if breakout_type == "RESISTANCE_BREAK":
                    if closes[j] < level_price:
                        status = "FAILED"
                        break
                    if lows[j] <= level_price:
                        status = "RETESTED"
                else:
                    if closes[j] > level_price:
                        status = "FAILED"
                        break
                    if highs[j] >= level_price:
                        status = "RETESTED"

            rows.append({
                "breakout_type": breakout_type,
                "level_broken": level_price,
                "breakout_price": float(cur_close),
                "breakout_time": _to_naive_dt(df.index[i]),
                "volume_ratio": float(ratio),
                "status": status,
            })
    return rows


# --------------------------------------------------------------------------- #
# Volume profile (intraday)
# --------------------------------------------------------------------------- #

def compute_volume_profile(df: pd.DataFrame, *, timeframe: str,
                           sample_days: int = 60) -> list[dict]:
    """Average volume per intraday time-of-day slot, plus percentile rank
    within the symbol's slot distribution.

    Daily timeframe is intentionally ignored — the spec only stores intraday
    profiles. ``percentile_rank`` is 0–100 (rank scaled by 100), letting
    callers spot heavy-volume slots without knowing the absolute baseline.
    """
    if timeframe not in ("5min", "15min"):
        return []
    if df.empty:
        return []

    unique_dates = sorted({d.date() for d in df.index})
    if len(unique_dates) > sample_days:
        cutoff = unique_dates[-sample_days]
        df = df[df.index.date >= cutoff]
    if df.empty:
        return []

    times = pd.Index(df.index.time)
    grouped = df["volume"].astype(float).groupby(times).mean().sort_index()
    if grouped.empty:
        return []
    if len(grouped) > 1:
        ranks = grouped.rank(method="average", pct=True) * 100.0
    else:
        ranks = pd.Series([100.0], index=grouped.index)

    rows: list[dict] = []
    for time_slot, avg_vol in grouped.items():
        rows.append({
            "time_slot": time_slot,
            "avg_volume": int(avg_vol),
            "percentile_rank": float(ranks[time_slot]),
        })
    return rows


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
