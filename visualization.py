"""
Visualization module for customs export data.

Generates charts for email reports using matplotlib.
"""
import io
import os
import logging
from typing import Dict, List, Optional, Tuple
from datetime import datetime

import matplotlib
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd

matplotlib.use('Agg')  # Non-interactive backend for server

import config
from storage import get_storage

logger = logging.getLogger(__name__)

# Chart styling
COLORS = {
    'Taiwan': '#1E88E5',  # Blue
    'Korea': '#E53935',   # Red
    'positive': '#4CAF50',  # Green
    'negative': '#F44336',  # Red
    'neutral': '#9E9E9E',   # Gray
}

# Dark slide-friendly theme
CHART_BG_COLOR = '#000000'
TEXT_COLOR = '#F5F5F5'
GRID_COLOR = '#4B5563'
SPINE_COLOR = '#9CA3AF'

# HS code category colors
CATEGORY_COLORS = [
    '#1E88E5', '#E53935', '#43A047', '#FB8C00', '#8E24AA',
    '#00ACC1', '#5E35B1', '#D81B60', '#546E7A', '#F4511E',
]

COUNTRY_STACK_COLORS = [
    '#1E88E5', '#E53935', '#43A047', '#FB8C00', '#8E24AA',
    '#00ACC1', '#FDD835', '#6D4C41', '#3949AB', '#00897B',
    '#EF5350', '#7CB342', '#5C6BC0', '#F06292', '#8D6E63',
]

# Fixed country→color mapping for consistent cross-chart identity.
# China is always red per stakeholder request.
COUNTRY_COLOR_MAP = {
    'CN': '#E53935',   # Red — always
    'US': '#1E88E5',   # Blue
    'TW': '#43A047',   # Green
    'JP': '#FB8C00',   # Orange
    'MY': '#8E24AA',   # Purple
    'SG': '#00ACC1',   # Cyan
    'MX': '#FDD835',   # Yellow
    'VN': '#6D4C41',   # Brown
    'HK': '#3949AB',   # Indigo
    'IN': '#00897B',   # Teal
    'DE': '#7CB342',   # Light Green
    'NL': '#5C6BC0',   # Light Indigo
    'TH': '#F06292',   # Pink
    'PH': '#FF7043',   # Deep Orange
    'ID': '#8D6E63',   # Light Brown
    'Other': '#9E9E9E', # Gray
}
_COUNTRY_FALLBACK_COLORS = [
    '#546E7A', '#D81B60', '#F4511E', '#AB47BC', '#26A69A',
]


def _get_country_color(country_code: str, fallback_index: int = 0) -> str:
    """Return consistent color for a country code."""
    if country_code in COUNTRY_COLOR_MAP:
        return COUNTRY_COLOR_MAP[country_code]
    return _COUNTRY_FALLBACK_COLORS[fallback_index % len(_COUNTRY_FALLBACK_COLORS)]


def _iter_axes(axes) -> List:
    """Return a flat list of axes from a scalar/list/ndarray input."""
    if hasattr(axes, "flat"):
        return [ax for ax in axes.flat]
    if isinstance(axes, (list, tuple)):
        return list(axes)
    return [axes]


def _apply_dark_theme(fig, axes) -> None:
    """Apply black background + light text styling to one or many axes."""
    fig.patch.set_facecolor(CHART_BG_COLOR)
    for ax in _iter_axes(axes):
        ax.set_facecolor(CHART_BG_COLOR)
        ax.tick_params(axis='x', colors=TEXT_COLOR)
        ax.tick_params(axis='y', colors=TEXT_COLOR)
        for spine in ax.spines.values():
            spine.set_color(SPINE_COLOR)
        ax.xaxis.label.set_color(TEXT_COLOR)
        ax.yaxis.label.set_color(TEXT_COLOR)
        ax.title.set_color(TEXT_COLOR)


def _style_legend(legend) -> None:
    """Style legend for dark backgrounds."""
    if legend is None:
        return
    frame = legend.get_frame()
    frame.set_facecolor(CHART_BG_COLOR)
    frame.set_edgecolor(SPINE_COLOR)
    frame.set_alpha(0.9)
    for text in legend.get_texts():
        text.set_color(TEXT_COLOR)
    legend.get_title().set_color(TEXT_COLOR)


def _figure_to_png(fig) -> bytes:
    """Serialize matplotlib figure to PNG bytes."""
    buf = io.BytesIO()
    fig.savefig(
        buf,
        format='png',
        dpi=150,
        bbox_inches='tight',
        facecolor=fig.get_facecolor(),
    )
    buf.seek(0)
    plt.close(fig)
    return buf.getvalue()


def _prepare_korea_detail_rows(korea_full_data: pd.DataFrame) -> pd.DataFrame:
    """Normalize Korea partner-country detail rows for charting."""
    expected_columns = ['data_period', 'country_code', 'hs_code', 'export_value_usd']
    if korea_full_data is None or korea_full_data.empty:
        return pd.DataFrame(columns=expected_columns)

    detail = korea_full_data[
        korea_full_data['country'].astype(str).str.startswith('Korea-', na=False)
    ].copy()
    if detail.empty:
        return pd.DataFrame(columns=expected_columns)

    detail['country_code'] = detail['country'].astype(str).str.replace('Korea-', '', regex=False)
    detail['hs_code'] = detail['hs_code'].astype(str)
    detail['export_value_usd'] = pd.to_numeric(detail['export_value_usd'], errors='coerce').fillna(0.0)
    detail = detail[['data_period', 'country_code', 'hs_code', 'export_value_usd']].dropna(subset=['data_period'])
    return detail


