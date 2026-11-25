"""NSE Equity-segment trading holidays.

IMPORTANT — verification required before production:
    The dates below were curated from public knowledge and may drift for
    lunar/Hijri holidays. Before deploying, cross-check with the official list:
        https://www.nseindia.com/resources/exchange-communication-holidays
    Update this file once a year when NSE publishes the next year's calendar.

Functions:
    is_trading_day(d)       -> bool   (Mon–Fri AND not in NSE_HOLIDAYS)
    is_market_open(dt)      -> bool   (trading day AND 09:15 ≤ dt < 15:30 IST)
    next_trading_day(d)     -> date
    previous_trading_day(d) -> date
"""

from __future__ import annotations

import datetime as _dt
from typing import Iterable

import pytz

from config.settings import (
    IST,
    MARKET_CLOSE_HOUR,
    MARKET_CLOSE_MINUTE,
    MARKET_OPEN_HOUR,
    MARKET_OPEN_MINUTE,
)

# Verified from NSE 2025 holiday circular (already in the past as of writing).
NSE_HOLIDAYS_2025: dict[_dt.date, str] = {
    _dt.date(2025, 2, 26): "Mahashivratri",
    _dt.date(2025, 3, 14): "Holi",
    _dt.date(2025, 3, 31): "Id-Ul-Fitr (Ramzan Eid)",
    _dt.date(2025, 4, 10): "Shri Mahavir Jayanti",
    _dt.date(2025, 4, 14): "Dr. Baba Saheb Ambedkar Jayanti",
    _dt.date(2025, 4, 18): "Good Friday",
    _dt.date(2025, 5, 1):  "Maharashtra Day",
    _dt.date(2025, 8, 15): "Independence Day",
    _dt.date(2025, 8, 27): "Shri Ganesh Chaturthi",
    _dt.date(2025, 10, 2): "Mahatma Gandhi Jayanti / Dussehra",
    _dt.date(2025, 10, 21): "Diwali Laxmi Pujan",  # muhurat session in evening
    _dt.date(2025, 10, 22): "Diwali Balipratipada",
    _dt.date(2025, 11, 5): "Prakash Gurpurb Sri Guru Nanak Dev",
    _dt.date(2025, 12, 25): "Christmas",
}

# 2026 — VERIFY against official NSE circular before deploying.
# Lunar/Hijri-based dates marked with "[verify]".
NSE_HOLIDAYS_2026: dict[_dt.date, str] = {
    _dt.date(2026, 1, 26): "Republic Day",
    _dt.date(2026, 2, 17): "Mahashivratri [verify]",
    _dt.date(2026, 3, 4):  "Holi [verify]",
    _dt.date(2026, 3, 20): "Id-Ul-Fitr [verify]",
    _dt.date(2026, 4, 3):  "Good Friday",
    _dt.date(2026, 4, 14): "Dr. Baba Saheb Ambedkar Jayanti",
    _dt.date(2026, 5, 1):  "Maharashtra Day",
    _dt.date(2026, 5, 27): "Bakri Eid [verify]",
    # 2026-08-15 falls on Saturday — already a non-trading day.
    _dt.date(2026, 8, 26): "Shri Ganesh Chaturthi [verify]",
    _dt.date(2026, 10, 2): "Mahatma Gandhi Jayanti",
    _dt.date(2026, 10, 19): "Dussehra [verify]",
    # 2026-11-08 (Diwali) falls on Sunday — already non-trading.
    # NSE circular: Balipratipada is Tue 10 Nov 2026. 9 Nov was a full
    # trading session (NSE bhavcopy has a 9 Nov file, none for 10 Nov).
    _dt.date(2026, 11, 10): "Diwali Balipratipada",
    _dt.date(2026, 11, 24): "Prakash Gurpurb Sri Guru Nanak Dev",
    _dt.date(2026, 12, 25): "Christmas",
}

NSE_HOLIDAYS: dict[_dt.date, str] = {**NSE_HOLIDAYS_2025, **NSE_HOLIDAYS_2026}


def is_trading_day(d: _dt.date | _dt.datetime) -> bool:
    """True if ``d`` is a Mon–Fri AND not in the NSE holiday list."""
    if isinstance(d, _dt.datetime):
        d = d.date()
    if d.weekday() >= 5:  # Saturday=5, Sunday=6
        return False
    return d not in NSE_HOLIDAYS


def is_market_open(dt: _dt.datetime | None = None) -> bool:
    """True if ``dt`` (default: now) falls inside continuous-trading hours
    on a trading day, evaluated in IST."""
    if dt is None:
        dt = _dt.datetime.now(tz=IST)
    elif dt.tzinfo is None:
        dt = IST.localize(dt)
    else:
        dt = dt.astimezone(IST)

    if not is_trading_day(dt.date()):
        return False

    open_t = dt.replace(hour=MARKET_OPEN_HOUR, minute=MARKET_OPEN_MINUTE,
                        second=0, microsecond=0)
    close_t = dt.replace(hour=MARKET_CLOSE_HOUR, minute=MARKET_CLOSE_MINUTE,
                         second=0, microsecond=0)
    return open_t <= dt < close_t


def next_trading_day(d: _dt.date) -> _dt.date:
    nxt = d + _dt.timedelta(days=1)
    while not is_trading_day(nxt):
        nxt += _dt.timedelta(days=1)
    return nxt


def previous_trading_day(d: _dt.date) -> _dt.date:
    prv = d - _dt.timedelta(days=1)
    while not is_trading_day(prv):
        prv -= _dt.timedelta(days=1)
    return prv


def trading_days_between(start: _dt.date, end: _dt.date) -> Iterable[_dt.date]:
    """Yields each trading day in [start, end] inclusive."""
    cur = start
    while cur <= end:
        if is_trading_day(cur):
            yield cur
        cur += _dt.timedelta(days=1)
