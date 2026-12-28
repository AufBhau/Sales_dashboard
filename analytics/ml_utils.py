import logging

# Prophet logs an error when Plotly is absent; we never use its plotting helpers.
logging.getLogger('prophet.plot').setLevel(logging.CRITICAL)

try:
    from prophet import Prophet
except ImportError:
    Prophet = None

import pandas as pd
from datetime import timedelta
from django.db.models import Sum

logger = logging.getLogger(__name__)


def _daily_revenue_frame(sales_queryset):
    """Aggregate revenue by date in SQL instead of loading every row."""
    rows = list(
        sales_queryset.order_by()
        .values('date')
        .annotate(revenue=Sum('revenue'))
        .order_by('date')
    )
    if not rows:
        return pd.DataFrame(columns=['date', 'revenue'])
    df = pd.DataFrame(rows)
    df['date'] = pd.to_datetime(df['date'])
    df['revenue'] = pd.to_numeric(df['revenue'], errors='coerce').fillna(0)
    return df


def forecast_revenue(sales_queryset, periods=30):
    empty = {
        'error': 'Need at least 10 distinct dates for forecasting',
        'dates': [],
        'predictions': [],
        'lower_bound': [],
        'upper_bound': [],
    }

    if Prophet is None:
        return {
            'error': 'Forecasting is not installed on this server.',
            'dates': [],
            'predictions': [],
            'lower_bound': [],
            'upper_bound': [],
        }

    df_grouped = _daily_revenue_frame(sales_queryset)
    if df_grouped.empty or len(df_grouped) < 10:
        return empty

    df_prophet = df_grouped.rename(columns={'date': 'ds', 'revenue': 'y'})
    span_days = (df_prophet['ds'].max() - df_prophet['ds'].min()).days
    yearly = span_days >= 365

    try:
        model = Prophet(
            yearly_seasonality=yearly,
            weekly_seasonality=True,
            daily_seasonality=False,
            interval_width=0.95,
        )
        model.fit(df_prophet)
        future = model.make_future_dataframe(periods=periods)
        forecast = model.predict(future)
        future_forecast = forecast.tail(periods)
    except Exception:
        logger.exception('Prophet forecast failed')
        return {
            'error': 'Forecast model failed on this dataset. Try uploading more daily history.',
            'dates': [],
            'predictions': [],
            'lower_bound': [],
            'upper_bound': [],
        }

    return {
        'dates': future_forecast['ds'].dt.strftime('%Y-%m-%d').tolist(),
        'predictions': future_forecast['yhat'].round(2).tolist(),
        'lower_bound': future_forecast['yhat_lower'].round(2).tolist(),
        'upper_bound': future_forecast['yhat_upper'].round(2).tolist(),
        'error': None,
    }


def analyze_trends(sales_queryset):
    empty = {
        'error': 'No data available',
        'growth_rate': 0,
        'recent_revenue': 0,
        'previous_revenue': 0,
        'is_growing': False,
        'trending_products': {},
    }

    qs = sales_queryset.order_by()
    max_date = qs.order_by('-date').values_list('date', flat=True).first()
    if not max_date:
        return empty

    recent_start = max_date - timedelta(days=30)
    previous_start = max_date - timedelta(days=60)
    previous_end = max_date - timedelta(days=30)

    recent_revenue = float(
        qs.filter(date__gte=recent_start).aggregate(t=Sum('revenue'))['t'] or 0
    )
    previous_revenue = float(
        qs.filter(date__gte=previous_start, date__lt=previous_end)
        .aggregate(t=Sum('revenue'))['t'] or 0
    )

    if previous_revenue > 0:
        growth_rate = ((recent_revenue - previous_revenue) / previous_revenue) * 100
    else:
        growth_rate = 0

    trending_rows = list(
        qs.filter(date__gte=recent_start)
        .values('product')
        .annotate(revenue=Sum('revenue'))
        .order_by('-revenue')[:3]
    )
    trending_products = {row['product']: float(row['revenue'] or 0) for row in trending_rows}

    return {
        'growth_rate': round(growth_rate, 2),
        'recent_revenue': round(recent_revenue, 2),
        'previous_revenue': round(previous_revenue, 2),
        'is_growing': growth_rate > 0,
        'trending_products': trending_products,
        'error': None,
    }


def detect_anomalies(sales_queryset, threshold=2.5):
    df = _daily_revenue_frame(sales_queryset)
    if df.empty or len(df) < 7:
        return []

    daily_revenue = df.set_index('date')['revenue'].astype(float)
    mean_revenue = float(daily_revenue.mean())
    std_revenue = float(daily_revenue.std())

    if std_revenue == 0 or pd.isna(std_revenue):
        return []

    anomalies = []
    for date, revenue in daily_revenue.items():
        revenue = float(revenue)
        z_score = abs((revenue - mean_revenue) / std_revenue)
        if z_score > threshold:
            anomalies.append({
                'date': date.strftime('%Y-%m-%d'),
                'revenue': round(revenue, 2),
                'expected': round(mean_revenue, 2),
                'deviation': round(z_score, 2),
                'type': 'high' if revenue > mean_revenue else 'low',
            })

    anomalies.sort(key=lambda x: x['deviation'], reverse=True)
    return anomalies


def get_product_performance(sales_queryset):
    rows = list(
        sales_queryset.order_by()
        .values('product')
        .annotate(
            revenue=Sum('revenue'),
            leads=Sum('leads'),
            conversions=Sum('conversions'),
        )
    )
    if not rows:
        return {}

    product_stats = pd.DataFrame(rows).set_index('product')
    product_stats['revenue'] = pd.to_numeric(product_stats['revenue'], errors='coerce').fillna(0)
    product_stats['leads'] = pd.to_numeric(product_stats['leads'], errors='coerce').fillna(0)
    product_stats['conversions'] = pd.to_numeric(
        product_stats['conversions'], errors='coerce'
    ).fillna(0)

    product_stats['conversion_rate'] = product_stats.apply(
        lambda row: round((row['conversions'] / row['leads'] * 100), 2)
        if row['leads'] > 0 else 0.0,
        axis=1,
    )
    product_stats['avg_deal_size'] = product_stats.apply(
        lambda row: round((row['revenue'] / row['conversions']), 2)
        if row['conversions'] > 0 else 0.0,
        axis=1,
    )

    max_revenue = float(product_stats['revenue'].max())
    max_conv_rate = float(product_stats['conversion_rate'].max())

    if max_revenue > 0 and max_conv_rate > 0:
        product_stats['performance_score'] = (
            (product_stats['revenue'] / max_revenue * 50)
            + (product_stats['conversion_rate'] / max_conv_rate * 50)
        ).round(0).astype(float)
    elif max_revenue > 0:
        product_stats['performance_score'] = (
            product_stats['revenue'] / max_revenue * 100
        ).round(0).astype(float)
    else:
        product_stats['performance_score'] = 0.0

    return product_stats.to_dict('index')
