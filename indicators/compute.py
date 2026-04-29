"""Pure-pandas indicator computation.

Takes an OHLCV DataFrame, returns the same DataFrame with indicator columns
appended. No DB, no IO. Library: ``pandas-ta-classic`` (community fork of
pandas-ta; the upstream 0.3.14b imports ``NaN`` from numpy which numpy 2
removed).

Schema columns produced (matching ``db/schema_indicators.sql``):
    ema_9, ema_21, ema_50, ema_200,
    sma_50, sma_200,
    rsi_14,
    macd, macd_signal, macd_hist,
    bb_upper, bb_middle, bb_lower,
    adx_14, di_plus, di_minus,
    stoch_k, stoch_d,
    atr_14,
    obv,
    vwap   (NaN for ``timeframe='daily'``; intraday-only, resets per day)
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pandas_ta_classic as ta

logger = logging.getLogger(__name__)


INDICATOR_COLUMNS = (
    "ema_9", "ema_21", "ema_50", "ema_200",
    "sma_50", "sma_200",
    "rsi_14",
    "macd", "macd_signal", "macd_hist",
    "bb_upper", "bb_middle", "bb_lower",
    "adx_14", "di_plus", "di_minus",
    "stoch_k", "stoch_d",
    "atr_14",
    "obv",
    "vwap",
)


def _pick(df: pd.DataFrame | None, prefix: str) -> pd.Series | None:
    """Return the first column whose name starts with ``prefix`` (case-insensitive).

    pandas-ta's column names embed parameters (e.g. ``BBL_20_2.0``,
    ``MACDh_12_26_9``) and the exact suffixes have shifted between versions —
    matching by prefix is the robust mapping.
    """
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return None
    pre = prefix.upper()
    for col in df.columns:
        if col.upper().startswith(pre):
            return df[col]
    return None


def _add_emas(out: pd.DataFrame, close: pd.Series) -> None:
    for length in (9, 21, 50, 200):
        out[f"ema_{length}"] = ta.ema(close, length=length)


def _add_smas(out: pd.DataFrame, close: pd.Series) -> None:
    for length in (50, 200):
        out[f"sma_{length}"] = ta.sma(close, length=length)


def _add_rsi(out: pd.DataFrame, close: pd.Series) -> None:
    out["rsi_14"] = ta.rsi(close, length=14)


def _add_macd(out: pd.DataFrame, close: pd.Series) -> None:
    macd_df = ta.macd(close, fast=12, slow=26, signal=9)
    out["macd"]        = _pick(macd_df, "MACD_")
    out["macd_hist"]   = _pick(macd_df, "MACDh")
    out["macd_signal"] = _pick(macd_df, "MACDs")


def _add_bbands(out: pd.DataFrame, close: pd.Series) -> None:
    bb_df = ta.bbands(close, length=20, std=2)
    out["bb_lower"]  = _pick(bb_df, "BBL")
    out["bb_middle"] = _pick(bb_df, "BBM")
    out["bb_upper"]  = _pick(bb_df, "BBU")


def _add_adx(out: pd.DataFrame, high: pd.Series, low: pd.Series, close: pd.Series) -> None:
    adx_df = ta.adx(high, low, close, length=14)
    out["adx_14"]   = _pick(adx_df, "ADX")
    out["di_plus"]  = _pick(adx_df, "DMP")
    out["di_minus"] = _pick(adx_df, "DMN")


def _add_stoch(out: pd.DataFrame, high: pd.Series, low: pd.Series, close: pd.Series) -> None:
    stoch_df = ta.stoch(high, low, close, k=14, d=3, smooth_k=3)
    out["stoch_k"] = _pick(stoch_df, "STOCHK")
    out["stoch_d"] = _pick(stoch_df, "STOCHD")


def _add_atr(out: pd.DataFrame, high: pd.Series, low: pd.Series, close: pd.Series) -> None:
    out["atr_14"] = ta.atr(high, low, close, length=14)


def _add_obv(out: pd.DataFrame, close: pd.Series, volume: pd.Series) -> None:
    out["obv"] = ta.obv(close, volume)


def _add_vwap(out: pd.DataFrame, high: pd.Series, low: pd.Series,
              close: pd.Series, volume: pd.Series) -> None:
    """Daily-resetting VWAP. pandas-ta's vwap is cumulative across the whole
    series and does not reset at trading-day boundary, so we roll our own.
    """
    typical = (high + low + close) / 3.0
    date_key = pd.Index(out.index).normalize()  # midnight of each row's day
    pv = typical * volume
    pv_cum = pv.groupby(date_key).cumsum()
    v_cum = volume.groupby(date_key).cumsum()
    # Avoid division by zero on all-zero-volume days; result is NaN there.
    with np.errstate(divide="ignore", invalid="ignore"):
        out["vwap"] = pv_cum / v_cum.replace(0, np.nan)


def compute_all_indicators(df: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """Append indicator columns to ``df``.

    Args:
        df: OHLCV DataFrame, columns ``[open, high, low, close, volume]``,
            naive DATETIME index, sorted ascending. Daily candles must be
            normalized to DATETIME-at-midnight before calling.
        timeframe: 'daily', '15min', or '5min'. Daily skips VWAP.

    Returns:
        New DataFrame (copy) with all schema indicator columns added.
        Columns missing from the input or unable to compute (e.g. SMA-200
        on a 30-row input) are filled with NaN.
    """
    if timeframe not in ("daily", "15min", "5min"):
        raise ValueError(f"unknown timeframe: {timeframe!r}")

    out = df.copy()

    # Pre-create indicator columns as NaN so callers always see a uniform shape,
    # even for short inputs that pandas-ta refuses to compute on.
    for col in INDICATOR_COLUMNS:
        if col not in out.columns:
            out[col] = np.nan

    if out.empty:
        return out

    close  = out["close"].astype(float)
    high   = out["high"].astype(float)
    low    = out["low"].astype(float)
    volume = out["volume"].astype(float)

    _add_emas(out, close)
    _add_smas(out, close)
    _add_rsi(out, close)
    _add_macd(out, close)
    _add_bbands(out, close)
    _add_adx(out, high, low, close)
    _add_stoch(out, high, low, close)
    _add_atr(out, high, low, close)
    _add_obv(out, close, volume)

    if timeframe != "daily":
        _add_vwap(out, high, low, close, volume)
    # Daily: vwap stays NaN (already pre-filled above).

    return out
