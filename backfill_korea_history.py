#!/usr/bin/env python3
"""
Backfill Korea monthly history from the Korea Customs API.

This script is intended for one-time or occasional historical pulls (multi-year),
separate from the scheduled monthly run.
"""
import argparse
import os
import sys
from datetime import datetime
from typing import List, Tuple, Set

import pandas as pd

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from storage import get_storage
from utils import setup_logging, get_previous_month, get_data_period
from scrapers import KoreaCustomsScraper

logger = setup_logging('korea_backfill')

# Public Data Portal limits from approved services
ITEMTRADE_DAILY_LIMIT = 10000
NITEMTRADE_DAILY_LIMIT = 10000


def _parse_period(period_str: str) -> Tuple[int, int]:
    """Parse YYYY-MM into (year, month)."""
    dt = datetime.strptime(period_str, "%Y-%m")
    return dt.year, dt.month


def _next_month(year: int, month: int) -> Tuple[int, int]:
    """Increment (year, month) by one month."""
    if month == 12:
        return year + 1, 1
    return year, month + 1


def _subtract_months(year: int, month: int, delta: int) -> Tuple[int, int]:
    """Subtract delta months from (year, month)."""
    total = year * 12 + (month - 1)
    total -= delta
    out_year = total // 12
    out_month = (total % 12) + 1
    return out_year, out_month


def _build_periods(
    start_period: str,
    end_period: str,
    months: int,
) -> List[Tuple[int, int]]:
    """Build inclusive month list as (year, month) tuples."""
    if end_period:
        end_year, end_month = _parse_period(end_period)
    else:
        end_year, end_month = get_previous_month()

    if start_period:
        start_year, start_month = _parse_period(start_period)
    else:
        # Include end month in the window.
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


def _estimate_calls(period_count: int) -> Tuple[int, int]:
    """Estimate itemtrade/nitemtrade calls for this run."""
    hs_count = len(config.HS_CODES)
    mode = (config.KOREA_API_MODE or "both").strip().lower()
    country_count = len(getattr(config, "KOREA_API_COUNTRY_CODES", []) or [])
    if country_count == 0 and config.KOREA_API_COUNTRY_CODE:
        country_count = 1

    if mode == "itemtrade":
        return hs_count * period_count, 0
    if mode == "nitemtrade":
        return 0, hs_count * period_count * max(country_count, 1)

    # both
    return hs_count * period_count, hs_count * period_count * max(country_count, 1)


def _detect_completed_periods() -> Set[str]:
    """
    Detect periods that already have a full aggregate Korea HS set in storage.

    A period is considered complete when `country=Korea` has all configured HS codes.
    """
    storage = get_storage()
    korea = storage.load_korea_data()
    if korea.empty:
        return set()

    aggregate = korea[korea['country'] == 'Korea'].copy()
    if aggregate.empty:
        return set()

    required_hs = set(config.HS_CODES.keys())
    completed: Set[str] = set()
    for period, group in aggregate.groupby('data_period'):
        hs_present = set(group['hs_code'].dropna().astype(str).tolist())
        if required_hs.issubset(hs_present):
            completed.add(str(period))
    return completed


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill Korea monthly customs history")
    parser.add_argument(
        "--months",
        type=int,
        default=36,
        help="Window length ending at --end (or previous month). Ignored when --start is set.",
    )
    parser.add_argument("--start", type=str, help="Start period YYYY-MM (inclusive).")
    parser.add_argument("--end", type=str, help="End period YYYY-MM (inclusive).")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print plan and call estimates without API calls.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Skip periods already complete in customs_korea.csv (country=Korea with all HS codes).",
    )
    args = parser.parse_args()

    if not config.KOREA_API_KEY:
        logger.error("KOREA_API_KEY is not configured. Set it in env or /etc/customs-tracker.env.")
        return 2

    periods = _build_periods(args.start, args.end, args.months)
    if args.resume:
        completed = _detect_completed_periods()
        before = len(periods)
        periods = [p for p in periods if get_data_period(*p) not in completed]
        logger.info(
            "Resume mode: skipped %d complete periods, remaining=%d",
            before - len(periods),
            len(periods),
        )

    if not periods:
        logger.info("No periods left to process.")
        return 0

    item_calls, nitem_calls = _estimate_calls(len(periods))
    logger.info(
        "Planned Korea backfill periods: %s -> %s (%d months)",
        get_data_period(*periods[0]),
        get_data_period(*periods[-1]),
        len(periods),
    )
    logger.info("Mode=%s HS=%d countries=%d", config.KOREA_API_MODE, len(config.HS_CODES), len(config.KOREA_API_COUNTRY_CODES))
    logger.info("Estimated API calls: itemtrade=%d, nitemtrade=%d", item_calls, nitem_calls)

    if item_calls > ITEMTRADE_DAILY_LIMIT:
        logger.warning("Estimated itemtrade calls exceed daily limit (%d).", ITEMTRADE_DAILY_LIMIT)
    if nitem_calls > NITEMTRADE_DAILY_LIMIT:
        logger.warning("Estimated nitemtrade calls exceed daily limit (%d).", NITEMTRADE_DAILY_LIMIT)

    if args.dry_run:
        return 0

    empty_periods: List[str] = []
    failed_periods: List[str] = []
    saved_periods: List[str] = []
    stored_rows = 0
    storage = get_storage()

    with KoreaCustomsScraper() as scraper:
        for idx, (year, month) in enumerate(periods, start=1):
            period = get_data_period(year, month)
            logger.info("Backfill %s (%d/%d)", period, idx, len(periods))
            try:
                df = scraper.fetch_all_hs_codes(year, month)
                if df is None or df.empty:
                    logger.warning("No Korea rows for %s", period)
                    empty_periods.append(period)
                    continue
                storage.append_data(korea_data=df)
                stored_rows += len(df)
                saved_periods.append(period)
                logger.info("Fetched and stored %d rows for %s", len(df), period)
            except Exception as exc:
                logger.error("Failed %s: %s", period, exc)
                failed_periods.append(period)

    if stored_rows == 0:
        logger.warning("No rows stored in this backfill run.")
        if failed_periods:
            logger.warning("Failed periods: %s", ", ".join(failed_periods))
            return 1
        return 0

    logger.info("Backfill complete. Stored rows: %d", stored_rows)
    logger.info("Saved periods: %d", len(saved_periods))
    if saved_periods:
        logger.info("Saved range: %s -> %s", saved_periods[0], saved_periods[-1])
    logger.info("Periods with no rows: %d", len(empty_periods))
    if empty_periods:
        logger.info("No-row periods: %s", ", ".join(empty_periods))
    logger.info("Failed periods: %d", len(failed_periods))
    if failed_periods:
        logger.info("Failed list: %s", ", ".join(failed_periods))

    return 0 if not failed_periods else 1


if __name__ == "__main__":
    raise SystemExit(main())
