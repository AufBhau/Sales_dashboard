from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib.auth import login, authenticate, logout
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Sum
from django.core.cache import cache
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.middleware.csrf import get_token
from .models import SalesData, CSVUpload
from .forms import CSVUploadForm, FilterForm
from .query_utils import build_sales_queryset, has_active_filters, today
import pandas as pd
from datetime import datetime
import csv
import logging
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
import plotly.graph_objects as go
import json

from .ml_utils import (
    forecast_revenue,
    analyze_trends,
    detect_anomalies,
    get_product_performance,
)
from .format_utils import compact_number, sparkline_points, pct_change

logger = logging.getLogger(__name__)


def csrf_failure(request, reason=""):
    """Shown instead of the default CSRF 403 — usually stale/blocked browser cookies."""
    from django.conf import settings as dj_settings

    if dj_settings.DEBUG:
        body = (
            "<h1>CSRF failed (403)</h1>"
            "<p>This is almost always a browser cookie problem, not a wrong password.</p>"
            "<ol>"
            "<li>Stop the Django server completely, then start it again.</li>"
            "<li>If you use <b>Brave</b>: click the lion icon → Shields <b>Down</b> for 127.0.0.1.</li>"
            "<li>Clear cookies for both <code>127.0.0.1</code> and <code>localhost</code>.</li>"
            "<li>Hard refresh (<code>Ctrl+Shift+R</code>) on the login page, then try once.</li>"
            "<li>Or try Chrome/Edge in a fresh Incognito window.</li>"
            "</ol>"
            f"<p><code>Reason: {reason}</code></p>"
        )
        return HttpResponse(body, status=403, content_type='text/html')
    return HttpResponse('CSRF verification failed. Request aborted.', status=403)


def _rate_limit(key, limit, window_seconds):
    """Simple cache-based rate limit. Returns True if allowed."""
    count = cache.get(key, 0)
    if count >= limit:
        return False
    if count == 0:
        cache.set(key, 1, window_seconds)
    else:
        try:
            cache.incr(key)
        except ValueError:
            cache.set(key, count + 1, window_seconds)
    return True


def home(request):
    return render(request, 'analytics/home.html')


@never_cache
@ensure_csrf_cookie
def login_view(request):
    get_token(request)  # ensure csrftoken cookie is set for this response
    if request.user.is_authenticated:
        return redirect('dashboard')
    if request.method == 'POST':
        ip = request.META.get('REMOTE_ADDR', 'unknown')
        if not _rate_limit(f'login:{ip}', limit=20, window_seconds=300):
            messages.error(request, 'Too many login attempts. Please try again later.')
            return render(request, 'analytics/login.html')

        username = request.POST.get('username', '')
        password = request.POST.get('password', '')
        user = authenticate(request, username=username, password=password)
        if user is not None:
            login(request, user)
            return redirect('dashboard')
        messages.error(request, 'Invalid credentials')
    return render(request, 'analytics/login.html')


@never_cache
@ensure_csrf_cookie
def signup_view(request):
    get_token(request)
    if request.user.is_authenticated:
        return redirect('dashboard')
    if request.method == 'POST':
        ip = request.META.get('REMOTE_ADDR', 'unknown')
        if not _rate_limit(f'signup:{ip}', limit=5, window_seconds=3600):
            messages.error(request, 'Too many signup attempts. Please try again later.')
            return render(request, 'analytics/signup.html')

        username = (request.POST.get('username') or '').strip()
        email = (request.POST.get('email') or '').strip()
        password1 = request.POST.get('password1') or ''
        password2 = request.POST.get('password2') or ''

        if not username:
            messages.error(request, 'Username is required.')
            return redirect('signup')

        if password1 != password2:
            messages.error(request, 'Passwords do not match!')
            return redirect('signup')

        if User.objects.filter(username=username).exists():
            messages.error(request, 'Username already exists!')
            return redirect('signup')

        try:
            validate_password(password1, user=User(username=username, email=email))
        except ValidationError as exc:
            for error in exc.messages:
                messages.error(request, error)
            return redirect('signup')

        try:
            User.objects.create_user(
                username=username,
                email=email,
                password=password1,
            )
            messages.success(request, 'Account created! Please login.')
            return redirect('login')
        except Exception:
            logger.exception('Signup failed')
            messages.error(request, 'Could not create account. Please try again.')
            return redirect('signup')

    return render(request, 'analytics/signup.html')


