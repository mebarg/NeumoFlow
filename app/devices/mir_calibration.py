"""MIR syringe verification and transactional coefficient adjustment.

A1/A3 are completed stroke volumes, not FVC curve-download packets. The
adjustment mode follows the captured zero-first acquisition, with a durable
backup and readback checks; verification omits all writes. Both modes still
need hardware comparison with Winspiro. No host BTPS or CPFS gain is applied.
"""
import math
import os

from .mir_protocol import MirProtocolError, decode_flow, decode_step, parse_record


# Función: Resume los golpes aceptados de empuje y tracción usando sus volúmenes absolutos frente a
#     la jeringa nominal.
# Parámetros:
#   strokes: Secuencia de dicts de golpes de jeringa con dirección, volumen, duración, pico y
#     aceptación.
#   target: Volumen nominal de la jeringa en litros; el perfil de ajuste MIR requiere 3 L.
# Devuelve: Dict por push/pull con count, mean_l y errors_pct; ValueError si el volumen nominal es
#     inválido.
def verification_result(strokes, target):
    if not math.isfinite(target) or not 0 < target <= 10:
        raise ValueError('Volumen de jeringa inválido')
    result = {}
    for direction in ('push', 'pull'):
        values = [abs(s['vol_modelo']) for s in strokes if s['direction'] == direction
                  and s.get('calibration_accepted', True)]
        result[direction] = {'count': len(values),
                             'mean_l': sum(values) / len(values) if values else None,
                             'errors_pct': [(v / target - 1) * 100 for v in values]}
    return result


def verification_volume_ok(volume_l):
    """Límites inclusivos para la jeringa MIR de 3 L."""
    return 2.91 <= abs(volume_l) <= 3.09


# Función: Comprueba cobertura de sentidos, volumen, duración, variación y pico de flujo de la
#     verificación de jeringa.
# Parámetros:
#   strokes: Secuencia de dicts de golpes de jeringa con dirección, volumen, duración, pico y
#     aceptación.
#   target: Volumen nominal de la jeringa en litros; el perfil de ajuste MIR requiere 3 L.
# Devuelve: Dict con complete, banderas por criterio y resumen direccional; no escribe coeficientes.
def verification_quality(strokes, target=3.0):
    result = verification_result(strokes, target)
    completed = [stroke for stroke in strokes if stroke.get('calibration_accepted', True)]
    volumes_ok = all(verification_volume_ok(stroke['vol_modelo']) for stroke in completed)
    durations = [stroke['duracion'] for stroke in completed]
    durations_ok = bool(durations) and all(.5 <= duration <= 6 for duration in durations)
    peaks = [stroke['pico'] for stroke in completed]
    flow_varies = bool(peaks) and max(peaks) - min(peaks) >= 2
    high_flow_covered = bool(peaks) and 6 <= max(peaks) <= 12
    directions_ok = all(result[direction]['count'] >= 3 for direction in result)
    return {'complete': directions_ok and volumes_ok and durations_ok and flow_varies and high_flow_covered,
            'volumes_ok': volumes_ok, 'durations_ok': durations_ok,
            'flow_varies': flow_varies, 'high_flow_covered': high_flow_covered,
            'directions_ok': directions_ok,
            'result': result}


class VerificationRecording:
    """Reuse the driver's raw JSONL, with no CPFS model metadata."""
    # Función: Asocia una fachada de auditoría al registro abierto del driver y añade el ambiente
    #     del procedimiento.
    # Parámetros:
    #   driver: Instancia MiniSpirDriver abierta/preparada que aporta transporte, reloj e identidad.
    #   environment: Dict del contexto ambiental; se conserva con la medición para trazabilidad.
    # Devuelve: None; no abre un segundo archivo.
    def __init__(self, driver, environment):
        self.driver, self.path = driver, driver.record_path
        self.event('verification_environment', environment=environment)

    # Función: Delega el evento al JSONL del driver.
    # Parámetros:
    #   kind: Nombre del evento de auditoría.
    #   data: Campos adicionales serializables como JSON.
    # Devuelve: None; conserva reloj y formato del driver.
    def event(self, kind, **data):
        self.driver._record(kind, **data)

    # Función: Añade el evento de fin de verificación; no cierra el archivo que pertenece al driver.
    # Parámetros:
    #   error: Mensaje opcional de error al terminar; None indica fin normal.
    # Devuelve: None.
    def close(self, error=None):
        # Driver.close owns the file. The worker closes this facade first.
        self.event('verification_finished', error=error)


