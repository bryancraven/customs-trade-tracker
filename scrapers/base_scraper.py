"""
Abstract base class for customs data scrapers.
"""
from abc import ABC, abstractmethod
from typing import Optional, Dict, List
from datetime import datetime
import logging
import pandas as pd

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
from utils import rate_limit_delay, get_data_period

logger = logging.getLogger(__name__)


class BaseCustomsScraper(ABC):
    """
    Abstract base class for customs data scrapers.

    Subclasses must implement:
        - fetch_export_data(hs_code, year, month)
        - _fetch_via_selenium(hs_code, year, month)
        - _fetch_via_api(hs_code, year, month) [optional, for future API support]
    """

    # Column names for the output DataFrame
    COLUMNS = [
        'scrape_date',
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

    def __init__(self, country: str):
        """
        Initialize the scraper.

        Args:
            country: Country name (e.g., "Taiwan" or "Korea")
        """
        self.country = country
        self.driver = None
        self._setup_logging()

    def _setup_logging(self):
        """Set up logging for this scraper instance."""
        self.logger = logging.getLogger(f"{__name__}.{self.country}")

    @abstractmethod
    def fetch_export_data(self, hs_code: str, year: int, month: int) -> pd.DataFrame:
        """
        Fetch export data for a specific HS code and period.

        Args:
            hs_code: The HS code to query (e.g., "8542.31")
            year: Year of the data period
            month: Month of the data period

        Returns:
            DataFrame with columns matching self.COLUMNS
        """
        pass

    @abstractmethod
    def _fetch_via_selenium(self, hs_code: str, year: int, month: int) -> pd.DataFrame:
        """
        Fetch data via Selenium web scraping.

        This is the primary method for both Taiwan and Korea.
        """
        pass

    def _fetch_via_api(self, hs_code: str, year: int, month: int) -> pd.DataFrame:
        """
        Fetch data via API (future hook).

        Default implementation raises NotImplementedError.
        Subclasses can override this when APIs become available.
        """
        raise NotImplementedError(f"API method not implemented for {self.country}")

    def fetch_all_hs_codes(self, year: int, month: int) -> pd.DataFrame:
        """
        Fetch export data for all configured HS codes.

        Args:
            year: Year of the data period
            month: Month of the data period

        Returns:
            Combined DataFrame with all HS codes
        """
        all_data = []
        errors = []

        for hs_code, description in config.HS_CODES.items():
            self.logger.info(f"Fetching {self.country} data for HS {hs_code}...")
            try:
                df = self.fetch_export_data(hs_code, year, month)
                if df is not None and not df.empty:
                    all_data.append(df)
                    self.logger.info(f"  -> Got {len(df)} records")
                else:
                    self.logger.warning(f"  -> No data returned for HS {hs_code}")

                # Rate limiting between requests
                rate_limit_delay()

            except Exception as e:
                self.logger.error(f"  -> Error fetching HS {hs_code}: {e}")
                errors.append((hs_code, str(e)))

        if errors:
            self.logger.warning(f"Completed with {len(errors)} errors: {errors}")

        if not all_data:
            return self._create_empty_dataframe()

        return pd.concat(all_data, ignore_index=True)

    def _create_empty_dataframe(self) -> pd.DataFrame:
        """Create an empty DataFrame with the correct schema."""
        return pd.DataFrame(columns=self.COLUMNS)

    def _create_record(
        self,
        hs_code: str,
        year: int,
        month: int,
        export_value_usd: Optional[float] = None,
        export_quantity: Optional[float] = None,
        quantity_unit: Optional[str] = None,
        yoy_change_pct: Optional[float] = None,
        mom_change_pct: Optional[float] = None,
    ) -> Dict:
        """
        Create a standardized data record.

        Args:
            hs_code: The HS code
            year: Year of the data period
            month: Month of the data period
            export_value_usd: Export value in USD
            export_quantity: Quantity exported
            quantity_unit: Unit of quantity (e.g., "KG", "PCS")
            yoy_change_pct: Year-over-year change percentage
            mom_change_pct: Month-over-month change percentage

        Returns:
            Dictionary with all fields populated
        """
        return {
            'scrape_date': datetime.now().strftime('%Y-%m-%d'),
            'data_period': get_data_period(year, month),
            'country': self.country,
            'hs_code': hs_code,
            'hs_description': config.HS_CODES.get(hs_code, "Unknown"),
            'export_value_usd': export_value_usd,
            'export_quantity': export_quantity,
            'quantity_unit': quantity_unit,
            'yoy_change_pct': yoy_change_pct,
            'mom_change_pct': mom_change_pct,
        }

    def _init_driver(self):
        """Initialize Selenium WebDriver."""
        if self.driver is not None:
            return

        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service
        from utils import get_chrome_driver_options

        options = get_chrome_driver_options()

        try:
            # Try chromium-browser first (common on Pi)
            service = Service('/usr/bin/chromedriver')
            self.driver = webdriver.Chrome(service=service, options=options)
            self.driver.set_page_load_timeout(config.SELENIUM_TIMEOUT)
            self.logger.info("Selenium driver initialized")
        except Exception as e:
            self.logger.error(f"Failed to initialize Selenium driver: {e}")
            raise

    def _close_driver(self):
        """Close Selenium WebDriver."""
        if self.driver is not None:
            try:
                self.driver.quit()
            except Exception as e:
                self.logger.warning(f"Error closing driver: {e}")
            finally:
                self.driver = None

    def __enter__(self):
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit - ensure driver is closed."""
        self._close_driver()
        return False
