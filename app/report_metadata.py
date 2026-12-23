"""Concise report equipment labels from stored acquisition provenance."""


# Función: Resume los modelos presentes en la procedencia de las mediciones, sin adivinar equipos
#     ausentes.
# Parámetros:
#   results: Iterable de dicts de resultados con metadatos device opcionales.
# Devuelve: Texto con modelos únicos separados por /, o «No registrado».
def equipment_label(results):
    known={'mir-minispir-ii':'MIR MiniSpir II','mir-spirobank-ii':'MIR Spirobank II New','cpfs-d':'CPFS/D'}
    models=[]
    for result in results:
        device=result.get('device') or {}
        model=known.get(device.get('driver_id'))
        if not model:
            model=device.get('model') or device.get('name')
            model=model.split('·',1)[0].strip() if isinstance(model,str) else None
        models.append(model or 'No registrado')
    return ' / '.join(dict.fromkeys(models)) if models else 'No registrado'


# Columnas adicionales de la vista ampliada del Spirobank.
SPIROBANK_EXTRA = (
    ('fev3', 'FEV3', 'L'),
    ('fev3_fvc', 'FEV3/FVC', '%'),
    ('bev', 'EVol', 'mL'),
    ('fef25', 'FEF25', 'L/s'),
    ('fef50', 'FEF50', 'L/s'),
    ('fef75', 'FEF75', 'L/s'),
    ('fivc', 'FIVC', 'L'),
    ('fiv1', 'FIV1', 'L'),
    ('fiv1_fivc', 'FIV1/FIVC', '%'),
    ('pif', 'PIF', 'L/s'),
    ('fif25', 'FIF25', 'L/s'),
    ('fif50', 'FIF50', 'L/s'),
    ('fif75', 'FIF75', 'L/s'),
    ('r50', 'R50', '%'),
)


# Función: Convierte valores finitos a la escala y precisión de la unidad solicitada.
def spirobank_number(value, unit):
    import math
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    scale, digits = {'%': (100, 1), 'mL': (1000, 0)}.get(unit, (1, 2))
    return f'{value * scale:.{digits}f}'
