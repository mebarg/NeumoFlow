"""Provisional FVC quality checks and explicit operator review, not ATS grading.

Artifact rules are engineering heuristics. A flag is a suspicion, not a diagnosis.
Timing is relative to the saved back-extrapolated T0; raw curves are never changed.
"""
from copy import deepcopy
from app.devices.mir_messages import display_notice
import json
import math

VERSION = 1
LABELS = {'cough': 'tos', 'glottic': 'cierre glótico', 'interruption': 'interrupción'}
STATES = {'clear': 'Sin alertas automáticas', 'review': 'Revisar',
          'unusable': 'No utilizable', 'unknown': 'Sin evaluación separada'}


# Función: Comprueba si una medición histórica nativa o un controlador declara el perfil de calidad
#     automático CPFS de 100 Hz.
# Parámetros:
#   params: Dict de procesamiento FVC con curva, T0, límites y anotaciones de calidad.
# Devuelve: Bool; no habilita reglas CPFS para drivers que no declaran compatibilidad.
def compatible_native_quality(params):
    device = params.get('device') or {}
    # Historical native records retain their existing policy. New controllers
    # explicitly opt in only after validating this quality profile and clock.
    return not device or device.get('quality_profile') == 'neumoflow-fvc-100hz-v1'


# Función: Recupera el dict de procesamiento desde una fila o payload ya deserializado, tolerando
#     JSON inválido sin inventar datos.
# Parámetros:
#   record: Fila SQLite o mapping de maniobra, con processing_json o datos ya deserializados.
# Devuelve: Dict de resultados o {} cuando no se puede interpretar.
def processing(record):
    data = dict(record)
    value = data.get('processing_json')
    if value is not None:
        try:
            data = json.loads(value or '{}')
        except (ValueError, TypeError):
            return {}
    return data if isinstance(data, dict) else {}


# Función: Traduce clase y decisión de un artefacto a un aviso legible, distinguiendo candidato,
#     confirmado y descartado.
# Parámetros:
#   event: Dict de evento detectado con kind, tiempos y decisión del operador.
# Devuelve: Texto del evento de tos, cierre glótico u otro artefacto.
def event_label(event):
    noun = LABELS.get(event.get('kind'), 'artefacto')
    state = event.get('decision', 'pending')
    if state == 'confirmed':
        return noun.capitalize() + ' confirmada por operador' if event.get('kind') != 'glottic' else 'Cierre glótico confirmado por operador'
    if state == 'dismissed':
        return noun.capitalize() + ' descartada por operador' if event.get('kind') != 'glottic' else 'Cierre glótico descartado por operador'
    return 'Posible ' + noun


# Función: Busca candidatos de tos/cierre/interrupción en la curva espiratoria, excluyendo reposo
#     final y asignando tiempos relativos a T0.
# Parámetros:
#   params: Dict de procesamiento FVC con curva, T0, límites y anotaciones de calidad.
# Devuelve: Lista ordenada de eventos con ID estable dentro de la evaluación y decision=pending; []
#     sin señal suficiente.
def detect_events(params):
    curve = params.get('vol_curve') or []
    if len(curve) < 3:
        return []
    dt = curve[1][0] - curve[0][0]
    if not math.isfinite(dt) or dt <= 0:
        return []
    # Exclude trailing rest: stopping normally must not itself imply glottic closure.
    last = max((i for i, point in enumerate(curve) if point[2] > 0), default=0)
    points = curve[1:last+1]
    if not points:
        return []
    flows = [p[2] for p in points]
    peak = max(flows)
    short = max(1, round(.15/dt))
    persistent = max(1, round(.30/dt))
    drop = max(.50, peak*.20)
    near_zero = max(.10, peak*.05)
    t_zero = params.get('t_zero', 0.)
    events = []

    # Función: Acota un intervalo de candidato y fusiona eventos cercanos de la misma clase en la
    #     lista del cierre.
    # Parámetros:
    #   kind: Clase del artefacto candidato.
    #   start: Índice inicial de la curva de puntos analizada.
    #   end: Índice final, limitado al último punto disponible.
    # Devuelve: None; actualiza events.
    def add(kind, start, end):
        start = max(0, start)
        end = min(len(points)-1, end)
        lo = max(0., points[start][0]-dt)
        hi = points[end][0]
        previous = next((e for e in reversed(events) if e['kind'] == kind), None)
        if previous and lo <= previous['end']+.15:
            previous['end'] = max(previous['end'], hi)
            previous['end_t0'] = previous['end']-t_zero
            return
        events.append(dict(kind=kind, start=lo, end=hi, start_t0=lo-t_zero,
                           end_t0=hi-t_zero, decision='pending'))

    for i in range(short, len(flows)-2*short):
        before = max(flows[i-short:i])
        low = min(flows[i:i+short])
        after = max(flows[i+short:i+2*short])
        if before-low >= drop and after-low >= drop:
            onset = next(j for j in range(i, i+short) if before-flows[j] >= drop)
            add('cough', onset, i+2*short-1)
    for i in range(short, len(flows)-persistent):
        before = max(flows[i-short:i])
        if before >= drop and before-flows[i] >= drop and max(flows[i:i+persistent]) <= near_zero:
            add('glottic', i, i+persistent-1)
    start = None
    for i, flow in enumerate(flows):
        if flow <= 0 and start is None:
            start = i
        if flow > 0 and start is not None:
            if (i-start)*dt >= .20-1e-9:
                # A glottic suspicion already describes this interval.
                lo, hi = points[start][0]-dt, points[i][0]
                if not any(e['kind']=='glottic' and e['start'] <= hi and e['end'] >= lo for e in events):
                    add('interruption', start, i-1)
            start = None
    events.sort(key=lambda e: (e['start'], e['kind']))
    for i, event in enumerate(events):
        event['id'] = f'{event["kind"]}-{i+1}'
    return events


