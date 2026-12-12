"""CPFS USB signal reconstruction, independent of USB, GUI and clinical metrics.

Evidence and verification scope: docs/cpfs-signal.md. Input is signed ADC counts.
One processor belongs to one uninterrupted 100 Hz stream.
"""
from bisect import bisect_right
from collections import deque
from functools import lru_cache
import hashlib
import math
from pathlib import Path
import struct

MODEL_ID = "cpfs-lup1-iir-v1"
TABLE_SHA256 = "c801546fd4fefaba7eff4f2445d116552658281982a4b17e381e391a073e72a2"
GAIN_INS = 1.89075684033629
GAIN_ESP = 1.83815531834252
RATE = 100


class VoltageFilter:
    # Función: Inicializa el historial IIR y el acumulador de arranque de un canal; cada flujo
    #     continuo necesita su propia instancia.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no procesa muestras.
    def __init__(self):
        self.x, self.y = [], []
        self.count = 0
        self.accumulator = 0.0

    # Función: Avanza una vez el filtro de cuarto orden y su transición de arranque de las primeras
    #     veinte muestras.
    # Parámetros:
    #   value: Voltaje ADC del canal, antes de restar el cero de sesión.
    # Devuelve: Valor filtrado; modifica historial y contador del canal.
    def step(self, value):
        a = (1., -1.5704, 1.2756, -.4844, .0762)
        b = (.0186, .0743, .1114, .0743, .0186)
        self.count += 1
        result = value
        if len(self.x) >= 4:
            result = b[0] * value
            for i in range(1, 5):
                result += b[i] * self.x[-i]
            for i in range(1, 5):
                result -= a[i] * self.y[-i]
        self.x.append(value)
        self.y.append(result)
        self.x, self.y = self.x[-4:], self.y[-4:]
        if self.count <= 8:
            self.accumulator += 1.0035 * value
            return self.accumulator / self.count
        if self.count <= 20:
            self.accumulator += result
            return self.accumulator / self.count
        return result


class FlowTable:
    # Función: Valida 1025 coeficientes y crea el eje uniforme de entrada entre −10 y +10 y las
    #     salidas multiplicadas.
    # Parámetros:
    #   coefficients: Secuencia de 1025 factores de conversión ordenados como lup1.cfg.
    # Devuelve: None; ValueError si la tabla está incompleta o contiene no finitos.
    def __init__(self, coefficients):
        if len(coefficients) != 1025 or not all(math.isfinite(c) for c in coefficients):
            raise ValueError("La tabla CPFS debe contener 1025 coeficientes finitos")
        self.inputs = tuple(-10 + i * 20 / 1024 for i in range(1025))
        self.outputs = tuple(x * c for x, c in zip(self.inputs, coefficients))

    # Función: Interpola linealmente entre anclas de la tabla; fuera del eje utiliza el segmento
    #     extremo.
    # Parámetros:
    #   value: Entrada adimensional corregida de la cadena de señal.
    # Devuelve: Valor numérico transformado por la tabla.
    def __call__(self, value):
        i = max(0, min(1023, bisect_right(self.inputs, value) - 1))
        x0, x1 = self.inputs[i:i + 2]
        y0, y1 = self.outputs[i:i + 2]
        return y0 + (y1 - y0) * ((value - x0) / (x1 - x0))


# Función: Carga la tabla de conversión CPFS incluida tras verificar su SHA256, reutilizándola en
#     caché.
# Parámetros:
#   Sin parámetros.
# Devuelve: FlowTable; ValueError si el recurso no coincide con el perfil verificado.
@lru_cache(maxsize=1)
def default_table():
    data = (Path(__file__).parent / "data" / "lup1.cfg").read_bytes()
    if hashlib.sha256(data).hexdigest() != TABLE_SHA256:
        raise ValueError("La tabla CPFS no coincide con el perfil verificado")
    return FlowTable(tuple(float(line) for line in data.decode("ascii").splitlines() if line.strip()))


class RangeMixer:
    # Función: Inicializa la selección de rango e histéresis del mezclador de canales CPFS.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; comienza en rango bajo.
    def __init__(self):
        self.high = False
        self.count = 0

    # Función: Selecciona o mezcla rangos según magnitud del canal bajo, con histéresis y retorno
    #     acotado al rango sensible.
    # Parámetros:
    #   voltage: Voltaje corregido del canal bajo, usado para decidir saturación/transición.
    #   low: Estimación del rango bajo antes de mezclar canales.
    #   high: Estimación del rango alto antes de mezclar canales.
    # Devuelve: Estimación de señal combinada; actualiza estado y contador.
    def step(self, voltage, low, high):
        magnitude = abs(voltage)
        if magnitude > 9.5:
            self.high = True
            self.count = 0
        elif self.high:
            self.count += 1
            if self.count >= 10 or abs(high) < .3 or low <= 1.1 * high and .9 * high <= low:
                self.high = False
        if self.high:
            return high
        if magnitude <= 8.5:
            return low
        weight = (magnitude - 8.5)
        return (1 - weight) * low + weight * high


