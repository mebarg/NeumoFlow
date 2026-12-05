"""Optional IC/ERV reference adjustment; source curve, SVC and inclusion stay intact."""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import math


def finite(value):
    return type(value) in (int,float) and math.isfinite(value)


def native_values(result):
    return (result.get('device') or {}).get('driver_id') in ('mir-minispir-ii','winspiro-volume')


def bounds(result):
    from app.respiratory_measurements import analyze_curve
    if result.get('measurement_type') != 'svc' or not finite(result.get('svc')) or result['svc'] <= 0:
        raise ValueError('La captura no tiene una SVC para ajustar')
    curve=result.get('acq_curve') or []
    if not curve or any(len(p)!=3 or not all(finite(v) for v in p) for p in curve):
        raise ValueError('No hay una curva SVC válida para ajustar')
    if any(b[0]<=a[0] for a,b in zip(curve,curve[1:])):
        raise ValueError('La curva SVC no tiene tiempos crecientes')
    if native_values(result):
        # Native sampled volume extrema need not equal the device's scalar VC.
        # Edit its IC/ERV partition directly; do not infer flow or a baseline.
        if max(p[1] for p in curve)<=min(p[1] for p in curve):
            raise ValueError('La curva SVC no tiene variación de volumen')
        return 0.,result['svc']
    measured=analyze_curve(curve,'svc',result.get('marker_time'),result.get('direction','evc'))
    limits=measured.get('svc_bounds')
    if not limits or not finite(measured.get('svc')) or not math.isclose(measured['svc'],result['svc'],abs_tol=1e-6):
        raise ValueError('Los extremos de la curva no coinciden con la SVC guardada')
    return limits['low'],limits['high']


def fingerprint(result):
    source={key:result.get(key) for key in ('measurement_type','svc','acq_curve','marker_time','direction','device','environment')}
    return hashlib.sha256(json.dumps(source,sort_keys=True,allow_nan=False).encode()).hexdigest()


def validate_adjustment(result):
    review=result.get('svc_reference_adjustment')
    if review is None:
        if result.get('svc_reference_history'):raise ValueError('Historial de referencia sin ajuste actual')
        return
    low,high=bounds(result)
    version=2 if native_values(result) else 1
    field='ic' if version==2 else 'reference_volume'
    if (not isinstance(review,dict) or type(review.get('version')) is not int or review['version']!=version
            or review.get('fingerprint')!=fingerprint(result)):
        raise ValueError('El ajuste IC/ERV no corresponde a la curva original')
    reference=review.get(field)
    if not finite(reference) or not low <= reference <= high:
        raise ValueError('El nivel IC/ERV debe estar dentro de los extremos de la maniobra')
    if not all(finite(result.get(k)) for k in ('ic','erv')) or not (
            math.isclose(result['ic'],reference-low,abs_tol=1e-6) and
            math.isclose(result['erv'],high-reference,abs_tol=1e-6)):
        raise ValueError('IC y ERV no coinciden con el nivel de referencia')
    history=result.get('svc_reference_history')
    if not isinstance(history,list) or not 1<=len(history)<=1000 or history[-1] != review:
        raise ValueError('Historial IC/ERV inválido')
    for entry in history:
        if not isinstance(entry,dict) or entry.get('fingerprint')!=review['fingerprint']:
            raise ValueError('Historial IC/ERV incompatible con la curva')
        value=entry.get(field)
        if entry.get('version')!=version or entry.get('source')!='operator':
            raise ValueError('Tipo de ajuste IC/ERV inválido')
        if not finite(value) or not low<=value<=high:
            raise ValueError('Referencia histórica IC/ERV inválida')
        try:datetime.fromisoformat(entry['updated_at'])
        except (KeyError,TypeError,ValueError) as exc:raise ValueError('Fecha IC/ERV inválida') from exc


def adjust(result, reference, updated_at):
    validate_adjustment(result)
    low,high=bounds(result)
    if not finite(reference) or not low<=reference<=high:
        raise ValueError('El nivel de referencia debe quedar dentro de la curva')
    output=deepcopy(result)
    output.setdefault('svc_reference_original',{key:deepcopy(result.get(key)) for key in ('ic','erv','baseline_volume','warnings')})
    native=native_values(result)
    entry={'version':2 if native else 1,'source':'operator',
           'ic' if native else 'reference_volume':reference,
           'fingerprint':fingerprint(result),'updated_at':updated_at}
    output['ic']=reference-low
    output['erv']=high-reference
    output['svc_reference_adjustment']=entry
    output.setdefault('svc_reference_history',[]).append(deepcopy(entry))
    output['warnings']=[w for w in output.get('warnings',[]) if w!='Nivel espiratorio no estable: IC y ERV no informados.']
    if native:
        warning='IC/ERV ajustados por el operador; SVC del equipo conservada.'
        if warning not in output['warnings']:output['warnings'].append(warning)
    elif not output.get('baseline_stable'):
        warning='Nivel espiratorio no estable; referencia IC/ERV definida por el operador.'
        if warning not in output['warnings']:output['warnings'].append(warning)
    validate_adjustment(output)
    return output