# Función: Copia resultados nativos compatibles, detecta candidatos y compone alertas preservando
#     los errores base.
# Parámetros:
#   params: Dict de procesamiento FVC con curva, T0, límites y anotaciones de calidad.
# Devuelve: Dict enriquecido con versión y eventos; ValueError si el origen o driver no permite esta
#     evaluación.
def annotate(params):
    result = deepcopy(params)
    if result.get('origin') == 'breeze':
        raise ValueError('Se conserva la calidad original de los estudios importados de Breeze.')
    if not compatible_native_quality(result):
        raise ValueError('El controlador no declara un perfil compatible para evaluar artefactos.')
    result['quality_version'] = VERSION
    result['quality_events'] = detect_events(result)
    result['tos_detectada'] = any(e['kind']=='cough' for e in result['quality_events'])
    result['cierre_glotico'] = any(e['kind']=='glottic' for e in result['quality_events'])
    result['quality_base_errors'] = [e for e in result.get('calidad_errores', [])
        if e not in ('Tos', 'Cierre glotico', 'Espiracion interrumpida')
        and not e.startswith(('Posible tos', 'Posible cierre glótico', 'Posible interrupción'))]
    result['calidad_errores'] = errors(result)
    return result


# Función: Combina los avisos base con los eventos visibles y omite «Sin meseta» a partir de 15 s.
# Parámetros:
#   params: Dict de procesamiento FVC con curva, T0, límites y anotaciones de calidad.
# Devuelve: Lista de mensajes de calidad; no cambia los valores clínicos.
def errors(params):
    notices = visible_notices(list(params.get('quality_base_errors', [])) + [event_label(e)
        for e in params.get('quality_events', [])
        if e.get('decision') != 'dismissed' and e.get('kind') != 'interruption'])
    return [n for n in notices if n != 'Sin meseta' or not fifteen_seconds(params)]


def fifteen_seconds(params):
    """Devuelve si la duración válida en params alcanza 15 s desde el T0 extrapolado."""
    duration = params.get('duracion')
    return type(duration) in (int, float) and math.isfinite(duration) and duration >= 15.-1e-9


def visible_notices(notices):
    """Devuelve los avisos sin duplicados ni menciones de interrupción y normaliza el texto del BEV."""
    return list(dict.fromkeys('BEV elevado' if text in ('BEV alto', 'BEV elevado') else text
                             for text in notices
                             if not any(word in text.lower() for word in ('interrup', 'interrump'))))