def _limit_recent_periods(data: pd.DataFrame, months: int) -> pd.DataFrame:
    """Keep only most recent N periods."""
    if data.empty or not months:
        return data
    periods = sorted(data['data_period'].dropna().astype(str).unique().tolist())
    if len(periods) <= months:
        return data
    keep = set(periods[-months:])
    return data[data['data_period'].isin(keep)].copy()


def _build_country_category_distribution(
    data: pd.DataFrame,
    country: str,
    period: str,
    top_n: int = 8,
) -> pd.DataFrame:
    """Aggregate one-country, one-period HS category distribution."""
    filtered = data[
        (data['country'] == country) &
        (data['data_period'] == period)
    ].copy()
    if filtered.empty:
        return pd.DataFrame(columns=['hs_code', 'hs_description', 'export_value_usd', 'share_pct'])

    grouped = (
        filtered.groupby(['hs_code', 'hs_description'], as_index=False)['export_value_usd']
        .sum()
        .sort_values('export_value_usd', ascending=False)
    )
    grouped = grouped[grouped['export_value_usd'] > 0].copy()
    if grouped.empty:
        return pd.DataFrame(columns=['hs_code', 'hs_description', 'export_value_usd', 'share_pct'])

    if len(grouped) > top_n:
        top = grouped.head(top_n).copy()
        other_value = grouped.iloc[top_n:]['export_value_usd'].sum()
        other_row = pd.DataFrame([{
            'hs_code': 'Other',
            'hs_description': f'All remaining HS categories ({len(grouped) - top_n})',
            'export_value_usd': other_value,
        }])
        grouped = pd.concat([top, other_row], ignore_index=True)

    total = grouped['export_value_usd'].sum()
    grouped['share_pct'] = (grouped['export_value_usd'] / total * 100.0) if total > 0 else 0.0
    return grouped


def _empty_chart_with_message(fig, ax, title: str, message: str) -> bytes:
    """Render an informative placeholder chart when data is unavailable."""
    _apply_dark_theme(fig, ax)
    ax.text(0.5, 0.5, message, ha='center', va='center', fontsize=13, color=TEXT_COLOR)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_title(title, fontsize=14, fontweight='bold', color=TEXT_COLOR)
    ax.axis('off')
    plt.tight_layout()
    return _figure_to_png(fig)


def generate_trend_chart(
    taiwan_data: pd.DataFrame,
    korea_data: pd.DataFrame,
    title: str = "Export Trends: Taiwan vs Korea",
) -> bytes:
    """
    Generate a line chart comparing Taiwan and Korea export trends.

    Args:
        taiwan_data: Taiwan historical data (all HS codes)
        korea_data: Korea historical data (all HS codes)
        title: Chart title

    Returns:
        PNG image as bytes
    """
    fig, ax = plt.subplots(figsize=(10, 6))
    _apply_dark_theme(fig, ax)

    # Aggregate by period
    taiwan_by_period = taiwan_data.groupby('data_period')['export_value_usd'].sum()
    korea_by_period = korea_data.groupby('data_period')['export_value_usd'].sum()

    # Convert periods to datetime for better plotting
    taiwan_dates = [datetime.strptime(p, '%Y-%m') for p in taiwan_by_period.index]
    korea_dates = [datetime.strptime(p, '%Y-%m') for p in korea_by_period.index]

    if taiwan_dates:
        ax.plot(
            taiwan_dates,
            taiwan_by_period.values / 1e9,  # Convert to billions
            color=COLORS['Taiwan'],
            marker='o',
            linewidth=2,
            label='Taiwan',
            markersize=6,
        )

    if korea_dates:
        ax.plot(
            korea_dates,
            korea_by_period.values / 1e9,
            color=COLORS['Korea'],
            marker='s',
            linewidth=2,
            label='Korea',
            markersize=6,
        )

    ax.set_xlabel('Period', fontsize=11)
    ax.set_ylabel('Export Value (USD Billions)', fontsize=11)
    ax.set_title(title, fontsize=14, fontweight='bold')
    legend = ax.legend(loc='best')
    _style_legend(legend)
    ax.grid(True, alpha=0.3, color=GRID_COLOR)

    # Format x-axis dates
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
    ax.xaxis.set_major_locator(mdates.MonthLocator(interval=2))
    plt.xticks(rotation=45)

    plt.tight_layout()

    return _figure_to_png(fig)


def generate_yoy_comparison_chart(
    data: pd.DataFrame,
    period: str,
    title: str = "Year-over-Year Export Changes",
) -> bytes:
    """
    Generate a bar chart showing YoY changes by HS code.

    Args:
        data: Data for the period (both countries)
        period: The data period
        title: Chart title

    Returns:
        PNG image as bytes
    """
    fig, ax = plt.subplots(figsize=(12, 6))
    _apply_dark_theme(fig, ax)

    # Filter to the specific period and get unique HS codes
    period_data = data[data['data_period'] == period].copy()

    # Pivot for side-by-side bars
    pivot = period_data.pivot_table(
        index='hs_code',
        columns='country',
        values='yoy_change_pct',
        aggfunc='first'
    )

    if pivot.empty:
        # Create empty chart with message
        ax.text(0.5, 0.5, 'No YoY data available', ha='center', va='center', fontsize=14, color=TEXT_COLOR)
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
    else:
        x = range(len(pivot.index))
        width = 0.35

        if 'Taiwan' in pivot.columns:
            taiwan_bars = ax.bar(
                [i - width/2 for i in x],
                pivot['Taiwan'].fillna(0),
                width,
                label='Taiwan',
                color=COLORS['Taiwan'],
            )

        if 'Korea' in pivot.columns:
            korea_bars = ax.bar(
                [i + width/2 for i in x],
                pivot['Korea'].fillna(0),
                width,
                label='Korea',
                color=COLORS['Korea'],
            )

        ax.set_xlabel('HS Code', fontsize=11)
        ax.set_ylabel('YoY Change (%)', fontsize=11)
        ax.set_title(f"{title} - {period}", fontsize=14, fontweight='bold')
        ax.set_xticks(x)
        ax.set_xticklabels(pivot.index, rotation=45, ha='right')
        legend = ax.legend()
        _style_legend(legend)
        ax.axhline(y=0, color=SPINE_COLOR, linestyle='-', linewidth=0.8)
        ax.grid(True, axis='y', alpha=0.3, color=GRID_COLOR)

    plt.tight_layout()

    return _figure_to_png(fig)


