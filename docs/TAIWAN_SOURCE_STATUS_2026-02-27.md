# Taiwan Source Status (2026-02-27)

## Scope

Document the Taiwan data-source work completed on February 27, 2026, including implementation status, validation results, and next steps.

## Decision Summary

- Taiwan primary source is now the Taiwan Customs portal: `https://portal.sw.nat.gov.tw/APGA/GA30E`.
- This source currently requires no API key for our scraper workflow.
- `data.gov.tw` remains a secondary/future option and is not suitable as the primary HS-level monthly source for freshness.
- UN Comtrade remains optional, but not the preferred Taiwan source for freshest monthly HS-level data.

## Code Changes Completed

### 1) Taiwan scraper upgraded to GA30 flow with captcha/session handling

File: `scrapers/taiwan_scraper.py`

Key implementation points:
- Uses Selenium against `GA30E`.
- Programmatically sets query controls:
  - Export
  - Monthly report
  - Target year/month
  - Specific HS code (`goodsCodeValue`)
  - World partner
  - USD measure
  - Web preview mode
- Handles captcha in-session by calling portal captcha endpoints and submitting via page `check()` flow.
- Waits for either:
  - result rows: `#viewList tr.jqgrow`, or
  - system message: `#sysMsg`.
- Parses jqGrid headers/cells and extracts:
  - `Commodity Code`
  - `Value(USD$ 1,000)` -> converted to USD
  - optional quantity and unit

### 2) Scraper package wiring adjusted for Taiwan country-source default

File: `scrapers/__init__.py`

Key changes:
- Default exports:
  - `TaiwanCustomsScraper` from `taiwan_scraper.py`
  - `KoreaCustomsScraper` from `korea_scraper.py`
- Comtrade imports are now optional behind a `try/except`, so missing `comtradeapicall` does not break normal country-source imports.

### 3) Local environment hygiene

File: `.gitignore`

Key change:
- Added `.venv/` to ignore list.

## Validation Performed

Validation was run live from this repo on February 27, 2026.

### Single HS test

- Input: HS `8542.31`, period `2024-10`
- Result: `rows=1`
- Parsed value: `export_value_usd = 1,815,845,000.0`

### Multi-HS loop test (`fetch_all_hs_codes`, reduced set)

- Input HS set: `8542.31`, `8542.32`, period `2024-10`
- Result: `rows=2`
- Parsed values:
  - `8542.31` -> `1,815,845,000.0`
  - `8542.32` -> `2,047,734,000.0`

## Operational Notes

- No Taiwan API key is required for current portal scraping path.
- Runtime prerequisites:
  - `selenium`
  - `pandas`
  - `chromedriver` and Chromium/Chrome available at expected system path
- The environment used here required a local virtual environment due system-managed Python package policy (PEP 668 style restrictions).

## Known Risks / Fragility

- Portal captcha endpoints or behavior can change without notice.
- DOM selectors (IDs and grid structure) can change and break parsing.
- The approach relies on synchronous in-page JavaScript execution and current endpoint semantics.

## Resume Checklist

When resuming this work:

1. Confirm `scrapers/taiwan_scraper.py` still matches current GA30 page selectors.
2. Run a live smoke test for one HS code and one month.
3. Run a 2-code `fetch_all_hs_codes` spot check.
4. If failures appear, inspect:
   - captcha endpoints
   - `check()` flow
   - result grid selector/column labels

## Suggested Next Engineering Step

Implement a BOFT monthly CSV fallback path for Taiwan to reduce outage risk when portal UI/captcha behavior changes.

## Follow-up Ops Doc (2026-03-02)

For detached/resumable historical backfill operations and systemd run/monitor commands, see:

- `docs/TAIWAN_BACKFILL_RUNBOOK_2026-03-02.md`
