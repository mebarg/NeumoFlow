"""Local, deterministic draft; no network or patient data sent to a service.

Interpretive reference: ERS/ATS 2022, doi:10.1183/13993003.01499-2021.
Repeatability reference: ATS/ERS 2019, doi:10.1164/rccm.201908-1590ST.
This module does not certify curve acceptability or diagnose disease.
"""
from datetime import datetime
import json
import math
from app.number_format import format_percent
from app.breeze_references import METHOD as BREEZE_RESIDUAL_METHOD

from app.fvc_quality import metric_eligible, processing as quality_processing, assessment, visible_notices
from app.reference_values import age_years, gli2012_for_maneuver
from app.reference_policy import reference_description, study_policy
from app.reference_values import respiratory_references
from app.respiratory_interpretation import generate_sections,valid_value

VERSION = 'spirometry-draft-v6'


# Función: Exige un residuo estandarizado trazable a media/DE exportadas de Breeze para habilitar el
#     respaldo orientativo sin LIN histórico.
# Parámetros:
#   reference: Dict de referencia de una métrica con predicho, LIN, z-score y procedencia
#     disponibles.
# Devuelve: Bool; rechaza métodos desconocidos o DE ausente/no positiva.
def _breeze_residual_available(reference):
    return (reference.get('zscore_method')==BREEZE_RESIDUAL_METHOD and
            _finite(reference.get('zscore')) and
            _finite(reference.get('standard_deviation')) and reference['standard_deviation']>0)


# Función: Comprueba que un parámetro tenga predicho positivo y LIN válido o respaldo residual
#     Breeze trazable.
# Parámetros:
#   reference: Dict de referencia de una métrica con predicho, LIN, z-score y procedencia
#     disponibles.
# Devuelve: Bool.
def _pattern_reference_available(reference):
    return (_finite(reference.get('predicted')) and reference['predicted']>0 and
            ((_finite(reference.get('lln')) and reference['lln']>0) or
             _breeze_residual_available(reference)))


# Función: Compara con LIN si existe; en el respaldo Breeze usa residuo <−1,645 con tolerancia
#     numérica, sin inventar LIN.
# Parámetros:
#   value: Medición del mismo parámetro y unidad que la referencia.
#   reference: Dict de referencia de una métrica con predicho, LIN, z-score y procedencia
#     disponibles.
# Devuelve: Bool; el llamador debe haber validado la referencia.
def _below_reference(value, reference):
    if _finite(reference.get('lln')) and reference['lln']>0:
        return value<reference['lln']
    # Only a traceable exported mean/SD residual may use this fallback. This
    # is an orientative comparison, not recovery of the historical Breeze LIN.
    return reference['zscore'] < -1.645-1e-12


# Función: Comprueba que un valor reconocido como número por Python sea finito para la evaluación.
# Parámetros:
#   value: Valor candidato a medición/referencia numérica.
# Devuelve: Bool.
def _finite(value):
    return isinstance(value,(int,float)) and math.isfinite(value)


# Función: Deserializa un campo si es texto y devuelve el objeto existente o el respaldo cuando está
#     ausente o es JSON inválido.
# Parámetros:
#   value: Cadena JSON, objeto ya deserializado o None.
#   fallback: Valor de respaldo para ausencias/errores de interpretación.
# Devuelve: Objeto Python resultante o fallback.
def _read_json(value, fallback):
    try:
        return json.loads(value) if isinstance(value,str) else value if value is not None else fallback
    except (ValueError,TypeError):
        return fallback