# Función: Evalúa por separado FVC/FEV1 y delega MIR a su revisión específica; un evento confirmado
#     o temprano puede afectar parámetros distintos.
# Parámetros:
#   params: Dict de procesamiento FVC con curva, T0, límites y anotaciones de calidad.
# Devuelve: Dict por parámetro con state y reasons; unknown si no hay evaluación compatible.
def assessment(params):
    from app.devices.mir_review import is_mir, assessment as mir_assessment
    if is_mir(params):
        return mir_assessment(params)
    if (params.get('quality_version') != VERSION or params.get('origin') == 'breeze'
            or not compatible_native_quality(params)):
        return {key: dict(state='unknown', reasons=[]) for key in ('fev1', 'fvc')}
    result = {key: dict(state='clear', reasons=[]) for key in ('fev1', 'fvc')}

    # Función: Añade un motivo a los parámetros afectados sin rebajar un estado que ya sea
    #     inutilizable.
    # Parámetros:
    #   keys: Secuencia de claves fvc/fev1 a marcar.
    #   text: Motivo de la advertencia.
    #   state: Severidad review o unusable.
    # Devuelve: None; modifica el resultado local de assessment.
    def issue(keys, text, state='review'):
        for key in keys:
            result[key]['reasons'].append(text)
            if result[key]['state'] != 'unusable':
                result[key]['state'] = state

    if not params.get('inicio_aceptable', False):
        issue(('fev1', 'fvc'), 'Inicio pendiente de revisión (BEV)')
    if not params.get('fev1_tiempo_cubierto', False):
        issue(('fev1',), 'Registro sin cobertura de un segundo desde T0', 'unusable')
    if not params.get('meseta_eofe', False) and not fifteen_seconds(params):
        issue(('fvc',), 'Final sin meseta: revisar otros criterios de fin espiratorio')
    if params.get('duracion', 0.) < .5:
        issue(('fev1', 'fvc'), 'Esfuerzo menor de 0,5 s')
    for event in params.get('quality_events', []):
        decision = event.get('decision', 'pending')
        if decision == 'dismissed' or event.get('kind') == 'interruption':
            continue
        early = event['start_t0'] < 1. and event['end_t0'] > 0.
        keys = (['fev1'] if early else []) if event['kind'] == 'cough' else (['fvc', 'fev1'] if early else ['fvc'])
        issue(keys, event_label(event), 'unusable' if decision == 'confirmed' else 'review')
    return result


# Función: Considera elegible una medición solo por la decisión Incluir del operador; las alertas no
#     excluyen números silenciosamente.
# Parámetros:
#   record: Fila SQLite o mapping de maniobra, con processing_json o datos ya deserializados.
#   key: Clave de métrica solicitada; se conserva por compatibilidad y no cambia el criterio de
#     inclusión.
# Devuelve: Bool según review_status, usando accepted como respaldo si no existe el campo.
def metric_eligible(record, key):
    """Only the operator's Include checkbox excludes measured parameters.

    Quality assessment remains available for warnings and feedback, but it
    cannot silently drop a parameter from an included maneuver. Callers
    still check whether the requested numerical value exists.
    """
    return dict(record).get('review_status', 'accepted') == 'accepted'


# Función: Construye el resumen de calidad por controlador, conservando avisos originales y
#     mostrando BEV únicamente cuando está elevado, sin su valor numérico.
# Parámetros:
#   params: Dict de procesamiento FVC con curva, T0, límites y anotaciones de calidad.
# Devuelve: Texto para la tabla y sus ayudas; ausencia de avisos no certifica calidad ATS/ERS.
def quality_text(params):
    if (params.get('device') or {}).get('driver_id') == 'mir-spirobank-ii':
        if (params.get('mir') or {}).get('curve_status') == 'unavailable':
            return 'Spirobank · curva no disponible · revisar captura'
        if params['device'].get('validation') == 'bench-only':
            return 'Spirobank · prueba de banco'
        return 'En validación · revisar inicio, final y artefactos'
    if (params.get('device') or {}).get('driver_id') == 'mir-minispir-ii':
        from app.devices.mir_quality import text
        from app.devices.mir_messages import measurement_notice
        mir_text = text(params)
        notice=measurement_notice(params.get('validation_notice',''))
        return ' · '.join(filter(None,(mir_text,notice))) or 'Calidad del equipo · revisar la curva'
    if params.get('validation_notice'):
        return display_notice(params['validation_notice'])
    if not compatible_native_quality(params):
        return 'Calidad del controlador · sin evaluación automática de NeumoFlow'
    notices = errors(params) if params.get('quality_version') == VERSION else params.get('calidad_errores', [])
    notices = visible_notices(notices)
    if fifteen_seconds(params):
        notices = [n for n in notices if n != 'Sin meseta']
    return ' · '.join(notices) if notices else 'Sin alertas registradas'


