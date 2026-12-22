"""FVC presentation curves, independent of saved clinical results and raw acquisition."""
import base64
import math
import json
import logging
from app.number_format import format_percent
from app.devices.mir_messages import display_notice
from copy import deepcopy
from app.breeze_cow import CowFormatError
from app.breeze_source import decode_source_blob


def flow_volume_curve(processing):
    """Alinea el volumen de la curva CPFS al inicio de la espiración FVC.

    processing contiene las curvas, el índice de inicio y el origen del estudio.
    Devuelve los puntos (tiempo, volumen, flujo) para dibujar. En registros CPFS
    compatibles desplaza el volumen de cada punto y conserva su tiempo y flujo.
    Las curvas importadas y de otros equipos mantienen sus coordenadas.
    """
    curve = processing.get('acq_curve') or processing.get('vol_curve') or []
    start = processing.get('inicio_idx')
    driver_id = (processing.get('device') or {}).get('driver_id')
    if (not processing.get('origin') and driver_id in (None, 'cpfs-d')
            and processing.get('acq_curve') and processing.get('vol_curve')
            and type(start) is int and 0 <= start < len(curve)):
        origin = curve[start][1]
        return [(t, v-origin, f) for t, v, f in curve]
    return curve


# Función: Obtiene proyecciones FV/VT del origen importado o driver, comprueba sus coordenadas y
#     conserva curvas guardadas como respaldo.
# Parámetros:
#   processing: Dict de procesamiento guardado con métricas, origen y curvas originales.
# Devuelve: Tupla (curva FV, curva VT) de tripletas para el widget; no modifica datos de origen ni
#     métricas.
def display_curves(processing):
    """Ask the device for pure display projections; preserve saved source data.

    The generic chart API uses triples. Unused coordinates are zero only in
    these projections, never in raw samples or metric/quality calculations.
    """
    if processing.get('origin')=='winspiro':
        drawing=processing.get('winspiro_drawing') or {}
        fv,vt=drawing.get('flow_volume',[]),drawing.get('volume_time',[])
        if any(not isinstance(points,list) or len(points)>1000000 or any(
                not isinstance(p,list) or len(p)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in p)
                for p in points) for points in (fv,vt)):
            return [],[]
        if any(b[0]<a[0] for a,b in zip(vt,vt[1:])):return [],[]
        return [[0.,v,f] for v,f in fv],[[t,v,0.] for t,v in vt]
    fallback = (flow_volume_curve(processing), volume_time_curve(processing))
    driver_id = (processing.get('device') or {}).get('driver_id')
    if driver_id in ('mir-minispir-ii', 'mir-spirobank-ii') and ((processing.get('device') or {}).get('validation') == 'patient-validation' or
                                        (processing.get('mir') or {}).get('curve_status') == 'unavailable'):
        # Keep raw acquisition in storage, but do not present it as a final
        # patient curve if its validated-profile projection is unavailable.
        fallback = ([], [])
    if not driver_id or processing.get('origin') == 'breeze':
        return fallback
    from app.devices import create_driver, DisplayCurves
    try:
        projected = create_driver(driver_id).render_saved_curves(deepcopy(processing))
    except Exception:
        # Presentation is optional: a missing dependency or a failing plugin
        # must not prevent reading its previously stored study.
        logging.getLogger(__name__).debug('Proyección no disponible para %s', driver_id, exc_info=True)
        return fallback
    if not isinstance(projected, DisplayCurves):
        return fallback
    for points in (projected.flow_volume, projected.volume_time):
        if (not isinstance(points, (list, tuple)) or not 0 < len(points) <= 1000000
                or any(not isinstance(point, (list, tuple)) or len(point) != 2 or any(type(v) not in (int, float)
                            or not math.isfinite(v) for v in point) for point in points)):
            return fallback
    if any(b[0] < a[0] for a, b in zip(projected.volume_time, projected.volume_time[1:])):
        return fallback
    return ([[0., volume, flow] for volume, flow in projected.flow_volume],
            [[time, volume, 0.] for time, volume in projected.volume_time])


