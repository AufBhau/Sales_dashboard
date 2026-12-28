"""Shared sales aggregates for dashboard, insights, charts, and PDF."""
from django.db.models import Count, Max, Min, Sum

from .format_utils import compact_number, sparkline_points


def _f(value):
    if value is None:
        return 0.0
    return float(value)


def fetch_sales_aggregates(queryset):
    """
    Load KPIs + grouped series in a small fixed number of SQL queries.
    Clears model Meta.ordering so aggregates skip useless ORDER BY.
    """
    qs = queryset.order_by()
    totals = qs.aggregate(
        revenue=Sum('revenue'),
        leads=Sum('leads'),
        conversions=Sum('conversions'),
        min_date=Min('date'),
        max_date=Max('date'),
        n=Count('id'),
    )
    n = int(totals['n'] or 0)
    if n == 0:
        return {
            'empty': True,
            'n': 0,
            'revenue': 0.0,
            'leads': 0.0,
            'conversions': 0.0,
            'conversion_rate': 0.0,
            'min_date': None,
            'max_date': None,
            'by_date': [],
            'by_product': [],
            'by_region': [],
        }

    by_date = list(
        qs.values('date')
        .annotate(
            revenue=Sum('revenue'),
            leads=Sum('leads'),
            conversions=Sum('conversions'),
        )
        .order_by('date')
    )
    by_product = list(
        qs.values('product')
        .annotate(
            revenue=Sum('revenue'),
            leads=Sum('leads'),
            conversions=Sum('conversions'),
        )
        .order_by('-revenue')
    )
    by_region = list(
        qs.values('region')
        .annotate(
            revenue=Sum('revenue'),
            leads=Sum('leads'),
            conversions=Sum('conversions'),
        )
        .order_by('-revenue')
    )

    revenue = _f(totals['revenue'])
    leads = _f(totals['leads'])
    conversions = _f(totals['conversions'])
    return {
        'empty': False,
        'n': n,
        'revenue': revenue,
        'leads': leads,
        'conversions': conversions,
        'conversion_rate': (conversions / leads * 100) if leads > 0 else 0.0,
        'min_date': totals['min_date'],
        'max_date': totals['max_date'],
        'by_date': [
            {
                'date': row['date'],
                'revenue': _f(row['revenue']),
                'leads': _f(row['leads']),
                'conversions': _f(row['conversions']),
            }
            for row in by_date
        ],
        'by_product': [
            {
                'product': row['product'],
                'revenue': _f(row['revenue']),
                'leads': _f(row['leads']),
                'conversions': _f(row['conversions']),
            }
            for row in by_product
        ],
        'by_region': [
            {
                'region': row['region'],
                'revenue': _f(row['revenue']),
                'leads': _f(row['leads']),
                'conversions': _f(row['conversions']),
            }
            for row in by_region
        ],
    }


def fetch_comparison_totals(queryset):
    if queryset is None:
        return None
    qs = queryset.order_by()
    totals = qs.aggregate(
        revenue=Sum('revenue'),
        leads=Sum('leads'),
        conversions=Sum('conversions'),
        n=Count('id'),
    )
    if not totals['n']:
        return None
    revenue = _f(totals['revenue'])
    leads = _f(totals['leads'])
    conversions = _f(totals['conversions'])
    return {
        'revenue': revenue,
        'leads': leads,
        'conversions': conversions,
        'conversion_rate': (conversions / leads * 100) if leads > 0 else 0.0,
        'n': int(totals['n']),
    }


def build_comp_metrics(current, previous):
    if not previous:
        return None
    return {
        'revenue': previous['revenue'],
        'leads': previous['leads'],
        'conversions': previous['conversions'],
        'conversion_rate': previous['conversion_rate'],
        'revenue_change': (
            ((current['revenue'] - previous['revenue']) / previous['revenue'] * 100)
            if previous['revenue'] > 0
            else 0
        ),
        'leads_change': (
            ((current['leads'] - previous['leads']) / previous['leads'] * 100)
            if previous['leads'] > 0
            else 0
        ),
        'conversions_change': (
            ((current['conversions'] - previous['conversions']) / previous['conversions'] * 100)
            if previous['conversions'] > 0
            else 0
        ),
        'conv_rate_change': current['conversion_rate'] - previous['conversion_rate'],
    }