def generate_category_bar_chart(
    data: pd.DataFrame,
    country: str,
    period: str,
    top_n: int = 8,
) -> bytes:
    """
    Generate a ranked horizontal bar chart for HS category distribution.
    """
    fig, ax = plt.subplots(figsize=(11, 6))
    _apply_dark_theme(fig, ax)

    dist = _build_country_category_distribution(
        data=data,
        country=country,
        period=period,
        top_n=top_n,
    )

    if dist.empty:
        return _empty_chart_with_message(
            fig,
            ax,
            f"{country} Export Mix by HS Type",
            f"No category data for {country} - {period}",
        )

    dist = dist.sort_values('export_value_usd', ascending=True).copy()
    y_labels = [
        f"{row.hs_code} | {str(row.hs_description)[:40]}"
        for row in dist.itertuples(index=False)
    ]
    values_b = dist['export_value_usd'] / 1e9
    bars = ax.barh(
        y=y_labels,
        width=values_b,
        color=[CATEGORY_COLORS[i % len(CATEGORY_COLORS)] for i in range(len(dist))],
    )

    for bar, share in zip(bars, dist['share_pct']):
        ax.text(
            bar.get_width() + 0.02,
            bar.get_y() + bar.get_height() / 2,
            f"{share:.1f}%",
            va='center',
            ha='left',
            fontsize=9,
            color=TEXT_COLOR,
        )

    ax.set_xlabel('Export Value (USD Billions)', fontsize=11)
    ax.set_ylabel('HS Type', fontsize=11)
    ax.set_title(
        f"{country} Export Mix by HS Type - {period}",
        fontsize=14,
        fontweight='bold',
    )
    ax.grid(True, axis='x', alpha=0.3, color=GRID_COLOR)
    ax.set_xlim(0, max(values_b.max() * 1.18, 0.1))

    plt.tight_layout()
    return _figure_to_png(fig)


def generate_korea_country_stacked_chart(
    korea_full_data: pd.DataFrame,
    months: int = 36,
    top_n: int = 8,
) -> bytes:
    """
    Generate a stacked monthly time-series chart for Korea partner-country detail.

    Uses rows saved as country=Korea-<CC> from nitemtrade mode.
    """
    fig, ax = plt.subplots(figsize=(13, 6))
    _apply_dark_theme(fig, ax)

    detail = _prepare_korea_detail_rows(korea_full_data)
    if detail.empty:
        return _empty_chart_with_message(
            fig,
            ax,
            "Korea Export Time Series by Partner Country",
            "No Korea partner-country detail rows available",
        )

    grouped = detail.groupby(['data_period', 'country_code'], as_index=False)['export_value_usd'].sum()
    grouped = _limit_recent_periods(grouped, months=months)
    if grouped.empty:
        return _empty_chart_with_message(
            fig,
            ax,
            "Korea Export Time Series by Partner Country",
            "No valid periods available for Korea partner-country detail",
        )

    totals_by_country = grouped.groupby('country_code')['export_value_usd'].sum().sort_values(ascending=False)
    top_countries = totals_by_country.head(top_n).index.tolist()
    grouped['country_group'] = grouped['country_code'].where(
        grouped['country_code'].isin(top_countries),
        'Other',
    )
    grouped = grouped.groupby(['data_period', 'country_group'], as_index=False)['export_value_usd'].sum()

    pivot = grouped.pivot_table(
        index='data_period',
        columns='country_group',
        values='export_value_usd',
        aggfunc='sum',
        fill_value=0.0,
    ).reindex(sorted(grouped['data_period'].unique().tolist()))

    ordered_columns = [c for c in top_countries if c in pivot.columns]
    if 'Other' in pivot.columns:
        ordered_columns.append('Other')
    ordered_columns.extend([c for c in pivot.columns if c not in ordered_columns])
    pivot = pivot[ordered_columns]

    x = range(len(pivot.index))
    bottom = [0.0] * len(pivot.index)
    for idx, country_code in enumerate(pivot.columns):
        values_b = (pivot[country_code] / 1e9).values
        ax.bar(
            x,
            values_b,
            bottom=bottom,
            label=country_code,
            color=_get_country_color(country_code, idx),
            width=0.85,
        )
        bottom = [b + v for b, v in zip(bottom, values_b)]

    ax.set_title(
        "Korea Export Time Series by Partner Country (Stacked Monthly)",
        fontsize=14,
        fontweight='bold',
    )
    ax.set_xlabel('Period', fontsize=11)
    ax.set_ylabel('Export Value (USD Billions)', fontsize=11)
    ax.set_xticks(list(x))
    ax.set_xticklabels(list(pivot.index), rotation=45, ha='right')
    ax.grid(True, axis='y', alpha=0.3, color=GRID_COLOR)
    legend = ax.legend(
        title='Country',
        ncol=4,
        fontsize=8,
        title_fontsize=9,
        bbox_to_anchor=(1.0, 1.02),
        loc='upper left',
    )
    _style_legend(legend)

    plt.tight_layout()
    return _figure_to_png(fig)


