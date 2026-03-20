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

# Configure environment
cp .env.example .env
# Edit .env with your Gmail credentials, recipients, and Korea API key

# Run (test mode)
TEST_MODE=1 python main.py

# Run for a specific period
TEST_MODE=1 python main.py --year 2024 --month 10
```

## Configuration

All configuration is via environment variables (`.env` file or system env):

| Variable | Required | Description |
|---|---|---|
| `GMAIL_ADDRESS` | Yes | Gmail address for sending reports |
| `GMAIL_APP_PASSWORD` | Yes | Gmail App Password (not regular password) |
| `EMAIL_RECIPIENTS` | Yes | Comma-separated recipient list |
| `KOREA_API_KEY` | Yes* | data.go.kr API key (*falls back to Selenium without it) |
| `KOREA_API_MODE` | No | `itemtrade`, `nitemtrade`, or `both` (default: `both`) |
| `KOREA_API_COUNTRY_CODES` | No | Comma-separated country codes for per-country data |
| `ENABLE_TAIWAN` | No | Enable Taiwan scraper (default: `true`) |
| `ENABLE_KOREA` | No | Enable Korea scraper (default: `true`) |
| `TEST_MODE` | No | Set to `1` to limit recipients |
| `TEST_EMAIL` | No | Override recipient in test mode |
| `TAIWAN_SOURCE_MODE` | No | `portal_selenium` (default), `auto`, `portal_http` |
| `LOG_DIR` | No | Log directory (default: `./logs`) |

## Architecture

```
main.py                      # Orchestration entry point
  -> scrapers/
       taiwan_scraper.py     # Selenium scraper for Taiwan Customs portal
       korea_scraper.py      # API + Selenium scraper for Korea Customs
       base_scraper.py       # Abstract base class
       comtrade_scraper.py   # Optional UN Comtrade API scraper
  -> storage.py              # CSV append/merge with YoY/MoM calculations
  -> visualization.py        # Chart generation (matplotlib)
  -> email_sender.py         # HTML email builder + SMTP delivery
  -> config.py               # HS codes, URLs, settings (reads from .env)
  -> logging_config.py       # Structured logging with rotation
```

## Systemd Setup

For automated scheduled runs:

```bash
# Install service and timer
sudo bash install_systemd.sh

# Configure credentials
sudo editor /etc/customs-tracker.env

# Check timer status
sudo systemctl status customs-tracker.timer

# Run manually
sudo systemctl start customs-tracker.service

# View logs
journalctl -u customs-tracker -f
```

The timer polls on a smart schedule:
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
| `scrape_date` | Date the data was fetched |
| `data_period` | YYYY-MM format period |
| `country` | `Taiwan`, `Korea`, `Taiwan-US`, `Korea-CN`, etc. |
| `hs_code` | HS code (e.g., `8542.31`) |
| `hs_description` | Human-readable description |
| `export_value_usd` | Export value in USD |
| `export_quantity` | Quantity exported |
| `quantity_unit` | Unit (e.g., KG, PCS) |
| `yoy_change_pct` | Year-over-year change % |
| `mom_change_pct` | Month-over-month change % |

## Historical Backfill

```bash
# Korea API backfill (36 months)
python backfill_korea_history.py --months 36 --dry-run
python backfill_korea_history.py --months 36

# Resume interrupted backfill (skips completed periods)
python backfill_korea_history.py --months 36 --resume

# Taiwan detail backfill (Selenium, slower)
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

## License

MIT
