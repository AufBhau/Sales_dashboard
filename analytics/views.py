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

    products = current_data.values('product').annotate(
        total=Sum('revenue')
    ).order_by('-total')

    if products:
        best_product = products[0]
        worst_product = products[len(products) - 1]

        best_total = to_float(best_product['total'])
        worst_total = to_float(worst_product['total'])

        insights.append({
            'type': 'success',
            'icon': '🏆',
            'title': 'Top Performer',
            'message': f"{best_product['product']} leads with ${best_total:,.2f} in revenue"
        })

        if len(products) > 1 and worst_total < best_total * 0.3:
            insights.append({
                'type': 'warning',
                'icon': '⚠️',
                'title': 'Underperformer',
                'message': f"{worst_product['product']} needs attention (${worst_total:,.2f})"
            })

    regions = current_data.values('region').annotate(
        total=Sum('revenue'),
        total_leads=Sum('leads'),
        total_conversions=Sum('conversions')
    ).order_by('-total')

    if regions:
        best_region = None
        best_conv_rate = 0

        for region in regions:
            leads = to_float(region['total_leads'] or 1)
            conversions = to_float(region['total_conversions'] or 0)
            conv_rate = (conversions / leads * 100) if leads > 0 else 0

            if conv_rate > best_conv_rate:
                best_conv_rate = conv_rate
                best_region = region

        if best_region:
            insights.append({
                'type': 'info',
                'icon': '🌍',
                'title': 'Best Region',
                'message': f"{best_region['region']} has highest conversion rate at {best_conv_rate:.1f}%"
            })

    if current_conv_rate > 30:
        insights.append({
            'type': 'success',
            'icon': '🎯',
            'title': 'Excellent Conversion',
            'message': f"Your {current_conv_rate:.1f}% conversion rate is outstanding!"
        })
    elif current_conv_rate < 20:
        insights.append({
            'type': 'warning',
            'icon': '📉',
            'title': 'Low Conversion',
            'message': f"Conversion rate of {current_conv_rate:.1f}% could be improved"
        })

    if comparison_data and comparison_data.exists():
        comp_revenue = to_float(comparison_data.aggregate(Sum('revenue'))['revenue__sum'] or 0)
        comp_leads = to_float(comparison_data.aggregate(Sum('leads'))['leads__sum'] or 0)

        if comp_revenue > 0:
            revenue_change = ((current_revenue - comp_revenue) / comp_revenue * 100)
            if abs(revenue_change) > 5:
                icon = '📈' if revenue_change > 0 else '📉'
                change_type = 'success' if revenue_change > 0 else 'danger'
                direction = 'up' if revenue_change > 0 else 'down'
                insights.append({
                    'type': change_type,
                    'icon': icon,
                    'title': f'Revenue {direction.title()}',
                    'message': f"Revenue {direction} {abs(revenue_change):.1f}% compared to previous period"
                })

        if comp_leads > 0:
            leads_change = ((current_leads - comp_leads) / comp_leads * 100)
            if abs(leads_change) > 10:
                icon = '🚀' if leads_change > 0 else '⬇️'
                change_type = 'info' if leads_change > 0 else 'warning'
                direction = 'up' if leads_change > 0 else 'down'
                insights.append({
                    'type': change_type,
                    'icon': icon,
                    'title': 'Lead Generation',
                    'message': f"Leads {direction} {abs(leads_change):.1f}% from previous period"
                })

    latest_date = current_data.order_by('-date').first()
    if latest_date:
        days_old = (today() - latest_date.date).days
        if days_old > 7:
            insights.append({
                'type': 'warning',
                'icon': '⏰',
                'title': 'Stale Data',
                'message': f"Latest data is {days_old} days old. Consider updating!"
            })

    return insights[:6]


@login_required
def dashboard(request):
    comparison_mode = request.GET.get('compare', '')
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

    comp_metrics = None
    if comparison_data and comparison_data.exists():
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

    top_products = sales_data.values('product').annotate(
        total=Sum('revenue')
    ).order_by('-total')[:5]

    top_regions = sales_data.values('region').annotate(
        total=Sum('revenue')
    ).order_by('-total')[:5]

    insights = calculate_insights(sales_data, comparison_data)
    charts = generate_plotly_charts(sales_data)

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
        'comp_metrics': comp_metrics,
        'filter_product': request.GET.get('product', ''),
        'filter_region': request.GET.get('region', ''),
    }
    return render(request, 'analytics/dashboard.html', context)


