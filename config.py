"""
Configuration for Taiwan & South Korea Customs Export Data Tracker
"""
import os

from dotenv import load_dotenv
load_dotenv()


def _env_bool(name: str, default: bool) -> bool:
    """Parse boolean-like environment variables."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "y", "on")

# ============================================================================
# HS Codes to Track
# ============================================================================
HS_CODES = {
    "8542.31": "Processors/Controllers (CPU, GPU, AI accelerators)",
    "8542.32": "Memory ICs (DRAM, NAND flash)",
    "8542.33": "Amplifiers",
    "8542.39": "Other integrated circuits",
    "7409.19": "Copper plates/sheets >0.15mm",
    "7410.11": "Copper foil backed <=0.15mm",
    "8486.20": "Semiconductor manufacturing equipment",
    "8471.50": "Processing units (servers)",
    "3818.00": "Doped silicon wafers",
    "8541.21": "Transistors",
    "3921.90": "Copper Clad Laminates (CCL)",
    "7006.00": "Glass substrates/sheets (worked)",
    "8517.62": "Network switching/routing apparatus",
    "8517.70": "Parts of communication apparatus (optical transceivers)",
    "8504.40": "Static converters (power supplies, inverters)",
    "8486.40": "Semiconductor assembly/packaging equipment",
    "8541.29": "Transistors >=1W (power MOSFETs, IGBTs, SiC/GaN)",
    "8542.90": "Parts of electronic integrated circuits",
    "9001.90": "Optical elements NEC (photomasks)",
}

# ============================================================================
# Category Groups & Chart Destinations
# ============================================================================
CATEGORY_GROUPS = {
    "AI Server / Processor": ["8542.31", "8471.50"],
    "ABF Substrates": ["7410.11"],
    "CCL & Glass": ["3921.90", "7006.00"],
    "Memory (DRAM, NAND)": ["8542.32"],
    "Server Products": ["8471.50", "8542.31", "8542.39"],
    "Semiconductor Equipment": ["8486.20"],
    "Networking & Optics": ["8517.62", "8517.70"],
    "Power Delivery": ["8504.40", "8541.29"],
    "Packaging Equipment": ["8486.40", "8486.20"],
}

TAIWAN_CHART_GROUPS = {
    "AI Server / Processor": ["MY", "US", "MX", "CN", "TH", "SG"],
    "ABF Substrates": ["MY", "US", "MX", "CN", "TH"],
    "CCL & Glass": ["MY", "US", "MX", "CN", "TH"],
    "Networking & Optics": ["CN", "US", "SG", "MY", "JP"],
    "Power Delivery": ["CN", "US", "MY", "SG", "JP"],
    "Packaging Equipment": ["CN", "US", "SG", "MY", "JP"],
}

KOREA_CHART_GROUPS = {
    "Memory (DRAM, NAND)": ["CN", "TW", "MY", "US", "MX"],
    "Server Products": ["TW", "MY", "CN", "MX", "US"],
    "Semiconductor Equipment": ["CN", "TW", "JP", "US"],
    "Networking & Optics": ["CN", "US", "VN", "MY", "JP"],
    "Power Delivery": ["CN", "US", "VN", "MY", "JP"],
    "Packaging Equipment": ["CN", "TW", "VN", "MY", "US"],
}

# Taiwan portal "Detailed" mode returns full country names.
# Map to 2-letter ISO codes for storage as Taiwan-<CC>.
TAIWAN_COUNTRY_NAME_MAP = {
    "Arab Emirates, United": "AE",
    "Australia": "AU",
    "Austria": "AT",
    "Belgium": "BE",
    "Brazil": "BR",
    "Cambodia": "KH",
    "Canada": "CA",
    "China": "CN",
    "Czech Republic": "CZ",
    "Denmark": "DK",
    "Egypt": "EG",
    "Estonia": "EE",
    "Finland": "FI",
    "France": "FR",
    "Germany": "DE",
    "Hong Kong": "HK",
    "Hungary": "HU",
    "India": "IN",
    "Indonesia": "ID",
    "Ireland": "IE",
    "Israel": "IL",
    "Italy": "IT",
    "Japan": "JP",
    "Korea, Republic of": "KR",
    "Latvia": "LV",
    "Lithuania": "LT",
    "Macao": "MO",
    "Malaysia": "MY",
    "Mexico": "MX",
    "Netherlands": "NL",
    "New Zealand": "NZ",
    "Norway": "NO",
    "Philippines": "PH",
    "Poland": "PL",
    "Portugal": "PT",
    "Puerto Rico": "PR",
    "Romania": "RO",
    "Singapore": "SG",
    "Slovakia": "SK",
    "Spain": "ES",
    "Sweden": "SE",
    "Switzerland": "CH",
    "Thailand": "TH",
    "Türkiye": "TR",
    "Turkey": "TR",
    "Ukraine": "UA",
    "United Kingdom": "GB",
    "United States": "US",
    "Viet Nam": "VN",
    "Vietnam": "VN",
}

# Enable Taiwan per-country detail scrape (Detailed mode via COUNTRY_TYPE_1)
ENABLE_TAIWAN_DETAIL = _env_bool("ENABLE_TAIWAN_DETAIL", True)

# ============================================================================
# Data Sources - Taiwan
# ============================================================================
TAIWAN_PORTAL_URL = "https://portal.sw.nat.gov.tw/APGA/GA30E"
TAIWAN_API_URL = "https://data.gov.tw/api/v2/rest/datastore"  # Future use
TAIWAN_DATASET_ID = "6053"  # Future use

# Taiwan source mode:
# - portal_selenium: default GA30 Selenium path
# - auto: reserved for future multi-source selection
# - portal_http: reserved for future HTTP-session path
TAIWAN_SOURCE_MODE = os.environ.get("TAIWAN_SOURCE_MODE", "portal_selenium").strip().lower()

# ============================================================================
# Data Sources - South Korea
# ============================================================================
KOREA_UNIPASS_URL = "https://unipass.customs.go.kr/ets/hmpg/openTRS0108001Q.do"
# Korea Customs Open API endpoints
KOREA_PORTTRADE_API_URL = "https://apis.data.go.kr/1220000/porttrade/getPorttradeList"
KOREA_ITEMTRADE_API_URL = "https://apis.data.go.kr/1220000/Itemtrade/getItemtradeList"
KOREA_NITEMTRADE_API_URL = "https://apis.data.go.kr/1220000/nitemtrade/getNitemtradeList"

# API mode:
# - itemtrade: HS-level totals
# - nitemtrade: HS + country (requires country code(s))
# - both: use itemtrade as primary and nitemtrade as cross-check/logging
KOREA_API_MODE = os.environ.get("KOREA_API_MODE", "both").strip().lower()

# Override endpoint for single-mode testing. In "both" mode this is ignored.
KOREA_API_URL = os.environ.get(
    "KOREA_API_URL",
    KOREA_ITEMTRADE_API_URL,
)
# Keep secrets out of source control.
KOREA_API_KEY = os.environ.get("KOREA_API_KEY")
# Optional. For nitemtrade (2-letter country code, e.g., US/CN/JP).
KOREA_API_COUNTRY_CODE = os.environ.get("KOREA_API_COUNTRY_CODE", "").strip().upper() or None
# Optional list for nitemtrade/both mode:
# "US,CN,TW,JP,SG,MY,VN,HK,IN,DE,NL,TH,PH,ID,MX"
_korea_api_country_codes_env = os.environ.get("KOREA_API_COUNTRY_CODES", "").strip()
DEFAULT_KOREA_API_COUNTRY_CODES = [
    "US", "CN", "TW", "JP",
    "SG", "MY", "VN", "HK",
    "IN", "DE", "NL",
    "TH", "PH", "ID", "MX",
]
if _korea_api_country_codes_env:
    KOREA_API_COUNTRY_CODES = [
        code.strip().upper()
        for code in _korea_api_country_codes_env.split(",")
        if code.strip()
    ]
else:
    KOREA_API_COUNTRY_CODES = DEFAULT_KOREA_API_COUNTRY_CODES.copy()

# Country switches (useful for temporarily running Korea-only or Taiwan-only)
ENABLE_TAIWAN = _env_bool("ENABLE_TAIWAN", True)
ENABLE_KOREA = _env_bool("ENABLE_KOREA", True)

# Automatic period fallback (for publication lag). Applies when year/month is not overridden.
AUTO_PERIOD_FALLBACK_ENABLED = _env_bool("AUTO_PERIOD_FALLBACK_ENABLED", True)
AUTO_PERIOD_FALLBACK_MONTHS = int(os.environ.get("AUTO_PERIOD_FALLBACK_MONTHS", "2"))

# ============================================================================
# Email Configuration
# ============================================================================
GMAIL_ADDRESS = os.environ.get("GMAIL_ADDRESS", "")
GMAIL_APP_PASSWORD = os.environ.get("GMAIL_APP_PASSWORD", "")
_recipients = os.environ.get("EMAIL_RECIPIENTS", "")
EMAIL_RECIPIENTS = [r.strip() for r in _recipients.split(",") if r.strip()]
TEST_MODE = os.environ.get('TEST_MODE', '0') == '1'
if TEST_MODE:
    _test = os.environ.get("TEST_EMAIL", "")
    EMAIL_RECIPIENTS = [_test] if _test else EMAIL_RECIPIENTS[:1]

# ============================================================================
# Storage Paths
# ============================================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
LOG_DIR = os.environ.get("LOG_DIR", os.path.join(BASE_DIR, "logs"))

TAIWAN_CSV = os.path.join(DATA_DIR, "customs_taiwan.csv")
KOREA_CSV = os.path.join(DATA_DIR, "customs_korea.csv")
COMBINED_CSV = os.path.join(DATA_DIR, "customs_combined.csv")
REPORT_STATE_JSON = os.path.join(DATA_DIR, "report_state.json")

# ============================================================================
# Scraper Settings (Pi-optimized)
# ============================================================================
SELENIUM_HEADLESS = True
SELENIUM_TIMEOUT = 60  # seconds
REQUEST_TIMEOUT = 30  # seconds
RETRY_ATTEMPTS = 3
RETRY_DELAY = 5  # seconds
PAGE_LOAD_WAIT = 10  # seconds for dynamic content

# Taiwan scraper hardening
TAIWAN_RETRY_HS_CODES = int(os.environ.get("TAIWAN_RETRY_HS_CODES", "2"))
TAIWAN_FAIL_FAST_THRESHOLD = int(os.environ.get("TAIWAN_FAIL_FAST_THRESHOLD", "4"))
TAIWAN_SMOKE_HS_CODE = os.environ.get("TAIWAN_SMOKE_HS_CODE", "8542.31").strip() or "8542.31"
KOREA_CANARY_HS_CODE = os.environ.get("KOREA_CANARY_HS_CODE", "8542.31").strip() or "8542.31"
TAIWAN_DEBUG_ARTIFACTS_DIR = os.path.join(DATA_DIR, "taiwan_debug")
TAIWAN_DEBUG_KEEP_RUNS = int(os.environ.get("TAIWAN_DEBUG_KEEP_RUNS", "20"))

# Rate limiting to be respectful to government servers
REQUEST_DELAY_MIN = 2  # seconds between requests
REQUEST_DELAY_MAX = 5  # seconds between requests

# ============================================================================
# Thresholds for Alerts
# ============================================================================
SIGNIFICANT_CHANGE_PCT = 10  # Highlight changes > 10%
DATA_STALENESS_DAYS = 45  # Alert if data older than 45 days
POLLING_HEARTBEAT_ENABLED = _env_bool("POLLING_HEARTBEAT_ENABLED", True)

# ============================================================================
# Validation
# ============================================================================
def validate():
    """Validate configuration before running."""
    errors = []

    if not GMAIL_ADDRESS:
        errors.append("GMAIL_ADDRESS not configured")
    if not GMAIL_APP_PASSWORD:
        errors.append("GMAIL_APP_PASSWORD not configured")
    if not EMAIL_RECIPIENTS:
        errors.append("EMAIL_RECIPIENTS is empty")
    if not ENABLE_TAIWAN and not ENABLE_KOREA:
        errors.append("Both ENABLE_TAIWAN and ENABLE_KOREA are disabled")
    if TAIWAN_SOURCE_MODE not in ("portal_selenium", "auto", "portal_http"):
        errors.append("TAIWAN_SOURCE_MODE must be one of: portal_selenium, auto, portal_http")
    if TAIWAN_RETRY_HS_CODES < 1:
        errors.append("TAIWAN_RETRY_HS_CODES must be >= 1")
    if TAIWAN_FAIL_FAST_THRESHOLD < 0:
        errors.append("TAIWAN_FAIL_FAST_THRESHOLD must be >= 0")

    # Create data directory if it doesn't exist
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(LOG_DIR, exist_ok=True)
    os.makedirs(TAIWAN_DEBUG_ARTIFACTS_DIR, exist_ok=True)

    if errors:
        raise ValueError(f"Configuration errors: {', '.join(errors)}")

    return True


if __name__ == "__main__":
    # Test configuration
    validate()
    print("Configuration valid!")
    print(f"TEST_MODE: {TEST_MODE}")
    print(f"Recipients: {EMAIL_RECIPIENTS}")
    print(f"HS Codes: {len(HS_CODES)}")
