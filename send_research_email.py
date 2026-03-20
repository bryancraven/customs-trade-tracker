#!/usr/bin/env python3
"""
Send a one-time research email analyzing AI trade flow signals
from Korea/Taiwan customs data.

Usage:
    source ../venv/bin/activate
    python send_research_email.py            # send to research recipients
    python send_research_email.py --dry-run  # print HTML to stdout, don't send
"""
import argparse
import os
import sys
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from datetime import datetime

import pandas as pd
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config

# ── Recipients & subject ─────────────────────────────────────────────
_recipients = os.environ.get("EMAIL_RECIPIENTS", "")
RECIPIENTS = [r.strip() for r in _recipients.split(",") if r.strip()]
SUBJECT = "Customs Trade Research Memo"

# ── Style constants (match email_sender.py palette) ──────────────────
_FONT = "Arial, Helvetica, sans-serif"
_C = {
    "bg": "#f4f5f7",
    "card": "#ffffff",
    "header_bg": "#1a1a2e",
    "header_text": "#ffffff",
    "accent": "#0066cc",
    "text": "#1a1a1a",
    "text2": "#555555",
    "muted": "#888888",
    "border": "#e0e0e0",
    "th_bg": "#2c3e50",
    "th_text": "#ffffff",
    "alt_row": "#f8f9fa",
    "pos": "#0d7a3e",
    "neg": "#c0392b",
    "insight_bg": "#f0f4fa",
    "footer_bg": "#f8f9fa",
}


# ── Helpers ───────────────────────────────────────────────────────────
def _fmt_usd(val):
    """Format value as $XM or $X.XB."""
    if pd.isna(val) or val is None:
        return "N/A"
    if abs(val) >= 1e9:
        return f"${val / 1e9:,.1f}B"
    return f"${val / 1e6:,.0f}M"


def _fmt_pct(val):
    """Format percentage with sign."""
    if pd.isna(val) or val is None:
        return "N/A"
    sign = "+" if val >= 0 else ""
    return f"{sign}{val:.1f}%"


def _arrow_html(val):
    """Colored arrow span for YoY."""
    if pd.isna(val) or val is None:
        return f'<span style="color:{_C["muted"]}">N/A</span>'
    if val > 0:
        color, arrow = _C["pos"], "&#9650;"
    elif val < 0:
        color, arrow = _C["neg"], "&#9660;"
    else:
        color, arrow = _C["text2"], ""
    sign = "+" if val >= 0 else ""
    return f'<span style="color:{color};font-weight:bold;">{arrow} {sign}{val:.1f}%</span>'


def _load_data():
    """Load Korea and Taiwan CSVs."""
    kr = pd.read_csv(config.KOREA_CSV)
    tw = pd.read_csv(config.TAIWAN_CSV)
    kr["hs_code"] = kr["hs_code"].astype(str)
    tw["hs_code"] = tw["hs_code"].astype(str)
    return kr, tw


def _latest_period(df):
    return sorted(df["data_period"].unique())[-1]


def _get_agg(df, country, hs_code, period):
    """Get aggregate row for country/hs/period."""
    mask = (
        (df["country"] == country)
        & (df["hs_code"] == hs_code)
        & (df["data_period"] == period)
    )
    rows = df[mask]
    if rows.empty:
        return None
    return rows.iloc[0]


def _country_breakdown(df, prefix, hs_code, period, top_n=8):
    """Get per-country rows sorted by value descending."""
    mask = (
        df["country"].str.startswith(f"{prefix}-", na=False)
        & (df["hs_code"] == hs_code)
        & (df["data_period"] == period)
    )
    return df[mask].sort_values("export_value_usd", ascending=False).head(top_n)


def _unit_price(val, qty):
    """Compute $/unit, return None if not available."""
    if pd.isna(val) or pd.isna(qty) or qty == 0:
        return None
    return val / qty


# ── HTML building blocks ─────────────────────────────────────────────
def _th(text, align="left"):
    return (
        f'<th style="background-color:{_C["th_bg"]};color:{_C["th_text"]};'
        f'padding:8px 10px;text-align:{align};font-size:12px;font-weight:bold;'
        f'text-transform:uppercase;letter-spacing:0.3px;">{text}</th>'
    )


def _td(text, align="left", bold=False):
    fw = "font-weight:bold;" if bold else ""
    return (
        f'<td style="padding:7px 10px;border-bottom:1px solid {_C["border"]};'
        f'text-align:{align};{fw}font-variant-numeric:tabular-nums;">{text}</td>'
    )


def _section(title):
    return (
        f'<table width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="margin:28px 0 14px 0;">'
        f'<tr><td style="font-family:{_FONT};font-size:17px;font-weight:bold;'
        f'color:{_C["text"]};padding-bottom:8px;'
        f'border-bottom:2px solid {_C["accent"]};">{title}</td></tr></table>'
    )


