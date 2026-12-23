"""Pure codec for the MiniSpir II / firmware 1.9 profile observed in captures.

No USB I/O, CPFS signal processing or environmental correction. Final metrics
come from A2; A3 curves remain provisional and do not replace them.
See tests/fixtures/mir_minispir_ii_19.json for source hashes and frame references.
"""
import hashlib
import math
from .mir_drawing import draw_curves
from .mir_messages import SYRINGE_NOTICE


PROFILE = 'minispir-ii-1.9-observed'
SPIROBANK_PROFILE = 'spirobank-ii-3.2-observed'

# A2 size and the indices of expiratory FV, inspiratory FV and VT counts.
RESULT_LAYOUTS = {PROFILE: (120, 58, 59, 56), SPIROBANK_PROFILE: (146, 71, 72, 69)}
SCALE_DIVISOR = 10000
LIMITATIONS = (
    'Perfil observado en MiniSpir II firmware 1.9; no es una especificación universal.',
    'FV y VT con escalas base sin reproducir extremos, EVol ni alineación de Winspiro.',
    'VT reconstruida mediante dV/Q: no es el reloj validado del sensor ni reproduce necesariamente FET/FEV1.',
    'Los segmentos inspiratorio y VT de A3 conservan palabras raw e índice, sin asignar unidades no confirmadas.',
    'No se aplica BTPS ni calibración CPFS adicional y no se recalculan las métricas A2.',
)
_FIELDS = (
    ('fvc', 7, 100), ('fev1', 8, 100), ('pef', 9, 100),
    ('fef75', 10, 100), ('fef2575', 11, 100), ('duracion', 12, 100),
    ('fev1_fvc', 16, 1000), ('fef25', 20, 100), ('fef50', 21, 100),
    ('bev', 22, 1000), ('fev3', 35, 100), ('fev3_fvc', 36, 1000),
)


# Spirobank 3.2 only. A2 words matched to Winspiro parameters 17–20 and
# 77–80. Ratios are fractions, like fev1_fvc. Never estimate FIVC from A3.
_SPIROBANK_INSP_FIELDS = (
    ('fivc', 23, 100), ('fiv1', 24, 100), ('fiv1_fivc', 25, 1000),
    ('pif', 26, 100), ('fif25', 45, 100), ('fif50', 46, 100),
    ('fif75', 47, 100), ('r50', 48, 1000),
)


# Función: Escala los campos A2 según el perfil e incluye los inspiratorios si el Spirobank los informó.
def _a2_metrics(words, profile):
    fields = _FIELDS
    if profile == SPIROBANK_PROFILE and words[RESULT_LAYOUTS[profile][2]] and words[23]:
        fields += _SPIROBANK_INSP_FIELDS
    return {key: words[index] / divisor for key, index, divisor in fields}


# Función: Devuelve las advertencias de interpretación específicas del perfil MIR.
def profile_limitations(profile):
    if profile == PROFILE:
        return list(LIMITATIONS)
    return ['Perfil Spirobank II New firmware 3.2 observado; FVC en validación.',
            'Cotejo limitado a dos FVC con Winspiro, una con inspiración final. Proyección preliminar.',
            *LIMITATIONS[1:]]


class MirProtocolError(ValueError):
    """Truncated, unsupported or inconsistent protocol payload."""


# Función: Normaliza un payload a bytes y verifica opcionalmente su longitud exacta.
# Parámetros:
#   data: Payload binario del perfil MiniSpir observado; bytes, bytearray o memoryview.
#   length: Longitud esperada en bytes o None para no imponerla.
#   label: Nombre del bloque que se incluye en el mensaje de error.
# Devuelve: bytes; MirProtocolError si el tipo o el tamaño es incompatible.
def _bytes(data, length=None, label='Payload'):
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise MirProtocolError(label + ': se requieren bytes')
    data = bytes(data)
    if length is not None and len(data) != length:
        raise MirProtocolError(f'{label}: {len(data)} bytes; se esperaban {length}')
    return data


