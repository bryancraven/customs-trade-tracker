"""
UN Comtrade Data Scraper

Uses the UN Comtrade API to fetch export data for Taiwan and Korea.
This provides standardized, reliable data without CAPTCHA issues.

UN Comtrade country codes:
- Taiwan: 490 (officially "Other Asia, nes" due to UN status)
- Korea: 410
"""
import logging
import pandas as pd
from datetime import datetime
from typing import Optional, List
import time

import comtradeapicall

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
from utils import retry_with_backoff, rate_limit_delay, get_data_period
from scrapers.base_scraper import BaseCustomsScraper

logger = logging.getLogger(__name__)

# UN Comtrade country codes
COUNTRY_CODES = {
    "Taiwan": "490",  # "Other Asia, nes" - Taiwan's code in UN system
    "Korea": "410",   # Republic of Korea
}

# Note: Taiwan (490) only has annual data in UN Comtrade, not monthly
# Korea (410) has monthly data available
MONTHLY_DATA_AVAILABLE = {
    "Taiwan": False,  # Only annual data available
    "Korea": True,    # Monthly data available
}


class ComtradeScaper(BaseCustomsScraper):
    """
    Scraper using UN Comtrade API for both Taiwan and Korea.

    UN Comtrade provides:
    - Monthly trade data since 2000
    - HS code level detail (up to 6 digits)
    - Standardized USD values
    - Free API access (with rate limits)
    """

    def __init__(self, country: str):
        """
        Initialize the Comtrade scraper.

        Args:
            country: "Taiwan" or "Korea"
        """
        super().__init__(country=country)
        self.country_code = COUNTRY_CODES.get(country)

        if not self.country_code:
            raise ValueError(f"Unknown country: {country}. Must be 'Taiwan' or 'Korea'")

    def fetch_export_data(self, hs_code: str, year: int, month: int) -> pd.DataFrame:
        """
        Fetch export data for a specific HS code and period from UN Comtrade.

        Args:
            hs_code: The HS code (e.g., "8542.31")
            year: Year (e.g., 2024)
            month: Month (1-12)

        Returns:
            DataFrame with export data
        """
        return self._fetch_via_api(hs_code, year, month)

    def _fetch_via_selenium(self, hs_code: str, year: int, month: int) -> pd.DataFrame:
        """Not used for Comtrade - API only."""
        raise NotImplementedError("Comtrade uses API, not Selenium")

    @retry_with_backoff(max_attempts=3, base_delay=5)
    def _fetch_via_api(self, hs_code: str, year: int, month: int) -> pd.DataFrame:
        """
        Fetch data from UN Comtrade API.

        API Parameters:
        - typeCode: 'C' for commodities
        - freqCode: 'M' for monthly, 'A' for annual
        - clCode: 'HS' for Harmonized System
        - period: YYYYMM format for monthly, YYYY for annual
        - reporterCode: Country code
        - cmdCode: HS code (without dots)
        - flowCode: 'X' for exports
        """
        # Clean HS code - remove dots, use first 4-6 digits
        hs_clean = hs_code.replace('.', '')

        # UN Comtrade uses max 6-digit HS codes for queries
        if len(hs_clean) > 6:
            hs_clean = hs_clean[:6]

        # Check if monthly data is available for this country
        has_monthly = MONTHLY_DATA_AVAILABLE.get(self.country, True)

        if has_monthly:
            freq_code = 'M'
            period = f"{year}{month:02d}"
        else:
            # Use annual data for countries without monthly data (e.g., Taiwan)
            freq_code = 'A'
            period = str(year)
            self.logger.info(f"Note: {self.country} only has annual data in UN Comtrade")

        self.logger.info(f"Querying UN Comtrade: {self.country} HS {hs_clean} for {period} ({freq_code})")

        try:
            # Use the comtradeapicall library
            df = comtradeapicall.previewFinalData(
                typeCode='C',           # Commodities
                freqCode=freq_code,     # Monthly or Annual
                clCode='HS',            # Harmonized System
                period=period,
                reporterCode=self.country_code,
                cmdCode=hs_clean,
                flowCode='X',           # Exports
                partnerCode='0',        # World (all partners)
                partner2Code=None,
                customsCode=None,
                motCode=None,
            )

            if df is None or df.empty:
                self.logger.warning(f"No data returned for {self.country} HS {hs_code} {period}")
                return self._create_empty_dataframe()

            # Process the response into our standard format
            records = []
            for _, row in df.iterrows():
                # Get primary value (USD)
                export_value = row.get('primaryValue', row.get('fobvalue', 0))
                quantity = row.get('qty', row.get('netWgt', None))
                unit = row.get('qtyUnitAbbr', row.get('qtyUnit', 'KG'))

                record = self._create_record(
                    hs_code=hs_code,
                    year=year,
                    month=month,
                    export_value_usd=float(export_value) if export_value else None,
                    export_quantity=float(quantity) if quantity else None,
                    quantity_unit=str(unit) if unit else None,
                    yoy_change_pct=None,  # Calculated later by storage
                    mom_change_pct=None,
                )
                records.append(record)

            if not records:
                return self._create_empty_dataframe()

            return pd.DataFrame(records)

        except Exception as e:
            self.logger.error(f"UN Comtrade API error: {e}")
            raise

    def fetch_all_hs_codes(self, year: int, month: int) -> pd.DataFrame:
        """
        Fetch export data for all configured HS codes.

        Overrides base class to add Comtrade-specific rate limiting.
        UN Comtrade free tier has rate limits.
        """
        all_data = []
        errors = []

        for hs_code, description in config.HS_CODES.items():
            self.logger.info(f"Fetching {self.country} data for HS {hs_code}...")
            try:
                df = self.fetch_export_data(hs_code, year, month)
                if df is not None and not df.empty:
                    all_data.append(df)
                    self.logger.info(f"  -> Got {len(df)} records, value: ${df['export_value_usd'].sum():,.0f}")
                else:
                    self.logger.warning(f"  -> No data returned for HS {hs_code}")

                # UN Comtrade rate limiting - be respectful
                time.sleep(2)

            except Exception as e:
                self.logger.error(f"  -> Error fetching HS {hs_code}: {e}")
                errors.append((hs_code, str(e)))
                # Wait longer after errors
                time.sleep(5)

        if errors:
            self.logger.warning(f"Completed with {len(errors)} errors: {errors}")

        if not all_data:
            return self._create_empty_dataframe()

        return pd.concat(all_data, ignore_index=True)


class TaiwanComtradeScraper(ComtradeScaper):
    """Taiwan scraper using UN Comtrade."""

    def __init__(self):
        super().__init__(country="Taiwan")


class KoreaComtradeScraper(ComtradeScaper):
    """Korea scraper using UN Comtrade."""

    def __init__(self):
        super().__init__(country="Korea")
