"""Tests for the price_action module — compute correctness, persist
idempotency, and runner wiring. DB is mocked throughout.
"""

from __future__ import annotations

import datetime as _dt
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest


# --------------------------------------------------------------------------- #
# Synthetic data helpers
# --------------------------------------------------------------------------- #

def _flat_df(n: int = 60, price: float = 100.0,
             freq: str = "D", start: str = "2024-01-01") -> pd.DataFrame:
    idx = pd.date_range(start, periods=n, freq=freq)
    return pd.DataFrame(
        {"open": price, "high": price, "low": price, "close": price,
         "volume": 1000},
        index=idx,
    )


def _inject_swing(df: pd.DataFrame, idx: int, *, peak: float | None = None,
                  trough: float | None = None) -> pd.DataFrame:
    """Insert a strict swing high (peak) or low (trough) at ``idx`` over a
    7-bar window so it's detected by ``_swing_points(left=3, right=3)``.
    """
    df = df.copy()
    if peak is not None:
        ramp = np.linspace(df["high"].iloc[idx - 3] + 0.01, peak, 4)
        df.loc[df.index[idx - 3:idx + 1], "high"] = ramp
        df.loc[df.index[idx + 1:idx + 4], "high"] = ramp[-2::-1]
    if trough is not None:
        ramp = np.linspace(df["low"].iloc[idx - 3] - 0.01, trough, 4)
        df.loc[df.index[idx - 3:idx + 1], "low"] = ramp
        df.loc[df.index[idx + 1:idx + 4], "low"] = ramp[-2::-1]
    return df


# --------------------------------------------------------------------------- #
# 1. Pivot points
# --------------------------------------------------------------------------- #

def test_pivot_points_match_classic_formula():
    from price_action.compute import compute_pivot_points

    prior = pd.Series({"high": 110.0, "low": 90.0, "close": 100.0})
    rows = compute_pivot_points(prior)
    assert len(rows) == 7

    levels = {r["level_type"]: r["price"] for r in rows}
    # PP = (H + L + C) / 3 = 100
    assert levels["PIVOT_PP"] == pytest.approx(100.0)
    # R1 = 2*PP - L = 110, S1 = 2*PP - H = 90
    assert levels["PIVOT_R1"] == pytest.approx(110.0)
    assert levels["PIVOT_S1"] == pytest.approx(90.0)
    # R2 = PP + (H - L) = 120, S2 = PP - (H - L) = 80
    assert levels["PIVOT_R2"] == pytest.approx(120.0)
    assert levels["PIVOT_S2"] == pytest.approx(80.0)
    # R3 = H + 2*(PP - L) = 130, S3 = L - 2*(H - PP) = 70
    assert levels["PIVOT_R3"] == pytest.approx(130.0)
    assert levels["PIVOT_S3"] == pytest.approx(70.0)

    # Pivots have no "tested" notion → strength=0, status/last_tested=None.
    for r in rows:
        assert r["strength"] == 0
        assert r["status"] is None
        assert r["last_tested"] is None


# --------------------------------------------------------------------------- #
# 2. Historical S/R requires min_touches
# --------------------------------------------------------------------------- #

def test_historical_sr_requires_min_two_touches():
    from price_action.compute import compute_historical_sr

    df = _flat_df(n=60, price=95.0)
    # Two swing highs within 1% of each other → cluster → emitted.
    df = _inject_swing(df, idx=10, peak=100.0)
    df = _inject_swing(df, idx=25, peak=100.5)
    # One isolated swing high at 110 — alone, must NOT be emitted.
    df = _inject_swing(df, idx=45, peak=110.0)

    rows = compute_historical_sr(df, min_touches=2, tolerance_pct=0.01)
    res_levels = [r for r in rows if r["level_type"] == "HISTORICAL_R"]

    around_100 = [r for r in res_levels if abs(r["price"] - 100.25) < 0.5]
    assert len(around_100) == 1, f"expected 1 cluster near 100, got {res_levels}"
    assert around_100[0]["strength"] >= 2

    around_110 = [r for r in res_levels if r["price"] >= 109]
    assert len(around_110) == 0, "single-touch level must not be emitted"