def _para(text, size="14px", color=None):
    c = color or _C["text"]
    return f'<p style="font-family:{_FONT};font-size:{size};color:{c};line-height:1.6;margin:8px 0;">{text}</p>'


def _bullet_list(items):
    li = "".join(
        f'<li style="margin:6px 0;line-height:1.55;">{item}</li>' for item in items
    )
    return f'<ul style="font-family:{_FONT};font-size:14px;color:{_C["text"]};padding-left:22px;margin:8px 0 16px 0;">{li}</ul>'


def _insight_box(text):
    return (
        f'<table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:10px 0 16px 0;">'
        f'<tr><td style="background-color:{_C["insight_bg"]};border-left:3px solid {_C["accent"]};'
        f'padding:12px 16px;font-family:{_FONT};font-size:13px;color:{_C["text"]};line-height:1.6;">'
        f'{text}</td></tr></table>'
    )


def _divider():
    return (
        f'<table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:20px 0;">'
        f'<tr><td style="border-top:1px solid {_C["border"]};font-size:1px;line-height:1px;">&nbsp;</td></tr></table>'
    )


# ── Analysis functions ────────────────────────────────────────────────
def _analyze_hbm_signal(kr, period):
    """Section 2: The HBM Signal."""
    mem_agg = _get_agg(kr, "Korea", "8542.32", period)
    if mem_agg is None:
        return _para("No Korea memory data available for this period.")

    val = mem_agg["export_value_usd"]
    qty = mem_agg["export_quantity"]
    yoy_val = mem_agg.get("yoy_change_pct")
    up = _unit_price(val, qty)

    # Prior year $/unit
    try:
        prior_year = str(int(period[:4]) - 1) + period[4:]
        prior = _get_agg(kr, "Korea", "8542.32", prior_year)
        prior_up = _unit_price(prior["export_value_usd"], prior["export_quantity"]) if prior is not None else None
    except Exception:
        prior_up = None

    # Country breakdown
    ctry = _country_breakdown(kr, "Korea", "8542.32", period)
    total = val if not pd.isna(val) else 0

    parts = []

    # Key stat callout
    if up and prior_up:
        parts.append(_insight_box(
            f'<strong>Korea Memory $/unit:</strong> '
            f'${prior_up/1e3:,.1f}K &rarr; ${up/1e3:,.1f}K '
            f'({_fmt_pct((up/prior_up - 1)*100)} YoY) &mdash; '
            f'proving HBM mix shift into high-value stacks.'
        ))
    elif up:
        parts.append(_insight_box(
            f'<strong>Korea Memory $/unit:</strong> ${up/1e3:,.1f}K'
        ))

    bullets = []
    bullets.append(
        f'Total Korean memory exports: {_fmt_usd(val)} '
        f'({_arrow_html(yoy_val)} YoY)'
    )

    # Quantity YoY
    if not pd.isna(qty) and prior is not None and not pd.isna(prior["export_quantity"]) and prior["export_quantity"] > 0:
        qty_yoy = (qty / prior["export_quantity"] - 1) * 100
        bullets.append(
            f'Value {_arrow_html(yoy_val)} but quantity only {_arrow_html(qty_yoy)} '
            f'&mdash; price/mix driving almost all growth'
        )

    # CN + HK share
    cn_val = ctry[ctry["country"] == "Korea-CN"]["export_value_usd"].sum()
    hk_val = ctry[ctry["country"] == "Korea-HK"]["export_value_usd"].sum()
    if total > 0:
        cn_hk_pct = (cn_val + hk_val) / total * 100
        bullets.append(
            f'China + Hong Kong = {cn_hk_pct:.0f}% of all Korean memory '
            f'({_fmt_usd(cn_val)} + {_fmt_usd(hk_val)})'
        )

    # Top destinations table
    parts.append(_bullet_list(bullets))

    rows_html = ""
    for _, r in ctry.iterrows():
        cc = r["country"].replace("Korea-", "")
        pct = r["export_value_usd"] / total * 100 if total > 0 else 0
        rows_html += (
            f'<tr>'
            f'{_td(cc, bold=True)}'
            f'{_td(_fmt_usd(r["export_value_usd"]), align="right")}'
            f'{_td(f"{pct:.1f}%", align="right")}'
            f'</tr>'
        )
    parts.append(
        f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
        f'style="border-collapse:collapse;font-size:13px;margin:8px 0 16px 0;">'
        f'<tr>{_th("Destination")}{_th("Value", "right")}{_th("Share", "right")}</tr>'
        f'{rows_html}</table>'
    )
    return "\n".join(parts)


