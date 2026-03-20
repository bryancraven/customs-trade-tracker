"""Customs data scrapers for Taiwan and South Korea."""
from .base_scraper import BaseCustomsScraper
from .taiwan_scraper import TaiwanCustomsScraper
from .korea_scraper import KoreaCustomsScraper

# Comtrade scrapers are optional and require the comtradeapicall package.
try:
    from .comtrade_scraper import (
        ComtradeScaper,
        TaiwanComtradeScraper,
        KoreaComtradeScraper,
    )
except Exception:  # pragma: no cover - optional dependency
    ComtradeScaper = None
    TaiwanComtradeScraper = None
    KoreaComtradeScraper = None

__all__ = [
    'BaseCustomsScraper',
    'TaiwanCustomsScraper',
    'KoreaCustomsScraper',
]

if ComtradeScaper is not None:
    __all__.extend([
        'ComtradeScaper',
        'TaiwanComtradeScraper',
        'KoreaComtradeScraper',
    ])
