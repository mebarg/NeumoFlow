"""Qt orchestration for registered spirometer drivers; no USB/protocol logic."""
import traceback
from copy import deepcopy
from queue import Queue, Empty
from threading import Event

from PySide6.QtCore import QObject, Signal, Slot

from app.devices import CaptureConfig, DEFAULT_DRIVER, create_driver
from app.devices.base import DeviceDisconnectedError


class StudySessionWorker(QObject):
    """One driver connection per study, with driver-defined samples and clock."""
    status = Signal(str)
    ready = Signal()
    capture_started = Signal()
    effort_marked = Signal(float)
    progress = Signal(object)
    finished = Signal(object, object)
    capture_closed = Signal()
    failed = Signal(str)
    disconnected = Signal(str)
    closed = Signal()

    # Función: Prepara colas y eventos de una sesión persistente del equipo, sin abrir hardware
    #     desde el hilo de interfaz.
    # Parámetros:
    #   driver_id: Identificador interno del controlador del espirómetro.
    #   driver_factory: Callable opcional sin argumentos que crea un controlador; permite inyectar
    #     un transporte de prueba.
    # Devuelve: None; el transporte se crea en run.
    def __init__(self, driver_id=DEFAULT_DRIVER, driver_factory=None):
        super().__init__()
        self.driver_id = driver_id
        self.driver_factory = driver_factory
        self.commands = Queue()
        self.shutdown_requested = Event()
        self.stop_requested = Event()
        self.environment = None

    # Función: Copia/valida la configuración, borra la orden de parada y encola el inicio para el
    #     hilo de adquisición.
    # Parámetros:
    #   environment: Dict del contexto ambiental; se conserva con la medición para trazabilidad.
    #   mode: Modo de medición: fvc, svc o mvv.
    #   direction: Dirección SVC: evc, ivc o auto según las capacidades.
    #   target_seconds: Duración objetivo de MVV, 12 o 15 s.
    # Devuelve: None; ValueError si CaptureConfig rechaza la configuración.
    def start_capture(self, environment, mode='fvc', direction='evc', target_seconds=12):
        config = CaptureConfig(deepcopy(environment), mode, direction, target_seconds)
        self.environment = config.environment
        self.stop_requested.clear()
        self.commands.put(('capture', config))

    # Función: Encola una marca de esfuerzo para SVC/MVV; run usa la primera marca durante la
    #     captura.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no accede directamente al driver desde la interfaz.
    def mark_effort(self):
        self.commands.put(('mark', None))

    # Función: Señaliza que debe terminar y finalizarse la maniobra activa.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; la operación efectiva ocurre en el bucle del worker.
    def stop(self):
        self.stop_requested.set()

    # Función: Encola una puesta a cero que se aplica solo fuera de una captura.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def zero(self):
        self.commands.put(('zero', None))

    # Función: Solicita cierre de la sesión y parada de adquisición mediante eventos seguros entre
    #     hilos.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; el cierre del driver se realiza en run.
    def shutdown(self):
        self.shutdown_requested.set()
        self.stop_requested.set()

    # Función: Abre/prepara el driver, atiende comandos, drena datos en reposo y emite
    #     curvas/resultados; limita FVC a 30 s y SVC/MVV a 60 s.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; emite señales de estado, datos, fallo/desconexión y cierre, y libera el driver
    #     en finally.
    @Slot()
    def run(self):
        driver = None
        samples = None
        try:
            driver = self.driver_factory() if self.driver_factory else create_driver(self.driver_id)
            driver.open()
            driver.prepare(self.status.emit)
            config, first, marker_time = None, None, None
            elapsed = last_preview = 0.
            self.status.emit('Listo')
            self.ready.emit()
            while not self.shutdown_requested.is_set():
                try:
                    command, payload = self.commands.get_nowait()
                except Empty:
                    command = None
                if command == 'zero' and samples is None:
                    driver.zero(self.status.emit)
                    self.status.emit('Listo')
                    self.ready.emit()
                elif command == 'capture' and samples is None:
                    driver.start_capture(payload)
                    config = payload
                    samples, first, marker_time = [], None, None
                    elapsed = last_preview = 0.
                    self.status.emit('Capturando')
                    self.capture_started.emit()
                elif command == 'mark' and samples is not None and config.mode != 'fvc' and marker_time is None:
                    marker_time = elapsed
                    self.effort_marked.emit(marker_time)
                    self.status.emit('Esfuerzo lento' if config.mode == 'svc' else 'Intervalo MVV en curso')

                if samples is not None and self.stop_requested.is_set():
                    result = driver.finalize_capture(samples, config, marker_time)
                    self.finished.emit(result.samples, result.params)
                    self.capture_closed.emit()
                    samples = None

                # Always drain idle data. Filtering/parser continuity belongs to
                # the driver; no reset/re-zero is implied by an effort boundary.
                for original in driver.read_samples(timeout_ms=100):
                    if samples is None:
                        continue
                    if first is None:
                        first = original
                    sample = driver.capture_sample(original, first, config)
                    if sample.t_s < 0 or (samples and sample.t_s <= samples[-1].t_s):
                        raise ValueError('El controlador entregó tiempos de muestra no crecientes')
                    samples.append(sample)
                    elapsed = sample.end_s
                    if elapsed - last_preview >= .05 - 1e-9:
                        self.progress.emit(driver.preview(samples, config))
                        last_preview = elapsed
                    limit = 30 if config.mode == 'fvc' else 60
                    if elapsed >= limit - 1e-7 or (config.mode == 'mvv' and marker_time is not None
                            and elapsed >= marker_time + config.target_seconds - 1e-7):
                        self.stop_requested.set()
                        break
                if samples is not None and driver.capture_complete:
                    self.stop_requested.set()
        except DeviceDisconnectedError as exc:
            message = str(exc)
            if samples is not None:
                message += ' La captura en curso quedó incompleta; repetila.'
            self.disconnected.emit(message)
        except Exception:
            self.failed.emit(traceback.format_exc())
        finally:
            if driver is not None:
                try:
                    driver.close()
                except Exception:
                    pass
            self.closed.emit()