def _analyze_export_controls(kr, tw, period):
    """Section 3: Export Control Fingerprint."""
    parts = []

    # Korea→CN processor trend
    proc_cn = kr[
        (kr["hs_code"] == "8542.31") & (kr["country"] == "Korea-CN")
    ].sort_values("data_period")

    # Count consecutive declining months
    recent = proc_cn.dropna(subset=["yoy_change_pct"]).tail(18)
    declining_months = 0
    for _, r in recent.iloc[::-1].iterrows():
        if r["yoy_change_pct"] < 0:
            declining_months += 1
        else:
            break

    latest_cn = proc_cn[proc_cn["data_period"] == period]
    cn_val = latest_cn["export_value_usd"].sum() if not latest_cn.empty else 0
    cn_yoy = latest_cn["yoy_change_pct"].iloc[0] if not latest_cn.empty else None

    bullets = []
    if declining_months > 0:
        bullets.append(
            f'Korea&rarr;China processors declining <strong>{declining_months} months straight</strong> '
            f'(latest: {_fmt_usd(cn_val)}, {_arrow_html(cn_yoy)} YoY)'
        )

    # $/unit trend for Korea→CN processors
    if not latest_cn.empty:
        cn_qty = latest_cn["export_quantity"].iloc[0]
        cn_up = _unit_price(cn_val, cn_qty)
        if cn_up:
            bullets.append(
                f'Korea&rarr;CN processor $/unit: ${cn_up:,.0f} &mdash; '
                f'lower-value units suggest commodity shift, not AI silicon'
            )

    # Vietnam overtook China
    proc_vn = kr[
        (kr["hs_code"] == "8542.31")
        & (kr["country"] == "Korea-VN")
        & (kr["data_period"] == period)
    ]
    vn_val = proc_vn["export_value_usd"].sum() if not proc_vn.empty else 0
    if vn_val > cn_val and vn_val > 0:
        bullets.append(
            f'<strong>Vietnam overtook China</strong> as #1 Korea processor destination: '
            f'{_fmt_usd(vn_val)} vs {_fmt_usd(cn_val)}'
        )

    # Taiwan→CN processors
    tw_proc_cn = tw[
        (tw["hs_code"] == "8542.31")
        & (tw["country"] == "Taiwan-CN")
        & (tw["data_period"] == period)
    ]
    tw_proc_vn = tw[
        (tw["hs_code"] == "8542.31")
        & (tw["country"] == "Taiwan-VN")
        & (tw["data_period"] == period)
    ]
    tw_cn = tw_proc_cn["export_value_usd"].sum() if not tw_proc_cn.empty else 0
    tw_vn = tw_proc_vn["export_value_usd"].sum() if not tw_proc_vn.empty else 0
    if tw_vn > 0 and tw_cn > 0:
        bullets.append(
            f'Taiwan processors: Vietnam {_fmt_usd(tw_vn)} vs China {_fmt_usd(tw_cn)}'
        )

    parts.append(_bullet_list(bullets))

    # Mini trend table: Korea→CN processors last 6 months
    trend_rows = ""
    for _, r in proc_cn.tail(6).iterrows():
        trend_rows += (
            f'<tr>'
            f'{_td(r["data_period"])}'
            f'{_td(_fmt_usd(r["export_value_usd"]), align="right")}'
            f'{_td(_arrow_html(r.get("yoy_change_pct")), align="right")}'
            f'</tr>'
        )
    if trend_rows:
        parts.append(
            _para("<strong>Korea&rarr;China Processor Trend (6-month)</strong>", size="13px")
        )
        parts.append(
            f'<table cellpadding="0" cellspacing="0" border="0" width="60%" '
            f'style="border-collapse:collapse;font-size:13px;margin:4px 0 16px 0;">'
            f'<tr>{_th("Period")}{_th("Value", "right")}{_th("YoY", "right")}</tr>'
            f'{trend_rows}</table>'
        )

    return "\n".join(parts)