# Función: Reúne mejores valores y referencias de una fase y recopila repetibilidad, calidad,
#     ambiente y procedencia como limitaciones independientes.
# Parámetros:
#   records: Maniobras ya seleccionadas de una fase, con procesamiento y estado de revisión.
#   patient: Registro del paciente (mapping/Row): identificación, sexo, nacimiento y etnia.
#   session: Registro del estudio (mapping/Row): fecha, antropometría, notas y procedencia.
#   references: Callable (patient, session, values) que obtiene las referencias sin alterar
#     mediciones.
# Devuelve: Tupla (valores, referencias, limitaciones únicas, primer ambiente disponible).
def _phase(records, patient, session, references):
    issues=[]
    fvc=sorted((r['fvc'] for r in records if _finite(r.get('fvc')) and r['fvc']>0 and metric_eligible(r, 'fvc')),reverse=True)
    fev1=sorted((r['fev1'] for r in records if _finite(r.get('fev1')) and r['fev1']>0 and metric_eligible(r, 'fev1')),reverse=True)
    values={'fvc':fvc[0] if fvc else None,'fev1':fev1[0] if fev1 else None}
    values['fev1_fvc']=values['fev1']/values['fvc'] if fvc and fev1 else None
    if len(records)<3:
        issues.append('menos de tres maniobras seleccionadas')
    separate_quality = any(quality_processing(r).get('quality_version') == 1 for r in records)
    if separate_quality:
        if len(fvc)<3 or len(fev1)<3:
            issues.append('menos de tres valores disponibles por parámetro')
    if not fvc or not fev1 or (not separate_quality and (len(fvc)!=len(records) or len(fev1)!=len(records))):
        issues.append('valores FVC/FEV1 ausentes o inválidos')
    if values['fev1_fvc'] is not None and values['fev1_fvc']>1+1e-9:
        issues.append('FEV1 mayor que FVC; revisar la adquisición')
    try:
        date=datetime.fromisoformat(session['created_at']).date()
        age=age_years(patient.get('birth_date'),date)
    except (ValueError,TypeError,KeyError):
        age=None
    if age is None:
        issues.append('edad no disponible para evaluar repetibilidad')
    for key,ordered in [('FVC',fvc),('FEV1',fev1)]:
        if len(ordered)>=2 and age is not None:
            limit=.150 if age>6 else max(.100,.10*ordered[0])
            if ordered[0]-ordered[1]>limit+1e-12:
                issues.append(f'{key} no repetible entre los dos mejores valores')
    environments=[]
    for record in records:
        flags=_read_json(record.get('quality_errors_json'),None)
        if isinstance(flags,list):flags=visible_notices(flags)
        processing=_read_json(record.get('processing_json'),{})
        if not isinstance(processing,dict):
            processing={}
        if processing.get('quality_version') == 1:
            if any(s['state'] in ('review', 'unusable') for s in assessment(processing).values()):
                issues.append('alertas de calidad pendientes de revisión; se conservan los valores seleccionados')
        if processing.get('quality_version') != 1 and (not isinstance(flags,list) or flags):
            issues.append('alertas de calidad o control de calidad no disponible')
        if processing.get('quality_version') != 1 and any(processing.get(k) is not True for k in ('inicio_aceptable','fev1_tiempo_cubierto','meseta_eofe')):
            issues.append('inicio, cobertura de FEV1 o final espiratorio pendientes de revisión')
        env=processing.get('environment') or {}
        if not isinstance(env,dict):
            env={}
        mir = (processing.get('device') or {}).get('driver_id') in ('mir-minispir-ii', 'mir-spirobank-ii')
        if mir:
            issues.append('MIR: revisar curvas y condiciones de adquisición')
            conditions = (processing.get('mir') or {}).get('measurement_conditions') or {}
            if not isinstance(conditions, dict):
                conditions = {}
            if not (conditions.get('scope') == 'before-this-fvc'
                    and conditions.get('identity', {}).get('serial') == processing.get('device', {}).get('serial')
                    and conditions.get('coefficients_written') is False
                    and conditions.get('policy', {}).get('host_btps_applied') is False
                    and env.get('model') == 'mir-device-patient-validation-v1'):
                issues.append('trazabilidad MIR de BTPS y correcciones incompleta')
        elif (env.get('mode')!='patient' or env.get('status')!='patient_directional_engineering'
                or any(not _finite(env.get(k)) or env[k]<=0 for k in ('factor_positive','factor_negative'))):
            issues.append('corrección ambiental de la adquisición no documentada')
        environments.append(env)
    # Función: Serializa las condiciones/factores relevantes del ambiente, incluidos los
    #     coeficientes MIR, para comparar su coherencia.
    # Parámetros:
    #   e: Dict ambiental conservado con una maniobra.
    # Devuelve: Cadena JSON canónica del contexto comparable.
    def signature(e):
        value = {k:e.get(k) for k in ('model','conditions','calibration_date','calibration_factors')}
        conditions = e.get('measurement_conditions')
        if isinstance(conditions, dict):
            value['mir'] = {key: conditions.get(key) for key in
                            ('identity', 'coefficients_wire_hex', 'reported_in87_factor')}
        return json.dumps(value, sort_keys=True)
    if len({signature(e) for e in environments})>1:
        issues.append('condiciones de adquisición distintas entre maniobras')
    try:
        refs=references(patient,session,values) or {}
    except (ValueError,TypeError,OverflowError,ZeroDivisionError):
        refs={}
    for key in ('fvc','fev1','fev1_fvc'):
        reference=refs.get(key) or {}
        if not _pattern_reference_available(reference):
            imported = _read_json(session.get('source_json'), {}).get('origin') == 'breeze'
            issues.append('límites normales históricos de Breeze no recuperados' if imported else
                          'referencias GLI incompletas; revisar edad, sexo y talla')
            break
    if any(_breeze_residual_available(refs.get(key) or {}) and
           not _finite((refs.get(key) or {}).get('lln')) for key in ('fvc','fev1','fev1_fvc')):
        issues.append('Breeze: clasificación orientativa comparando con −1,645 los residuos estandarizados calculados con el predicho y la DE exportados; '
                      'no se recuperó el LIN histórico ni se verificó la distribución del modelo original')
    return values,refs,list(dict.fromkeys(issues)),environments[0] if environments else {}


