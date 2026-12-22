"""Observed MiniSpir II slow EVC/IVC: 40/period-ms, 20/volume, A2.

The volume stream is preserved exactly as Winspiro stores CurvePoints.
Recorded EVC/IVC and tidal measurements are mapped without CPFS analysis.
Missing directional results remain absent, rather than becoming zero litres.
"""
import hashlib
from .mir_protocol import MirProtocolError, _bytes, _words, parse_record, PROFILE, SPIROBANK_PROFILE, RESULT_LAYOUTS

PROFILE_FIELDS = {'ic':44, 'erv':46, 'vt':47, 've':48,
                  'respiratory_rate':49, 'ti':50, 'te':51, 'vt_ti':52, 'ti_ttot':53}
SPIROBANK_PROFILE_FIELDS = {'ic':56, 'irv':58, 'erv':59, 'vt':60, 've':61,
                            'respiratory_rate':62, 'ti':63, 'te':64, 'vt_ti':65, 'ti_ttot':66}


# Función: Verifica la cabecera de volumen 0x40 y convierte su período de milisegundos a segundos.
# Parámetros:
#   record: Registro MIR de tres bytes con etiqueta 0x40 e intervalo en ms.
# Devuelve: Float entre 0,001 y 1 s; MirProtocolError para cabecera fuera del perfil.
def decode_interval(record):
    tag, word = parse_record(record)
    if tag != 0x40 or not 1 <= word <= 1000:
        raise MirProtocolError('Inicio de volumen MIR sin intervalo válido')
    return word / 1000


# Función: Aplica la conversión nativa de volumen absoluto MIR: (BE16−5000)/100.
# Parámetros:
#   word: Palabra BE16 que codifica volumen absoluto en centilitros desplazados por 5000.
# Devuelve: Volumen firmado en litros; no invierte el signo para la presentación.
def decode_volume(word):
    # Native parser 0x24e9935..0x24e9983: (BE16 - 5000) / 100.
    return (word - 5000) / 100


# Función: Recupera SVC/EVC/IVC y parámetros respiratorios A2, valida la regla VC=max(EVC,IVC) y
#     reconstruye el reloj nativo del flujo de volúmenes.
# Parámetros:
#   a2: Bloque A2 SVC de exactamente 120 bytes.
#   stream: Bytes de cabecera 0x40 seguida de registros 0x20 de volumen.
#   requested_direction: evc, ivc o None; None deja que los resultados nativos determinen las
#     direcciones medidas.
# Devuelve: Dict de medición svc con curva y procedencia; datos no medidos quedan None y
#     discrepancias de dirección generan avisos.
def decode_result(a2, stream, requested_direction=None, *, device_profile=PROFILE):
    if device_profile == SPIROBANK_PROFILE:
        evc_idx, ivc_idx, vc_idx = 54, 55, 57
        profile_fields = SPIROBANK_PROFILE_FIELDS
    else:
        evc_idx, ivc_idx, vc_idx = 42, 43, 45
        profile_fields = PROFILE_FIELDS
    a2 = _bytes(a2, RESULT_LAYOUTS[device_profile][0], 'Bloque A2 SVC')
    stream = _bytes(stream, label='Registros SVC')
    if len(stream) < 9 or len(stream) % 3:
        raise MirProtocolError('Registros SVC MIR incompletos')
    interval = decode_interval(stream[:3])
    words = _words(a2)
    if requested_direction not in (None,'evc','ivc'):
        raise ValueError('Dirección SVC MIR inválida')
    if words[3] not in (2,3) or words[vc_idx] != max(words[evc_idx],words[ivc_idx]) or not words[vc_idx]:
        raise MirProtocolError('A2 fuera del perfil SVC EVC/IVC MIR observado')
    direction = ('evc' if not words[ivc_idx] else 'ivc' if not words[evc_idx]
                 else requested_direction or 'both')
    curve = [(0., 0., 0.)]
    for i in range(3, len(stream), 3):
        tag, word = parse_record(stream[i:i+3])
        if tag != 0x20:
            raise MirProtocolError('Registro fuera del perfil de volumen SVC MIR')
        curve.append((len(curve)*interval, decode_volume(word), 0.))
    profile = words[3] == 3
    values = {key:words[index]/100 if profile and words[index] else None
              for key,index in profile_fields.items()}
    name = {'evc':'espiratoria','ivc':'inspiratoria','both':'EVC/IVC'}[direction]
    notice = f'MIR · SVC {name} en validación; no constituye liberación clínica.'
    if not profile:
        notice += ' Sin perfil respiratorio medido: IC, ERV y VT no informados.'
    mismatch = (f'El equipo informó {direction.upper()}; se había solicitado {requested_direction.upper()}. Revisá la maniobra.'
                if requested_direction and direction != requested_direction else None)
    return {
        'measurement_type': 'svc', 'algorithm': 'mir-svc-device-v3',
        'direction': direction, 'requested_direction':requested_direction,
        'svc': words[vc_idx]/100, 'evc': words[evc_idx]/100 if words[evc_idx] else None,
        'ivc': words[ivc_idx]/100 if words[ivc_idx] else None,
        **values, 'mvv': None, 'frequency': None,
        'duration': curve[-1][0], 'effort_duration': None,
        'marker_time': None, 'baseline_volume': None,
        'acq_curve': curve, 'warnings': ([mismatch] if mismatch else []) + [notice],
        'validation_notice': notice + (' '+mismatch if mismatch else ''),
        'mir': {'profile': device_profile, 'mode': 'svc', 'results_source': 'device-a2',
                'measured_directions': [key for key,index in (('evc',evc_idx),('ivc',ivc_idx)) if words[index]],
                'tidal_profile_measured': profile,
                'profile_parameter_words': dict(profile_fields),
                'a2': {'raw_hex': a2.hex(), 'words_be16': words,
                       'sha256': hashlib.sha256(a2).hexdigest()},
                'svc_stream': {'raw_hex': stream.hex(), 'interval_s': interval,
                               'sha256': hashlib.sha256(stream).hexdigest(),
                               'volume_source': '(BE16-5000)/100-L',
                               'time_source': 'device-40-interval-ms',
                               'n_volumes': len(curve)-1},
                'supported_scope': {'mode': 'svc', 'direction': direction,
                                    'a2_mapping': f'evc-word{evc_idx}-ivc-word{ivc_idx}-vc-word{vc_idx}',
                                    'vc_rule': 'device-vc-equals-max-evc-ivc',
                                    'ic_erv_vt': 'device-a2-profile' if profile else 'not-measured',
                                    'clinical_release': False}},
    }
