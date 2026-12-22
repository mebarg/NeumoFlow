"""Provisional presentation model from Winspiro 7.4.1 native drawing code.

The formulas are transcribed from 0x2597ac5 and 0x26027a0. Mapping the
observed USB BE16 payload to stored BYTE/index inputs remains profile-scoped.
This module draws coordinates; it never computes clinical scalar results.
"""
import math

MODEL = 'winspiro-fvc-drawing-v3-runtime-vt-experimental'


# Función: Proyecta los segmentos FV nativos y estima VT según las rutinas observadas; usa FET/FVC
#     del equipo para el punto terminal y conserva la inspiración sin forzar su cierre.
# Parámetros:
#   values: Secuencia de enteros BYTE espiratorios entre 0 y 255.
#   step_l: Paso de volumen nativo en litros.
#   amplitude_lps: Amplitud de flujo en L/s por unidad BYTE.
#   fvc_l: FVC medida por el equipo en litros.
#   fet_s: Tiempo espiratorio medido por el equipo en segundos.
#   origin_l: Volumen inicial/BEV del equipo en litros, entre 0 y FVC.
#   inspiration_values: Secuencia opcional de BYTE inspiratorios; conserva su escala y extensión
#     nativas.
# Devuelve: Dict de coordenadas FV/VT, fuentes, escalas y limitaciones; ValueError si los datos
#     exceden el perfil.
def draw_curves(values, *, step_l, amplitude_lps, fvc_l, fet_s, origin_l,
                inspiration_values=()):
    if (len(values) < 3 or any(type(v) is not int or not 0 <= v <= 255 for v in values)
            or not all(math.isfinite(v) for v in (step_l, amplitude_lps, fvc_l, fet_s, origin_l))
            or min(step_l, amplitude_lps, fvc_l, fet_s) <= 0 or not 0 <= origin_l <= fvc_l):
        raise ValueError('Datos o escalas fuera del perfil de dibujo MIR')
    if any(type(v) is not int or not 0 <= v <= 255 for v in inspiration_values):
        raise ValueError('Codificación inspiratoria fuera del perfil BYTE MIR observado')
    # StoreCurves: EXPStart=0, INSPStart=nEXP, VTStart=nEXP+nINSP.
    # This function receives the two FV segments separately from raw VT.
    n = len(values)
    correction = max(0., (fvc_l - n * step_l) / n)
    effective_step = step_l + correction
    # FV has its own coordinates. Time is not a channel of this projection.
    flow_volume = [[(i + 1) * effective_step, value * amplitude_lps]
                   for i, value in enumerate(values)]
    # Native inspiratory branch 0x2597e3a..0x2597e9c: decrement by
    # ORIGINAL step (not expiratory correction), negate BYTE * amplitude.
    # Do not force its endpoint to zero or infer FIVC from the branch.
    inspiration = [[n * effective_step - (i + 1) * step_l, -value * amplitude_lps]
                   for i, value in enumerate(inspiration_values)]
    first = max(0, round(origin_l / effective_step) - 1) + 1 if origin_l else 1
    end = n - 1
    volume_time = [[0., origin_l]]
    point_sources = ['origin_a2_evol']
    volume, elapsed = origin_l, 0.
    stop = 'end_of_points'
    for i in range(first, end + 1):
        # EAX is restored from local -0x90 at 0x2602f90 on each iteration.
        # 0x2602b39 therefore tests end-FIRST, not end-current-index. The
        # previous transcription incorrectly cropped the penultimate point.
        if end - first == 1:
            stop = 'native_short_span_guard'
            break
        flow = values[i] * amplitude_lps
        if flow > 0:
            volume += effective_step
            candidate = elapsed + effective_step / flow
            if volume > fvc_l or candidate > fet_s:
                stop = 'measured_coordinate_limit'
                break
            elapsed = candidate
            volume_time.append([elapsed, volume])
            point_sources.append('dv_over_q')
        elif i == end:
            volume_time.append([fet_s, fvc_l])
            point_sources.append('device_endpoint_zero_branch')
    # This is a measured endpoint used by the native renderer. It is not an
    # extrapolated sample, an inferred clock, or another integration interval.
    volume_time.append([fet_s, fvc_l])
    point_sources.append('device_measured_endpoint')
    return {
        'model': MODEL + ('+insp-static-v1' if inspiration else ''), 'status': 'bench_experimental',
        'flow_volume': flow_volume + inspiration, 'volume_time': volume_time,
        'flow_volume_expiration': flow_volume, 'flow_volume_inspiration': inspiration,
        'inspiration_status': 'experimental-static-projection' if inspiration else 'not-present',
        'point_sources': point_sources,
        'effective_step_l': effective_step, 'step_correction_l': correction,
        'origin_l': origin_l, 'first_stored_index': first, 'end_stored_index': end,
        'last_integrated_time_s': elapsed, 'stop': stop,
        'terminal_point_source': 'device_a2_fet_fvc',
        'input_mapping': {
            'format': 'observed-be16-values-with-zero-high-byte',
            'exp_start': 0, 'insp_start': n, 'vt_start': n + len(inspiration),
            'origin': 'a2_evol_to_native_parameter16',
            'native_format_dispatch': 'not_fully_resolved',
            'storage_mapping_evidence': 'matched_three_winspiro_7.4.1_syringe_trials',
        },
        'limits': [
            'La proyección es preliminar y no representa un reloj fisiológico ni una integración clínica.',
            'El cierre FET/FVC se toma del equipo; su coincidencia no valida los puntos intermedios.',
            'El mapeo se contrastó con tres curvas guardadas por Winspiro; no valida otros perfiles ni exactitud clínica.',
            'float/round Python no emulan bit a bit x87/VB6.',
            'Rama inspiratoria transcrita estáticamente; pendiente contraste de llamadas gráficas reales con inspiración.',
        ],
    }
