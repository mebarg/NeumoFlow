"""CPFS/D adapter. Preserves the existing signal/metrics algorithms and raw data."""
from dataclasses import replace
import time

from app import spirometry
from app.calibration_recording import CalibrationRecording
from app.cpfs_environment import annotate_sample
from app.cpfs_signal import FlowSample, RATE
from .base import CaptureResult, DeviceSample, SpirometerDriver, DeviceDisconnectedError
from .catalog import CPFS


DESCRIPTOR = CPFS


class CPFSDriver(SpirometerDriver):
    descriptor = DESCRIPTOR

    # Función: Inicializa el adaptador CPFS sin abrir USB ni modificar calibración.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; device, umbral y reloj de última muestra quedan sin preparar.
    def __init__(self):
        self.device = None
        self.threshold = None
        self.last_data = None

    # Función: Abre CPFS/D mediante el motor existente y traduce su ausencia a una desconexión
    #     comprensible para la interfaz.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; RuntimeError si ya está abierto o DeviceDisconnectedError si no se encuentra.
    def open(self):
        if self.device is not None:
            raise RuntimeError('La sesión del equipo ya está abierta')
        try:
            self.device = spirometry.open_device()
        except RuntimeError as exc:
            if str(exc)!='Dispositivo no encontrado':raise
            raise DeviceDisconnectedError('No se encontró CPFS/D USB. Conectalo por USB y volvé a abrir la pestaña de medición.') from exc

    # Función: Realiza el cero CPFS y guarda el umbral de inicio y la hora del último dato.
    # Parámetros:
    #   status: Callback que recibe mensajes de estado para la interfaz.
    #   recorder: Grabador diagnóstico opcional; None desactiva el registro de auditoría.
    # Devuelve: None; los fallos de inicialización se propagan al worker.
    def prepare(self, status, recorder=None):
        status('Puesta a cero: mantené el sensor en reposo')
        self.threshold = spirometry.inicializar(self.device, recorder=recorder) if recorder else spirometry.inicializar(self.device)
        self.last_data = time.monotonic()

    # Función: Detiene/drena el flujo anterior y vuelve a preparar el cero del sensor.
    # Parámetros:
    #   status: Callback que recibe mensajes de estado para la interfaz.
    # Devuelve: None; envía comandos USB mediante spirometry.
    def zero(self, status):
        spirometry.send_bytes(self.device, b'QST\r')
        spirometry.flush(self.device)
        self.prepare(status)

    # Función: Valida capacidades y limpia solo la cola de muestras pendientes, manteniendo la
    #     continuidad del procesador.
    # Parámetros:
    #   config: CaptureConfig validado: ambiente, modo FVC/SVC/MVV, dirección y duración objetivo.
    # Devuelve: None; inicia el estado de captura CPFS.
    def start_capture(self, config):
        super().start_capture(config)
        self.device._cpfs_session.samples.clear()

    # Función: Lee y procesa un bloque USB, convierte cada muestra al contrato común y detecta
    #     desconexión o ausencia prolongada de datos.
    # Parámetros:
    #   timeout_ms: Plazo de espera de lectura/consulta USB en milisegundos.
    # Devuelve: Lista de DeviceSample; [] para timeout normal, excepción si hay desconexión o más de
    #     3 s sin datos válidos.
    def read_samples(self, timeout_ms=100):
        try:
            chunk = bytes(self.device.read(spirometry.EP_IN, 128, timeout=timeout_ms))
        except spirometry.usb.core.USBTimeoutError:
            chunk = b''
        except spirometry.usb.core.USBError as exc:
            if exc.errno == 19 or getattr(exc,'backend_error_code',None) == -4:
                raise DeviceDisconnectedError('CPFS/D USB desconectado. Reconectá el equipo y presioná «Flujo cero» para volver a prepararlo.') from exc
            raise
        session = self.device._cpfs_session
        before = session.count
        if chunk:
            session.feed(chunk)
        if session.count != before:
            self.last_data = time.monotonic()
        elif time.monotonic() - self.last_data > 3:
            raise RuntimeError('No llegan muestras USB válidas; revisá la conexión y repetí Flujo cero')
        result = []
        while session.samples:
            native = session.samples.popleft()
            result.append(DeviceSample(native[0], native.base_flow * native.daily_factor,
                                       1/RATE, index=native.sample_index,
                                       raw={'seq': native[1], 'low': native[2], 'high': native[3]},
                                       metadata=getattr(native, 'signal_metadata', {}), native=native))
        return result

    # Función: Fija el tiempo por índice a 100 Hz, adjunta ambiente y aplica el flujo corregido
    #     conservando el dato crudo.
    # Parámetros:
    #   sample: DeviceSample con tiempo s y flujo L/s, más datos nativos del controlador.
    #   first: Primera DeviceSample de la captura; fija el origen temporal.
    #   config: CaptureConfig validado: ambiente, modo FVC/SVC/MVV, dirección y duración objetivo.
    # Devuelve: Copia DeviceSample con native, metadatos y flujo correspondientes a la captura.
    def capture_sample(self, sample, first, config):
        original = sample.native
        t_s = (sample.index - first.index) / RATE
        native = FlowSample(t_s, original[1], original[2], original[3], original.base_flow)
        native.__dict__.update(original.__dict__)
        annotate_sample(native, config.environment)
        flow = spirometry.flujos_de_muestras([native])[0]
        return replace(sample, t_s=t_s, flow_lps=flow,
                       metadata=native.signal_metadata, native=native)

    # Función: Calcula una curva parcial usando exclusivamente las muestras nativas CPFS.
    # Parámetros:
    #   samples: Secuencia de DeviceSample que conserva en native las muestras originales CPFS.
    #   config: CaptureConfig validado: ambiente, modo FVC/SVC/MVV, dirección y duración objetivo.
    # Devuelve: Lista (tiempo s, volumen L, flujo L/s); no guarda resultados definitivos.
    def preview(self, samples, config):
        return spirometry.calcular_curva_parcial([s.native for s in samples])

    # Función: Deriva resultados FVC o SVC/MVV desde la señal CPFS y añade identidad, calidad y
    #     contexto ambiental. Registra un diagnóstico local si la FVC no devuelve parámetros.
    # Parámetros:
    #   samples: Secuencia de DeviceSample que conserva en native las muestras originales CPFS.
    #   config: CaptureConfig validado: ambiente, modo FVC/SVC/MVV, dirección y duración objetivo.
    #   marker_time: Inicio de esfuerzo marcado, en segundos relativos, o None si no existe marca.
    # Devuelve: CaptureResult con muestras nativas y parámetros, o params=None si no se pudo
    #     calcular.
    def finish_capture(self, samples, config, marker_time=None):
        native = [s.native for s in samples]
        if config.mode == 'fvc':
            params = spirometry.calcular_parametros(native, umbral_inicio=self.threshold,
                                                   environment=config.environment)
            if params is None:
                from app.capture_diagnostics import record_failed_fvc
                record_failed_fvc(native, self.threshold, config.environment)
        else:
            from app.respiratory_measurements import analyze_samples
            params = analyze_samples(native, config.mode, marker_time, config.direction,
                                     config.target_seconds, config.environment)
        if params is not None:
            params['device'] = {'driver_id': self.descriptor.id, 'name': self.descriptor.name,
                                'timing': self.descriptor.timing, 'sample_rate_hz': RATE,
                                'quality_profile': self.descriptor.quality_profile,
                                'results_source': 'neumoflow-cpfs-algorithms'}
            if native:
                params['signal'] = getattr(native[0], 'signal_metadata', {})
            params['environment_description'] = ('paciente, corrección ambiental CPFS'
                if config.environment.get('mode') == 'patient' else 'jeringa, sin corrección BTPS')
        return CaptureResult(native, params)

    # Función: Compara el canal nativo alto con el umbral calculado en la puesta a cero.
    # Parámetros:
    #   sample: DeviceSample con tiempo s y flujo L/s, más datos nativos del controlador.
    # Devuelve: Bool que indica el comienzo de esfuerzo según CPFS.
    def is_effort(self, sample):
        return sample.native[2] > self.threshold

    # Función: Recupera el contexto ambiental CPFS validado desde la calibración/condiciones
    #     actuales.
    # Parámetros:
    #   no_btps: Bool; indica una medición de jeringa/sin corrección BTPS, no un paciente clínico.
    # Devuelve: Dict ambiental; los errores de condiciones requeridas se propagan.
    def environment_for_patient(self, no_btps=False):
        return spirometry.ambiente_desde_calibracion(no_btps)

    # Función: Traduce el contexto ambiental CPFS a texto legible.
    # Parámetros:
    #   context: Dict del contexto ambiental y de la política de corrección del controlador.
    # Devuelve: Cadena para la interfaz/informe.
    def describe_environment(self, context):
        return spirometry.descripcion_ambiente(context)

    # Función: Consulta la fecha de calibración cargada por el motor CPFS.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Fecha guardada o None.
    def calibration_date(self):
        return spirometry._cal.get('fecha')

    # Función: Abre un registro diagnóstico local de calibración CPFS.
    # Parámetros:
    #   environment: Dict del contexto ambiental; se conserva con la medición para trazabilidad.
    # Devuelve: CalibrationRecording con archivos de muestras y eventos abiertos.
    def create_calibration_recording(self, environment):
        return CalibrationRecording(environment)

    # Función: Delega la captura de un golpe de jeringa al motor CPFS conservando callbacks y
    #     cancelación.
    # Parámetros:
    #   should_stop: Callback sin argumentos; True solicita interrumpir la captura acotada.
    #   on_sample: Callback de avance que recibe la curva/muestra parcial de calibración.
    # Devuelve: Dict del golpe o None según la captura; puede propagar errores de adquisición.
    def capture_calibration_stroke(self, should_stop, on_sample):
        return spirometry.capturar_golpe_calibracion(self.device, should_stop=should_stop,
                                                   on_sample=on_sample)

    # Función: Intenta detener el flujo y libera la interfaz USB aun si falla el comando de parada;
    #     admite cierres repetidos.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; elimina la referencia al dispositivo de la instancia.
    def close(self):
        device, self.device = self.device, None
        if device is None:
            return
        try:
            spirometry.send_bytes(device, b'QST\r')
        except Exception:
            pass
        try:
            spirometry.usb.util.release_interface(device, 0)
        finally:
            spirometry.usb.util.dispose_resources(device)
