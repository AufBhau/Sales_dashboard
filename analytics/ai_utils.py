import json
import logging
import urllib.request
import urllib.error
from django.db.models import Sum, Min, Max
from django.conf import settings

logger = logging.getLogger(__name__)


def build_data_context(sales_queryset):
    """
    Summarizes sales data into a compact string
    so Mistral understands what data is available.
    """
    if not sales_queryset.exists():
        return "No sales data available yet."

    total_revenue = sales_queryset.aggregate(Sum('revenue'))['revenue__sum'] or 0
    total_leads = sales_queryset.aggregate(Sum('leads'))['leads__sum'] or 0
    total_conversions = sales_queryset.aggregate(Sum('conversions'))['conversions__sum'] or 0
    record_count = sales_queryset.count()

    products = list(
        sales_queryset.values('product')
        .annotate(revenue=Sum('revenue'))
        .order_by('-revenue')[:5]
    )

    regions = list(
        sales_queryset.values('region')
        .annotate(revenue=Sum('revenue'))
        .order_by('-revenue')[:5]
    )

    date_range = sales_queryset.aggregate(
        min_date=Min('date'), max_date=Max('date')
    )

    conv_rate = (total_conversions / total_leads * 100) if total_leads > 0 else 0

    context = f"""
Sales Data Summary:
- Total Records: {record_count}
- Date Range: {date_range['min_date']} to {date_range['max_date']}
- Total Revenue: ${total_revenue:,.2f}
- Total Leads: {total_leads}
- Total Conversions: {total_conversions}
- Conversion Rate: {conv_rate:.1f}%

Top Products by Revenue:
{chr(10).join([f"  - {p['product']}: ${p['revenue']:,.2f}" for p in products])}

Top Regions by Revenue:
{chr(10).join([f"  - {r['region']}: ${r['revenue']:,.2f}" for r in regions])}
"""
    return context


def ask_mistral(user_question, sales_queryset):
    """
    Sends user question + sales data context to Mistral API
    and returns the answer as a string.
    """
    if not settings.MISTRAL_API_KEY:
        return "AI chat is not configured. Set the MISTRAL_API_KEY environment variable."

    data_context = build_data_context(sales_queryset)

    payload = json.dumps({
        "model": "mistral-small-latest",
        "max_tokens": 300,
        "messages": [
            {
                "role": "system",
                "content": f"""You are a helpful sales analytics assistant.
You have access to the following sales data. Answer questions clearly and concisely.
Keep answers short (2-4 sentences) and business-focused.

{data_context}"""
            },
            {
                "role": "user",
                "content": user_question
            }
        ]
    }).encode('utf-8')

    req = urllib.request.Request(
        "https://api.mistral.ai/v1/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {settings.MISTRAL_API_KEY}"
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            result = json.loads(response.read().decode())
            return result['choices'][0]['message']['content']
    except urllib.error.HTTPError as e:
        logger.error('Mistral API HTTP error %s: %s', e.code, e.read().decode(errors='replace'))
        return "The AI service is temporarily unavailable. Please try again later."
    except Exception:
        logger.exception('Mistral API request failed')
        return "Sorry, I couldn't process that right now. Please try again."
