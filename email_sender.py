"""
Email sender for customs export data reports.

Sends HTML reports with inline charts and CSV attachments.
Outlook-compatible: table-based layout, inline styles throughout.
"""
import os
import smtplib
import logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email.mime.image import MIMEImage
from email import encoders
from typing import Dict, List, Optional
from datetime import datetime
import warnings
import pandas as pd

import config
from utils import format_currency, format_change

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Color palette — professional navy / corporate blue
# ---------------------------------------------------------------------------
_C = {
    'header_bg': '#1a1a2e',       # near-black navy
    'header_text': '#ffffff',
    'accent': '#0066cc',          # corporate blue
    'text': '#1a1a1a',
    'text2': '#555555',
    'muted': '#888888',
    'border': '#e0e0e0',
    'th_bg': '#2c3e50',           # dark slate table header
    'th_text': '#ffffff',
    'alt_row': '#f8f9fa',
    'pos': '#0d7a3e',             # green
    'neg': '#c0392b',             # red
    'card_bg': '#f7f9fc',
    'card_border': '#d0d7e2',
    'pill_ok_bg': '#e6f4ea',
    'pill_ok_text': '#0d7a3e',
    'pill_warn_bg': '#fef3e0',
    'pill_warn_text': '#e67e22',
    'pill_fail_bg': '#fce8e6',
    'pill_fail_text': '#c0392b',
    'pill_off_bg': '#f1f1f1',
    'pill_off_text': '#888888',
    'footer_bg': '#f8f9fa',
}

