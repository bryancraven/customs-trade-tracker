#!/usr/bin/env python3
"""
Backfill Taiwan per-country (Detailed mode) historical data.

Uses COUNTRY_TYPE_1 on the Taiwan portal to fetch per-destination-country
export values for each HS code and month. Stores rows as country=Taiwan-<CC>.

This is Selenium-based and slow (~2-3 min per month, ~60-90 min for 24 months).
"""
import argparse
import os
import sys
import time
from datetime import datetime
from typing import List, Tuple, Set

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from storage import get_storage
from utils import setup_logging, get_previous_month, get_data_period
from scrapers.taiwan_scraper import TaiwanCustomsScraper

logger = setup_logging('taiwan_backfill')

# Route scraper/storage log messages to the same log file so we see detail
import logging as _logging
_backfill_handler = None
for _h in logger.handlers:
    if hasattr(_h, 'baseFilename'):
        _backfill_handler = _h
        break
if _backfill_handler:
    for _name in ('scrapers.taiwan_scraper', 'scrapers.base_scraper', 'storage'):
        _sub = _logging.getLogger(_name)
        _sub.setLevel(_logging.INFO)
        _sub.addHandler(_backfill_handler)


def _parse_period(period_str: str) -> Tuple[int, int]:
    dt = datetime.strptime(period_str, "%Y-%m")
    return dt.year, dt.month


def _next_month(year: int, month: int) -> Tuple[int, int]:
    if month == 12:
        return year + 1, 1
    return year, month + 1


def _subtract_months(year: int, month: int, delta: int) -> Tuple[int, int]:
    total = year * 12 + (month - 1) - delta
    return total // 12, (total % 12) + 1


def _build_periods(
    start_period: str,
    end_period: str,
    months: int,
) -> List[Tuple[int, int]]:
    if end_period:
        end_year, end_month = _parse_period(end_period)
    else:
        end_year, end_month = get_previous_month()

    if start_period:
        start_year, start_month = _parse_period(start_period)
    else:
        window = max(months, 1) - 1
        start_year, start_month = _subtract_months(end_year, end_month, window)

    if (start_year, start_month) > (end_year, end_month):
        raise ValueError("Start period must be <= end period")

    periods: List[Tuple[int, int]] = []
    year, month = start_year, start_month
    while (year, month) <= (end_year, end_month):
        periods.append((year, month))
        year, month = _next_month(year, month)
    return periods


def _detect_completed_periods() -> Set[str]:
    """Detect periods that already have Taiwan-<CC> detail rows for all HS codes."""
    storage = get_storage()
    taiwan = storage.load_taiwan_data()
    if taiwan.empty:
        return set()

    detail = taiwan[taiwan['country'].astype(str).str.startswith('Taiwan-', na=False)].copy()
    if detail.empty:
        return set()

    required_hs = set(config.HS_CODES.keys())
    completed: Set[str] = set()
    for period, group in detail.groupby('data_period'):
        hs_present = set(group['hs_code'].dropna().astype(str).tolist())
        if required_hs.issubset(hs_present):
            completed.add(str(period))
    return completed


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill Taiwan per-country detail history")
    parser.add_argument("--months", type=int, default=24,
                        help="Window length ending at --end (default 24)")
    parser.add_argument("--start", type=str, help="Start period YYYY-MM (inclusive)")
    parser.add_argument("--end", type=str, help="End period YYYY-MM (inclusive)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print plan without scraping")
    parser.add_argument("--resume", action="store_true",
                        help="Skip periods already complete in customs_taiwan.csv")
    args = parser.parse_args()

    periods = _build_periods(args.start, args.end, args.months)
    if args.resume:
        completed = _detect_completed_periods()
        before = len(periods)
        periods = [p for p in periods if get_data_period(*p) not in completed]
        logger.info("Resume mode: skipped %d complete periods, remaining=%d",
                     before - len(periods), len(periods))

    if not periods:
        logger.info("No periods left to process.")
        return 0

    hs_count = len(config.HS_CODES)
    logger.info("Planned Taiwan detail backfill: %s -> %s (%d months)",
                get_data_period(*periods[0]), get_data_period(*periods[-1]), len(periods))
    logger.info("HS codes=%d, estimated queries=%d", hs_count, hs_count * len(periods))

    if args.dry_run:
        return 0

    empty_periods: List[str] = []
    failed_periods: List[str] = []
    saved_periods: List[str] = []
    stored_rows = 0
    storage = get_storage()

    # Selenium scraper — reuse driver across periods to avoid repeated startups
    with TaiwanCustomsScraper() as scraper:
        for idx, (year, month) in enumerate(periods, start=1):
            period = get_data_period(year, month)
            logger.info("Backfill %s (%d/%d)", period, idx, len(periods))
            try:
                df = scraper.fetch_all_hs_codes_detailed(year, month)
                if df is None or df.empty:
                    logger.warning("No Taiwan detail rows for %s", period)
                    empty_periods.append(period)
                    continue
                storage.append_data(taiwan_data=df)
                stored_rows += len(df)
                saved_periods.append(period)
                logger.info("Stored %d detail rows for %s", len(df), period)
            except Exception as exc:
                logger.error("Failed %s: %s", period, exc)
                failed_periods.append(period)
                # Re-initialize driver on failure to get a clean state
                try:
                    scraper._close_driver()
                    time.sleep(5)
                    scraper._init_driver()
                except Exception as re_exc:
                    logger.error("Driver re-init failed: %s", re_exc)
                    break

    logger.info("Backfill complete. Stored rows: %d", stored_rows)
    logger.info("Saved periods: %d", len(saved_periods))
    if saved_periods:
        logger.info("Saved range: %s -> %s", saved_periods[0], saved_periods[-1])
    logger.info("Periods with no rows: %d (%s)", len(empty_periods),
                ", ".join(empty_periods) if empty_periods else "none")
    logger.info("Failed periods: %d (%s)", len(failed_periods),
                ", ".join(failed_periods) if failed_periods else "none")

    return 0 if not failed_periods else 1


if __name__ == "__main__":
    raise SystemExit(main())
