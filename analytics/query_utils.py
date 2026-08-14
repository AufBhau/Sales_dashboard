"""Shared sales queryset filtering for dashboard, export, and delete."""
from datetime import timedelta

from django.utils import timezone

from .forms import FilterForm
from .models import SalesData


def today():
    return timezone.localdate()


def _period_bounds(preset, current):
    """Return (start, end, prev_start, prev_end) for a preset."""
    if preset == 'today':
        return current, current, current - timedelta(days=1), current - timedelta(days=1)
    if preset == 'last_7_days':
        return (
            current - timedelta(days=7),
            current,
            current - timedelta(days=14),
            current - timedelta(days=7),
        )
    if preset == 'last_30_days':
        return (
            current - timedelta(days=30),
            current,
            current - timedelta(days=60),
            current - timedelta(days=30),
        )
    if preset == 'this_month':
        start = current.replace(day=1)
        last_month_end = start - timedelta(days=1)
        return start, current, last_month_end.replace(day=1), last_month_end
    if preset == 'last_month':
        last_month_end = current.replace(day=1) - timedelta(days=1)
        start = last_month_end.replace(day=1)
        prev_end = start - timedelta(days=1)
        return start, last_month_end, prev_end.replace(day=1), prev_end
    if preset == 'this_year':
        return (
            current.replace(month=1, day=1),
            current,
            current.replace(year=current.year - 1, month=1, day=1),
            current.replace(year=current.year - 1, month=12, day=31),
        )
    return None, None, None, None


def build_sales_queryset(user, params):
    """
    Build SalesData queryset from GET/POST params.

    Returns (current_qs, comparison_qs_or_None, filter_form).
    """
    preset = (params.get('preset') or '').strip()
    comparison_mode = (params.get('compare') or '').strip()
    current = today()

    base = SalesData.objects.filter(uploaded_by=user)
    start, end, prev_start, prev_end = _period_bounds(preset, current)

    form = FilterForm(params, user=user)
    form_ok = form.is_valid()
    cleaned = form.cleaned_data if form_ok else {}

    custom_start = form_ok and cleaned.get('start_date')
    custom_end = form_ok and cleaned.get('end_date')

    if custom_start:
        start = cleaned['start_date']
    if custom_end:
        end = cleaned['end_date']

    # Custom ranges get an equal-length previous window for period compare
    if custom_start and custom_end and start is not None and end is not None:
        period_len = (end - start).days + 1
        prev_end = start - timedelta(days=1)
        prev_start = prev_end - timedelta(days=period_len - 1)
    elif custom_start or custom_end:
        # Incomplete custom range — only compare when we still have a preset window
        if custom_start and not custom_end:
            prev_start = prev_end = None

    def apply_filters(qs, d_start, d_end):
        if d_start is not None:
            qs = qs.filter(date__gte=d_start)
        if d_end is not None:
            qs = qs.filter(date__lte=d_end)
        if form_ok and cleaned.get('product'):
            qs = qs.filter(product=cleaned['product'])
        if form_ok and cleaned.get('region'):
            qs = qs.filter(region=cleaned['region'])
        return qs

    current_qs = apply_filters(base, start, end)

    # Default to previous-period compare whenever a comparable window exists,
    # unless the user explicitly disables it with compare=off
    comparison_qs = None
    compare_enabled = comparison_mode not in ('', 'off', 'none', '0')
    if comparison_mode == '':
        # Auto-on when we have a date window to compare against
        compare_enabled = prev_start is not None and start is not None

    if compare_enabled and prev_start is not None and start is not None:
        if prev_end is not None:
            comparison_qs = apply_filters(base, prev_start, prev_end)
        else:
            comparison_qs = apply_filters(base, prev_start, None).filter(date__lt=start)

    return current_qs, comparison_qs, form


def has_active_filters(params):
    """True if any filter field is non-empty."""
    return any(
        (params.get(k) or '').strip()
        for k in ('start_date', 'end_date', 'product', 'region', 'preset')
    )
