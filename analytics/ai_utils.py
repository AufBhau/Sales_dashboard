import json
import logging
import re
import urllib.request
import urllib.error
from django.db.models import Sum, Min, Max
from django.conf import settings

logger = logging.getLogger(__name__)


def build_data_context(sales_queryset):
    """
    Summarizes sales data into a compact string
    so the model understands what data is available.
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


def ask_ai(user_question, sales_queryset):
    """
    Sends user question + sales data context to the configured AI provider
    and returns the answer as a string.
    """
    config = settings.AI_CHAT
    if not config['api_key']:
        return "AI chat is not configured. Set GROQ_API_KEY or MISTRAL_API_KEY."

    data_context = build_data_context(sales_queryset)

    payload = json.dumps({
        "model": config['model'],
        # Reasoning models spend part of this before the visible answer.
        "max_tokens": 1000,
        **config['extra'],
        "messages": [
            {
                "role": "system",
                "content": f"""You are a helpful sales analytics assistant.
You have access to the following sales data. Answer questions clearly and concisely.
Keep answers short (2-4 sentences) and business-focused.
Reply in plain text without Markdown.

{data_context}"""
            },
            {
                "role": "user",
                "content": user_question
            }
        ]
    }).encode('utf-8')

    req = urllib.request.Request(
        config['url'],
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config['api_key']}",
            # Some providers block the default Python-urllib agent.
            "User-Agent": "SalesDash/1.0",
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            result = json.loads(response.read().decode())
            answer = result['choices'][0]['message'].get('content')
            # Models sometimes use **bold** anyway; the chat shows plain text.
            answer = re.sub(r'\*\*(.+?)\*\*', r'\1', answer or '', flags=re.DOTALL)
            return answer or "I couldn't come up with an answer. Try rephrasing the question."
    except urllib.error.HTTPError as e:
        logger.error(
            '%s API HTTP error %s: %s',
            config['provider'], e.code, e.read().decode(errors='replace')[:500],
        )
        if e.code == 429:
            return "The AI service has reached its usage limit. Please try again later."
        return "The AI service is temporarily unavailable. Please try again later."
    except Exception:
        logger.exception('%s API request failed', config['provider'])
        return "Sorry, I couldn't process that right now. Please try again."
