"""Template filters that put numbers into words."""

import math

from django import template

from explorer import insights

register = template.Library()


@register.filter
def comma(value) -> str:
    return f"{value:,}"


@register.filter
def duration(seconds) -> str:
    return insights.duration(seconds) if seconds else "None"


@register.filter
def size(value) -> str:
    return f"{value / 1048576:.3g} MB" if value >= 1048576 else f"{value / 1024:.3g} KB"


@register.filter
def counted(count, word: str) -> str:
    return insights.plural(count, word)


@register.filter
def strip(value, most: int = 16) -> range:
    """How many dots stand for a count: exact when small, then slower and slower."""
    return range(min(most, value if value < 6 else round(math.log2(value + 1) * 1.6)))
