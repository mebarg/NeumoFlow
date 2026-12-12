"""NeumoFlow file profile: HL7 v2.5.1 ORU^R01, UTF-8, LOINC/UCUM.

Numeric data comes from the same selectors as the summary, never display text.
This is an interchange report, not a lossless study backup or a network sender.
"""
from datetime import datetime
from decimal import Decimal
import json
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from app import __version__, db
from app.history import fvc_summary
from app.reference_values import gli2012_for_maneuver, respiratory_references
from app.reference_policy import reference_description
from app.report_metadata import equipment_label
from app.respiratory_measurements import summary as respiratory_summary
from app.hl7_codes import loinc_code, NAMES


METRICS = {
    'fvc': ('FVC', 'L', 'FVC'), 'fev1': ('FEV1', 'L', 'FVC'),
    'fev1_fvc': ('FEV1/FVC', '%', 'FVC'), 'fef2575': ('FEF 25-75', 'L/s', 'FVC'),
    'pef': ('PEF', 'L/s', 'FVC'), 'svc': ('SVC', 'L', 'SVC'),
    'ic': ('IC', 'L', 'SVC'), 'erv': ('ERV', 'L', 'SVC'),
    'vt': ('VT', 'L', 'SVC'), 'evc': ('EVC', 'L', 'SVC'), 'ivc': ('IVC', 'L', 'SVC'),
    've': ('VE', 'L/min', 'SVC'), 'respiratory_rate': ('FR', '{breaths}/min', 'SVC'),
    'ti': ('TI', 's', 'SVC'), 'te': ('TE', 's', 'SVC'),
    'vt_ti': ('VT/TI', 'L/s', 'SVC'), 'ti_ttot': ('TI/Ttot', '1', 'SVC'),
    'mvv': ('MVV', 'L/min', 'MVV'), 'frequency': ('FR', '{breaths}/min', 'MVV'),
}


# Función: Escapa cada componente textual HL7 por separado para impedir que sus separadores creen
#     campos o segmentos adicionales.
# Parámetros:
#   value: Dato que se codifica; el contrato de cada conversor determina el tipo permitido.
# Devuelve: Texto con escapes HL7; None se convierte en cadena vacía y controles en espacios.
def escape(value):
    """Escape each component independently, preventing injected fields/segments."""
    replacements = {'\\': '\\E\\', '|': '\\F\\', '^': '\\S\\',
                    '~': '\\R\\', '&': '\\T\\'}
    return ''.join(replacements.get(c, c if ord(c) >= 32 else ' ')
                   for c in str(value if value is not None else ''))


# Función: Convierte una fecha ISO/datetime a DTM HL7, conserva zona si existe y limita la fracción
#     de segundo a cuatro decimales.
# Parámetros:
#   value: datetime o cadena ISO; no inventa zona para fechas históricas sin ella.
# Devuelve: Cadena DTM; propaga ValueError para una fecha ISO inválida.
def timestamp(value):
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    text = dt.strftime('%Y%m%d%H%M%S')
    if dt.microsecond:
        # HL7 v2 DTM supports up to four decimal places, not Python's six.
        fraction = f'{dt.microsecond:06d}'[:4].rstrip('0')
        if fraction:
            text += '.' + fraction
    return text + (dt.strftime('%z') if dt.utcoffset() is not None else '')


