"""Manage the NSE stock universe.

Universe DATA lives in ``config/_universe.py`` (the dict ``NIFTY_500``).
This file holds the **CLI** and helper functions, and is never overwritten
by ``--refresh``.

Workflow::

    python -m config.stocks --refresh        # rewrite config/_universe.py
                                             # with the latest 500 from NSE
    python -m config.stocks --load-to-db     # upsert universe -> stock_universe

Importers can keep doing ``from config.stocks import NIFTY_500`` —
the dict is re-exported from ``_universe``.
"""

from __future__ import annotations

import argparse
import csv
import io
import logging
import sys
from pathlib import Path

import requests

from config._universe import NIFTY_500, StockMeta
from config.settings import USER_AGENTS

# Re-export for backward compatibility.
__all__ = ["NIFTY_500", "StockMeta", "refresh_from_nse", "load_to_db"]

logger = logging.getLogger(__name__)

NIFTY_500_CSV_URL = "https://archives.nseindia.com/content/indices/ind_nifty500list.csv"
_UNIVERSE_PATH = Path(__file__).resolve().parent / "_universe.py"


def _validate_universe(universe: dict[str, StockMeta]) -> None:
    seen_yf = set()
    for sym, meta in universe.items():
        for key in ("yf_symbol", "sector", "name"):
            if not meta.get(key):
                raise ValueError(f"{sym}: missing field {key!r}")
        if meta["yf_symbol"] in seen_yf:
            raise ValueError(f"Duplicate yf_symbol {meta['yf_symbol']}")
        seen_yf.add(meta["yf_symbol"])


_validate_universe(NIFTY_500)


# ---------------------------------------------------------------------------
# refresh: fetch official list and rewrite config/_universe.py in place
# ---------------------------------------------------------------------------

def refresh_from_nse() -> dict[str, StockMeta]:
    """Fetches the official Nifty 500 list and returns a fresh dict.

    NSE archives don't include a per-stock sector column, so we keep sectors
    from the existing baked-in dict where the symbol matches; new symbols
    fall back to ``Industry`` from the CSV (NSE's coarse classification).
    """
    headers = {"User-Agent": USER_AGENTS[0], "Accept": "text/csv,*/*"}
    resp = requests.get(NIFTY_500_CSV_URL, headers=headers, timeout=30)
    resp.raise_for_status()

    reader = csv.DictReader(io.StringIO(resp.text))
    fresh: dict[str, StockMeta] = {}
    for row in reader:
        symbol = row.get("Symbol", "").strip()
        if not symbol:
            continue
        name = row.get("Company Name", "").strip()
        industry = row.get("Industry", "").strip() or "Other"
        sector = NIFTY_500.get(symbol, {}).get("sector") or industry
        fresh[symbol] = {
            "yf_symbol": f"{symbol}.NS",
            "sector": sector,
            "name": name,
        }
    if len(fresh) < 100:
        raise RuntimeError(f"NSE archives returned only {len(fresh)} rows; aborting")
    logger.info("Fetched %d stocks from NSE archives", len(fresh))
    return fresh


def _rewrite_universe_module(universe: dict[str, StockMeta]) -> None:
    """Overwrites ``config/_universe.py`` with the given dict.

    The CLI in ``config/stocks.py`` is unaffected.
    """
    lines = [
        '"""NSE stock universe — DATA ONLY.',
        "",
        "This file is rewritten in place by ``python -m config.stocks --refresh``.",
        "Do not add functions or imports beyond the dict and its TypedDict — the",
        "``--refresh`` writer regenerates the whole file and would clobber them.",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "from typing import TypedDict",
        "",
        "",
        "class StockMeta(TypedDict):",
        "    yf_symbol: str",
        "    sector: str",
        "    name: str",
        "",
        "",
        "NIFTY_500: dict[str, StockMeta] = {",
    ]
    for sym in sorted(universe):
        m = universe[sym]
        lines.append(
            f"    {sym!r}: {{'yf_symbol': {m['yf_symbol']!r}, "
            f"'sector': {m['sector']!r}, 'name': {m['name']!r}}},"
        )
    lines.append("}")
    _UNIVERSE_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info("Wrote %d entries to %s", len(universe), _UNIVERSE_PATH)


# ---------------------------------------------------------------------------
# load-to-db: upsert NIFTY_500 into the stock_universe table
# ---------------------------------------------------------------------------

def load_to_db(universe: dict[str, StockMeta] | None = None) -> int:
    """UPSERTs the universe into the ``stock_universe`` table."""
    from db.connection import bulk_upsert

    universe = universe if universe is not None else NIFTY_500
    rows = [
        (sym, m["yf_symbol"], m["name"], m["sector"], None, None, True)
        for sym, m in universe.items()
    ]
    n = bulk_upsert(
        table="stock_universe",
        columns=("symbol", "yf_symbol", "company_name", "sector",
                 "industry", "market_cap", "is_active"),
        rows=rows,
        update_columns=("yf_symbol", "company_name", "sector", "is_active"),
    )
    logger.info("Upserted %d stocks into stock_universe (rowcount=%d)", len(rows), n)
    return n


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _main() -> int:
    p = argparse.ArgumentParser(description="Manage the NSE stock universe")
    p.add_argument("--refresh", action="store_true",
                   help="Fetch the official Nifty 500 list from NSE archives "
                        "and rewrite config/_universe.py in place")
    p.add_argument("--load-to-db", action="store_true",
                   help="Upsert config/_universe.py:NIFTY_500 into the database")
    args = p.parse_args()

    if not (args.refresh or args.load_to_db):
        p.print_help()
        return 1

    if args.refresh:
        fresh = refresh_from_nse()
        _rewrite_universe_module(fresh)
        print(f"refresh: rewrote config/_universe.py with {len(fresh)} stocks")

    if args.load_to_db:
        # Reload the module so a same-process --refresh + --load-to-db sees
        # the freshly-written dict.
        import importlib

        from config import _universe as _uni
        importlib.reload(_uni)
        n = load_to_db(_uni.NIFTY_500)
        print(f"load-to-db: upserted {len(_uni.NIFTY_500)} rows "
              f"(server-reported rowcount={n})")

    return 0


if __name__ == "__main__":
    sys.exit(_main())
