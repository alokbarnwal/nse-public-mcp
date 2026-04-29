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