def _build_korea_type_by_country_chart_data(
    korea_full_data: pd.DataFrame,
    months: int = 24,
    top_countries: int = 4,
    top_hs: int = 6,
) -> Tuple[pd.DataFrame, List[str], List[str]]:
    """Build long-form data for HS-type-within-country stacked monthly views."""
    detail = _prepare_korea_detail_rows(korea_full_data)
    if detail.empty:
        return pd.DataFrame(columns=['data_period', 'country_code', 'hs_group', 'export_value_usd']), [], []

    grouped = detail.groupby(['data_period', 'country_code', 'hs_code'], as_index=False)['export_value_usd'].sum()
    grouped = _limit_recent_periods(grouped, months=months)
    if grouped.empty:
        return pd.DataFrame(columns=['data_period', 'country_code', 'hs_group', 'export_value_usd']), [], []

    country_totals = grouped.groupby('country_code')['export_value_usd'].sum().sort_values(ascending=False)
    selected_countries = country_totals.head(top_countries).index.tolist()
    if not selected_countries:
        return pd.DataFrame(columns=['data_period', 'country_code', 'hs_group', 'export_value_usd']), [], []

    selected = grouped[grouped['country_code'].isin(selected_countries)].copy()
    hs_totals = selected.groupby('hs_code')['export_value_usd'].sum().sort_values(ascending=False)
    selected_hs = hs_totals.head(top_hs).index.tolist()
    selected['hs_group'] = selected['hs_code'].where(selected['hs_code'].isin(selected_hs), 'Other HS')
    chart_data = (
        selected.groupby(['data_period', 'country_code', 'hs_group'], as_index=False)['export_value_usd']
        .sum()
    )
    return chart_data, selected_countries, selected_hs


def _build_korea_country_by_type_chart_data(
    korea_full_data: pd.DataFrame,
    months: int = 24,
    top_hs: int = 4,
    top_countries: int = 8,
) -> Tuple[pd.DataFrame, List[str], List[str]]:
    """Build long-form data for country-within-HS-type stacked monthly views."""
    detail = _prepare_korea_detail_rows(korea_full_data)
    if detail.empty:
        return pd.DataFrame(columns=['data_period', 'hs_code', 'country_group', 'export_value_usd']), [], []

    grouped = detail.groupby(['data_period', 'hs_code', 'country_code'], as_index=False)['export_value_usd'].sum()
    grouped = _limit_recent_periods(grouped, months=months)
    if grouped.empty:
        return pd.DataFrame(columns=['data_period', 'hs_code', 'country_group', 'export_value_usd']), [], []

    hs_totals = grouped.groupby('hs_code')['export_value_usd'].sum().sort_values(ascending=False)
    selected_hs = hs_totals.head(top_hs).index.tolist()
    if not selected_hs:
        return pd.DataFrame(columns=['data_period', 'hs_code', 'country_group', 'export_value_usd']), [], []

    selected = grouped[grouped['hs_code'].isin(selected_hs)].copy()
    country_totals = selected.groupby('country_code')['export_value_usd'].sum().sort_values(ascending=False)
    selected_countries = country_totals.head(top_countries).index.tolist()
    selected['country_group'] = selected['country_code'].where(
        selected['country_code'].isin(selected_countries),
        'Other',
    )
    chart_data = (
        selected.groupby(['data_period', 'hs_code', 'country_group'], as_index=False)['export_value_usd']
        .sum()
    )
    return chart_data, selected_hs, selected_countries