# Función: Clasifica el patrón con cociente, FVC y FEV1 frente a referencias válidas, sin confirmar
#     restricción o mixto sin TLC.
# Parámetros:
#   values: Dict de mejores FVC/FEV1 en L y cociente FEV1/FVC como fracción.
#   refs: Dict por parámetro con referencias originales o ecuaciones de la política del estudio.
# Devuelve: Texto interpretativo del patrón; requiere validación previa con _pattern_blockers.
def _pattern(values,refs):
    low_ratio=_below_reference(values['fev1_fvc'],refs['fev1_fvc'])
    low_fvc=_below_reference(values['fvc'],refs['fvc'])
    if low_ratio:
        text='Hallazgos compatibles con alteración ventilatoria obstructiva.'
        if low_fvc:
            text+=' FVC también reducida: puede existir atrapamiento aéreo o restricción asociada; no se confirma un patrón mixto sin medir TLC.'
        return text
    if low_fvc:
        return ('FVC reducida con cociente FEV1/FVC conservado. Puede corresponder a restricción, '
                'un patrón inespecífico o una maniobra incompleta. Para confirmar restricción se requieren volúmenes pulmonares (TLC).')
    if _below_reference(values['fev1'],refs['fev1']):
        return 'FEV1 reducido con FVC y cociente conservados; revisar curvas, esfuerzo y contexto clínico.'
    return 'FVC, FEV1 y cociente FEV1/FVC dentro de los límites de las referencias seleccionadas.'


