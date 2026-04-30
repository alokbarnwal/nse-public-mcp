"""get_demand_supply_zones — DBR/RBR/RBD/DBD bases split into demand vs supply.

Filters by ``status``: 'ACTIVE' (default), 'BROKEN', or 'ALL'. Zones are
returned sorted by ``price_low`` descending so a chart consumer can render
top-of-book first.
"""

from __future__ import annotations

from db.connection import fetch_all
from mcp_server.helpers import (
    DISCLAIMER,
    VALID_TIMEFRAMES,
    error_response,
    invalid_timeframe_response,
    normalize_symbol,
    symbol_exists,
    to_jsonable,
)


def get_demand_supply_zones(symbol: str, timeframe: str = "daily", status: str = "ACTIVE") -> dict:
    raw = symbol
    sym = normalize_symbol(symbol)
    if not sym or not symbol_exists(sym):
        return error_response(raw)
    if timeframe not in VALID_TIMEFRAMES:
        return invalid_timeframe_response(sym, timeframe)

    status_norm = (status or "").strip().upper() or "ACTIVE"

    base_sql = """SELECT zone_type, pattern, price_low, price_high, strength,
                         location, is_fresh, last_tested, status, created_at
                    FROM demand_supply_zones
                   WHERE symbol = %s AND timeframe = %s"""

    if status_norm == "ALL":
        rows = fetch_all(base_sql + " ORDER BY price_low DESC", (sym, timeframe))
    else:
        rows = fetch_all(
            base_sql + " AND status = %s ORDER BY price_low DESC",
            (sym, timeframe, status_norm),
        )

    if not rows:
        return {
            "symbol": sym,
            "timeframe": timeframe,
            "status_filter": status_norm,
            "data": [],
            "message": f"No demand/supply zones found for {sym}",
            "disclaimer": DISCLAIMER,
        }

    demand_zones: list[dict] = []
    supply_zones: list[dict] = []
    for r in rows:
        zone = {
            "pattern": r["pattern"],
            "price_low": to_jsonable(r["price_low"]),
            "price_high": to_jsonable(r["price_high"]),
            "strength": int(r["strength"]) if r["strength"] is not None else 0,
            "location": r["location"],
            "is_fresh": bool(r["is_fresh"]) if r["is_fresh"] is not None else False,
            "last_tested": to_jsonable(r["last_tested"]),
            "status": r["status"],
            "created_at": to_jsonable(r["created_at"]),
        }
        if r["zone_type"] == "DEMAND":
            demand_zones.append(zone)
        else:
            supply_zones.append(zone)

    return {
        "symbol": sym,
        "timeframe": timeframe,
        "status_filter": status_norm,
        "demand_zones": demand_zones,
        "supply_zones": supply_zones,
        "count": len(rows),
        "disclaimer": DISCLAIMER,
    }
