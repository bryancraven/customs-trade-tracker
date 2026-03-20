"""
Taiwan Customs Data Scraper

Primary source: portal.sw.nat.gov.tw - Statistics Database Query
Future: data.gov.tw API (Dataset 6053) when available
"""
import json
import logging
import os
import shutil
import time
from datetime import datetime
from typing import Dict, Optional

import pandas as pd
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
from utils import clean_numeric, rate_limit_delay
from scrapers.base_scraper import BaseCustomsScraper

logger = logging.getLogger(__name__)


class TaiwanScrapeError(RuntimeError):
    """Structured Taiwan scraping error with classification metadata."""

    def __init__(
        self,
        reason_code: str,
        message: str,
        transient: bool = False,
        detail: Optional[Dict] = None,
    ):
        super().__init__(message)
        self.reason_code = reason_code
        self.transient = transient
        self.detail = detail or {}


class TaiwanCustomsScraper(BaseCustomsScraper):
    """
    Scraper for Taiwan Customs Administration export data.

    Primary method: Selenium scraping of portal.sw.nat.gov.tw
    The portal provides monthly export statistics by HS code.
    """

    _REQUIRED_SELECTORS = [
        '#ExportTotal',
        '#REPORT_TYPE_0',
        '#START_YEAR',
        '#END_YEAR',
        '#START_MONTH',
        '#END_MONTH',
        '#HS_TYPE_2',
        '#goodsCodeValue',
        '#COUNTRY_TYPE_0',
        '#Statistics1',
        '#EXPORT_TYPE_1',
        '#checkNo',
    ]

    def __init__(self):
        super().__init__(country="Taiwan")
        self.portal_url = config.TAIWAN_PORTAL_URL
        self.source_mode = getattr(config, 'TAIWAN_SOURCE_MODE', 'portal_selenium')

        self.run_status = {}
        self._debug_run_dir = None
        self._captured_debug_keys = set()

    def get_run_status(self) -> Dict:
        """Return Taiwan run status summary for reporting."""
        return dict(self.run_status) if self.run_status else {}

    def _init_run_status(self, year: int, month: int) -> None:
        """Initialize per-run status for Taiwan scrape diagnostics."""
        self.run_status = {
            'country': 'Taiwan',
            'data_period': f"{year:04d}-{month:02d}",
            'status': 'unknown',
            'reason_code': None,
            'reason_message': None,
            'total_hs_codes': len(config.HS_CODES),
            'successful_hs_codes': 0,
            'failed_hs_codes': [],
            'failure_reasons': {},
            'preflight_ok': False,
            'artifact_paths': [],
        }
        self._debug_run_dir = None
        self._captured_debug_keys = set()

    def _finalize_run_status(self) -> None:
        """Finalize status label and dominant reason metadata."""
        if not self.run_status:
            return

        success = self.run_status.get('successful_hs_codes', 0)
        failed = len(self.run_status.get('failed_hs_codes', []))

        if failed == 0:
            self.run_status['status'] = 'ok'
            return

        if success == 0:
            self.run_status['status'] = 'failed'
        else:
            self.run_status['status'] = 'partial'

        reasons = self.run_status.get('failure_reasons', {})
        if reasons and not self.run_status.get('reason_code'):
            top_reason = max(reasons.items(), key=lambda x: x[1])[0]
            self.run_status['reason_code'] = top_reason
            self.run_status['reason_message'] = f"Dominant Taiwan failure reason: {top_reason}"

    def _record_failure(self, hs_code: str, error: TaiwanScrapeError) -> None:
        """Record a classified per-HS failure and capture artifacts."""
        if not self.run_status:
            return

        if hs_code not in self.run_status['failed_hs_codes']:
            self.run_status['failed_hs_codes'].append(hs_code)

        reason_code = error.reason_code or 'unexpected_error'
        reasons = self.run_status['failure_reasons']
        reasons[reason_code] = reasons.get(reason_code, 0) + 1

        if not self.run_status.get('reason_code'):
            self.run_status['reason_code'] = reason_code
            self.run_status['reason_message'] = str(error)

        capture_key = (reason_code, hs_code)
        if capture_key not in self._captured_debug_keys:
            self._captured_debug_keys.add(capture_key)
            self._capture_debug_artifacts(
                hs_code=hs_code,
                reason_code=reason_code,
                message=str(error),
                detail=error.detail,
            )

    def _mark_success(self, hs_code: str) -> None:
        """Record successful HS scrape result."""
        if not self.run_status:
            return

        self.run_status['successful_hs_codes'] += 1
        if hs_code in self.run_status['failed_hs_codes']:
            self.run_status['failed_hs_codes'].remove(hs_code)

    def _should_fail_fast(self) -> bool:
        """Stop early if repeated structural/transient failures indicate portal outage."""
        if not self.run_status:
            return False
        threshold = max(int(getattr(config, 'TAIWAN_FAIL_FAST_THRESHOLD', 0)), 0)
        if threshold <= 0:
            return False

        # Only fail-fast when we have no successful HS data yet.
        if self.run_status.get('successful_hs_codes', 0) > 0:
            return False

        reasons = self.run_status.get('failure_reasons', {})
        if not reasons:
            return False

        worst_count = max(reasons.values())
        return worst_count >= threshold

    def _cleanup_old_debug_artifacts(self) -> None:
        """Keep only recent debug runs to cap disk usage."""
        base_dir = getattr(config, 'TAIWAN_DEBUG_ARTIFACTS_DIR', None)
        keep_runs = max(int(getattr(config, 'TAIWAN_DEBUG_KEEP_RUNS', 20)), 1)
        if not base_dir or not os.path.isdir(base_dir):
            return

        run_dirs = []
        for root, dirs, _ in os.walk(base_dir):
            for d in dirs:
                path = os.path.join(root, d)
                if d.startswith('run_'):
                    run_dirs.append(path)

        if len(run_dirs) <= keep_runs:
            return

        run_dirs.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        for stale in run_dirs[keep_runs:]:
            try:
                shutil.rmtree(stale)
            except Exception as e:
                self.logger.warning("Failed to remove old Taiwan debug dir %s: %s", stale, e)

    def _ensure_debug_run_dir(self) -> Optional[str]:
        """Create a period-scoped debug directory lazily."""
        base_dir = getattr(config, 'TAIWAN_DEBUG_ARTIFACTS_DIR', None)
        if not base_dir:
            return None

        if self._debug_run_dir:
            return self._debug_run_dir

        period = (self.run_status or {}).get('data_period') or datetime.now().strftime('%Y-%m')
        run_label = datetime.now().strftime('run_%Y%m%d_%H%M%S')
        run_dir = os.path.join(base_dir, period, run_label)
        os.makedirs(run_dir, exist_ok=True)
        self._debug_run_dir = run_dir
        return run_dir

    def _capture_debug_artifacts(
        self,
        hs_code: str,
        reason_code: str,
        message: str,
        detail: Optional[Dict] = None,
    ) -> None:
        """Save screenshot/html/meta for failed Taiwan interactions."""
        run_dir = self._ensure_debug_run_dir()
        if not run_dir:
            return

        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        hs_token = hs_code.replace('.', '') if hs_code else 'preflight'
        stem = f"{ts}_{reason_code}_{hs_token}"

        meta = {
            'timestamp': datetime.now().isoformat(),
            'period': (self.run_status or {}).get('data_period'),
            'hs_code': hs_code,
            'reason_code': reason_code,
            'message': message,
            'detail': detail or {},
        }

        try:
            meta_path = os.path.join(run_dir, f"{stem}.json")
            with open(meta_path, 'w', encoding='utf-8') as f:
                json.dump(meta, f, indent=2, ensure_ascii=False, sort_keys=True)
            self.run_status['artifact_paths'].append(meta_path)
        except Exception as e:
            self.logger.warning("Failed to write Taiwan debug metadata: %s", e)

        if self.driver is None:
            return

        try:
            html_path = os.path.join(run_dir, f"{stem}.html")
            with open(html_path, 'w', encoding='utf-8') as f:
                f.write(self.driver.page_source or '')
            self.run_status['artifact_paths'].append(html_path)
        except Exception as e:
            self.logger.warning("Failed to write Taiwan debug HTML: %s", e)

        try:
            screenshot_path = os.path.join(run_dir, f"{stem}.png")
            self.driver.save_screenshot(screenshot_path)
            self.run_status['artifact_paths'].append(screenshot_path)
        except Exception as e:
            self.logger.warning("Failed to write Taiwan debug screenshot: %s", e)

    def _load_portal_page(self) -> None:
        """Load GA30 portal and ensure required script context is ready."""
        self._init_driver()
        self.driver.get(self.portal_url)
        wait = WebDriverWait(self.driver, config.SELENIUM_TIMEOUT)
        try:
            wait.until(lambda d: d.execute_script("return typeof check === 'function';"))
        except TimeoutException as e:
            raise TaiwanScrapeError(
                reason_code='portal_timeout',
                message='Timed out waiting for Taiwan GA30 page initialization',
                transient=True,
                detail={'stage': 'load_portal_page'},
            ) from e

    def _run_portal_preflight(self, year: int, month: int) -> None:
        """Run one lightweight preflight for selectors + captcha endpoint behavior."""
        self._load_portal_page()

        result = self.driver.execute_script(
            """
            return (function(requiredSelectors){
                var missing = [];
                for (var i = 0; i < requiredSelectors.length; i++) {
                    if (!document.querySelector(requiredSelectors[i])) {
                        missing.push(requiredSelectors[i]);
                    }
                }

                var hasCheck = (typeof check === 'function');
                var captcha = '';
                var captchaError = '';

                try {
                    var req1 = new XMLHttpRequest();
                    req1.open('GET', '/APGA/Captcha_validNumGenerate?time=' + Date.now(), false);
                    req1.send(null);

                    var req2 = new XMLHttpRequest();
                    req2.open('GET', '/APGA/Captcha_getCaptchaCode', false);
                    req2.send(null);
                    try {
                        var raw = JSON.parse(req2.responseText).msg || '';
                        captcha = raw.replace(/%20/g, '');
                    } catch (parseErr) {
                        captchaError = 'captcha-parse-failed:' + String(parseErr);
                    }
                } catch (e) {
                    captchaError = String(e);
                }

                return {
                    hasCheck: hasCheck,
                    missing: missing,
                    captcha: captcha,
                    captchaError: captchaError
                };
            })(arguments[0]);
            """,
            self._REQUIRED_SELECTORS,
        )

        if not result:
            raise TaiwanScrapeError(
                reason_code='unexpected_page_state',
                message='Taiwan preflight returned empty result',
                transient=True,
                detail={'stage': 'preflight'},
            )

        missing = result.get('missing') or []
        if missing or not result.get('hasCheck'):
            if not result.get('hasCheck'):
                missing.append('function:check')
            raise TaiwanScrapeError(
                reason_code='dom_selector_changed',
                message=f"Taiwan preflight missing selectors/hooks: {missing}",
                transient=False,
                detail={'missing': missing, 'stage': 'preflight'},
            )

        captcha = (result.get('captcha') or '').strip()
        if not captcha:
            raise TaiwanScrapeError(
                reason_code='captcha_failed',
                message='Taiwan preflight could not obtain captcha code',
                transient=True,
                detail={'captchaError': result.get('captchaError'), 'stage': 'preflight'},
            )

        self.run_status['preflight_ok'] = True
        self.logger.info(
            "Taiwan preflight OK for %04d-%02d (captcha sample length=%d)",
            year,
            month,
            len(captcha),
        )

    def _submit_query(self, hs_code_clean: str, year: int, month: int) -> Dict:
        """Populate GA30 form controls and submit query in-page."""
        result = self.driver.execute_script(
            """
            return (function (targetYear, targetMonth, code) {
                function setValue(selector, value) {
                    var el = document.querySelector(selector);
                    if (!el) return false;
                    el.value = String(value);
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                    return true;
                }
                function setChecked(selector) {
                    var el = document.querySelector(selector);
                    if (!el) return false;
                    el.checked = true;
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                    return true;
                }

                var ok = true;
                var missing = [];
                function req(selector, applyFn) {
                    if (!document.querySelector(selector)) {
                        missing.push(selector);
                        ok = false;
                        return false;
                    }
                    return applyFn();
                }

                ok = req('#ExportTotal', function(){ return setChecked('#ExportTotal'); }) && ok;
                ok = req('#REPORT_TYPE_0', function(){ return setChecked('#REPORT_TYPE_0'); }) && ok;
                ok = req('#START_YEAR', function(){ return setValue('#START_YEAR', targetYear); }) && ok;
                ok = req('#END_YEAR', function(){ return setValue('#END_YEAR', targetYear); }) && ok;

                var sm = document.querySelector('#START_MONTH');
                if (sm) {
                    sm.innerHTML = '';
                    for (var i = 1; i <= 12; i++) {
                        var o = document.createElement('option');
                        o.value = String(i);
                        o.textContent = String(i);
                        sm.appendChild(o);
                    }
                    sm.value = String(targetMonth);
                    sm.dispatchEvent(new Event('change', { bubbles: true }));
                } else {
                    missing.push('#START_MONTH');
                    ok = false;
                }

                var em = document.querySelector('#END_MONTH');
                if (em) {
                    em.innerHTML = '';
                    for (var j = 1; j <= 12; j++) {
                        var o2 = document.createElement('option');
                        o2.value = String(j);
                        o2.textContent = String(j);
                        em.appendChild(o2);
                    }
                    em.value = String(targetMonth);
                    em.dispatchEvent(new Event('change', { bubbles: true }));
                } else {
                    missing.push('#END_MONTH');
                    ok = false;
                }

                ok = req('#HS_TYPE_2', function(){ return setChecked('#HS_TYPE_2'); }) && ok;
                ok = req('#goodsCodeValue', function(){ return setValue('#goodsCodeValue', code); }) && ok;

                ok = req('#COUNTRY_TYPE_0', function(){ return setChecked('#COUNTRY_TYPE_0'); }) && ok;
                ok = req('#Statistics1', function(){ return setChecked('#Statistics1'); }) && ok;
                ok = req('#EXPORT_TYPE_1', function(){ return setChecked('#EXPORT_TYPE_1'); }) && ok;

                var captcha = '';
                var captchaError = '';
                try {
                    var req1 = new XMLHttpRequest();
                    req1.open('GET', '/APGA/Captcha_validNumGenerate?time=' + Date.now(), false);
                    req1.send(null);

                    var req2 = new XMLHttpRequest();
                    req2.open('GET', '/APGA/Captcha_getCaptchaCode', false);
                    req2.send(null);
                    var raw = '';
                    try {
                        raw = JSON.parse(req2.responseText).msg || '';
                    } catch (parseErr) {
                        captchaError = 'captcha-parse-failed:' + String(parseErr);
                    }
                    captcha = raw.replace(/%20/g, '');
                } catch (e) {
                    captchaError = String(e);
                }

                if (!captcha) {
                    ok = false;
                } else {
                    ok = req('#checkNo', function(){ return setValue('#checkNo', captcha); }) && ok;

                    var req3 = new XMLHttpRequest();
                    req3.open('GET', '/APGA/Captcha_checkCaptchaCode?checkCaptcha=' + encodeURIComponent(captcha) + '&language=english', false);
                    req3.send(null);
                }

                if (typeof check === 'function') {
                    check();
                } else {
                    missing.push('function:check');
                    ok = false;
                }

                return {
                    ok: ok,
                    missing: missing,
                    captcha: captcha,
                    captchaError: captchaError
                };
            })(arguments[0], arguments[1], arguments[2]);
            """,
            int(year),
            int(month),
            hs_code_clean,
        )

        if not result:
            raise TaiwanScrapeError(
                reason_code='unexpected_page_state',
                message='Taiwan submit script returned empty result',
                transient=True,
                detail={'stage': 'submit_query'},
            )

        missing = result.get('missing') or []
        if missing:
            raise TaiwanScrapeError(
                reason_code='dom_selector_changed',
                message=f"Taiwan submit missing selectors/hooks: {missing}",
                transient=False,
                detail={'missing': missing, 'stage': 'submit_query'},
            )

        captcha = (result.get('captcha') or '').strip()
        if not captcha:
            raise TaiwanScrapeError(
                reason_code='captcha_failed',
                message='Taiwan submit captcha retrieval failed',
                transient=True,
                detail={'captchaError': result.get('captchaError'), 'stage': 'submit_query'},
            )

        if not result.get('ok'):
            raise TaiwanScrapeError(
                reason_code='unexpected_page_state',
                message='Taiwan submit returned non-ok state',
                transient=True,
                detail={'submit_result': result, 'stage': 'submit_query'},
            )

        self.logger.info("Taiwan query submitted (captcha=%s)", captcha)
        return result

    def _classify_portal_message(self, message: str) -> Dict:
        """Classify portal message into stable reason codes."""
        msg = (message or '').strip()
        lower = msg.lower()
        if not msg:
            return {'reason_code': 'portal_no_rows', 'transient': False}

        if 'captcha' in lower or '驗證' in msg or '驗証' in msg:
            return {'reason_code': 'captcha_failed', 'transient': True}

        if '查無' in msg or '無資料' in msg or 'no data' in lower:
            return {'reason_code': 'portal_no_rows', 'transient': False}

        return {'reason_code': 'portal_message', 'transient': False}

    def _wait_for_results_or_raise(self, hs_code: str) -> None:
        """Wait for jqGrid rows or sys message and raise classified errors when empty."""
        wait = WebDriverWait(self.driver, config.SELENIUM_TIMEOUT)
        try:
            wait.until(
                lambda d: d.find_elements(By.CSS_SELECTOR, '#viewList tr.jqgrow')
                or (d.find_elements(By.CSS_SELECTOR, '#sysMsg')
                    and d.find_element(By.CSS_SELECTOR, '#sysMsg').text.strip())
            )
        except TimeoutException as e:
            raise TaiwanScrapeError(
                reason_code='portal_timeout',
                message=f"Taiwan result wait timed out for HS {hs_code}",
                transient=True,
                detail={'stage': 'wait_for_results'},
            ) from e

        rows = self.driver.find_elements(By.CSS_SELECTOR, '#viewList tr.jqgrow')
        if rows:
            return

        msg = ''
        msg_elems = self.driver.find_elements(By.CSS_SELECTOR, '#sysMsg')
        if msg_elems:
            msg = (msg_elems[0].text or '').strip()

        classified = self._classify_portal_message(msg)
        reason_code = classified['reason_code']
        transient = classified['transient']
        detail = {'portal_message': msg, 'stage': 'wait_for_results'}

        if msg:
            self.logger.warning("Taiwan portal message for HS %s: %s", hs_code, msg)
        else:
            self.logger.warning("Taiwan query returned no rows for HS %s", hs_code)

        raise TaiwanScrapeError(
            reason_code=reason_code,
            message=f"Taiwan query returned no rows for HS {hs_code}: {msg or 'no message'}",
            transient=transient,
            detail=detail,
        )

    def fetch_all_hs_codes(self, year: int, month: int) -> pd.DataFrame:
        """Fetch all Taiwan HS codes with preflight, classification, and fail-fast."""
        self._init_run_status(year, month)
        self._cleanup_old_debug_artifacts()

        if self.source_mode not in ('portal_selenium', 'auto'):
            self.logger.warning(
                "TAIWAN_SOURCE_MODE=%s is not implemented yet; using portal_selenium",
                self.source_mode,
            )

        # Preflight catches global portal/captcha breakage before iterating all HS codes.
        try:
            self._run_portal_preflight(year, month)
        except TaiwanScrapeError as e:
            self.run_status['status'] = 'failed'
            self.run_status['reason_code'] = e.reason_code
            self.run_status['reason_message'] = str(e)
            self.run_status['failed_hs_codes'] = list(config.HS_CODES.keys())
            self.run_status['failure_reasons'] = {e.reason_code: len(config.HS_CODES)}
            self._capture_debug_artifacts(
                hs_code='preflight',
                reason_code=e.reason_code,
                message=str(e),
                detail=e.detail,
            )
            self.logger.error("Taiwan preflight failed: %s", e)
            return self._create_empty_dataframe()
        except Exception as e:
            wrapped = TaiwanScrapeError(
                reason_code='unexpected_error',
                message=f"Taiwan preflight unexpected failure: {e}",
                transient=False,
                detail={'stage': 'preflight'},
            )
            self.run_status['status'] = 'failed'
            self.run_status['reason_code'] = wrapped.reason_code
            self.run_status['reason_message'] = str(wrapped)
            self.run_status['failed_hs_codes'] = list(config.HS_CODES.keys())
            self.run_status['failure_reasons'] = {wrapped.reason_code: len(config.HS_CODES)}
            self._capture_debug_artifacts(
                hs_code='preflight',
                reason_code=wrapped.reason_code,
                message=str(wrapped),
                detail=wrapped.detail,
            )
            self.logger.error("Taiwan preflight failed: %s", wrapped)
            return self._create_empty_dataframe()

        all_data = []
        max_attempts = max(int(getattr(config, 'TAIWAN_RETRY_HS_CODES', 2)), 1)

        # --- Canary probe: query smoke HS code to check if period is published ---
        canary_hs = getattr(config, 'TAIWAN_SMOKE_HS_CODE', '8542.31')
        self.logger.info("Taiwan canary probe: testing HS %s for %04d-%02d...", canary_hs, year, month)
        canary_ok = False
        try:
            canary_df = self.fetch_export_data(canary_hs, year, month)
            if canary_df is None or canary_df.empty:
                self.logger.info(
                    "Taiwan canary probe: HS %s returned no data for %04d-%02d; "
                    "period not published, skipping remaining HS codes",
                    canary_hs, year, month,
                )
                self._finalize_run_status()
                return self._create_empty_dataframe()
            self.logger.info("Taiwan canary probe: HS %s has data; proceeding with all codes", canary_hs)
            all_data.append(canary_df)
            self._mark_success(canary_hs)
            canary_ok = True
        except TaiwanScrapeError as e:
            if e.reason_code == 'portal_no_rows':
                self.logger.info(
                    "Taiwan canary probe: period not published (portal_no_rows); skipping",
                )
                self._finalize_run_status()
                return self._create_empty_dataframe()
            # Other errors (captcha, timeout) -- log but proceed with full scrape
            self.logger.warning("Taiwan canary probe non-fatal error (%s): %s", e.reason_code, e)
        except Exception as e:
            self.logger.warning("Taiwan canary probe unexpected error: %s; proceeding", e)
        # --- End canary probe ---

        for hs_code in config.HS_CODES.keys():
            if hs_code == canary_hs and canary_ok:
                continue  # Already fetched as canary
            self.logger.info("Fetching Taiwan data for HS %s...", hs_code)
            got_data = False

            for attempt in range(1, max_attempts + 1):
                try:
                    df = self.fetch_export_data(hs_code, year, month)
                    if df is not None and not df.empty:
                        all_data.append(df)
                        self._mark_success(hs_code)
                        self.logger.info("  -> Got %d records", len(df))
                        got_data = True
                    else:
                        no_rows = TaiwanScrapeError(
                            reason_code='portal_no_rows',
                            message=f"No Taiwan data returned for HS {hs_code}",
                            transient=False,
                            detail={'stage': 'fetch_export_data'},
                        )
                        self._record_failure(hs_code=hs_code, error=no_rows)
                        self.logger.warning("  -> No data returned for HS %s", hs_code)
                    break

                except TaiwanScrapeError as e:
                    self._record_failure(hs_code=hs_code, error=e)
                    self.logger.warning(
                        "  -> Taiwan HS %s attempt %d/%d failed (%s): %s",
                        hs_code,
                        attempt,
                        max_attempts,
                        e.reason_code,
                        e,
                    )
                    if e.transient and attempt < max_attempts:
                        time.sleep(min(1.5 * attempt, 5.0))
                        continue
                    break

                except Exception as e:
                    wrapped = TaiwanScrapeError(
                        reason_code='unexpected_error',
                        message=f"Unexpected Taiwan scrape exception for HS {hs_code}: {e}",
                        transient=False,
                        detail={'stage': 'fetch_export_data', 'raw_error': str(e)},
                    )
                    self._record_failure(hs_code=hs_code, error=wrapped)
                    self.logger.error("  -> %s", wrapped)
                    break

            if not got_data and self._should_fail_fast():
                threshold = int(getattr(config, 'TAIWAN_FAIL_FAST_THRESHOLD', 0))
                self.logger.error(
                    "Taiwan fail-fast triggered after repeated failures (threshold=%d).",
                    threshold,
                )
                break

            rate_limit_delay()

        self._finalize_run_status()

        if not all_data:
            return self._create_empty_dataframe()
        return pd.concat(all_data, ignore_index=True)

    def fetch_export_data(self, hs_code: str, year: int, month: int) -> pd.DataFrame:
        """
        Fetch Taiwan export data for a specific HS code and period.

        Args:
            hs_code: The HS code (e.g., "8542.31")
            year: Year (e.g., 2024)
            month: Month (1-12)

        Returns:
            DataFrame with export data
        """
        try:
            return self._fetch_via_selenium(hs_code, year, month)
        except Exception as e:
            if isinstance(e, TaiwanScrapeError):
                raise

            self.logger.error("Selenium scraping failed for %s: %s", hs_code, e)
            # Try API as fallback (future implementation)
            try:
                return self._fetch_via_api(hs_code, year, month)
            except NotImplementedError:
                self.logger.info("API fallback not available")
                raise TaiwanScrapeError(
                    reason_code='unexpected_error',
                    message=f"Taiwan selenium path failed for {hs_code}: {e}",
                    transient=False,
                    detail={'stage': 'fetch_export_data', 'raw_error': str(e)},
                ) from e

    def _fetch_via_selenium(self, hs_code: str, year: int, month: int) -> pd.DataFrame:
        """
        Scrape data from Taiwan Customs GA30 portal using Selenium.

        Captcha is solved within the same browser session before query submit.
        """
        hs_code_clean = hs_code.replace('.', '')

        try:
            self._load_portal_page()
            self._submit_query(hs_code_clean=hs_code_clean, year=year, month=month)
            self._wait_for_results_or_raise(hs_code=hs_code)

            data = self._parse_grid_rows(hs_code, year, month, hs_code_clean)
            if data:
                return pd.DataFrame([data])

            raise TaiwanScrapeError(
                reason_code='parse_failed',
                message=f"Taiwan grid rows not parseable for HS {hs_code}",
                transient=False,
                detail={'stage': 'parse_grid_rows'},
            )

        except TaiwanScrapeError:
            raise
        except Exception as e:
            raise TaiwanScrapeError(
                reason_code='unexpected_error',
                message=f"Error scraping Taiwan portal for HS {hs_code}: {e}",
                transient=False,
                detail={'stage': 'fetch_via_selenium', 'raw_error': str(e)},
            ) from e

    def _parse_grid_rows(
        self,
        hs_code: str,
        year: int,
        month: int,
        hs_code_clean: str,
    ) -> Optional[dict]:
        """
        Parse jqGrid results from the Taiwan GA30 page.

        Returns a dict with the export data or None if parsing fails.
        """
        try:
            headers = [
                h.text.strip()
                for h in self.driver.find_elements(By.CSS_SELECTOR, '#gbox_viewList .ui-jqgrid-htable th div')
                if h.text and h.text.strip()
            ]

            if not headers:
                self.logger.warning("Taiwan parser found no jqGrid headers")
                return None

            rows = self.driver.find_elements(By.CSS_SELECTOR, '#viewList tr.jqgrow')
            for row in rows:
                cells = [c.text.strip() for c in row.find_elements(By.TAG_NAME, 'td')]
                if not cells:
                    continue

                row_map = {}
                for idx, cell in enumerate(cells):
                    key = headers[idx] if idx < len(headers) else f'col_{idx}'
                    row_map[key] = cell

                code_value = row_map.get('Commodity Code', '')
                if code_value and code_value != hs_code_clean:
                    continue

                value_thousand = clean_numeric(row_map.get('Value(USD$ 1,000)'))
                if value_thousand is None:
                    continue

                quantity = clean_numeric(row_map.get('Quantity'))
                quantity_unit = row_map.get('Unit of Quantity')

                return self._create_record(
                    hs_code=hs_code,
                    year=year,
                    month=month,
                    export_value_usd=float(value_thousand) * 1000.0,
                    export_quantity=quantity,
                    quantity_unit=quantity_unit if quantity_unit else None,
                    yoy_change_pct=None,
                    mom_change_pct=None,
                )

            return None

        except Exception as e:
            self.logger.error("Error parsing Taiwan grid results: %s", e)
            return None

    def _submit_query_detailed(self, hs_code_clean: str, year: int, month: int) -> Dict:
        """Populate GA30 form using COUNTRY_TYPE_1 (Detailed) and submit."""
        result = self.driver.execute_script(
            """
            return (function (targetYear, targetMonth, code) {
                function setValue(selector, value) {
                    var el = document.querySelector(selector);
                    if (!el) return false;
                    el.value = String(value);
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                    return true;
                }
                function setChecked(selector) {
                    var el = document.querySelector(selector);
                    if (!el) return false;
                    el.checked = true;
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                    return true;
                }

                var ok = true;
                var missing = [];
                function req(selector, applyFn) {
                    if (!document.querySelector(selector)) {
                        missing.push(selector);
                        ok = false;
                        return false;
                    }
                    return applyFn();
                }

                ok = req('#ExportTotal', function(){ return setChecked('#ExportTotal'); }) && ok;
                ok = req('#REPORT_TYPE_0', function(){ return setChecked('#REPORT_TYPE_0'); }) && ok;
                ok = req('#START_YEAR', function(){ return setValue('#START_YEAR', targetYear); }) && ok;
                ok = req('#END_YEAR', function(){ return setValue('#END_YEAR', targetYear); }) && ok;

                var sm = document.querySelector('#START_MONTH');
                if (sm) {
                    sm.innerHTML = '';
                    for (var i = 1; i <= 12; i++) {
                        var o = document.createElement('option');
                        o.value = String(i); o.textContent = String(i); sm.appendChild(o);
                    }
                    sm.value = String(targetMonth);
                    sm.dispatchEvent(new Event('change', { bubbles: true }));
                } else { missing.push('#START_MONTH'); ok = false; }

                var em = document.querySelector('#END_MONTH');
                if (em) {
                    em.innerHTML = '';
                    for (var j = 1; j <= 12; j++) {
                        var o2 = document.createElement('option');
                        o2.value = String(j); o2.textContent = String(j); em.appendChild(o2);
                    }
                    em.value = String(targetMonth);
                    em.dispatchEvent(new Event('change', { bubbles: true }));
                } else { missing.push('#END_MONTH'); ok = false; }

                ok = req('#HS_TYPE_2', function(){ return setChecked('#HS_TYPE_2'); }) && ok;
                ok = req('#goodsCodeValue', function(){ return setValue('#goodsCodeValue', code); }) && ok;

                // KEY: use Detailed mode instead of World
                ok = req('#COUNTRY_TYPE_1', function(){ return setChecked('#COUNTRY_TYPE_1'); }) && ok;

                ok = req('#Statistics1', function(){ return setChecked('#Statistics1'); }) && ok;
                ok = req('#EXPORT_TYPE_1', function(){ return setChecked('#EXPORT_TYPE_1'); }) && ok;

                var captcha = '';
                var captchaError = '';
                try {
                    var req1 = new XMLHttpRequest();
                    req1.open('GET', '/APGA/Captcha_validNumGenerate?time=' + Date.now(), false);
                    req1.send(null);
                    var req2 = new XMLHttpRequest();
                    req2.open('GET', '/APGA/Captcha_getCaptchaCode', false);
                    req2.send(null);
                    var raw = '';
                    try { raw = JSON.parse(req2.responseText).msg || ''; }
                    catch (parseErr) { captchaError = 'captcha-parse-failed:' + String(parseErr); }
                    captcha = raw.replace(/%20/g, '');
                } catch (e) { captchaError = String(e); }

                if (!captcha) {
                    ok = false;
                } else {
                    ok = req('#checkNo', function(){ return setValue('#checkNo', captcha); }) && ok;
                    var req3 = new XMLHttpRequest();
                    req3.open('GET', '/APGA/Captcha_checkCaptchaCode?checkCaptcha=' + encodeURIComponent(captcha) + '&language=english', false);
                    req3.send(null);
                }

                if (typeof check === 'function') { check(); }
                else { missing.push('function:check'); ok = false; }

                return { ok: ok, missing: missing, captcha: captcha, captchaError: captchaError };
            })(arguments[0], arguments[1], arguments[2]);
            """,
            int(year),
            int(month),
            hs_code_clean,
        )

        if not result:
            raise TaiwanScrapeError(
                reason_code='unexpected_page_state',
                message='Taiwan detailed submit returned empty result',
                transient=True,
                detail={'stage': 'submit_query_detailed'},
            )

        missing = result.get('missing') or []
        if missing:
            raise TaiwanScrapeError(
                reason_code='dom_selector_changed',
                message=f"Taiwan detailed submit missing selectors: {missing}",
                transient=False,
                detail={'missing': missing, 'stage': 'submit_query_detailed'},
            )

        captcha = (result.get('captcha') or '').strip()
        if not captcha:
            raise TaiwanScrapeError(
                reason_code='captcha_failed',
                message='Taiwan detailed submit captcha retrieval failed',
                transient=True,
                detail={'captchaError': result.get('captchaError'), 'stage': 'submit_query_detailed'},
            )

        if not result.get('ok'):
            raise TaiwanScrapeError(
                reason_code='unexpected_page_state',
                message='Taiwan detailed submit returned non-ok state',
                transient=True,
                detail={'submit_result': result, 'stage': 'submit_query_detailed'},
            )

        self.logger.info("Taiwan detailed query submitted for HS %s (captcha=%s)", hs_code_clean, captcha)
        return result

    def _parse_detailed_grid_all_pages(
        self,
        hs_code: str,
        year: int,
        month: int,
    ) -> list:
        """Parse all pages of Detailed-mode jqGrid results into country records."""
        country_name_map = getattr(config, 'TAIWAN_COUNTRY_NAME_MAP', {})
        all_records = []

        # Get pagination info
        try:
            page_info = self.driver.execute_script("""
                return {
                    records: $('#viewList').jqGrid('getGridParam', 'records'),
                    lastpage: $('#viewList').jqGrid('getGridParam', 'lastpage'),
                    page: $('#viewList').jqGrid('getGridParam', 'page')
                };
            """)
        except Exception:
            page_info = {'records': 0, 'lastpage': 1, 'page': 1}

        total_records = page_info.get('records', 0)
        last_page = page_info.get('lastpage', 1)
        self.logger.info(
            "Taiwan detailed grid: %d records across %d pages for HS %s",
            total_records, last_page, hs_code,
        )

        for page_num in range(1, last_page + 1):
            if page_num > 1:
                # Navigate to next page and wait for grid reload via JS
                self.driver.execute_script(
                    "$('#viewList').jqGrid('setGridParam', {page: %d}).trigger('reloadGrid');" % page_num
                )
                time.sleep(3)

            # Extract all row data via JavaScript to avoid stale element issues
            page_rows = self.driver.execute_script("""
                var rows = document.querySelectorAll('#viewList tr.jqgrow');
                var result = [];
                rows.forEach(function(r) {
                    var cells = r.querySelectorAll('td');
                    if (cells.length >= 6) {
                        result.push({
                            country: cells[4].textContent.trim(),
                            value: cells[5].textContent.trim()
                        });
                    }
                });
                return result;
            """)

            if not page_rows:
                continue

            for row_data in page_rows:
                country_name = row_data.get('country', '')
                value_str = row_data.get('value', '')

                country_code = country_name_map.get(country_name)
                if not country_code:
                    for name, code in country_name_map.items():
                        if name.lower() == country_name.lower():
                            country_code = code
                            break
                if not country_code:
                    self.logger.debug("Taiwan detailed: unmapped country '%s', skipping", country_name)
                    continue

                value_thousand = clean_numeric(value_str)
                if value_thousand is None or value_thousand == 0:
                    continue

                record = self._create_record(
                    hs_code=hs_code,
                    year=year,
                    month=month,
                    export_value_usd=float(value_thousand) * 1000.0,
                    export_quantity=None,
                    quantity_unit=None,
                    yoy_change_pct=None,
                    mom_change_pct=None,
                )
                record['country'] = f"Taiwan-{country_code}"
                all_records.append(record)

        return all_records

    def fetch_export_data_detailed(self, hs_code: str, year: int, month: int) -> pd.DataFrame:
        """
        Fetch Taiwan per-country export data using COUNTRY_TYPE_1 (Detailed mode).

        Returns DataFrame with country=Taiwan-<CC> rows.
        """
        hs_code_clean = hs_code.replace('.', '')

        try:
            self._load_portal_page()
            self._submit_query_detailed(hs_code_clean=hs_code_clean, year=year, month=month)
            self._wait_for_results_or_raise(hs_code=hs_code)

            records = self._parse_detailed_grid_all_pages(hs_code, year, month)
            if records:
                self.logger.info("Taiwan detailed: got %d country rows for HS %s", len(records), hs_code)
                return pd.DataFrame(records)

            self.logger.warning("Taiwan detailed: no parseable country rows for HS %s", hs_code)
            return self._create_empty_dataframe()

        except TaiwanScrapeError:
            raise
        except Exception as e:
            raise TaiwanScrapeError(
                reason_code='unexpected_error',
                message=f"Taiwan detailed scrape error for HS {hs_code}: {e}",
                transient=False,
                detail={'stage': 'fetch_export_data_detailed', 'raw_error': str(e)},
            ) from e

    def fetch_all_hs_codes_detailed(self, year: int, month: int) -> pd.DataFrame:
        """
        Fetch per-country detail for all HS codes using Detailed mode.

        Should be called AFTER the aggregate fetch (fetch_all_hs_codes).
        Returns DataFrame with country=Taiwan-<CC> rows.
        """
        self.logger.info("Starting Taiwan detailed (per-country) scrape for %04d-%02d...", year, month)
        all_data = []
        max_attempts = max(int(getattr(config, 'TAIWAN_RETRY_HS_CODES', 2)), 1)

        for hs_code in config.HS_CODES.keys():
            self.logger.info("Fetching Taiwan detailed data for HS %s...", hs_code)

            for attempt in range(1, max_attempts + 1):
                try:
                    df = self.fetch_export_data_detailed(hs_code, year, month)
                    if df is not None and not df.empty:
                        all_data.append(df)
                        self.logger.info("  -> Got %d country records", len(df))
                    else:
                        self.logger.warning("  -> No detailed data for HS %s", hs_code)
                    break

                except TaiwanScrapeError as e:
                    self.logger.warning(
                        "  -> Taiwan detailed HS %s attempt %d/%d failed (%s): %s",
                        hs_code, attempt, max_attempts, e.reason_code, e,
                    )
                    if e.transient and attempt < max_attempts:
                        time.sleep(min(1.5 * attempt, 5.0))
                        continue
                    break

                except Exception as e:
                    self.logger.error("  -> Taiwan detailed unexpected error for HS %s: %s", hs_code, e)
                    break

            rate_limit_delay()

        if not all_data:
            self.logger.warning("Taiwan detailed scrape returned no data")
            return self._create_empty_dataframe()

        result = pd.concat(all_data, ignore_index=True)
        self.logger.info("Taiwan detailed scrape complete: %d total country rows", len(result))
        return result

    def _fetch_via_api(self, hs_code: str, year: int, month: int) -> pd.DataFrame:
        """
        Fetch data via data.gov.tw API (future implementation).

        Dataset 6053 is aggregate monthly totals and not HS-level, so this
        fallback remains intentionally unimplemented for HS-strict mode.
        """
        raise NotImplementedError("Taiwan API not yet available for HS-level monthly data")


# Alternative approach: Scrape from English portal if available
class TaiwanEnglishScraper(TaiwanCustomsScraper):
    """
    Alternative scraper using the English version of Taiwan Customs portal.
    May have different URL structure and form elements.
    """

    def __init__(self):
        super().__init__()
        # English portal URL (if available)
        self.portal_url = "https://portal.sw.nat.gov.tw/APGA/GA30E?lang=en"