# Función: Bloquea solo datos numéricos ausentes/incoherentes o referencias insuficientes; la
#     calidad se informa como limitación aparte.
# Parámetros:
#   values: Dict de mejores FVC/FEV1 en L y cociente FEV1/FVC como fracción.
#   refs: Dict por parámetro con referencias originales o ecuaciones de la política del estudio.
# Devuelve: Lista de motivos que impiden clasificar; [] permite interpretar.
def _pattern_blockers(values, refs):
    """Quality limits certainty; only missing/incoherent numbers prevent classification."""
    if not all(_finite(values.get(k)) and values[k]>0 for k in ('fvc','fev1','fev1_fvc')):
        return ['valores FVC/FEV1 ausentes o inválidos']
    if values['fev1_fvc']>1+1e-9:
        return ['FEV1 mayor que FVC; revisar la adquisición']
    if any(not _pattern_reference_available(refs.get(key) or {}) for key in ('fvc','fev1','fev1_fvc')):
        return ['faltan referencias válidas con límite inferior de normalidad para FVC, FEV1 o FEV1/FVC']
    return []


# Función: Redacta límites por cantidad de maniobras, repetibilidad y aceptabilidad sin reemplazar
#     el bloque interpretativo.
# Parámetros:
#   records: Maniobras ya seleccionadas de una fase, con procesamiento y estado de revisión.
#   issues: Lista de limitaciones/alertas recopiladas para la fase.
# Devuelve: Lista de observaciones legibles.
def _quality_limitations(records, issues):
    lines=[]
    counts=[sum(_finite(r.get(key)) and r[key]>0 for r in records) for key in ('fvc','fev1')]
    if min(counts)<3:
        lines.append('Estudio que no cumple el mínimo de tres maniobras incluidas con valores disponibles de FVC y FEV1 para completar la evaluación de calidad ATS/ERS.')
    if any('no repetible' in issue for issue in issues):
        lines.append('Estudio que no cumple criterios de repetibilidad.')
    elif len(records)<2:
        lines.append('Repetibilidad no evaluable con una sola maniobra.')
    elif min(counts)<2:
        lines.append('Repetibilidad no evaluable para todos los parámetros: faltan dos valores válidos de FVC o FEV1.')
    elif any('edad no disponible' in issue for issue in issues):
        lines.append('Repetibilidad no evaluable con los datos disponibles.')
    failed=False;unverified=False
    for record in records:
        params=quality_processing(record)
        if params.get('quality_version')==1:
            states=[s['state'] for s in assessment(params).values()]
            failed|='unusable' in states
            unverified|=any(state!='clear' for state in states)
        else:
            flags=_read_json(record.get('quality_errors_json'),None)
            if isinstance(flags,list):flags=visible_notices(flags)
            checks=[params.get(k) for k in ('inicio_aceptable','fev1_tiempo_cubierto','meseta_eofe')]
            failed|=any(check is False for check in checks)
            unverified|=not isinstance(flags,list) or bool(flags) or any(check is not True for check in checks)
    if failed:
        lines.append('Hay maniobras incluidas con criterios de aceptabilidad no cumplidos; revisar las curvas.')
    elif unverified:
        lines.append('Aceptabilidad no acreditada con la información disponible; requiere revisión de las curvas.')
    return lines


