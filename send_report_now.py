#!/usr/bin/env python3
"""
Send the customs report email using existing historical data (no scraping).

Loads data from CSVs, generates charts, sends email to specified recipients.
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config
from utils import setup_logging
from storage import get_storage
from visualization import generate_all_charts, export_chart_data_csvs
from email_sender import send_report_email

logger = setup_logging('customs_send')


def main():
    config.validate()
    storage = get_storage()

    # Load all historical data
    taiwan_all = storage.load_taiwan_data()
    korea_all = storage.load_korea_data()

    taiwan_agg = taiwan_all[taiwan_all['country'] == 'Taiwan'].copy()
    korea_agg = korea_all[korea_all['country'] == 'Korea'].copy()

    if taiwan_agg.empty and korea_agg.empty:
        logger.error("No data available")
        return 1

    # Determine period
    tw_latest = sorted(taiwan_agg['data_period'].unique())[-1] if not taiwan_agg.empty else None
    kr_latest = sorted(korea_agg['data_period'].unique())[-1] if not korea_agg.empty else None
    period = max(filter(None, [tw_latest, kr_latest]))
    logger.info("Using period: %s", period)
    logger.info("Taiwan rows: %d aggregate, %d total", len(taiwan_agg), len(taiwan_all))
    logger.info("Korea rows: %d aggregate, %d total", len(korea_agg), len(korea_all))

    # Generate charts
    logger.info("Generating charts...")
    charts = generate_all_charts(
        taiwan_data=taiwan_agg,
        korea_data=korea_agg,
        period=period,
        korea_full_data=korea_all,
        taiwan_full_data=taiwan_all,
    )
    logger.info("Generated %d charts: %s", len(charts), list(charts.keys()))

    chart_exports = export_chart_data_csvs(
        taiwan_data=taiwan_agg,
        korea_data=korea_agg,
        period=period,
        korea_full_data=korea_all,
    )

    # Prepare attachments
    attachments = [
        config.TAIWAN_CSV,
        config.KOREA_CSV,
        config.COMBINED_CSV,
    ]
    attachments.extend(chart_exports)
    attachments = [f for f in attachments if os.path.exists(f)]

    # Recipients from command line or default
    recipients = sys.argv[1:] if len(sys.argv) > 1 else None

    logger.info("Sending to: %s", recipients or config.EMAIL_RECIPIENTS)
    send_report_email(
        taiwan_data=taiwan_agg,
        korea_data=korea_agg,
        korea_detail_data=korea_all,
        period=period,
        charts=charts,
        attachments=attachments,
        recipients=recipients,
        taiwan_full_data=taiwan_all,
    )
    logger.info("Email sent successfully")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
