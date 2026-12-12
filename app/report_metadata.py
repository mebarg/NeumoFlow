"""Concise report equipment labels from stored acquisition provenance."""


# Función: Resume los modelos presentes en la procedencia de las mediciones, sin adivinar equipos
#     ausentes.
# Parámetros:
#   results: Iterable de dicts de resultados con metadatos device opcionales.
# Devuelve: Texto con modelos únicos separados por /, o «No registrado».
def equipment_label(results):
    known={'mir-minispir-ii':'MIR MiniSpir II','cpfs-d':'CPFS/D'}
    models=[]
    for result in results:
        device=result.get('device') or {}
        model=known.get(device.get('driver_id'))
        if not model:
            model=device.get('model') or device.get('name')
            model=model.split('·',1)[0].strip() if isinstance(model,str) else None
        models.append(model or 'No registrado')
    return ' / '.join(dict.fromkeys(models)) if models else 'No registrado'
