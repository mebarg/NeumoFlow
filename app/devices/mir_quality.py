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


def parameter_status():
    return {key: {'acceptability': 'unknown', 'usability': 'unknown',
                  'reason': 'Los avisos MIR observados no establecen aceptabilidad ATS/ERS por parámetro'}
            for key in ('fvc', 'fev1')}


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


def annotate_for_study(params, patient, session):
    try:
        born = date.fromisoformat(patient['birth_date'])
        on = datetime.fromisoformat(session['created_at']).date()
        age = on.year-born.year-((on.month, on.day) < (born.month, born.day))
    except (KeyError, TypeError, ValueError):
        age = None
    return annotate(params, age)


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