class MirSyringeVerification:
    # Función: Valida la jeringa de 3 L e inicializa golpes, acumuladores y estado de restauración
    #     sin escribir el equipo.
    # Parámetros:
    #   driver: Instancia MiniSpirDriver abierta/preparada que aporta transporte, reloj e identidad.
    #   environment: Dict del contexto ambiental; se conserva con la medición para trazabilidad.
    # Devuelve: None; ValueError si el volumen no corresponde al perfil observado.
    def __init__(self, driver, environment):
        self.driver = driver
        self.target = float((environment or {}).get('syringe_volume_L', 3))
        verification_result([], self.target)
        if self.target != 3:
            raise ValueError('El perfil MIR observado requiere jeringa de 3 L')
        self.active = False
        self.strokes = []
        self.curves = {'push': [], 'pull': []}
        self.stroke_started = {}
        self.coefficients = {}
        self.adjust = (environment or {}).get('mode') == 'mir-adjust'
        if self.adjust and (not driver.descriptor.can_adjust_calibration
                            or not callable(getattr(driver.transport, 'write_calibration', None))):
            raise MirProtocolError('Ajuste de coeficientes pendiente de validación para este equipo')
        self.needs_restore = self.committed = False
        self.proposal = None
        self.accumulator = None
        if self.adjust:
            from .mir_calibration_math import MirCalibrationAccumulator
            self.accumulator = MirCalibrationAccumulator(target_l=self.target)

    # Función: Relee la identidad y exige que la serie coincida con la sesión inicial para evitar
    #     escribir otro instrumento.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; MirProtocolError si cambió el equipo.
    def identify(self):
        self.driver.prepare(lambda _: None)
        if self.driver.identity['serial'] != self.serial:
            raise MirProtocolError('Cambió la identidad MIR durante la calibración')

    # Función: Solicita ambas correcciones nativas con un plazo global y límite de consultas.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Dict 0xFE/0xFD→entero BE16 con signo; MirProtocolError si faltan o la respuesta es
    #     inesperada.
    def read_coefficients(self):
        d = self.driver
        values = {}
        d.transport.command(0x81)
        deadline = d.clock() + 3
        for _ in range(150):
            if d.clock() >= deadline:
                break
            tag, word = parse_record(d.transport.query(1, timeout_ms=100))
            if tag in (0xfe, 0xfd) and tag not in values:
                values[tag] = int.from_bytes(word.to_bytes(2, 'big'), 'big', signed=True)
            elif tag != 0xff:
                raise MirProtocolError('Respuesta inesperada al leer correcciones MIR')
            if len(values) == 2:
                return values
        raise MirProtocolError('MIR no entregó ambas correcciones; no se inicia la calibración')

    # Función: Serializa los dos coeficientes en el orden de escritura observado.
    # Parámetros:
    #   values: Dict de palabras con signo, claves 0xFE y 0xFD.
    # Devuelve: bytes de longitud cuatro: primero 0xFE, luego 0xFD.
    @staticmethod
    def wire(values):
        return b''.join(values[tag].to_bytes(2, 'big', signed=True) for tag in (0xfe, 0xfd))

    # Función: Revalida identidad, escribe los coeficientes y relee para exigir coincidencia exacta.
    # Parámetros:
    #   payload: Cuatro bytes de corrección: BE16 con signo para espiración e inspiración.
    # Devuelve: None; MirProtocolError ante identidad o lectura de comprobación divergentes.
    def write_checked(self, payload):
        self.identify()
        self.driver.transport.write_calibration(payload)
        self.identify()
        readback = self.wire(self.read_coefficients())
        if readback != payload:
            raise MirProtocolError('La lectura de correcciones MIR no coincide con la escritura')
        self.driver._record('calibration_readback_verified', wire_hex=payload.hex())

    # Función: Lee condiciones e inicia la jeringa; en ajuste guarda y sincroniza un respaldo antes
    #     de poner coeficientes a cero.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Dict del estado inicial; activa restauración si una escritura puede haber modificado
    #     el instrumento.
    def start(self):
        d = self.driver
        self.serial = d.identity['serial']
        self.coefficients = self.read_coefficients()
        self.identify()
        tag, word = parse_record(d.transport.query(0x87, timeout_ms=500))
        if tag != 0x87 or not 500 <= word <= 2000:
            raise MirProtocolError('Factor BTPS MIR fuera del perfil observado')
        self.btps = word / 1000
        self.identify()
        if self.adjust:
            # Durable original before the first potentially mutating request.
            d._record('calibration_backup', original_wire_hex=self.wire(self.coefficients).hex(),
                      identity=d.identity, mode='mir-adjust')
            os.fsync(d.log.fileno())
            self.needs_restore = True
            self.write_checked(bytes(4))
            self.identify()
        # Mark active before I/O so partial start failures still send 1C.
        self.active = True
        d.transport.command(0x86)
        self.step = decode_step(d.transport.query(8, timeout_ms=500))
        d.next_poll = d.clock()
        self.begun = d.clock()
        state = {'mode': 'mir-adjust' if self.adjust else 'mir-syringe-verification-experimental', 'target_l': self.target,
                 'identity': d.identity, 'coefficients_raw': self.coefficients,
                 'expiration_pct': self.coefficients[0xfe] / 100,
                 'inspiration_pct': self.coefficients[0xfd] / 100,
                 'device_btps': self.btps, 'coefficients_written': self.adjust}
        d._record('verification_started', **state)
        return state

    # Función: Lee pulsos y marcadores completos A1/A3, calcula una vista provisional y registra
    #     cada intento; nunca guarda un golpe parcial sin marcador.
    # Parámetros:
    #   should_stop: Callback sin argumentos; True solicita interrumpir la captura acotada.
    #   on_sample: Callback de avance que recibe la curva/muestra parcial de calibración.
    # Devuelve: Dict del golpe terminado o None si se solicita parar; excepciones ante protocolo o
    #     tiempo total inválidos.
    def capture(self, should_stop, on_sample):
        d = self.driver
        live_direction = next((direction for direction, curve in self.curves.items() if curve), None)
        if live_direction is not None and not should_stop():
            for point in self.curves[live_direction]:
                on_sample(point)
        while not should_stop():
            if d.clock() - self.begun > 600:
                raise MirProtocolError('Se alcanzó el límite de diez minutos de verificación MIR')
            tag, word = d._poll(100)
            if tag in (0xff, 0x06):
                continue
            if (tag, word) == (0x04, 0):
                if d.native_verification_end:
                    d._record('verification_device_end', incomplete_strokes={k:len(v) for k,v in self.curves.items()})
                    self.stop()
                    return None
                raise MirProtocolError('El MiniSpir II finalizó la captura de jeringa (04).')
            calibration_stroke = None
            if self.accumulator is not None:
                calibration_stroke = self.accumulator.add_record(bytes([tag]) + word.to_bytes(2, 'big'))
            if tag == 0x10:
                flow = decode_flow(word)
                if not flow:
                    continue
                direction = 'push' if flow > 0 else 'pull'
                now = d.clock()
                started = self.stroke_started.setdefault(direction, now)
                curve = self.curves[direction]
                point = (now - started, math.copysign((len(curve) + 1) * self.step, flow), flow)
                curve.append(point)
                if live_direction is None:
                    live_direction = direction
                if direction == live_direction:
                    on_sample(point)
                continue
            if tag in (0xa1, 0xa3):
                if not 0 < word <= 1000:
                    raise MirProtocolError('Volumen de recorrido MIR inválido')
                sign = 1 if tag == 0xa1 else -1
                direction = 'push' if sign > 0 else 'pull'
                # The next direction can deliver pulses before the current marker.
                curve = self.curves[direction]
                self.curves[direction] = []
                self.stroke_started.pop(direction, None)
                stroke = {'direction': direction,
                          'vol_modelo': sign * word / 100,
                          'pico': max((abs(p[2]) for p in curve), default=0.),
                          'duracion': curve[-1][0] if curve else 0., 'curva': curve,
                          'volume_source': f'mir-marker-{tag:02x}', 'raw_hex': bytes([tag]).hex() + word.to_bytes(2, 'big').hex(),
                          'preview_status': 'experimental-host-clock-pulse-volume',
                          'duration_source': 'host-delivery', 'coefficients_written': False}
                if self.adjust:
                    accepted = bool(calibration_stroke and calibration_stroke.get('accepted'))
                    stroke['calibration_accepted'] = accepted
                    stroke['calibration_attempts'] = dict(self.accumulator.attempts)
                    if not accepted:
                        stroke['calibration_discard_reason'] = (
                            calibration_stroke.get('discard_reason') if calibration_stroke else 'no-flow-pulses')
                    try:
                        self.proposal = self.accumulator.result()
                    except ValueError:
                        self.proposal = None
                    stroke['calibration_proposal'] = self.proposal
                    stroke['coefficients_written'] = True
                self.strokes.append(stroke)
                d._record('verification_stroke', **stroke)
                if self.adjust and not stroke['calibration_accepted']:
                    d._record('calibration_stroke_discarded', direction=direction,
                              raw_hex=stroke['raw_hex'], reason=stroke['calibration_discard_reason'],
                              attempts=stroke['calibration_attempts'])
                return stroke
            raise MirProtocolError(f'Registro fuera del perfil de verificación MIR: {tag:02x}')
        return None  # Never save a partial stroke without its A1/A3 marker.

    # Función: Detiene solo el flujo de verificación activo y registra su resumen.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; deja active=False antes del comando de parada.
    def stop_stream(self):
        if self.active:
            self.active = False
            self.driver.transport.command(0x1c)
            self.driver._record('verification_stopped', strokes=len(self.strokes),
                                result=verification_result(self.strokes, self.target),
                                coefficients_written=self.adjust)

    # Función: Determina si una verificación sin ajuste cumple todos los criterios; un ajuste
    #     requiere confirmación explícita.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Bool; siempre False en modo ajuste.
    def verification_complete(self):
        if self.adjust:
            return False
        return verification_quality(self.strokes, self.target)['complete']

    # Función: Detiene el flujo y restaura las correcciones originales si aún hay una escritura
    #     pendiente de confirmar.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; MirProtocolError si no consigue restaurar el equipo, conservando el respaldo
    #     en auditoría.
    def stop(self):
        try:
            self.stop_stream()
        finally:
            if self.needs_restore:
                try:
                    self.write_checked(self.wire(self.coefficients))
                    self.needs_restore = False
                    self.driver._record('calibration_original_restored')
                except Exception as exc:
                    self.driver._record('calibration_restore_failed', original_wire_hex=self.wire(self.coefficients).hex())
                    raise MirProtocolError('No se pudo restaurar la corrección MIR. Conservá el registro y restaurá la calibración con Winspiro antes de usar el equipo.') from exc

    # Función: Exige cobertura de rangos y tres golpes por sentido, detiene el flujo y confirma la
    #     propuesta mediante escritura/lectura.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Dict aplicado; desactiva restauración automática solo después de comprobar la
    #     escritura.
    def apply(self):
        if not self.adjust or not self.active or self.committed:
            raise MirProtocolError('No hay un ajuste MIR activo para aplicar')
        proposal = self.accumulator.result()
        counts = verification_result(self.strokes, self.target)
        if not proposal['coverage_complete'] or any(counts[k]['count'] < 3 for k in counts):
            raise MirProtocolError('Se requieren al menos tres recorridos completos por sentido y cobertura de los cuatro rangos de flujo')
        self.stop_stream()
        self.write_checked(bytes.fromhex(proposal['wire_hex']))
        self.needs_restore = False
        self.committed = True
        self.driver._record('calibration_applied', **proposal, persistence_after_power_cycle='not-tested')
        return proposal
