"""
South Korea Customs Data Scraper

Primary source: unipass.customs.go.kr - UNI-PASS Trade Statistics
Future: data.go.kr API when API key is registered
"""
import time
import logging
import requests
import xml.etree.ElementTree as ET
import pandas as pd
from typing import Optional, Dict, List

from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait, Select
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
from utils import retry_with_backoff, clean_numeric, rate_limit_delay
from scrapers.base_scraper import BaseCustomsScraper

logger = logging.getLogger(__name__)

# Exchange rate for KRW to USD (approximate, update periodically)
KRW_TO_USD = 0.00074


class KoreaCustomsScraper(BaseCustomsScraper):
    """
    Scraper for Korea Customs Service export data.

    Primary method: Selenium scraping of unipass.customs.go.kr (UNI-PASS)
    Future: data.go.kr API when registered
    """

    def __init__(self, api_key: str = None, country_code: str = None, api_mode: str = None):
        """
        Initialize the Korea scraper.

        Args:
            api_key: Optional data.go.kr API key. Falls back to config/env when omitted.
            country_code: Optional 2-letter country code for nitemtrade API.
            api_mode: Optional API mode override (itemtrade, nitemtrade, both).
        """
        super().__init__(country="Korea")
        self.api_key = api_key or config.KOREA_API_KEY
        self.api_country_code = country_code or config.KOREA_API_COUNTRY_CODE
        self.api_mode = (api_mode or config.KOREA_API_MODE or "itemtrade").strip().lower()
        self.api_url = config.KOREA_API_URL
        self.itemtrade_url = config.KOREA_ITEMTRADE_API_URL
        self.nitemtrade_url = config.KOREA_NITEMTRADE_API_URL
        self.porttrade_url = config.KOREA_PORTTRADE_API_URL
        self.unipass_url = config.KOREA_UNIPASS_URL

        configured_country_codes = list(getattr(config, "KOREA_API_COUNTRY_CODES", []))
        if country_code:
            configured_country_codes.insert(0, country_code)
        elif self.api_country_code:
            configured_country_codes.insert(0, self.api_country_code)

        self.api_country_codes: List[str] = []
        seen = set()
        for code in configured_country_codes:
            normalized = str(code).strip().upper()
            if normalized and normalized not in seen:
                self.api_country_codes.append(normalized)
                seen.add(normalized)

        # Reusable HTTP session for API calls (connection pooling / keep-alive)
        self._api_session = requests.Session()

    def probe_period_available(self, year: int, month: int) -> bool:
        """
        Canary probe: query a single HS code via Itemtrade to check if
        the period has been published.  Returns True if data exists.
        """
        if not self.api_key:
            self.logger.info("Korea canary probe skipped (no API key; using Selenium)")
            return True  # Can't probe without API key; fall through to full scrape

        canary_hs = getattr(config, 'KOREA_CANARY_HS_CODE', '8542.31')
        canary_clean = canary_hs.replace('.', '')
        period = f"{year}{str(month).zfill(2)}"

        try:
            summary = self._fetch_trade_summary(
                api_url=self.itemtrade_url,
                hs_code_clean=canary_clean,
                period=period,
            )
            if summary is None:
                self.logger.info(
                    "Korea canary probe: HS %s has no data for %s; period not published",
                    canary_hs, period,
                )
                return False
            self.logger.info(
                "Korea canary probe: HS %s has data for %s (value=%.0f); proceeding",
                canary_hs, period, summary.get('export_value_usd', 0),
            )
            return True
        except Exception as e:
            self.logger.warning("Korea canary probe failed (%s); proceeding with full scrape", e)
            return True  # On error, fall through to full scrape to be safe

    def fetch_all_hs_codes(self, year: int, month: int) -> pd.DataFrame:
        """Fetch all Korea HS codes with canary probe to avoid wasted API calls."""
        if not self.probe_period_available(year, month):
            return self._create_empty_dataframe()
        return super().fetch_all_hs_codes(year, month)

    def fetch_export_data(self, hs_code: str, year: int, month: int) -> pd.DataFrame:
        """
        Fetch Korea export data for a specific HS code and period.

        Args:
            hs_code: The HS code (e.g., "8542.31")
            year: Year (e.g., 2024)
            month: Month (1-12)

        Returns:
            DataFrame with export data
        """
        # If API key is available, try API first
        if self.api_key:
            try:
                return self._fetch_via_api(hs_code, year, month)
            except Exception as e:
                self.logger.warning(f"API fetch failed, falling back to Selenium: {e}")

        # Primary: Selenium scraping
        return self._fetch_via_selenium(hs_code, year, month)

    @retry_with_backoff(max_attempts=2)
    def _fetch_via_selenium(self, hs_code: str, year: int, month: int) -> pd.DataFrame:
        """
        Scrape data from the UNI-PASS portal using Selenium.

        UNI-PASS Trade Statistics provides:
        - Export/Import statistics by HS code
        - Monthly and yearly data
        - Value in USD and quantity
        """
        self._init_driver()

        try:
            self.logger.info(f"Navigating to Korea UNI-PASS portal...")
            self.driver.get(self.unipass_url)

            wait = WebDriverWait(self.driver, config.PAGE_LOAD_WAIT)

            # Wait for page to load
            time.sleep(3)

            # Clean HS code (remove dots)
            hs_code_clean = hs_code.replace('.', '')

            # Try to interact with the search form
            # UNI-PASS has a query form for trade statistics

            # Look for HS code input
            try:
                # Try common input field IDs/names for Korean customs portals
                hs_input = None
                for selector in [
                    (By.ID, "hsCd"),
                    (By.ID, "hsCode"),
                    (By.NAME, "hsCd"),
                    (By.NAME, "hsCode"),
                    (By.XPATH, "//input[contains(@placeholder, 'HS')]"),
                    (By.XPATH, "//input[contains(@id, 'hs')]"),
                ]:
                    try:
                        hs_input = self.driver.find_element(*selector)
                        break
                    except NoSuchElementException:
                        continue

                if hs_input:
                    hs_input.clear()
                    hs_input.send_keys(hs_code_clean)
                    self.logger.info(f"Entered HS code: {hs_code_clean}")
                else:
                    self.logger.warning("Could not find HS code input field")

            except Exception as e:
                self.logger.warning(f"Error entering HS code: {e}")

            # Try to set date range
            try:
                # Format: YYYYMM
                period_str = f"{year}{str(month).zfill(2)}"

                # Look for date inputs
                for selector in [
                    (By.ID, "fromYm"),
                    (By.NAME, "fromYm"),
                    (By.ID, "strtYymm"),
                ]:
                    try:
                        date_input = self.driver.find_element(*selector)
                        date_input.clear()
                        date_input.send_keys(period_str)
                        break
                    except NoSuchElementException:
                        continue

                # Set end date to same month
                for selector in [
                    (By.ID, "toYm"),
                    (By.NAME, "toYm"),
                    (By.ID, "endYymm"),
                ]:
                    try:
                        date_input = self.driver.find_element(*selector)
                        date_input.clear()
                        date_input.send_keys(period_str)
                        break
                    except NoSuchElementException:
                        continue

            except Exception as e:
                self.logger.warning(f"Error setting date fields: {e}")

            # Try to select export type
            try:
                for selector in [
                    (By.XPATH, "//input[@value='E' or @value='EX' or @value='export']"),
                    (By.XPATH, "//select[contains(@id, 'trde')]/option[@value='E']"),
                ]:
                    try:
                        elem = self.driver.find_element(*selector)
                        elem.click()
                        break
                    except NoSuchElementException:
                        continue
            except Exception as e:
                self.logger.warning(f"Could not select export type: {e}")

            # Submit the search
            try:
                submit_btn = None
                for selector in [
                    (By.XPATH, "//button[contains(text(), '조회') or contains(text(), 'Search')]"),
                    (By.XPATH, "//button[@type='submit']"),
                    (By.XPATH, "//input[@type='submit']"),
                    (By.XPATH, "//a[contains(@onclick, 'search') or contains(@onclick, 'Search')]"),
                ]:
                    try:
                        submit_btn = self.driver.find_element(*selector)
                        break
                    except NoSuchElementException:
                        continue

                if submit_btn:
                    submit_btn.click()
                    self.logger.info("Submitted search form")
                else:
                    self.logger.warning("Could not find submit button")

            except Exception as e:
                self.logger.warning(f"Error submitting form: {e}")

            # Wait for results
            time.sleep(config.PAGE_LOAD_WAIT)

            # Parse results
            data = self._parse_results_table(hs_code, year, month)

            if data:
                return pd.DataFrame([data])

            self.logger.warning(f"No data parsed for Korea HS {hs_code}")
            return self._create_empty_dataframe()

        except Exception as e:
            self.logger.error(f"Error scraping Korea UNI-PASS: {e}")
            raise
        finally:
            pass  # Keep driver open for reuse

    def _parse_results_table(self, hs_code: str, year: int, month: int) -> Optional[dict]:
        """
        Parse the results table from UNI-PASS.

        Returns a dict with the export data or None if parsing fails.
        """
        try:
            # Look for result tables
            tables = self.driver.find_elements(By.TAG_NAME, "table")

            for table in tables:
                rows = table.find_elements(By.TAG_NAME, "tr")

                for row in rows:
                    cells = row.find_elements(By.TAG_NAME, "td")

                    if len(cells) >= 2:
                        # Try to find export value
                        for i, cell in enumerate(cells):
                            text = cell.text.strip()
                            value = clean_numeric(text)

                            # Look for values that could be export amounts
                            # Korean data often in USD already or in KRW
                            if value and value > 1000:
                                # Check if value seems to be in KRW (very large)
                                if value > 1_000_000_000:  # Likely KRW
                                    value_usd = value * KRW_TO_USD
                                else:
                                    # Assume already in thousands USD
                                    value_usd = value * 1000  # Convert from $1000s

                                # Try to get quantity from adjacent cell
                                quantity = None
                                unit = None
                                if i + 1 < len(cells):
                                    quantity = clean_numeric(cells[i + 1].text)
                                if i + 2 < len(cells):
                                    unit = cells[i + 2].text.strip()

                                return self._create_record(
                                    hs_code=hs_code,
                                    year=year,
                                    month=month,
                                    export_value_usd=value_usd,
                                    export_quantity=quantity,
                                    quantity_unit=unit,
                                    yoy_change_pct=None,
                                    mom_change_pct=None,
                                )

            return None

        except Exception as e:
            self.logger.error(f"Error parsing Korea results: {e}")
            return None

    def _fetch_via_api(self, hs_code: str, year: int, month: int) -> pd.DataFrame:
        """
        Fetch data via data.go.kr API.

        Supports Korea Customs HS-level APIs:
        - Itemtrade: HS-level totals
        - Nitemtrade: HS + country granularity
        - Both: Itemtrade primary + Nitemtrade cross-check logging
        """
        if not self.api_key:
            raise ValueError("API key required for data.go.kr API")

        # Clean HS code
        hs_code_clean = hs_code.replace('.', '')
        period = f"{year}{str(month).zfill(2)}"

        mode = self.api_mode
        if mode not in ("itemtrade", "nitemtrade", "both"):
            self.logger.warning("Unknown KOREA_API_MODE '%s'; falling back to itemtrade", mode)
            mode = "itemtrade"

        try:
            if mode == "both":
                item_summary = self._fetch_trade_summary(
                    api_url=self.itemtrade_url,
                    hs_code_clean=hs_code_clean,
                    period=period,
                )
                nitem_summary = None
                try:
                    nitem_summary = self._fetch_nitemtrade_aggregate(
                        hs_code_clean=hs_code_clean,
                        period=period,
                    )
                except ValueError as e:
                    self.logger.warning("Skipping Nitemtrade cross-check: %s", e)

                if item_summary and nitem_summary:
                    item_value = item_summary['export_value_usd']
                    nitem_value = nitem_summary['export_value_usd']
                    if item_value:
                        diff_pct = ((nitem_value - item_value) / item_value) * 100.0
                        diff_str = f"{diff_pct:.2f}%"
                    else:
                        diff_str = "n/a"
                    self.logger.info(
                        "Korea API BOTH check HS %s %s itemtrade=%.0f nitemtrade=%.0f "
                        "countries=%s diff=%s",
                        hs_code,
                        period,
                        item_value,
                        nitem_value,
                        ",".join(nitem_summary.get('countries', [])),
                        diff_str,
                    )

                chosen = item_summary or nitem_summary
                if not chosen:
                    self.logger.warning("No API data for Korea HS %s", hs_code)
                    return self._create_empty_dataframe()
                frames = [self._summary_to_dataframe(hs_code, year, month, chosen, country_label="Korea")]
                if nitem_summary and nitem_summary.get('by_country'):
                    frames.append(
                        self._country_summaries_to_dataframe(
                            hs_code=hs_code,
                            year=year,
                            month=month,
                            by_country=nitem_summary['by_country'],
                        )
                    )
                return pd.concat(frames, ignore_index=True)

            if mode == "nitemtrade":
                summary = self._fetch_nitemtrade_aggregate(
                    hs_code_clean=hs_code_clean,
                    period=period,
                )
                if not summary:
                    self.logger.warning("No Nitemtrade API data for Korea HS %s", hs_code)
                    return self._create_empty_dataframe()
                frames = [self._summary_to_dataframe(hs_code, year, month, summary, country_label="Korea")]
                if summary.get('by_country'):
                    frames.append(
                        self._country_summaries_to_dataframe(
                            hs_code=hs_code,
                            year=year,
                            month=month,
                            by_country=summary['by_country'],
                        )
                    )
                return pd.concat(frames, ignore_index=True)

            summary = self._fetch_trade_summary(
                api_url=self.api_url,
                hs_code_clean=hs_code_clean,
                period=period,
                country_code=self.api_country_code,
            )
            if not summary:
                self.logger.warning("No Itemtrade API data for Korea HS %s", hs_code)
                return self._create_empty_dataframe()
            return self._summary_to_dataframe(hs_code, year, month, summary, country_label="Korea")

        except Exception as e:
            self.logger.error("Korea API error (%s)", e.__class__.__name__)
            raise

    def _summary_to_dataframe(
        self,
        hs_code: str,
        year: int,
        month: int,
        summary: Dict,
        country_label: str = "Korea",
    ) -> pd.DataFrame:
        """Convert parsed API summary into standard output DataFrame."""
        record = self._create_record(
            hs_code=hs_code,
            year=year,
            month=month,
            export_value_usd=summary.get('export_value_usd'),
            export_quantity=summary.get('export_quantity'),
            quantity_unit=summary.get('quantity_unit'),
            yoy_change_pct=None,
            mom_change_pct=None,
        )
        record['country'] = country_label
        return pd.DataFrame([record])

    def _country_summaries_to_dataframe(
        self,
        hs_code: str,
        year: int,
        month: int,
        by_country: List[Dict],
    ) -> pd.DataFrame:
        """Convert Nitemtrade country summaries into per-country rows."""
        if not by_country:
            return self._create_empty_dataframe()

        rows = []
        for item in by_country:
            country_code = item.get('country_code')
            if not country_code:
                continue
            record = self._create_record(
                hs_code=hs_code,
                year=year,
                month=month,
                export_value_usd=item.get('export_value_usd'),
                export_quantity=item.get('export_quantity'),
                quantity_unit=item.get('quantity_unit'),
                yoy_change_pct=None,
                mom_change_pct=None,
            )
            record['country'] = f"Korea-{country_code}"
            rows.append(record)

        if not rows:
            return self._create_empty_dataframe()
        return pd.DataFrame(rows)

    def _fetch_nitemtrade_aggregate(self, hs_code_clean: str, period: str) -> Optional[Dict]:
        """Fetch and aggregate Nitemtrade values across configured country codes."""
        if not self.api_country_codes:
            raise ValueError(
                "KOREA_API_COUNTRY_CODES or KOREA_API_COUNTRY_CODE is required for "
                "nitemtrade/both mode (e.g., US,CN,TW,JP)."
            )

        total_value = 0.0
        total_weight = 0.0
        has_weight = False
        countries_with_data = []
        country_summaries: List[Dict] = []

        for country_code in self.api_country_codes:
            summary = self._fetch_trade_summary(
                api_url=self.nitemtrade_url,
                hs_code_clean=hs_code_clean,
                period=period,
                country_code=country_code,
            )
            if not summary:
                continue

            total_value += summary.get('export_value_usd', 0.0)
            weight = summary.get('export_quantity')
            if weight is not None:
                total_weight += weight
                has_weight = True
            countries_with_data.append(country_code)
            country_summaries.append({
                'country_code': country_code,
                'export_value_usd': summary.get('export_value_usd', 0.0),
                'export_quantity': weight,
                'quantity_unit': summary.get('quantity_unit'),
            })

            self.logger.info(
                "Korea Nitemtrade HS %s %s value=%.0f",
                hs_code_clean,
                country_code,
                summary.get('export_value_usd', 0.0),
            )

        if not countries_with_data:
            return None

        return {
            'export_value_usd': total_value,
            'export_quantity': total_weight if has_weight else None,
            'quantity_unit': 'KG' if has_weight else None,
            'countries': countries_with_data,
            'by_country': country_summaries,
        }

    def _fetch_trade_summary(
        self,
        api_url: str,
        hs_code_clean: str,
        period: str,
        country_code: Optional[str] = None,
    ) -> Optional[Dict]:
        """
        Fetch one Korea API response and summarize export value/weight.

        Returns None when no rows are available.
        """

        url_lower = api_url.lower()
        if "porttrade" in url_lower:
            raise ValueError(
                "Porttrade endpoint does not support HS-code-level queries. "
                "Use Itemtrade or Nitemtrade."
            )

        params = {
            'serviceKey': self.api_key,
            'pageNo': '1',
            'numOfRows': '100',
            'strtYymm': period,
            'endYymm': period,
            'hsSgn': hs_code_clean,
        }

        if "nitemtrade" in url_lower:
            normalized_country = str(country_code or "").strip().upper()
            if not normalized_country:
                raise ValueError("Nitemtrade endpoint requires a 2-letter country code.")
            params['cntyCd'] = normalized_country

        response = self._api_session.get(api_url, params=params, timeout=config.REQUEST_TIMEOUT)
        if response.status_code in (401, 403):
            raise PermissionError(
                "Korea API returned Unauthorized/Forbidden. Confirm the key is active "
                "for this service and not before its start date."
            )
        if response.status_code >= 400:
            raise RuntimeError(f"Korea API HTTP {response.status_code}")

        root = ET.fromstring(response.text)
        result_code = (root.findtext('.//resultCode') or '').strip()
        result_msg = (root.findtext('.//resultMsg') or '').strip()
        if result_code and result_code != '00':
            self.logger.warning(
                "Korea API returned non-success code %s (%s) for HS %s",
                result_code,
                result_msg,
                hs_code_clean,
            )
            return None

        items = root.findall('.//item')
        if not items:
            return None

        export_values = []
        export_weights = []
        for item in items:
            exp_dlr = clean_numeric(item.findtext('expDlr'))
            exp_wgt = clean_numeric(item.findtext('expWgt'))
            if exp_dlr is not None:
                export_values.append(exp_dlr)
            if exp_wgt is not None:
                export_weights.append(exp_wgt)

        if not export_values:
            return None

        return {
            'export_value_usd': float(sum(export_values)),
            'export_quantity': float(sum(export_weights)) if export_weights else None,
            'quantity_unit': 'KG' if export_weights else None,
        }
