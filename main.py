#!/usr/bin/env python3
"""
Taiwan & South Korea Customs Export Data Tracker

Main orchestration entry point. Runs monthly to:
1. Scrape export data from Taiwan and Korea customs portals
2. Store data in CSV files with delta detection
3. Generate visualizations
4. Send HTML email report with attachments
"""
import sys
import os
import traceback
import hashlib
import json
from datetime import datetime, timezone

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd

import config
from utils import setup_logging, get_previous_month, get_data_period, parse_data_period
from storage import get_storage
from scrapers import TaiwanCustomsScraper, KoreaCustomsScraper
from visualization import generate_all_charts, export_chart_data_csvs
from email_sender import send_report_email, send_failure_notification, send_status_notification

# Set up logging
logger = setup_logging('customs_tracker')


def _previous_month_pair(year: int, month: int) -> tuple:
    """Get previous month as (year, month)."""
    if month == 1:
        return year - 1, 12
    return year, month - 1


def _load_report_state() -> dict:
    """Load last sent report state from disk."""
    path = config.REPORT_STATE_JSON
    if not os.path.exists(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        logger.warning("Failed to read report state file %s: %s", path, e)
        return {}


def _save_report_state(state: dict) -> None:
    """Persist report send state atomically."""
    path = config.REPORT_STATE_JSON
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, 'w', encoding='utf-8') as f:
        json.dump(state, f, indent=2, sort_keys=True)
    os.replace(tmp_path, path)


def _period_rows_to_csv(df, period: str, include_detail_only: bool = False) -> str:
    """
    Convert rows for one period into deterministic CSV text for fingerprinting.
    """
    if df is None or df.empty:
        return ""

    period_rows = df[df['data_period'] == period].copy()
    if include_detail_only:
        period_rows = period_rows[
            period_rows['country'].astype(str).str.startswith('Korea-', na=False)
        ].copy()
    if period_rows.empty:
        return ""

    preferred_cols = [
        'data_period',
        'country',
        'hs_code',
        'hs_description',
        'export_value_usd',
        'export_quantity',
        'quantity_unit',
        'yoy_change_pct',
        'mom_change_pct',
    ]
    keep_cols = [c for c in preferred_cols if c in period_rows.columns]
    period_rows = period_rows[keep_cols]

    sort_cols = [c for c in ['country', 'hs_code', 'hs_description'] if c in period_rows.columns]
    if sort_cols:
        period_rows = period_rows.sort_values(sort_cols, kind='mergesort')

    return period_rows.to_csv(index=False, lineterminator='\n')