def generate_korea_type_by_country_stacked_chart(
    korea_full_data: pd.DataFrame,
    months: int = 24,
    top_countries: int = 4,
    top_hs: int = 6,
) -> bytes:
    """
    Generate stacked monthly bars of HS mix for each top Korea partner country.
    """
    chart_data, selected_countries, selected_hs = _build_korea_type_by_country_chart_data(
        korea_full_data=korea_full_data,
        months=months,
        top_countries=top_countries,
        top_hs=top_hs,
    )

    fig_height = max(7, 2.8 * max(len(selected_countries), 1) + 1.5)
    fig, axes = plt.subplots(
        nrows=max(len(selected_countries), 1),
        ncols=1,
        figsize=(14, fig_height),
        sharex=True,
    )
    axes_list = _iter_axes(axes)
    _apply_dark_theme(fig, axes_list)

    if chart_data.empty or not selected_countries:
        return _empty_chart_with_message(
            fig,
            axes_list[0],
            "Korea HS Type Mix by Country (Stacked Monthly)",
            "No Korea detail data available for type-by-country chart",
        )

    for idx, country_code in enumerate(selected_countries):
        ax = axes_list[idx]
        subset = chart_data[chart_data['country_code'] == country_code].copy()
        pivot = subset.pivot_table(
            index='data_period',
            columns='hs_group',
            values='export_value_usd',
            aggfunc='sum',
            fill_value=0.0,
        )
        pivot = pivot.reindex(sorted(pivot.index))

        ordered_cols = [hs for hs in selected_hs if hs in pivot.columns]
        if 'Other HS' in pivot.columns:
            ordered_cols.append('Other HS')
        ordered_cols.extend([c for c in pivot.columns if c not in ordered_cols])
        pivot = pivot[ordered_cols]

        x = list(range(len(pivot.index)))
        bottom = [0.0] * len(pivot.index)
        for cidx, hs_group in enumerate(pivot.columns):
            values_b = (pivot[hs_group] / 1e9).values
            ax.bar(
                x,
                values_b,
                bottom=bottom,
                label=hs_group,
                color=CATEGORY_COLORS[cidx % len(CATEGORY_COLORS)],
                width=0.82,
            )
            bottom = [b + v for b, v in zip(bottom, values_b)]

        ax.set_ylabel(f"{country_code}\nUSD B", fontsize=10)
        ax.grid(True, axis='y', alpha=0.25, color=GRID_COLOR)
        if idx == len(selected_countries) - 1:
            ax.set_xticks(x)
            ax.set_xticklabels(list(pivot.index), rotation=45, ha='right')
            ax.set_xlabel('Period', fontsize=11)
        else:
            ax.set_xticks(x)
            ax.set_xticklabels([])

    handles, labels = axes_list[0].get_legend_handles_labels()
    legend = fig.legend(
        handles,
        labels,
        title='HS Type',
        loc='upper center',
        ncol=min(5, max(len(labels), 1)),
        bbox_to_anchor=(0.5, 1.02),
        fontsize=8,
        title_fontsize=9,
    )
    _style_legend(legend)

    fig.suptitle(
        "Korea HS Type Mix by Partner Country (Stacked Monthly)",
        fontsize=14,
        fontweight='bold',
        color=TEXT_COLOR,
        y=1.05,
    )
    plt.tight_layout()
    return _figure_to_png(fig)


def generate_korea_country_by_type_stacked_chart(
    korea_full_data: pd.DataFrame,
    months: int = 24,
    top_hs: int = 4,
    top_countries: int = 8,
) -> bytes:
    """
    Generate stacked monthly bars of partner-country mix for each top Korea HS type.
    """
    chart_data, selected_hs, selected_countries = _build_korea_country_by_type_chart_data(
        korea_full_data=korea_full_data,
        months=months,
        top_hs=top_hs,
        top_countries=top_countries,
    )

    fig_height = max(7, 2.8 * max(len(selected_hs), 1) + 1.5)
    fig, axes = plt.subplots(
        nrows=max(len(selected_hs), 1),
        ncols=1,
        figsize=(14, fig_height),
        sharex=True,
    )
    axes_list = _iter_axes(axes)
    _apply_dark_theme(fig, axes_list)

    if chart_data.empty or not selected_hs:
        return _empty_chart_with_message(
            fig,
            axes_list[0],
            "Korea Partner Country Mix by HS Type (Stacked Monthly)",
            "No Korea detail data available for country-by-type chart",
        )

    for idx, hs_code in enumerate(selected_hs):
        ax = axes_list[idx]
        subset = chart_data[chart_data['hs_code'] == hs_code].copy()
        pivot = subset.pivot_table(
            index='data_period',
            columns='country_group',
            values='export_value_usd',
            aggfunc='sum',
            fill_value=0.0,
        )
        pivot = pivot.reindex(sorted(pivot.index))

        ordered_cols = [c for c in selected_countries if c in pivot.columns]
        if 'Other' in pivot.columns:
            ordered_cols.append('Other')
        ordered_cols.extend([c for c in pivot.columns if c not in ordered_cols])
        pivot = pivot[ordered_cols]

        x = list(range(len(pivot.index)))
        bottom = [0.0] * len(pivot.index)
        for cidx, country_group in enumerate(pivot.columns):
            values_b = (pivot[country_group] / 1e9).values
            ax.bar(
                x,
                values_b,
                bottom=bottom,
                label=country_group,
                color=_get_country_color(country_group, cidx),
                width=0.82,
            )
            bottom = [b + v for b, v in zip(bottom, values_b)]

        ax.set_ylabel(f"{hs_code}\nUSD B", fontsize=10)
        ax.grid(True, axis='y', alpha=0.25, color=GRID_COLOR)
        if idx == len(selected_hs) - 1:
            ax.set_xticks(x)
            ax.set_xticklabels(list(pivot.index), rotation=45, ha='right')
            ax.set_xlabel('Period', fontsize=11)
        else:
            ax.set_xticks(x)
            ax.set_xticklabels([])

    handles, labels = axes_list[0].get_legend_handles_labels()
    legend = fig.legend(
        handles,
        labels,
        title='Partner Country',
        loc='upper center',
        ncol=min(6, max(len(labels), 1)),
        bbox_to_anchor=(0.5, 1.02),
        fontsize=8,
        title_fontsize=9,
    )
    _style_legend(legend)

    fig.suptitle(
        "Korea Partner Country Mix by HS Type (Stacked Monthly)",
        fontsize=14,
        fontweight='bold',
        color=TEXT_COLOR,
        y=1.05,
    )
    plt.tight_layout()
    return _figure_to_png(fig)