# --------------------------------------------------------------------------- #
# 10. Fibonacci direction = UP when low precedes high
# --------------------------------------------------------------------------- #

def test_fibonacci_direction_up_when_low_before_high():
    from price_action.compute import compute_fibonacci_levels

    n = 100
    closes = np.linspace(100.0, 150.0, n)
    closes[10] = 90.0   # global min early
    closes[80] = 160.0  # global max later
    highs = closes + 0.1
    lows = closes - 0.1
    idx = pd.date_range("2024-01-01", periods=n, freq="D")
    df = pd.DataFrame(
        {"open": closes, "high": highs, "low": lows, "close": closes,
         "volume": 1000},
        index=idx,
    )

    rows = compute_fibonacci_levels(df, lookback=100)
    assert len(rows) == 1
    r = rows[0]
    assert r["direction"] == "UP"
    # 0.500 retracement is the midpoint between swing high and low.
    expected_500 = (r["swing_high"] + r["swing_low"]) / 2.0
    assert r["level_500"] == pytest.approx(expected_500, rel=1e-6)
    # All levels strictly between swing_low and swing_high.
    for key in ("level_236", "level_382", "level_500", "level_618", "level_786"):
        assert r["swing_low"] < r[key] < r["swing_high"]


# --------------------------------------------------------------------------- #
# 11. Trend uptrend when HH + HL
# --------------------------------------------------------------------------- #

def test_trend_uptrend_when_hh_and_hl():
    from price_action.compute import compute_trend_structure

    df = _flat_df(n=60, price=100.0)
    # Build ascending swings: L1=95 → H1=105 → L2=98 → H2=110 (HH + HL)
    df = _inject_swing(df, idx=10, trough=95.0)
    df = _inject_swing(df, idx=20, peak=105.0)
    df = _inject_swing(df, idx=35, trough=98.0)
    df = _inject_swing(df, idx=45, peak=110.0)

    rows = compute_trend_structure(df)
    assert len(rows) == 1
    assert rows[0]["structure"] == "UPTREND"
    # Most recent swing is H2 → either HH (because 110 > 105).
    assert rows[0]["last_swing_type"] == "HH"
    assert rows[0]["last_swing_price"] == pytest.approx(110.0)


# --------------------------------------------------------------------------- #
# 13. Gap up detected and filled
# --------------------------------------------------------------------------- #

def test_gap_up_detected_and_filled():
    from price_action.compute import compute_gaps

    rows_data = [
        # day 0: ordinary close at 100
        ("2024-01-01", 100.0, 100.5,  99.5, 100.0),
        # day 1: gap up — open=102 (2% above prior close), no fill yet
        ("2024-01-02", 102.0, 103.0, 101.5, 102.0),
        # day 2: low=99 dips below gap_high → status flips to FILLED
        ("2024-01-03", 102.0, 102.5,  99.0, 100.0),
    ]
    df = pd.DataFrame(rows_data, columns=["date", "open", "high", "low", "close"])
    df["volume"] = 1000
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date")

    rows = compute_gaps(df, min_gap_pct=0.5)
    assert len(rows) == 1, f"expected exactly 1 gap, got {rows}"
    g = rows[0]
    assert g["gap_type"] == "GAP_UP"
    assert g["status"] == "FILLED"
    assert g["gap_low"] == pytest.approx(100.0)
    assert g["gap_high"] == pytest.approx(102.0)
    assert g["prev_close"] == pytest.approx(100.0)


