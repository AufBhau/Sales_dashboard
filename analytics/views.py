from django.conf import settings
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib.auth import login, authenticate, logout
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.core.cache import cache
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.gzip import gzip_page
from django.middleware.csrf import get_token
from .models import SalesData, CSVUpload
from .demo import demo_read_only, get_demo_user, is_demo, keep_demo_recent
from .forms import CSVUploadForm, FilterForm, invalidate_filter_choices
from .query_utils import build_sales_queryset, has_active_filters, today
from .dashboard_data import (
    build_chart_payloads,
    build_comp_metrics,
    build_rankings,
    build_sparklines,
    calculate_insights_from_aggs,
    fetch_comparison_totals,
    fetch_sales_aggregates,
)
import pandas as pd
from datetime import datetime
from decimal import Decimal, InvalidOperation
import csv
import logging
import math
import time
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill, Alignment
import json

from .ml_utils import (
    forecast_revenue,
    analyze_trends,
    detect_anomalies,
    get_product_performance,
)

logger = logging.getLogger(__name__)

# Excel/Sheets treat leading = + - @ as formulas; neutralize on export.
_FORMULA_PREFIXES = ('=', '+', '-', '@', '\t', '\r')


def _csv_safe(value):
    """Return a string safe for CSV/Excel cells (prevents formula injection)."""
    text = '' if value is None else str(value)
    if text.startswith(_FORMULA_PREFIXES):
        return "'" + text
    return text


def _session_ended(status=401):
    """JSON reply the chat can read, instead of a login or error page."""
    return JsonResponse(
        {'error': 'Your session has ended.', 'session_ended': True}, status=status
    )


def csrf_failure(request, reason=""):
    """Shown instead of the default CSRF 403 — usually stale/blocked browser cookies."""
    import html

    if request.content_type == 'application/json':
        return _session_ended(status=403)

    if settings.DEBUG:
        safe_reason = html.escape(str(reason))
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
            f"<p><code>Reason: {safe_reason}</code></p>"
        )
        return HttpResponse(body, status=403, content_type='text/html')
    return HttpResponse('CSRF verification failed. Request aborted.', status=403)


def _client_ip(request):
    """Visitor IP. Behind a host's proxy REMOTE_ADDR is the proxy, shared by everyone."""
    header = settings.CLIENT_IP_HEADER
    return (header and request.META.get(header)) or request.META.get('REMOTE_ADDR', 'unknown')


def _rate_limit(key, limit, window_seconds):
    """Fixed-window rate limit held in the shared cache. Returns True if allowed."""
    now = time.time()
    count, resets_at = cache.get(key) or (0, now + window_seconds)
    if count >= limit:
        return False
    cache.set(key, (count + 1, resets_at), max(1, math.ceil(resets_at - now)))
    return True


def home(request):
    return render(request, 'analytics/home.html')


@never_cache
def demo_view(request):
    """One-click entry to the shared read-only demo, safe to link from a CV."""
    if request.user.is_authenticated:
        return redirect('dashboard')

    if not _rate_limit(f'demo:{_client_ip(request)}', limit=30, window_seconds=300):
        messages.error(request, 'Too many demo visits just now. Please try again in a few minutes.')
        return redirect('login')

    user = get_demo_user()
    if user is None:
        messages.error(request, 'The demo is not available right now. You can create a free account instead.')
        return redirect('signup')

    try:
        keep_demo_recent(user)
    except Exception:
        # Slightly old sample dates are better than a broken demo link.
        logger.exception('Could not refresh demo dates')

    login(request, user)
    request.session.set_expiry(7 * 24 * 60 * 60)  # visitors often leave the tab open
    return redirect('dashboard')


@never_cache
@ensure_csrf_cookie
def login_view(request):
    get_token(request)  # ensure csrftoken cookie is set for this response
    # Demo visitors may still sign in or create their own account.
    if request.user.is_authenticated and not is_demo(request.user):
        return redirect('dashboard')
    if request.method == 'POST':
        ip = _client_ip(request)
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
    # Demo visitors may still sign in or create their own account.
    if request.user.is_authenticated and not is_demo(request.user):
        return redirect('dashboard')
    if request.method == 'POST':
        ip = _client_ip(request)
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
        except IntegrityError:
            messages.error(request, 'Username already exists!')
            return redirect('signup')
        except Exception:
            logger.exception('Signup failed')
            messages.error(request, 'Could not create account. Please try again.')
            return redirect('signup')

    return render(request, 'analytics/signup.html')


