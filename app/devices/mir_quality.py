"""Observed MiniSpir II 1.9 / Winspiro 7.4.1 QStandard=1 feedback.

Native evaluator 0x2626270, legacy branch 0x26268ea; message IDs 9..12.
This translates device flags into prompts, not clinical artifact detection or
an ATS/ERS grade. Patient acquisition remains a validation build.
"""
from copy import deepcopy
from datetime import date, datetime
import math

PROFILE = 'mir-minispir-ii-19-winspiro-qstandard1-v1'
LABELS = (
    'Repetí la maniobra e iniciá más rápido',
    'Repetí la maniobra sin toser',
    'Espirá durante más tiempo',
    'Expulsá todo el aire',
)


# Función: Crea estados de aceptabilidad/usabilidad desconocidos: los avisos nativos no equivalen a
#     una clasificación clínica.
# Parámetros:
#   Sin parámetros.
# Devuelve: Dict independiente para fvc y fev1 con el motivo de incertidumbre.
def parameter_status():
    return {key: {'acceptability': 'unknown', 'usability': 'unknown',
                  'reason': 'Los avisos MIR observados no establecen aceptabilidad ATS/ERS por parámetro'}
            for key in ('fvc', 'fev1')}


# Función: Interpreta solo la familia legacy/QStandard=1 observada de banderas de calidad, usando
#     edad para sus umbrales.
# Parámetros:
#   word: Palabra BE16 de calidad nativa A2, índice 5.
#   age: Edad en años, admite fracciones; debe pertenecer al dominio de la ecuación.
# Devuelve: Dict de avisos y comprobaciones; perfil o edad no reconocidos dejan status=unknown,
#     nunca un grado inventado.
def evaluate(word, age):
    """Decode only the observed 16-bit legacy-1 family; unknown stays unknown."""
    if type(word) is not int or not 0 <= word <= 65535:
        raise ValueError('La calidad MIR requiere una palabra BE16')
    result = dict(profile=PROFILE, source='device-a2-word5', raw_word=word,
                  record_quality=format(word, '016b'), status='unknown', warnings=[],
                  clinical_grade=None, parameters=parameter_status())
    # These family flags select the legacy-1 path for the supported C2 device.
    # Other families/standards have different native rules and are not guessed.
    if word & 0x3000 != 0x3000:
        result['reason'] = 'Perfil de banderas MIR no reconocido'
        return result
    if type(age) not in (int, float) or not math.isfinite(age) or age < 0:
        result['reason'] = 'Falta edad válida para completar los avisos MIR'
        return result
    # Mid(RecordQuality,9/10/11/12/13/5/1,1), with VB one-based positions.
    # A clean start requires BOTH positions 9 and 10 to be set.
    flags = [word & 0xc0 != 0xc0, not bool(word & 0x20),
             not bool(word & (0x810 if age >= 14 else 0x8800)),
             not bool(word & 0x8)]
    result.update(qstandard=1, age_years=age, quality_code=''.join('Y' if f else 'N' for f in flags),
                  status='review' if any(flags) else 'no_warnings',
                  warnings=[label for flag, label in zip(flags, LABELS) if flag],
                  clinical_grade=None,
                  checks=dict(zip(('start', 'cough', 'expiration_duration', 'expiration_complete'),
                                  ('review' if flag else 'no_device_warning' for flag in flags))))
    return result


# Función: Reconstruye avisos desde A2 original y combina la revisión del operador; no confía en las
#     banderas editadas en caché.
# Parámetros:
#   params: Dict de resultados MIR que puede contener avisos/revisión previos.
#   age: Edad en años o None; sin edad no completa los avisos dependientes de ella.
# Devuelve: Copia enriquecida si el perfil es MIR; el params original si no corresponde.
def annotate(params, age=None):
    """Rebuild feedback from original A2, never trust edited cached flags."""
    mir = params.get('mir') or {}
    device = params.get('device') or {}
    if mir.get('profile') != 'minispir-ii-1.9-observed' or device.get('driver_id') != 'mir-minispir-ii':
        return params
    result = deepcopy(params)
    try:
        a2 = bytes.fromhex(mir['a2']['raw_hex'])
        if len(a2) != 120:
            raise ValueError('A2 debe tener 120 bytes')
        quality = evaluate(int.from_bytes(a2[10:12], 'big'), age)
    except (KeyError, TypeError, ValueError):
        quality = dict(profile=PROFILE, status='unknown', warnings=[],
                       clinical_grade=None, parameters=parameter_status(),
                       reason='No hay un bloque A2 válido para leer la calidad MIR')
    from .mir_review import parameters
    try:
        quality['parameters'] = parameters(result)
    except ValueError:
        quality['review_error'] = 'Revisión del operador inválida; volver a revisar los datos originales'
    result['mir_quality'] = quality
    return result


# Función: Calcula edad cumplida en la fecha del estudio y reconstruye los avisos MIR para ese
#     contexto.
# Parámetros:
#   params: Dict de resultados MIR que puede contener avisos/revisión previos.
#   patient: Registro del paciente (mapping/Row): identificación, sexo, nacimiento y etnia.
#   session: Registro del estudio (mapping/Row): fecha, antropometría, notas y procedencia.
# Devuelve: Dict devuelto por annotate; edad desconocida si las fechas no se pueden interpretar.
def annotate_for_study(params, patient, session):
    try:
        born = date.fromisoformat(patient['birth_date'])
        on = datetime.fromisoformat(session['created_at']).date()
        age = on.year-born.year-((on.month, on.day) < (born.month, born.day))
    except (KeyError, TypeError, ValueError):
        age = None
    return annotate(params, age)


# Función: Formatea BEV y avisos nativos del perfil observado, diferenciando ausencia de avisos de
#     ausencia de información.
# Parámetros:
#   params: Dict de resultados MIR que puede contener avisos/revisión previos.
# Devuelve: Texto legible o cadena vacía si no corresponde al perfil.
def text(params):
    quality = params.get('mir_quality') or {}
    if quality.get('profile') != PROFILE:
        return ''
    bev = params.get('bev')
    prefix = f'Volumen extrapolado (BEV): {bev*1000:.0f} mL · ' if type(bev) in (int,float) and math.isfinite(bev) and bev >= 0 else ''
    if quality.get('status') == 'unknown':
        return prefix + 'Avisos MIR no disponibles: '+quality.get('reason', 'datos insuficientes')
    warnings = quality.get('warnings') or []
    return prefix + 'Avisos MIR · '+('; '.join(warnings) if warnings else 'Sin avisos del perfil observado')
