"""Pure transcription of Winspiro 7.4.1 MIR calibration correction math.

Observed profile: MiniSpir II 1.9, reusable turbine, 3 L syringe. clsComServer
24f9e80 counts pulses in flow ranges; 24fa7e0/24fac60 accumulate completed
stroke percentage errors weighted by those counts; 24fb230 averages the
nonempty ranges equally and negates hundredths for the wire. This is not a
mean of the displayed stroke volumes. No USB access or CPFS factors here.

Completed syringe strokes outside the Winspiro ±15% acceptance window are
discarded. Each direction may use up to 20 attempts, matching the documented
Winspiro calibration limit. These policies do not change CPFS/D calibration.
"""
from copy import deepcopy
import math

from .mir_protocol import decode_flow

FLOW_BOUNDS_CL_S = ((0, 99), (100, 299), (300, 599), (600, 1000))
PROVENANCE = {
    'algorithm': 'winspiro-7.4.1-flow-range-weighted-correction-v1',
    'binary_sha256': '18c0549ed1e6f186b3337f8f7aea00f2a46cd5e267cd3203eea1ab4d825663fe',
    'capture_sha256': 'f61e68015d822c55af66e1c02a67941860caa06f0230242805f51b69f9c5e1a5',
    'static_routines': ['0x24f9e80', '0x24fa7e0', '0x24fac60', '0x24fb230'],
    'validation': 'one captured calibration: 4.36%, 4.02%, wire fe4cfe6e',
}


