"""
Vector charts for the PDF report, drawn directly with ReportLab.

Nothing here launches a browser. The previous approach rendered Plotly figures
through headless Chrome, which peaked around 1 GB of RAM per export.
"""
import math

from reportlab.graphics.charts.piecharts import Pie
from reportlab.graphics.shapes import Drawing, Line, Path, PolyLine, Rect, String, Circle
from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.pdfbase.pdfmetrics import stringWidth

from .format_utils import compact_number

WIDTH = 6.6 * inch
HEIGHT = 3.1 * inch
MAX_CATEGORIES = 10
FONT = 'Helvetica'

TEXT = colors.HexColor('#334155')
MUTED = colors.HexColor('#64748b')
GRID = colors.HexColor('#e2e8f0')
INDIGO = colors.HexColor('#4f46e5')
INDIGO_SOFT = colors.HexColor('#e4e3fb')
GREEN = colors.HexColor('#059669')
CYAN = colors.HexColor('#0891b2')
PALETTE = [
    colors.HexColor(c)
    for c in (
        '#4f46e5', '#0891b2', '#059669', '#d97706', '#db2777',
        '#7c3aed', '#2563eb', '#0d9488', '#ca8a04', '#94a3b8',
    )
]


def _money(value):
    return compact_number(value, currency=True)


def _percent(value):
    return f'{value:.1f}%'


def _rate(row):
    return (row['conversions'] / row['leads'] * 100) if row['leads'] else 0.0


def fit_text(text, max_width, size=8):
    """Shorten a label with an ellipsis so it never overflows its column."""
    text = str(text)
    if stringWidth(text, FONT, size) <= max_width:
        return text
    while text and stringWidth(text + '...', FONT, size) > max_width:
        text = text[:-1]
    return text + '...'


def _nice_ceiling(value):
    """Round an axis maximum up to a round multiple of a power of ten."""
    if value <= 0:
        return 1.0
    power = 10 ** math.floor(math.log10(value))
    for step in (1, 1.5, 2, 3, 4, 5, 6, 8, 10):
        if value <= step * power:
            return step * power
    return 10 * power


def _text(drawing, x, y, text, size=8, color=TEXT, anchor='start'):
    drawing.add(String(x, y, str(text), fontName=FONT, fontSize=size,
                       fillColor=color, textAnchor=anchor))


def _trend(by_date):
    drawing = Drawing(WIDTH, HEIGHT)
    left, right, bottom, top = 48, WIDTH - 12, 26, HEIGHT - 10
    values = [row['revenue'] for row in by_date]
    ceiling = _nice_ceiling(max(values))

    for i in range(5):
        y = bottom + (top - bottom) * i / 4
        drawing.add(Line(left, y, right, y, strokeColor=GRID, strokeWidth=0.5))
        _text(drawing, left - 6, y - 3, _money(ceiling * i / 4) if i else '$0', color=MUTED, anchor='end')

    # Position by real date so gaps in the data are not hidden.
    start = by_date[0]['date']
    span = (by_date[-1]['date'] - start).days

    def point(row):
        ratio = (row['date'] - start).days / span if span else 0.5
        return (
            left + (right - left) * ratio,
            bottom + (top - bottom) * row['revenue'] / ceiling,
        )

    points = [point(row) for row in by_date]
    if len(points) == 1:
        drawing.add(Circle(points[0][0], points[0][1], 3, fillColor=INDIGO, strokeColor=None))
    else:
        area = Path(fillColor=INDIGO_SOFT, strokeColor=None)
        area.moveTo(points[0][0], bottom)
        for x, y in points:
            area.lineTo(x, y)
        area.lineTo(points[-1][0], bottom)
        area.closePath()
        drawing.add(area)
        drawing.add(PolyLine([c for p in points for c in p],
                             strokeColor=INDIGO, strokeWidth=1.2))

    ticks = min(6, len(by_date))
    shown = {round(i * (len(by_date) - 1) / max(ticks - 1, 1)) for i in range(ticks)}
    for index in sorted(shown):
        x = points[index][0]
        anchor = 'middle'
        if ticks > 1:
            anchor = 'start' if index == 0 else 'end' if index == len(by_date) - 1 else 'middle'
        _text(drawing, x, bottom - 14, by_date[index]['date'].strftime('%d %b %Y'),
              size=7.5, color=MUTED, anchor=anchor)
    return drawing


