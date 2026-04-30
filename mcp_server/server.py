"""FastMCP server skeleton — Week 4A.

Exposes 4 read-only tools and a /health endpoint over streamable-HTTP on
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

from mcp_server.tools.indicators import get_technical_indicators as _get_technical_indicators
from mcp_server.tools.levels import get_support_resistance as _get_support_resistance
from mcp_server.tools.ohlc import get_ohlc_data as _get_ohlc_data
from mcp_server.tools.quote import get_stock_quote as _get_stock_quote

logger = logging.getLogger(__name__)

HOST = "0.0.0.0"
PORT = 8089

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


@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok", "service": "nse-public-mcp"})


def main() -> None:
    logger.info("Starting nse-public-mcp on %s:%s", HOST, PORT)
    mcp.run(transport="http", host=HOST, port=PORT)


if __name__ == "__main__":
    main()