# Base font stack (safe for Outlook + web + mobile)
_FONT = "Arial, Helvetica, sans-serif"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _arrow(value) -> str:
    """Format a percentage change with directional arrow and color, inline-styled."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return f'<span style="color:{_C["muted"]};">N/A</span>'
    if value > 0:
        arrow = '&#9650; '  # up triangle
        color = _C['pos']
    elif value < 0:
        arrow = '&#9660; '  # down triangle
        color = _C['neg']
    else:
        arrow = ''
        color = _C['text2']
    sign = '+' if value >= 0 else ''
    return f'<span style="color:{color};font-weight:bold;">{arrow}{sign}{value:.1f}%</span>'


def _pill(status: str) -> str:
    """Outlook-safe inline status pill."""
    m = {
        'available':  (_C['pill_ok_bg'],   _C['pill_ok_text'],   'Available'),
        'partial':    (_C['pill_warn_bg'], _C['pill_warn_text'], 'Partial'),
        'failed':     (_C['pill_fail_bg'], _C['pill_fail_text'], 'Failed'),
        'disabled':   (_C['pill_off_bg'],  _C['pill_off_text'],  'Disabled'),
        'no_data':    (_C['pill_off_bg'],  _C['pill_off_text'],  'Not Available'),
    }
    bg, fg, label = m.get(status, m['no_data'])
    return (
        f'<span style="background-color:{bg};color:{fg};'
        f'font-size:11px;font-weight:bold;padding:2px 8px;'
        f'mso-line-height-rule:exactly;line-height:18px;">{label}</span>'
    )


def _divider() -> str:
    """Outlook-safe horizontal divider using a table."""
    return (
        f'<table width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="margin:24px 0 20px 0;">'
        f'<tr><td style="border-top:1px solid {_C["border"]};font-size:1px;line-height:1px;">'
        f'&nbsp;</td></tr></table>'
    )


def _section_heading(text: str) -> str:
    """Outlook-safe section heading with blue underline."""
    return (
        f'<table width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="margin:0 0 14px 0;">'
        f'<tr><td style="font-family:{_FONT};font-size:17px;font-weight:bold;'
        f'color:{_C["text"]};padding-bottom:8px;'
        f'border-bottom:2px solid {_C["accent"]};">{text}</td></tr></table>'
    )


def _sub_heading(text: str) -> str:
    """Outlook-safe sub-heading."""
    return (
        f'<p style="font-family:{_FONT};font-size:15px;font-weight:bold;'
        f'color:{_C["text"]};margin:18px 0 10px 0;">{text}</p>'
    )


def _detect_country_period(data: pd.DataFrame, country_prefix: str) -> Optional[str]:
    """Detect the latest data period present for a given country in the DataFrame."""
    if data is None or data.empty:
        return None
    country_rows = data[data['country'].astype(str).str.startswith(country_prefix, na=False)]
    if country_rows.empty:
        return None
    periods = country_rows['data_period'].dropna().unique()
    if len(periods) == 0:
        return None
    return sorted(periods)[-1]


def _chart_img(cid: str, alt: str) -> str:
    return (
        f'<p style="text-align:center;margin:16px 0;">'
        f'<img src="cid:{cid}" alt="{alt}" style="max-width:100%;height:auto;" '
        f'width="700"></p>'
    )


def _weighted_yoy(period_data: pd.DataFrame, total: float):
    """Compute export-value-weighted average YoY for a period slice."""
    if period_data.empty or 'yoy_change_pct' not in period_data.columns or total <= 0:
        return None
    vals = period_data.dropna(subset=['yoy_change_pct', 'export_value_usd'])
    if vals.empty:
        return None
    w = vals['export_value_usd'].abs()
    if w.sum() <= 0:
        return None
    return (vals['yoy_change_pct'] * w).sum() / w.sum()


# ---------------------------------------------------------------------------
# HTML building blocks (all Outlook-safe, inline-styled)
# ---------------------------------------------------------------------------
def _html_open() -> str:
    return (
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml">\n'
        '<head>\n'
        '<meta charset="UTF-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        '<!--[if mso]><style>table{border-collapse:collapse;}</style><![endif]-->\n'
        '</head>\n'
        f'<body style="margin:0;padding:0;background-color:#f4f5f7;'
        f'font-family:{_FONT};font-size:14px;color:{_C["text"]};">'
    )


def _build_coverage_line(
    tw_period: Optional[str], tw_avail: str,
    kr_period: Optional[str], kr_avail: str,
    period: str,
) -> str:
    """Single-line coverage summary with status pills."""
    return (
        f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
        f'style="margin:18px 0 6px 0;">'
        f'<tr><td style="font-family:{_FONT};font-size:13px;color:{_C["text2"]};line-height:1.7;">'
        f'<strong>Period:</strong> {period}'
        f'&nbsp;&nbsp;&nbsp;'
        f'<strong>Taiwan</strong> ({tw_period or "N/A"}) {_pill(tw_avail)}'
        f'&nbsp;&nbsp;&nbsp;'
        f'<strong>Korea</strong> ({kr_period or "N/A"}) {_pill(kr_avail)}'
        f'</td></tr></table>'
    )


def _build_category_yoy_table(
    taiwan_data: pd.DataFrame,
    korea_data: pd.DataFrame,
    period: str,
) -> str:
    """Build the Top YoY Changes table aggregated by CATEGORY_GROUPS.

    Each row is one category group for one country.  HS codes within a group
    are summed for Value and weighted-averaged for YoY.  HS codes not in any
    group appear as "Other" rows.  Sorted by country alpha (Korea first),
    then |YoY| descending.
    """
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', category=FutureWarning, message='.*empty or all-NA.*')
        combined = pd.concat([taiwan_data, korea_data], ignore_index=True)

    # Only aggregate-level rows (exclude detail rows like Taiwan-MY, Korea-CN)
    period_data = combined[
        (combined['data_period'] == period) &
        (~combined['country'].astype(str).str.contains('-', na=False))
    ].copy()

    if period_data.empty:
        return (
            f'<p style="color:{_C["muted"]};font-style:italic;font-size:13px;">'
            f'No data available for this period.</p>'
        )

    period_data['yoy_change_pct'] = pd.to_numeric(
        period_data['yoy_change_pct'], errors='coerce'
    )
    period_data['export_value_usd'] = pd.to_numeric(
        period_data['export_value_usd'], errors='coerce'
    )

    # Build HS-to-group mapping.  An HS code can belong to multiple groups;
    # collect ALL group memberships so a single HS row can contribute to each.
    hs_to_groups: Dict[str, List[str]] = {}
    for group_name, codes in config.CATEGORY_GROUPS.items():
        for code in codes:
            hs_to_groups.setdefault(code, []).append(group_name)

    # Track which HS codes are covered by at least one group
    covered_hs_codes = set(hs_to_groups.keys())

    # Accumulate per (country, group)
    agg: Dict[tuple, dict] = {}  # (country, group) -> {value, weighted_yoy_num, weight}

    for _, row in period_data.iterrows():
        country = row['country']
        hs = row['hs_code']
        val = row['export_value_usd']
        yoy = row['yoy_change_pct']

        groups = hs_to_groups.get(hs, [])
        if not groups:
            groups = ['Other']

        for grp in groups:
            key = (country, grp)
            if key not in agg:
                agg[key] = {'value': 0.0, 'weighted_yoy_num': 0.0, 'weight': 0.0}
            if pd.notna(val):
                agg[key]['value'] += val
            if pd.notna(yoy) and pd.notna(val) and abs(val) > 0:
                agg[key]['weighted_yoy_num'] += yoy * abs(val)
                agg[key]['weight'] += abs(val)

    # Build rows list
    rows_data = []
    for (country, group), vals in agg.items():
        w_yoy = None
        if vals['weight'] > 0:
            w_yoy = vals['weighted_yoy_num'] / vals['weight']
        rows_data.append({
            'country': country,
            'category': group,
            'value': vals['value'],
            'yoy': w_yoy,
        })

    # Sort: country alpha (Korea < Taiwan), then |YoY| descending
    def sort_key(r):
        abs_yoy = abs(r['yoy']) if r['yoy'] is not None else -1
        return (r['country'], -abs_yoy)

    rows_data.sort(key=sort_key)

    # Render table
    th = (
        f'<th style="background-color:{_C["th_bg"]};color:{_C["th_text"]};padding:9px 10px;'
        f'text-align:left;font-size:12px;font-weight:bold;text-transform:uppercase;letter-spacing:0.4px;">'
    )
    th_r = th.replace('text-align:left', 'text-align:right')

    html_rows = []
    prev_country = None
    for i, r in enumerate(rows_data):
        bg = f' bgcolor="{_C["alt_row"]}"' if i % 2 == 1 else ''
        bd = f'border-bottom:1px solid {_C["border"]}'

        # Visual separator between countries
        country_separator = ''
        if prev_country is not None and r['country'] != prev_country:
            country_separator = (
                f'<tr><td colspan="4" style="border-bottom:2px solid {_C["accent"]};'
                f'font-size:1px;line-height:1px;">&nbsp;</td></tr>'
            )
            # Reset alternating row color after separator
            bg = ''

        prev_country = r['country']

        val_str = format_currency(r['value']) if r['value'] else 'N/A'
        yoy_str = _arrow(r['yoy'])

        html_rows.append(
            f'{country_separator}'
            f'<tr{bg}>'
            f'<td style="padding:8px 10px;{bd};font-weight:bold;">{r["country"]}</td>'
            f'<td style="padding:8px 10px;{bd};">{r["category"]}</td>'
            f'<td style="padding:8px 10px;{bd};text-align:right;font-variant-numeric:tabular-nums;'
            f'mso-number-format:\\@;">{val_str}</td>'
            f'<td style="padding:8px 10px;{bd};text-align:right;">{yoy_str}</td>'
            f'</tr>'
        )

    return (
        f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
        f'style="border-collapse:collapse;font-size:13px;margin:12px 0 16px 0;">'
        f'<tr>{th}Country</th>{th}Category</th>{th_r}Value (USD)</th>{th_r}YoY Change</th></tr>'
        + ''.join(html_rows)
        + '</table>'
    )


# ---------------------------------------------------------------------------
# Main report builder
# ---------------------------------------------------------------------------
def create_html_report(
    taiwan_data: pd.DataFrame,
    korea_data: pd.DataFrame,
    korea_detail_data: Optional[pd.DataFrame],
    period: str,
    charts: Dict[str, bytes],
    taiwan_status: Optional[Dict] = None,
    taiwan_full_data: Optional[pd.DataFrame] = None,
) -> str:
    """Create Outlook-compatible professional HTML email report.

    Layout:
      1. Header bar
      2. Brief coverage line (period + availability pills)
      3. Top YoY Changes -- All Categories (BOTH table, grouped)
      4. Taiwan -- Exports by Destination (3 group x country charts)
      5. Korea -- Exports by Destination (3 group x country charts)
      6. Footer
    """

    # --- Per-country availability ---
    taiwan_period = _detect_country_period(taiwan_data, 'Taiwan')
    korea_period = _detect_country_period(korea_data, 'Korea')

    taiwan_has_data = (
        taiwan_period == period
        and taiwan_data is not None
        and not taiwan_data[taiwan_data['data_period'] == period].empty
    )
    korea_has_data = (
        korea_period == period
        and korea_data is not None
        and not korea_data[korea_data['data_period'] == period].empty
    )

    tw_status_str = str((taiwan_status or {}).get('status', '')).lower()
    if not config.ENABLE_TAIWAN or tw_status_str == 'disabled':
        tw_avail = 'disabled'
    elif tw_status_str == 'failed':
        tw_avail = 'failed'
    elif tw_status_str == 'partial':
        tw_avail = 'partial'
    elif taiwan_has_data:
        tw_avail = 'available'
    else:
        tw_avail = 'no_data'

    kr_avail = 'available' if korea_has_data else (
        'disabled' if not config.ENABLE_KOREA else 'no_data'
    )

    # Pretty period label for header (e.g. "Feb 2026")
    try:
        dt = datetime.strptime(period, '%Y-%m')
        period_label = dt.strftime('%b %Y')
    except ValueError:
        period_label = period

    gen = datetime.now().strftime('%Y-%m-%d %H:%M')

    # --- Build sections ---
    parts = []
    parts.append(_html_open())

    # Outer wrapper: fluid width on mobile, fixed 780 on Outlook desktop via MSO
    parts.append(
        f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
        f'style="background-color:#f4f5f7;">'
        f'<tr><td align="center" style="padding:0;">'
        f'<!--[if mso]><table cellpadding="0" cellspacing="0" border="0" width="780">'
        f'<tr><td><![endif]-->'
        f'<table cellpadding="0" cellspacing="0" border="0" '
        f'style="max-width:780px;width:100%;background-color:#ffffff;">'
    )

    # ================================================================
    # 1. HEADER
    # ================================================================
    parts.append(
        f'<tr><td style="background-color:{_C["header_bg"]};padding:24px 30px 20px 30px;">'
        f'<p style="margin:0 0 4px 0;font-family:{_FONT};font-size:20px;'
        f'font-weight:bold;color:{_C["header_text"]};">'
        f'Customs Export Data Report &mdash; Taiwan &amp; South Korea</p>'
        f'<p style="margin:0;font-family:{_FONT};font-size:13px;color:#a0a8c0;">'
        f'{period_label}'
        f'&nbsp;&nbsp;|&nbsp;&nbsp;Generated {gen}</p>'
        f'</td></tr>'
    )

    # CONTENT area
    parts.append(
        f'<tr><td style="padding:0 30px 30px 30px;font-family:{_FONT};'
        f'font-size:14px;color:{_C["text"]};line-height:1.55;">'
    )

    # ================================================================
    # 2. Brief coverage line
    # ================================================================
    parts.append(_build_coverage_line(
        taiwan_period, tw_avail, korea_period, kr_avail, period,
    ))

    # ================================================================
    # 3. Top YoY Changes -- All Categories (BOTH table)
    # ================================================================
    parts.append(_divider())
    parts.append(_section_heading('Top YoY Changes &mdash; All Categories'))
    parts.append(_build_category_yoy_table(taiwan_data, korea_data, period))

    # ================================================================
    # 4. Taiwan -- Exports by Destination (3 charts)
    # ================================================================
    tw_group_charts = [
        ('taiwan_ai_server_by_country', 'taiwan_ai_server_by_country_chart',
         'AI Server &amp; Processor', config.TAIWAN_CHART_GROUPS.get('AI Server / Processor', [])),
        ('taiwan_abf_by_country', 'taiwan_abf_by_country_chart',
         'ABF Substrates', config.TAIWAN_CHART_GROUPS.get('ABF Substrates', [])),
        ('taiwan_ccl_glass_by_country', 'taiwan_ccl_glass_by_country_chart',
         'CCL &amp; Glass', config.TAIWAN_CHART_GROUPS.get('CCL & Glass', [])),
    ]
    has_tw_charts = any(cname in charts for cname, _, _, _ in tw_group_charts)

    parts.append(_divider())
    parts.append(_section_heading('Taiwan &mdash; Exports by Destination'))

    if has_tw_charts:
        for cname, cid, title, destinations in tw_group_charts:
            if cname in charts:
                dest_str = ', '.join(destinations) if destinations else ''
                parts.append(_sub_heading(title))
                if dest_str:
                    parts.append(
                        f'<p style="font-family:{_FONT};font-size:12px;color:{_C["muted"]};'
                        f'margin:-6px 0 8px 0;">Destinations: {dest_str}</p>'
                    )
                parts.append(_chart_img(cid, title))
    else:
        parts.append(
            f'<p style="color:{_C["muted"]};font-style:italic;font-size:13px;margin:14px 0;">'
            f'No Taiwan per-destination chart data available for this period.</p>'
        )

    # ================================================================
    # 5. Korea -- Exports by Destination (3 charts)
    # ================================================================
    kr_group_charts = [
        ('korea_memory_by_country', 'korea_memory_by_country_chart',
         'Memory (DRAM, NAND)', config.KOREA_CHART_GROUPS.get('Memory (DRAM, NAND)', [])),
        ('korea_server_by_country', 'korea_server_by_country_chart',
         'Server Products', config.KOREA_CHART_GROUPS.get('Server Products', [])),
        ('korea_equipment_by_country', 'korea_equipment_by_country_chart',
         'Semiconductor Equipment', config.KOREA_CHART_GROUPS.get('Semiconductor Equipment', [])),
    ]
    has_kr_charts = any(cname in charts for cname, _, _, _ in kr_group_charts)

    parts.append(_divider())
    parts.append(_section_heading('Korea &mdash; Exports by Destination'))

    if has_kr_charts:
        for cname, cid, title, destinations in kr_group_charts:
            if cname in charts:
                dest_str = ', '.join(destinations) if destinations else ''
                parts.append(_sub_heading(title))
                if dest_str:
                    parts.append(
                        f'<p style="font-family:{_FONT};font-size:12px;color:{_C["muted"]};'
                        f'margin:-6px 0 8px 0;">Destinations: {dest_str}</p>'
                    )
                parts.append(_chart_img(cid, title))
    else:
        parts.append(
            f'<p style="color:{_C["muted"]};font-style:italic;font-size:13px;margin:14px 0;">'
            f'No Korea per-destination chart data available for this period.</p>'
        )

    # Close content cell
    parts.append('</td></tr>')

    # ================================================================
    # 6. FOOTER
    # ================================================================
    parts.append(
        f'<tr><td style="padding:20px 30px;background-color:{_C["footer_bg"]};'
        f'border-top:1px solid {_C["border"]};font-family:{_FONT};font-size:12px;'
        f'color:{_C["muted"]};line-height:1.6;">'
        f'<strong style="color:{_C["text2"]};">Data Sources</strong><br>'
        f'Taiwan Customs Administration (portal.sw.nat.gov.tw)&nbsp;&nbsp;|&nbsp;&nbsp;'
        f'Korea Customs Service (data.go.kr Itemtrade/Nitemtrade API)<br><br>'
        f'<strong style="color:{_C["text2"]};">Coverage</strong>: '
        f'{len(config.HS_CODES)} HS codes across semiconductors, memory, CCL, equipment, and materials.<br>'
        f'<strong style="color:{_C["text2"]};">Attachments</strong>: '
        f'Raw data CSVs and chart_data_*.csv files (chart-ready tables for reproducing plots).<br><br>'
        f'<span style="color:#aaa;">Automated report &mdash; Customs Export Tracker</span>'
        f'</td></tr>'
    )

    # Close wrapper tables (inner content table + MSO conditional + outer bg table)
    parts.append('</table>')
    parts.append('<!--[if mso]></td></tr></table><![endif]-->')
    parts.append('</td></tr></table>')
    parts.append('</body></html>')

    return '\n'.join(parts)


# ---------------------------------------------------------------------------
# Send functions
# ---------------------------------------------------------------------------
def send_report_email(
    taiwan_data: pd.DataFrame,
    korea_data: pd.DataFrame,
    korea_detail_data: Optional[pd.DataFrame],
    period: str,
    charts: Dict[str, bytes],
    attachments: List[str],
    recipients: List[str] = None,
    taiwan_status: Optional[Dict] = None,
    send_reason_code: str = None,
    taiwan_full_data: Optional[pd.DataFrame] = None,
) -> bool:
    """Send the customs report email."""
    if recipients is None:
        recipients = config.EMAIL_RECIPIENTS

    try:
        msg = MIMEMultipart('related')

        # --- Subject line with country indicators ---
        taiwan_period = _detect_country_period(taiwan_data, 'Taiwan')
        korea_period = _detect_country_period(korea_data, 'Korea')
        tw_has = (taiwan_period == period and taiwan_data is not None
                  and not taiwan_data[taiwan_data['data_period'] == period].empty)
        kr_has = (korea_period == period and korea_data is not None
                  and not korea_data[korea_data['data_period'] == period].empty)

        tw_s = str((taiwan_status or {}).get('status', '')).lower()
        if not config.ENABLE_TAIWAN or tw_s == 'disabled':
            tw_ind = 'Taiwan --'
        elif tw_s == 'failed':
            tw_ind = 'Taiwan X'
        elif tw_has:
            tw_ind = 'TW'
        else:
            tw_ind = 'Taiwan --'

        kr_ind = 'KR' if (config.ENABLE_KOREA and kr_has) else 'Korea --'

        indicators = f" ({tw_ind} | {kr_ind})" if (tw_has or kr_has) else ""
        prefix = ""
        if send_reason_code == "new_period":
            prefix = "[NEW] "
        elif send_reason_code == "data_revision":
            prefix = "[REVISED] "

        msg['Subject'] = f"{prefix}Customs Export Report - {period}{indicators}"
        msg['From'] = config.GMAIL_ADDRESS
        msg['To'] = ', '.join(recipients)

        html_content = create_html_report(
            taiwan_data=taiwan_data,
            korea_data=korea_data,
            korea_detail_data=korea_detail_data,
            period=period,
            charts=charts,
            taiwan_status=taiwan_status,
            taiwan_full_data=taiwan_full_data,
        )

        alt = MIMEMultipart('alternative')
        alt.attach(MIMEText(html_content, 'html', 'utf-8'))
        msg.attach(alt)

        # Inline chart images
        chart_cid_mapping = {
            # Group x country charts
            'korea_memory_by_country': 'korea_memory_by_country_chart',
            'korea_server_by_country': 'korea_server_by_country_chart',
            'korea_equipment_by_country': 'korea_equipment_by_country_chart',
            'taiwan_ai_server_by_country': 'taiwan_ai_server_by_country_chart',
            'taiwan_abf_by_country': 'taiwan_abf_by_country_chart',
            'taiwan_ccl_glass_by_country': 'taiwan_ccl_glass_by_country_chart',
        }
        for chart_name, chart_bytes in charts.items():
            if chart_name in chart_cid_mapping:
                img = MIMEImage(chart_bytes)
                img.add_header('Content-ID', f'<{chart_cid_mapping[chart_name]}>')
                img.add_header('Content-Disposition', 'inline', filename=f'{chart_name}.png')
                msg.attach(img)

        # CSV attachments
        for filepath in attachments:
            if os.path.exists(filepath):
                with open(filepath, 'rb') as f:
                    attachment = MIMEBase('application', 'octet-stream')
                    attachment.set_payload(f.read())
                    encoders.encode_base64(attachment)
                    attachment.add_header(
                        'Content-Disposition',
                        f'attachment; filename="{os.path.basename(filepath)}"'
                    )
                    msg.attach(attachment)

        with smtplib.SMTP_SSL('smtp.gmail.com', 465) as server:
            server.login(config.GMAIL_ADDRESS, config.GMAIL_APP_PASSWORD)
            server.sendmail(config.GMAIL_ADDRESS, recipients, msg.as_string())

        logger.info(f"Report email sent to {recipients}")
        return True

    except Exception as e:
        logger.error(f"Failed to send report email: {e}")
        raise


def send_failure_notification(
    error_message: str,
    recipients: List[str] = None,
) -> bool:
    """Send notification email when scraping fails."""
    if recipients is None:
        recipients = config.EMAIL_RECIPIENTS

    try:
        msg = MIMEMultipart()
        msg['Subject'] = "Customs Export Tracker - Scraping Failed"
        msg['From'] = config.GMAIL_ADDRESS
        msg['To'] = ', '.join(recipients)

        html_content = f"""<!DOCTYPE html>