def _bars(rows, series, formatter):
    """Horizontal bars. `series` is a list of (name, colour, value function)."""
    drawing = Drawing(WIDTH, HEIGHT)
    rows = rows[:MAX_CATEGORIES]
    legend = len(series) > 1
    label_width = min(
        150, max(stringWidth(str(label), FONT, 8) for label, _ in rows) + 4
    )
    left, right = label_width + 8, WIDTH - 56
    top = HEIGHT - (24 if legend else 6)
    slot = (top - 6) / len(rows)
    bar = min(18, slot * 0.72 / len(series))
    peak = max(value(row) for _, row in rows for _, _, value in series) or 1

    if legend:
        x = left
        for name, color, _ in series:
            drawing.add(Rect(x, HEIGHT - 12, 8, 8, fillColor=color, strokeColor=None))
            _text(drawing, x + 12, HEIGHT - 11, name)
            x += 28 + stringWidth(name, FONT, 8)

    for i, (label, row) in enumerate(rows):
        middle = top - slot * (i + 0.5)
        _text(drawing, left - 6, middle - 3, fit_text(label, label_width), anchor='end')
        for j, (_, color, value) in enumerate(series):
            amount = value(row)
            y = middle + bar * (len(series) / 2 - j - 1)
            width = max((right - left) * amount / peak, 0.5)
            drawing.add(Rect(left, y, width, bar * 0.92, fillColor=color, strokeColor=None))
            _text(drawing, left + width + 4, y + bar * 0.46 - 2.6,
                  formatter(amount), size=7.5, color=MUTED)
    return drawing


def _mix(by_product, total):
    """Donut of revenue share; everything past the top nine becomes 'Other'."""
    slices = [(row['product'], row['revenue']) for row in by_product if row['revenue'] > 0]
    if len(slices) > MAX_CATEGORIES:
        rest = sum(value for _, value in slices[MAX_CATEGORIES - 1:])
        slices = slices[:MAX_CATEGORIES - 1] + [('Other', rest)]
    if not slices:
        return None

    drawing = Drawing(WIDTH, HEIGHT)
    size = HEIGHT - 24
    pie = Pie()
    pie.x, pie.y, pie.width, pie.height = 24, 12, size, size
    pie.data = [value for _, value in slices]
    pie.labels = None
    pie.startAngle, pie.direction = 90, 'clockwise'
    pie.slices.strokeColor = colors.white
    pie.slices.strokeWidth = 1
    for i in range(len(slices)):
        pie.slices[i].fillColor = PALETTE[i]
    drawing.add(pie)
    drawing.add(Circle(24 + size / 2, 12 + size / 2, size * 0.27,
                       fillColor=colors.white, strokeColor=None))

    x = size + 64
    y = HEIGHT / 2 + len(slices) * 8.5 - 8
    for i, (name, value) in enumerate(slices):
        drawing.add(Rect(x, y - 1, 8, 8, fillColor=PALETTE[i], strokeColor=None))
        _text(drawing, x + 14, y, fit_text(name, WIDTH - x - 70))
        _text(drawing, WIDTH - 10, y, _percent(value / total * 100), color=MUTED, anchor='end')
        y -= 17
    return drawing


def build_pdf_charts(aggs):
    """Return {chart key: Drawing} for the report. Empty when there is no data."""
    if aggs.get('empty'):
        return {}

    products = [(row['product'], row) for row in aggs['by_product']]
    regions = [(row['region'], row) for row in aggs['by_region']]
    by_rate = sorted(regions, key=lambda item: _rate(item[1]), reverse=True)

    def revenue(row):
        return row['revenue']

    charts = {
        'revenue_trend': _trend(aggs['by_date']),
        'product_revenue': _bars(products, [('Revenue', INDIGO, revenue)], _money),
        'product_pie': _mix(aggs['by_product'], aggs['revenue']),
        'region_pie': _bars(regions, [('Revenue', GREEN, revenue)], _money),
        'region_conversion': _bars(by_rate, [('Conversion', CYAN, _rate)], _percent),
        'leads_conversions': _bars(
            products,
            [
                ('Leads', INDIGO, lambda row: row['leads']),
                ('Conversions', GREEN, lambda row: row['conversions']),
            ],
            compact_number,
        ),
    }
    return {key: chart for key, chart in charts.items() if chart is not None}