class MeasurementWorker(QObject):
    """Compatibility one-effort worker, using the same driver contract."""
    status = Signal(str)
    progress = Signal(object)
    maneuver_detected = Signal()
    finished = Signal(object, object)
    failed = Signal(str)

    # Función: Configura el worker compatible de una sola maniobra, copiando el ambiente y la
    #     fábrica de driver opcional.
    # Parámetros:
    #   environment: Dict del contexto ambiental; se conserva con la medición para trazabilidad.
    #   driver_id: Identificador interno del controlador del espirómetro.
    #   driver_factory: Callable opcional sin argumentos que crea un controlador; permite inyectar
    #     un transporte de prueba.
    # Devuelve: None; no abre el dispositivo.
    def __init__(self, environment=None, driver_id=DEFAULT_DRIVER, driver_factory=None):
        super().__init__()
        self._stop_requested = False
        self.environment = deepcopy(environment)
        self.driver_id, self.driver_factory = driver_id, driver_factory

    # Función: Activa la bandera de finalización de la maniobra única.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    @Slot()
    def stop(self):
        self._stop_requested = True

    # Función: Captura una FVC de hasta 30 s con el contrato del driver, emite detección/avances y
    #     finaliza antes de liberar el equipo.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; resultados por finished y excepciones por failed, con cierre en finally.
    @Slot()
    def run(self):
        driver = None
        try:
            driver = self.driver_factory() if self.driver_factory else create_driver(self.driver_id)
            environment = self.environment if self.environment is not None else driver.environment_for_patient(True)
            config = CaptureConfig(environment)
            driver.open()
            driver.prepare(self.status.emit)
            driver.start_capture(config)
            self.status.emit('Esperando maniobra')
            samples, first, seen, last_preview = [], None, False, 0.
            while not self._stop_requested:
                for original in driver.read_samples(timeout_ms=100):
                    if first is None:
                        first = original
                    sample = driver.capture_sample(original, first, config)
                    if samples and sample.t_s <= samples[-1].t_s:
                        raise ValueError('El controlador entregó tiempos de muestra no crecientes')
                    samples.append(sample)
                    if not seen and driver.is_effort(sample):
                        seen = True
                        self.maneuver_detected.emit()
                    if sample.end_s - last_preview >= .05 - 1e-9:
                        self.progress.emit(driver.preview(samples, config))
                        last_preview = sample.end_s
                    if sample.end_s >= 30 - 1e-7:
                        self._stop_requested = True
                        break
                if driver.capture_complete:
                    self._stop_requested = True
            result = driver.finalize_capture(samples, config, None)
            self.finished.emit(result.samples, result.params)
        except Exception:
            self.failed.emit(traceback.format_exc())
        finally:
            if driver is not None:
                try:
                    driver.close()
                except Exception:
                    pass


