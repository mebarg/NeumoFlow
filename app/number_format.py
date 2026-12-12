"""Presentation only; measurements and clinical decisions keep full precision."""
from decimal import Decimal,InvalidOperation,ROUND_HALF_UP


# Función: Redondea solo la presentación de porcentajes al entero más cercano, con mitades alejadas
#     de cero.
# Parámetros:
#   value: Porcentaje ya expresado en puntos porcentuales, no una fracción.
#   signed: Bool; incluye + o - también para cero cuando es True.
# Devuelve: Texto entero, opcionalmente con signo; «–» para datos ausentes, booleanos o no finitos.
def format_percent(value,*,signed=False):
    """Format percentage points as the nearest integer, with halves away from zero."""
    if value is None or isinstance(value,bool):return '–'
    try:
        number=Decimal(str(value))
        if not number.is_finite():return '–'
        rounded=int(number.quantize(Decimal('1'),rounding=ROUND_HALF_UP))
    except (InvalidOperation,ValueError,TypeError):return '–'
    return f'{rounded:+d}' if signed else str(rounded)