@require_POST
def logout_view(request):
    logout(request)
    return redirect('login')


def calculate_insights(current_data, comparison_data=None):
    """Build insight cards with headline, metric, delta, and expandable 'why' detail."""
    insights = []

    if not current_data.exists():
        return insights

    def to_float(value):
        if value is None:
            return 0.0
        return float(value)

    current_revenue = to_float(current_data.aggregate(Sum('revenue'))['revenue__sum'] or 0)
    current_leads = to_float(current_data.aggregate(Sum('leads'))['leads__sum'] or 0)
    current_conversions = to_float(current_data.aggregate(Sum('conversions'))['conversions__sum'] or 0)
    current_conv_rate = (current_conversions / current_leads * 100) if current_leads > 0 else 0

    products = list(current_data.values('product').annotate(
        total=Sum('revenue')
    ).order_by('-total'))

    if products:
        best_product = products[0]
        worst_product = products[-1]
        best_total = to_float(best_product['total'])
        worst_total = to_float(worst_product['total'])
        share = (best_total / current_revenue * 100) if current_revenue else 0

        product_delta = None
        if comparison_data and comparison_data.exists():
            prev_best = to_float(
                comparison_data.filter(product=best_product['product'])
                .aggregate(Sum('revenue'))['revenue__sum'] or 0
            )
            product_delta = pct_change(best_total, prev_best)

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

    regions = list(current_data.values('region').annotate(
        total=Sum('revenue'),
        total_leads=Sum('leads'),
        total_conversions=Sum('conversions')
    ).order_by('-total'))

    if regions:
        best_region = None
        best_conv_rate = 0

        for region in regions:
            leads = to_float(region['total_leads'] or 0)
            conversions = to_float(region['total_conversions'] or 0)
            conv_rate = (conversions / leads * 100) if leads > 0 else 0
            if conv_rate > best_conv_rate:
                best_conv_rate = conv_rate
                best_region = region

        if best_region:
            region_delta = None
            if comparison_data and comparison_data.exists():
                prev = comparison_data.filter(region=best_region['region']).aggregate(
                    total_leads=Sum('leads'), total_conversions=Sum('conversions')
                )
                prev_leads = to_float(prev['total_leads'] or 0)
                prev_conv = to_float(prev['total_conversions'] or 0)
                prev_rate = (prev_conv / prev_leads * 100) if prev_leads > 0 else 0
                region_delta = best_conv_rate - prev_rate

            insights.append({
                'type': 'info',
                'icon': '🌍',
                'title': 'Best Region',
                'headline': best_region['region'],
                'metric': f"{best_conv_rate:.1f}% conversion",
                'delta': region_delta,
                'message': f"{best_region['region']} leads conversion at {best_conv_rate:.1f}%",
                'detail': (
                    f"{compact_number(best_region['total_conversions'])} conversions from "
                    f"{compact_number(best_region['total_leads'])} leads. "
                    f"Revenue: {compact_number(best_region['total'], currency=True)}."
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

    if comparison_data and comparison_data.exists():
        comp_revenue = to_float(comparison_data.aggregate(Sum('revenue'))['revenue__sum'] or 0)
        comp_leads = to_float(comparison_data.aggregate(Sum('leads'))['leads__sum'] or 0)

        if comp_revenue > 0:
            revenue_change = ((current_revenue - comp_revenue) / comp_revenue * 100)
            if abs(revenue_change) > 5:
                icon = '📈' if revenue_change > 0 else '📉'
                change_type = 'success' if revenue_change > 0 else 'danger'
                insights.append({
                    'type': change_type,
                    'icon': icon,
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

    latest_date = current_data.order_by('-date').first()
    if latest_date:
        days_old = (today() - latest_date.date).days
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
                    f"Most recent date in view: {latest_date.date}. "
                    "Upload a newer CSV or widen filters if this is unexpected."
                ),
                'filter_param': '',
                'filter_value': '',
            })

    return insights[:6]


def _build_kpi_sparklines(queryset):
    """Daily series for KPI sparkline SVGs + trend chart metric switcher."""
    by_date = list(
        queryset.values('date')
        .annotate(
            revenue=Sum('revenue'),
            leads=Sum('leads'),
            conversions=Sum('conversions'),
        )
        .order_by('date')
    )
    # Cap sparkline resolution for readability
    if len(by_date) > 60:
        step = max(1, len(by_date) // 40)
        by_date = by_date[::step]

    dates = [row['date'].isoformat() for row in by_date]
    revenue = [float(row['revenue'] or 0) for row in by_date]
    leads = [float(row['leads'] or 0) for row in by_date]
    conversions = [float(row['conversions'] or 0) for row in by_date]
    rates = [
        (c / l * 100) if l > 0 else 0.0
        for c, l in zip(conversions, leads)
    ]

    def pack(series, color):
        points, _, _ = sparkline_points(series)
        return {'points': points, 'color': color, 'values': series}

    return {
        'dates': dates,
        'revenue': pack(revenue, '#6366f1'),
        'leads': pack(leads, '#06b6d4'),
        'conversions': pack(conversions, '#10b981'),
        'rate': pack(rates, '#f59e0b'),
    }


@login_required
def dashboard(request):
    compare_param = (request.GET.get('compare') or '').strip()
    preset = request.GET.get('preset', '')

    sales_data, comparison_data, filter_form = build_sales_queryset(request.user, request.GET)

    def to_float(value):
        if value is None:
            return 0.0
        return float(value)

    total_revenue = to_float(sales_data.aggregate(Sum('revenue'))['revenue__sum'] or 0)
    total_leads = to_float(sales_data.aggregate(Sum('leads'))['leads__sum'] or 0)
    total_conversions = to_float(sales_data.aggregate(Sum('conversions'))['conversions__sum'] or 0)
    conversion_rate = (total_conversions / total_leads * 100) if total_leads > 0 else 0

    comparison_active = bool(comparison_data and comparison_data.exists())
    # Reflect effective compare state in the UI (auto-on unless explicitly off)
    if compare_param in ('off', 'none', '0'):
        comparison_mode = 'off'
    elif comparison_active:
        comparison_mode = 'previous'
    else:
        comparison_mode = compare_param or ''

    comp_metrics = None
    if comparison_active:
        comp_revenue = to_float(comparison_data.aggregate(Sum('revenue'))['revenue__sum'] or 0)
        comp_leads = to_float(comparison_data.aggregate(Sum('leads'))['leads__sum'] or 0)
        comp_conversions = to_float(
            comparison_data.aggregate(Sum('conversions'))['conversions__sum'] or 0
        )
        comp_conv_rate = (comp_conversions / comp_leads * 100) if comp_leads > 0 else 0

        comp_metrics = {
            'revenue': comp_revenue,
            'leads': comp_leads,
            'conversions': comp_conversions,
            'conversion_rate': comp_conv_rate,
            'revenue_change': (
                ((total_revenue - comp_revenue) / comp_revenue * 100) if comp_revenue > 0 else 0
            ),
            'leads_change': (
                ((total_leads - comp_leads) / comp_leads * 100) if comp_leads > 0 else 0
            ),
            'conversions_change': (
                ((total_conversions - comp_conversions) / comp_conversions * 100)
                if comp_conversions > 0
                else 0
            ),
            'conv_rate_change': conversion_rate - comp_conv_rate,
        }

    top_products_qs = list(sales_data.values('product').annotate(
        total=Sum('revenue')
    ).order_by('-total')[:5])
    top_regions_qs = list(sales_data.values('region').annotate(
        total=Sum('revenue')
    ).order_by('-total')[:5])

    top_products = []
    for row in top_products_qs:
        total = to_float(row['total'])
        top_products.append({
            'product': row['product'],
            'total': total,
            'share': (total / total_revenue * 100) if total_revenue else 0,
        })
    if top_products:
        lead = top_products[0]['share'] or 1
        for row in top_products:
            row['bar'] = min(100.0, row['share'] / lead * 100)

    top_regions = []
    for row in top_regions_qs:
        total = to_float(row['total'])
        top_regions.append({
            'region': row['region'],
            'total': total,
            'share': (total / total_revenue * 100) if total_revenue else 0,
        })
    if top_regions:
        lead = top_regions[0]['share'] or 1
        for row in top_regions:
            row['bar'] = min(100.0, row['share'] / lead * 100)

    insights = calculate_insights(sales_data, comparison_data)
    charts = generate_plotly_charts(sales_data)
    sparklines = _build_kpi_sparklines(sales_data) if sales_data.exists() else None

    latest = sales_data.order_by('-date').first()
    earliest = sales_data.order_by('date').first()
    data_freshness_days = (today() - latest.date).days if latest else None
    # Soft label when figures look like large enterprise / synthetic demo data
    is_demo_scale = total_revenue >= 100_000_000 or total_leads >= 1_000_000

    date_start = filter_form.cleaned_data.get('start_date') if filter_form.is_valid() else None
    date_end = filter_form.cleaned_data.get('end_date') if filter_form.is_valid() else None
    if not date_start and earliest:
        date_start = earliest.date
    if not date_end and latest:
        date_end = latest.date

    context = {
        'total_revenue': total_revenue,
        'total_leads': total_leads,
        'total_conversions': total_conversions,
        'conversion_rate': round(conversion_rate, 2),
        'filter_form': filter_form,
        'charts': charts,
        'data_count': sales_data.count(),
        'top_products': top_products,
        'top_regions': top_regions,
        'current_preset': preset,
        'insights': insights,
        'comparison_mode': comparison_mode,
        'comparison_active': comparison_active,
        'comp_metrics': comp_metrics,
        'filter_product': request.GET.get('product', ''),
        'filter_region': request.GET.get('region', ''),
        'sparklines': sparklines,
        'trend_json': json.dumps({
            'dates': sparklines['dates'] if sparklines else [],
            'revenue': sparklines['revenue']['values'] if sparklines else [],
            'leads': sparklines['leads']['values'] if sparklines else [],
            'conversions': sparklines['conversions']['values'] if sparklines else [],
        }) if sparklines else '{}',
        'data_freshness_days': data_freshness_days,
        'is_demo_scale': is_demo_scale,
        'date_start': date_start,
        'date_end': date_end,
    }
    return render(request, 'analytics/dashboard.html', context)


def build_plotly_figures(queryset):
    """Build Plotly figures for the dashboard and PDF export."""
    if not queryset.exists():
        return {}

    figures = {}
    layout_base = dict(
        height=320,
        template='plotly_white',
        margin=dict(l=48, r=24, t=48, b=40),
        font=dict(family='Inter, system-ui, sans-serif', size=12),
    )

    # Revenue over time
    by_date = list(
        queryset.values('date')
        .annotate(total=Sum('revenue'))
        .order_by('date')
    )
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=[row['date'] for row in by_date],
        y=[float(row['total'] or 0) for row in by_date],
        mode='lines',
        name='Revenue',
        line=dict(color='#6366f1', width=2.5),
        fill='tozeroy',
        fillcolor='rgba(99, 102, 241, 0.12)',
        hovertemplate='<b>Date:</b> %{x}<br><b>Revenue:</b> $%{y:,.2f}<extra></extra>',
    ))
    fig.update_layout(
        title='Revenue Trend',
        xaxis_title='',
        yaxis_title='Revenue ($)',
        hovermode='x unified',
        **layout_base,
    )
    figures['revenue_trend'] = fig

    # Revenue by product (horizontal bars — denser)
    by_product = list(
        queryset.values('product')
        .annotate(total=Sum('revenue'))
        .order_by('total')
    )
    product_labels = [row['product'] for row in by_product]
    product_totals = [float(row['total'] or 0) for row in by_product]

    fig = go.Figure()
    fig.add_trace(go.Bar(
        y=product_labels,
        x=product_totals,
        orientation='h',
        marker_color='#8b5cf6',
        hovertemplate='<b>%{y}</b><br>Revenue: $%{x:,.2f}<extra></extra>',
    ))
    fig.update_layout(
        title='Sales by Product',
        xaxis_title='Revenue ($)',
        yaxis_title='',
        **layout_base,
    )
    figures['product_revenue'] = fig

    fig = go.Figure()
    fig.add_trace(go.Pie(
        labels=product_labels,
        values=product_totals,
        hole=0.45,
        hovertemplate='<b>%{label}</b><br>Revenue: $%{value:,.2f}<br>Share: %{percent}<extra></extra>',
        textposition='inside',
        textinfo='percent',
        marker=dict(colors=['#6366f1', '#8b5cf6', '#a78bfa', '#c4b5fd', '#818cf8', '#4f46e5']),
    ))
    fig.update_layout(
        title='Product Mix',
        **layout_base,
    )
    figures['product_pie'] = fig

    # Conversion rate by region
    by_region_conv = list(
        queryset.values('region')
        .annotate(total_leads=Sum('leads'), total_conversions=Sum('conversions'))
        .order_by('region')
    )
    region_labels = [row['region'] for row in by_region_conv]
    conv_rates = []
    for row in by_region_conv:
        leads = float(row['total_leads'] or 0)
        conversions = float(row['total_conversions'] or 0)
        conv_rates.append((conversions / leads * 100) if leads > 0 else 0.0)

    fig = go.Figure()
    fig.add_trace(go.Bar(
        x=region_labels,
        y=conv_rates,
        marker_color='#06b6d4',
        hovertemplate='<b>%{x}</b><br>Conversion Rate: %{y:.2f}%<extra></extra>',
    ))
    fig.update_layout(
        title='Conversion by Region',
        xaxis_title='',
        yaxis_title='Conversion Rate (%)',
        **layout_base,
    )
    figures['region_conversion'] = fig

    # Revenue by region
    by_region_rev = list(
        queryset.values('region')
        .annotate(total=Sum('revenue'))
        .order_by('total')
    )
    fig = go.Figure()
    fig.add_trace(go.Bar(
        y=[row['region'] for row in by_region_rev],
        x=[float(row['total'] or 0) for row in by_region_rev],
        orientation='h',
        marker_color='#10b981',
        hovertemplate='<b>%{y}</b><br>Revenue: $%{x:,.2f}<extra></extra>',
    ))
    fig.update_layout(
        title='Regional Performance',
        xaxis_title='Revenue ($)',
        yaxis_title='',
        **layout_base,
    )
    figures['region_pie'] = fig

    # Leads vs conversions by product
    by_product_funnel = list(
        queryset.values('product')
        .annotate(total_leads=Sum('leads'), total_conversions=Sum('conversions'))
        .order_by('product')
    )
    funnel_labels = [row['product'] for row in by_product_funnel]
    fig = go.Figure()
    fig.add_trace(go.Bar(
        name='Leads',
        x=funnel_labels,
        y=[float(row['total_leads'] or 0) for row in by_product_funnel],
        marker_color='#6366f1',
    ))
    fig.add_trace(go.Bar(
        name='Conversions',
        x=funnel_labels,
        y=[float(row['total_conversions'] or 0) for row in by_product_funnel],
        marker_color='#10b981',
    ))
    fig.update_layout(
        title='Leads vs Conversions',
        xaxis_title='',
        yaxis_title='Count',
        barmode='group',
        legend=dict(orientation='h', yanchor='bottom', y=1.02, x=0),
        **layout_base,
    )
    figures['leads_conversions'] = fig

    return figures


def generate_plotly_charts(queryset):
    """Build dashboard chart HTML from SQL aggregations (no full-table pandas load)."""
    plot_kwargs = dict(full_html=False, include_plotlyjs=False)
    return {
        key: fig.to_html(**plot_kwargs)
        for key, fig in build_plotly_figures(queryset).items()
    }


@login_required
def upload_csv(request):
    existing_count = SalesData.objects.filter(uploaded_by=request.user).count()

    if request.method == 'POST':
        form = CSVUploadForm(request.POST, request.FILES)
        if form.is_valid():
            csv_file = request.FILES['file']
            mode = request.POST.get('import_mode', 'append')
            try:
                df = pd.read_csv(csv_file)
                if hasattr(csv_file, 'seek'):
                    csv_file.seek(0)

                required_cols = ['date', 'product', 'region', 'revenue', 'leads', 'conversions']
                if not all(col in df.columns for col in required_cols):
                    messages.error(
                        request,
                        f'CSV must contain columns: {", ".join(required_cols)}',
                    )
                    return redirect('upload_csv')

                records = []
                skipped = 0
                for row in df.itertuples(index=False):
                    try:
                        records.append(SalesData(
                            uploaded_by=request.user,
                            date=pd.to_datetime(row.date).date(),
                            product=str(row.product),
                            region=str(row.region),
                            revenue=float(row.revenue),
                            leads=int(row.leads),
                            conversions=int(row.conversions),
                        ))
                    except Exception:
                        skipped += 1

                with transaction.atomic():
                    deleted = 0
                    if mode == 'replace':
                        deleted, _ = SalesData.objects.filter(uploaded_by=request.user).delete()
                    upload = CSVUpload.objects.create(
                        user=request.user,
                        file=csv_file,
                        rows_imported=0,
                    )
                    SalesData.objects.bulk_create(records, batch_size=1000)
                    upload.rows_imported = len(records)
                    upload.save(update_fields=['rows_imported'])

                msg = f'Successfully imported {len(records)} rows!'
                if mode == 'replace' and deleted:
                    msg = f'Replaced existing data ({deleted} removed). Imported {len(records)} rows!'
                if skipped:
                    msg += f' ({skipped} rows skipped due to invalid data.)'
                messages.success(request, msg)
                return redirect('dashboard')

            except Exception:
                logger.exception('CSV upload failed')
                messages.error(request, 'Could not import CSV. Check the file format and try again.')
                return redirect('upload_csv')
    else:
        form = CSVUploadForm()

    return render(
        request,
        'analytics/upload.html',
        {'form': form, 'existing_count': existing_count},
    )


@login_required
def export_report(request):
    sales_data, _, _ = build_sales_queryset(request.user, request.GET)

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = (
        f'attachment; filename="sales_report_{datetime.now().strftime("%Y%m%d")}.csv"'
    )

    writer = csv.writer(response)
    writer.writerow(
        ['Date', 'Product', 'Region', 'Revenue', 'Leads', 'Conversions', 'Conversion Rate']
    )

    for sale in sales_data.iterator(chunk_size=2000):
        conv_rate = (sale.conversions / sale.leads * 100) if sale.leads > 0 else 0
        writer.writerow([
            sale.date,
            sale.product,
            sale.region,
            float(sale.revenue),
            sale.leads,
            sale.conversions,
            f"{conv_rate:.2f}%",
        ])

    return response


@login_required
def export_excel(request):
    sales_data, _, _ = build_sales_queryset(request.user, request.GET)

    def to_float(value):
        if value is None:
            return 0.0
        return float(value)

    wb = Workbook()
    ws = wb.active
    ws.title = "Sales Report"

    headers = ['Date', 'Product', 'Region', 'Revenue', 'Leads', 'Conversions', 'Conversion Rate']
    ws.append(headers)

    header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")

    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='center')

    for sale in sales_data.iterator(chunk_size=2000):
        conv_rate = (sale.conversions / sale.leads * 100) if sale.leads > 0 else 0
        ws.append([
            sale.date.strftime('%Y-%m-%d'),
            sale.product,
            sale.region,
            to_float(sale.revenue),
            sale.leads,
            sale.conversions,
            f"{conv_rate:.2f}%",
        ])

    for column in ws.columns:
        max_length = 0
        column_letter = column[0].column_letter
        for cell in column:
            try:
                if len(str(cell.value)) > max_length:
                    max_length = len(str(cell.value))
            except Exception:
                pass
        ws.column_dimensions[column_letter].width = max_length + 2

    ws2 = wb.create_sheet("Summary")
    ws2['A1'] = "Metric"
    ws2['B1'] = "Value"
    ws2['A1'].font = header_font
    ws2['B1'].font = header_font

    total_revenue = to_float(sales_data.aggregate(Sum('revenue'))['revenue__sum'] or 0)
    total_leads = to_float(sales_data.aggregate(Sum('leads'))['leads__sum'] or 0)
    total_conversions = to_float(sales_data.aggregate(Sum('conversions'))['conversions__sum'] or 0)
    conversion_rate = (total_conversions / total_leads * 100) if total_leads > 0 else 0

    ws2['A2'] = "Total Revenue"
    ws2['B2'] = total_revenue
    ws2['A3'] = "Total Leads"
    ws2['B3'] = total_leads
    ws2['A4'] = "Total Conversions"
    ws2['B4'] = total_conversions
    ws2['A5'] = "Conversion Rate"
    ws2['B5'] = f"{conversion_rate:.2f}%"

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = (
        f'attachment; filename="sales_report_{datetime.now().strftime("%Y%m%d")}.xlsx"'
    )
    wb.save(response)

    return response