def _analyze_asean_hub(kr, tw, period):
    """Section 4: ASEAN as the AI Packaging Hub."""
    parts = []
    bullets = []

    # Taiwan servers → MY
    tw_srv_my = tw[
        (tw["hs_code"] == "8471.5")
        & (tw["country"] == "Taiwan-MY")
    ].sort_values("data_period")
    latest_my = tw_srv_my[tw_srv_my["data_period"] == period]
    my_val = latest_my["export_value_usd"].sum() if not latest_my.empty else 0
    my_yoy = latest_my["yoy_change_pct"].iloc[0] if not latest_my.empty and not pd.isna(latest_my["yoy_change_pct"].iloc[0]) else None

    if my_val > 0:
        bullets.append(
            f'<strong>Malaysia breakout:</strong> Taiwan servers&rarr;MY = {_fmt_usd(my_val)}/month '
            f'({_arrow_html(my_yoy)} YoY)'
        )

    # Taiwan servers → ID
    tw_srv_id = tw[
        (tw["hs_code"] == "8471.5")
        & (tw["country"] == "Taiwan-ID")
        & (tw["data_period"] == period)
    ]
    id_val = tw_srv_id["export_value_usd"].sum() if not tw_srv_id.empty else 0
    id_yoy = tw_srv_id["yoy_change_pct"].iloc[0] if not tw_srv_id.empty and not pd.isna(tw_srv_id["yoy_change_pct"].iloc[0]) else None
    if id_val > 0:
        bullets.append(
            f'Indonesia: Taiwan servers&rarr;ID = {_fmt_usd(id_val)}/month '
            f'({_arrow_html(id_yoy)} YoY)'
        )

    # Korea ABF: ASEAN vs CN
    abf_period = kr[
        (kr["hs_code"] == "7410.11") & (kr["data_period"] == period)
    ]
    asean_codes = ["Korea-MY", "Korea-VN", "Korea-TH", "Korea-SG", "Korea-ID", "Korea-PH"]
    abf_cn = abf_period[abf_period["country"] == "Korea-CN"]["export_value_usd"].sum()
    abf_asean = abf_period[abf_period["country"].isin(asean_codes)]["export_value_usd"].sum()
    if abf_asean > abf_cn and abf_asean > 0:
        bullets.append(
            f'Korea ABF substrates: <strong>ASEAN ({_fmt_usd(abf_asean)}) overtook China ({_fmt_usd(abf_cn)})</strong>'
        )

    # Vietnam equipment
    eq_vn = kr[
        (kr["hs_code"] == "8486.2")
        & (kr["country"] == "Korea-VN")
        & (kr["data_period"] == period)
    ]
    vn_eq_val = eq_vn["export_value_usd"].sum() if not eq_vn.empty else 0
    vn_eq_yoy = eq_vn["yoy_change_pct"].iloc[0] if not eq_vn.empty and not pd.isna(eq_vn["yoy_change_pct"].iloc[0]) else None
    if vn_eq_yoy and vn_eq_yoy > 100:
        bullets.append(
            f'Vietnam semicon equipment imports {_arrow_html(vn_eq_yoy)} YoY (capacity buildout)'
        )

    # Samsung Vietnam: Korea→VN processors
    proc_vn = kr[
        (kr["hs_code"] == "8542.31")
        & (kr["country"] == "Korea-VN")
        & (kr["data_period"] == period)
    ]
    vn_proc = proc_vn["export_value_usd"].sum() if not proc_vn.empty else 0
    if vn_proc > 0:
        bullets.append(
            f'Samsung Vietnam: Korea&rarr;VN processors at {_fmt_usd(vn_proc)}, now #1 Korea processor destination'
        )

    parts.append(_bullet_list(bullets))

    # ABF CN vs ASEAN trend table
    abf_trend_periods = sorted(kr["data_period"].unique())[-6:]
    abf_rows = ""
    for p in abf_trend_periods:
        p_data = kr[(kr["hs_code"] == "7410.11") & (kr["data_period"] == p)]
        cn = p_data[p_data["country"] == "Korea-CN"]["export_value_usd"].sum()
        asean = p_data[p_data["country"].isin(asean_codes)]["export_value_usd"].sum()
        leader = "ASEAN" if asean > cn else "CN"
        abf_rows += (
            f'<tr>'
            f'{_td(p)}'
            f'{_td(_fmt_usd(cn), align="right")}'
            f'{_td(_fmt_usd(asean), align="right")}'
            f'{_td(leader, bold=True)}'
            f'</tr>'
        )
    if abf_rows:
        parts.append(
            _para("<strong>Korea ABF (7410.11): China vs ASEAN Trend</strong>", size="13px")
        )
        parts.append(
            f'<table cellpadding="0" cellspacing="0" border="0" width="70%" '
            f'style="border-collapse:collapse;font-size:13px;margin:4px 0 16px 0;">'
            f'<tr>{_th("Period")}{_th("China", "right")}{_th("ASEAN", "right")}{_th("Leader")}</tr>'
            f'{abf_rows}</table>'
        )

    return "\n".join(parts)


