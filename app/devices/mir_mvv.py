"""Observed MiniSpir II MVV: native 20 ms volumes, automatic 04, A2 word54.

The captured 500-volume curve spans 10 s; this is not independently the
device's MVV calculation window. Never recompute MVV or stretch its curve.
"""
import hashlib
from .mir_protocol import MirProtocolError, _bytes, _words, parse_record, PROFILE, SPIROBANK_PROFILE, RESULT_LAYOUTS
from .mir_svc import decode_interval, decode_volume


# Función: Decodifica volúmenes MVV de 20 ms y toma el resultado de A2 solo si hubo final nativo; no
#     estira la curva ni calcula otra MVV.
# Parámetros:
#   stream: Cabecera de 20 ms y registros nativos de volumen en bloques de tres bytes.
#   a2: Bloque A2 opcional de 120 bytes; None indica ausencia del resultado completo.
#   reason: Motivo opcional de captura incompleta que se conserva para auditoría.
# Devuelve: Dict mvv con métricas nativas o mvv=None para captura incompleta; MirProtocolError si el
#     perfil es incompatible.
def decode_result(stream, a2=None, reason=None, *, device_profile=PROFILE):
    result_word = 67 if device_profile == SPIROBANK_PROFILE else 54
    stream = _bytes(stream, label='Volúmenes MVV MIR')
    if len(stream)<6 or len(stream)%3 or decode_interval(stream[:3]) != .02:
        raise MirProtocolError('MVV MIR fuera del perfil de volumen de 20 ms')
    curve=[(0.,0.,0.)]
    for offset in range(3,len(stream),3):
        tag,word=parse_record(stream[offset:offset+3])
        if tag != 0x20:raise MirProtocolError('Registro MVV MIR no soportado')
        curve.append((len(curve)*.02,decode_volume(word),0.))
    mir={'profile':device_profile,'mode':'mvv','results_source':'device-a2' if a2 is not None else 'incomplete-volume-stream',
         'mvv_stream':{'raw_hex':stream.hex(),'sha256':hashlib.sha256(stream).hexdigest(),
                       'interval_s':.02,'n_volumes':len(curve)-1,
                       'time_source':'device-40-interval-ms','volume_source':'(BE16-5000)/100-L'},
         'supported_scope':{'mode':'mvv','native_result_word':result_word,'native_result_divisor':10,
                            'completion_source':'native-04-0000','sample_count':'variable',
                            'clinical_release':False}}
    value=None
    notice='MIR · MVV en validación; no constituye liberación clínica.'
    if a2 is not None:
        a2=_bytes(a2,RESULT_LAYOUTS[device_profile][0],'A2 MVV');words=_words(a2)
        if words[3]!=4 or not words[result_word]:
            raise MirProtocolError('A2 o curva fuera del perfil MVV completo observado')
        value=words[result_word]/10
        mir['a2']={'raw_hex':a2.hex(),'sha256':hashlib.sha256(a2).hexdigest(),'words_be16':words}
    else:
        notice+=' Captura incompleta: no se informa MVV. Repetí la maniobra.'
        mir['incomplete_reason']=reason or 'missing-device-end'
    return {'measurement_type':'mvv','algorithm':'mir-mvv-device-v1','mvv':value,
            'mvv_estimate':None,'vt':None,'frequency':None,'expired_volume':None,
            'interval_seconds':None,'curve_duration_s':curve[-1][0],
            'duration':curve[-1][0],'marker_time':None,'target_seconds':12,
            'acq_curve':curve,'warnings':[notice],'validation_notice':notice,'mir':mir}