class MirCalibrationAccumulator:
    # Función: Inicializa contadores de pulsos/errores por sentido y rango para la corrección nativa
    #     observada de jeringa 3 L.
    # Parámetros:
    #   target_l: Volumen nominal en L; este perfil solo admite 3.0.
    #   max_stroke_error_pct: Error porcentual máximo aceptado por golpe, positivo y como máximo 15
    #     %.
    #   max_attempts_per_direction: Número máximo de intentos por sentido; predeterminado 20.
    # Devuelve: None; ValueError para volumen o límites inválidos.
    def __init__(self, target_l=3.0, max_stroke_error_pct=15.0, max_attempts_per_direction=20):
        if isinstance(target_l, bool) or target_l != 3.0:
            raise ValueError('El ajuste MIR observado requiere una jeringa de 3 L')
        if (isinstance(max_stroke_error_pct, bool) or not isinstance(max_stroke_error_pct, (float, int))
                or not math.isfinite(max_stroke_error_pct) or not 0 < max_stroke_error_pct <= 15):
            raise ValueError('Límite de error MIR inválido')
        if (isinstance(max_attempts_per_direction, bool) or not isinstance(max_attempts_per_direction, int)
                or max_attempts_per_direction < 1):
            raise ValueError('Límite de intentos MIR inválido')
        self.target_l = float(target_l)
        self.max_stroke_error_pct = float(max_stroke_error_pct)
        self._pending = {d: [0] * 4 for d in ('push', 'pull')}
        self._counts = {d: [0] * 4 for d in self._pending}
        self._errors = {d: [0.] * 4 for d in self._pending}
        self._strokes = {d: 0 for d in self._pending}
        self.attempts = {d: 0 for d in self._pending}
        self.max_attempts_per_direction = max_attempts_per_direction
        self._invalid = False

    # Función: Acumula pulsos por rango y solo incorpora su error al recibir un marcador final
    #     A1/A3; descarta golpes fuera de tolerancia.
    # Parámetros:
    #   record: bytes de exactamente tres posiciones: etiqueta y palabra big endian.
    # Devuelve: Dict del golpe aceptado/descartado o None para pulsos/estados; ValueError invalida
    #     la sesión si falla el protocolo/límite.
    def add_record(self, record):
        """Consume an exact three-byte IN01 record; return a completed stroke.

        Stop/idle tags FF/06 have no effect. Pending pulses only become evidence
        on A1/A3; final incomplete strokes do not alter coefficients.
        """
        if self._invalid:
            raise ValueError('El ajuste MIR quedó invalidado; reinicie la calibración')
        if not isinstance(record, bytes) or len(record) != 3:
            self._invalid = True
            raise ValueError('Registro de calibración MIR inválido')
        tag, word = record[0], int.from_bytes(record[1:], 'big')
        if tag in (0xff, 0x06):
            return None
        if tag == 0x10:
            flow = decode_flow(word)
            absolute = round(abs(round(flow, 2)) * 100)
            if not absolute:
                return None
            direction = 'push' if flow > 0 else 'pull'
            for i, (low, high) in enumerate(FLOW_BOUNDS_CL_S):
                if low <= absolute <= high:
                    self._pending[direction][i] += 1
                    break
            return None
        if tag not in (0xa1, 0xa3):
            self._invalid = True
            raise ValueError(f'Tag fuera del perfil de ajuste MIR: {tag:02x}')
        direction = 'push' if tag == 0xa1 else 'pull'
        error = (word - 300) / 300 * 100
        self.attempts[direction] += 1
        counts = self._pending[direction][:]
        self._pending[direction] = [0] * 4
        if self.attempts[direction] > self.max_attempts_per_direction:
            self._invalid = True
            raise ValueError('Se alcanzaron 20 intentos de calibración MIR en un sentido sin completar la cobertura')
        if not word or abs(error) > self.max_stroke_error_pct:
            return {'direction': direction, 'vol_modelo': word / 100 * (1 if direction == 'push' else -1),
                    'error_pct': error, 'flow_counts': counts, 'raw_hex': record.hex(),
                    'accepted': False, 'discard_reason': 'volume-outside-±15-percent'}
        if not any(counts):
            return {'direction': direction, 'vol_modelo': word / 100 * (1 if direction == 'push' else -1),
                    'error_pct': error, 'flow_counts': counts, 'raw_hex': record.hex(),
                    'accepted': False, 'discard_reason': 'no-flow-pulses'}
        for i, count in enumerate(counts):
            self._counts[direction][i] += count
            self._errors[direction][i] += count * error
        self._pending[direction] = [0] * 4
        self._strokes[direction] += 1
        return {'direction': direction, 'vol_modelo': word / 100 * (1 if direction == 'push' else -1),
                'error_pct': error, 'flow_counts': counts, 'raw_hex': record.hex(), 'accepted': True}

    # Función: Promedia errores ponderados por pulsos dentro de cada rango y luego los rangos
    #     activos por igual para cada sentido.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Dict de correcciones, cobertura, intentos y wire_hex; ValueError sin golpes válidos
    #     en ambos sentidos o fuera de BE16.
    def result(self):
        if self._invalid:
            raise ValueError('El ajuste MIR está invalidado')
        if not all(self._strokes.values()):
            raise ValueError('Se requieren recorridos completos en ambos sentidos')
        result = {'flow_bounds_cl_s': [list(b) for b in FLOW_BOUNDS_CL_S],
                  'provenance': deepcopy(PROVENANCE), 'target_l': self.target_l,
                  'coverage_complete': all(all(counts) for counts in self._counts.values()),
                  'discarded_pending_counts': deepcopy(self._pending),
                  'flow_bins': {}, 'max_stroke_error_pct': self.max_stroke_error_pct,
                  'attempts': deepcopy(self.attempts), 'max_attempts_per_direction': self.max_attempts_per_direction}
        wire = []
        for direction, name in (('push', 'expiration'), ('pull', 'inspiration')):
            means = [error / count if count else None
                     for error, count in zip(self._errors[direction], self._counts[direction])]
            active = [value for value in means if value is not None]
            correction = round(sum(active) / len(active), 2)
            raw = -round(correction * 100)
            if not -32768 <= raw <= 32767:
                raise ValueError('Corrección MIR fuera de rango')
            result[name + '_pct'] = correction
            result[name + '_raw'] = raw
            result['flow_bins'][direction] = {
                'counts': self._counts[direction][:], 'error_sums': self._errors[direction][:],
                'means_pct': means, 'stroke_count': self._strokes[direction]}
            wire.append(raw.to_bytes(2, 'big', signed=True).hex())
        result['wire_hex'] = ''.join(wire)
        return result