def generate_plotly_charts(queryset):
    """Build dashboard charts from SQL aggregations (no full-table pandas load)."""
    if not queryset.exists():
        return {}

    charts = {}
    plot_kwargs = dict(full_html=False, include_plotlyjs=False)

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
        mode='lines+markers',
        name='Revenue',
        line=dict(color='#3498db', width=3),
        marker=dict(size=8),
        hovertemplate='<b>Date:</b> %{x}<br><b>Revenue:</b> $%{y:,.2f}<extra></extra>',
    ))
    fig.update_layout(
        title='Revenue Over Time',
        xaxis_title='Date',
        yaxis_title='Revenue ($)',
        hovermode='x unified',
        height=400,
        template='plotly_white',
    )
    charts['revenue_trend'] = fig.to_html(**plot_kwargs)

    # Revenue by product
    by_product = list(
        queryset.values('product')
        .annotate(total=Sum('revenue'))
        .order_by('-total')
    )
    product_labels = [row['product'] for row in by_product]
    product_totals = [float(row['total'] or 0) for row in by_product]

    fig = go.Figure()
    fig.add_trace(go.Bar(
        x=product_labels,
        y=product_totals,
        marker_color='#2ecc71',
        hovertemplate='<b>%{x}</b><br>Revenue: $%{y:,.2f}<extra></extra>',
    ))
    fig.update_layout(
        title='Revenue by Product',
        xaxis_title='Product',
        yaxis_title='Revenue ($)',
        height=400,
        template='plotly_white',
    )
    charts['product_revenue'] = fig.to_html(**plot_kwargs)

    fig = go.Figure()
    fig.add_trace(go.Pie(
        labels=product_labels,
        values=product_totals,
        hovertemplate='<b>%{label}</b><br>Revenue: $%{value:,.2f}<br>Share: %{percent}<extra></extra>',
        textposition='inside',
        textinfo='percent+label',
    ))
    fig.update_layout(
        title='Revenue Distribution by Product',
        height=400,
        template='plotly_white',
    )
    charts['product_pie'] = fig.to_html(**plot_kwargs)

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
        marker_color='#e74c3c',
        hovertemplate='<b>%{x}</b><br>Conversion Rate: %{y:.2f}%<extra></extra>',
    ))
    fig.update_layout(
        title='Conversion Rate by Region',
        xaxis_title='Region',
        yaxis_title='Conversion Rate (%)',
        height=400,
        template='plotly_white',
    )
    charts['region_conversion'] = fig.to_html(**plot_kwargs)

    # Revenue by region
    by_region_rev = list(
        queryset.values('region')
        .annotate(total=Sum('revenue'))
        .order_by('-total')
    )
    fig = go.Figure()
    fig.add_trace(go.Pie(
        labels=[row['region'] for row in by_region_rev],
        values=[float(row['total'] or 0) for row in by_region_rev],
        hovertemplate='<b>%{label}</b><br>Revenue: $%{value:,.2f}<br>Share: %{percent}<extra></extra>',
        textposition='inside',
        textinfo='percent+label',
    ))
    fig.update_layout(
        title='Revenue Distribution by Region',
        height=400,
        template='plotly_white',
    )
    charts['region_pie'] = fig.to_html(**plot_kwargs)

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
        marker_color='#3498db',
    ))
    fig.add_trace(go.Bar(
        name='Conversions',
        x=funnel_labels,
        y=[float(row['total_conversions'] or 0) for row in by_product_funnel],
        marker_color='#2ecc71',
    ))
    fig.update_layout(
        title='Leads vs Conversions by Product',
        xaxis_title='Product',
        yaxis_title='Count',
        barmode='group',
        height=400,
        template='plotly_white',
    )
    charts['leads_conversions'] = fig.to_html(**plot_kwargs)

    return charts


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
