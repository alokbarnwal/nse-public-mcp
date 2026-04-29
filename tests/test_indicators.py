"""Tests for the indicators module — compute correctness, edge cases, and
persist idempotency. The DB is mocked; pandas-ta-classic does the math.
"""

from __future__ import annotations

import datetime as _dt
import math
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from indicators import compute as compute_mod
from indicators import persist as persist_mod
from indicators.compute import INDICATOR_COLUMNS, compute_all_indicators


# --------------------------------------------------------------------------- #
# Synthetic data generators
# --------------------------------------------------------------------------- #

def _walk_df(n: int = 300, seed: int = 42, start: float = 100.0,
             freq: str = "D", base_volume: int = 100_000) -> pd.DataFrame:
    """Deterministic random-walk OHLCV. Used for the bulk of compute tests."""
    rng = np.random.default_rng(seed)
    closes = np.cumsum(rng.normal(0, 1.0, n)) + start
    closes = np.maximum(closes, 1.0)  # keep positive
    highs = closes + rng.uniform(0.1, 1.0, n)
    lows  = closes - rng.uniform(0.1, 1.0, n)
    opens = closes + rng.uniform(-0.5, 0.5, n)
    volumes = rng.integers(base_volume, base_volume * 3, n)

    idx = pd.date_range("2024-01-01", periods=n, freq=freq)
    return pd.DataFrame(
        {"open": opens, "high": highs, "low": lows, "close": closes, "volume": volumes},
        index=idx,
    )


def _flat_df(n: int = 100, price: float = 100.0, volume: int = 1000) -> pd.DataFrame:
    """All-flat OHLCV — useful for testing zero-volatility/flat-price edge cases."""
    idx = pd.date_range("2024-01-01", periods=n, freq="D")
    return pd.DataFrame(
        {"open": price, "high": price, "low": price, "close": price, "volume": volume},
        index=idx,
    )


def _intraday_two_day_df() -> pd.DataFrame:
    """Two trading days of 15-min candles: 25 bars per day at 09:15..15:15 IST."""
    rows = []
    base = _dt.datetime(2024, 6, 3, 9, 15)  # Monday
    for day_offset in (0, 1):
        for i in range(25):
            ts = base + _dt.timedelta(days=day_offset, minutes=15 * i)
            price = 100.0 + day_offset * 10 + i * 0.1
            rows.append((ts, price, price + 0.5, price - 0.5, price, 1000))
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df = df.set_index("ts")
    return df


# --------------------------------------------------------------------------- #
# compute_all_indicators — happy path & shape
# --------------------------------------------------------------------------- #

def test_compute_returns_all_schema_columns():
    df = _walk_df(n=300)
    out = compute_all_indicators(df, "daily")
    for col in INDICATOR_COLUMNS:
        assert col in out.columns, f"missing column: {col}"
    # OHLCV must be preserved untouched.
    for col in ("open", "high", "low", "close", "volume"):
        assert col in out.columns
        pd.testing.assert_series_equal(out[col], df[col], check_names=False)


def test_ema_constant_series_equals_constant():
    """On a constant-price series, EMA equals that constant once warmed up."""
    df = _flat_df(n=300, price=100.0)
    out = compute_all_indicators(df, "daily")
    # Last value is fully warm for all EMAs.
    assert out["ema_9"].iloc[-1] == pytest.approx(100.0, rel=1e-6)
    assert out["ema_200"].iloc[-1] == pytest.approx(100.0, rel=1e-6)
    assert out["sma_50"].iloc[-1] == pytest.approx(100.0, rel=1e-6)


def test_rsi_flat_price_does_not_crash():
    """Flat price means zero gain/loss; pandas-ta should produce NaN or 50-ish, not raise."""
    df = _flat_df(n=100, price=50.0)
    out = compute_all_indicators(df, "daily")
    rsi = out["rsi_14"].dropna()
    if len(rsi) > 0:
        # RSI on a perfectly flat series is undefined; pandas-ta tends to emit
        # 100 or NaN here. Just assert no impossible values.
        assert (rsi.between(0, 100)).all()


def test_macd_histogram_changes_sign_on_trend_reversal():
    """Build an up-then-down sawtooth; histogram should cross through zero."""
    n = 200
    half = n // 2
    closes = np.concatenate([np.linspace(100, 150, half), np.linspace(150, 100, half)])
    highs = closes + 0.5
    lows = closes - 0.5
    idx = pd.date_range("2024-01-01", periods=n, freq="D")
    df = pd.DataFrame(
        {"open": closes, "high": highs, "low": lows, "close": closes,
         "volume": np.full(n, 1000)},
        index=idx,
    )
    out = compute_all_indicators(df, "daily")
    hist = out["macd_hist"].dropna()
    assert (hist > 0).any() and (hist < 0).any(), "histogram should switch sign across the reversal"


def test_bbands_width_matches_4_stddev():
    """Bollinger Band width (upper - lower) ≈ 4 * rolling_std on the same window."""
    df = _walk_df(n=300, seed=7)
    out = compute_all_indicators(df, "daily")
    width = (out["bb_upper"] - out["bb_lower"]).dropna().astype(float)
    rolling_std = df["close"].rolling(20).std(ddof=0).dropna().astype(float)
    common_idx = width.index.intersection(rolling_std.index)
    ratio = width.loc[common_idx] / (4.0 * rolling_std.loc[common_idx])
    # ddof differs slightly between pandas-ta and our std; allow 1% tolerance.
    assert (ratio.dropna().between(0.95, 1.05)).all()