@login_required
def export_pdf(request):
    """Download a multi-page PDF report with KPIs, insights, rankings, and charts."""
    from django.utils import timezone

    from .pdf_report import build_report_payload, build_sales_pdf, figure_to_png

    sales_data, comparison_data, filter_form = build_sales_queryset(request.user, request.GET)
    comparison_active = bool(comparison_data and comparison_data.exists())

    filter_meta = {
        'preset': (request.GET.get('preset') or '').strip(),
        'product': request.GET.get('product', ''),
        'region': request.GET.get('region', ''),
        'compare': (request.GET.get('compare') or '').strip(),
        'comparison_active': comparison_active,
    }
    if filter_form.is_valid():
        cleaned = filter_form.cleaned_data
        if cleaned.get('start_date'):
            filter_meta['start_date'] = cleaned['start_date']
        if cleaned.get('end_date'):
            filter_meta['end_date'] = cleaned['end_date']
        if cleaned.get('product'):
            filter_meta['product'] = cleaned['product']
        if cleaned.get('region'):
            filter_meta['region'] = cleaned['region']

    payload = build_report_payload(sales_data, comparison_data, filter_meta)

    chart_images = {}
    if sales_data.exists():
        for key, fig in build_plotly_figures(sales_data).items():
            png = figure_to_png(fig)
            if png:
                chart_images[key] = png

    pdf_bytes = build_sales_pdf(
        payload,
        chart_images,
        generated_at=timezone.now(),
        username=request.user.username,
    )

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = (
        f'attachment; filename="sales_report_{datetime.now().strftime("%Y%m%d")}.pdf"'
    )
    return response


