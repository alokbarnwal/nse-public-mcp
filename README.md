# nse-public-mcp

Public MCP server providing Indian stock-market analysis (Nifty 500) via yfinance.
Status: **Week 4 — 12 MCP tools live, deployed at stockmcp.alokbarnwal.com.**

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
mysql -u nse_writer -p nse_public < db/schema_indicators.sql
mysql -u nse_writer -p nse_public < db/schema_price_action.sql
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

### 8b. Bulk-compute indicators (long-running, use screen/tmux)

After the candle backfill completes, populate the `indicators` table for all 500 stocks across all 3 timeframes:

```bash
screen -S indicators
cd /home/ubuntu/nse-public-mcp
python3 -m indicators.runner --all
# Ctrl-A D to detach
```

Expected runtime: ~30–45 min. Idempotent — safe to re-run if interrupted.

### 8c. Bulk-compute price action (long-running, use screen/tmux)

After indicators are populated, compute price-action features (zones, S/R,
patterns, breakouts, fibs, gaps, volume profile) for all 500 stocks across
all 3 timeframes:

```bash
screen -S price_action
cd /home/ubuntu/nse-public-mcp
python3 -m price_action.runner --timeframe daily --all-features
python3 -m price_action.runner --timeframe 15min --all-features
python3 -m price_action.runner --timeframe 5min  --all-features
# Ctrl-A D to detach
```

Expected runtime: ~60–90 min total. Idempotent — safe to re-run if interrupted.

### 9. Install crontab

```bash
crontab -e
```

Add:

```cron
# nse-public-mcp candle updaters
*/5  9-15 * * 1-5 cd /home/ubuntu/nse-public-mcp && /home/ubuntu/nse-public-mcp/.venv/bin/python -m jobs.cron_5min  >> logs/cron_5min.log 2>&1
*/15 9-15 * * 1-5 cd /home/ubuntu/nse-public-mcp && /home/ubuntu/nse-public-mcp/.venv/bin/python -m jobs.cron_15min >> logs/cron_15min.log 2>&1
0    18   * * 1-5 cd /home/ubuntu/nse-public-mcp && /home/ubuntu/nse-public-mcp/.venv/bin/python -m jobs.cron_daily >> logs/cron_daily.log 2>&1

# nse-public-mcp indicator updaters (each runs after the matching candle fetch)
30       18   * * 1-5 cd /home/ubuntu/nse-public-mcp && /usr/bin/python3 -m jobs.cron_indicators_daily >> logs/indicators_daily.log 2>&1
20,35,50 9-15 * * 1-5 cd /home/ubuntu/nse-public-mcp && /usr/bin/python3 -m jobs.cron_indicators_15min >> logs/indicators_15min.log 2>&1
5        16   * * 1-5 cd /home/ubuntu/nse-public-mcp && /usr/bin/python3 -m jobs.cron_indicators_15min >> logs/indicators_15min.log 2>&1
2-57/5   9-15 * * 1-5 cd /home/ubuntu/nse-public-mcp && /usr/bin/python3 -m jobs.cron_indicators_5min  >> logs/indicators_5min.log 2>&1

# nse-public-mcp price-action updaters (each runs after the matching indicator cron)
35       18   * * 1-5 cd /home/ubuntu/nse-public-mcp && /usr/bin/python3 -m jobs.cron_price_action_daily  >> logs/price_action_daily.log 2>&1
25,55    9-15 * * 1-5 cd /home/ubuntu/nse-public-mcp && /usr/bin/python3 -m jobs.cron_price_action_15min >> logs/price_action_15min.log 2>&1
9-54/15  9-15 * * 1-5 cd /home/ubuntu/nse-public-mcp && /usr/bin/python3 -m jobs.cron_price_action_5min  >> logs/price_action_5min.log 2>&1
```

> Cron times are server-local. Verify the server is on IST (`timedatectl`) — if not, shift the hour ranges.
> The 5-min indicator cron is offset to `2-57/5` so it runs ~2 minutes after `cron_5min` and never reads stale candles.
> The price-action 5-min cron is offset to `9-54/15` (minutes 9, 24, 39, 54) so it runs ~2 minutes after each `cron_indicators_5min` slot.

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
config/        # settings, stock universe, holiday calendar
data/          # yfinance fetcher, backfill CLI, shared upsert helpers
db/            # schema and pooled connection
indicators/    # technical indicator compute, persist, runner
price_action/  # zones, patterns, levels, trends — Week 3
jobs/          # cron entrypoints (candles + indicators + price action, per timeframe)
tests/         # mocked unit tests
logs/          # gitignored runtime logs
```

## Operational notes

- **Be respectful to Yahoo Finance.** The fetcher sleeps 1–3 s between requests and retries with backoff. Don't reduce these.
- **Idempotent.** All inserts are `INSERT … ON DUPLICATE KEY UPDATE`. Replaying a cron tick or rerunning backfill is safe.
- **Holiday calendar** lives in `config/holidays.py`. Update it once a year when NSE publishes the next year's list.
- **Retention cleanup** runs at the end of `jobs/cron_daily.py`. Daily candles older than 5 y, 15min older than 2 y, 5min older than 6 mo are purged.

## Public Deployment

The MCP server is deployed at **https://stockmcp.alokbarnwal.com** — publicly accessible, read-only.

### DNS (manual — GoDaddy)

Add an **A record** in GoDaddy DNS for `alokbarnwal.com`:

| Type | Name | Value | TTL |
|------|------|-------|-----|
| A | stockmcp | 80.225.210.217 | 600 |

Verify propagation:

```bash
nslookup stockmcp.alokbarnwal.com
```

### SSL certificate (manual — after DNS propagates)

```bash
sudo certbot --nginx -d stockmcp.alokbarnwal.com
```

Certbot auto-renews via its systemd timer. Verify:

```bash
sudo certbot certificates
```

### Systemd service management

```bash
# Status
sudo systemctl status nse-public-mcp

# Restart
sudo systemctl restart nse-public-mcp

# View logs (last 100 lines, follow)
sudo journalctl -u nse-public-mcp -n 100 -f

# Disable/enable auto-start
sudo systemctl disable nse-public-mcp
sudo systemctl enable nse-public-mcp
```

### Rate limiting

Nginx enforces **20 requests/second per IP** with a burst of 40 (nodelay). Excess requests receive HTTP **429 Too Many Requests**.

### Troubleshooting

```bash
# MCP server logs
sudo journalctl -u nse-public-mcp --since "1 hour ago"

# Nginx error log
sudo tail -100 /var/log/nginx/error.log

# Nginx access log (filtered to stockmcp)
sudo grep stockmcp /var/log/nginx/access.log | tail -50

# Test locally (bypasses nginx)
curl http://localhost:8089/health

# Test OAuth discovery
curl http://localhost:8089/.well-known/oauth-protected-resource

# Reload nginx after config changes
sudo nginx -t && sudo systemctl reload nginx
```

### Claude.ai connector setup

1. Go to **Settings → Connectors → Add custom MCP connector**
2. Name: `NSE Public MCP`
3. URL: `https://stockmcp.alokbarnwal.com/mcp`

