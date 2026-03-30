# Customs Trade Tracker

Monthly automated tracker for **Taiwan** and **South Korea** customs export data, focused on semiconductor trade flows. Scrapes government portals, stores CSV history, generates charts, and emails professional HTML reports.

## Features

- **17 HS codes** covering processors, memory, substrates, equipment, networking, power delivery, and more
- **Dual-country coverage**: Taiwan Customs portal (Selenium) + Korea data.go.kr API
- **Automated polling** via systemd timer with smart deduplication (no duplicate emails)
- **Professional HTML reports** with inline charts, status pills, YoY/MoM change tracking
- **Per-country detail**: Taiwan and Korea exports broken down by destination country
- **Publication-aware scheduling**: polls during the window when new data is typically published
- **Staleness alerts**: notifies when data hasn't updated within expected timeframe
- **Historical backfill** scripts for both Taiwan and Korea
- **Chart data CSV exports** alongside reports for external analysis

## Architecture

```
main.py                      # Orchestration entry point
  -> config.py               # HS codes, URLs, settings, env var loading
  -> scrapers/
       taiwan_scraper.py     # Selenium scraper for Taiwan Customs portal
       korea_scraper.py      # data.go.kr API + Selenium fallback for Korea Customs
       base_scraper.py       # Abstract base class for all scrapers
       comtrade_scraper.py   # Optional UN Comtrade API scraper
  -> storage.py              # CSV append/merge with YoY/MoM calculations and dedup
  -> visualization.py        # Chart generation (matplotlib inline PNG)
  -> email_sender.py         # HTML report builder + SMTP delivery
  -> logging_config.py       # Structured logging with rotation
```

**Data flow**: Each scraper fetches raw export values → `storage.py` appends to CSV and computes YoY/MoM deltas → `visualization.py` generates inline charts → `email_sender.py` assembles and sends the HTML report.

## Quick Start

```bash
# Clone
git clone https://github.com/your-username/customs-trade-tracker.git
cd customs-trade-tracker

# Create virtual environment
python3 -m venv venv
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Install Chromium (required for Selenium scrapers)
# Ubuntu/Debian:
sudo apt-get install chromium chromium-driver
# macOS:
brew install --cask chromium

# Configure environment
cp .env.example .env
# Edit .env with your Gmail credentials, recipients, and Korea API key

# Verify setup (test mode limits recipients to TEST_EMAIL):
TEST_MODE=1 python main.py --year 2024 --month 10
```

A successful run prints per-HS-code results to the log and sends an HTML report email. If `TEST_MODE=1` is set, the report goes only to `TEST_EMAIL`.

## Configuration

All configuration is via environment variables (`.env` file or system env):

| Variable | Required | Default | Description |
|---|---|---|---|
| `GMAIL_ADDRESS` | Yes | — | Gmail address for sending reports |
| `GMAIL_APP_PASSWORD` | Yes | — | Gmail App Password (not regular password) |
| `EMAIL_RECIPIENTS` | Yes | — | Comma-separated recipient list |
| `KOREA_API_KEY` | Yes* | — | data.go.kr API key (*falls back to Selenium without it) |
| `KOREA_API_MODE` | No | `both` | `itemtrade`, `nitemtrade`, or `both` |
| `KOREA_API_COUNTRY_CODES` | No | 15 default countries | Comma-separated country codes for per-country data |
| `ENABLE_TAIWAN` | No | `true` | Enable Taiwan scraper |
| `ENABLE_KOREA` | No | `true` | Enable Korea scraper |
| `TAIWAN_SOURCE_MODE` | No | `portal_selenium` | `portal_selenium`, `auto`, or `portal_http` |
| `TEST_MODE` | No | `0` | Set to `1` to send report only to `TEST_EMAIL` |
| `TEST_EMAIL` | No | — | Override recipient in test mode |
| `LOG_DIR` | No | `./logs` | Log directory |
| — | — | — | **Tuning parameters (rarely need changing):** |
| `AUTO_PERIOD_FALLBACK_MONTHS` | No | `2` | Months to fall back when current-month data is unavailable |
| `KOREA_API_COUNTRY_CODE` | No | — | Override to a single country code for targeted runs |
| `KOREA_CANARY_HS_CODE` | No | `8542.31` | HS code used to verify Korea API connectivity before full run |
| `TAIWAN_SMOKE_HS_CODE` | No | `8542.31` | HS code used as smoke test on Taiwan portal before full run |
| `TAIWAN_RETRY_HS_CODES` | No | `2` | Retry attempts per HS code on Taiwan portal errors |
| `TAIWAN_FAIL_FAST_THRESHOLD` | No | `4` | Consecutive failures before aborting Taiwan scrape (0 = never) |
| `TAIWAN_DEBUG_KEEP_RUNS` | No | `20` | Number of Selenium screenshot sets to retain for debugging |