# Función: Decodifica identidad de 32 bytes y exige el perfil MiniSpir II firmware 1.9 observado y
#     una serie ASCII válida.
# Parámetros:
#   data: Payload binario del perfil MiniSpir observado; bytes, bytearray o memoryview.
# Devuelve: Dict con perfil, firmware, serie y bytes originales hex; MirProtocolError para otro
#     perfil.
def parse_identity(data, profile=PROFILE):
    data = _bytes(data, 32, 'Identificación MIR')
    # These bytes narrow the supported observed profile; 0D is not the USB PID
    # and must not be generalized to every instrument with physical PID 0003.
    firmware, variant = {PROFILE: ('1.9', 0xc2), SPIROBANK_PROFILE: ('3.2', 0xc5)}[profile]
    if data[0] != 0x0d or data[1:5] != firmware.encode('ascii') + b'\0' or data[5] != variant:
        raise MirProtocolError(f'Identificación fuera del perfil {profile}')
    serial = data[6:12]
    if not all(0x21 <= value <= 0x7e for value in serial):
        raise MirProtocolError('Número de serie MIR no válido para este perfil')
    return {'profile': profile, 'profile_code': data[0],
            'profile_variant': data[5], 'firmware': firmware,
            'serial': serial.decode('ascii'), 'raw_hex': data.hex()}


# Función: Separa un registro MIR de tres bytes en etiqueta y palabra big endian, sin confundir
#     estados con flujo.
# Parámetros:
#   data: Payload binario del perfil MiniSpir observado; bytes, bytearray o memoryview.
# Devuelve: Tupla (tag entero, word BE16).
def parse_record(data):
    """Return (tag, BE16 word); FF/04/06 are status, not flow samples."""
    data = _bytes(data, 3, 'Registro MIR')
    return data[0], int.from_bytes(data[1:], 'big')


# Función: Reproduce la aritmética de flujo observada en VB6, con umbral estricto >32768 y resta
#     655,35.
# Parámetros:
#   word: Entero sin signo entre 0 y 65535; no se admiten booleanos.
# Devuelve: Flujo firmado en L/s, redondeado a dos decimales; MirProtocolError si la palabra no es
#     BE16.
def decode_flow(word):
    """Literal VB6 arithmetic: >32768 (not >=), subtract 655.35 (not 655.36)."""
    if not isinstance(word, int) or isinstance(word, bool) or not 0 <= word <= 65535:
        raise MirProtocolError('Palabra de flujo fuera de BE16')
    return round(word / 100 - (655.35 if word > 32768 else 0), 2)


# Función: Valida la respuesta de inicio 0x30 y obtiene el incremento de volumen.
# Parámetros:
#   record: Registro binario MIR de exactamente tres bytes.
# Devuelve: Paso de volumen positivo en litros; MirProtocolError si el registro no lo contiene.
def decode_step(record):
    tag, word = parse_record(record)
    if tag != 0x30 or not word:
        raise MirProtocolError('Respuesta de inicio MIR sin paso de volumen válido')
    return word / 10000


# Función: Divide un bloque binario en palabras enteras big endian.
# Parámetros:
#   data: Payload binario del perfil MiniSpir observado; bytes, bytearray o memoryview.
# Devuelve: Lista de enteros BE16; la longitud coherente la valida el llamador.
def _words(data):
    return [int.from_bytes(data[i:i + 2], 'big') for i in range(0, len(data), 2)]