@require_POST
def logout_view(request):
    logout(request)
    return redirect('login')


@login_required
def dashboard(request):
    compare_param = (request.GET.get('compare') or '').strip()
    preset = request.GET.get('preset', '')

    sales_data, comparison_data, filter_form = build_sales_queryset(request.user, request.GET)
    aggs = fetch_sales_aggregates(sales_data)
    comparison = fetch_comparison_totals(comparison_data) if comparison_data is not None else None
    comparison_active = comparison is not None

    if compare_param in ('off', 'none', '0'):
        comparison_mode = 'off'
    elif comparison_active:
        comparison_mode = 'previous'
    else:
        comparison_mode = compare_param or ''

    total_revenue = aggs['revenue']
    total_leads = aggs['leads']
    total_conversions = aggs['conversions']
    conversion_rate = aggs['conversion_rate']
    comp_metrics = build_comp_metrics(aggs, comparison) if comparison_active else None
    top_products, top_regions = build_rankings(aggs)
    insights = calculate_insights_from_aggs(aggs, comparison, today=today())
    sparklines = build_sparklines(aggs['by_date']) if not aggs['empty'] else None
    charts_payload = build_chart_payloads(aggs)

    data_freshness_days = (
        (today() - aggs['max_date']).days if aggs['max_date'] else None
    )
    is_demo_scale = total_revenue >= 100_000_000 or total_leads >= 1_000_000

    date_start = filter_form.cleaned_data.get('start_date') if filter_form.is_valid() else None
    date_end = filter_form.cleaned_data.get('end_date') if filter_form.is_valid() else None
    if not date_start and aggs['min_date']:
        date_start = aggs['min_date']
    if not date_end and aggs['max_date']:
        date_end = aggs['max_date']

    context = {
        'total_revenue': total_revenue,
        'total_leads': total_leads,
        'total_conversions': total_conversions,
        'conversion_rate': round(conversion_rate, 2),
        'filter_form': filter_form,
        'charts_payload': charts_payload,
        'has_charts': bool(charts_payload),
        'data_count': aggs['n'],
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
        'trend_payload': {
            'dates': sparklines['dates'] if sparklines else [],
            'revenue': sparklines['revenue']['values'] if sparklines else [],
            'leads': sparklines['leads']['values'] if sparklines else [],
            'conversions': sparklines['conversions']['values'] if sparklines else [],
        } if sparklines else {
            'dates': [],
            'revenue': [],
            'leads': [],
            'conversions': [],
        },
        'data_freshness_days': data_freshness_days,
        'is_demo_scale': is_demo_scale,
        'date_start': date_start,
        'date_end': date_end,
    }
    return render(request, 'analytics/dashboard.html', context)