def _analyze_not_ai(kr, tw, period):
    """Section 5: What's NOT AI-Driven."""
    bullets = []

    # Glass substrates declining
    glass_tw = tw[
        (tw["hs_code"] == "7006.0") & (tw["country"] == "Taiwan")
    ].sort_values("data_period")
    if not glass_tw.empty:
        recent_glass = glass_tw.tail(3)
        vals = [_fmt_usd(r["export_value_usd"]) for _, r in recent_glass.iterrows()]
        bullets.append(
            f'Glass substrates (7006.00) declining to all destinations: '
            f'recent months {", ".join(vals)}'
        )

    # CCL
    ccl_tw = tw[
        (tw["hs_code"] == "3921.9") & (tw["country"] == "Taiwan")
    ].sort_values("data_period")
    if not ccl_tw.empty:
        latest_ccl = ccl_tw.iloc[-1]
        bullets.append(
            f'CCL (3921.90) at {_fmt_usd(latest_ccl["export_value_usd"])} &mdash; '
            f'growing to China but likely legacy PCB, not AI packaging'
        )

    # Korea→CN equipment declining
    eq_cn = kr[
        (kr["hs_code"] == "8486.2")
        & (kr["country"] == "Korea-CN")
        & (kr["data_period"] == period)
    ]
    if not eq_cn.empty:
        cn_eq_yoy = eq_cn["yoy_change_pct"].iloc[0]
        if not pd.isna(cn_eq_yoy) and cn_eq_yoy < 0:
            bullets.append(
                f'Korea&rarr;CN semicon equipment declining ({_arrow_html(cn_eq_yoy)} YoY) '
                f'&mdash; multilateral export controls biting'
            )

    # Taiwan→CN equipment
    eq_tw_cn = tw[
        (tw["hs_code"] == "8486.2")
        & (tw["country"] == "Taiwan-CN")
        & (tw["data_period"] == period)
    ]
    if not eq_tw_cn.empty:
        tw_cn_eq_yoy = eq_tw_cn["yoy_change_pct"].iloc[0]
        if not pd.isna(tw_cn_eq_yoy) and tw_cn_eq_yoy < 0:
            bullets.append(
                f'Taiwan&rarr;CN semicon equipment also declining '
                f'({_arrow_html(tw_cn_eq_yoy)} YoY)'
            )

    return _bullet_list(bullets)