def test_gap_below_threshold_not_emitted():
    """Sanity: tiny opens within ±min_gap_pct must not register."""
    from price_action.compute import compute_gaps

    rows_data = [
        ("2024-01-01", 100.0, 100.5, 99.5, 100.0),
        ("2024-01-02", 100.2, 101.0, 100.0, 100.5),  # 0.2% — below 0.5% threshold
    ]
    df = pd.DataFrame(rows_data, columns=["date", "open", "high", "low", "close"])
    df["volume"] = 1000
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date")
    assert compute_gaps(df, min_gap_pct=0.5) == []


# --------------------------------------------------------------------------- #
# Helpers for heavy-feature tests
# --------------------------------------------------------------------------- #

def _ohlcv_df(rows: list[tuple], freq: str = "D",
              start: str = "2024-01-01") -> pd.DataFrame:
    """Build a DataFrame from ``[(open, high, low, close), ...]`` tuples."""
    idx = pd.date_range(start, periods=len(rows), freq=freq)
    return pd.DataFrame(
        {
            "open":   [r[0] for r in rows],
            "high":   [r[1] for r in rows],
            "low":    [r[2] for r in rows],
            "close":  [r[3] for r in rows],
            "volume": [r[4] if len(r) > 4 else 1000 for r in rows],
        },
        index=idx,
    )


# --------------------------------------------------------------------------- #
# 3. DBR demand zone detected
# --------------------------------------------------------------------------- #

def test_demand_zone_dbr_pattern_detected():
    from price_action.compute import compute_demand_supply_zones

    rows = [
        # day 0: leg DOWN — body 10, range 11, ratio 0.91
        (110.0, 110.0,  99.0, 100.0),
        # days 1-3: bases — body small relative to range
        (100.0, 101.0,  98.0, 100.0),
        (100.0, 102.0,  99.0, 101.0),
        (101.0, 102.0, 100.0, 100.0),
        # day 4: leg UP — body 10, range 12, ratio 0.83
        (100.0, 111.0,  99.0, 110.0),
        # post days: stay above zone, no break
        (110.0, 111.0, 109.0, 110.0),
        (110.0, 111.0, 109.0, 110.0),
        (110.0, 111.0, 109.0, 110.0),
    ]
    df = _ohlcv_df(rows)
    out = compute_demand_supply_zones(df, lookback=200)
    demand = [z for z in out if z["zone_type"] == "DEMAND"]
    assert len(demand) == 1
    z = demand[0]
    assert z["pattern"] == "DBR"
    # Base lows: 98, 99, 100 → price_low = 98
    assert z["price_low"] == pytest.approx(98.0)
    # Base highs: 101, 102, 102 → price_high = 102
    assert z["price_high"] == pytest.approx(102.0)
    assert z["status"] == "ACTIVE"


# --------------------------------------------------------------------------- #
# 4. Supply zone marks BROKEN when close breaks high
# --------------------------------------------------------------------------- #

def test_supply_zone_marks_broken_when_close_breaks_high():
    from price_action.compute import compute_demand_supply_zones

    rows = [
        # day 0: leg DOWN
        (100.0, 101.0, 90.0, 91.0),
        # days 1-3: bases
        ( 91.0,  92.0, 90.0, 91.0),
        ( 91.0,  93.0, 90.0, 92.0),
        ( 92.0,  93.0, 91.0, 91.0),
        # day 4: leg DOWN → DBD → SUPPLY zone (price_low=90, price_high=93)
        ( 91.0,  92.0, 80.0, 81.0),
        # day 5: close=94 > price_high=93 → break supply
        ( 82.0,  95.0, 81.0, 94.0),
    ]
    df = _ohlcv_df(rows)
    out = compute_demand_supply_zones(df, lookback=200)
    supply = [z for z in out if z["zone_type"] == "SUPPLY"]
    assert len(supply) == 1
    assert supply[0]["pattern"] == "DBD"
    assert supply[0]["status"] == "BROKEN"


# --------------------------------------------------------------------------- #
# 5. Zone location thirds
# --------------------------------------------------------------------------- #

