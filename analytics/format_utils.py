"""Compact number formatting and sparkline helpers for the dashboard."""


def compact_number(value, currency=False, percent=False):
    """Format large numbers as K/M/B for scannable KPIs."""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "—"

    if percent:
        return f"{num:.2f}%"

    sign = "-" if num < 0 else ""
    num = abs(num)
    prefix = "$" if currency else ""

    if num >= 1_000_000_000:
        formatted = f"{num / 1_000_000_000:.2f}".rstrip("0").rstrip(".")
        return f"{sign}{prefix}{formatted}B"
    if num >= 1_000_000:
        formatted = f"{num / 1_000_000:.2f}".rstrip("0").rstrip(".")
        return f"{sign}{prefix}{formatted}M"
    if num >= 10_000:
        formatted = f"{num / 1_000:.1f}".rstrip("0").rstrip(".")
        return f"{sign}{prefix}{formatted}K"
    if currency:
        if num >= 1000:
            return f"{sign}{prefix}{num:,.0f}"
        return f"{sign}{prefix}{num:,.2f}"
    return f"{sign}{num:,.0f}"


def sparkline_points(series, width=120, height=36, pad=2):
    """
    Convert a numeric series into SVG polyline points.
    Returns (points_str, min_val, max_val) or ('', 0, 0) if empty.
    """
    values = [float(v or 0) for v in series]
    if len(values) < 2:
        return "", 0, 0

    lo = min(values)
    hi = max(values)
    span = hi - lo or 1.0
    n = len(values)
    usable_w = width - (pad * 2)
    usable_h = height - (pad * 2)

    pts = []
    for i, v in enumerate(values):
        x = pad + (usable_w * i / (n - 1))
        y = pad + usable_h * (1 - ((v - lo) / span))
        pts.append(f"{x:.1f},{y:.1f}")
    return " ".join(pts), lo, hi


def pct_change(current, previous):
    """Percent change; None if previous is zero."""
    try:
        previous = float(previous)
        current = float(current)
    except (TypeError, ValueError):
        return None
    if previous == 0:
        return None
    return ((current - previous) / previous) * 100
