"""Concise report equipment labels from stored acquisition provenance."""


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