def test_zone_location_thirds():
    from price_action.compute import _classify_zone_location

    n = 100
    closes = np.full(n, 100.0)
    highs = np.full(n, 100.0)
    lows = np.full(n, 100.0)
    highs[10] = 150.0  # establishes upper bound of trailing range
    lows[20] = 50.0    # establishes lower bound

    df = pd.DataFrame(
        {"open": closes, "high": highs, "low": lows, "close": closes,
         "volume": 1000},
        index=pd.date_range("2024-01-01", periods=n, freq="D"),
    )

    # Range [50, 150] → thirds at 83.33 and 116.67
    assert _classify_zone_location(60.0, df, lookback=100) == "WHOLESALE"
    assert _classify_zone_location(100.0, df, lookback=100) == "FAIR"
    assert _classify_zone_location(140.0, df, lookback=100) == "RETAIL"


# --------------------------------------------------------------------------- #
# 6. Hammer candle pattern detected
# --------------------------------------------------------------------------- #

def test_candle_pattern_hammer_detected():
    from price_action.compute import compute_candle_patterns

    rows = [
        # 5 prior bars trending DOWN — establishes the "after a downtrend" context
        (110.0, 110.5, 109.5, 110.0),
        (108.0, 108.5, 107.5, 108.0),
        (106.0, 106.5, 105.5, 106.0),
        (104.0, 104.5, 103.5, 104.0),
        (102.0, 102.5, 101.5, 102.0),
        # bar 5: classic hammer — long lower wick, no upper wick, close just above open
        (100.0, 100.5,  92.0, 100.5),
    ]
    df = _ohlcv_df(rows)
    out = compute_candle_patterns(df)
    hammer_rows = [r for r in out if r["pattern_name"] == "HAMMER"]
    assert len(hammer_rows) == 1
    assert hammer_rows[0]["direction"] == "BULLISH"


# --------------------------------------------------------------------------- #
# 7. at_zone flag tracks zone overlap
# --------------------------------------------------------------------------- #

def test_candle_pattern_at_zone_flag():
    from price_action.compute import compute_candle_patterns

    rows = [
        (110.0, 110.5, 109.5, 110.0),
        (108.0, 108.5, 107.5, 108.0),
        (106.0, 106.5, 105.5, 106.0),
        (104.0, 104.5, 103.5, 104.0),
        (102.0, 102.5, 101.5, 102.0),
        (100.0, 100.5,  92.0, 100.5),  # hammer at price ~100
    ]
    df = _ohlcv_df(rows)

    overlapping = [{"zone_type": "DEMAND", "price_low":  99.0,
                    "price_high": 101.0, "status": "ACTIVE"}]
    out_overlap = compute_candle_patterns(df, zones=overlapping)
    hammer_overlap = [r for r in out_overlap if r["pattern_name"] == "HAMMER"][0]
    assert hammer_overlap["at_zone"] is True

    far_away = [{"zone_type": "DEMAND", "price_low": 50.0,
                 "price_high": 60.0, "status": "ACTIVE"}]
    out_far = compute_candle_patterns(df, zones=far_away)
    hammer_far = [r for r in out_far if r["pattern_name"] == "HAMMER"][0]
    assert hammer_far["at_zone"] is False


# --------------------------------------------------------------------------- #
# 8. volume_backed threshold (1.5× 20-bar avg)
# --------------------------------------------------------------------------- #

