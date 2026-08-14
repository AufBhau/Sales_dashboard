from django import template

from analytics.format_utils import compact_number

register = template.Library()


@register.filter(name="compact")
def compact(value, kind=""):
    """
    Usage:
      {{ value|compact }}
      {{ value|compact:"currency" }}
      {{ value|compact:"percent" }}
    """
    kind = (kind or "").strip().lower()
    return compact_number(
        value,
        currency=(kind == "currency"),
        percent=(kind == "percent"),
    )


@register.filter(name="signed_pct")
def signed_pct(value, digits=1):
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "—"
    arrow = "↑" if num > 0 else "↓" if num < 0 else "→"
    return f"{arrow} {abs(num):.{int(digits)}f}%"