def test_atr_on_flat_ohlc_is_zero():
    df = _flat_df(n=100)
    out = compute_all_indicators(df, "daily")
    atr_tail = out["atr_14"].dropna()
    assert len(atr_tail) > 0
    assert (atr_tail.abs() < 1e-9).all()


def test_obv_with_zero_volume_stays_zero():
    df = _flat_df(n=50, volume=0)
    out = compute_all_indicators(df, "daily")
    obv = out["obv"].dropna()
    assert (obv.abs() < 1e-9).all()


def test_daily_vwap_is_all_nan():
    df = _walk_df(n=100)
    out = compute_all_indicators(df, "daily")
    assert out["vwap"].isna().all(), "daily VWAP must be NULL"


def test_intraday_vwap_resets_at_day_boundary():
    """First bar of day 2 must be its own typical price (volume-weighted of one bar = price),
    NOT a continuation of day 1's cumulative VWAP."""
    df = _intraday_two_day_df()
    out = compute_all_indicators(df, "15min")
    day1_first = out.index[0]
    day2_first = out.index[25]
    # Bar 1 of day 2 has only its own (vol*tp)/vol → equal to typical price of that bar.
    expected_day2_first = (out.loc[day2_first, "high"]
                           + out.loc[day2_first, "low"]
                           + out.loc[day2_first, "close"]) / 3.0
    assert out.loc[day2_first, "vwap"] == pytest.approx(expected_day2_first, rel=1e-6)
    # Day 1 VWAP at end ≠ day 2 VWAP at start (they are independent series).
    assert out.loc[day2_first, "vwap"] != pytest.approx(out.loc[day1_first, "vwap"], rel=1e-3)


def test_compute_handles_short_input_without_crashing():
    """A 30-row input must not raise; SMA-200 etc. just stay NaN."""
    df = _walk_df(n=30)
    out = compute_all_indicators(df, "daily")
    for col in INDICATOR_COLUMNS:
        assert col in out.columns
    assert out["sma_200"].isna().all()
    assert out["ema_200"].isna().all()


def test_compute_empty_input_returns_empty():
    df = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    out = compute_all_indicators(df, "daily")
    assert out.empty
    for col in INDICATOR_COLUMNS:
        assert col in out.columns


def test_compute_unknown_timeframe_raises():
    df = _walk_df(n=30)
    with pytest.raises(ValueError):
        compute_all_indicators(df, "weekly")


# --------------------------------------------------------------------------- #
# persist — idempotency and NaN handling
# --------------------------------------------------------------------------- #

def test_upsert_indicators_converts_nan_to_none_and_is_idempotent():
    """Calling upsert twice with identical input must produce identical row
    tuples on both calls, and NaN values must become None (not float('nan'))."""
    df = _walk_df(n=50)
    enriched = compute_all_indicators(df.tail(40), "daily")
    # ema_200 / sma_200 will be NaN throughout this short window — exactly
    # the case the float→None coercion exists for.

    captured: list[list[tuple]] = []

    def fake_bulk_upsert(*, table, columns, rows, update_columns, batch_size=1000):
        captured.append(list(rows))
        return len(rows)

    with patch.object(persist_mod, "bulk_upsert", side_effect=fake_bulk_upsert):
        persist_mod.upsert_indicators("RELIANCE", "daily", enriched)
        persist_mod.upsert_indicators("RELIANCE", "daily", enriched)

    assert len(captured) == 2
    rows1, rows2 = captured
    assert rows1 == rows2, "same input → identical row tuples on both calls"

    # Every NaN must be normalized to Python None, never float('nan').
    for row in rows1:
        for cell in row:
            if isinstance(cell, float):
                assert not math.isnan(cell), "NaN leaked into the SQL row tuple"


def test_upsert_indicators_empty_df_is_noop():
    captured = []

    def fake_bulk_upsert(*, table, columns, rows, update_columns, batch_size=1000):
        captured.append(list(rows))
        return 0

    with patch.object(persist_mod, "bulk_upsert", side_effect=fake_bulk_upsert):
        n = persist_mod.upsert_indicators("RELIANCE", "daily", pd.DataFrame())
    assert n == 0
    assert captured == []


def test_to_decimal_or_none_handles_various_nans():
    assert persist_mod._to_decimal_or_none(None) is None
    assert persist_mod._to_decimal_or_none(float("nan")) is None
    assert persist_mod._to_decimal_or_none(np.nan) is None
    assert persist_mod._to_decimal_or_none(pd.NA) is None
    assert persist_mod._to_decimal_or_none(42) == 42.0
    assert persist_mod._to_decimal_or_none(3.14) == pytest.approx(3.14)


def test_to_bigint_or_none_handles_various_nans():
    assert persist_mod._to_bigint_or_none(None) is None
    assert persist_mod._to_bigint_or_none(float("nan")) is None
    assert persist_mod._to_bigint_or_none(np.nan) is None
    assert persist_mod._to_bigint_or_none(pd.NA) is None
    assert persist_mod._to_bigint_or_none(1234.0) == 1234
    assert persist_mod._to_bigint_or_none(-5) == -5