class StickyZero:
    # Función: Inicializa el cero adherente y su seguimiento de signo y acumulación.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def __init__(self):
        self.accumulated = 0.
        self.sign = False
        self.count = 0

    # Función: Suprime pequeñas acumulaciones cercanas a cero y reinicia al cambiar de signo para
    #     reducir deriva de reposo.
    # Parámetros:
    #   value: Valor numérico de la etapa de señal; conserva el signo inspiratorio/espiratorio.
    # Devuelve: Valor corregido; actualiza acumulado, signo y contador.
    def step(self, value):
        negative = value < 0
        out = value
        if self.count > 0 and negative != self.sign:
            self.accumulated = 0.
            out = 0.
        elif abs(self.accumulated) <= .15:
            self.accumulated += value
            if abs(self.accumulated) <= .15:
                out = 0.
        self.sign = negative
        self.count += 1
        return out


class FlowProcessor:
    # Función: Crea filtros por canal, mezclador y cero adherente para un único flujo continuo a 100
    #     Hz.
    # Parámetros:
    #   low_zero: Cero de sesión del canal sensible en V.
    #   high_zero: Cero de sesión del canal de rango alto en V.
    #   table: FlowTable/callable opcional; None usa la tabla con hash verificado.
    # Devuelve: None; ValueError si los ceros no son finitos.
    def __init__(self, low_zero=0., high_zero=0., table=None):
        if not all(math.isfinite(v) for v in (low_zero, high_zero)):
            raise ValueError("Ceros de sesión no finitos")
        self.low_zero, self.high_zero = low_zero, high_zero
        self.filters = VoltageFilter(), VoltageFilter()
        self.mixer, self.sticky = RangeMixer(), StickyZero()
        self.table = default_table() if table is None else table

    # Función: Convierte dos ADC con signo a flujo mediante IIR, ceros, raíces por rango, mezcla,
    #     cero adherente, tabla y ganancia direccional.
    # Parámetros:
    #   low_raw: Cuenta ADC firmada del canal bajo.
    #   high_raw: Cuenta ADC firmada del canal alto.
    # Devuelve: Flujo base firmado en L/s; guarda last_trace para auditoría. No aplica factor
    #     diario/BTPS.
    def step(self, low_raw, high_raw):
        lv, hv = [f.step((raw + .5) * 20 / 65535)
                  for f, raw in zip(self.filters, (low_raw, high_raw))]
        filtered = lv, hv
        lv -= self.low_zero
        hv -= self.high_zero
        low = 0. if abs(lv) < .006 else .461 * math.copysign(math.sqrt(abs(lv)), lv)
        high = 3.16227766016838 * math.copysign(math.sqrt(abs(hv)), hv)
        mixed = 1.2 * self.mixer.step(lv, low, high)
        sticky = self.sticky.step(mixed)
        value = self.table(sticky)
        flow = value * (GAIN_INS if value <= 0 else GAIN_ESP)
        self.last_trace = (*filtered, lv, hv, low, high, mixed, sticky, value, flow)
        return flow


class FlowSample(tuple):
    """Preserves the existing four raw fields; adds an already processed flow."""
    # Función: Conserva la tupla cruda de cuatro campos y añade flujo base y factor diario como
    #     atributos, sin reprocesar señal.
    # Parámetros:
    #   t: Tiempo de adquisición en segundos.
    #   seq: Número de secuencia de trama módulo 128.
    #   low: ADC bajo firmado.
    #   high: ADC alto firmado.
    #   base_flow: Flujo ya procesado en L/s.
    # Devuelve: FlowSample con estructura (t, seq, low, high), base_flow y daily_factor inicial 1.
    def __new__(cls, t, seq, low, high, base_flow):
        obj = super().__new__(cls, (t, seq, low, high))
        obj.base_flow = base_flow
        obj.daily_factor = 1.
        return obj