# Función: Decodifica métricas A2 y segmenta A3 en espiración/inspiración/VT, conservando crudos,
#     hashes y la reconstrucción de las curvas.
# Parámetros:
#   a2: Bloque de resultados A2 de exactamente 120 bytes, sin cabecera de longitud USB.
#   a3: Bloque de curvas A3 crudo, sin prefijo Winspiro ni cabecera de longitud USB.
# Devuelve: Dict de resultados en L/L/s/s y cocientes como fracción; MirProtocolError para
#     tamaños/escalas incompatibles.
def decode_results(a2, a3, *, profile=PROFILE):
    """Decode observed A2 metrics and provisional A3 base FV / dV/Q VT.

    Input is USB bulk payload without the BE32 length response or internal
    Winspiro BE24 prefix. Ratios are fractions and bev is litres. The selected
    scale divisor 10000 is scoped to this observed firmware/capture profile.
    """
    length, exp_idx, insp_idx, vt_idx = RESULT_LAYOUTS[profile]
    a2 = _bytes(a2, length, 'Bloque A2')
    a3 = _bytes(a3, label='Bloque A3')
    words = _words(a2)
    # Firmware also returns EXP || INSP || VT when inspiration is present.
    # Earlier syringe captures had word59=0, masking that middle segment.
    n_fv, n_insp, n_vt = words[exp_idx], words[insp_idx], words[vt_idx]
    if not a3 or len(a3) % 2 or len(a3) != 2 * (n_fv + n_insp + n_vt):
        raise MirProtocolError('Bloque A3 truncado o cantidades FV/VT incompatibles con A2')
    curve_words = _words(a3)
    if not n_fv:
        raise MirProtocolError('Bloque A3 sin puntos FV')
    fv = curve_words[:n_fv]
    inspiration = curve_words[n_fv:n_fv+n_insp]
    vt = curve_words[n_fv+n_insp:]
    if any(raw > 255 for raw in fv):
        raise MirProtocolError('Codificación FV no soportada: palabra superior a 255')
    step, amplitude = words[1] / SCALE_DIVISOR, words[2] / SCALE_DIVISOR
    if step <= 0 or amplitude <= 0:
        raise MirProtocolError('Escalas A2 de volumen o flujo nulas')
    fv_points, vt_points = [], [{'index': -1, 'time_s': 0., 'volume_L': 0.}]
    curve = [(0., 0., 0.)]
    elapsed = volume = 0.
    for index, raw in enumerate(fv):
        flow = raw * amplitude
        fv_points.append({'index': index, 'raw_be16': raw,
                          'volume_L': (index + 1) * step, 'flow_Lps': flow})
        if flow > 0:
            volume += step
            elapsed += step / flow
            vt_points.append({'index': index, 'time_s': elapsed, 'volume_L': volume})
            curve.append((elapsed, volume, flow))
    if len(curve) == 1:
        raise MirProtocolError('Bloque A3 sin flujo positivo para reconstruir VT')
    result = _a2_metrics(words, profile)
    if not all(math.isfinite(v) for p in curve for v in p):
        raise MirProtocolError('Reconstrucción de curva MIR no finita')
    result['vol_curve'] = curve
    result['validation_notice'] = SYRINGE_NOTICE
    result['mir'] = {
        'profile': profile, 'results_source': 'device-a2',
        'curve_status': 'experimental_base_scales', 'limitations': profile_limitations(profile),
        'scale_selection': {'divisor': SCALE_DIVISOR,
                            'status': 'explicit_experimental_selection',
                            'step_L': step, 'amplitude_Lps_per_unit': amplitude},
        'a2': {'raw_hex': a2.hex(), 'words_be16': words,
               'sha256': hashlib.sha256(a2).hexdigest(),
               'status': 'device_results_observed_mapping'},
        'a3': {'raw_hex': a3.hex(), 'sha256': hashlib.sha256(a3).hexdigest(),
               'n_fv': n_fv, 'n_insp': n_insp, 'n_vt': n_vt,
               'fv_raw_be16': fv, 'insp_raw_be16': inspiration, 'vt_raw_be16': vt,
               'segment_order': 'expiration-inspiration-vt',
               'inspiration_status': 'raw-only-unvalidated',
               'status': 'split_length_checked_scale_partial'},
        'experimental_fv': fv_points, 'experimental_vt': vt_points,
    }
    from .mir_conditions import result_policy
    result['mir']['measurement_policy'] = result_policy(profile)
    # Preserve the old base reconstruction and original payloads for audit.
    # Presentation has independent FV/VT coordinates, avoiding a made-up flow
    # or acquisition timestamp for the measured terminal VT point.
    if words[3] == 8:
        try:
            result['mir']['drawing'] = draw_curves(
                fv, inspiration_values=inspiration, step_l=step, amplitude_lps=amplitude,
                fvc_l=result['fvc'], fet_s=result['duracion'], origin_l=result['bev'])
            if profile == SPIROBANK_PROFILE:
                drawing = result['mir']['drawing']
                drawing['model'] += '+spirobank-ii-3.2'
                drawing['input_mapping']['storage_mapping_evidence'] = 'three_spirobank_ii_32_usb_trials'
                drawing['limits'][2] = 'Formato de tres capturas USB Spirobank; falta comparar el dibujo con Winspiro.'
            result['mir']['a3']['inspiration_status'] = result['mir']['drawing']['inspiration_status']
        except ValueError as exc:
            result['mir']['drawing_unavailable'] = str(exc)
    else:
        result['mir']['drawing_unavailable'] = 'Banderas A2 fuera del perfil de presentación observado'
    return result