# Función: Compara mejores PRE/POST disponibles con aumento >10 % del predicho en FEV1 o FVC,
#     conservando precisión completa para decidir.
# Parámetros:
#   pre: Dict de mejores valores PRE; FVC/FEV1 en L.
#   post: Dict de mejores valores POST; FVC/FEV1 en L.
#   refs: Dict por parámetro con referencias originales o ecuaciones de la política del estudio.
# Devuelve: Tupla (líneas de conclusión y números, notas/limitaciones); no exige tres POST para
#     calcular.
def _bronchodilator_response(pre, post, refs):
    """Compare included values even with one POST; quality is reported separately."""
    for name,values in (('PRE',pre),('POST',post)):
        if (_finite(values.get('fev1_fvc')) and values['fev1_fvc']>1+1e-9):
            return ['Respuesta broncodilatadora no evaluada: valores '+name+' incoherentes.'],[]
    changes={};missing=[]
    for key in ('fev1','fvc'):
        predicted=(refs.get(key) or {}).get('predicted')
        if not all(_finite(value) and value>0 for value in (pre.get(key),post.get(key),predicted)):
            missing.append(key.upper())
            continue
        changes[key]=100*(post[key]-pre[key])/predicted
    if not changes:
        return ['Respuesta broncodilatadora no evaluada: faltan valores PRE/POST o predichos válidos.'],[]
    positive=any(value>10+1e-12 for value in changes.values())
    if positive:
        conclusion='Respuesta broncodilatadora significativa según criterio ERS/ATS 2022.'
    elif not missing:
        conclusion='Sin respuesta broncodilatadora significativa según criterio ERS/ATS 2022.'
    else:
        conclusion='No se observa respuesta significativa en '+', '.join(k.upper() for k in changes)+'.'
    numbers='; '.join(f"Δ{k.upper()} {(post[k]-pre[k])*1000:+.0f} mL ({format_percent(value,signed=True)}% del predicho)"
                     for k,value in changes.items())+'.'
    notes=(['Respuesta no evaluable en '+', '.join(missing)+': faltan valores o predichos válidos.'] if missing else [])
    notes.append('Criterio de respuesta broncodilatadora: aumento >10% del predicho en FEV1 o FVC; se calcula con los valores sin redondear.')
    return [conclusion,numbers],notes