@login_required
@demo_read_only
def upload_csv(request):
    existing_count = SalesData.objects.filter(uploaded_by=request.user).count()

    if request.method == 'POST':
        form = CSVUploadForm(request.POST, request.FILES)
        if form.is_valid():
            csv_file = request.FILES['file']
            mode = request.POST.get('import_mode', 'append')
            if mode not in ('append', 'replace'):
                messages.error(request, 'Invalid import mode.')
                return redirect('upload_csv')
            required_cols = ['date', 'product', 'region', 'revenue', 'leads', 'conversions']
            chunk_size = 5000
            max_import_rows = 200_000
            try:
                # Peek columns from the first chunk without loading the whole file
                peek = pd.read_csv(csv_file, nrows=5)
                if hasattr(csv_file, 'seek'):
                    csv_file.seek(0)
                if not all(col in peek.columns for col in required_cols):
                    messages.error(
                        request,
                        f'CSV must contain columns: {", ".join(required_cols)}',
                    )
                    return redirect('upload_csv')

                imported = 0
                skipped = 0
                deleted = 0
                user = request.user

                with transaction.atomic():
                    if mode == 'replace':
                        # Fast path: skip per-object cascade collection
                        deleted = SalesData.objects.filter(uploaded_by=user)._raw_delete(
                            using=SalesData.objects.db
                        )

                    upload = CSVUpload.objects.create(
                        user=user,
                        file=csv_file if settings.STORE_UPLOADS else '',
                        rows_imported=0,
                    )
                    source = upload.file.open('rb') if settings.STORE_UPLOADS else csv_file

                    with source, pd.read_csv(source, chunksize=chunk_size) as reader:
                        for chunk in reader:
                            if imported >= max_import_rows:
                                skipped += len(chunk)
                                continue

                            chunk = chunk[required_cols].copy()
                            chunk['date'] = pd.to_datetime(chunk['date'], errors='coerce')
                            chunk['revenue'] = pd.to_numeric(chunk['revenue'], errors='coerce')
                            chunk['leads'] = pd.to_numeric(chunk['leads'], errors='coerce')
                            chunk['conversions'] = pd.to_numeric(
                                chunk['conversions'], errors='coerce'
                            )
                            chunk['product'] = (
                                chunk['product'].astype(str).str.strip().str.slice(0, 200)
                            )
                            chunk['region'] = (
                                chunk['region'].astype(str).str.strip().str.slice(0, 100)
                            )

                            before = len(chunk)
                            chunk = chunk.dropna(
                                subset=[
                                    'date', 'product', 'region',
                                    'revenue', 'leads', 'conversions',
                                ]
                            )
                            # Reject negatives and conversions > leads before insert
                            chunk = chunk[
                                (chunk['revenue'] >= 0)
                                & (chunk['leads'] >= 0)
                                & (chunk['conversions'] >= 0)
                                & (chunk['conversions'] <= chunk['leads'])
                                & (chunk['product'] != '')
                                & (chunk['product'] != 'nan')
                                & (chunk['region'] != '')
                                & (chunk['region'] != 'nan')
                            ]
                            skipped += before - len(chunk)
                            if chunk.empty:
                                continue

                            remaining = max_import_rows - imported
                            if len(chunk) > remaining:
                                skipped += len(chunk) - remaining
                                chunk = chunk.iloc[:remaining]

                            chunk['date'] = chunk['date'].dt.date
                            chunk['leads'] = chunk['leads'].astype(int)
                            chunk['conversions'] = chunk['conversions'].astype(int)

                            records = []
                            for row in chunk.itertuples(index=False):
                                try:
                                    revenue = Decimal(str(row.revenue)).quantize(
                                        Decimal('0.01')
                                    )
                                except (InvalidOperation, ValueError):
                                    skipped += 1
                                    continue
                                if revenue >= Decimal('10') ** 13:
                                    # max_digits=15, decimal_places=2 → 13 integer digits
                                    skipped += 1
                                    continue
                                records.append(
                                    SalesData(
                                        uploaded_by=user,
                                        date=row.date,
                                        product=row.product,
                                        region=row.region,
                                        revenue=revenue,
                                        leads=row.leads,
                                        conversions=row.conversions,
                                    )
                                )
                            if not records:
                                continue
                            SalesData.objects.bulk_create(records, batch_size=2000)
                            imported += len(records)

                    upload.rows_imported = imported
                    upload.save(update_fields=['rows_imported'])

                invalidate_filter_choices(user.id)
                cache.delete(f'ml_insights:{user.id}')

                msg = f'Successfully imported {imported:,} rows!'
                if mode == 'replace' and deleted:
                    msg = (
                        f'Replaced existing data ({deleted:,} removed). '
                        f'Imported {imported:,} rows!'
                    )
                if skipped:
                    msg += f' ({skipped:,} rows skipped due to invalid data.)'
                messages.success(request, msg)
                return redirect('dashboard')

            except Exception:
                logger.exception('CSV upload failed')
                messages.error(request, 'Could not import CSV. Check the file format and try again.')
                return redirect('upload_csv')
        else:
            for error in form.errors.get('file', ['Choose a CSV file to upload.']):
                messages.error(request, error)
    else:
        form = CSVUploadForm()

    return render(
        request,
        'analytics/upload.html',
        {
            'form': form,
            'existing_count': existing_count,
            'max_upload_bytes': settings.MAX_UPLOAD_BYTES,
            'max_upload_mb': f'{settings.MAX_UPLOAD_BYTES / 1_000_000:g}',
        },
    )


@login_required
@gzip_page  # keeps large exports under the host's response size cap
def export_report(request):
    sales_data, _, _ = build_sales_queryset(request.user, request.GET)
    # Clear model Meta.ordering — exports do not need a full-table sort.
    sales_data = sales_data.order_by()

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
            _csv_safe(sale.product),
            _csv_safe(sale.region),
            float(sale.revenue),
            sale.leads,
            sale.conversions,
            f"{conv_rate:.2f}%",
        ])

    return response


