# Korea API Status (2026-02-27)

## Summary

As of February 27, 2026, Korea Customs API access is approved but not yet active.  
Approved usage window starts on **February 28, 2026**.

## Publication Timing Notes (Updated 2026-03-02)

From Korea Customs TradeData notice:
- Previous month **confirmed** trade statistics are published around **the 15th of each month**.
- Previous month **provisional** trade trend is published around **the 1st of each month**.
- Intra-month速報 trend is published around **the 11th and 21st**.

Operational impact:
- If a run is executed before confirmed data is posted, newest target month can return no rows.
- The tracker now supports automatic month fallback (`AUTO_PERIOD_FALLBACK_*`) to avoid hard failures.
- The systemd timer polls every 6 hours from the 2nd to the 15th and runs again on the 16th (confirmed window).
- Report emails are deduplicated by period+content fingerprint, so polling does not spam repeats.

Source (official):
- https://tradedata.go.kr/cts/hmpg/openETS0100211Q.do?blbrTpcd=10&ntarSrno=1428&menuId=ETS_MNK_50200000

Observed on TradeData home (2026-03-02 UTC):
- Confirmed period shown: `2026.01.01 ~ 01.31`
- Provisional press release shown for `2026-02` on `2026-03-01`
- https://tradedata.go.kr/cts/index.do

## Approved Endpoints

| API | Path | Purpose | Status |
|---|---|---|---|
| Porttrade | `/1220000/porttrade/getPorttradeList` | Port/airport totals | Approved (not HS-level) |
| Itemtrade | `/1220000/Itemtrade/getItemtradeList` | HS-level totals by item | Approved |
| Nitemtrade | `/1220000/nitemtrade/getNitemtradeList` | HS-level by item and country | Approved |

## Implementation Status In Code

- `KoreaCustomsScraper` now supports API modes:
  - `itemtrade`
  - `nitemtrade`
  - `both`
- In `both` mode:
  - `Itemtrade` is used as the primary value source for each HS code/month.
  - `Nitemtrade` is queried for configured country codes and logged as a cross-check.
  - If no country codes are configured, Nitemtrade is skipped and Itemtrade still runs.
- Storage behavior:
  - Aggregate Korea row is saved as `country = Korea`.
  - Per-country rows are saved as `country = Korea-<CC>` (example: `Korea-US`).
  - Reporting/charts use aggregate `Korea` rows to avoid double counting.
  - Email report also includes a partner-country table and stacked monthly time-series chart
    built from `Korea-<CC>` rows.
- `Porttrade` is explicitly blocked for HS-code fetches because it is not the correct granularity.

## Environment Variables

- `KOREA_API_KEY`: required
- `KOREA_API_MODE`: `itemtrade`, `nitemtrade`, or `both` (default: `both`)
- `KOREA_API_COUNTRY_CODES`: comma-separated country list for `nitemtrade`/`both`
  (recommended wider set: `US,CN,TW,JP,SG,MY,VN,HK,IN,DE,NL,TH,PH,ID,MX`)
- `KOREA_API_COUNTRY_CODE`: single fallback country code (used when list not provided)
- `KOREA_API_URL`: optional endpoint override for single-mode testing
- `AUTO_PERIOD_FALLBACK_ENABLED`: whether to step back to older months when no data
- `AUTO_PERIOD_FALLBACK_MONTHS`: number of additional months to try (default: `2`)

For scheduled service runs, set these in:
- `/etc/customs-tracker.env`

## Expected Behavior Before Activation Date

Before February 28, 2026, requests can return `401` or `403`.  
This is expected and does not indicate code failure.

## Retry Commands For February 28, 2026+

### 1) Combined mode (recommended)

```bash
cd /opt/customs-trade-tracker
export KOREA_API_KEY='YOUR_KEY'
export KOREA_API_MODE='both'
export KOREA_API_COUNTRY_CODES='US,CN,TW,JP,SG,MY,VN,HK,IN,DE,NL,TH,PH,ID,MX'
TEST_MODE=1 python main.py --year 2024 --month 10
```

### 2) Itemtrade-only

```bash
cd /opt/customs-trade-tracker
export KOREA_API_KEY='YOUR_KEY'
export KOREA_API_MODE='itemtrade'
TEST_MODE=1 python main.py --year 2024 --month 10
```

### 3) Nitemtrade-only (single country)

```bash
cd /opt/customs-trade-tracker
export KOREA_API_KEY='YOUR_KEY'
export KOREA_API_MODE='nitemtrade'
export KOREA_API_COUNTRY_CODE='US'
TEST_MODE=1 python main.py --year 2024 --month 10
```

### 4) Multi-year history backfill

```bash
cd /opt/customs-trade-tracker
python backfill_korea_history.py --months 36 --dry-run
python backfill_korea_history.py --months 36
```