def test_candle_pattern_volume_backed_threshold():
    from price_action.compute import compute_candle_patterns

    base = [(110.0, 110.5, 109.5, 110.0, 1000),
            (108.0, 108.5, 107.5, 108.0, 1000),
            (106.0, 106.5, 105.5, 106.0, 1000),
            (104.0, 104.5, 103.5, 104.0, 1000),
            (102.0, 102.5, 101.5, 102.0, 1000)]

    # High-volume hammer — vol = 2× avg → backed=True
    high_vol = base + [(100.0, 100.5, 92.0, 100.5, 2000)]
    df_high = _ohlcv_df(high_vol)
    backed = [r for r in compute_candle_patterns(df_high)
              if r["pattern_name"] == "HAMMER"][0]
    assert backed["volume_backed"] is True

    # Same-volume hammer — vol = 1× avg → backed=False
    low_vol = base + [(100.0, 100.5, 92.0, 100.5, 1000)]
    df_low = _ohlcv_df(low_vol)
    not_backed = [r for r in compute_candle_patterns(df_low)
                  if r["pattern_name"] == "HAMMER"][0]
    assert not_backed["volume_backed"] is False


# --------------------------------------------------------------------------- #
# 9. Double-top detected from two near-equal peaks
# --------------------------------------------------------------------------- #

def test_chart_pattern_double_top_detected():
    from price_action.compute import compute_chart_patterns

    df = _flat_df(n=60, price=100.0)
    df = _inject_swing(df, idx=15, peak=110.0)
    df = _inject_swing(df, idx=40, peak=110.5)  # within 1% of 110

    out = compute_chart_patterns(df)
    double_tops = [r for r in out if r["pattern_name"] == "DOUBLE_TOP"]
    assert len(double_tops) >= 1
    dt = double_tops[0]
    assert dt["direction"] == "BEARISH"
    # target is below the trough (measured-move below the neckline)
    assert dt["target"] is not None and dt["target"] < 100.0


# --------------------------------------------------------------------------- #
# 12. Breakout requires volume confirmation
# --------------------------------------------------------------------------- #

def test_breakout_requires_volume_confirmation():
    from price_action.compute import compute_breakouts

    # 25 bars below level=105, then a close above it
    n = 25
    rows = [(100.0, 100.5,  99.5, 100.0, 1000)] * (n - 1)
    levels = [{"level_type": "HISTORICAL_R", "price": 105.0}]

    # Confirmed breakout: close above level, volume = 2× avg
    rows_conf = rows + [(100.0, 106.5, 99.5, 106.0, 2000)]
    df_conf = _ohlcv_df(rows_conf)
    out_conf = compute_breakouts(df_conf, levels, vol_mult=1.5)
    assert len(out_conf) == 1
    assert out_conf[0]["breakout_type"] == "RESISTANCE_BREAK"

    # Same close, volume 0.8× avg → NOT emitted
    rows_thin = rows + [(100.0, 106.5, 99.5, 106.0, 800)]
    df_thin = _ohlcv_df(rows_thin)
    out_thin = compute_breakouts(df_thin, levels, vol_mult=1.5)
    assert out_thin == []


# --------------------------------------------------------------------------- #
# 14. Volume profile: 75 distinct slots for 5min
# --------------------------------------------------------------------------- #

def test_volume_profile_75_slots_intraday():
    from price_action.compute import compute_volume_profile

    base = _dt.datetime(2024, 1, 1, 9, 15)
    # 3 trading days × 75 5-min slots/day = 225 rows (enough for distinct-slot test;
    # we don't need the full 60d for this assertion)
    rows = []
    for d in range(3):
        # skip weekends (2024-01-06 Sat, 2024-01-07 Sun)
        day_offset = d
        if d >= 5:
            day_offset += 2
        for slot in range(75):
            ts = base + _dt.timedelta(days=day_offset, minutes=5 * slot)
            # vary volume with slot index so percentile_rank is non-trivial
            rows.append((ts, 100.0, 100.5, 99.5, 100.0, 1000 + slot * 10))
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df = df.set_index("ts")

    out = compute_volume_profile(df, timeframe="5min", sample_days=60)
    assert len(out) == 75
    # All slots distinct
    slots = [r["time_slot"] for r in out]
    assert len(set(slots)) == 75
    # Every percentile_rank in [0, 100]
    for r in out:
        assert 0.0 <= r["percentile_rank"] <= 100.0


