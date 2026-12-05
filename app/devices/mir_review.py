"""Operator adjudication and ATS/ERS 2019 Table 10 grading for MIR records.

Device prompts are not converted to acceptability. Grades use explicitly
reviewed parameters of included maneuvers; numerical summaries stay independent.
"""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import math

VERSION = 1
DECISIONS = {'pending': 'Pendiente', 'acceptable': 'Aceptable',
             'usable': 'Utilizable (no aceptable)', 'unusable': 'No utilizable'}
METRICS = ('fvc', 'fev1')
REFERENCE = 'ATS/ERS 2019, tabla 10; clasificación por parámetro y fase'


def is_mir(params):
    return (params.get('origin') != 'breeze' and
            (params.get('device') if isinstance(params.get('device'),dict) else {}).get('driver_id') == 'mir-minispir-ii' and
            (params.get('mir') if isinstance(params.get('mir'),dict) else {}).get('profile') == 'minispir-ii-1.9-observed')


def fingerprint(params):
    if not is_mir(params):
        raise ValueError('La revisión requiere un registro MIR del perfil observado')
    try:
        mir = params['mir']
        a2 = bytes.fromhex(mir['a2']['raw_hex'])
        a3 = bytes.fromhex(mir['a3']['raw_hex'])
        if len(a2) != 120 or not a3 or len(a3) > 131072 or len(a3)%2:
            raise ValueError()
        payload = {'a2':a2.hex(), 'a3':a3.hex(),
                   'metrics':{key:params.get(key) for key in METRICS}}
        return hashlib.sha256(json.dumps(payload,sort_keys=True,allow_nan=False).encode()).hexdigest()
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('Faltan datos originales válidos para revisar la calidad MIR') from exc


def _decisions(value):
    if (not isinstance(value, dict) or set(value) != set(METRICS)
            or any(not isinstance(v,str) or v not in DECISIONS for v in value.values())):
        raise ValueError('Decisiones de calidad MIR inválidas')
    return value


def validate_review(params):
    review=params.get('mir_quality_review')
    history=params.get('mir_quality_reviews', [])
    if not isinstance(history, list):
        raise ValueError('Historial de revisión MIR inválido')
    if review is None:
        if history:
            raise ValueError('Historial MIR sin revisión actual')
        return
    if not isinstance(review,dict) or type(review.get('version')) is not int or review.get('version') != VERSION or review.get('source') != 'operator':
        raise ValueError('Revisión MIR inválida')
    digest=fingerprint(params)
    if review.get('fingerprint') != digest:
        raise ValueError('La revisión MIR no corresponde a los datos originales')
    choices=_decisions(review.get('parameters'))
    if not isinstance(history,list) or not 1 <= len(history) <= 1000:
        raise ValueError('Historial de revisión MIR inválido')
    previous={key:'pending' for key in METRICS}
    for entry in history:
        if (not isinstance(entry,dict) or entry.get('fingerprint') != digest
                or _decisions(entry.get('before')) != previous):
            raise ValueError('Historial MIR inconsistente')
        previous=_decisions(entry.get('after'))
        try:
            datetime.fromisoformat(entry['reviewed_at'])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError('Fecha de revisión MIR inválida') from exc
    if previous != choices or history[-1]['reviewed_at'] != review.get('reviewed_at'):
        raise ValueError('Revisión MIR no coincide con su historial')
    for key,choice in choices.items():
        value=params.get(key)
        if choice in ('acceptable','usable') and (type(value) not in (int,float) or not math.isfinite(value) or value <= 0):
            raise ValueError('No se puede aceptar un parámetro MIR sin medición válida')


def decisions(params):
    validate_review(params)
    review=params.get('mir_quality_review')
    return dict(review['parameters']) if review else {key:'pending' for key in METRICS}


def parameters(params):
    choices=decisions(params)
    return {key:{'acceptability': 'acceptable' if choice=='acceptable' else
                 'unknown' if choice=='pending' else 'unacceptable',
                 'usability':'usable' if choice in ('acceptable','usable') else
                 'unknown' if choice=='pending' else 'unusable',
                 'source':'operator' if choice!='pending' else 'pending'}
            for key,choice in choices.items()}