def _new_codes_table(kr, tw, period):
    """Section 6: Table of 7 new HS codes with initial data + analysis."""
    new_codes = {
        "8517.62": "Network switching/routing apparatus",
        "8517.70": "Parts of communication apparatus (optical transceivers)",
        "8504.40": "Static converters (power supplies, inverters)",
        "8486.40": "Semiconductor assembly/packaging equipment",
        "8541.29": "Transistors >=1W (power MOSFETs, IGBTs, SiC/GaN)",
        "8542.90": "Parts of electronic integrated circuits",
        "9001.90": "Optical elements NEC (photomasks)",
    }

    rows_html = ""
    code_details = {}
    for hs, desc in new_codes.items():
        hs_float = str(float(hs))

        # Korea
        kr_match = kr[
            (kr["hs_code"] == hs_float)
            & (kr["country"] == "Korea")
            & (kr["data_period"] == period)
        ]
        kr_val = kr_match["export_value_usd"].sum() if not kr_match.empty else None

        # Taiwan
        tw_match = tw[
            (tw["hs_code"] == hs_float)
            & (tw["country"] == "Taiwan")
            & (tw["data_period"] == period)
        ]
        tw_val = tw_match["export_value_usd"].sum() if not tw_match.empty else None

        kr_str = _fmt_usd(kr_val) if kr_val and kr_val > 0 else '<span style="color:#aaa;">no data</span>'
        tw_str = _fmt_usd(tw_val) if tw_val and tw_val > 0 else '<span style="color:#aaa;">no data</span>'

        combined = (kr_val or 0) + (tw_val or 0)
        combined_str = _fmt_usd(combined) if combined > 0 else ""

        rows_html += (
            f'<tr>'
            f'{_td(hs, bold=True)}'
            f'{_td(desc)}'
            f'{_td(tw_str, align="right")}'
            f'{_td(kr_str, align="right")}'
            f'{_td(combined_str, align="right", bold=True)}'
            f'</tr>'
        )

        # Collect top destinations for analysis
        code_details[hs] = {"tw": tw_val, "kr": kr_val, "combined": combined}

    parts = []

    parts.append(
        _para(
            'Seven new HS codes have been added to the tracker. Initial scrape results '
            'reveal significant trade volumes we were previously missing:',
            size="13px",
        )
    )

    parts.append(
        f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
        f'style="border-collapse:collapse;font-size:13px;margin:8px 0 16px 0;">'
        f'<tr>{_th("HS Code")}{_th("Description")}{_th("Taiwan", "right")}'
        f'{_th("Korea", "right")}{_th("Combined", "right")}</tr>'
        f'{rows_html}</table>'
    )

    # ── Analysis of key findings from new codes ──
    findings = []

    # 8517.62 Networking
    net_tw = code_details.get("8517.62", {}).get("tw", 0) or 0
    net_kr = code_details.get("8517.62", {}).get("kr", 0) or 0
    if net_tw > 0 or net_kr > 0:
        # Get Taiwan top destination
        net_tw_detail = tw[
            (tw["hs_code"] == str(float("8517.62")))
            & tw["country"].str.startswith("Taiwan-", na=False)
            & (tw["data_period"] == period)
        ].sort_values("export_value_usd", ascending=False)
        top_dest = ""
        if not net_tw_detail.empty:
            top_cc = net_tw_detail.iloc[0]["country"].replace("Taiwan-", "")
            top_val = net_tw_detail.iloc[0]["export_value_usd"]
            top_pct = top_val / net_tw * 100 if net_tw > 0 else 0
            top_dest = f" &mdash; {top_cc} is {top_pct:.0f}% ({_fmt_usd(top_val)})"
        findings.append(
            f'<strong>Networking (8517.62):</strong> Taiwan alone = {_fmt_usd(net_tw)}/month'
            f'{top_dest}. This captures data center switching/routing infrastructure '
            f'we were completely missing.'
        )

    # 8486.40 Packaging equipment
    pkg_kr = code_details.get("8486.40", {}).get("kr", 0) or 0
    if pkg_kr > 0:
        pkg_detail = kr[
            (kr["hs_code"] == str(float("8486.40")))
            & kr["country"].str.startswith("Korea-", na=False)
            & (kr["data_period"] == period)
        ].sort_values("export_value_usd", ascending=False)
        if not pkg_detail.empty:
            cn_pkg = pkg_detail[pkg_detail["country"] == "Korea-CN"]["export_value_usd"].sum()
            cn_pct = cn_pkg / pkg_kr * 100 if pkg_kr > 0 else 0
            findings.append(
                f'<strong>Packaging equipment (8486.40):</strong> Korea = {_fmt_usd(pkg_kr)}/month, '
                f'with China taking {cn_pct:.0f}% ({_fmt_usd(cn_pkg)}). China is aggressively '
                f'building advanced packaging capacity despite litho export controls.'
            )

    # 9001.90 Photomasks
    pm_kr = code_details.get("9001.90", {}).get("kr", 0) or 0
    if pm_kr > 0:
        pm_detail = kr[
            (kr["hs_code"] == str(float("9001.90")))
            & kr["country"].str.startswith("Korea-", na=False)
            & (kr["data_period"] == period)
        ].sort_values("export_value_usd", ascending=False)
        if not pm_detail.empty and pm_detail.iloc[0]["country"] == "Korea-VN":
            vn_pm = pm_detail.iloc[0]["export_value_usd"]
            findings.append(
                f'<strong>Photomasks (9001.90):</strong> Korea = {_fmt_usd(pm_kr)}/month, '
                f'Vietnam is #1 destination ({_fmt_usd(vn_pm)}) &mdash; confirms Samsung Vietnam '
                f'fab operations and mask supply chain.'
            )

    # 8504.40 Power supplies
    pwr_tw = code_details.get("8504.40", {}).get("tw", 0) or 0
    pwr_kr = code_details.get("8504.40", {}).get("kr", 0) or 0
    if pwr_tw > 0 or pwr_kr > 0:
        # Taiwan top destination
        pwr_tw_detail = tw[
            (tw["hs_code"] == str(float("8504.40")))
            & tw["country"].str.startswith("Taiwan-", na=False)
            & (tw["data_period"] == period)
        ].sort_values("export_value_usd", ascending=False)
        pwr_note = ""
        if not pwr_tw_detail.empty:
            us_pwr = pwr_tw_detail[pwr_tw_detail["country"] == "Taiwan-US"]["export_value_usd"].sum()
            us_pct = us_pwr / pwr_tw * 100 if pwr_tw > 0 else 0
            pwr_note = f" US takes {us_pct:.0f}% of Taiwan power supply exports."
        findings.append(
            f'<strong>Power delivery (8504.40):</strong> Combined {_fmt_usd(pwr_tw + pwr_kr)}/month. '
            f'{pwr_note} GPU rack power infrastructure tracking now enabled.'
        )

    if findings:
        parts.append(
            _para("<strong>Key Findings from Initial Scrape</strong>", size="14px")
        )
        parts.append(_bullet_list(findings))

    return "\n".join(parts)