# Función: Codifica un número finito como decimal de punto fijo, evitando notación exponencial y
#     booleanos.
# Parámetros:
#   value: Dato que se codifica; el contrato de cada conversor determina el tipo permitido.
# Devuelve: Cadena numérica HL7 NM o None para datos no numéricos/no finitos.
def numeric(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return format(Decimal(str(value)), 'f')


# Función: Ensambla un segmento HL7 de campos ya codificados sin omitir los huecos de numeración.
# Parámetros:
#   name: Nombre de segmento, por ejemplo PID u OBX; MSH se trata aparte.
#   fields: Dict de índice de campo (desde 1) a texto ya escapado/codificado.
# Devuelve: Texto del segmento, sin CR final.
def segment(name, fields):
    end = max(fields, default=0)
    return name + '|' + '|'.join(fields.get(i, '') for i in range(1, end+1))


# Función: Construye CE con LOINC como código principal y el identificador propio como alternativa;
#     conserva solo el local si no hay equivalencia.
# Parámetros:
#   local_code: Clave local cuya correspondencia exacta se consulta en hl7_codes.
#   label: Descripción legible de la observación, usada también como nombre local alternativo.
#   phase: Fase del estudio: pre o post.
# Devuelve: Cadena CE separada por ^.
def coded_identifier(local_code, label, phase=None):
    """CE: primary LOINC plus the original local identifier as alternate."""
    local = escape(local_code)+'^'+escape(label)+'^99NEUMOFLOW'
    code = loinc_code(local_code,phase)
    return code+'^'+escape(NAMES[code])+'^LN^'+local if code else local


# Función: Construye un ORU_R01 preliminar usando los mismos mejores valores del sumario; añade
#     referencias y texto sin acceder a la red.
# Parámetros:
#   patient: Registro del paciente (mapping/Row): identificación, sexo, nacimiento y etnia.
#   session: Registro del estudio (mapping/Row): fecha, antropometría, notas y procedencia.
#   maneuvers: Maniobras FVC del estudio; selecciona solo review_status=accepted.
#   respiratory: Mediciones SVC/MVV con indicador included y dict result.
#   now: datetime de exportación opcional; None utiliza hora local con zona.
#   message_id: ID opcional del mensaje, de hasta 20 caracteres; None genera uno nuevo.
# Devuelve: Mensaje HL7 UTF-8 representado como str, con segmentos CR; ValueError sin resultados
#     incluidos.
def build_message(patient, session, maneuvers, respiratory, *, now=None, message_id=None):
    patient, session = dict(patient), dict(session)
    study_time = timestamp(session['created_at'])
    study_uid = str(session.get('transfer_uid') or session['id'])
    patient_uid = str(patient.get('transfer_uid') or patient['id'])
    message_id = message_id or uuid4().hex[:20]
    if len(message_id)>20:
        raise ValueError('El identificador del mensaje HL7 supera los 20 caracteres.')
    now = now or datetime.now().astimezone()
    # MSH is special: MSH-1 is the delimiter, so positions start at MSH-2.
    msh = ['MSH', '^~\\&', 'NeumoFlow', '', '', '', timestamp(now), '',
           'ORU^R01^ORU_R01', escape(message_id), 'P', '2.5.1', '', '', '', '', '', 'UNICODE UTF-8']
    lines = ['|'.join(msh)]
    lines.append(segment('SFT', {1:'NeumoFlow', 2:escape(__version__),
                               3:'NeumoFlow', 4:escape(__version__)}))
    identifiers = escape(patient_uid)+'^^^NeumoFlow^PI'
    if patient.get('dni'):
        identifiers += '~'+escape(patient['dni'])+'^^^NeumoFlow^NI'
    birth = ''
    if patient.get('birth_date'):
        birth = datetime.fromisoformat(patient['birth_date']).strftime('%Y%m%d')
    lines.append(segment('PID', {1:'1', 3:identifiers,
        5:escape(patient.get('last_name'))+'^'+escape(patient.get('first_name')),
        7:birth, 8:patient.get('sex') if patient.get('sex') in ('M','F') else 'U'}))
    # No finalization workflow exists: export results as preliminary, not signed/final.
    lines.append(segment('OBR', {1:'1', 3:escape(study_uid)+'^NeumoFlow',
        4:coded_identifier('RESPIRATORY','Estudio funcional respiratorio'), 7:study_time,
        22:timestamp(now), 25:'P'}))

    # Función: Añade un OBX numerado al mensaje en construcción y omite mediciones numéricas
    #     inválidas.
    # Parámetros:
    #   code: Identificador local de observación.
    #   label: Descripción legible local.
    #   value: Número para NM o texto para tipos ST/TX.
    #   unit: Unidad UCUM o cadena vacía para texto.
    #   sub_id: Identificador de grupo/fase o número de línea del informe.
    #   value_type: Tipo HL7 del valor: NM, ST o TX.
    #   flag: Indicador de anormalidad; L señala valor inferior al LIN.
    #   phase: Fase del estudio: pre o post.
    # Devuelve: None; modifica la lista de segmentos del cierre.
    def observation(code, label, value, unit='', sub_id='', value_type='NM', flag='', phase=None):
        if value_type == 'NM':
            value = numeric(value)
            if value is None:
                return
        else:
            value = escape(value)
        index = sum(line.startswith('OBX|') for line in lines)+1
        lines.append(segment('OBX', {1:str(index), 2:value_type,
            3:coded_identifier(code,label,phase), 4:escape(sub_id),
            5:value, 6:(escape(unit)+'^'+escape(unit)+'^UCUM') if unit else '',
            8:flag, 11:'P', 14:study_time}))

    accepted = [m for m in maneuvers if m['review_status'] == 'accepted']
    extra = respiratory_summary(respiratory)
    result_count = 0
    for phase in ('pre', 'post'):
        selected = [m for m in accepted if m['phase'] == phase]
        values = fvc_summary(selected)
        values.update({key:extra.get((phase,key)) for key in METRICS if METRICS[key][2]!='FVC'})
        refs = gli2012_for_maneuver(patient, session, values) or {}
        refs.update(respiratory_references(patient, session, values))
        for key, (label, unit, kind) in METRICS.items():
            value = values.get(key)
            if numeric(value) is None:
                continue
            result_count += 1
            factor = 100 if key == 'fev1_fvc' else 1
            sub_id = kind+'.'+phase.upper()
            ref = refs.get(key) or {}
            lln = ref.get('lln')
            flag = 'L' if numeric(lln) is not None and value < lln else ''
            observation(key.upper(), label, value*factor, unit, sub_id, flag=flag, phase=phase)
            for suffix, title, ref_key, ref_unit, scale in (
                    ('PRED', 'predicho', 'predicted', unit, factor),
                    ('PCT', '% del predicho', 'percent', '%', 1),
                    ('LLN', 'límite inferior normal', 'lln', unit, factor),
                    ('Z', 'z-score', 'zscore', '1', 1)):
                ref_value = ref.get(ref_key)
                # The summary does not express the ratio as percent of predicted.
                if numeric(ref_value) is not None and not (key=='fev1_fvc' and suffix=='PCT'):
                    observation(key.upper()+'.'+suffix, label+' '+title,
                                ref_value*scale, ref_unit, sub_id, phase=phase)
    if not result_count:
        raise ValueError('El estudio no tiene resultados incluidos para exportar.')
    for code, label, value, unit in (('HEIGHT','Altura',session.get('height_cm'),'cm'),
                                   ('WEIGHT','Peso',session.get('weight_kg'),'kg')):
        observation(code,label,value,unit,'PATIENT')
    results = [json.loads(m['processing_json'] or '{}') for m in accepted]
    results += [r['result'] for r in respiratory if r['included']]
    observation('EQUIPMENT','Equipo',equipment_label(results),value_type='ST')
    observation('SOFTWARE','Versión NeumoFlow',__version__,value_type='ST')
    description = reference_description(session)
    if description:
        observation('REFERENCES','Referencias',description,value_type='TX')
    notes = session.get('notes') or ''
    if notes:
        for index,line in enumerate(notes.replace('\r\n','\n').replace('\r','\n').split('\n'),1):
            observation('REPORT','Informe',line or ' ',sub_id=str(index),value_type='TX')
    return '\r'.join(lines)+'\r'


# Función: Lee un estudio local, genera su HL7 y lo escribe mediante archivo temporal y reemplazo
#     atómico.
# Parámetros:
#   path: Ruta del archivo que se lee o escribe; se acepta str o Path según el llamador.
#   session_id: Identificador entero del estudio en SQLite.
# Devuelve: Path del archivo de destino; propaga errores de validación o escritura. No incluye
#     muestras de curvas.
def export_study(path, session_id):
    session = db.get_session(session_id)
    if session is None:
        raise ValueError('No se encontró el estudio.')
    patient = db.get_patient(session['patient_id'])
    message = build_message(patient, session, db.list_maneuvers_for_session(session_id),
                            db.list_respiratory_measurements(session_id))
    target = Path(path)
    temporary = None
    try:
        with NamedTemporaryFile(dir=target.parent, prefix='.hl7-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(message.encode('utf-8'))
        os.replace(temporary,target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return target