# --------------------------------------------------------------------------- #
# 15. upsert idempotency + NaN→None coercion
# --------------------------------------------------------------------------- #

def test_upsert_zones_converts_nan_and_idempotent():
    """Compute → upsert ×2 must produce identical row tuples; NaN coerced."""
    import math

    from price_action import persist as persist_mod
    from price_action.compute import compute_demand_supply_zones

    rows_data = [
        (110.0, 110.0,  99.0, 100.0),
        (100.0, 101.0,  98.0, 100.0),
        (100.0, 102.0,  99.0, 101.0),
        (101.0, 102.0, 100.0, 100.0),
        (100.0, 111.0,  99.0, 110.0),
        (110.0, 111.0, 109.0, 110.0),
    ]
    df = _ohlcv_df(rows_data)
    zones = compute_demand_supply_zones(df, lookback=200)
    assert len(zones) >= 1

    captured: list[list[tuple]] = []

    def fake_bulk_upsert(*, table, columns, rows, update_columns,
                        batch_size=1000):
        captured.append(list(rows))
        return len(rows)

    with patch.object(persist_mod, "bulk_upsert", side_effect=fake_bulk_upsert):
        persist_mod.upsert_demand_supply_zones("RELIANCE", "daily", zones)
        persist_mod.upsert_demand_supply_zones("RELIANCE", "daily", zones)

    assert len(captured) == 2
    rows1, rows2 = captured
    assert rows1 == rows2, "same input → identical row tuples on both calls"

    for row in rows1:
        for cell in row:
            if isinstance(cell, float):
                assert not math.isnan(cell), "NaN leaked into the SQL row tuple"


def test_upsert_handles_nan_in_input_dict():
    """Direct test of NaN→None coercion: a NaN inside an input row dict must
    become None in the persisted tuple, not float('nan')."""
    import math

    from price_action import persist as persist_mod

    captured: list[list[tuple]] = []

    def fake_bulk_upsert(*, table, columns, rows, update_columns,
                        batch_size=1000):
        captured.append(list(rows))
        return len(rows)

    fib_input = [{
        "direction": "UP",
        "swing_high": 110.0,
        "swing_low": 90.0,
        "swing_high_time": _dt.datetime(2024, 6, 1, 9, 15),
        "swing_low_time": _dt.datetime(2024, 5, 1, 9, 15),
        "level_236": 105.28,
        "level_382": 102.36,
        "level_500": 100.0,
        "level_618": float("nan"),  # explicit NaN — must become None
        "level_786": 84.28,
    }]

    with patch.object(persist_mod, "bulk_upsert", side_effect=fake_bulk_upsert):
        persist_mod.upsert_fibonacci_levels("RELIANCE", "daily", fib_input)

    assert len(captured) == 1
    persisted = captured[0][0]
    # All cells: no float('nan') survived.
    for cell in persisted:
        if isinstance(cell, float):
            assert not math.isnan(cell)
    # level_618 specifically must be None.
    assert None in persisted


# --------------------------------------------------------------------------- #
# 16. Runner filters out features whose valid_timeframes don't include the run tf
# --------------------------------------------------------------------------- #

