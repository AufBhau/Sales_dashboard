from prophet import Prophet
import pandas as pd
from datetime import timedelta
import logging
from django.db.models import Sum

logger = logging.getLogger(__name__)


def forecast_revenue(sales_queryset, periods=30):
    empty = {
        'error': 'Need at least 10 distinct dates for forecasting',
        'dates': [],
        'predictions': [],
        'lower_bound': [],
        'upper_bound': [],
    }

    df = pd.DataFrame(list(sales_queryset.values('date', 'revenue')))
    if df.empty:
        return empty

    df_grouped = df.groupby('date')['revenue'].sum().reset_index()
    if len(df_grouped) < 10:
        return empty

    df_prophet = df_grouped.rename(columns={'date': 'ds', 'revenue': 'y'})
    df_prophet['ds'] = pd.to_datetime(df_prophet['ds'])
    df_prophet['y'] = pd.to_numeric(df_prophet['y'], errors='coerce').fillna(0)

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
    df = pd.DataFrame(list(sales_queryset.values('date', 'revenue', 'product')))

    if df.empty:
        return {
            'error': 'No data available',
            'growth_rate': 0,
            'recent_revenue': 0,
            'previous_revenue': 0,
            'is_growing': False,
            'trending_products': {},
        }

    df['date'] = pd.to_datetime(df['date']).dt.date
    df['revenue'] = pd.to_numeric(df['revenue'], errors='coerce').fillna(0)

    current = df['date'].max()
    recent_start = current - timedelta(days=30)
    previous_start = current - timedelta(days=60)
    previous_end = current - timedelta(days=30)

    recent_data = df[df['date'] >= recent_start]
    previous_data = df[(df['date'] >= previous_start) & (df['date'] < previous_end)]

    recent_revenue = float(recent_data['revenue'].sum())
    previous_revenue = float(previous_data['revenue'].sum())

    if previous_revenue > 0:
        growth_rate = ((recent_revenue - previous_revenue) / previous_revenue) * 100
    else:
        growth_rate = 0

    trending = (
        recent_data.groupby('product')['revenue']
        .sum()
        .sort_values(ascending=False)
        .head(3)
    )

    return {
        'growth_rate': round(growth_rate, 2),
        'recent_revenue': round(recent_revenue, 2),
        'previous_revenue': round(previous_revenue, 2),
        'is_growing': growth_rate > 0,
        'trending_products': trending.to_dict(),
        'error': None,
    }


def detect_anomalies(sales_queryset, threshold=2.5):
    df = pd.DataFrame(list(sales_queryset.values('date', 'revenue')))

    if df.empty or len(df) < 7:
        return []

    df['date'] = pd.to_datetime(df['date']).dt.date
    df['revenue'] = pd.to_numeric(df['revenue'], errors='coerce').fillna(0)

    daily_revenue = df.groupby('date')['revenue'].sum().astype(float)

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
    df = pd.DataFrame(list(
        sales_queryset.values('product', 'revenue', 'leads', 'conversions')
    ))

    if df.empty:
        return {}

    df['revenue'] = pd.to_numeric(df['revenue'], errors='coerce').fillna(0)
    df['leads'] = pd.to_numeric(df['leads'], errors='coerce').fillna(0)
    df['conversions'] = pd.to_numeric(df['conversions'], errors='coerce').fillna(0)

    product_stats = df.groupby('product').agg({
        'revenue': 'sum',
        'leads': 'sum',
        'conversions': 'sum',
    })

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

    product_stats['revenue'] = product_stats['revenue'].astype(float)
    product_stats['conversion_rate'] = product_stats['conversion_rate'].astype(float)

    max_revenue = product_stats['revenue'].max()
    max_conv_rate = product_stats['conversion_rate'].max()

    if max_revenue > 0 and max_conv_rate > 0:
        product_stats['performance_score'] = (
            (product_stats['revenue'] / max_revenue * 50) +
            (product_stats['conversion_rate'] / max_conv_rate * 50)
        ).round(0).astype(float)
    elif max_revenue > 0:
        product_stats['performance_score'] = (
            product_stats['revenue'] / max_revenue * 100
        ).round(0).astype(float)
    else:
        product_stats['performance_score'] = 0.0

    return product_stats.to_dict('index')