def generate_group_by_country_chart(
    detail_data: pd.DataFrame,
    country_prefix: str,
    group_name: str,
    hs_codes: list,
    destinations: list,
    months: int = 24,
) -> bytes:
    """
    Generate a grouped bar chart showing exports by destination country
    for a commodity group (set of HS codes).

    Args:
        detail_data: Full dataset with <Country>-<CC> rows
        country_prefix: "Korea" or "Taiwan"
        group_name: e.g. "Memory (DRAM, NAND)"
        hs_codes: HS codes in this group
        destinations: Country codes to chart
        months: Months of history to include
    """
    fig, ax = plt.subplots(figsize=(12, 6))
    _apply_dark_theme(fig, ax)

    if detail_data is None or detail_data.empty:
        return _empty_chart_with_message(
            fig, ax,
            f"{group_name} — {country_prefix} Exports by Destination",
            f"No {country_prefix} per-country data available",
        )

    prefix = f"{country_prefix}-"
    detail = detail_data[
        detail_data['country'].astype(str).str.startswith(prefix, na=False)
    ].copy()
    if detail.empty:
        return _empty_chart_with_message(
            fig, ax,
            f"{group_name} — {country_prefix} Exports by Destination",
            f"No {country_prefix} per-country detail rows available",
        )

    detail['country_code'] = detail['country'].astype(str).str.replace(prefix, '', regex=False)
    detail['hs_code'] = detail['hs_code'].astype(str)
    detail['export_value_usd'] = pd.to_numeric(detail['export_value_usd'], errors='coerce').fillna(0.0)

    # Filter to target HS codes and destinations
    detail = detail[
        (detail['hs_code'].isin(hs_codes)) &
        (detail['country_code'].isin(destinations))
    ]
    if detail.empty:
        return _empty_chart_with_message(
            fig, ax,
            f"{group_name} — {country_prefix} Exports by Destination",
            f"No data for selected HS codes/destinations",
        )

    grouped = detail.groupby(['data_period', 'country_code'], as_index=False)['export_value_usd'].sum()
    grouped = _limit_recent_periods(grouped, months=months)
    if grouped.empty:
        return _empty_chart_with_message(
            fig, ax,
            f"{group_name} — {country_prefix} Exports by Destination",
            f"No data after period filtering",
        )

    pivot = grouped.pivot_table(
        index='data_period',
        columns='country_code',
        values='export_value_usd',
        aggfunc='sum',
        fill_value=0.0,
    )
    pivot = pivot.reindex(sorted(pivot.index))

    # Order columns by destinations list
    ordered_cols = [c for c in destinations if c in pivot.columns]
    ordered_cols.extend([c for c in pivot.columns if c not in ordered_cols])
    pivot = pivot[ordered_cols]

    n_periods = len(pivot.index)
    n_countries = len(pivot.columns)
    if n_countries == 0 or n_periods == 0:
        return _empty_chart_with_message(
            fig, ax,
            f"{group_name} — {country_prefix} Exports by Destination",
            "No data to plot",
        )

    x = list(range(n_periods))
    bottom = [0.0] * n_periods

    for idx, country_code in enumerate(pivot.columns):
        values_m = (pivot[country_code] / 1e6).values  # millions
        ax.bar(
            x,
            values_m,
            bottom=bottom,
            width=0.82,
            label=country_code,
            color=_get_country_color(country_code, idx),
        )
        bottom = [b + v for b, v in zip(bottom, values_m)]

    ax.set_title(
        f"{group_name} — {country_prefix} Exports by Destination (Stacked Monthly)",
        fontsize=14,
        fontweight='bold',
    )
    ax.set_xlabel('Period', fontsize=11)
    ax.set_ylabel('Export Value (USD Millions)', fontsize=11)
    ax.set_xticks(x)
    ax.set_xticklabels(list(pivot.index), rotation=45, ha='right')
    ax.grid(True, axis='y', alpha=0.3, color=GRID_COLOR)
    legend = ax.legend(
        title='Destination',
        fontsize=9,
        title_fontsize=10,
    )
    _style_legend(legend)

    plt.tight_layout()
    return _figure_to_png(fig)


def build_top_yoy_table_data(
    taiwan_data: pd.DataFrame,
    korea_data: pd.DataFrame,
    period: str,
) -> pd.DataFrame:
    """
    Build a DataFrame of top YoY changes across both countries for the period,
    sorted by absolute YoY descending.

    Returns DataFrame with columns:
        country, hs_code, hs_description, group_name, export_value_usd, yoy_change_pct
    """
    import warnings
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', category=FutureWarning, message='.*empty or all-NA.*')
        combined = pd.concat([taiwan_data, korea_data], ignore_index=True)

    period_data = combined[
        (combined['data_period'] == period) &
        (~combined['country'].astype(str).str.contains('-', na=False))  # exclude detail rows
    ].copy()

    if period_data.empty:
        return pd.DataFrame(columns=[
            'country', 'hs_code', 'hs_description', 'group_name',
            'export_value_usd', 'yoy_change_pct',
        ])

    # Map HS codes to category group names
    hs_to_group = {}
    for group_name, codes in config.CATEGORY_GROUPS.items():
        for code in codes:
            # An HS code may belong to multiple groups; pick the first
            if code not in hs_to_group:
                hs_to_group[code] = group_name

    period_data['group_name'] = period_data['hs_code'].map(hs_to_group).fillna('Other')
    period_data['yoy_change_pct'] = pd.to_numeric(period_data['yoy_change_pct'], errors='coerce')

    result = period_data[
        period_data['yoy_change_pct'].notna()
    ][['country', 'hs_code', 'hs_description', 'group_name', 'export_value_usd', 'yoy_change_pct']].copy()

    result['_abs_yoy'] = result['yoy_change_pct'].abs()
    result = result.sort_values('_abs_yoy', ascending=False).drop(columns=['_abs_yoy'])

    return result.reset_index(drop=True)