@login_required
def export_excel(request):
    sales_data, _, _ = build_sales_queryset(request.user, request.GET)
    sales_data = sales_data.order_by()

    # write_only streams rows to disk instead of keeping every cell in memory.
    wb = Workbook(write_only=True)
    header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")

    def header_row(sheet, labels):
        cells = []
        for label in labels:
            cell = WriteOnlyCell(sheet, value=label)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal='center')
            cells.append(cell)
        return cells

    # Column widths must be set before the first row in write_only mode.
    ws = wb.create_sheet("Sales Report")
    for letter, width in zip('ABCDEFG', (12, 32, 24, 16, 12, 14, 17)):
        ws.column_dimensions[letter].width = width
    ws.append(header_row(
        ws, ['Date', 'Product', 'Region', 'Revenue', 'Leads', 'Conversions', 'Conversion Rate']
    ))

    total_revenue = 0.0
    total_leads = 0
    total_conversions = 0

    for sale in sales_data.iterator(chunk_size=2000):
        conv_rate = (sale.conversions / sale.leads * 100) if sale.leads > 0 else 0
        revenue = float(sale.revenue)
        total_revenue += revenue
        total_leads += sale.leads
        total_conversions += sale.conversions
        ws.append([
            sale.date.strftime('%Y-%m-%d'),
            _csv_safe(sale.product),
            _csv_safe(sale.region),
            revenue,
            sale.leads,
            sale.conversions,
            f"{conv_rate:.2f}%",
        ])

    conversion_rate = (total_conversions / total_leads * 100) if total_leads > 0 else 0
    ws2 = wb.create_sheet("Summary")
    ws2.column_dimensions['A'].width = 20
    ws2.column_dimensions['B'].width = 20
    ws2.append(header_row(ws2, ['Metric', 'Value']))
    ws2.append(['Total Revenue', total_revenue])
    ws2.append(['Total Leads', total_leads])
    ws2.append(['Total Conversions', total_conversions])
    ws2.append(['Conversion Rate', f"{conversion_rate:.2f}%"])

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

    from .pdf_report import build_report_payload, build_sales_pdf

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

    pdf_bytes = build_sales_pdf(
        payload,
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
@demo_read_only
def delete_data(request):
    if request.method == 'POST':
        delete_type = request.POST.get('delete_type')

        if delete_type == 'all':
            with transaction.atomic():
                count = SalesData.objects.filter(uploaded_by=request.user).count()
                SalesData.objects.filter(uploaded_by=request.user)._raw_delete(
                    using=SalesData.objects.db
                )
                _cleanup_user_uploads(request.user)
            invalidate_filter_choices(request.user.id)
            cache.delete(f'ml_insights:{request.user.id}')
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
            with transaction.atomic():
                count = sales_data.count()
                if count == 0:
                    messages.warning(request, 'No records matched those filters.')
                    return redirect('delete_data')
                sales_data._raw_delete(using=SalesData.objects.db)
            invalidate_filter_choices(request.user.id)
            cache.delete(f'ml_insights:{request.user.id}')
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
    sales_data = SalesData.objects.filter(uploaded_by=request.user).order_by()
    cache_key = f'ml_insights:{request.user.id}'
    cached = cache.get(cache_key)
    if cached is not None:
        return render(request, 'analytics/ml_dashboard.html', {'ml_insights': cached})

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

    cache.set(cache_key, ml_insights, 300)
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


def chat_query(request):
    if not request.user.is_authenticated:
        return _session_ended()
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)

    # Demo visitors share one account, so limit each visitor instead.
    if is_demo(request.user):
        allowed = _rate_limit(f'chat:demo:{_client_ip(request)}', limit=10, window_seconds=3600)
    else:
        allowed = _rate_limit(f'chat:{request.user.id}', limit=30, window_seconds=3600)
    if not allowed:
        return JsonResponse(
            {'error': 'Chat rate limit exceeded. Try again later.'},
            status=429,
        )

    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'error': 'Invalid JSON body.'}, status=400)

    try:
        question = (body.get('question') or '').strip()

        if not question:
            return JsonResponse({'error': 'No question provided'}, status=400)

        if len(question) > 2000:
            return JsonResponse({'error': 'Question is too long.'}, status=400)

        sales_data = SalesData.objects.filter(uploaded_by=request.user)
        from .ai_utils import ask_ai

        answer = ask_ai(question, sales_data)
        return JsonResponse({'answer': answer})

    except Exception:
        logger.exception('Chat query failed')
        return JsonResponse(
            {'error': 'Something went wrong. Please try again.'},
            status=500,
        )