def _cleanup_user_uploads(user):
    uploads = CSVUpload.objects.filter(user=user)
    for upload in uploads:
        if upload.file:
            upload.file.delete(save=False)
    uploads.delete()


@login_required
def delete_data(request):
    if request.method == 'POST':
        delete_type = request.POST.get('delete_type')

        if delete_type == 'all':
            count = SalesData.objects.filter(uploaded_by=request.user).count()
            SalesData.objects.filter(uploaded_by=request.user).delete()
            _cleanup_user_uploads(request.user)
            messages.success(request, f'Deleted all {count} records!')
        elif delete_type == 'filtered':
            if not has_active_filters(request.POST):
                messages.error(
                    request,
                    'Add at least one filter before using Delete Filtered, or use Delete All.',
                )
                return redirect('delete_data')

            sales_data, _, filter_form = build_sales_queryset(request.user, request.POST)
            if not filter_form.is_valid():
                messages.error(request, 'Invalid filter values. Pick a product/region from the list.')
                return redirect('delete_data')
            count = sales_data.count()
            if count == 0:
                messages.warning(request, 'No records matched those filters.')
                return redirect('delete_data')
            sales_data.delete()
            messages.success(request, f'Deleted {count} filtered records!')

        return redirect('dashboard')

    return render(
        request,
        'analytics/delete_confirm.html',
        {
            'filter_form': FilterForm(user=request.user),
            'active_nav': 'delete',
        },
    )


