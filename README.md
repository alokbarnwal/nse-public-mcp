# nse-public-mcp

Public MCP server providing Indian stock-market analysis (Nifty 500) via yfinance.
Status: **Week 1 — data layer only.** MCP server lands in Week 4.

## Local setup

```bash
git clone https://github.com/alokbarnwal/nse-public-mcp.git
cd nse-public-mcp
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                # then edit DB_PASSWORD etc.
```

Run tests:

```bash
python -m pytest tests/ -q
```

Smoke-test the fetcher (requires internet):

```bash
python -c "from data.fetcher import fetch_daily; print(fetch_daily('RELIANCE').tail())"
```

## Server deployment runbook (Oracle VM)

> Runs on `/home/ubuntu/nse-public-mcp/` — completely isolated from `/home/ubuntu/swingtrader/`.

### 1. Clone

```bash
cd /home/ubuntu
git clone https://github.com/alokbarnwal/nse-public-mcp.git
cd nse-public-mcp
```

### 2. Create database and user

```bash
sudo mysql <<'SQL'
CREATE DATABASE IF NOT EXISTS nse_public CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'nse_writer'@'localhost' IDENTIFIED BY 'CHANGE_ME_STRONG_PASSWORD';
GRANT ALL PRIVILEGES ON nse_public.* TO 'nse_writer'@'localhost';
FLUSH PRIVILEGES;
SQL
```

### 3. Apply schema

```bash
mysql -u nse_writer -p nse_public < db/schema.sql
```

### 4. Install dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 5. Configure environment

```bash
cp .env.example .env
chmod 600 .env
nano .env                 # set DB_PASSWORD to match step 2
```

### 6. (Optional) Refresh full Nifty 500 list

The repo ships with the top ~100 stocks hardcoded. To expand to all 500:

```bash
python -m config.stocks --refresh        # fetches NSE archives, rewrites config/stocks.py
```

### 7. Load stock universe into DB

```bash
python -m config.stocks --load-to-db
```

### 8. Backfill historical data (long-running, use screen/tmux)

```bash
screen -S backfill
source .venv/bin/activate
python -m data.backfill --all
# Ctrl-A D to detach. Reattach: screen -r backfill
```

Expected runtime:
- `daily 5y × 500`: ~30 min
- `15min 2y × 500`: ~2 h
- `5min 6mo × 500`: ~1 h

If anything fails, the failure list is written to `backfill_failures_<timeframe>.json`. Re-run:

```bash
python -m data.backfill --timeframe 15min --resume
```

### 9. Install crontab

```bash
crontab -e
```

Add:

```cron
# nse-public-mcp data updaters
*/5  9-15 * * 1-5 cd /home/ubuntu/nse-public-mcp && /home/ubuntu/nse-public-mcp/.venv/bin/python -m jobs.cron_5min  >> logs/cron_5min.log 2>&1
*/15 9-15 * * 1-5 cd /home/ubuntu/nse-public-mcp && /home/ubuntu/nse-public-mcp/.venv/bin/python -m jobs.cron_15min >> logs/cron_15min.log 2>&1
0    18   * * 1-5 cd /home/ubuntu/nse-public-mcp && /home/ubuntu/nse-public-mcp/.venv/bin/python -m jobs.cron_daily >> logs/cron_daily.log 2>&1
```

> Cron times are server-local. Verify the server is on IST (`timedatectl`) — if not, shift the hour ranges.

### 10. Verification

```bash
mysql -u nse_writer -p nse_public <<'SQL'
SELECT 'daily' AS tf, COUNT(*) AS n FROM candles_daily
UNION ALL SELECT '15min', COUNT(*) FROM candles_15min
UNION ALL SELECT '5min',  COUNT(*) FROM candles_5min;

-- Per-stock coverage on daily — flag any with < 1000 rows (~4 trading years)
SELECT symbol, COUNT(*) AS n
FROM candles_daily
GROUP BY symbol
HAVING n < 1000
ORDER BY n;

-- Latest data freshness
SELECT MIN(candle_date) AS earliest, MAX(candle_date) AS latest
FROM candles_daily;

-- Recent cron health
SELECT job_type, timeframe, symbols_success, symbols_failed, started_at, duration_seconds
FROM fetch_log
ORDER BY started_at DESC
LIMIT 20;
SQL
```

DB size on disk:

```bash
sudo du -sh /var/lib/mysql/nse_public/
```

## Layout

See [PROJECT.md](PROJECT.md) for architecture and data-flow diagram.

```
config/      # settings, stock universe, holiday calendar
data/        # yfinance fetcher, backfill CLI, shared upsert helpers
db/          # schema and pooled connection
jobs/        # cron entrypoints (5min, 15min, daily)
tests/       # mocked unit tests
logs/        # gitignored runtime logs
```

## Operational notes

- **Be respectful to Yahoo Finance.** The fetcher sleeps 1–3 s between requests and retries with backoff. Don't reduce these.
- **Idempotent.** All inserts are `INSERT … ON DUPLICATE KEY UPDATE`. Replaying a cron tick or rerunning backfill is safe.
- **Holiday calendar** lives in `config/holidays.py`. Update it once a year when NSE publishes the next year's list.
- **Retention cleanup** runs at the end of `jobs/cron_daily.py`. Daily candles older than 5 y, 15min older than 2 y, 5min older than 6 mo are purged.