def generate_hs_code_trend_chart(
    hs_code: str,
    months: int = 12,
) -> bytes:
    """
    Generate a trend chart for a specific HS code comparing both countries.

    Args:
        hs_code: HS code to chart
        months: Number of months of history

    Returns:
        PNG image as bytes
    """
    storage = get_storage()

    fig, ax = plt.subplots(figsize=(10, 5))
    _apply_dark_theme(fig, ax)

    for country, color in [('Taiwan', COLORS['Taiwan']), ('Korea', COLORS['Korea'])]:
        trend = storage.get_trend_data(hs_code, country, months)
        if not trend.empty:
            dates = [datetime.strptime(p, '%Y-%m') for p in trend['data_period']]
            values = trend['export_value_usd'] / 1e6  # Convert to millions

            ax.plot(
                dates,
                values,
                color=color,
                marker='o',
                linewidth=2,
                label=country,
            )

    description = config.HS_CODES.get(hs_code, hs_code)
    ax.set_title(f"HS {hs_code}: {description}", fontsize=12, fontweight='bold')
    ax.set_xlabel('Period', fontsize=10)
    ax.set_ylabel('Export Value (USD Millions)', fontsize=10)
    legend = ax.legend()
    _style_legend(legend)
    ax.grid(True, alpha=0.3, color=GRID_COLOR)

    ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
    plt.xticks(rotation=45)

    plt.tight_layout()

    return _figure_to_png(fig)


def generate_all_charts(
    taiwan_data: pd.DataFrame,
    korea_data: pd.DataFrame,
    period: str,
    korea_full_data: Optional[pd.DataFrame] = None,
    taiwan_full_data: Optional[pd.DataFrame] = None,
) -> Dict[str, bytes]:
    """
    Generate all charts for the email report.

    Args:
        taiwan_data: Taiwan export data (aggregate rows only)
        korea_data: Korea export data (aggregate rows only)
        period: Current data period (YYYY-MM)
        korea_full_data: Korea dataset including detail rows (country=Korea-<CC>)
        taiwan_full_data: Taiwan dataset including detail rows (country=Taiwan-<CC>), Phase 2

    Returns:
        Dictionary mapping chart names to PNG bytes
    """
    charts = {}

    # Combine for some charts
    combined = pd.concat([taiwan_data, korea_data], ignore_index=True)

    try:
        charts['trend'] = generate_trend_chart(taiwan_data, korea_data)
        logger.info("Generated trend chart")
    except Exception as e:
        logger.error(f"Failed to generate trend chart: {e}")

    try:
        charts['yoy_comparison'] = generate_yoy_comparison_chart(combined, period)
        logger.info("Generated YoY comparison chart")
    except Exception as e:
        logger.error(f"Failed to generate YoY chart: {e}")

    try:
        charts['taiwan_category_bar'] = generate_category_bar_chart(
            combined,
            country='Taiwan',
            period=period,
            top_n=8,
        )
        logger.info("Generated Taiwan category bar chart")
    except Exception as e:
        logger.error(f"Failed to generate Taiwan category bar chart: {e}")

    try:
        charts['korea_category_bar'] = generate_category_bar_chart(
            combined,
            country='Korea',
            period=period,
            top_n=8,
        )
        logger.info("Generated Korea category bar chart")
    except Exception as e:
        logger.error(f"Failed to generate Korea category bar chart: {e}")

    if korea_full_data is None:
        korea_full_data = korea_data
    try:
        charts['korea_country_stacked'] = generate_korea_country_stacked_chart(
            korea_full_data=korea_full_data,
            months=36,
            top_n=8,
        )
        logger.info("Generated Korea country stacked chart")
    except Exception as e:
        logger.error(f"Failed to generate Korea country stacked chart: {e}")

    try:
        charts['korea_type_by_country_stacked'] = generate_korea_type_by_country_stacked_chart(
            korea_full_data=korea_full_data,
            months=24,
            top_countries=4,
            top_hs=6,
        )
        logger.info("Generated Korea type-by-country stacked chart")
    except Exception as e:
        logger.error(f"Failed to generate Korea type-by-country stacked chart: {e}")

    try:
        charts['korea_country_by_type_stacked'] = generate_korea_country_by_type_stacked_chart(
            korea_full_data=korea_full_data,
            months=24,
            top_hs=4,
            top_countries=8,
        )
        logger.info("Generated Korea country-by-type stacked chart")
    except Exception as e:
        logger.error(f"Failed to generate Korea country-by-type stacked chart: {e}")

    # Korea group × country charts
    korea_group_chart_keys = {
        "Memory (DRAM, NAND)": "korea_memory_by_country",
        "Server Products": "korea_server_by_country",
        "Semiconductor Equipment": "korea_equipment_by_country",
    }
    for group_name, chart_key in korea_group_chart_keys.items():
        group_cfg = config.KOREA_CHART_GROUPS.get(group_name)
        group_hs = config.CATEGORY_GROUPS.get(group_name)
        if group_cfg and group_hs:
            try:
                charts[chart_key] = generate_group_by_country_chart(
                    detail_data=korea_full_data,
                    country_prefix="Korea",
                    group_name=group_name,
                    hs_codes=group_hs,
                    destinations=group_cfg,
                )
                logger.info("Generated %s chart", chart_key)
            except Exception as e:
                logger.error("Failed to generate %s chart: %s", chart_key, e)

    # Taiwan group × country charts (Phase 2 — requires Taiwan-<CC> detail rows)
    if taiwan_full_data is not None and not taiwan_full_data.empty:
        has_tw_detail = taiwan_full_data['country'].astype(str).str.startswith('Taiwan-', na=False).any()
        if has_tw_detail:
            tw_group_chart_keys = {
                "AI Server / Processor": "taiwan_ai_server_by_country",
                "ABF Substrates": "taiwan_abf_by_country",
                "CCL & Glass": "taiwan_ccl_glass_by_country",
            }
            for group_name, chart_key in tw_group_chart_keys.items():
                group_cfg = config.TAIWAN_CHART_GROUPS.get(group_name)
                group_hs = config.CATEGORY_GROUPS.get(group_name)
                if group_cfg and group_hs:
                    try:
                        charts[chart_key] = generate_group_by_country_chart(
                            detail_data=taiwan_full_data,
                            country_prefix="Taiwan",
                            group_name=group_name,
                            hs_codes=group_hs,
                            destinations=group_cfg,
                        )
                        logger.info("Generated %s chart", chart_key)
                    except Exception as e:
                        logger.error("Failed to generate %s chart: %s", chart_key, e)

    return charts


