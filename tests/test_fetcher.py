"""Tests for the yfinance wrapper. yfinance is mocked — no network access."""

from __future__ import annotations

import datetime as _dt
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from data import fetcher
from data.fetcher import FetchError


def _sample_daily_df() -> pd.DataFrame:
    idx = pd.DatetimeIndex(pd.date_range("2025-01-01", periods=3, freq="D", tz="Asia/Kolkata"))
    return pd.DataFrame(
        {
            "Open":   [100.0, 101.0, 102.0],
            "High":   [102.0, 103.0, 104.0],
            "Low":    [99.0,  100.0, 101.0],
            "Close":  [101.0, 102.0, 103.0],
            "Volume": [1000,  1200,  1100],
        },
        index=idx,
    )


def _sample_with_nan_row() -> pd.DataFrame:
    df = _sample_daily_df()
    df.loc[df.index[1], "Close"] = float("nan")
    return df


def _sample_with_negative_price() -> pd.DataFrame:
    df = _sample_daily_df()
    df.loc[df.index[0], "Open"] = -1.0
    return df


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    """Skip sleep delays in tests."""
    monkeypatch.setattr(fetcher.time, "sleep", lambda *_: None)
    monkeypatch.setattr(fetcher, "_polite_sleep", lambda: None)


def test_fetch_daily_normalizes_columns_and_strips_tz():
    fake = MagicMock()
    fake.history.return_value = _sample_daily_df()
    with patch.object(fetcher, "_ticker", return_value=fake):
        df = fetcher.fetch_daily("RELIANCE.NS")
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert df.index.tz is None
    assert len(df) == 3


def test_fetch_daily_drops_nan_rows():
    fake = MagicMock()
    fake.history.return_value = _sample_with_nan_row()
    with patch.object(fetcher, "_ticker", return_value=fake):
        df = fetcher.fetch_daily("RELIANCE.NS")
    # Row with NaN close should be dropped, leaving 2 rows.
    assert len(df) == 2


def test_fetch_daily_drops_negative_prices():
    fake = MagicMock()
    fake.history.return_value = _sample_with_negative_price()
    with patch.object(fetcher, "_ticker", return_value=fake):
        df = fetcher.fetch_daily("RELIANCE.NS")
    assert (df["open"] > 0).all()


def test_fetch_daily_empty_frame_raises():
    fake = MagicMock()
    fake.history.return_value = pd.DataFrame()
    with patch.object(fetcher, "_ticker", return_value=fake):
        with pytest.raises(FetchError):
            fetcher.fetch_daily("BOGUS.NS")


def test_fetch_daily_retries_then_succeeds():
    fake = MagicMock()
    fake.history.side_effect = [pd.DataFrame(), pd.DataFrame(), _sample_daily_df()]
    with patch.object(fetcher, "_ticker", return_value=fake):
        df = fetcher.fetch_daily("RELIANCE.NS")
    assert len(df) == 3
    assert fake.history.call_count == 3


def test_fetch_daily_exhausts_retries():
    fake = MagicMock()
    fake.history.return_value = pd.DataFrame()
    with patch.object(fetcher, "_ticker", return_value=fake):
        with pytest.raises(FetchError):
            fetcher.fetch_daily("BOGUS.NS")
    assert fake.history.call_count == 3  # FETCH_RETRIES default


def test_fetch_intraday_passes_correct_dates():
    fake = MagicMock()
    fake.history.return_value = _sample_daily_df()
    with patch.object(fetcher, "_ticker", return_value=fake):
        fetcher.fetch_intraday(
            "RELIANCE.NS",
            interval="15m",
            start=_dt.date(2026, 1, 1),
            end=_dt.date(2026, 1, 31),
        )
    kwargs = fake.history.call_args.kwargs
    assert kwargs["interval"] == "15m"
    assert kwargs["start"] == "2026-01-01"
    # end is exclusive in yfinance, so we add +1 day.
    assert kwargs["end"] == "2026-02-01"
