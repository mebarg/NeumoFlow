"""Presentation only; measurements and clinical decisions keep full precision."""
from decimal import Decimal,InvalidOperation,ROUND_HALF_UP


def format_percent(value,*,signed=False):
    """Format percentage points as the nearest integer, with halves away from zero."""
    if value is None or isinstance(value,bool):return '–'
    try:
        number=Decimal(str(value))
        if not number.is_finite():return '–'
        rounded=int(number.quantize(Decimal('1'),rounding=ROUND_HALF_UP))
    except (InvalidOperation,ValueError,TypeError):return '–'
    return f'{rounded:+d}' if signed else str(rounded)
