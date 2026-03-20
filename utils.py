"""
Utility functions for the Customs Export Data Tracker
"""
import time
import random
import functools
import logging
from typing import Callable, Any, Optional
from datetime import datetime, timedelta

import config

logger = logging.getLogger(__name__)


def retry_with_backoff(
    max_attempts: int = None,
    base_delay: float = None,
    max_delay: float = 60,
    exceptions: tuple = (Exception,)
) -> Callable:
    """
    Decorator for retrying functions with exponential backoff.

    Args:
        max_attempts: Maximum retry attempts (default from config)
        base_delay: Initial delay in seconds (default from config)
        max_delay: Maximum delay cap in seconds
        exceptions: Tuple of exceptions to catch
    """
    if max_attempts is None:
        max_attempts = config.RETRY_ATTEMPTS
    if base_delay is None:
        base_delay = config.RETRY_DELAY

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs) -> Any:
            last_exception = None

            for attempt in range(1, max_attempts + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt == max_attempts:
                        logger.error(f"{func.__name__} failed after {max_attempts} attempts: {e}")
                        raise

                    delay = min(base_delay * (2 ** (attempt - 1)), max_delay)
                    # Add jitter to prevent thundering herd
                    delay = delay * (0.5 + random.random())

                    logger.warning(
                        f"{func.__name__} attempt {attempt}/{max_attempts} failed: {e}. "
                        f"Retrying in {delay:.1f}s..."
                    )
                    time.sleep(delay)

            raise last_exception
        return wrapper
    return decorator


def rate_limit_delay():
    """Add random delay between requests to be respectful to servers."""
    delay = random.uniform(config.REQUEST_DELAY_MIN, config.REQUEST_DELAY_MAX)
    time.sleep(delay)


def get_previous_month(reference_date: datetime = None) -> tuple:
    """
    Get the year and month of the previous month.

    Returns:
        Tuple of (year, month)
    """
    if reference_date is None:
        reference_date = datetime.now()

    first_of_month = reference_date.replace(day=1)
    last_month = first_of_month - timedelta(days=1)
    return last_month.year, last_month.month


def get_data_period(year: int, month: int) -> str:
    """Format year/month as YYYY-MM string."""
    return f"{year:04d}-{month:02d}"


def parse_data_period(period_str: str) -> tuple:
    """Parse YYYY-MM string into (year, month) tuple."""
    parts = period_str.split('-')
    return int(parts[0]), int(parts[1])


def clean_numeric(value: str) -> Optional[float]:
    """
    Clean and convert a string to a numeric value.
    Handles commas, currency symbols, parentheses for negatives, etc.
    """
    if value is None or str(value).strip() in ('', '-', 'N/A', 'NA', 'n/a'):
        return None

    # Convert to string and clean
    s = str(value).strip()

    # Check for negative in parentheses: (123) -> -123
    is_negative = s.startswith('(') and s.endswith(')')
    if is_negative:
        s = s[1:-1]

    # Remove currency symbols, commas, spaces
    s = s.replace('$', '').replace(',', '').replace(' ', '')
    s = s.replace('USD', '').replace('KRW', '').replace('TWD', '')

    # Handle percentage
    is_percent = s.endswith('%')
    if is_percent:
        s = s[:-1]

    try:
        value = float(s)
        if is_negative:
            value = -value
        return value
    except (ValueError, TypeError):
        return None


def format_currency(value: float, currency: str = "USD") -> str:
    """Format a numeric value as currency."""
    if value is None:
        return "N/A"

    if abs(value) >= 1_000_000_000:
        return f"${value / 1_000_000_000:.2f}B"
    elif abs(value) >= 1_000_000:
        return f"${value / 1_000_000:.2f}M"
    elif abs(value) >= 1_000:
        return f"${value / 1_000:.2f}K"
    else:
        return f"${value:.2f}"


def format_change(value: float) -> str:
    """Format a percentage change with color indicator."""
    if value is None:
        return "N/A"

    sign = "+" if value >= 0 else ""
    return f"{sign}{value:.1f}%"


def normalize_hs_code(code: str) -> str:
    """
    Normalize HS code format.
    Removes dots, ensures consistent format.
    """
    # Remove any dots
    clean = str(code).replace('.', '').replace(' ', '')

    # Ensure 6 digits
    if len(clean) >= 6:
        return f"{clean[:4]}.{clean[4:6]}"
    else:
        return code  # Return as-is if can't normalize


def calculate_yoy_change(current: float, previous_year: float) -> Optional[float]:
    """Calculate year-over-year percentage change."""
    if current is None or previous_year is None or previous_year == 0:
        return None
    return ((current - previous_year) / abs(previous_year)) * 100


def calculate_mom_change(current: float, previous_month: float) -> Optional[float]:
    """Calculate month-over-month percentage change."""
    if current is None or previous_month is None or previous_month == 0:
        return None
    return ((current - previous_month) / abs(previous_month)) * 100


def is_significant_change(change_pct: float) -> bool:
    """Check if a change is significant enough to highlight."""
    if change_pct is None:
        return False
    return abs(change_pct) >= config.SIGNIFICANT_CHANGE_PCT


def get_chrome_driver_options():
    """Get Chrome options configured for Pi environment."""
    from selenium.webdriver.chrome.options import Options

    options = Options()

    if config.SELENIUM_HEADLESS:
        options.add_argument('--headless=new')

    # Pi-optimized settings
    options.add_argument('--no-sandbox')
    options.add_argument('--disable-dev-shm-usage')
    options.add_argument('--disable-gpu')
    options.add_argument('--window-size=1280,720')
    options.add_argument('--disable-extensions')
    options.add_argument('--disable-infobars')
    options.add_argument('--disable-notifications')
    options.add_argument('--disable-background-networking')
    options.add_argument('--disable-translate')

    # Memory optimization for Pi
    options.add_argument('--disable-features=VizDisplayCompositor')
    options.add_argument('--disable-software-rasterizer')

    # Set user agent
    options.add_argument(
        '--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
        '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    )

    return options


def setup_logging(name: str, log_file: str = None) -> logging.Logger:
    """
    Set up logging for a module.

    Args:
        name: Logger name
        log_file: Optional log file path (defaults to customs_tracker.log)
    """
    import os as _os
    import sys as _sys
    _parent = _os.path.dirname(_os.path.abspath(__file__))
    if _parent not in _sys.path:
        _sys.path.insert(0, _parent)
    from logging_config import setup_service_logging

    return setup_service_logging(name if name != '__main__' else 'customs_tracker')