def export_chart_data_csvs(
    taiwan_data: pd.DataFrame,
    korea_data: pd.DataFrame,
    period: str,
    korea_full_data: Optional[pd.DataFrame] = None,
    output_dir: Optional[str] = None,
) -> List[str]:
    """
    Export chart-ready datasets as CSV so plots are easy to reproduce externally.
    """
    output_dir = output_dir or os.path.join(config.DATA_DIR, "chart_data")
    os.makedirs(output_dir, exist_ok=True)
    exported_paths: List[str] = []

    def _write_csv(df: pd.DataFrame, filename: str) -> None:
        if df is None or df.empty:
            return
        path = os.path.join(output_dir, filename)
        df.to_csv(path, index=False)
        exported_paths.append(path)

    # Trend chart source data
    trend_rows = []
    for country, frame in [('Taiwan', taiwan_data), ('Korea', korea_data)]:
        if frame is None or frame.empty:
            continue
        grouped = frame.groupby('data_period', as_index=False)['export_value_usd'].sum()
        grouped['country'] = country
        grouped['export_value_usd_billions'] = grouped['export_value_usd'] / 1e9
        trend_rows.append(grouped[['data_period', 'country', 'export_value_usd', 'export_value_usd_billions']])
    if trend_rows:
        trend_df = pd.concat(trend_rows, ignore_index=True).sort_values(['data_period', 'country'])
        _write_csv(trend_df, "chart_data_trend_monthly.csv")

    # YoY chart source data for the report period
    combined = pd.concat([taiwan_data, korea_data], ignore_index=True)
    yoy_df = combined[combined['data_period'] == period][['country', 'hs_code', 'hs_description', 'yoy_change_pct']]
    yoy_df = yoy_df.sort_values(['country', 'hs_code'])
    _write_csv(yoy_df, f"chart_data_yoy_{period}.csv")

    # Category distribution source data (pie replacement)
    tw_dist = _build_country_category_distribution(combined, 'Taiwan', period, top_n=8)
    _write_csv(tw_dist, f"chart_data_taiwan_category_{period}.csv")

    kr_dist = _build_country_category_distribution(combined, 'Korea', period, top_n=8)
    _write_csv(kr_dist, f"chart_data_korea_category_{period}.csv")

    if korea_full_data is None:
        korea_full_data = korea_data

    # Korea partner-country stacked chart source data
    detail = _prepare_korea_detail_rows(korea_full_data)
    if not detail.empty:
        partner_monthly = detail.groupby(['data_period', 'country_code'], as_index=False)['export_value_usd'].sum()
        partner_monthly['export_value_usd_billions'] = partner_monthly['export_value_usd'] / 1e9
        _write_csv(
            partner_monthly.sort_values(['data_period', 'country_code']),
            "chart_data_korea_partner_monthly.csv",
        )

    # Korea HS-type-by-country stacked chart source data
    type_by_country, selected_countries, selected_hs = _build_korea_type_by_country_chart_data(
        korea_full_data=korea_full_data,
        months=24,
        top_countries=4,
        top_hs=6,
    )
    if not type_by_country.empty:
        type_by_country = type_by_country.copy()
        type_by_country['selected_countries'] = ",".join(selected_countries)
        type_by_country['selected_hs_types'] = ",".join(selected_hs)
        type_by_country['export_value_usd_billions'] = type_by_country['export_value_usd'] / 1e9
        _write_csv(
            type_by_country.sort_values(['country_code', 'data_period', 'hs_group']),
            "chart_data_korea_type_by_country_monthly.csv",
        )

    # Korea country-by-HS-type stacked chart source data
    country_by_type, selected_hs2, selected_countries2 = _build_korea_country_by_type_chart_data(
        korea_full_data=korea_full_data,
        months=24,
        top_hs=4,
        top_countries=8,
    )
    if not country_by_type.empty:
        country_by_type = country_by_type.copy()
        country_by_type['selected_hs_types'] = ",".join(selected_hs2)
        country_by_type['selected_countries'] = ",".join(selected_countries2)
        country_by_type['export_value_usd_billions'] = country_by_type['export_value_usd'] / 1e9
        _write_csv(
            country_by_type.sort_values(['hs_code', 'data_period', 'country_group']),
            "chart_data_korea_country_by_type_monthly.csv",
        )

    return exported_paths


def save_chart_to_file(chart_bytes: bytes, filepath: str) -> None:
    """Save chart bytes to a file (for debugging/archiving)."""
    with open(filepath, 'wb') as f:
        f.write(chart_bytes)
    logger.info(f"Saved chart to {filepath}")