### Korea API Key

Register at [data.go.kr](https://www.data.go.kr/data/15083458/openapi.do) and request access to the Korea Customs itemtrade/nitemtrade API. Without a key, the scraper falls back to Selenium on the Unipass portal (slower and less reliable).

## Systemd Setup

For automated scheduled runs, use the provided service and timer:

```bash
# Install service and timer (script handles the copy and daemon-reload):
sudo bash install_systemd.sh

# Store credentials in system env file (do not commit this file):
sudo cp .env /etc/customs-tracker.env
sudo chmod 600 /etc/customs-tracker.env
# Verify EnvironmentFile=/etc/customs-tracker.env is in the [Service] section of customs-tracker.service

# Check timer status
sudo systemctl status customs-tracker.timer

# Run manually
sudo systemctl start customs-tracker.service

# View logs
journalctl -u customs-tracker -f
```

Before running `install_systemd.sh`, open the service file and verify the `WorkingDirectory` and `ExecStart` paths match your install location.

The timer polls on a publication-aware schedule:
- Day 1: twice (catch Korea provisional data)
- Days 2-15: every 6 hours (provisional to confirmed window)
- Day 16: checkpoint at 09:00
- Days 17-20: daily at 09:00 (catch delayed confirmations)

## Data Sources

### Taiwan
- **Portal**: [portal.sw.nat.gov.tw/APGA/GA30E](https://portal.sw.nat.gov.tw/APGA/GA30E)
- Selenium-based scraper with in-session captcha handling
- Returns USD values from portal field `Value(USD$ 1,000)`
- Per-country detail via "Detailed" mode

### South Korea
- **API**: [data.go.kr](https://data.go.kr) Itemtrade and Nitemtrade endpoints
- Selenium fallback via [unipass.customs.go.kr](https://unipass.customs.go.kr)
- Supports `itemtrade` (HS totals), `nitemtrade` (HS + country), or `both` modes

## CSV Schema

All data is stored in `data/customs_taiwan.csv`, `data/customs_korea.csv`, and `data/customs_combined.csv`:

| Column | Description |
|---|---|
| `scrape_date` | Date the data was fetched (YYYY-MM-DD) |
| `data_period` | Reporting period (YYYY-MM) |
| `country` | `Taiwan`, `Korea`, `Taiwan-US`, `Korea-CN`, etc. |
| `hs_code` | HS code (e.g., `8542.31`) |
| `hs_description` | Human-readable description |
| `export_value_usd` | Export value in thousands USD (USD $1,000 units for Taiwan) |
| `export_quantity` | Quantity exported |
| `quantity_unit` | Unit (e.g., KG, PCS) |
| `yoy_change_pct` | Year-over-year change % (null if prior year missing) |
| `mom_change_pct` | Month-over-month change % |

## Historical Backfill

```bash
# Korea API backfill (36 months)
python backfill_korea_history.py --months 36 --dry-run
python backfill_korea_history.py --months 36

# Resume interrupted backfill (skips completed periods)
python backfill_korea_history.py --months 36 --resume

# Taiwan detail backfill (Selenium, slower — expect ~2-3 min per period)
python backfill_taiwan_detail.py --months 24 --dry-run
python backfill_taiwan_detail.py --months 24
```

## Docker

```bash
# Build and run
docker compose up --build

# Or run directly
docker build -t customs-tracker .
docker run --env-file .env -v ./data:/app/data -v ./logs:/app/logs customs-tracker
```

## Troubleshooting

**`selenium.common.exceptions.WebDriverException: chrome not reachable`**
Chromium must be installed: `sudo apt-get install chromium chromium-driver` (Linux) or `brew install --cask chromium` (macOS). The scraper runs headless; no display is needed on Linux.

**Korea API returns empty results**
Check that `KOREA_API_KEY` is set and the key has been approved for itemtrade/nitemtrade access (approval can take 1-3 days after registration). Run with `KOREA_API_COUNTRY_CODE=US` as a quick targeted test.

**Reports send successfully but show no data / all zeros**
The canary/smoke tests run first — check logs for `canary HS code` or `smoke test` messages. If those fail, the main scrape is skipped. Increase verbosity in `logging_config.py` or run with `TEST_MODE=1` and check the `logs/` directory.

**Email not sending**
Verify `GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD` are set. Gmail App Password is required (not your regular password) — generate one at myaccount.google.com/apppasswords. Check that SMTP is not blocked by a firewall on port 587.

**`data/` directory not created**
The `data/` directory is created automatically on first run. If you see permission errors, check that the user running the process has write access to the repo directory.

**Systemd service fails to start**
Check `journalctl -u customs-tracker -e`. Common causes: `WorkingDirectory` doesn't exist, `EnvironmentFile` not found, or wrong Python path. Make sure `install_systemd.sh` has been run and paths in the service file match your install location.

## License

MIT