# Función: Recupera métricas A2 válidas cuando A3 falta o no se puede decodificar, sin inventar
#     curvas finales.
# Parámetros:
#   a2: Bloque de resultados A2 de exactamente 120 bytes, sin cabecera de longitud USB.
#   a3: Bloque de curvas A3 crudo, sin prefijo Winspiro ni cabecera de longitud USB.
#   reason: Descripción del fallo de descarga/decodificación que se conserva con el resultado.
#   download: Dict opcional de auditoría de la transferencia A3.
# Devuelve: Dict de resultado parcial con vol_curve vacía, motivo, bytes parciales y metadatos de
#     descarga.
def decode_metrics_only(a2, a3, reason, download=None, *, profile=PROFILE):
    """Retain valid observed A2 results when the separate A3 cannot be decoded.

    This is explicitly a partial result, without final curves. Raw A3 bytes
    are preserved verbatim, including any unmatched byte or short transfer.
    The strict full-result codec remains unchanged.
    """
    length, exp_idx, insp_idx, vt_idx = RESULT_LAYOUTS[profile]
    a2 = _bytes(a2, length, 'Bloque A2')
    a3 = _bytes(a3, label='Bloque A3')
    words = _words(a2)
    if words[3] != 8 or not words[1] or not words[2] or not words[exp_idx] or not words[7]:
        raise MirProtocolError('A2 fuera del perfil de resultados parciales observado')
    result = _a2_metrics(words, profile)
    result['vol_curve'] = []
    result['validation_notice'] = 'MIR: resultado parcial en validación; curvas finales no disponibles.'
    result['mir'] = {
        'profile':profile, 'results_source':'device-a2', 'curve_status':'unavailable',
        'drawing_unavailable':str(reason), 'limitations':profile_limitations(profile),
        'a2':{'raw_hex':a2.hex(), 'words_be16':words,
              'sha256':hashlib.sha256(a2).hexdigest(), 'status':'device_results_observed_mapping'},
        'a3':{'raw_hex':a3.hex(), 'sha256':hashlib.sha256(a3).hexdigest(),
              'n_fv':words[exp_idx], 'n_insp':words[insp_idx], 'n_vt':words[vt_idx],
              'expected_bytes_from_a2':2*(words[exp_idx]+words[insp_idx]+words[vt_idx]),
              'received_bytes':len(a3), 'download':dict(download or {}),
              'inspiration_status':'unavailable', 'status':'unavailable-not-decoded'},
    }
    from .mir_conditions import result_policy
    result['mir']['measurement_policy'] = result_policy(profile)
    return result
