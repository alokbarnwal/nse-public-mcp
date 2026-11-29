"""Tests for the holiday calendar."""

from __future__ import annotations

import datetime as _dt

import pytz

from config.holidays import (
    NSE_HOLIDAYS,
    is_market_open,
    is_trading_day,
    next_trading_day,
    previous_trading_day,
    trading_days_between,
)


def test_known_holiday_is_not_trading_day():
    # 2026-01-26 is Republic Day, hardcoded.
    assert _dt.date(2026, 1, 26) in NSE_HOLIDAYS
    assert is_trading_day(_dt.date(2026, 1, 26)) is False


def test_weekend_is_not_trading_day():
    # 2026-04-25 is a Saturday.
    assert is_trading_day(_dt.date(2026, 4, 25)) is False
    # 2026-04-26 Sunday.
    assert is_trading_day(_dt.date(2026, 4, 26)) is False


def test_regular_weekday_is_trading_day():
    # 2026-04-28 is a Tuesday and not a holiday.
    assert is_trading_day(_dt.date(2026, 4, 28)) is True


def test_next_trading_day_skips_holiday():
    # Day before Republic Day (Sunday 2026-01-25) -> next trading day is 2026-01-27.
    assert next_trading_day(_dt.date(2026, 1, 25)) == _dt.date(2026, 1, 27)


def test_previous_trading_day_skips_weekend():
    # 2026-04-27 is Monday; prior trading day is Friday 2026-04-24.
    assert previous_trading_day(_dt.date(2026, 4, 27)) == _dt.date(2026, 4, 24)


def test_trading_days_between_excludes_weekends_and_holidays():
    # Range covers Republic Day (Mon 2026-01-26) plus surrounding week.
    days = list(trading_days_between(_dt.date(2026, 1, 23), _dt.date(2026, 1, 30)))
    assert _dt.date(2026, 1, 26) not in days
    assert _dt.date(2026, 1, 24) not in days  # Saturday
    assert _dt.date(2026, 1, 25) not in days  # Sunday
    assert _dt.date(2026, 1, 23) in days  # Friday
    assert _dt.date(2026, 1, 27) in days  # Tuesday after RD


def test_market_open_inside_hours():
    ist = pytz.timezone("Asia/Kolkata")
    # Tuesday 10:00 IST on a non-holiday -> open.
    dt = ist.localize(_dt.datetime(2026, 4, 28, 10, 0))
    assert is_market_open(dt) is True


def test_market_closed_before_open():
    ist = pytz.timezone("Asia/Kolkata")
    dt = ist.localize(_dt.datetime(2026, 4, 28, 9, 0))
    assert is_market_open(dt) is False


def test_market_closed_after_close():
    ist = pytz.timezone("Asia/Kolkata")
    dt = ist.localize(_dt.datetime(2026, 4, 28, 15, 30))
    assert is_market_open(dt) is False


def test_market_closed_on_holiday():
    ist = pytz.timezone("Asia/Kolkata")
    dt = ist.localize(_dt.datetime(2026, 1, 26, 11, 0))
    assert is_market_open(dt) is False


def test_2026_diwali_balipratipada_is_10_november():
    """NSE 2026 calendar: 10 Nov is the holiday. 9 Nov was a trading session."""
    import datetime as _d

    from config.holidays import is_trading_day

    assert is_trading_day(_d.date(2026, 11, 9))
    assert not is_trading_day(_d.date(2026, 11, 10))
    assert not is_trading_day(_d.date(2026, 11, 24))