def _compute_report_fingerprint(
    period: str,
    taiwan_data,
    korea_data,
    korea_detail_data,
    taiwan_status: dict = None,
) -> str:
    """
    Compute digest for the period-level report content.
    """
    payload = {
        'period': period,
        'taiwan_csv': _period_rows_to_csv(taiwan_data, period=period),
        'korea_csv': _period_rows_to_csv(korea_data, period=period),
        'korea_detail_csv': _period_rows_to_csv(
            korea_detail_data,
            period=period,
            include_detail_only=True,
        ),
        'taiwan_status': {
            'status': (taiwan_status or {}).get('status'),
            'reason_code': (taiwan_status or {}).get('reason_code'),
            'reason_message': (taiwan_status or {}).get('reason_message'),
            'failed_hs_codes': sorted((taiwan_status or {}).get('failed_hs_codes', [])),
        },
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def _should_send_report(
    period: str,
    fingerprint: str,
    state: dict,
    force_send: bool = False,
) -> tuple:
    """
    Decide whether to send an email report to avoid duplicate sends.

    Returns:
        (should_send: bool, reason: str, reason_code: str)
    """
    if force_send:
        return True, "manual period override", "manual_override"

    last_period = state.get('last_sent_period')
    last_fingerprint = state.get('last_sent_fingerprint')

    if not last_period or not last_fingerprint:
        return True, "no previous sent-state found", "first_run"
    if last_period != period:
        return True, f"new period detected ({last_period} -> {period})", "new_period"
    if last_fingerprint != fingerprint:
        return True, f"data changed within same period ({period})", "data_revision"
    return False, f"period/data unchanged ({period})", "unchanged"


def _is_within_revision_window() -> bool:
    """
    Check if we're within the window where data revisions may occur
    (days 2-15 of the month, when provisional data gets confirmed).
    """
    return 2 <= datetime.now().day <= 15


def _check_data_staleness(period: str, report_state: dict) -> None:
    """
    Check if the best available period is stale (older than DATA_STALENESS_DAYS).
    Sends a one-time staleness alert email if the threshold is exceeded.
    """
    from datetime import timedelta

    year, month = parse_data_period(period)
    if month == 12:
        period_end = datetime(year + 1, 1, 1) - timedelta(days=1)
    else:
        period_end = datetime(year, month + 1, 1) - timedelta(days=1)

    age_days = (datetime.now() - period_end).days

    if age_days <= config.DATA_STALENESS_DAYS:
        if report_state.get('staleness_alert_sent_for'):
            report_state.pop('staleness_alert_sent_for', None)
            _save_report_state(report_state)
        return

    already_alerted = report_state.get('staleness_alert_sent_for')
    if already_alerted == period:
        logger.info(
            "Data staleness detected (%d days for %s) but alert already sent; skipping",
            age_days, period,
        )
        return

    logger.warning(
        "Data staleness alert: best period %s is %d days old (threshold=%d)",
        period, age_days, config.DATA_STALENESS_DAYS,
    )

    send_failure_notification(
        f"Customs data staleness warning:\n\n"
        f"Best available period: {period}\n"
        f"Data age: {age_days} days (threshold: {config.DATA_STALENESS_DAYS} days)\n\n"
        f"No newer data has been published by Taiwan or Korea customs. "
        f"This may indicate a publication delay or a scraper issue.\n\n"
        f"This alert will not repeat until newer data is detected."
    )

    report_state['staleness_alert_sent_for'] = period
    _save_report_state(report_state)


def _maybe_send_polling_heartbeat(
    period: str,
    target_period: str,
    report_state: dict,
) -> None:
    """
    Send a once-daily polling status email when no new data was found.
    """
    if not getattr(config, 'POLLING_HEARTBEAT_ENABLED', True):
        return

    today = datetime.now().strftime('%Y-%m-%d')
    if report_state.get('last_heartbeat_date') == today:
        logger.info("Polling heartbeat already sent today; skipping")
        return

    enabled = []
    if config.ENABLE_TAIWAN:
        enabled.append("Taiwan")
    if config.ENABLE_KOREA:
        enabled.append("Korea")

    send_status_notification(
        subject=f"Customs Tracker - Polling ({target_period} not yet available)",
        body_text=(
            f"Target period: {target_period}\n"
            f"Current best data: {period}\n"
            f"Enabled scrapers: {', '.join(enabled) or 'none'}\n\n"
            f"No new data found. Will continue polling.\n"
            f"You'll receive the full report when new data appears."
        ),
    )

    report_state['last_heartbeat_date'] = today
    _save_report_state(report_state)


def scrape_all_data(year: int, month: int) -> tuple:
    """
    Scrape export data from both Taiwan and Korea.

    Args:
        year: Year to scrape
        month: Month to scrape

    Returns:
        Tuple of (taiwan_df, korea_df, taiwan_status, taiwan_detail_df)
    """
    taiwan_data = None
    taiwan_detail_data = None
    korea_data = None
    taiwan_status = {
        'country': 'Taiwan',
        'data_period': get_data_period(year, month),
        'status': 'not_run',
        'reason_code': None,
        'reason_message': None,
        'failed_hs_codes': [],
        'failure_reasons': {},
    }

    if config.ENABLE_TAIWAN:
        # Scrape Taiwan (aggregate)
        logger.info(f"Starting Taiwan scrape for {year}-{month:02d}...")
        try:
            with TaiwanCustomsScraper() as scraper:
                taiwan_data = scraper.fetch_all_hs_codes(year, month)
                taiwan_status = scraper.get_run_status() or taiwan_status
                logger.info(f"Taiwan scrape complete: {len(taiwan_data)} records")
                logger.info(
                    "Taiwan status: %s reason=%s failed_hs=%s",
                    taiwan_status.get('status'),
                    taiwan_status.get('reason_code'),
                    len(taiwan_status.get('failed_hs_codes', [])),
                )
        except Exception as e:
            logger.error(f"Taiwan scrape failed: {e}")
            logger.error(traceback.format_exc())
            taiwan_status = {
                'country': 'Taiwan',
                'data_period': get_data_period(year, month),
                'status': 'failed',
                'reason_code': 'exception',
                'reason_message': str(e),
                'failed_hs_codes': list(config.HS_CODES.keys()),
                'failure_reasons': {'exception': 1},
            }

        # Scrape Taiwan per-country detail (Detailed mode)
        if getattr(config, 'ENABLE_TAIWAN_DETAIL', True) and taiwan_data is not None and not taiwan_data.empty:
            logger.info("Starting Taiwan per-country detail scrape...")
            try:
                with TaiwanCustomsScraper() as scraper:
                    taiwan_detail_data = scraper.fetch_all_hs_codes_detailed(year, month)
                    if taiwan_detail_data is not None and not taiwan_detail_data.empty:
                        logger.info(f"Taiwan detail scrape complete: {len(taiwan_detail_data)} country rows")
                    else:
                        logger.warning("Taiwan detail scrape returned no data")
            except Exception as e:
                logger.error(f"Taiwan detail scrape failed (non-fatal): {e}")
                logger.error(traceback.format_exc())
    else:
        logger.info("Taiwan scrape disabled (ENABLE_TAIWAN=0)")
        taiwan_status.update({'status': 'disabled', 'reason_code': 'disabled'})

    if config.ENABLE_KOREA:
        # Scrape Korea
        logger.info(f"Starting Korea scrape for {year}-{month:02d}...")
        try:
            with KoreaCustomsScraper() as scraper:
                korea_data = scraper.fetch_all_hs_codes(year, month)
                logger.info(f"Korea scrape complete: {len(korea_data)} records")
        except Exception as e:
            logger.error(f"Korea scrape failed: {e}")
            logger.error(traceback.format_exc())
    else:
        logger.info("Korea scrape disabled (ENABLE_KOREA=0)")

    return taiwan_data, korea_data, taiwan_status, taiwan_detail_data


def main(override_year: int = None, override_month: int = None):
    """Main entry point for the customs tracker."""
    logger.info("=" * 60)
    logger.info("Customs Export Data Tracker starting...")
    logger.info(f"TEST_MODE: {config.TEST_MODE}")
    logger.info(f"ENABLE_TAIWAN: {config.ENABLE_TAIWAN}")
    logger.info(f"ENABLE_KOREA: {config.ENABLE_KOREA}")
    logger.info("=" * 60)

    try:
        # Validate configuration
        config.validate()
        logger.info("Configuration validated")

        # Determine candidate periods
        # Default starts from previous month and can fallback to older months
        # to absorb publication lag.
        if override_year and override_month:
            candidate_periods = [(override_year, override_month)]
            logger.info(f"Using override period: {override_year}-{override_month:02d}")
        else:
            year, month = get_previous_month()
            candidate_periods = [(year, month)]
            if config.AUTO_PERIOD_FALLBACK_ENABLED and config.AUTO_PERIOD_FALLBACK_MONTHS > 0:
                y, m = year, month
                for _ in range(config.AUTO_PERIOD_FALLBACK_MONTHS):
                    y, m = _previous_month_pair(y, m)
                    candidate_periods.append((y, m))

        period = None
        taiwan_data = None
        korea_data = None
        taiwan_status = None
        taiwan_empty = True
        korea_empty = True
        report_state = _load_report_state()
        target_period = get_data_period(*candidate_periods[0])

        for idx, (year, month) in enumerate(candidate_periods, start=1):
            period = get_data_period(year, month)
            logger.info("Attempting data period %s (%d/%d)", period, idx, len(candidate_periods))

            # Skip redundant fallback re-scrape: if this is a fallback period
            # that we already sent a report for, and we're outside the revision
            # window, there's no point re-querying the API.
            if idx > 1:
                last_sent_period = report_state.get('last_sent_period')
                if last_sent_period == period and not _is_within_revision_window():
                    logger.info(
                        "Skipping redundant scrape for fallback period %s "
                        "(already sent, outside revision window)", period
                    )
                    continue

            taiwan_data, korea_data, taiwan_status, taiwan_detail_data = scrape_all_data(year, month)
            taiwan_empty = taiwan_data is None or taiwan_data.empty
            korea_empty = korea_data is None or korea_data.empty

            if not (taiwan_empty and korea_empty):
                logger.info("Using period %s (data found)", period)
                break

            if idx < len(candidate_periods):
                logger.warning("No data for period %s, trying previous month fallback...", period)

        if taiwan_empty and korea_empty:
            enabled = []
            if config.ENABLE_TAIWAN:
                enabled.append("Taiwan")
            if config.ENABLE_KOREA:
                enabled.append("Korea")
            enabled_label = ", ".join(enabled) if enabled else "none"
            error_msg = (
                f"No data returned from enabled scrapers ({enabled_label}) for candidate periods: "
                + ", ".join(get_data_period(y, m) for y, m in candidate_periods)
            )
            if override_year and override_month:
                logger.error(error_msg)
                send_failure_notification(error_msg)
                return 1
            logger.warning(error_msg)
            logger.warning("Exiting without failure due to publication lag fallback policy.")
            return 0

        # Store data
        storage = get_storage()
        logger.info("Storing data...")

        # Combine Taiwan aggregate + detail rows for storage
        import warnings as _w
        taiwan_for_storage = None
        if not taiwan_empty:
            if taiwan_detail_data is not None and not taiwan_detail_data.empty:
                with _w.catch_warnings():
                    _w.filterwarnings('ignore', category=FutureWarning, message='.*empty or all-NA.*')
                    taiwan_for_storage = pd.concat([taiwan_data, taiwan_detail_data], ignore_index=True)
                logger.info("Combined %d aggregate + %d detail Taiwan rows for storage",
                            len(taiwan_data), len(taiwan_detail_data))
            else:
                taiwan_for_storage = taiwan_data

        storage.append_data(
            taiwan_data=taiwan_for_storage,
            korea_data=korea_data if not korea_empty else None,
        )
        logger.info("Data stored successfully")

        # Check data staleness
        _check_data_staleness(period, report_state)

        # Load full historical data for charts
        taiwan_historical_all = storage.load_taiwan_data()
        taiwan_historical = taiwan_historical_all[taiwan_historical_all['country'] == 'Taiwan'].copy()
        if taiwan_historical.empty:
            taiwan_historical = taiwan_historical_all

        korea_historical_all = storage.load_korea_data()
        korea_historical = korea_historical_all[korea_historical_all['country'] == 'Korea'].copy()
        if korea_historical.empty:
            logger.warning(
                "No aggregate Korea rows found; using full Korea dataset for reporting "
                "(may include per-country detail rows)"
            )
            korea_historical = korea_historical_all
        else:
            detail_count = len(korea_historical_all) - len(korea_historical)
            if detail_count > 0:
                logger.info("Korea per-country detail rows present: %d", detail_count)

        force_send = bool(override_year and override_month)
        report_fingerprint = _compute_report_fingerprint(
            period=period,
            taiwan_data=taiwan_historical,
            korea_data=korea_historical,
            korea_detail_data=korea_historical_all,
            taiwan_status=taiwan_status or {},
        )
        should_send, send_reason, send_reason_code = _should_send_report(
            period=period,
            fingerprint=report_fingerprint,
            state=report_state,
            force_send=force_send,
        )
        logger.info("Report send decision: %s (%s)", "send" if should_send else "skip", send_reason)
        if not should_send:
            logger.info("Skipping email send; continuing polling mode.")
            _maybe_send_polling_heartbeat(period, target_period, report_state)
            return 0

        # Generate charts
        logger.info("Generating charts...")
        charts = generate_all_charts(
            taiwan_data=taiwan_historical,
            korea_data=korea_historical,
            period=period,
            korea_full_data=korea_historical_all,
            taiwan_full_data=taiwan_historical_all,
        )
        logger.info(f"Generated {len(charts)} charts")

        chart_data_exports = export_chart_data_csvs(
            taiwan_data=taiwan_historical,
            korea_data=korea_historical,
            period=period,
            korea_full_data=korea_historical_all,
        )
        logger.info("Exported %d chart-data CSV files", len(chart_data_exports))

        # Prepare attachments
        attachments = [
            config.TAIWAN_CSV,
            config.KOREA_CSV,
            config.COMBINED_CSV,
        ]
        attachments.extend(chart_data_exports)
        # Filter to existing files only
        attachments = [f for f in attachments if os.path.exists(f)]

        # Send report email
        logger.info("Sending report email...")
        send_report_email(
            taiwan_data=taiwan_historical,
            korea_data=korea_historical,
            korea_detail_data=korea_historical_all,
            period=period,
            charts=charts,
            attachments=attachments,
            taiwan_status=taiwan_status,
            send_reason_code=send_reason_code,
            taiwan_full_data=taiwan_historical_all,
        )
        logger.info("Report email sent successfully")

        new_state = {
            'last_sent_period': period,
            'last_sent_fingerprint': report_fingerprint,
            'last_sent_at_utc': datetime.now(timezone.utc).isoformat(),
            'send_reason': send_reason,
            'send_reason_code': send_reason_code,
        }
        # Preserve persistent tracking fields from existing state
        for key in ('staleness_alert_sent_for', 'last_heartbeat_date'):
            if report_state.get(key):
                new_state[key] = report_state[key]
        _save_report_state(new_state)
        logger.info("Updated report state file: %s", config.REPORT_STATE_JSON)

        logger.info("=" * 60)
        logger.info("Customs Export Data Tracker completed successfully")
        logger.info("=" * 60)
        return 0

    except Exception as e:
        logger.error(f"Fatal error: {e}")
        logger.error(traceback.format_exc())

        try:
            send_failure_notification(
                f"Fatal error in customs tracker:\n\n{traceback.format_exc()}"
            )
        except Exception as notify_error:
            logger.error(f"Failed to send failure notification: {notify_error}")

        return 1


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description='Customs Export Data Tracker')
    parser.add_argument('--year', type=int, help='Year to scrape (default: previous month)')
    parser.add_argument('--month', type=int, help='Month to scrape (default: previous month)')
    args = parser.parse_args()

    sys.exit(main(override_year=args.year, override_month=args.month))
