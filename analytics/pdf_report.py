"""Generate a downloadable sales PDF report with KPIs, insights, and charts."""
from io import BytesIO

from django.db.models import Sum
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch, mm
from reportlab.platypus import (
    Image,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .format_utils import compact_number


PRIMARY = colors.HexColor('#4f46e5')
TEXT = colors.HexColor('#0f172a')
MUTED = colors.HexColor('#64748b')
BORDER = colors.HexColor('#e2e8f0')
SOFT_BG = colors.HexColor('#f8fafc')
SUCCESS = colors.HexColor('#059669')
WARNING = colors.HexColor('#d97706')
DANGER = colors.HexColor('#dc2626')


def _to_float(value):
    if value is None:
        return 0.0
    return float(value)


def build_report_payload(sales_data, comparison_data=None, filter_meta=None):
    """Assemble KPIs, rankings, insights, and narrative copy for the PDF."""
    total_revenue = _to_float(sales_data.aggregate(Sum('revenue'))['revenue__sum'] or 0)
    total_leads = _to_float(sales_data.aggregate(Sum('leads'))['leads__sum'] or 0)
    total_conversions = _to_float(
        sales_data.aggregate(Sum('conversions'))['conversions__sum'] or 0
    )
    conversion_rate = (total_conversions / total_leads * 100) if total_leads > 0 else 0.0

    comparison_active = bool(comparison_data and comparison_data.exists())
    comp_metrics = None
    if comparison_active:
        comp_revenue = _to_float(comparison_data.aggregate(Sum('revenue'))['revenue__sum'] or 0)
        comp_leads = _to_float(comparison_data.aggregate(Sum('leads'))['leads__sum'] or 0)
        comp_conversions = _to_float(
            comparison_data.aggregate(Sum('conversions'))['conversions__sum'] or 0
        )
        comp_conv_rate = (comp_conversions / comp_leads * 100) if comp_leads > 0 else 0.0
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

    top_products_qs = list(
        sales_data.values('product').annotate(total=Sum('revenue')).order_by('-total')[:5]
    )
    top_regions_qs = list(
        sales_data.values('region').annotate(total=Sum('revenue')).order_by('-total')[:5]
    )

    top_products = []
    for row in top_products_qs:
        total = _to_float(row['total'])
        top_products.append({
            'name': row['product'],
            'total': total,
            'share': (total / total_revenue * 100) if total_revenue else 0,
        })

    top_regions = []
    for row in top_regions_qs:
        total = _to_float(row['total'])
        top_regions.append({
            'name': row['region'],
            'total': total,
            'share': (total / total_revenue * 100) if total_revenue else 0,
        })

    # Late import avoids circular dependency with views.export_pdf
    from .views import calculate_insights

    insights = calculate_insights(sales_data, comparison_data)
    chart_notes = _chart_explanations(sales_data, total_revenue, total_leads, total_conversions)

    earliest = sales_data.order_by('date').first()
    latest = sales_data.order_by('-date').first()

    return {
        'filter_meta': filter_meta or {},
        'row_count': sales_data.count(),
        'date_start': earliest.date if earliest else None,
        'date_end': latest.date if latest else None,
        'total_revenue': total_revenue,
        'total_leads': total_leads,
        'total_conversions': total_conversions,
        'conversion_rate': conversion_rate,
        'comparison_active': comparison_active,
        'comp_metrics': comp_metrics,
        'top_products': top_products,
        'top_regions': top_regions,
        'insights': insights,
        'chart_notes': chart_notes,
        'executive_summary': _executive_summary(
            total_revenue,
            total_leads,
            total_conversions,
            conversion_rate,
            comp_metrics,
            top_products,
            top_regions,
            insights,
        ),
    }


def _delta_phrase(change, label='vs previous period'):
    if change is None:
        return ''
    direction = 'up' if change > 0 else 'down'
    return f"{direction} {abs(change):.1f}% {label}"


def _executive_summary(
    revenue, leads, conversions, conv_rate, comp_metrics, top_products, top_regions, insights
):
    parts = [
        (
            f"This report covers {compact_number(leads)} leads generating "
            f"{compact_number(conversions)} conversions "
            f"({conv_rate:.1f}% conversion) and "
            f"{compact_number(revenue, currency=True)} in revenue."
        )
    ]
    if comp_metrics:
        parts.append(
            "Compared with the previous period, revenue is "
            f"{_delta_phrase(comp_metrics['revenue_change'])}, leads are "
            f"{_delta_phrase(comp_metrics['leads_change'])}, and conversion rate moved "
            f"{comp_metrics['conv_rate_change']:+.1f} percentage points."
        )
    if top_products:
        lead = top_products[0]
        parts.append(
            f"{lead['name']} is the top product at "
            f"{compact_number(lead['total'], currency=True)} "
            f"({lead['share']:.1f}% of revenue)."
        )
    if top_regions:
        lead = top_regions[0]
        parts.append(
            f"{lead['name']} leads regional revenue with "
            f"{compact_number(lead['total'], currency=True)} "
            f"({lead['share']:.1f}% share)."
        )
    if insights:
        parts.append(f"Key takeaway: {insights[0].get('message') or insights[0].get('headline')}.")
    return ' '.join(parts)


def _chart_explanations(queryset, total_revenue, total_leads, total_conversions):
    notes = {}
    if not queryset.exists():
        return notes

    by_date = list(
        queryset.values('date').annotate(total=Sum('revenue')).order_by('date')
    )
    if len(by_date) >= 2:
        first = _to_float(by_date[0]['total'])
        last = _to_float(by_date[-1]['total'])
        peak = max(by_date, key=lambda r: _to_float(r['total']))
        change = ((last - first) / first * 100) if first else 0
        notes['revenue_trend'] = (
            f"Revenue moved from {compact_number(first, currency=True)} at the start of the "
            f"range to {compact_number(last, currency=True)} at the end "
            f"({change:+.1f}%). Peak day was {peak['date']} at "
            f"{compact_number(peak['total'], currency=True)}."
        )
    elif by_date:
        notes['revenue_trend'] = (
            f"Single-day snapshot: {compact_number(by_date[0]['total'], currency=True)} on "
            f"{by_date[0]['date']}."
        )

    by_product = list(
        queryset.values('product').annotate(total=Sum('revenue')).order_by('-total')
    )
    if by_product:
        top = by_product[0]
        share = (_to_float(top['total']) / total_revenue * 100) if total_revenue else 0
        notes['product_revenue'] = (
            f"{top['product']} leads product sales with "
            f"{compact_number(top['total'], currency=True)} ({share:.1f}% of total). "
            f"{len(by_product)} products appear in this filtered view."
        )
        notes['product_pie'] = (
            f"Product mix is concentrated around {top['product']} "
            f"({share:.1f}% share). Use this view to spot over-reliance on a single SKU."
        )

    by_region = list(
        queryset.values('region').annotate(total=Sum('revenue')).order_by('-total')
    )
    if by_region:
        top = by_region[0]
        share = (_to_float(top['total']) / total_revenue * 100) if total_revenue else 0
        notes['region_pie'] = (
            f"{top['region']} contributes the most revenue "
            f"({compact_number(top['total'], currency=True)}, {share:.1f}% share)."
        )

    by_region_conv = list(
        queryset.values('region').annotate(
            total_leads=Sum('leads'),
            total_conversions=Sum('conversions'),
        )
    )
    if by_region_conv:
        best = None
        best_rate = -1.0
        for row in by_region_conv:
            leads = _to_float(row['total_leads'])
            conv = _to_float(row['total_conversions'])
            rate = (conv / leads * 100) if leads else 0.0
            if rate > best_rate:
                best_rate = rate
                best = row
        if best:
            notes['region_conversion'] = (
                f"{best['region']} has the strongest conversion rate at {best_rate:.1f}% "
                f"({compact_number(best['total_conversions'])} conversions from "
                f"{compact_number(best['total_leads'])} leads)."
            )

    by_funnel = list(
        queryset.values('product').annotate(
            total_leads=Sum('leads'),
            total_conversions=Sum('conversions'),
        )
    )
    if by_funnel and total_leads:
        overall = (total_conversions / total_leads * 100) if total_leads else 0
        best = max(
            by_funnel,
            key=lambda r: (
                (_to_float(r['total_conversions']) / _to_float(r['total_leads']) * 100)
                if _to_float(r['total_leads'])
                else 0
            ),
        )
        bl = _to_float(best['total_leads'])
        bc = _to_float(best['total_conversions'])
        br = (bc / bl * 100) if bl else 0
        notes['leads_conversions'] = (
            f"Overall conversion is {overall:.1f}%. {best['product']} converts best among "
            f"products at {br:.1f}% ({compact_number(bc)} of {compact_number(bl)} leads)."
        )

    return notes


def figure_to_png(fig, width=720, height=340):
    """Render a Plotly figure to PNG bytes. Returns None if rendering fails."""
    try:
        return fig.to_image(format='png', width=width, height=height, scale=2)
    except Exception:
        return None


def _styles():
    base = getSampleStyleSheet()
    styles = {
        'title': ParagraphStyle(
            'ReportTitle',
            parent=base['Heading1'],
            fontName='Helvetica-Bold',
            fontSize=22,
            textColor=TEXT,
            spaceAfter=6,
            alignment=TA_LEFT,
        ),
        'subtitle': ParagraphStyle(
            'ReportSubtitle',
            parent=base['Normal'],
            fontName='Helvetica',
            fontSize=10,
            textColor=MUTED,
            spaceAfter=14,
        ),
        'h2': ParagraphStyle(
            'ReportH2',
            parent=base['Heading2'],
            fontName='Helvetica-Bold',
            fontSize=13,
            textColor=PRIMARY,
            spaceBefore=14,
            spaceAfter=8,
        ),
        'body': ParagraphStyle(
            'ReportBody',
            parent=base['Normal'],
            fontName='Helvetica',
            fontSize=9.5,
            leading=13,
            textColor=TEXT,
            spaceAfter=8,
        ),
        'caption': ParagraphStyle(
            'ReportCaption',
            parent=base['Normal'],
            fontName='Helvetica-Oblique',
            fontSize=8.5,
            leading=11,
            textColor=MUTED,
            spaceBefore=4,
            spaceAfter=10,
        ),
        'kpi_value': ParagraphStyle(
            'KpiValue',
            parent=base['Normal'],
            fontName='Helvetica-Bold',
            fontSize=14,
            textColor=TEXT,
            alignment=TA_CENTER,
        ),
        'kpi_label': ParagraphStyle(
            'KpiLabel',
            parent=base['Normal'],
            fontName='Helvetica',
            fontSize=8,
            textColor=MUTED,
            alignment=TA_CENTER,
        ),
        'kpi_delta': ParagraphStyle(
            'KpiDelta',
            parent=base['Normal'],
            fontName='Helvetica',
            fontSize=8,
            alignment=TA_CENTER,
            spaceBefore=2,
        ),
        'footer': ParagraphStyle(
            'ReportFooter',
            parent=base['Normal'],
            fontName='Helvetica',
            fontSize=8,
            textColor=MUTED,
            alignment=TA_CENTER,
        ),
        'small': ParagraphStyle(
            'ReportSmall',
            parent=base['Normal'],
            fontName='Helvetica',
            fontSize=8.5,
            leading=11,
            textColor=TEXT,
        ),
    }
    return styles


def _format_filters(filter_meta, date_start, date_end):
    bits = []
    preset = filter_meta.get('preset')
    if preset:
        bits.append(f"Preset: {preset.replace('_', ' ')}")
    start = filter_meta.get('start_date') or date_start
    end = filter_meta.get('end_date') or date_end
    if start or end:
        start_s = start.isoformat() if hasattr(start, 'isoformat') else (start or '…')
        end_s = end.isoformat() if hasattr(end, 'isoformat') else (end or '…')
        bits.append(f"Dates: {start_s} → {end_s}")
    if filter_meta.get('product'):
        bits.append(f"Product: {filter_meta['product']}")
    if filter_meta.get('region'):
        bits.append(f"Region: {filter_meta['region']}")
    if filter_meta.get('compare') == 'off':
        bits.append('Compare: off')
    elif filter_meta.get('comparison_active'):
        bits.append('Compare: previous period')
    return ' · '.join(bits) if bits else 'All data (no filters)'


def _kpi_delta_para(change, styles, points=False):
    if change is None:
        return Paragraph('—', styles['kpi_delta'])
    color = SUCCESS if change > 0 else (DANGER if change < 0 else MUTED)
    hex_color = '#{:02x}{:02x}{:02x}'.format(
        int(color.red * 255),
        int(color.green * 255),
        int(color.blue * 255),
    )
    unit = 'pp' if points else '%'
    text = f'<font color="{hex_color}">{change:+.1f}{unit}</font>'
    return Paragraph(text, styles['kpi_delta'])


def build_sales_pdf(payload, chart_images, generated_at, username):
    """
    Build PDF bytes.

    chart_images: dict key -> PNG bytes (or None)
    """
    buffer = BytesIO()
    styles = _styles()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title='SalesDash Report',
        author=username,
    )

    story = []
    filter_line = _format_filters(
        payload.get('filter_meta') or {},
        payload.get('date_start'),
        payload.get('date_end'),
    )

    story.append(Paragraph('SalesDash Analytics Report', styles['title']))
    story.append(
        Paragraph(
            f"Prepared for {username} · Generated {generated_at.strftime('%Y-%m-%d %H:%M')} · "
            f"{payload['row_count']:,} rows",
            styles['subtitle'],
        )
    )
    story.append(Paragraph(filter_line, styles['caption']))

    story.append(Paragraph('Executive overview', styles['h2']))
    story.append(Paragraph(payload['executive_summary'], styles['body']))

    # KPI table
    cm = payload.get('comp_metrics')
    kpi_cells = [
        [
            Paragraph(compact_number(payload['total_revenue'], currency=True), styles['kpi_value']),
            Paragraph(compact_number(payload['total_leads']), styles['kpi_value']),
            Paragraph(compact_number(payload['total_conversions']), styles['kpi_value']),
            Paragraph(f"{payload['conversion_rate']:.1f}%", styles['kpi_value']),
        ],
        [
            Paragraph('Revenue', styles['kpi_label']),
            Paragraph('Leads', styles['kpi_label']),
            Paragraph('Conversions', styles['kpi_label']),
            Paragraph('Conversion rate', styles['kpi_label']),
        ],
    ]
    if cm:
        kpi_cells.append([
            _kpi_delta_para(cm['revenue_change'], styles),
            _kpi_delta_para(cm['leads_change'], styles),
            _kpi_delta_para(cm['conversions_change'], styles),
            _kpi_delta_para(cm['conv_rate_change'], styles, points=True),
        ])

    kpi_table = Table(kpi_cells, colWidths=[1.7 * inch] * 4)
    kpi_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), SOFT_BG),
        ('BOX', (0, 0), (-1, -1), 0.5, BORDER),
        ('INNERGRID', (0, 0), (-1, -1), 0.4, BORDER),
        ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    ]))
    story.append(kpi_table)

    # Insights
    insights = payload.get('insights') or []
    if insights:
        story.append(Paragraph('Insights', styles['h2']))
        for insight in insights:
            title = insight.get('title') or 'Insight'
            headline = insight.get('headline') or ''
            detail = insight.get('detail') or insight.get('message') or ''
            delta = insight.get('delta')
            delta_txt = ''
            if isinstance(delta, (int, float)):
                delta_txt = f" ({delta:+.1f}% vs previous)"
            block = [
                Paragraph(f"<b>{title}:</b> {headline}{delta_txt}", styles['small']),
                Paragraph(detail, styles['caption']),
            ]
            story.append(KeepTogether(block))

    # Rankings
    story.append(Paragraph('Top products &amp; regions', styles['h2']))
    prod_rows = [['Product', 'Revenue', 'Share']]
    for row in payload.get('top_products') or []:
        prod_rows.append([
            row['name'],
            compact_number(row['total'], currency=True),
            f"{row['share']:.1f}%",
        ])
    if len(prod_rows) == 1:
        prod_rows.append(['—', '—', '—'])

    reg_rows = [['Region', 'Revenue', 'Share']]
    for row in payload.get('top_regions') or []:
        reg_rows.append([
            row['name'],
            compact_number(row['total'], currency=True),
            f"{row['share']:.1f}%",
        ])
    if len(reg_rows) == 1:
        reg_rows.append(['—', '—', '—'])

    def ranking_table(rows):
        t = Table(rows, colWidths=[1.55 * inch, 1.0 * inch, 0.65 * inch])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), PRIMARY),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 8.5),
            ('BACKGROUND', (0, 1), (-1, -1), colors.white),
            ('TEXTCOLOR', (0, 1), (-1, -1), TEXT),
            ('GRID', (0, 0), (-1, -1), 0.4, BORDER),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
            ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
        ]))
        return t

    rankings = Table(
        [[ranking_table(prod_rows), ranking_table(reg_rows)]],
        colWidths=[3.35 * inch, 3.35 * inch],
    )
    rankings.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (0, 0), 0),
        ('RIGHTPADDING', (1, 0), (1, 0), 0),
        ('LEFTPADDING', (1, 0), (1, 0), 10),
    ]))
    story.append(rankings)

    # Charts with explanations
    chart_order = [
        ('revenue_trend', 'Revenue trend'),
        ('product_revenue', 'Sales by product'),
        ('product_pie', 'Product mix'),
        ('region_pie', 'Regional performance'),
        ('region_conversion', 'Conversion by region'),
        ('leads_conversions', 'Leads vs conversions'),
    ]
    notes = payload.get('chart_notes') or {}
    chart_blocks = []
    for key, title in chart_order:
        png = (chart_images or {}).get(key)
        if not png:
            continue
        img = Image(BytesIO(png), width=6.6 * inch, height=3.1 * inch)
        note = notes.get(key) or f'{title} for the selected filters.'
        chart_blocks.append(
            KeepTogether([
                Paragraph(title, styles['h2']),
                img,
                Paragraph(note, styles['caption']),
            ])
        )

    if chart_blocks:
        story.append(PageBreak())
        story.append(Paragraph('Charts &amp; analysis', styles['h2']))
        story.append(
            Paragraph(
                'The following charts mirror the Overview dashboard for the same filters. '
                'Each figure includes a short interpretation of what stands out in this period.',
                styles['body'],
            )
        )
        for block in chart_blocks:
            story.append(block)
            story.append(Spacer(1, 4))

    story.append(Spacer(1, 12))
    story.append(
        Paragraph(
            'SalesDash · Confidential for the account holder · Figures use the same filtered dataset as Overview.',
            styles['footer'],
        )
    )

    def _footer(canvas, _doc):
        canvas.saveState()
        canvas.setStrokeColor(BORDER)
        canvas.setLineWidth(0.5)
        canvas.line(18 * mm, 12 * mm, A4[0] - 18 * mm, 12 * mm)
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(MUTED)
        canvas.drawString(18 * mm, 7 * mm, 'SalesDash report')
        canvas.drawRightString(A4[0] - 18 * mm, 7 * mm, f'Page {_doc.page}')
        canvas.restoreState()

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue()
