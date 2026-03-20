"""
Storage module for customs export data.

Handles CSV storage, delta detection, and historical data management.
"""
import os
import logging
from datetime import datetime
from typing import Optional, List, Dict, Tuple
import pandas as pd

import config
from utils import (
    calculate_yoy_change,
    calculate_mom_change,
    parse_data_period,
    get_data_period,
)

logger = logging.getLogger(__name__)


class CustomsStorage:
    """
    Manages CSV storage for customs export data.

    Features:
    - Append new data to existing CSV files
    - Calculate YoY and MoM changes
    - Detect significant deltas
    - Maintain combined view of Taiwan + Korea data
    """

    # Expected CSV columns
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

    def __init__(self):
        """Initialize storage with paths from config."""
        self.taiwan_csv = config.TAIWAN_CSV
        self.korea_csv = config.KOREA_CSV
        self.combined_csv = config.COMBINED_CSV

        # Ensure data directory exists
        os.makedirs(config.DATA_DIR, exist_ok=True)

    def load_taiwan_data(self) -> pd.DataFrame:
        """Load existing Taiwan data from CSV."""
        return self._load_csv(self.taiwan_csv)

    def load_korea_data(self) -> pd.DataFrame:
        """Load existing Korea data from CSV."""
        return self._load_csv(self.korea_csv)

    def load_combined_data(self) -> pd.DataFrame:
        """Load combined data from both countries."""
        taiwan = self.load_taiwan_data()
        korea = self.load_korea_data()
        return pd.concat([taiwan, korea], ignore_index=True)

    def _load_csv(self, filepath: str) -> pd.DataFrame:
        """Load data from a CSV file, creating empty DataFrame if not exists."""
        if os.path.exists(filepath):
            try:
                df = pd.read_csv(
                    filepath,
                    dtype={
                        'scrape_date': str,
                        'data_period': str,
                        'country': str,
                        'hs_code': str,
                        'hs_description': str,
                    }
                )
                # Ensure all columns exist
                for col in self.COLUMNS:
                    if col not in df.columns:
                        df[col] = None
                df = self._normalize_hs_codes(df)
                return df
            except Exception as e:
                logger.error(f"Error loading {filepath}: {e}")
                return pd.DataFrame(columns=self.COLUMNS)
        return pd.DataFrame(columns=self.COLUMNS)

    def save_taiwan_data(self, df: pd.DataFrame) -> None:
        """Save Taiwan data to CSV."""
        self._save_csv(df, self.taiwan_csv)

    def save_korea_data(self, df: pd.DataFrame) -> None:
        """Save Korea data to CSV."""
        self._save_csv(df, self.korea_csv)

    def save_combined_data(self) -> None:
        """Regenerate and save combined CSV from both country files."""
        combined = self.load_combined_data()
        self._save_csv(combined, self.combined_csv)

    def _save_csv(self, df: pd.DataFrame, filepath: str) -> None:
        """Save DataFrame to CSV file."""
        try:
            # Ensure column order
            df = df.reindex(columns=self.COLUMNS)
            df.to_csv(filepath, index=False)
            logger.info(f"Saved {len(df)} records to {filepath}")
        except Exception as e:
            logger.error(f"Error saving {filepath}: {e}")
            raise

    def append_data(
        self,
        taiwan_data: pd.DataFrame = None,
        korea_data: pd.DataFrame = None,
    ) -> Tuple[pd.DataFrame, pd.DataFrame]:
        """
        Append new data to existing CSV files.

        Handles:
        - Deduplication (same period + HS code = update)
        - Calculating YoY and MoM changes
        - Saving to individual and combined files

        Args:
            taiwan_data: New Taiwan data to append
            korea_data: New Korea data to append

        Returns:
            Tuple of (updated Taiwan df, updated Korea df)
        """
        taiwan_updated = None
        korea_updated = None

        if taiwan_data is not None and not taiwan_data.empty:
            existing = self.load_taiwan_data()
            taiwan_updated = self._merge_and_calculate(existing, taiwan_data)
            self.save_taiwan_data(taiwan_updated)

        if korea_data is not None and not korea_data.empty:
            existing = self.load_korea_data()
            korea_updated = self._merge_and_calculate(existing, korea_data)
            self.save_korea_data(korea_updated)

        # Update combined file
        self.save_combined_data()

        return taiwan_updated, korea_updated

    def _merge_and_calculate(
        self,
        existing: pd.DataFrame,
        new_data: pd.DataFrame,
    ) -> pd.DataFrame:
        """
        Merge new data with existing, calculate changes, deduplicate.

        For each record in new_data:
        - If same period + hs_code exists: update it
        - Calculate YoY change from same month last year
        - Calculate MoM change from previous month
        """
        if existing.empty:
            # Nothing to merge with, just calculate what we can
            return self._calculate_changes(self._normalize_hs_codes(new_data))

        existing = self._normalize_hs_codes(existing)
        new_data = self._normalize_hs_codes(new_data)

        # Combine, keeping new data for duplicates
        import warnings
        dfs = [df for df in [existing, new_data] if not df.empty]
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore', category=FutureWarning, message='.*empty or all-NA.*')
            combined = pd.concat(dfs, ignore_index=True) if dfs else existing.copy()

        # Remove duplicates, keeping last (new data)
        combined = combined.drop_duplicates(
            subset=['data_period', 'hs_code', 'country'],
            keep='last'
        )

        # Sort by period and HS code
        combined = combined.sort_values(['data_period', 'hs_code'])

        # Recalculate YoY and MoM changes
        return self._calculate_changes(combined)

    def _normalize_hs_codes(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Normalize HS code representation to reduce duplicate keys.

        Examples:
        - 3818.0 -> 3818.00
        - 8471.5 -> 8471.50
        """
        if df is None or df.empty or 'hs_code' not in df.columns:
            return df

        normalized = df.copy()
        normalized['hs_code'] = normalized['hs_code'].apply(self._normalize_hs_code_value)
        return normalized

    def _normalize_hs_code_value(self, value) -> str:
        """Normalize one HS code value, preferring configured HS codes."""
        if value is None or pd.isna(value):
            return value

        s = str(value).strip()
        if s in config.HS_CODES:
            return s

        digits = ''.join(ch for ch in s if ch.isdigit())
        if len(digits) == 5:
            digits = digits + '0'
        if len(digits) >= 6:
            candidate = f"{digits[:4]}.{digits[4:6]}"
            if candidate in config.HS_CODES:
                return candidate

        return s

    def _calculate_changes(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Calculate YoY and MoM percentage changes for all records.

        For each record, looks up:
        - Same HS code, same month, previous year (YoY)
        - Same HS code, previous month (MoM)
        """
        if df.empty:
            return df

        df = df.copy()

        for idx, row in df.iterrows():
            hs_code = row['hs_code']
            country = row['country']
            period = row['data_period']
            current_value = row['export_value_usd']

            if pd.isna(current_value):
                continue

            year, month = parse_data_period(period)

            # Calculate YoY (same month last year)
            yoy_period = get_data_period(year - 1, month)
            yoy_value = self._get_value_for_period(df, hs_code, country, yoy_period)
            if yoy_value is not None:
                df.at[idx, 'yoy_change_pct'] = calculate_yoy_change(current_value, yoy_value)

            # Calculate MoM (previous month)
            if month == 1:
                mom_period = get_data_period(year - 1, 12)
            else:
                mom_period = get_data_period(year, month - 1)
            mom_value = self._get_value_for_period(df, hs_code, country, mom_period)
            if mom_value is not None:
                df.at[idx, 'mom_change_pct'] = calculate_mom_change(current_value, mom_value)

        return df

    def _get_value_for_period(
        self,
        df: pd.DataFrame,
        hs_code: str,
        country: str,
        period: str,
    ) -> Optional[float]:
        """Get export value for a specific HS code, country, and period."""
        mask = (
            (df['hs_code'] == hs_code) &
            (df['country'] == country) &
            (df['data_period'] == period)
        )
        matching = df[mask]
        if not matching.empty:
            return matching.iloc[0]['export_value_usd']
        return None

    def get_significant_changes(
        self,
        df: pd.DataFrame,
        threshold_pct: float = None,
    ) -> pd.DataFrame:
        """
        Get records with significant changes (above threshold).

        Args:
            df: DataFrame to filter
            threshold_pct: Change threshold (default from config)

        Returns:
            DataFrame with only significant changes
        """
        if threshold_pct is None:
            threshold_pct = config.SIGNIFICANT_CHANGE_PCT

        mask = (
            (df['yoy_change_pct'].abs() >= threshold_pct) |
            (df['mom_change_pct'].abs() >= threshold_pct)
        )
        return df[mask].copy()

    def get_latest_period(self, country: str = None) -> Optional[str]:
        """Get the most recent data period available."""
        combined = self.load_combined_data()
        if country:
            combined = combined[combined['country'] == country]
        if combined.empty:
            return None
        return combined['data_period'].max()

    def get_data_for_period(
        self,
        period: str,
        country: str = None,
    ) -> pd.DataFrame:
        """Get all data for a specific period."""
        combined = self.load_combined_data()
        mask = combined['data_period'] == period
        if country:
            mask = mask & (combined['country'] == country)
        return combined[mask].copy()

    def get_trend_data(
        self,
        hs_code: str,
        country: str,
        months: int = 12,
    ) -> pd.DataFrame:
        """
        Get historical trend data for a specific HS code.

        Args:
            hs_code: HS code to filter
            country: Country to filter
            months: Number of months of history to return

        Returns:
            DataFrame sorted by period, limited to specified months
        """
        combined = self.load_combined_data()
        mask = (combined['hs_code'] == hs_code) & (combined['country'] == country)
        filtered = combined[mask].copy()

        # Sort by period descending and limit
        filtered = filtered.sort_values('data_period', ascending=False)
        filtered = filtered.head(months)

        # Return in ascending order for charting
        return filtered.sort_values('data_period')


# Singleton instance for convenience
_storage_instance = None


def get_storage() -> CustomsStorage:
    """Get or create singleton storage instance."""
    global _storage_instance
    if _storage_instance is None:
        _storage_instance = CustomsStorage()
    return _storage_instance