def test_runner_features_subset_skips_invalid_timeframes():
    """At timeframe='5min', the 'gaps' feature must be filtered out (it's
    daily-only). 'candle_patterns' must run. fetch_log gets exactly one row."""
    from price_action import compute as compute_mod
    from price_action import runner as runner_mod

    df_5min = pd.DataFrame(
        {"open": [100.0] * 100, "high": [101.0] * 100, "low": [99.0] * 100,
         "close": [100.0] * 100, "volume": [1000] * 100},
        index=pd.date_range("2024-01-01 09:15", periods=100, freq="5min"),
    )

    compute_gaps_calls: list = []
    compute_candle_calls: list = []

    def fake_fetch_candles(sym, tf, limit=400):
        return df_5min

    def fake_compute_gaps(*a, **kw):
        compute_gaps_calls.append((a, kw))
        return []

    def fake_compute_candle_patterns(df, **kw):
        compute_candle_calls.append(kw)
        return []

    fetch_logs: list[dict] = []

    def fake_write_fetch_log(**kw):
        fetch_logs.append(kw)

    from contextlib import ExitStack

    from price_action import persist as persist_mod

    with ExitStack() as stack:
        stack.enter_context(patch.object(runner_mod, "fetch_candles",
                                         side_effect=fake_fetch_candles))
        stack.enter_context(patch.object(runner_mod, "write_fetch_log",
                                         side_effect=fake_write_fetch_log))
        stack.enter_context(patch.object(compute_mod, "compute_gaps",
                                         side_effect=fake_compute_gaps))
        stack.enter_context(patch.object(compute_mod, "compute_candle_patterns",
                                         side_effect=fake_compute_candle_patterns))
        # Mock persist so the runner never reaches MySQL.
        stack.enter_context(patch.object(persist_mod, "upsert_candle_patterns",
                                         return_value=0))
        stack.enter_context(patch.object(persist_mod, "prune_candle_patterns",
                                         return_value=0))
        rc = runner_mod.run(
            timeframe="5min",
            features=["gaps", "candle_patterns"],
            symbol="RELIANCE",
        )

    # 'gaps' valid_timeframes={'daily'} — filtered out at 5min, never invoked.
    assert compute_gaps_calls == []
    # 'candle_patterns' invoked exactly once for the one symbol.
    assert len(compute_candle_calls) == 1
    # Single fetch_log row, succeeded == 1 (one symbol, no failures).
    assert len(fetch_logs) == 1
    assert fetch_logs[0]["succeeded"] == 1
    assert fetch_logs[0]["attempted"] == 1
    assert fetch_logs[0]["failed"] == 0
    assert fetch_logs[0]["timeframe"] == "5min"
    assert fetch_logs[0]["job_type"] == "price_action"
    assert rc == 0


# --------------------------------------------------------------------------- #
# Incremental selection: price action must not depend on indicator freshness
# --------------------------------------------------------------------------- #

def test_runner_recent_uses_price_action_watermark_not_indicators():
    """Regression: cron_price_action_* runs after cron_indicators_*, which
    has already caught indicators up to the newest candle. Selecting on
    indicator freshness always returned [] and price action never ran.
    """
    from unittest.mock import patch as _patch

    from price_action import persist as _pa_persist
    from price_action import runner as _runner

    with _patch.object(_pa_persist, "due_symbols", return_value=["RELIANCE"]) as due:
        out = _runner._resolve_symbols("daily", only_symbol=None, recent=True)

    due.assert_called_once_with("daily")
    assert out == ["RELIANCE"]
    assert not hasattr(_runner, "recent_symbols"), \
        "runner must not import the indicator-based recent_symbols"


def test_due_symbols_sql_reads_trend_structure_watermark():
    from unittest.mock import patch as _patch

    from price_action import persist as _pa_persist

    captured = {}

    def fake_fetch_all(sql, params=None, dictionary=True):
        captured["sql"] = " ".join(sql.split())
        captured["params"] = params
        return [("INFY",), ("TCS",)]

    with _patch.object(_pa_persist, "fetch_all", side_effect=fake_fetch_all):
        out = _pa_persist.due_symbols("daily")

    assert out == ["INFY", "TCS"]
    assert "FROM trend_structure" in captured["sql"]
    assert "MAX(calculated_at)" in captured["sql"]
    assert "FROM indicators" not in captured["sql"]
    assert "FROM `candles_daily`" in captured["sql"]
    assert captured["params"] == ("daily",)


def test_due_symbols_rejects_unknown_timeframe():
    import pytest as _pytest

    from price_action import persist as _pa_persist

    with _pytest.raises(ValueError):
        _pa_persist.due_symbols("weekly")