def build_rankings(aggs, limit=5):
    revenue = aggs['revenue']
    top_products = []
    for row in aggs['by_product'][:limit]:
        total = row['revenue']
        top_products.append({
            'product': row['product'],
            'total': total,
            'share': (total / revenue * 100) if revenue else 0,
        })
    if top_products:
        lead = top_products[0]['share'] or 1
        for row in top_products:
            row['bar'] = min(100.0, row['share'] / lead * 100)

    top_regions = []
    for row in aggs['by_region'][:limit]:
        total = row['revenue']
        top_regions.append({
            'region': row['region'],
            'total': total,
            'share': (total / revenue * 100) if revenue else 0,
        })
    if top_regions:
        lead = top_regions[0]['share'] or 1
        for row in top_regions:
            row['bar'] = min(100.0, row['share'] / lead * 100)

    return top_products, top_regions


def build_sparklines(by_date):
    if not by_date:
        return None
    series = by_date
    if len(series) > 60:
        step = max(1, len(series) // 40)
        series = series[::step]

    dates = [row['date'].isoformat() for row in series]
    revenue = [row['revenue'] for row in series]
    leads = [row['leads'] for row in series]
    conversions = [row['conversions'] for row in series]
    rates = [
        (c / l * 100) if l > 0 else 0.0
        for c, l in zip(conversions, leads)
    ]

    def pack(values, color):
        points, _, _ = sparkline_points(values)
        return {'points': points, 'color': color, 'values': values}

    return {
        'dates': dates,
        'revenue': pack(revenue, '#6366f1'),
        'leads': pack(leads, '#06b6d4'),
        'conversions': pack(conversions, '#10b981'),
        'rate': pack(rates, '#f59e0b'),
    }


def calculate_insights_from_aggs(aggs, comparison=None, today=None):
    """Insight cards from precomputed aggregates (no extra SQL)."""
    insights = []
    if aggs.get('empty'):
        return insights

    current_revenue = aggs['revenue']
    current_leads = aggs['leads']
    current_conversions = aggs['conversions']
    current_conv_rate = aggs['conversion_rate']
    products = aggs['by_product']
    regions = aggs['by_region']

    if products:
        best_product = products[0]
        worst_product = products[-1]
        best_total = best_product['revenue']
        worst_total = worst_product['revenue']
        share = (best_total / current_revenue * 100) if current_revenue else 0
        product_delta = None
        # Comparison product deltas need another query; skip to keep dashboard fast

        insights.append({
            'type': 'success',
            'icon': '🏆',
            'title': 'Top Performer',
            'headline': best_product['product'],
            'metric': f"{compact_number(best_total, currency=True)} revenue",
            'delta': product_delta,
            'message': f"{best_product['product']} leads with {compact_number(best_total, currency=True)}",
            'detail': (
                f"Contributes {share:.1f}% of filtered revenue. "
                f"Ranked #1 of {len(products)} products in this period."
            ),
            'filter_param': 'product',
            'filter_value': best_product['product'],
        })

        if len(products) > 1 and worst_total < best_total * 0.3:
            insights.append({
                'type': 'warning',
                'icon': '⚠️',
                'title': 'Underperformer',
                'headline': worst_product['product'],
                'metric': f"{compact_number(worst_total, currency=True)} revenue",
                'delta': None,
                'message': f"{worst_product['product']} needs attention",
                'detail': (
                    f"Only {compact_number(worst_total, currency=True)} vs "
                    f"{compact_number(best_total, currency=True)} for the leader "
                    f"({(worst_total / best_total * 100) if best_total else 0:.0f}% of top)."
                ),
                'filter_param': 'product',
                'filter_value': worst_product['product'],
            })

    if regions:
        best_region = None
        best_conv_rate = 0.0
        for region in regions:
            leads = region['leads']
            conversions = region['conversions']
            conv_rate = (conversions / leads * 100) if leads > 0 else 0.0
            if conv_rate > best_conv_rate:
                best_conv_rate = conv_rate
                best_region = region

        if best_region:
            insights.append({
                'type': 'info',
                'icon': '🌍',
                'title': 'Best Region',
                'headline': best_region['region'],
                'metric': f"{best_conv_rate:.1f}% conversion",
                'delta': None,
                'message': f"{best_region['region']} leads conversion at {best_conv_rate:.1f}%",
                'detail': (
                    f"{compact_number(best_region['conversions'])} conversions from "
                    f"{compact_number(best_region['leads'])} leads. "
                    f"Revenue: {compact_number(best_region['revenue'], currency=True)}."
                ),
                'filter_param': 'region',
                'filter_value': best_region['region'],
            })

    if current_conv_rate > 30:
        insights.append({
            'type': 'success',
            'icon': '🎯',
            'title': 'Excellent Conversion',
            'headline': f"{current_conv_rate:.1f}%",
            'metric': 'overall conversion rate',
            'delta': None,
            'message': f"{current_conv_rate:.1f}% conversion is outstanding",
            'detail': 'Above the 30% high-performance threshold for this filtered view.',
            'filter_param': '',
            'filter_value': '',
        })
    elif current_conv_rate < 20 and current_leads > 0:
        insights.append({
            'type': 'warning',
            'icon': '📉',
            'title': 'Low Conversion',
            'headline': f"{current_conv_rate:.1f}%",
            'metric': 'overall conversion rate',
            'delta': None,
            'message': f"Conversion of {current_conv_rate:.1f}% could be improved",
            'detail': 'Below the 20% target. Check underperforming products and regions.',
            'filter_param': '',
            'filter_value': '',
        })

    if comparison:
        comp_revenue = comparison['revenue']
        comp_leads = comparison['leads']
        if comp_revenue > 0:
            revenue_change = ((current_revenue - comp_revenue) / comp_revenue * 100)
            if abs(revenue_change) > 5:
                insights.append({
                    'type': 'success' if revenue_change > 0 else 'danger',
                    'icon': '📈' if revenue_change > 0 else '📉',
                    'title': 'Revenue Momentum',
                    'headline': compact_number(current_revenue, currency=True),
                    'metric': 'vs previous period',
                    'delta': revenue_change,
                    'message': f"Revenue {'up' if revenue_change > 0 else 'down'} {abs(revenue_change):.1f}%",
                    'detail': (
                        f"Current {compact_number(current_revenue, currency=True)} vs "
                        f"previous {compact_number(comp_revenue, currency=True)}."
                    ),
                    'filter_param': '',
                    'filter_value': '',
                })
        if comp_leads > 0:
            leads_change = ((current_leads - comp_leads) / comp_leads * 100)
            if abs(leads_change) > 10:
                insights.append({
                    'type': 'info' if leads_change > 0 else 'warning',
                    'icon': '🚀' if leads_change > 0 else '⬇️',
                    'title': 'Lead Generation',
                    'headline': compact_number(current_leads),
                    'metric': 'vs previous period',
                    'delta': leads_change,
                    'message': f"Leads {'up' if leads_change > 0 else 'down'} {abs(leads_change):.1f}%",
                    'detail': (
                        f"Current {compact_number(current_leads)} vs "
                        f"previous {compact_number(comp_leads)} leads."
                    ),
                    'filter_param': '',
                    'filter_value': '',
                })

    if today and aggs['max_date']:
        days_old = (today - aggs['max_date']).days
        if days_old > 7:
            insights.append({
                'type': 'warning',
                'icon': '⏰',
                'title': 'Data Freshness',
                'headline': f"{days_old} days old",
                'metric': 'latest record age',
                'delta': None,
                'message': f"Latest data is {days_old} days old",
                'detail': (
                    f"Most recent date in view: {aggs['max_date']}. "
                    "Upload a newer CSV or widen filters if this is unexpected."
                ),
                'filter_param': '',
                'filter_value': '',
            })

    return insights[:6]


def _chart_money(value):
    """Short money label for bar text / axes (e.g. $1.2M)."""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "$0"
    sign = "-" if num < 0 else ""
    num = abs(num)
    if num >= 1_000_000_000:
        return f"{sign}${num / 1_000_000_000:.1f}B".replace(".0B", "B")
    if num >= 1_000_000:
        return f"{sign}${num / 1_000_000:.1f}M".replace(".0M", "M")
    if num >= 1_000:
        return f"{sign}${num / 1_000:.1f}K".replace(".0K", "K")
    return f"{sign}${num:,.0f}"


def _chart_count(value):
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "0"
    if abs(num) >= 1_000_000:
        return f"{num / 1_000_000:.1f}M".replace(".0M", "M")
    if abs(num) >= 1_000:
        return f"{num / 1_000:.1f}K".replace(".0K", "K")
    return f"{num:,.0f}"


def _hbar_height(n_categories, row_px=34, base=110, minimum=300, maximum=560):
    return min(maximum, max(minimum, base + n_categories * row_px))


def build_chart_payloads(aggs):
    """
    Compact chart specs for client-side Plotly.newPlot.

    Tuned for long product/region labels: horizontal bars, automargin,
    value labels, and readable legends.
    """
    if aggs.get('empty'):
        return {}

    by_date = aggs['by_date']
    # Descending by revenue (largest first) — reverse for h-bars so largest sits on top
    by_product_desc = list(aggs['by_product'])
    by_region_desc = list(aggs['by_region'])
    by_product_hbar = list(reversed(by_product_desc))
    by_region_hbar = list(reversed(by_region_desc))

    font = {'family': 'DM Sans, system-ui, sans-serif', 'size': 12}
    palette = [
        '#4f46e5', '#0891b2', '#059669', '#d97706', '#db2777',
        '#7c3aed', '#2563eb', '#0d9488', '#ca8a04', '#e11d48',
        '#6366f1', '#14b8a6',
    ]

    product_labels = [r['product'] for r in by_product_hbar]
    product_totals = [r['revenue'] for r in by_product_hbar]
    product_text = [_chart_money(v) for v in product_totals]

    region_labels = [r['region'] for r in by_region_hbar]
    region_totals = [r['revenue'] for r in by_region_hbar]
    region_text = [_chart_money(v) for v in region_totals]

    region_conv = [
        {
            'region': r['region'],
            'rate': (r['conversions'] / r['leads'] * 100) if r['leads'] > 0 else 0.0,
            'leads': r['leads'],
            'conversions': r['conversions'],
        }
        for r in by_region_desc
    ]
    region_conv_hbar = sorted(region_conv, key=lambda x: x['rate'])

    n_products = len(product_labels)
    n_regions = len(region_labels)
    product_h = _hbar_height(n_products)
    region_h = _hbar_height(n_regions, row_px=32, minimum=280)
    funnel_h = _hbar_height(n_products, row_px=40, base=130, minimum=340, maximum=620)

    # Downsample very dense daily series for readability (keep shape)
    trend_dates = by_date
    if len(trend_dates) > 120:
        step = max(1, len(trend_dates) // 90)
        trend_dates = trend_dates[::step]
        if trend_dates[-1] is not by_date[-1]:
            trend_dates = list(trend_dates) + [by_date[-1]]

    return {
        'revenue_trend': {
            'data': [{
                'type': 'scatter',
                'mode': 'lines',
                'name': 'Revenue',
                'x': [r['date'].isoformat() for r in trend_dates],
                'y': [r['revenue'] for r in trend_dates],
                'line': {'color': '#4f46e5', 'width': 2.5, 'shape': 'spline'},
                'fill': 'tozeroy',
                'fillcolor': 'rgba(79, 70, 229, 0.12)',
                'hovertemplate': (
                    '<b>%{x|%b %d, %Y}</b><br>'
                    'Revenue: %{customdata}<extra></extra>'
                ),
                'customdata': [_chart_money(r['revenue']) for r in trend_dates],
            }],
            'layout': {
                'height': 360,
                'margin': {'l': 64, 'r': 28, 't': 56, 'b': 48},
                'font': font,
                'title': {
                    'text': 'Revenue over time',
                    'font': {'size': 15, 'color': '#0f172a'},
                    'x': 0.02,
                    'xanchor': 'left',
                },
                'xaxis': {
                    'title': '',
                    'showgrid': False,
                    'automargin': True,
                    'tickformat': '%b %Y',
                    'nticks': 8,
                },
                'yaxis': {
                    'title': 'Revenue',
                    'automargin': True,
                    'tickprefix': '$',
                    'separatethousands': True,
                    'gridcolor': 'rgba(148, 163, 184, 0.25)',
                    'zeroline': False,
                },
                'hovermode': 'x unified',
            },
        },
        'product_revenue': {
            'data': [{
                'type': 'bar',
                'orientation': 'h',
                'y': product_labels,
                'x': product_totals,
                'text': product_text,
                'textposition': 'outside',
                'cliponaxis': False,
                'insidetextanchor': 'middle',
                'textfont': {'size': 11, 'color': '#334155'},
                'marker': {
                    'color': product_totals,
                    'colorscale': [
                        [0, '#c7d2fe'],
                        [0.5, '#818cf8'],
                        [1, '#4338ca'],
                    ],
                    'showscale': False,
                    'line': {'width': 0},
                },
                'hovertemplate': '<b>%{y}</b><br>Revenue: %{customdata}<extra></extra>',
                'customdata': product_text,
            }],
            'layout': {
                'height': product_h,
                'margin': {'l': 16, 'r': 72, 't': 56, 'b': 40},
                'font': font,
                'title': {
                    'text': 'Sales by product',
                    'font': {'size': 15, 'color': '#0f172a'},
                    'x': 0.02,
                    'xanchor': 'left',
                },
                'xaxis': {
                    'title': 'Revenue',
                    'automargin': True,
                    'tickprefix': '$',
                    'separatethousands': True,
                    'gridcolor': 'rgba(148, 163, 184, 0.25)',
                    'zeroline': False,
                },
                'yaxis': {
                    'title': '',
                    'automargin': True,
                    'tickfont': {'size': 12},
                    'categoryorder': 'array',
                    'categoryarray': product_labels,
                },
                'bargap': 0.28,
            },
        },
        'product_pie': {
            'data': [{
                'type': 'pie',
                'labels': [r['product'] for r in by_product_desc],
                'values': [r['revenue'] for r in by_product_desc],
                'hole': 0.52,
                'sort': False,
                'direction': 'clockwise',
                'textinfo': 'percent',
                'textposition': 'inside',
                'textfont': {'size': 11, 'color': '#ffffff'},
                'marker': {
                    'colors': palette[: max(len(by_product_desc), 1)],
                    'line': {'color': '#ffffff', 'width': 2},
                },
                'hovertemplate': (
                    '<b>%{label}</b><br>'
                    'Revenue: %{customdata}<br>'
                    'Share: %{percent}<extra></extra>'
                ),
                'customdata': [_chart_money(r['revenue']) for r in by_product_desc],
                'showlegend': True,
            }],
            'layout': {
                'height': max(400, 300 + n_products * 14),
                'margin': {'l': 24, 'r': 24, 't': 56, 'b': 24 + min(160, 28 + n_products * 12)},
                'font': font,
                'title': {
                    'text': 'Product mix (revenue share)',
                    'font': {'size': 15, 'color': '#0f172a'},
                    'x': 0.02,
                    'xanchor': 'left',
                },
                'legend': {
                    'orientation': 'h',
                    'yanchor': 'top',
                    'y': -0.08,
                    'xanchor': 'center',
                    'x': 0.5,
                    'font': {'size': 11},
                    'traceorder': 'normal',
                    'itemwidth': 80,
                },
                'annotations': [{
                    'text': 'Share of<br>revenue',
                    'showarrow': False,
                    'x': 0.5,
                    'y': 0.5,
                    'font': {'size': 12, 'color': '#64748b'},
                    'xref': 'paper',
                    'yref': 'paper',
                    'xanchor': 'center',
                    'yanchor': 'middle',
                }] if n_products else [],
            },
        },
        'region_pie': {
            'data': [{
                'type': 'bar',
                'orientation': 'h',
                'y': region_labels,
                'x': region_totals,
                'text': region_text,
                'textposition': 'outside',
                'cliponaxis': False,
                'textfont': {'size': 11, 'color': '#334155'},
                'marker': {
                    'color': region_totals,
                    'colorscale': [
                        [0, '#a7f3d0'],
                        [0.5, '#34d399'],
                        [1, '#047857'],
                    ],
                    'showscale': False,
                },
                'hovertemplate': '<b>%{y}</b><br>Revenue: %{customdata}<extra></extra>',
                'customdata': region_text,
            }],
            'layout': {
                'height': region_h,
                'margin': {'l': 16, 'r': 72, 't': 56, 'b': 40},
                'font': font,
                'title': {
                    'text': 'Revenue by market',
                    'font': {'size': 15, 'color': '#0f172a'},
                    'x': 0.02,
                    'xanchor': 'left',
                },
                'xaxis': {
                    'title': 'Revenue',
                    'automargin': True,
                    'tickprefix': '$',
                    'separatethousands': True,
                    'gridcolor': 'rgba(148, 163, 184, 0.25)',
                    'zeroline': False,
                },
                'yaxis': {
                    'title': '',
                    'automargin': True,
                    'tickfont': {'size': 12},
                    'categoryorder': 'array',
                    'categoryarray': region_labels,
                },
                'bargap': 0.28,
            },
        },
        'region_conversion': {
            'data': [{
                'type': 'bar',
                'orientation': 'h',
                'y': [r['region'] for r in region_conv_hbar],
                'x': [r['rate'] for r in region_conv_hbar],
                'text': [f"{r['rate']:.1f}%" for r in region_conv_hbar],
                'textposition': 'outside',
                'cliponaxis': False,
                'textfont': {'size': 11, 'color': '#334155'},
                'marker': {
                    'color': [r['rate'] for r in region_conv_hbar],
                    'colorscale': [
                        [0, '#a5f3fc'],
                        [0.5, '#22d3ee'],
                        [1, '#0e7490'],
                    ],
                    'showscale': False,
                },
                'hovertemplate': (
                    '<b>%{y}</b><br>'
                    'Conversion: %{x:.1f}%<br>'
                    'Conversions: %{customdata[0]} / %{customdata[1]} leads'
                    '<extra></extra>'
                ),
                'customdata': [
                    [_chart_count(r['conversions']), _chart_count(r['leads'])]
                    for r in region_conv_hbar
                ],
            }],
            'layout': {
                'height': region_h,
                'margin': {'l': 16, 'r': 56, 't': 56, 'b': 40},
                'font': font,
                'title': {
                    'text': 'Conversion rate by market',
                    'font': {'size': 15, 'color': '#0f172a'},
                    'x': 0.02,
                    'xanchor': 'left',
                },
                'xaxis': {
                    'title': 'Conversion rate (%)',
                    'automargin': True,
                    'ticksuffix': '%',
                    'gridcolor': 'rgba(148, 163, 184, 0.25)',
                    'zeroline': False,
                    'range': [0, max((r['rate'] for r in region_conv_hbar), default=10) * 1.2],
                },
                'yaxis': {
                    'title': '',
                    'automargin': True,
                    'tickfont': {'size': 12},
                },
                'bargap': 0.28,
            },
        },
        'leads_conversions': {
            'data': [
                {
                    'type': 'bar',
                    'name': 'Leads',
                    'orientation': 'h',
                    'y': [r['product'] for r in by_product_hbar],
                    'x': [r['leads'] for r in by_product_hbar],
                    'marker': {'color': '#4f46e5'},
                    'hovertemplate': (
                        '<b>%{y}</b><br>Leads: %{customdata}<extra></extra>'
                    ),
                    'customdata': [_chart_count(r['leads']) for r in by_product_hbar],
                },
                {
                    'type': 'bar',
                    'name': 'Conversions',
                    'orientation': 'h',
                    'y': [r['product'] for r in by_product_hbar],
                    'x': [r['conversions'] for r in by_product_hbar],
                    'marker': {'color': '#059669'},
                    'text': [
                        f"{(r['conversions'] / r['leads'] * 100) if r['leads'] else 0:.0f}%"
                        for r in by_product_hbar
                    ],
                    'textposition': 'outside',
                    'cliponaxis': False,
                    'textfont': {'size': 10, 'color': '#64748b'},
                    'hovertemplate': (
                        '<b>%{y}</b><br>Conversions: %{customdata}<extra></extra>'
                    ),
                    'customdata': [_chart_count(r['conversions']) for r in by_product_hbar],
                },
            ],
            'layout': {
                'height': funnel_h,
                'margin': {'l': 16, 'r': 48, 't': 72, 'b': 40},
                'font': font,
                'title': {
                    'text': 'Leads vs conversions by product',
                    'font': {'size': 15, 'color': '#0f172a'},
                    'x': 0.02,
                    'xanchor': 'left',
                },
                'barmode': 'group',
                'bargap': 0.2,
                'bargroupgap': 0.08,
                'xaxis': {
                    'title': 'Count',
                    'automargin': True,
                    'separatethousands': True,
                    'gridcolor': 'rgba(148, 163, 184, 0.25)',
                    'zeroline': False,
                },
                'yaxis': {
                    'title': '',
                    'automargin': True,
                    'tickfont': {'size': 12},
                    'categoryorder': 'array',
                    'categoryarray': [r['product'] for r in by_product_hbar],
                },
                'legend': {
                    'orientation': 'h',
                    'yanchor': 'bottom',
                    'y': 1.08,
                    'x': 0,
                    'font': {'size': 12},
                },
            },
        },
    }


def build_plotly_figures_from_aggs(aggs):
    """Plotly Figure objects for PDF export (from the same aggregates)."""
    import plotly.graph_objects as go

    payloads = build_chart_payloads(aggs)
    figures = {}
    for key, spec in payloads.items():
        fig = go.Figure(data=spec['data'], layout=spec['layout'])
        fig.update_layout(template='plotly_white')
        figures[key] = fig
    return figures