def apply_review(params, choices, reviewed_at):
    _decisions(choices)
    before=decisions(params)
    result=deepcopy(params)
    digest=fingerprint(result)
    result['mir_quality_review']={'version':VERSION,'source':'operator','fingerprint':digest,
                                  'reviewed_at':reviewed_at,'parameters':dict(choices)}
    result.setdefault('mir_quality_reviews',[]).append(
        {'before':before,'after':dict(choices),'reviewed_at':reviewed_at,'fingerprint':digest})
    validate_review(result)
    if isinstance(result.get('mir_quality'),dict):
        result['mir_quality']['parameters']=parameters(result)
    return result


def assessment(params):
    from .mir_quality import annotate
    quality=annotate(params,(params.get('mir_quality') or {}).get('age_years')).get('mir_quality') or {}
    try:
        choices=decisions(params)
    except ValueError:
        choices={key:'pending' for key in METRICS}
    result={key:{'state':'unknown','reasons':[]} for key in METRICS}
    checks=quality.get('checks') or {}
    for key in METRICS:
        if checks.get('start')=='review':result[key]['reasons'].append('MIR: revisar el inicio')
    if checks.get('cough')=='review':result['fev1']['reasons'].append('MIR: aviso de tos; instante no determinado')
    if any(checks.get(k)=='review' for k in ('expiration_duration','expiration_complete')):
        result['fvc']['reasons'].append('MIR: revisar duración y final espiratorio')
    for key,choice in choices.items():
        result[key]['state']=({'acceptable':'clear','usable':'review','unusable':'unusable'}.get(choice)
                              or 'unknown')
        result[key]['reasons'].append('Operador: '+DECISIONS[choice])
    return result


def grade_session(records, phase, age):
    selected=[dict(r) for r in records if dict(r).get('phase', 'pre')==phase and r['review_status']=='accepted']
    valid_age=type(age) in (int,float) and math.isfinite(age) and age>=0
    parsed=[]
    for row in selected:
        try:
            params=json.loads(row.get('processing_json') or '{}')
            if not is_mir(params):raise ValueError()
            choices=decisions(params)
            if any(row.get(key) != params.get(key) for key in METRICS):
                raise ValueError('Los valores guardados difieren de la revisión')
        except (ValueError,TypeError):
            choices={key:'pending' for key in METRICS}
        parsed.append((row,choices))
    grades={}
    for key in METRICS:
        accepted=[];usable=0;pending=0
        for row,choices in parsed:
            choice=choices[key];value=row.get(key)
            finite=type(value) in (int,float) and math.isfinite(value) and value>0
            if choice=='pending' or (choice in ('acceptable','usable') and not finite):pending+=1
            elif choice=='acceptable':accepted.append(value);usable+=1
            elif choice=='usable':usable+=1
        ordered=sorted(accepted,reverse=True)
        difference=ordered[0]-ordered[1] if len(ordered)>=2 else None
        limits=[max(v,.10*ordered[0]) if age<=6 else v for v in
                ((.100,.150,.200) if age<=6 else (.150,.200,.250))] if valid_age and ordered else []
        grade=None
        if parsed and not pending and valid_age:
            if not ordered:grade='U' if usable else 'F'
            elif len(ordered)==1:grade='E'
            elif difference<=limits[0]+1e-9:grade='A' if len(ordered)>=3 else 'B'
            elif difference<=limits[1]+1e-9:grade='C'
            elif difference<=limits[2]+1e-9:grade='D'
            else:grade='E'
        grades[key]={'grade':grade,'acceptable_count':len(ordered),'usable_count':usable,
                     'pending_count':pending,'difference':difference,'limits':limits,
                     'source':'operator-review-and-ats-ers-2019-table10'}
    return grades


def grade_text(grades, phase):
    parts=[]
    for key in METRICS:
        data=grades[key]
        parts.append(f"{key.upper()}: {data['grade'] or 'pendiente'} "
                     f"({data['acceptable_count']} aceptables; {data['pending_count']} pendientes)")
    return f"Calidad MIR {phase.upper()} · "+' · '.join(parts)+' · ATS/ERS 2019 tabla 10, basada en revisión del operador'
