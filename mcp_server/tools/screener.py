"""screen_stocks — single-pass SQL with dynamically built JOIN/WHERE.

Joins are added only when the matching filter is present so the cost
scales with what the caller asks for. Window functions (MySQL 8+) are
used for "latest indicators per symbol" and "20-day rolling volume"
rather than per-symbol subqueries.
"""

from __future__ import annotations

from typing import Any

from db.connection import fetch_all
from mcp_server.helpers import DISCLAIMER, to_jsonable

MAX_RESULTS = 50
VALID_TRENDS = ("UPTREND", "DOWNTREND", "SIDEWAYS")
TIMEFRAME = "daily"


def _is_set(value: Any) -> bool:
    """A filter is 'active' if non-None and not the empty string / False."""
    if value is None or value is False:
        return False
    if isinstance(value, str) and not value.strip():
        return False
    return True


def screen_stocks(filters: dict | None = None) -> dict:
    if filters is not None and not isinstance(filters, dict):
        return {"error": "filters must be a dict", "disclaimer": DISCLAIMER}
    f = filters or {}

    rsi_min          = f.get("rsi_min")
    rsi_max          = f.get("rsi_max")
    adx_min          = f.get("adx_min")
    trend            = f.get("trend")
    near_demand_zone = bool(f.get("near_demand_zone"))
    pattern          = f.get("pattern")
    min_volume_ratio = f.get("min_volume_ratio")
    sector           = f.get("sector")

    raw_filter_map = {
        "rsi_min": rsi_min,
        "rsi_max": rsi_max,
        "adx_min": adx_min,
        "trend": trend,
        "near_demand_zone": near_demand_zone,
        "pattern": pattern,
        "min_volume_ratio": min_volume_ratio,
        "sector": sector,
    }
    active = {k: v for k, v in raw_filter_map.items() if _is_set(v)}
    if not active:
        return {"error": "At least one filter is required", "disclaimer": DISCLAIMER}

    if trend and str(trend).upper() not in VALID_TRENDS:
        return {
            "error": f"trend must be one of {list(VALID_TRENDS)}",
            "disclaimer": DISCLAIMER,
        }

    joins: list[str] = []
    wheres: list[str] = ["u.is_active = TRUE"]
    params: list = []
    select_extra: list[str] = ["ind.rsi_14", "ind.adx_14", "ind.macd_signal"]

    # Always: latest indicators row per symbol on the daily timeframe.
    joins.append(
        """
        JOIN (
            SELECT i.symbol, i.rsi_14, i.adx_14, i.macd_signal, i.macd, i.macd_hist
              FROM indicators i
             INNER JOIN (
                    SELECT symbol, MAX(candle_time) AS mt
                      FROM indicators
                     WHERE timeframe = 'daily'
                     GROUP BY symbol
             ) m ON i.symbol = m.symbol AND i.candle_time = m.mt
             WHERE i.timeframe = 'daily'
        ) ind ON ind.symbol = u.symbol
        """
    )

    if rsi_min is not None:
        wheres.append("ind.rsi_14 >= %s"); params.append(float(rsi_min))
    if rsi_max is not None:
        wheres.append("ind.rsi_14 <= %s"); params.append(float(rsi_max))
    if adx_min is not None:
        wheres.append("ind.adx_14 >= %s"); params.append(float(adx_min))

    # Cross-collation note: stock_universe.symbol and stock_universe.sector are
    # utf8mb4_unicode_ci, but trend_structure / demand_supply_zones /
    # candle_patterns are utf8mb4_0900_ai_ci. We force u.symbol's expression to
    # 0900_ai_ci on each cross-table JOIN so MySQL doesn't reject the implicit
    # mix; sector params get the inverse COLLATE for the same reason.
    trend_norm = None
    if trend:
        trend_norm = str(trend).upper()
        joins.append(
            "LEFT JOIN trend_structure ts "
            "ON ts.symbol = u.symbol COLLATE utf8mb4_0900_ai_ci "
            "AND ts.timeframe = 'daily'"
        )
        wheres.append("ts.structure = %s"); params.append(trend_norm)
        select_extra.append("ts.structure AS trend_structure")

    if sector:
        wheres.append("u.sector = %s COLLATE utf8mb4_unicode_ci"); params.append(sector)

    if near_demand_zone:
        joins.append(
            """
            JOIN (
                SELECT c.symbol, c.close AS last_price
                  FROM candles_5min c
                 INNER JOIN (
                        SELECT symbol, MAX(candle_time) AS mt
                          FROM candles_5min
                         GROUP BY symbol
                 ) cm ON c.symbol = cm.symbol AND c.candle_time = cm.mt
            ) lp ON lp.symbol = u.symbol
            JOIN demand_supply_zones dz
              ON dz.symbol = u.symbol COLLATE utf8mb4_0900_ai_ci
             AND dz.timeframe = 'daily'
             AND dz.zone_type = 'DEMAND'
             AND dz.status = 'ACTIVE'
             AND ABS(lp.last_price - dz.price_high) / NULLIF(lp.last_price, 0) <= 0.02
            """
        )
        select_extra.append("lp.last_price")

    pattern_norm = None
    if pattern:
        pattern_norm = str(pattern).upper()
        # Window-function correlated EXISTS — derived table cannot reference
        # outer u.symbol directly, but the outer EXISTS WHERE can.
        wheres.append(
            """
            EXISTS (
                SELECT 1 FROM (
                    SELECT symbol, candle_time, pattern_name,
                           ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY candle_time DESC) AS rn
                      FROM candle_patterns
                     WHERE timeframe = 'daily'
                ) cpr
                WHERE cpr.symbol = u.symbol COLLATE utf8mb4_0900_ai_ci
                  AND cpr.pattern_name = %s
                  AND cpr.rn <= 5
            )
            """
        )
        params.append(pattern_norm)

    if min_volume_ratio is not None:
        joins.append(
            """
            JOIN (
                SELECT symbol,
                       MAX(CASE WHEN rn = 1 THEN volume END) AS today_vol,
                       AVG(volume) AS avg20_vol
                  FROM (
                        SELECT symbol, volume,
                               ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY candle_date DESC) AS rn
                          FROM candles_daily
                  ) ranked
                 WHERE rn <= 20
                 GROUP BY symbol
            ) vr ON vr.symbol = u.symbol
            """
        )
        wheres.append("(vr.today_vol / NULLIF(vr.avg20_vol, 0)) >= %s")
        params.append(float(min_volume_ratio))
        select_extra.append("(vr.today_vol / NULLIF(vr.avg20_vol, 0)) AS vol_ratio")

    sql = (
        "SELECT u.symbol, u.sector, " + ", ".join(select_extra) + " "
        "FROM stock_universe u "
        + " ".join(joins) + " "
        "WHERE " + " AND ".join(wheres) + " "
        "ORDER BY u.symbol "
        "LIMIT %s"
    )
    params.append(MAX_RESULTS)

    rows = fetch_all(sql, tuple(params))

    matches: list[dict] = []
    for r in rows:
        reasons: list[str] = []
        if rsi_min is not None: reasons.append(f"rsi>={rsi_min}")
        if rsi_max is not None: reasons.append(f"rsi<={rsi_max}")
        if adx_min is not None: reasons.append(f"adx>={adx_min}")
        if trend_norm: reasons.append(f"trend={trend_norm}")
        if near_demand_zone: reasons.append("near_demand_zone(<=2%)")
        if pattern_norm: reasons.append(f"pattern={pattern_norm}(last5)")
        if min_volume_ratio is not None: reasons.append(f"vol_ratio>={min_volume_ratio}")
        if sector: reasons.append(f"sector={sector}")

        item = {
            "symbol": r["symbol"],
            "sector": r["sector"],
            "rsi_14": to_jsonable(r.get("rsi_14")),
            "adx_14": to_jsonable(r.get("adx_14")),
            "macd_signal": to_jsonable(r.get("macd_signal")),
            "matched": reasons,
        }
        if "trend_structure" in r:
            item["trend"] = r.get("trend_structure")
        if "vol_ratio" in r:
            item["vol_ratio"] = to_jsonable(r.get("vol_ratio"))
        if "last_price" in r:
            item["last_price"] = to_jsonable(r.get("last_price"))
        matches.append(item)

    return {
        "filters": active,
        "count": len(matches),
        "max_results": MAX_RESULTS,
        "matches": matches,
        "disclaimer": DISCLAIMER,
    }