<html><head></head>
<body style="font-family:Arial,sans-serif;padding:20px;">
    <h2 style="color:#333;">Customs Export Tracker - Scraping Failed</h2>
    <p><strong>Time:</strong> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
    <table cellpadding="0" cellspacing="0" border="0" width="100%">
    <tr><td style="background-color:#ffebee;border-left:4px solid #c62828;padding:15px;">
        <h3 style="margin:0 0 8px 0;">Error Details</h3>
        <pre style="white-space:pre-wrap;word-break:break-word;">{error_message}</pre>
    </td></tr></table>
    <p>Please check the logs at <code>logs/customs_tracker.log</code></p>
</body></html>"""

        msg.attach(MIMEText(html_content, 'html', 'utf-8'))

        with smtplib.SMTP_SSL('smtp.gmail.com', 465) as server:
            server.login(config.GMAIL_ADDRESS, config.GMAIL_APP_PASSWORD)
            server.sendmail(config.GMAIL_ADDRESS, recipients, msg.as_string())

        logger.info(f"Failure notification sent to {recipients}")
        return True

    except Exception as e:
        logger.error(f"Failed to send failure notification: {e}")
        return False


def send_status_notification(
    subject: str,
    body_text: str,
    recipients: List[str] = None,
) -> bool:
    """Send a lightweight status notification email (non-error)."""
    if recipients is None:
        recipients = config.EMAIL_RECIPIENTS

    try:
        msg = MIMEMultipart()
        msg['Subject'] = subject
        msg['From'] = config.GMAIL_ADDRESS
        msg['To'] = ', '.join(recipients)

        import html as html_mod
        body_html = html_mod.escape(body_text).replace('\n', '<br>')

        html_content = f"""<!DOCTYPE html>
<html><head></head>
<body style="font-family:Arial,sans-serif;padding:20px;color:#333;">
    <p style="color:#666;font-size:13px;">{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
    <table cellpadding="0" cellspacing="0" border="0" width="100%">
    <tr><td style="background-color:#f5f5f5;border-left:4px solid #1976d2;padding:15px;">
        {body_html}
    </td></tr></table>
</body></html>"""

        msg.attach(MIMEText(html_content, 'html', 'utf-8'))

        with smtplib.SMTP_SSL('smtp.gmail.com', 465) as server:
            server.login(config.GMAIL_ADDRESS, config.GMAIL_APP_PASSWORD)
            server.sendmail(config.GMAIL_ADDRESS, recipients, msg.as_string())

        logger.info("Status notification sent to %s", recipients)
        return True

    except Exception as e:
        logger.error("Failed to send status notification: %s", e)
        return False