# Función: Recopila de las maniobras incluidas los límites y la trazabilidad declarados por el
#     controlador.
# Parámetros:
#   records: Filas de maniobras/mediciones que incluyen estado de selección y procedencia.
#   patient: Ficha opcional usada para enriquecer avisos del equipo.
#   session: Estudio opcional que aporta la fecha para los avisos MIR.
# Devuelve: Lista de avisos únicos para el contexto de presentación/informe.
def validation_notices(records, patient=None, session=None):
    """Collect driver-declared limitations and provenance from saved maneuvers."""
    notices = []
    for record in records:
        if record['review_status'] != 'accepted':
            continue
        params = json.loads(record['processing_json'] or '{}')
        notice = display_notice(params.get('validation_notice'))
        if notice and notice not in notices:
            notices.append(notice)
        driver = (params.get('device') or {}).get('driver_id')
        if driver == 'mir-minispir-ii':
            from app.devices.mir_quality import text, annotate_for_study
            if patient is not None and session is not None:
                params = annotate_for_study(params, patient, session)
            feedback = text(params)
            if feedback and feedback not in notices:
                notices.append(feedback)
        if driver in ('mir-minispir-ii', 'mir-spirobank-ii'):
            conditions = (params.get('mir') or {}).get('measurement_conditions')
            if isinstance(conditions, dict) and isinstance(conditions.get('identity'), dict) and all(
                    key in conditions for key in ('read_at_utc', 'expiration_pct', 'inspiration_pct')):
                identity = conditions['identity']
                if (not all(key in identity for key in ('serial', 'firmware')) or
                        any(type(conditions[key]) not in (int, float) or not math.isfinite(conditions[key])
                            for key in ('expiration_pct', 'inspiration_pct'))):
                    continue
                trace = (f"MIR serie {identity['serial']} · firmware {identity['firmware']} · "
                         f"lectura {conditions['read_at_utc']} · "
                         f"correcciones esp {format_percent(conditions['expiration_pct'],signed=True)} %, "
                         f"ins {format_percent(conditions['inspiration_pct'],signed=True)} % · "
                         'BTPS del equipo; sin reaplicación en NeumoFlow')
                if trace not in notices:
                    notices.append(trace)
    return notices


# Función: Extrae avisos de validación solo de mediciones respiratorias incluidas y elimina
#     duplicados.
# Parámetros:
#   records: Filas de maniobras/mediciones que incluyen estado de selección y procedencia.
# Devuelve: Lista de textos únicos.
def respiratory_validation_notices(records):
    return list(dict.fromkeys(display_notice(record['result']['validation_notice']) for record in records
                             if record['included'] and record['result'].get('validation_notice')))


# Función: Presenta la rama espiratoria guardada restaurando su origen exportado; traduce puntos sin
#     reintegrar ni recalcular métricas/T0.
# Parámetros:
#   processing: Dict de procesamiento guardado con métricas, origen y curvas originales.
# Devuelve: Lista (tiempo relativo s, volumen relativo L, flujo original); [] si no hay coordenadas
#     válidas.
def volume_time_curve(processing):
    """Use the saved expiratory branch and restore its exported display origin.

    This translates stored points, without recalculating an ATS time zero. It
    never integrates signals or recalculates FVC, FEV1, duration, BEV or BTPS.
    Imported source/acquisition blobs remain untouched, including on old studies.
    """
    if processing.get('origin')=='breeze':
        encoded=(processing.get('original_curves') or {}).get('FVLExpiratorySourceData')
        if not isinstance(encoded,str) or len(encoded)>2_000_000:return []
        try:points=decode_source_blob(base64.b64decode(encoded,validate=True)).fvl_points()
        except (ValueError,TypeError,CowFormatError):return []
    else:
        points=processing.get('vol_curve') or processing.get('acq_curve') or []
    if not points:return []
    if any(not isinstance(point,(list,tuple)) or len(point)!=3 or
           any(type(value) not in (int,float) or not math.isfinite(value) for value in point) for point in points):return []
    if any(a[0]>b[0] for a,b in zip(points,points[1:])):return []
    t0,v0,_=points[0]
    if processing.get('origin')=='breeze':
        metadata=processing.get('original_results') or {}
        duration=metadata.get('ExpTime');time_to_peak=metadata.get('ToFEFMax')
        valid=lambda value:type(value) in (int,float) and math.isfinite(value)
        if valid(duration) and valid(time_to_peak) and 0<=time_to_peak<=duration and duration>0:
            peak=max(points,key=lambda point:point[2])
            from_end=points[-1][0]-duration
            from_peak=peak[0]-time_to_peak
            # Both original timings must agree to the source time-channel resolution (1/200 s).
            if points[0][0]<=from_end<=points[-1][0] and abs(from_end-from_peak)<=.005+1e-8:
                t0=from_end
    # Clip the comparison at display t=0, linearly interpolating its existing segment.
    visible=[point for point in points if point[0]>=t0]
    if visible and visible[0][0]>t0:
        before=next((point for point in reversed(points) if point[0]<t0),None)
        if before:
            after=visible[0];ratio=(t0-before[0])/(after[0]-before[0])
            visible.insert(0,(t0,before[1]+ratio*(after[1]-before[1]),before[2]+ratio*(after[2]-before[2])))
    return [[t-t0,v-v0,flow] for t,v,flow in visible]