@login_required
def ml_dashboard(request):
    sales_data = SalesData.objects.filter(uploaded_by=request.user)
    unique_days = sales_data.values('date').distinct().count()

    ml_insights = {
        'has_data': False,
        'forecast': None,
        'trends': None,
        'anomalies': [],
        'products': {},
        'unique_days': unique_days,
    }

    if unique_days >= 10:
        ml_insights['has_data'] = True
        try:
            ml_insights['forecast'] = forecast_revenue(sales_data, periods=30)
        except Exception:
            logger.exception('Forecast failed')
            ml_insights['forecast'] = {
                'error': 'Forecast could not be generated for this dataset.',
                'dates': [],
                'predictions': [],
                'lower_bound': [],
                'upper_bound': [],
            }
        ml_insights['trends'] = analyze_trends(sales_data)
        ml_insights['anomalies'] = detect_anomalies(sales_data)[:5]
        ml_insights['products'] = get_product_performance(sales_data)

    return render(request, 'analytics/ml_dashboard.html', {'ml_insights': ml_insights})


@login_required
def sample_csv(request):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="sales_sample_template.csv"'
    writer = csv.writer(response)
    writer.writerow(['date', 'product', 'region', 'revenue', 'leads', 'conversions'])
    writer.writerow(['2024-01-15', 'Widget A', 'North', '1250.50', '40', '12'])
    writer.writerow(['2024-01-16', 'Widget B', 'South', '980.00', '35', '9'])
    writer.writerow(['2024-01-17', 'Widget A', 'East', '1500.25', '50', '15'])
    return response


@login_required
def chat_query(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)

    if not _rate_limit(f'chat:{request.user.id}', limit=30, window_seconds=3600):
        return JsonResponse(
            {'error': 'Chat rate limit exceeded. Try again later.'},
            status=429,
        )

    try:
        body = json.loads(request.body)
        question = (body.get('question') or '').strip()

        if not question:
            return JsonResponse({'error': 'No question provided'}, status=400)

        if len(question) > 2000:
            return JsonResponse({'error': 'Question is too long.'}, status=400)

        sales_data = SalesData.objects.filter(uploaded_by=request.user)
        from .ai_utils import ask_mistral

        answer = ask_mistral(question, sales_data)
        return JsonResponse({'answer': answer})

    except Exception:
        logger.exception('Chat query failed')
        return JsonResponse(
            {'error': 'Something went wrong. Please try again.'},
            status=500,
        )
