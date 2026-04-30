"""FastMCP server — Week 4A skeleton + Week 4B/4C tools.

Exposes 12 read-only tools and a /health endpoint over streamable-HTTP on
0.0.0.0:8089. Run with::

    python3 -m mcp_server.server

The tool implementations live in ``mcp_server.tools.*`` so they can be unit-
tested without the FastMCP runtime installed.
"""

from __future__ import annotations

import logging

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from mcp_server.tools.compare import compare_stocks as _compare_stocks
from mcp_server.tools.fibonacci import get_fibonacci_levels as _get_fibonacci_levels
from mcp_server.tools.indicators import get_technical_indicators as _get_technical_indicators
from mcp_server.tools.levels import get_support_resistance as _get_support_resistance
from mcp_server.tools.market import get_market_overview as _get_market_overview
from mcp_server.tools.ohlc import get_ohlc_data as _get_ohlc_data
from mcp_server.tools.patterns import (
    get_candlestick_patterns as _get_candlestick_patterns,
    get_chart_patterns as _get_chart_patterns,
)
from mcp_server.tools.quote import get_stock_quote as _get_stock_quote
from mcp_server.tools.screener import screen_stocks as _screen_stocks
from mcp_server.tools.volume import get_volume_analysis as _get_volume_analysis
from mcp_server.tools.zones import get_demand_supply_zones as _get_demand_supply_zones

logger = logging.getLogger(__name__)

HOST = "0.0.0.0"
PORT = 8089
BASE_URL = "https://stockmcp.alokbarnwal.com"

mcp = FastMCP(name="nse-public-mcp")


@mcp.tool
def get_stock_quote(symbol: str) -> dict:
    """Latest price snapshot for an NSE stock — last close, prev close, change %, day H/L, volume."""
    return _get_stock_quote(symbol)


@mcp.tool
def get_ohlc_data(symbol: str, timeframe: str = "daily", limit: int = 50) -> dict:
    """Recent OHLCV candles. timeframe in {daily, 15min, 5min}; limit capped at 500; newest first."""
    return _get_ohlc_data(symbol, timeframe, limit)


@mcp.tool
def get_technical_indicators(symbol: str, timeframe: str = "daily") -> dict:
    """Latest technical indicators (EMAs, SMAs, RSI, MACD, BB, ADX, Stoch, ATR, OBV, VWAP)."""
    return _get_technical_indicators(symbol, timeframe)


@mcp.tool
def get_support_resistance(symbol: str, timeframe: str = "daily") -> dict:
    """Pivot points + historical support/resistance levels, ordered by price desc."""
    return _get_support_resistance(symbol, timeframe)


@mcp.tool
def get_demand_supply_zones(symbol: str, timeframe: str = "daily", status: str = "ACTIVE") -> dict:
    """Demand/supply zones (DBR/RBR/RBD/DBD) split into demand_zones and supply_zones."""
    return _get_demand_supply_zones(symbol, timeframe, status)


@mcp.tool
def get_candlestick_patterns(symbol: str, timeframe: str = "daily", limit: int = 20) -> dict:
    """Recent single-bar candlestick patterns (HAMMER, DOJI, ENGULFING, ...) newest first."""
    return _get_candlestick_patterns(symbol, timeframe, limit)


@mcp.tool
def get_chart_patterns(symbol: str, timeframe: str = "daily", status: str = "ACTIVE") -> dict:
    """Multi-bar chart patterns (DOUBLE_TOP, HEAD_AND_SHOULDERS, ...). 'ACTIVE' = PENDING/CONFIRMED."""
    return _get_chart_patterns(symbol, timeframe, status)


@mcp.tool
def get_fibonacci_levels(symbol: str, timeframe: str = "daily") -> dict:
    """Latest fibonacci retracement swings (UP/DOWN) with 236/382/500/618/786 levels."""
    return _get_fibonacci_levels(symbol, timeframe)


@mcp.tool
def get_volume_analysis(symbol: str) -> dict:
    """Volume diagnostic: top 5min hotspots + peak slot + OBV 20-day trend + today/20-day volume ratio."""
    return _get_volume_analysis(symbol)


@mcp.tool
def get_market_overview() -> dict:
    """Market-wide snapshot: indices, top_gainers, top_losers, most_active, breadth."""
    return _get_market_overview()


@mcp.tool
def compare_stocks(symbols: list[str], timeframe: str = "daily") -> dict:
    """Side-by-side comparison of 2-5 symbols: quote, RSI/MACD/ADX, trend, 30d return, latest pattern."""
    return _compare_stocks(symbols, timeframe)


@mcp.tool
def screen_stocks(filters: dict) -> dict:
    """Filter the active universe. Keys: rsi_min, rsi_max, adx_min, trend, near_demand_zone, pattern, min_volume_ratio, sector. At least one required."""
    return _screen_stocks(filters)


@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok", "service": "nse-public-mcp"})


# ---------------------------------------------------------------------------
# OAuth discovery stubs — Claude.ai connector handshake
# No real auth enforced; /mcp is publicly accessible (read-only DB).
# ---------------------------------------------------------------------------

@mcp.custom_route("/.well-known/oauth-protected-resource", methods=["GET"])
async def oauth_protected_resource(_: Request) -> JSONResponse:
    return JSONResponse({
        "resource": BASE_URL,
        "bearer_methods_supported": ["query"],
    })


@mcp.custom_route("/.well-known/oauth-authorization-server", methods=["GET"])
async def oauth_authorization_server(_: Request) -> JSONResponse:
    return JSONResponse({
        "issuer": BASE_URL,
        "token_endpoint": f"{BASE_URL}/token",
        "response_types_supported": ["token"],
    })


@mcp.custom_route("/register", methods=["POST"])
async def register(_: Request) -> JSONResponse:
    return JSONResponse({
        "client_id": "nse-public-mcp-client",
        "token_endpoint": f"{BASE_URL}/token",
    })


@mcp.custom_route("/token", methods=["POST"])
async def token(_: Request) -> JSONResponse:
    return JSONResponse({
        "access_token": "public-readonly",
        "token_type": "bearer",
    })


def main() -> None:
    logger.info("Starting nse-public-mcp on %s:%s", HOST, PORT)
    mcp.run(transport="http", host=HOST, port=PORT)


if __name__ == "__main__":
    main()