# Función: Copia la evaluación y aplica una decisión por cada evento, preservando historial y
#     recalculando solo mensajes de calidad.
# Parámetros:
#   params: Dict de procesamiento FVC con curva, T0, límites y anotaciones de calidad.
#   decisions: Mapping ID de evento→pending, confirmed o dismissed.
#   reviewed_at: Fecha/hora ISO de la revisión que se añade al historial.
# Devuelve: Nuevo dict de procesamiento; ValueError para versión/origen/decisiones incompatibles.
def apply_decisions(params, decisions, reviewed_at):
    result = deepcopy(params)
    if result.get('origin') == 'breeze' or result.get('quality_version') != VERSION:
        raise ValueError('Esta maniobra no tiene evaluación de artefactos revisable.')
    events = {e['id']: e for e in result.get('quality_events', [])}
    if set(decisions) != set(events) or any(d not in ('pending','confirmed','dismissed') for d in decisions.values()):
        raise ValueError('Decisiones de calidad inválidas.')
    before = {key: e.get('decision', 'pending') for key, e in events.items()}
    for key, decision in decisions.items():
        events[key]['decision'] = decision
    result.setdefault('quality_reviews', []).append(dict(at=reviewed_at, before=before, after=dict(decisions)))
    result['calidad_errores'] = errors(result)
    return result


# Función: Proyecta los eventos no descartados a la curva de adquisición o espiratoria para
#     resaltarlos en pantalla.
# Parámetros:
#   params: Dict de procesamiento FVC con curva, T0, límites y anotaciones de calidad.
#   acquisition: Bool; True desplaza eventos al reloj de acq_curve, False usa vol_curve.
# Devuelve: Lista de dicts points/label/confirmed; [] sin perfil compatible.
def plot_regions(params, acquisition=False):
    if params.get('quality_version') != VERSION or not compatible_native_quality(params):
        return []
    curve = (params.get('acq_curve') if acquisition else params.get('vol_curve')) or params.get('vol_curve') or []
    if acquisition:
        from app.fvc_display import flow_volume_curve
        curve = flow_volume_curve(params)
    offset = params.get('inicio_idx', 0)*.01 if acquisition and params.get('acq_curve') else 0.
    regions = []
    for event in params.get('quality_events', []):
        if event.get('decision') == 'dismissed' or event.get('kind') == 'interruption':
            continue
        points = [p for p in curve if event['start']+offset <= p[0] <= event['end']+offset]
        if points:
            regions.append(dict(points=points, label=event_label(event)+f" ({event['start_t0']:.2f} s desde T0)",
                                confirmed=event.get('decision') == 'confirmed'))
    return regions


# Función: Valida versión, límites temporales, IDs, decisiones y estructura del historial antes de
#     conservar una evaluación importada/revisada.
# Parámetros:
#   params: Dict de procesamiento FVC con curva, T0, límites y anotaciones de calidad.
# Devuelve: None; ValueError si los metadatos no son coherentes con la curva/T0.
def validate_quality(params):
    if type(params.get('quality_version')) is not int or params['quality_version'] != VERSION:
        raise ValueError('Versión de evaluación de calidad no compatible.')
    events = params.get('quality_events')
    if not isinstance(events, list) or len(events) > 1000:
        raise ValueError('Lista de eventos de calidad inválida.')
    ids = set()
    t0 = params.get('t_zero', 0.)
    if type(t0) not in (int, float) or not math.isfinite(t0):
        raise ValueError('Tiempo cero de calidad inválido.')
    curve = params.get('vol_curve') or []
    for event in events:
        if not isinstance(event, dict) or event.get('kind') not in LABELS or event.get('decision') not in ('pending','confirmed','dismissed'):
            raise ValueError('Evento de calidad inválido.')
        key = event.get('id')
        if not isinstance(key, str) or not key or key in ids:
            raise ValueError('Identificador de evento de calidad inválido.')
        ids.add(key)
        for name in ('start', 'end', 'start_t0', 'end_t0'):
            value = event.get(name)
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError('Tiempo de evento inválido.')
        if event['start'] < 0 or event['end'] < event['start'] or event['end_t0'] < event['start_t0']:
            raise ValueError('Intervalo de evento inválido.')
        if curve and event['end'] > curve[-1][0]+1e-6:
            raise ValueError('Evento fuera de la curva guardada.')
        if abs(event['start_t0']-(event['start']-t0)) > 1e-6 or abs(event['end_t0']-(event['end']-t0)) > 1e-6:
            raise ValueError('El intervalo de calidad no coincide con el tiempo cero.')
    if not isinstance(params.get('quality_base_errors', []), list) or any(not isinstance(e, str) for e in params.get('quality_base_errors', [])):
        raise ValueError('Alertas base de calidad inválidas.')

    reviews = params.get('quality_reviews', [])
    if not isinstance(reviews, list) or any(not isinstance(review, dict) for review in reviews):
        raise ValueError('Historial de revisiones de calidad inválido.')