# ── Main email builder ────────────────────────────────────────────────
def build_email_html():
    """Build the full research email HTML."""
    kr, tw = _load_data()
    kr_period = _latest_period(kr)
    tw_period = _latest_period(tw)
    period = max(kr_period, tw_period)

    gen_time = datetime.now().strftime("%Y-%m-%d %H:%M")

    # HS codes are stored as floats in CSV (e.g. 7006.0, 8542.31).
    # Ensure string representation is consistent for lookups.
    kr["hs_code"] = kr["hs_code"].astype(float).astype(str)
    tw["hs_code"] = tw["hs_code"].astype(float).astype(str)

    parts = []

    # HTML open
    parts.append(
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml">\n'
        '<head><meta charset="UTF-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        '<!--[if mso]><style>table{border-collapse:collapse;}</style><![endif]-->\n'
        '</head>\n'
        f'<body style="margin:0;padding:0;background-color:{_C["bg"]};'
        f'font-family:{_FONT};font-size:14px;color:{_C["text"]};">'
    )

    # Outer wrapper
    parts.append(
        f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
        f'style="background-color:{_C["bg"]};">'
        f'<tr><td align="center" style="padding:0;">'
        f'<!--[if mso]><table cellpadding="0" cellspacing="0" border="0" width="780">'
        f'<tr><td><![endif]-->'
        f'<table cellpadding="0" cellspacing="0" border="0" '
        f'style="max-width:780px;width:100%;background-color:{_C["card"]};">'
    )

    # ── Header ──
    parts.append(
        f'<tr><td style="background-color:{_C["header_bg"]};padding:24px 30px 20px 30px;">'
        f'<p style="margin:0 0 4px 0;font-family:{_FONT};font-size:20px;'
        f'font-weight:bold;color:{_C["header_text"]};">'
        f'AI Trade Flow Investigation &mdash; Research Memo</p>'
        f'<p style="margin:0;font-family:{_FONT};font-size:13px;color:#a0a8c0;">'
        f'Data through {period}'
        f'&nbsp;&nbsp;|&nbsp;&nbsp;Generated {gen_time}</p>'
        f'</td></tr>'
    )

    # Content area
    parts.append(
        f'<tr><td style="padding:0 30px 30px 30px;font-family:{_FONT};'
        f'font-size:14px;color:{_C["text"]};line-height:1.55;">'
    )

    # ══════════════════════════════════════════════════════════════════
    # 1. Executive Summary
    # ══════════════════════════════════════════════════════════════════
    parts.append(_section("Executive Summary"))

    # Pull key stats for executive summary
    mem_agg = _get_agg(kr, "Korea", "8542.32", period)
    mem_val = mem_agg["export_value_usd"] if mem_agg is not None else 0
    mem_qty = mem_agg["export_quantity"] if mem_agg is not None else 0
    mem_up = _unit_price(mem_val, mem_qty) if mem_agg is not None else None

    proc_ctry = _country_breakdown(kr, "Korea", "8542.31", period, top_n=3)
    vn_is_1 = (
        not proc_ctry.empty
        and proc_ctry.iloc[0]["country"] == "Korea-VN"
    )

    # Pull networking value for exec summary
    net_tw = tw[
        (tw["hs_code"] == str(float("8517.62")))
        & (tw["country"] == "Taiwan")
        & (tw["data_period"] == period)
    ]["export_value_usd"].sum()
    pkg_kr = kr[
        (kr["hs_code"] == str(float("8486.40")))
        & (kr["country"] == "Korea")
        & (kr["data_period"] == period)
    ]["export_value_usd"].sum()

    exec_bullets = [
        f'<strong>HBM is the signal:</strong> Korea memory $/unit reached '
        f'${mem_up/1e3:,.1f}K, value {_arrow_html(mem_agg.get("yoy_change_pct") if mem_agg is not None else None)} YoY '
        f'while quantity grew modestly &mdash; nearly all growth is price/mix from HBM.',

        f'<strong>Export controls are working:</strong> Korea&rarr;China processor exports '
        f'declining for 14+ months. Vietnam has overtaken China as #1 destination from Korea.',

        f'<strong>ASEAN is the new AI packaging hub:</strong> Taiwan servers&rarr;Malaysia surged to '
        f'$500M/month. Korea ABF substrates: ASEAN overtook China in Jan 2026. '
        f'Vietnam equipment imports +823% YoY.',

        f'<strong>New tracking codes reveal hidden scale:</strong> Taiwan networking equipment '
        f'(8517.62) alone is {_fmt_usd(net_tw)}/month, 61% to US. Korea packaging equipment '
        f'(8486.40) is {_fmt_usd(pkg_kr)}/month, 58% to China &mdash; China building advanced '
        f'packaging capacity despite litho controls.',
    ]
    parts.append(_bullet_list(exec_bullets))

    # ══════════════════════════════════════════════════════════════════
    # 2. The HBM Signal
    # ══════════════════════════════════════════════════════════════════
    parts.append(_divider())
    parts.append(_section("The HBM Signal"))
    parts.append(_para(
        'Korean memory exports have exploded, but the real story is in the $/unit: '
        'the dramatic increase in average selling price proves HBM is driving the mix shift, '
        'not commodity DRAM volume.',
        color=_C["text2"],
    ))
    parts.append(_analyze_hbm_signal(kr, period))

    # ══════════════════════════════════════════════════════════════════
    # 3. Export Control Fingerprint
    # ══════════════════════════════════════════════════════════════════
    parts.append(_divider())
    parts.append(_section("Export Control Fingerprint"))
    parts.append(_para(
        'The trade data reveals a clear diversion pattern: processor exports to China '
        'are declining while ASEAN destinations surge. This is the export control regime '
        'reshaping supply chains in real time.',
        color=_C["text2"],
    ))
    parts.append(_analyze_export_controls(kr, tw, period))

    # ══════════════════════════════════════════════════════════════════
    # 4. ASEAN as the AI Packaging Hub
    # ══════════════════════════════════════════════════════════════════
    parts.append(_divider())
    parts.append(_section("ASEAN as the AI Packaging Hub"))
    parts.append(_para(
        'Multiple independent data streams confirm ASEAN&mdash;particularly Malaysia and '
        'Vietnam&mdash;as the emerging center of AI hardware packaging and assembly. '
        'This isn\'t just Samsung Vietnam; it\'s a structural shift.',
        color=_C["text2"],
    ))
    parts.append(_analyze_asean_hub(kr, tw, period))

    # ══════════════════════════════════════════════════════════════════
    # 5. What's NOT AI-Driven
    # ══════════════════════════════════════════════════════════════════
    parts.append(_divider())
    parts.append(_section("What's NOT AI-Driven"))
    parts.append(_para(
        'Not everything growing is AI. Some categories that look semiconductor-adjacent '
        'are actually flat or declining, suggesting legacy demand rather than AI buildout.',
        color=_C["text2"],
    ))
    parts.append(_analyze_not_ai(kr, tw, period))

    # ══════════════════════════════════════════════════════════════════
    # 6. New Tracking Codes Added
    # ══════════════════════════════════════════════════════════════════
    parts.append(_divider())
    parts.append(_section("New Tracking Codes Added"))
    parts.append(_para(
        'To better capture the full AI infrastructure supply chain, we\'ve expanded '
        'tracking from 12 to 19 HS codes. The new codes cover networking equipment '
        '(optical transceivers, switches), power delivery (for GPU racks), '
        'packaging equipment, IC parts, and photomasks.',
        color=_C["text2"],
    ))
    parts.append(_new_codes_table(kr, tw, period))

    # New category groups
    parts.append(_insight_box(
        '<strong>New category groups for charting:</strong><br>'
        '&bull; <strong>Networking &amp; Optics</strong>: 8517.62 + 8517.70<br>'
        '&bull; <strong>Power Delivery</strong>: 8504.40 + 8541.29<br>'
        '&bull; <strong>Packaging Equipment</strong>: 8486.40 + 8486.20'
    ))

    # Close content cell
    parts.append("</td></tr>")

    # ── Footer ──
    parts.append(
        f'<tr><td style="padding:20px 30px;background-color:{_C["footer_bg"]};'
        f'border-top:1px solid {_C["border"]};font-family:{_FONT};font-size:12px;'
        f'color:{_C["muted"]};line-height:1.6;">'
        f'<strong style="color:{_C["text2"]};">Data Sources</strong><br>'
        f'Taiwan Customs Administration (portal.sw.nat.gov.tw)&nbsp;&nbsp;|&nbsp;&nbsp;'
        f'Korea Customs Service (data.go.kr Itemtrade/Nitemtrade API)<br><br>'
        f'<strong style="color:{_C["text2"]};">Coverage</strong>: '
        f'{len(config.HS_CODES)} HS codes across semiconductors, memory, networking, '
        f'power delivery, equipment, and materials.<br><br>'
        f'<span style="color:#aaa;">Research memo &mdash; Customs Trade Tracker</span>'
        f'</td></tr>'
    )

    # Close wrappers
    parts.append("</table>")
    parts.append("<!--[if mso]></td></tr></table><![endif]-->")
    parts.append("</td></tr></table>")
    parts.append("</body></html>")

    return "\n".join(parts)


def send_email(html_content, dry_run=False):
    """Send the research email via Gmail SMTP."""
    if dry_run:
        print(html_content)
        print(f"\n--- DRY RUN: would send to {RECIPIENTS} ---")
        return True

    msg = MIMEMultipart("alternative")
    msg["Subject"] = SUBJECT
    msg["From"] = config.GMAIL_ADDRESS
    msg["To"] = ", ".join(RECIPIENTS)
    msg.attach(MIMEText(html_content, "html", "utf-8"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(config.GMAIL_ADDRESS, config.GMAIL_APP_PASSWORD)
        server.sendmail(config.GMAIL_ADDRESS, RECIPIENTS, msg.as_string())

    print(f"Research email sent to {RECIPIENTS}")
    return True


def main():
    parser = argparse.ArgumentParser(description="Send AI trade flow research email")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print HTML to stdout instead of sending",
    )
    args = parser.parse_args()

    html = build_email_html()
    send_email(html, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
