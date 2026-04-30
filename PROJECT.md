# nse-public-mcp — Architecture

A public MCP server providing Indian stock-market analysis (Nifty 500) over yfinance.
12 read-only tools served via FastMCP at `https://stockmcp.alokbarnwal.com/mcp`.

## Components

### Data Ingestion Pipeline

```
                    ┌────────────────────────┐
                    │   yfinance (Yahoo)     │
                    └────────────┬───────────┘
                                 │
                ┌────────────────▼─────────────────┐
                │   data/fetcher.py                │
                │   - retry + exponential backoff  │
                │   - jittered delays (1–3s)       │
                │   - UA rotation                  │
                │   - DataFrame validation         │
                └────────────────┬─────────────────┘
                                 │
        ┌────────────────────────┼────────────────────────┐
        │                        │                        │
┌───────▼────────┐     ┌─────────▼────────┐     ┌─────────▼────────┐
│ data/backfill  │     │ jobs/cron_5min   │     │ jobs/cron_daily  │
│ (one-shot CLI) │     │ jobs/cron_15min  │     │ (EOD + cleanup)  │
└───────┬────────┘     └─────────┬────────┘     └─────────┬────────┘
        │                        │                        │
        └────────────────────────┼────────────────────────┘
                                 │
                        ┌────────▼─────────┐
                        │ db/connection.py │  (pooled, parameterized)
                        └────────┬─────────┘
                                 │
                        ┌────────▼──────────────┐
                        │  MySQL: nse_public    │
                        │  - stock_universe     │
                        │  - candles_daily/15m/5m│
                        │  - indicators         │
                        │  - price_action_*     │
                        │  - fetch_log          │
                        └───────────────────────┘
```

### MCP Serving Pipeline

```
┌──────────────────┐
│ Claude.ai / MCP  │
│ Client           │
└────────┬─────────┘
         │ HTTPS POST /mcp
┌────────▼─────────┐
│ nginx            │  rate limit 20r/s · conn limit 10
│ + fail2ban       │  auto-ban repeat abusers
└────────┬─────────┘
         │ proxy_pass :8089
┌────────▼─────────┐
│ FastMCP Server   │  12 tools · OAuth discovery stubs
└────────┬─────────┘
         │
┌────────▼─────────┐
│ mcp_server/tools │  quote · ohlc · indicators · levels
│                  │  zones · patterns · fibonacci · volume
│                  │  market · compare · screener
└────────┬─────────┘
         │ read-only SQL
┌────────▼─────────┐
│ MySQL: nse_public│
└──────────────────┘
```

## Retention policy

| Timeframe | Retention | Source limit (yfinance) |
|-----------|-----------|--------------------------|
| daily     | 5 years   | unlimited                |
| 15min     | 2 years   | 60 days per request — `backfill.py` chunks |
| 5min      | 6 months  | 60 days per request      |

Retention is enforced by `jobs/cron_daily.py` after EOD ingestion.

## IST market hours

- Pre-open: 09:00–09:15
- Continuous trading: 09:15–15:30
- Closing call: 15:40–16:00

Cron jobs gate on `09:15 ≤ now < 15:30 IST` AND `is_trading_day(date)`.

## Idempotency

Every candle table has a `UNIQUE KEY (symbol, candle_date|candle_time)`.
Inserts use `INSERT … ON DUPLICATE KEY UPDATE`, so re-running backfill
or replaying a cron tick is safe.

## Failure handling

- yfinance returns empty frame → treat as failure, retry up to 3 times with backoff
- MySQL transient error → caller logs and continues to next symbol
- `fetch_log` row written per cron run (success/failure counts, error summary)
- `backfill.py` writes failed symbols to `backfill_failures_<timeframe>.json` for resume

## Isolation from SwingTrader

This project shares NOTHING with `/home/ubuntu/swingtrader/` on the server:
- Separate DB (`nse_public`), separate user (`nse_writer`)
- Separate code path (`/home/ubuntu/nse-public-mcp/`)
- Separate cron entries
- Holiday list is copy-baked into `config/holidays.py` (no import)