# Función: Genera un borrador con interpretación primero y limitaciones debajo, integra FVC/SVC/MVV
#     y excluye interpretación clínica de jeringas.
# Parámetros:
#   patient: Registro del paciente (mapping/Row): identificación, sexo, nacimiento y etnia.
#   session: Registro del estudio (mapping/Row): fecha, antropometría, notas y procedencia.
#   maneuvers: Lista de maniobras FVC; se filtra por review_status=accepted.
#   references: Proveedor callable de referencias FVC por paciente/estudio/valores.
#   respiratory_records: Mediciones SVC/MVV con inclusión y resultados deserializados.
#   respiratory_reference_provider: Proveedor callable de referencias SVC/IC/ERV/MVV.
# Devuelve: Cadena editable del informe; no la guarda ni modifica mediciones.
def generate_report(patient, session, maneuvers, references=gli2012_for_maneuver,*,
                    respiratory_records=(),respiratory_reference_provider=respiratory_references):
    patient,session=dict(patient),dict(session)
    respiratory_records=[dict(r) for r in respiratory_records]
    selected=[dict(m) for m in maneuvers if m['review_status']=='accepted']
    has_respiratory=any(r.get('included') and r.get('kind') in ('svc','mvv') and
                        valid_value(r['result'].get(r['kind'])) for r in respiratory_records)
    reference_note='Referencia: GLI-2012 configurada en la aplicación.'
    if _read_json(session.get('source_json'), {}).get('origin') == 'breeze':
        reference_note = 'Referencia: predichos originales de Breeze; z-scores calculados con la desviación exportada cuando está disponible. Límites normales no recuperados.'
    elif _read_json(session.get('source_json'), {}).get('origin')=='winspiro':
        reference_note = reference_description(session)
    elif study_policy(session) is not None:
        parameters=['fvc','fev1','fev1_fvc','fef2575','pef'] if selected else []
        if any(r.get('included') and r.get('kind')=='svc' for r in respiratory_records):parameters+=['svc','ic','erv']
        if any(r.get('included') and r.get('kind')=='mvv' for r in respiratory_records):parameters+=['mvv']
        reference_note = reference_description(session,parameters) or 'Sin referencias configuradas para las pruebas incluidas.'
    elif has_respiratory and not selected:
        reference_note = 'Referencias SVC/MVV: sin referencia configurada en este estudio.'
    lines=['INTERPRETACIÓN']
    observations=[]
    if patient.get('no_btps'):
        return '\n'.join(lines+['Estudio de jeringa sin corrección BTPS: no corresponde una interpretación clínica.'])
    phases={}
    if selected:lines+=['','FVC - Espirometría:']
    for phase in ('pre','post'):
        records=[m for m in selected if m['phase']==phase]
        if not records:
            continue
        values,refs,issues,env=_phase(records,patient,session,references)
        phases[phase]=(values,refs,issues,env)
        phase_notes=[f'{len(records)} maniobras seleccionadas.']
        if any(quality_processing(m).get('quality_version') == 1 for m in records):
            phase_notes.append('Valores de las maniobras incluidas por el operador: '+', '.join(
                key.upper()+': '+str(sum(metric_eligible(m, key) and _finite(m.get(key)) for m in records))
                for key in ('fev1', 'fvc'))+'. Las alertas de calidad no excluyen parámetros; la selección se controla con el tilde Incluir.')
        if all(_finite(values[k]) for k in ('fvc','fev1','fev1_fvc')):
            phase_notes.append(f"FVC {values['fvc']:.2f} L; FEV1 {values['fev1']:.2f} L; FEV1/FVC {format_percent(values['fev1_fvc']*100)}%.")
        if len(records)>=2:
            for key in ('fvc','fev1'):
                ordered=sorted((m[key] for m in records if _finite(m.get(key)) and metric_eligible(m, key)),reverse=True)
                if len(ordered)>=2:
                    phase_notes.append(f'Diferencia entre los dos mejores {key.upper()}: {(ordered[0]-ordered[1])*1000:.0f} mL.')
        quality_notes=_quality_limitations(records,issues)
        blockers=_pattern_blockers(values,refs)
        if blockers:
            lines+=['',phase.upper()+': Interpretación del patrón no emitida: datos insuficientes o incoherentes.']
            quality_notes+=blockers
        else:
            lines+=['',phase.upper()+': '+_pattern(values,refs)]
            if issues:
                quality_notes.append('Interpretación orientativa del patrón (calidad limitada). Interpretar con cautela: las limitaciones de calidad pueden modificar el patrón observado.')
        if issues:
            quality_notes.append('Limitaciones del estudio: '+'; '.join(issues)+'.')
        observations+=['',phase.upper()+':',*quality_notes,*phase_notes]
        if env.get('calibration_date'):
            observations.append('Calibración usada: '+str(env['calibration_date'])+'.')
        if env.get('calibration_notice'):
            observations.append('La calibración no era del día de la adquisición; revisar su vigencia.')
    if not phases and not has_respiratory:
        lines+=['','No hay maniobras seleccionadas para interpretar.']
    if 'pre' in phases and 'post' in phases:
        pre,refs,pre_issues,pre_env=phases['pre']
        post,_,post_issues,post_env=phases['post']
        lines+=['','Comparación PRE/POST:']
        response,notes=_bronchodilator_response(pre,post,refs)
        lines+=response
        observations+=['','Comparación PRE/POST:',*notes]
        if pre_issues or post_issues:
            observations.append('Respuesta broncodilatadora orientativa por las limitaciones de calidad PRE/POST.')
        if any(pre_env.get(k)!=post_env.get(k) for k in ('model','conditions','calibration_date','calibration_factors')):
            observations.append('Las condiciones de adquisición PRE/POST no coinciden; la comparación requiere cautela.')
        observations.append('Aplicable si POST corresponde a una prueba tras broncodilatador con protocolo adecuado; no establece por sí sola asma ni EPOC.')
    elif phases:
        lines+=['','Respuesta broncodilatadora no evaluada: falta una fase '+('POST' if 'pre' in phases else 'PRE')+' incluida.']
    lines+=generate_sections(patient,session,respiratory_records,respiratory_reference_provider,
                             limitations=observations)
    lines+=['','LIMITACIONES Y OBSERVACIONES',*observations,'',reference_note,
            'Texto orientativo generado por reglas locales. Las comprobaciones automáticas no sustituyen la revisión visual ni acreditan calidad ATS/ERS.',
            'Criterios: ERS/ATS 2022 (interpretación), ATS/ERS 2019 (VC) y ATS/ERS 2005 (MVV). '+VERSION+'.']
    return '\n'.join(lines)