class CalibrationSessionWorker(QObject):
    status = Signal(str)
    progress = Signal(object)
    stroke_finished = Signal(object)
    ready = Signal()
    closed = Signal()
    failed = Signal(str)
    recording_saved = Signal(str)
    calibration_info = Signal(object)
    calibration_applied = Signal(object)

    # Función: Prepara ambiente, driver y eventos para verificación/calibración en segundo plano.
    # Parámetros:
    #   environment: Dict del contexto ambiental; se conserva con la medición para trazabilidad.
    #   driver_id: Identificador interno del controlador del espirómetro.
    #   driver_factory: Callable opcional sin argumentos que crea un controlador; permite inyectar
    #     un transporte de prueba.
    # Devuelve: None; los recursos de transporte y registro se abren en run.
    def __init__(self, environment=None, driver_id=DEFAULT_DRIVER, driver_factory=None):
        super().__init__()
        self._shutdown = False
        self._apply_requested = Event()
        self.environment = deepcopy(environment)
        self.driver_id, self.driver_factory = driver_id, driver_factory

    # Función: Solicita terminar el bucle de golpes de jeringa.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; la adquisición consulta la bandera.
    @Slot()
    def shutdown(self):
        self._shutdown = True

    # Función: Activa la solicitud de aplicar correcciones en el instrumento, que run procesará
    #     fuera de la interfaz.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no escribe coeficientes por sí sola.
    def apply_calibration(self):
        self._apply_requested.set()

    # Función: Gestiona conexión, registro, golpes y aplicación opcional; detiene el procedimiento,
    #     cierra archivos y libera USB también ante errores.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; emite golpes, metadatos, corrección aplicada, ruta de registro y estado de
    #     cierre mediante señales.
    @Slot()
    def run(self):
        driver = recording = None
        error = None
        try:
            driver = self.driver_factory() if self.driver_factory else create_driver(self.driver_id)
            if driver.descriptor.calibration_profile not in ('cpfs', 'mir-verification'):
                raise ValueError('El controlador no admite este procedimiento de calibración')
            driver.open()
            recording = driver.create_calibration_recording(self.environment)
            print(f'Registro de calibración: {recording.path}', flush=True)
            driver.prepare(self.status.emit, recorder=recording)
            info = driver.begin_calibration(self.environment)
            if info is not None:
                self.calibration_info.emit(info)
            self.status.emit('Calibracion lista')
            self.ready.emit()
            while not self._shutdown:
                if self._apply_requested.is_set():
                    applied = driver.apply_device_calibration()
                    self.calibration_applied.emit(applied)
                    break
                self.status.emit('Captura continua activa')
                stroke = driver.capture_calibration_stroke(lambda: self._shutdown or self._apply_requested.is_set(), self.progress.emit)
                self.stroke_finished.emit(stroke)
                if (driver.descriptor.calibration_profile == 'mir-verification'
                        and driver.verification is not None and not driver.verification.active):
                    self.status.emit('Captura MIR finalizada')
                    break
                if (stroke and driver.descriptor.calibration_profile == 'mir-verification'
                        and driver.verification is not None and driver.verification.verification_complete()):
                    self.status.emit('Verificación completada · captura finalizada automáticamente')
                    break
                if not self._shutdown:
                    self.status.emit('Calibracion lista')
        except Exception as exc:
            error = traceback.format_exc()
            if recording is not None:
                try:
                    recording.event('error', traceback=error)
                except OSError:
                    pass
            self.failed.emit(str(exc) if isinstance(exc, DeviceDisconnectedError) else error)
        finally:
            if driver is not None:
                try:
                    driver.end_calibration()
                except Exception:
                    error = traceback.format_exc()
                    self.failed.emit(error)
            if recording is not None:
                try:
                    recording.close(error)
                    self.recording_saved.emit(str(recording.path))
                except Exception:
                    self.failed.emit(traceback.format_exc())
            if driver is not None:
                try:
                    driver.close()
                except Exception:
                    self.failed.emit(traceback.format_exc())
            self.closed.emit()
