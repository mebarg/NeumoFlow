"""Auxiliary flow references for drawing only; never used by result tables.

ECCS/ERS (Quanjer 1993), as reproduced in Office Medic Rev. J, pp. 40–41.
See docs/predicted-curve.md for domains and the illustrative peak position.
"""
from datetime import datetime
import math

from app.reference_values import age_years


LABEL = 'Teórica · flujos ECCS 1993'


# Función: Obtiene anclas espiratorias ECCS 1993 para la guía gráfica; de 18 a 25 años utiliza 25 en
#     la ecuación.
# Parámetros:
#   sex: Código de sexo utilizado por las ecuaciones: M o F; sin valor si falta.
#   age: Edad en años, admite fracciones; debe pertenecer al dominio de la ecuación.
#   height_cm: Talla de pie en centímetros.
# Devuelve: Tupla (PEF, FEF25, FEF50, FEF75) en L/s o None fuera de edad/talla/sexo válidos.
def eccs_flows(sex, age, height_cm):
    """Return PEF, FEF25, FEF50, FEF75 in L/s (percent already expired)."""
    if sex not in ('M', 'F') or age is None or height_cm is None:
        return None
    if not all(math.isfinite(x) for x in (age, height_cm)):
        return None
    low, high = (155., 195.) if sex == 'M' else (145., 180.)
    if not 18. <= age <= 70. or not low <= height_cm <= high:
        return None
    age = max(25., age)
    h = height_cm
    if sex == 'M':
        values = (.0614*h-.043*age+.15, .0546*h-.029*age-.47,
                  .0379*h-.031*age-.35, .0261*h-.026*age-1.34)
    else:
        values = (.0550*h-.030*age-1.11, .0322*h-.025*age+1.60,
                  .0245*h-.025*age+1.16, .0105*h-.025*age+1.11)
    return values if all(v > 0. for v in values) else None


# Función: Combina FVC predicha con anclas ECCS para dibujar una referencia orientativa, sin alterar
#     resultados clínicos.
# Parámetros:
#   patient: Registro del paciente (mapping/Row): identificación, sexo, nacimiento y etnia.
#   session: Registro del estudio (mapping/Row): fecha, antropometría, notas y procedencia.
#   predicted: Dict de predichos del estudio; requiere fvc positiva, finita y en litros.
# Devuelve: Lista de puntos (volumen L, flujo L/s); [] sin datos aplicables. No crea rama
#     inspiratoria.
def flow_volume_reference(patient, session, predicted):
    """Combine the study's predicted FVC with auxiliary ECCS flow anchors.

    A graphical guide, not a measured maneuver or a normality boundary.
    No inspiratory branch or time course is inferred from expiratory anchors.
    """
    if dict(patient).get('no_btps'):
        return []
    fvc = (predicted or {}).get('fvc')
    if fvc is None or not math.isfinite(fvc) or fvc <= 0.:
        return []
    try:
        on_date = datetime.fromisoformat(session['created_at']).date()
    except (ValueError, TypeError):
        return []
    age = age_years(patient['birth_date'], on_date)
    flows = eccs_flows(patient['sex'], age, session['height_cm'])
    if flows is None:
        return []
    pef, fef25, fef50, fef75 = flows
    return [(0., 0.), (.10*fvc, pef), (.25*fvc, fef25),
            (.50*fvc, fef50), (.75*fvc, fef75), (fvc, 0.)]