class StreamSession:
    """Keeps parser leftovers and signal history between calibration strokes."""
    # Función: Crea el estado persistente del parser y de las muestras entre golpes de una misma
    #     adquisición continua.
    # Parámetros:
    #   processor: FlowProcessor dedicado a esta sesión continua.
    #   daily_factors: Tupla (factor espiratorio, factor inspiratorio), congelada para el flujo.
    #   recorder: Grabador diagnóstico opcional; None desactiva el registro de auditoría.
    # Devuelve: None; colas y sincronización quedan vacías.
    def __init__(self, processor, daily_factors=(1., 1.), recorder=None):
        self.processor = processor
        self.recorder = recorder
        self.daily_factors = daily_factors  # expiration, inspiration; frozen for this stream
        self.buffer = bytearray()
        self.samples = deque()
        self.expected = None
        self.count = 0
        self.synchronized = False
        self.startup_discarded = 0
        self.startup_prefix = bytearray()

    # Función: Añade bytes, sincroniza con tres tramas consecutivas, valida secuencias y encola
    #     muestras a 100 Hz conservando restos entre lecturas.
    # Parámetros:
    #   chunk: Bloque USB binario recibido, posiblemente parcial o con eco ASCII inicial.
    # Devuelve: None; RuntimeError si pierde sincronía/muestras; registra crudos y etapas cuando hay
    #     recorder.
    def feed(self, chunk):
        self.buffer.extend(chunk)
        # SRA echoes ASCII before the binary stream. An ADC byte can also be
        # 0xff, so a single candidate frame is not enough to establish framing.
        if not self.synchronized:
            while len(self.buffer) >= 18:
                seqs = [self.buffer[i] for i in (0, 6, 12)]
                framed = all(self.buffer[i] == 255 for i in (5, 11, 17))
                consecutive = (all(s < 128 for s in seqs)
                               and seqs[1] == (seqs[0] + 1) % 128
                               and seqs[2] == (seqs[1] + 1) % 128)
                if framed and consecutive:
                    self.synchronized = True
                    if self.recorder is not None:
                        self.recorder.event('parser_synchronized', first_seq=seqs[0],
                                            discarded_bytes=self.startup_discarded,
                                            prefix_hex=self.startup_prefix.hex())
                    break
                if len(self.startup_prefix) < 64:
                    self.startup_prefix.append(self.buffer[0])
                self.startup_discarded += 1
                del self.buffer[0]
            if not self.synchronized:
                return
        while len(self.buffer) >= 6:
            if self.buffer[5] != 255 or self.buffer[0] > 127:
                if self.recorder is not None:
                    self.recorder.event('parser_error', expected_seq=self.expected,
                                        buffer_hex=self.buffer[:24].hex())
                raise RuntimeError("Trama USB inválida durante la adquisición; reiniciá la sesión")
            seq, lo, hi, _ = struct.unpack("<BHHB", self.buffer[:6])
            del self.buffer[:6]
            if self.expected is not None and seq != self.expected:
                if self.recorder is not None:
                    self.recorder.event('sequence_error', expected_seq=self.expected, received_seq=seq)
                raise RuntimeError(f"Se perdieron muestras USB (esperada {self.expected}, recibida {seq}); reiniciá la adquisición")
            self.expected = (seq + 1) & 127
            lo, hi = lo - 32768, hi - 32768
            flow = self.processor.step(lo, hi)
            sample = FlowSample(self.count / RATE, seq, lo, hi, flow)
            sample.sample_index = self.count
            sample.daily_factor = self.daily_factors[0 if flow >= 0 else 1]
            sample.signal_metadata = {
                "model": MODEL_ID, "table_sha256": TABLE_SHA256,
                "zero_low_V": self.processor.low_zero, "zero_high_V": self.processor.high_zero,
                "daily_factor_esp": self.daily_factors[0], "daily_factor_ins": self.daily_factors[1],
            }
            self.samples.append(sample)
            if self.recorder is not None:
                self.recorder.sample(sample, self.processor.last_trace)
            self.count += 1


# Función: Filtra pares ADC en modo de medición y comprueba estabilidad de las últimas 200 muestras
#     antes de fijar el cero digital.
# Parámetros:
#   raw_pairs: Secuencia de pares (ADC bajo, ADC alto) firmados; requiere al menos 220 muestras.
# Devuelve: Tupla (cero bajo V, cero alto V); RuntimeError con diagnóstico si faltan datos o el cero
#     es inestable.
def estimate_zero(raw_pairs):
    """Digital stationary zero in measurement mode; does not emulate the DAC loop."""
    filters = VoltageFilter(), VoltageFilter()
    volts = [[f.step((raw + .5) * 20 / 65535) for f, raw in zip(filters, pair)]
             for pair in raw_pairs]
    if len(volts) < 220:
        raise RuntimeError("Faltan muestras para medir el cero; revisá la conexión")
    stable = volts[-200:]
    means = tuple(sum(row[j] for row in stable) / len(stable) for j in range(2))
    spans = tuple(max(row[j] for row in stable) - min(row[j] for row in stable) for j in range(2))
    if abs(means[0]) >= .3 or abs(means[1]) >= 1 or spans[0] >= .025 or spans[1] >= .05:
        failures = []
        if abs(means[0]) >= .3:
            failures.append("media Lo fuera de ±0.300 V")
        if abs(means[1]) >= 1:
            failures.append("media Hi fuera de ±1.000 V")
        if spans[0] >= .025:
            failures.append("variación Lo ≥0.025 V")
        if spans[1] >= .05:
            failures.append("variación Hi ≥0.050 V")
        raise RuntimeError(
            "Cero inestable o fuera de rango: " + "; ".join(failures) + ". "
            f"Medias Lo={means[0]:+.8f} V, Hi={means[1]:+.8f} V; "
            f"variación pico a pico Lo={spans[0]:.8f} V, Hi={spans[1]:.8f} V "
            f"sobre {len(stable)} muestras. Mantené el sensor inmóvil durante la inicialización."
        )
    return means
